# -*- coding: utf-8 -*-
"""
业务层：连接读卡、柜内盘点、门禁与本地台账

一层一件事
  Transport  只管字节收发，支持串口（USB 转串口线）和 WiFi（TCP 透传）
  Service    只管业务动作：读卡、扣款开锁、充值、发卡、改配置
  UI / CLI   只管呈现

权限约束
  读卡、查余额和领用对普通操作员开放。充值、发卡、卡片启停、门禁写操作、
  完整台账查询和导出都要求有效管理员会话，校验在服务层完成。

开柜前检查余额并占用金额，关柜后按盘点结果结算。
"""

from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
import sqlite3
import threading
import time
import uuid

import lf_proto as lf
import link
import lock_proto as lp
import rfid_proto as rp
from auth import AuthError
from db import MAX_LOCAL_BALANCE, money

try:
    import msvcrt
except ImportError:                                  # pragma: no cover - 非 Windows
    msvcrt = None
try:
    import fcntl
except ImportError:                                  # pragma: no cover - Windows
    fcntl = None

HF_ATTEMPTS = 4
TRANSIENT_STATUS = (26, 27, 28, 29)


class SerialTransport:
    """真机传输。三个节点各占一条串口，波特率 9600-8-N-1。"""

    def __init__(self, port_hf, port_lock, port_lf=None, baud=9600, timeout=0.6,
                 lf_timeout=None, lf_quiet=0.35):
        self.port_hf = port_hf
        self.port_lock = port_lock
        self.port_lf = port_lf
        self.baud = baud
        self.timeout = timeout
        self.lf_timeout = lf_timeout if lf_timeout else timeout * 4
        self.lf_quiet = lf_quiet
        self.sp = None
        self.sl = None
        self.sf = None
        parts = [port_hf, port_lock]
        if port_lf:
            parts.append(port_lf)
        self.name = " / ".join(parts)

    def open(self):
        import serial
        self.sp = serial.Serial(self.port_hf, self.baud, timeout=self.timeout)
        self.sl = serial.Serial(self.port_lock, self.baud, timeout=self.timeout)
        if self.port_lf:
            self.sf = serial.Serial(self.port_lf, self.baud, timeout=self.timeout)
        return True

    def close(self):
        for p in (self.sp, self.sl, self.sf):
            if p is not None:
                p.close()
        self.sp = None
        self.sl = None
        self.sf = None

    def _xfer(self, port, frame, frame_slice):
        port.reset_input_buffer()
        port.write(frame)
        port.flush()
        buf = bytearray()
        deadline = time.monotonic() + self.timeout * 4
        while time.monotonic() < deadline:
            # 只阻塞等首字节，随后取走已到达的数据，按协议判断帧尾。
            chunk = port.read(min(256, port.in_waiting or 1))
            if not chunk:
                if buf:
                    break
                continue
            buf.extend(chunk)
            span = frame_slice(buf)
            if span is not None:
                start, end = span
                return bytes(buf[start:end])
        return bytes(buf)

    def xfer_hf(self, frame):
        return self._xfer(self.sp, frame, link.hf_frame_slice)

    def xfer_lock(self, frame):
        def response_slice(buf):
            end = link.lock_response_end(buf, len(frame))
            return (0, end) if end is not None else None

        return self._xfer(self.sl, frame, response_slice)

    def xfer_lf(self, frame=None):
        if self.sf is None:
            raise ConnectionError("未配置低频串口")
        frame = lf.build_request() if frame is None else frame
        self.sf.reset_input_buffer()
        self.sf.write(frame)
        self.sf.flush()
        buf = bytearray()
        deadline = time.time() + self.lf_timeout
        last_rx = time.time()
        while not lf.complete(buf):
            now = time.time()
            if now >= deadline:
                break
            if buf and now - last_rx >= self.lf_quiet:
                break
            chunk = self.sf.read(64)
            if chunk:
                buf.extend(chunk)
                last_rx = time.time()
        return bytes(buf)


class ServiceError(Exception):
    pass


@dataclass(frozen=True)
class InventorySettings:
    stable_rounds: int = 2
    max_rounds: int = 5
    antenna_settle_ms: int = 50
    slot_interval_ms: int = 0
    round_interval_ms: int = 100

    def __post_init__(self):
        if not 1 <= self.stable_rounds <= self.max_rounds:
            raise ValueError("[inventory] 需要满足 1 <= stable_rounds <= max_rounds")
        if min(self.antenna_settle_ms, self.slot_interval_ms, self.round_interval_ms) < 0:
            raise ValueError("[inventory] 等待时间不能为负数")


class Service:
    def __init__(self, transport, ledger, auth=None, source="gui", slots=None,
                 inventory=None):
        self.t = transport
        self.ledger = ledger
        self.auth = auth
        self.source = source
        self.slots = tuple(int(s) for s in (slots or (1, 2)))
        self.inventory = inventory or InventorySettings()
        self.lock_hold_ms = None
        self.lock_ready_at = 0.0
        self._device_lock = threading.RLock()

    # ---------------------------------------------------------------- 前置检查
    def _require_transport(self):
        if self.t is None:
            raise ServiceError("未连接节点")

    def _require_ledger(self):
        if self.ledger is None:
            raise ServiceError("本地台账未打开")

    def _require_view(self):
        if self.auth is None or not self.auth.is_admin():
            raise ServiceError("需要管理员登录或会话已超时")

    def _denied(self, action, source, detail, actor="", target_uid="",
                target_device="", amount_cents=None):
        if self.ledger is None:
            return
        try:
            self.ledger.record_audit(
                uuid.uuid4().hex, actor, source or self.source, action,
                target_uid=target_uid, target_device=target_device,
                amount_cents=amount_cents, status="denied", detail=detail)
        except Exception:
            pass

    def _require_admin(self, action, source=None, target_uid="", target_device="",
                       amount_cents=None):
        if self.auth is None:
            raise ServiceError("管理员凭据未加载")
        try:
            return self.auth.require_admin()
        except AuthError as exc:
            self._denied(action, source, str(exc), target_uid=target_uid,
                         target_device=target_device, amount_cents=amount_cents)
            raise ServiceError(str(exc)) from None

    def _start_audit(self, actor, action, source, target_uid="", target_device="",
                     amount_cents=None, balance_before=None, balance_after=None,
                     detail=""):
        self._require_ledger()
        operation_id = uuid.uuid4().hex
        try:
            self.ledger.start_audit(
                operation_id, actor, source or self.source, action,
                target_uid=target_uid, target_device=target_device,
                amount_cents=amount_cents, balance_before=balance_before,
                balance_after=balance_after, detail=detail)
        except Exception as exc:
            raise ServiceError("无法保存操作审计，已停止提交：%s" % exc) from None
        return operation_id

    def _mark_unknown(self, operation_id, detail):
        try:
            self.ledger.finish_audit(operation_id, "unknown", detail, finished=False)
        except Exception:
            pass

    @contextmanager
    def _device_session(self, require_transport=True, wait=1.0):
        """同一进程和同一部署内只允许一个业务流程占用节点。"""
        with self._device_lock:
            if require_transport:
                self._require_transport()
            handle = None
            path = getattr(self.ledger, "path", None) if self.ledger is not None else None
            if path and path != ":memory:":
                lock_path = os.path.join(os.path.dirname(os.path.abspath(path)), "device.lock")
                try:
                    handle = open(lock_path, "a+b")
                except OSError as exc:
                    raise ServiceError("无法创建节点占用锁：%s" % exc) from None
                try:
                    self._lock_file(handle, wait)
                except OSError:
                    handle.close()
                    raise ServiceError("节点正被另一个上位机进程占用，请稍后再试") from None
            try:
                yield
            finally:
                if handle is not None:
                    try:
                        self._unlock_file(handle)
                    except OSError:
                        pass
                    handle.close()

    @staticmethod
    def _lock_file(handle, wait=1.0):
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        deadline = time.time() + max(0.0, wait)
        while True:
            handle.seek(0)
            try:
                if msvcrt is not None:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except OSError:
                if time.time() >= deadline:
                    raise
                time.sleep(0.1)

    @staticmethod
    def _unlock_file(handle):
        handle.seek(0)
        if msvcrt is not None:
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    # ---------------------------------------------------------------- 会话
    def login(self, username, password, source=None):
        if self.auth is None:
            raise ServiceError("管理员凭据未加载")
        try:
            actor = self.auth.login(username, password)
        except AuthError as exc:
            self._denied("login", source, str(exc))
            raise ServiceError(str(exc)) from None
        self._record_event(actor, "login", source, "管理员登录")
        return actor

    def logout(self, source=None, detail="管理员退出"):
        actor = self.auth.logout() if self.auth is not None else ""
        if actor:
            self._record_event(actor, "logout", source, detail)
        return actor

    def _record_event(self, actor, action, source, detail):
        if self.ledger is None:
            return
        try:
            self.ledger.record_audit(uuid.uuid4().hex, actor, source or self.source,
                                     action, status="success", detail=detail)
        except Exception:
            pass

    # ---------------------------------------------------------------- 卡与节点
    def _read_hf_once(self, channel):
        if channel is not None:
            self._select_antenna(channel)
            if self.inventory.antenna_settle_ms:
                time.sleep(self.inventory.antenna_settle_ms / 1000)
        frame = self.t.xfer_hf(rp.build(rp.CMD_REQUEST, b"\x52"))
        cmd, status, atqa, _ = rp.parse(frame)
        if cmd != rp.CMD_REQUEST:
            raise ServiceError("寻卡应答的命令码不匹配")
        if status == 0 and len(atqa) != 2:
            raise ServiceError("寻卡应答应包含 2 字节 ATQA")
        if status and atqa:
            if status not in TRANSIENT_STATUS or len(atqa) != 4:
                raise ServiceError("寻卡异常应答长度错误")
            rp.parse(frame, checksum="cmd")
        if status or channel is None:
            return status, atqa

        frame = self.t.xfer_hf(rp.build(rp.CMD_ANTICOLL))
        cmd, status, uid, _ = rp.parse(frame)
        if cmd != rp.CMD_ANTICOLL:
            raise ServiceError("防冲突应答命令码不匹配")
        if status == 0 and len(uid) != 4:
            raise ServiceError("防冲突应答应包含 4 字节 UID")
        if status and status not in TRANSIENT_STATUS:
            raise ServiceError("防冲突失败：" + rp.fault_text(status))
        return status, uid

    @staticmethod
    def _rf_detail(status, payload):
        text = rp.fault_text(status)
        if status in TRANSIENT_STATUS and payload and len(payload) == 4:
            text += " [IRQ=%02X ERR=%02X FIFO=%d 末字节位数=%d]" % tuple(payload)
        return text

    def _read_hf(self, channel, notes=None):
        """盘点必须选路，出现异常时保留最后一次故障现场。"""
        fault = None
        for attempt in range(1, HF_ATTEMPTS + 1):
            status, payload = self._read_hf_once(channel)
            if status == 0:
                return status, payload
            if status not in TRANSIENT_STATUS:
                # 本轮已有射频错误时，后续无卡应答不能作为空柜证据。
                if fault is not None and status == 20:
                    return fault
                return status, None
            fault = status, payload
            if notes is not None:
                notes.append(f"柜格 {channel} 第 {attempt} 次读取：{self._rf_detail(status, payload)}")
        return fault

    def ping_hf(self):
        """只探测当前通道，合法的射频故障应答也证明节点在线。"""
        status, payload = self._read_hf_once(None)
        if status in TRANSIENT_STATUS:
            return "在线，当前天线" + self._rf_detail(status, payload)
        if status == 20:
            return "在线，当前天线无卡"
        if status:
            raise ServiceError(rp.fault_text(status))
        return "在线，当前天线有卡"

    # ---------------------------------------------------------------- 低频链路
    def _require_lf(self):
        if self.t is None or not hasattr(self.t, "xfer_lf"):
            raise ServiceError("未连接低频节点")

    def _read_lf_card(self):
        """发送 FF FF 0A 并解释应答，调用方需已持有设备锁。"""
        self._require_transport()
        self._require_lf()
        raw = self.t.xfer_lf(lf.build_request())
        state, uid, detail = lf.classify(raw, timed_out=True)
        if state == lf.STATE_ERROR:
            raise ServiceError("低频链路应答异常：%s" % detail)
        return {"state": state, "uid": uid, "detail": detail,
                "raw": raw.hex().upper()}

    def read_lf_card(self):
        """普通读卡：返回当前低频卡或明确的无卡状态。"""
        with self._device_session():
            return self._read_lf_card()

    def ping_lf(self):
        """低频链路探测。无卡也是在线，返回 tag / no_card 状态。"""
        return self._read_lf_card()["state"]

    # ---------------------------------------------------------------- 高频盘点
    def _select_antenna(self, channel):
        frame = rp.build_ant_select(channel)
        response = self.t.xfer_hf(frame)
        return rp.parse_ant_select(response, channel)

    def _slot_uid(self, channel, notes=None):
        """只有寻卡明确返回 20 才将柜格视为空。"""
        try:
            status, uid = self._read_hf(channel, notes)
        except ServiceError as exc:
            return {"state": "unknown", "uid": None, "detail": str(exc)}
        if status == 20:
            return {"state": "empty", "uid": None, "detail": ""}
        if status:
            return {"state": "unknown", "uid": None, "detail": self._rf_detail(status, uid)}
        return {"state": "tag", "uid": uid.hex().upper(), "detail": ""}

    def _inventory_round(self, slots, notes):
        results = {}
        seen = {}
        ok = True
        detail = ""
        for index, slot in enumerate(slots):
            if index and self.inventory.slot_interval_ms:
                time.sleep(self.inventory.slot_interval_ms / 1000)
            try:
                result = self._slot_uid(slot, notes)
            except Exception as exc:
                result = {"state": "unknown", "uid": None, "detail": str(exc)}
            results[slot] = result
            if result["state"] == "unknown":
                ok = False
                detail = "柜格 %s：%s" % (slot, result["detail"])
            elif result["state"] == "tag":
                uid = result["uid"]
                if uid in seen:
                    other = seen[uid]
                    results[other]["state"] = "unknown"
                    results[other]["detail"] = "与柜格 %s 读到同一标签" % slot
                    result["state"] = "unknown"
                    result["detail"] = "与柜格 %s 读到同一标签" % other
                    ok = False
                    detail = "标签 %s 同时出现在柜格 %s 和 %s" % (uid, other, slot)
                else:
                    seen[uid] = slot
        return results, ok, detail

    def _trusted_snapshot(self, slots=None, rounds=None, max_attempts=None):
        """
        连续多轮一致的有效全柜盘点才返回快照，否则返回 (None, 说明, 最后一轮)。

        任一轮出现选路失败、超时、校验错误或重复 UID 都会中断连续计数。
        """
        rounds = self.inventory.stable_rounds if rounds is None else rounds
        max_attempts = self.inventory.max_rounds if max_attempts is None else max_attempts
        slots = tuple(slots or self.slots)
        last_signature = None
        stable = 0
        last_results = None
        last_detail = ""
        notes = []
        for attempt in range(max_attempts):
            if attempt and self.inventory.round_interval_ms:
                time.sleep(self.inventory.round_interval_ms / 1000)
            results, ok, detail = self._inventory_round(slots, notes)
            last_results = results
            if not ok:
                stable = 0
                last_signature = None
                last_detail = f"第 {attempt + 1} 轮，{detail}"
                continue
            signature = tuple(
                (slot, results[slot]["state"], results[slot]["uid"]) for slot in slots)
            if signature == last_signature:
                stable += 1
            else:
                last_signature = signature
                stable = 1
            if stable >= rounds:
                snapshot = {
                    "slots": {
                        str(slot): {"state": results[slot]["state"],
                                    "uid": results[slot]["uid"]}
                        for slot in slots
                    },
                    "channels": [int(slot) for slot in slots],
                    "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "rounds": rounds,
                    "notes": notes,
                }
                return snapshot, "", results
        reason = "连续有效盘点不足 %d 轮" % rounds
        if last_detail:
            reason += "，最近异常在" + last_detail
        return None, reason, last_results

    def last_snapshot(self):
        """读取最近一次可信盘点快照。没有快照时返回 None。"""
        if self.ledger is None:
            return None
        raw = self.ledger.get_meta("inventory_snapshot")
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return None
        return data if isinstance(data, dict) and isinstance(data.get("slots"), dict) else None

    def refresh_inventory(self, slots=None):
        """重新盘点并保存最近可信快照，供普通页面展示。"""
        with self._device_session():
            snapshot, detail, last = self._trusted_snapshot(slots)
        if snapshot is not None:
            self.ledger.set_meta("inventory_snapshot", json.dumps(snapshot,
                                                                  ensure_ascii=False))
            return {"trusted": True, "snapshot": snapshot}
        return {"trusted": False, "detail": detail, "last": last,
                "previous": self.last_snapshot()}

    def available_tags(self):
        """
        普通可领用清单：标签已绑定、台账为在柜、最近可信盘点位置匹配。

        还没有可信快照时返回空列表，界面应提示先刷新柜内盘点。
        """
        if self.ledger is None:
            return []
        snapshot = self.last_snapshot()
        if snapshot is None:
            return []
        goods = {g["id"]: g for g in self.ledger.list_goods(only_enabled=False)}
        out = []
        for item in self.ledger.list_tag_items("in_stock"):
            slot_state = snapshot["slots"].get(str(item["slot"]))
            if not slot_state or slot_state.get("state") != "tag":
                continue
            if slot_state.get("uid") != item["uid"]:
                continue
            product = goods.get(item["goods_id"])
            if product is None or not product["enabled"]:
                continue
            out.append({**item, "goods": product["name"],
                        "price": product["price"], "position_ok": True})
        return out

    def inventory_details(self, slots):
        """供管理员核对每个柜格的盘点结果与标签台账。"""
        self._require_view()
        self._require_ledger()
        tags = {item["uid"]: item for item in self.ledger.list_tag_items()}
        expected = {item["slot"]: item["uid"] for item in tags.values()
                    if item["status"] == "in_stock"}
        goods = {item["id"]: item for item in self.ledger.list_goods(only_enabled=False)}
        status_labels = {"in_stock": "在柜", "borrowed": "已领用",
                         "missing": "缺失", "hold": "待核对"}
        rows = []
        for slot, reading in sorted(slots.items(), key=lambda item: int(item[0])):
            slot = int(slot)
            uid = reading.get("uid")
            item = tags.get(uid)
            status = status_labels.get(item["status"], item["status"]) if item else ""
            if reading["state"] == "unknown":
                detail = "读卡结果不确定"
                if reading.get("detail"):
                    detail += " · " + reading["detail"]
            elif reading["state"] == "empty":
                detail = (f"空柜格，未读到台账中的 {expected[slot]}"
                          if slot in expected else "空柜格")
            elif item is None:
                detail = "标签未入库"
            elif item["status"] != "in_stock":
                detail = f"台账为{status}"
            elif item["slot"] != slot:
                detail = f"位置不符，台账登记在 {item['slot']} 号柜格"
            elif item["goods_id"] not in goods or not goods[item["goods_id"]]["enabled"]:
                detail = "关联耗材已停用或不存在"
            else:
                detail = "可领用"
            rows.append((slot, uid or "—", status or "—", detail))
        return rows

    def health_check(self, slave=0x0C):
        """
        只读探测三个节点是否仍然可通信。

        只发寻卡帧和读门禁配置，不做防冲突与选卡，不改变当前卡片状态。
        与业务写操作共用设备锁；节点被其他进程占用时返回 busy。
        """
        result = {"hf": False, "lf": False, "lock": False, "busy": False,
                  "hf_detail": "", "lf_detail": "", "lock_detail": ""}
        try:
            with self._device_session(wait=0.2):
                try:
                    status, payload = self._read_hf_once(None)
                    result["hf"] = status in (0, 20) or status in TRANSIENT_STATUS
                    result["hf_warning"] = status in TRANSIENT_STATUS
                    result["hf_detail"] = self._rf_detail(status, payload)
                except Exception as exc:
                    result["hf_detail"] = str(exc)
                try:
                    state = self.ping_lf()
                    result["lf"] = True
                    result["lf_detail"] = ("已读到卡" if state == lf.STATE_TAG
                                           else "在线，当前无卡")
                except Exception as exc:
                    if "未连接低频" in str(exc) or "未配置低频" in str(exc):
                        result["lf"] = True
                        result["lf_detail"] = "未配置低频链路"
                    else:
                        result["lf_detail"] = str(exc)
                try:
                    if time.monotonic() < self.lock_ready_at:
                        result["lock_busy"] = True
                        return result
                    cfg = self.lock_config(slave)
                    result["gate"] = cfg
                    result["lock"] = True
                    result["lock_detail"] = "%d ms" % cfg["hold_ms"]
                except Exception as exc:
                    result["lock_detail"] = str(exc)
        except ServiceError as exc:
            if "占用" in str(exc):
                result["busy"] = True
            else:
                raise
        return result

    def _lock_xfer(self, frame, slave, tries=3):
        """只有读寄存器允许重试。写请求即使丢失应答也不能自动重发。"""
        remaining = self.lock_ready_at - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
        attempts = max(1, tries) if frame[1] == 0x03 else 1
        for attempt in range(attempts):
            try:
                r = self.t.xfer_lock(frame)
                return lp.parse_response(r, expect_slave=slave)
            except (OSError, ValueError):
                if attempt + 1 == attempts:
                    raise
                time.sleep(0.8)

    def lock_config(self, slave, tries=3):
        self._require_transport()
        _, function, data = self._lock_xfer(lp.build_read(slave, 0x0080, 3), slave, tries=tries)
        if function != 0x03 or len(data) != 6:
            raise ServiceError("门禁配置应答的功能码或数据长度不匹配")
        vals = lp.regs_from_bytes(data)
        self.lock_hold_ms = vals[0]
        return {"hold_ms": vals[0], "count": vals[1], "version": vals[2]}

    def _open_gate(self, slave):
        """手动开柜后等固件更新计数，再查询一次。"""
        if self.lock_hold_ms is None:
            self.lock_config(slave)
        self._send_unlock_once(slave)
        return self.lock_config(slave)

    def manual_open_gate(self, slave=0x0C, source=None):
        """管理员手动开门。与领用后的自动开锁分开审计。"""
        actor = self._require_admin("manual_open", source, target_device=slave)
        with self._device_session():
            if self.ledger.has_unfinished_session(cabinet="main"):
                self._denied("manual_open", source, "柜子有未结束的领用会话",
                             actor=actor, target_device=slave)
                raise ServiceError("柜子有未结束的领用会话，不能手动开门")
            operation_id = self._start_audit(
                actor, "manual_open", source, target_device=slave,
                detail="手动开门")
            try:
                result = self._open_gate(slave)
            except Exception as exc:
                self._mark_unknown(operation_id, "手动开门结果待确认：%s" % exc)
                raise ServiceError("开门结果待确认，请现场检查，不要重复提交：%s" % exc) from None
            self.ledger.finish_audit(
                operation_id, "success", "手动开门成功，时长 %d ms" % result["hold_ms"])
            return {"operation_id": operation_id, **result}

    # ---------------------------------------------------------------- 领用会话
    @staticmethod
    def _slot_state(snapshot, slot):
        return snapshot.get("slots", {}).get(str(slot))

    def _validate_start_snapshot(self, snapshot, target_item):
        """核对开柜前快照与台账，返回空字符串表示一致。"""
        in_stock = {int(item["slot"]): item
                    for item in self.ledger.list_tag_items("in_stock")}
        for slot in self.slots:
            state = self._slot_state(snapshot, slot)
            if state is None:
                return "快照缺少柜格 %s" % slot
            item = in_stock.get(int(slot))
            if item is None:
                if state.get("state") != "empty":
                    return "柜格 %s 有未登记标签 %s" % (slot, state.get("uid"))
            elif state.get("state") != "tag" or state.get("uid") != item["uid"]:
                return "柜格 %s 台账 %s 与盘点 %s 不符" % (
                    slot, item["uid"], state.get("uid") or "空")
        state = self._slot_state(snapshot, target_item["slot"])
        if state is None or state.get("state") != "tag" \
                or state.get("uid") != target_item["uid"]:
            return "目标标签不在其绑定的柜格 %s" % target_item["slot"]
        return ""

    def _send_unlock_once(self, slave):
        """
        只发一次开锁指令，并核对应答与原请求匹配。

        应答必须是功能码 0x10、寄存器 0x0078、数量 1，兼容标准 8 字节
        写应答和实验箱 11 字节整帧回显。不匹配时抛出，交由上层保留待核对；
        本函数不重发开锁。
        """
        frame = lp.build_unlock(slave)
        try:
            response = self.t.xfer_lock(frame)
            lp.parse_write_response(response, slave, 0x0078, 1)
        finally:
            # 固件先回显，再驱动继电器并保存计数。丢失回显也可能已经执行。
            self.lock_ready_at = time.monotonic() + (self.lock_hold_ms or 2000) / 1000 + 0.3
        return self.lock_hold_ms

    @staticmethod
    def _session_layout(session):
        """从开柜前快照读取会话使用的柜格集合。"""
        try:
            data = json.loads(session["snapshot_before"])
        except (TypeError, ValueError):
            return None, "开柜前快照无法解析"
        channels = data.get("channels")
        if not channels:
            channels = [int(key) for key in data.get("slots", {}).keys()]
        if not channels:
            return None, "开柜前快照缺少柜格"
        return sorted(int(slot) for slot in channels), ""

    def _evaluate_after(self, session, snapshot, slots):
        """按会话开柜前快照的柜格集合判定关柜后结果。"""
        try:
            before = json.loads(session["snapshot_before"]).get("slots", {})
        except (TypeError, ValueError):
            return "review", "开柜前快照无法解析"
        after = snapshot.get("slots", {})
        expected = {str(slot) for slot in slots}
        if set(after.keys()) != expected:
            return "review", "关柜后快照柜格集合与开柜前不一致"
        target_slot = str(session["slot"])
        target = session["tag_uid"]

        if before.get(target_slot) != {"state": "tag", "uid": target}:
            return "review", "开柜前快照与目标标签不符"
        if after == before:
            return "cancel", "关柜后全柜与开柜前一致，未取走耗材"

        slot_after = after.get(target_slot)
        if slot_after is None or slot_after.get("state") != "empty":
            return "review", "目标柜格 %s 未确认已空" % session["slot"]
        for slot, state in after.items():
            if slot != target_slot and state.get("state") == "tag" \
                    and state.get("uid") == target:
                return "review", "目标标签出现在柜格 %s" % slot
        for slot in slots:
            key = str(slot)
            if key == target_slot:
                continue
            if after.get(key) != before.get(key):
                return "review", "柜格 %s 与开柜前不一致" % slot
        return "settle", ""

    def _session_view(self, session, hold_ms=None):
        view = dict(session)
        for key in ("snapshot_before", "snapshot_after"):
            raw = view.get(key)
            try:
                view[key + "_data"] = json.loads(raw) if raw else None
            except (TypeError, ValueError):
                view[key + "_data"] = None
        if self.ledger is not None:
            goods = self.ledger.get_goods(view["goods_id"])
            view["goods"] = goods["name"] if goods else ""
        if hold_ms is not None:
            view["hold_ms"] = hold_ms
        return view

    def start_borrow(self, tag_uid, expected_card_uid=None, slave=0x0C, source=None):
        """
        启动领用：核对低频卡与目标标签、取得可信开柜前快照、占用金额并只开锁一次。

        开锁结果未知时保留会话和占用，不自动补发开锁。
        """
        self._require_ledger()
        tag_uid = (tag_uid or "").strip().upper()
        if not tag_uid:
            raise ServiceError("未选择要领取的包装")
        with self._device_session():
            card_result = self._read_lf_card()
            if card_result["state"] == lf.STATE_NO_CARD:
                raise ServiceError("未读到低频领用卡")
            if card_result["state"] != lf.STATE_TAG:
                raise ServiceError("低频读卡结果不确定：%s" % card_result["detail"])
            card_uid = card_result["uid"]
            if expected_card_uid is not None and card_uid != expected_card_uid:
                raise ServiceError("领用卡已更换，请重新读取")
            card = self.ledger.get_card(card_uid)
            if card is None:
                raise ServiceError("卡 %s 未登记，请联系管理员" % card_uid)
            if card["kind"] != "lf":
                raise ServiceError("卡 %s 是历史高频卡，请使用低频领用卡" % card_uid)
            if not card["enabled"]:
                raise ServiceError("卡 %s 已停用" % card_uid)

            item = self.ledger.get_tag_item(tag_uid)
            if item is None:
                raise ServiceError("标签 %s 未入库" % tag_uid)
            if item["status"] != "in_stock":
                raise ServiceError("标签 %s 当前不在柜" % tag_uid)
            if int(item["slot"]) not in self.slots:
                raise ServiceError("标签 %s 的柜格 %s 不在配置通道内"
                                   % (tag_uid, item["slot"]))
            goods = self.ledger.get_goods(item["goods_id"])
            if goods is None or not goods["enabled"]:
                raise ServiceError("标签 %s 关联的耗材不可用" % tag_uid)

            snapshot, detail, _last = self._trusted_snapshot()
            if snapshot is None:
                raise ServiceError("开柜前盘点不稳定，未发送开锁：%s" % detail)
            problem = self._validate_start_snapshot(snapshot, item)
            if problem:
                raise ServiceError("开柜前盘点与台账不一致，未发送开锁：%s" % problem)

            try:
                session = self.ledger.create_borrow_session(
                    card_uid, tag_uid, item["goods_id"], item["slot"], goods["price"],
                    json.dumps(snapshot, ensure_ascii=False))
            except (ValueError, sqlite3.IntegrityError) as exc:
                raise ServiceError(str(exc)) from None
            session_id = session["session_id"]

            try:
                prepared = self.ledger.prepare_session(session_id)
            except Exception as exc:
                self.ledger.cancel_session(session_id, "准备开锁失败：%s" % exc)
                raise ServiceError("准备开锁失败，已释放占用：%s" % exc) from None
            if not prepared:
                current = self.ledger.get_session(session_id)
                raise ServiceError(
                    "会话已被其他进程处理（当前状态 %s），未发送开锁"
                    % (current["status"] if current else "不存在"))

            try:
                hold_ms = self._send_unlock_once(slave)
            except Exception as exc:
                self.ledger.mark_session_review(
                    session_id, "开锁结果待确认：%s" % exc, open_state="unknown")
                raise ServiceError(
                    "开锁结果待确认，已保留会话 %s，请勿重复提交：%s"
                    % (session_id, exc)) from None

            if not self.ledger.mark_session_awaiting(session_id, "ack", "开锁指令已送达"):
                self.ledger.mark_session_review(
                    session_id, "开锁已发送但会话状态已被改变，需现场核对",
                    open_state="unknown")
                raise ServiceError(
                    "开锁已发送但会话状态已变化，已转入待核对 %s" % session_id)
            session = self.ledger.get_session(session_id)
        return self._session_view(session, hold_ms=hold_ms)

    def finish_borrow(self, session_id, source=None):
        """
        关柜复盘。重复提交已结束的会话返回既有结论；盘点不稳定时不结算。
        """
        self._require_ledger()
        session = self.ledger.get_session(session_id)
        if session is None:
            raise ServiceError("会话 %s 不存在" % session_id)
        if session["status"] in ("settled", "cancelled"):
            return self._session_view(session)

        with self._device_session():
            session = self.ledger.get_session(session_id)
            if session is None:
                raise ServiceError("会话 %s 不存在" % session_id)
            if session["status"] in ("settled", "cancelled"):
                return self._session_view(session)
            if session["status"] == "opening" and session["open_state"] == "none":
                session = self.ledger.cancel_session(
                    session_id, "开锁指令尚未发送，取消并释放占用")
                return self._session_view(session)

            expected_slots, layout_error = self._session_layout(session)
            if layout_error:
                session = self.ledger.mark_session_review(
                    session_id, "无法按原会话复盘：%s" % layout_error)
                return self._session_view(session)
            if set(int(slot) for slot in expected_slots) != set(self.slots):
                session = self.ledger.mark_session_review(
                    session_id,
                    "柜格配置已从 %s 变为 %s，不能漏扫柜格自动结算"
                    % (expected_slots, list(self.slots)))
                return self._session_view(session)

            snapshot, detail, _last = self._trusted_snapshot(expected_slots)
            if snapshot is None:
                session = self.ledger.mark_session_review(
                    session_id, "关柜后盘点不稳定，未结算：%s" % detail)
                return self._session_view(session)

            action, reason = self._evaluate_after(session, snapshot, expected_slots)
            encoded = json.dumps(snapshot, ensure_ascii=False)
            if action == "settle":
                goods = self.ledger.get_goods(session["goods_id"])
                note = "%s，标签 %s 已取走" % (
                    goods["name"] if goods else "耗材领用", session["tag_uid"])
                session = self.ledger.settle_session(session_id, encoded, note=note)
            elif action == "cancel":
                session = self.ledger.cancel_session(session_id, reason,
                                                     snapshot_after=encoded)
            else:
                session = self.ledger.mark_session_review(session_id, reason,
                                                          snapshot_after=encoded)
        return self._session_view(session)

    def _session_snapshots(self, session):
        try:
            before = json.loads(session["snapshot_before"] or "{}").get("slots", {})
        except (TypeError, ValueError):
            before = {}
        try:
            after = json.loads(session["snapshot_after"] or "{}").get("slots", {})
        except (TypeError, ValueError):
            after = {}
        if not after:
            snapshot = self.last_snapshot()
            after = snapshot.get("slots", {}) if snapshot else {}
        return before, after

    def _reconcile_issues(self, session):
        """比较开柜前后快照与标签台账，列出需要管理员处理的差异。"""
        before, after = self._session_snapshots(session)
        known = {item["uid"]: item for item in self.ledger.list_tag_items()}
        after_map = {}
        for slot, state in after.items():
            if state.get("state") == "tag" and state.get("uid"):
                after_map[state["uid"]] = int(slot)
        issues = []
        target = session["tag_uid"]
        for item in known.values():
            if item["status"] != "in_stock":
                continue
            uid = item["uid"]
            if uid not in after_map:
                issues.append({"uid": uid, "kind": "missing",
                               "from": int(item["slot"]), "to": None,
                               "target": uid == target})
            elif int(after_map[uid]) != int(item["slot"]):
                issues.append({"uid": uid, "kind": "moved",
                               "from": int(item["slot"]), "to": int(after_map[uid]),
                               "target": uid == target})
        for uid, slot in after_map.items():
            if uid not in known:
                issues.append({"uid": uid, "kind": "stranger",
                               "from": None, "to": slot, "target": False})
        return before, after, issues

    def session_diff(self, session_id):
        """管理员查看开柜前后逐格差异和待处理的库存问题。"""
        self._require_ledger()
        session = self.ledger.get_session(session_id)
        if session is None:
            raise ServiceError("会话 %s 不存在" % session_id)
        self._require_admin("review_session", target_uid=session["tag_uid"],
                            target_device="slot %d" % session["slot"])
        before, after, issues = self._reconcile_issues(session)
        slots = sorted({int(slot) for slot in before} | {int(slot) for slot in after})
        rows = []
        for slot in slots:
            b = before.get(str(slot))
            a = after.get(str(slot))
            if b is None and a is None:
                change = "未记录"
            elif b is None:
                change = "关柜后新出现"
            elif a is None:
                change = "关柜后未记录"
            elif b == a:
                change = "未变"
            elif b.get("state") == "tag" and a.get("state") == "empty":
                change = "已取走"
            elif b.get("state") == "empty" and a.get("state") == "tag":
                change = "新出现"
            else:
                change = "更换标签"
            rows.append({"slot": slot, "before": b, "after": a, "change": change})
        return {"session_id": session_id, "status": session["status"],
                "target_uid": session["tag_uid"], "slot": int(session["slot"]),
                "rows": rows, "issues": issues}

    def _normalize_adjustments(self, adjustments):
        out = []
        for raw in adjustments or []:
            if not isinstance(raw, dict):
                raise ServiceError("库存调整格式不正确")
            uid = str(raw.get("uid", "")).strip().upper()
            state = str(raw.get("status", "")).strip()
            if not uid or state not in ("missing", "borrowed", "in_stock", "hold"):
                raise ServiceError("库存调整须给出 UID 和 missing/borrowed/in_stock/hold")
            slot = raw.get("slot")
            out.append({"uid": uid, "status": state,
                        "slot": int(slot) if slot is not None else None})
        return out

    def _validate_reconcile(self, session, settle_target, adjustments):
        before, after, issues = self._reconcile_issues(session)
        if not after:
            return "还没有关柜后盘点结果，请先完成复盘"
        target = session["tag_uid"]
        target_present = any(
            state.get("state") == "tag" and state.get("uid") == target
            for state in after.values())
        adj = {item["uid"]: item for item in adjustments}

        if settle_target:
            if target_present:
                return "目标包装仍在柜内，不能按已交付结算"
            if target in adj and adj[target]["status"] != "borrowed":
                return "目标包装结算时不能登记为归位或缺失"
        elif not target_present:
            if target not in adj or adj[target]["status"] not in ("missing", "in_stock"):
                return "目标包装未读到，请先归位复盘或登记为缺失"

        unresolved = []
        for issue in issues:
            uid = issue["uid"]
            if uid == target:
                continue
            item = adj.get(uid)
            if issue["kind"] == "missing":
                if item is None or item["status"] not in ("missing", "borrowed"):
                    unresolved.append("%s 缺失" % uid)
            elif issue["kind"] == "moved":
                if item is None or item["status"] != "in_stock" \
                        or item.get("slot") != issue["to"]:
                    unresolved.append("%s 移到柜格 %s" % (uid, issue["to"]))
            elif issue["kind"] == "stranger":
                unresolved.append("%s 为未登记标签" % uid)
        if unresolved:
            return "仍有库存差异未登记：" + "；".join(unresolved)

        known = {item["uid"] for item in self.ledger.list_tag_items()}
        for item in adjustments:
            if item["uid"] not in known:
                return "标签 %s 不在台账，不能登记调整" % item["uid"]
            if item["status"] == "in_stock":
                slot = item.get("slot")
                if slot is None or int(slot) not in self.slots:
                    return "标签 %s 的归位柜格不合法" % item["uid"]
                for other in self.ledger.list_tag_items("in_stock"):
                    if int(other["slot"]) == int(slot) and other["uid"] != item["uid"]:
                        return "柜格 %s 已有在柜标签 %s" % (slot, other["uid"])
        return ""

    def reconcile_session(self, session_id, settle_target, note, adjustments=None,
                          source=None):
        """
        管理员核对结案：显示/校验逐格差异，登记缺失或错位后原子结案。

        settle_target 为 True 时只对原会话目标包装扣费；其他标签只登记库存
        状态，不追加金额。库存、会话、流水和审计在同一事务提交。
        """
        self._require_ledger()
        session = self.ledger.get_session(session_id)
        if session is None:
            raise ServiceError("会话 %s 不存在" % session_id)
        actor = self._require_admin("review_session", source,
                                    target_uid=session["tag_uid"],
                                    target_device="slot %d" % session["slot"],
                                    amount_cents=session["price"] if settle_target else 0)
        note = (note or "").strip()
        if not note:
            raise ServiceError("请填写核对理由")
        if session["status"] in ("settled", "cancelled"):
            return self._session_view(session)
        if session["status"] == "opening" and session["open_state"] == "none":
            raise ServiceError("该会话尚未发送开锁，请先取消或完成开柜")
        adjustments = self._normalize_adjustments(adjustments)
        problem = self._validate_reconcile(session, settle_target, adjustments)
        if problem:
            self._denied("review_session", source, problem, actor=actor,
                         target_uid=session["tag_uid"],
                         target_device="slot %d" % session["slot"],
                         amount_cents=session["price"] if settle_target else 0)
            raise ServiceError(problem)
        try:
            result, _operation_id = self.ledger.reconcile_session(
                session_id, actor, source or self.source, note, settle_target,
                adjustments)
        except ValueError as exc:
            raise ServiceError(str(exc)) from None
        return self._session_view(result)

    def list_sessions(self, statuses=None, limit=200):
        """列出领用会话。普通界面只用于恢复和复盘，不含其他卡台账。"""
        self._require_ledger()
        return [self._session_view(row)
                for row in self.ledger.list_sessions(statuses, limit=limit)]

    def get_session(self, session_id):
        self._require_ledger()
        session = self.ledger.get_session(session_id)
        return self._session_view(session) if session else None

    def resume_sessions(self):
        """
        启动时恢复未结束会话。

        与启动领用、关柜复盘共用同一把跨进程设备锁；设备正被占用时跳过本轮，
        避免取消另一进程正在执行的开柜。能证明开锁尚未发送的会话直接取消；
        已经进入发送阶段的会话保留占用并转入待核对，不自动补发开锁。
        """
        self._require_ledger()
        try:
            with self._device_session(require_transport=False, wait=0.2):
                recovered = []
                for session in self.ledger.unfinished_sessions():
                    if session["status"] != "opening":
                        continue
                    if session["open_state"] == "none":
                        recovered.append(self.ledger.cancel_session(
                            session["session_id"],
                            "程序重启：开锁尚未发送，取消并释放占用"))
                    else:
                        recovered.append(self.ledger.mark_session_review(
                            session["session_id"],
                            "程序重启后恢复：已进入发送阶段，需按实际柜况复盘",
                            open_state=session["open_state"]))
                return [self._session_view(row) for row in recovered]
        except ServiceError as exc:
            if "占用" in str(exc):
                return []
            raise

    def read_lf_account(self):
        """读取当前低频领用卡及本地账面余额，普通操作员可用。"""
        with self._device_session():
            result = self._read_lf_card()
        if result["state"] != lf.STATE_TAG:
            return {"state": result["state"], "uid": None, "detail": result["detail"]}
        uid = result["uid"]
        card = self.ledger.get_card(uid)
        return {"state": lf.STATE_TAG, "uid": uid, "detail": "", "card": card,
                "available": self.ledger.available_balance(uid) if card else None}

    def issue_lf_card(self, name, staff, init_balance=0, expected_uid=None, source=None):
        """管理员发低频领用卡。余额写本地库，重复发卡直接拒绝。"""
        actor = self._require_admin("issue_lf", source, amount_cents=init_balance)
        name = (name or "").strip()
        if not name:
            self._denied("issue_lf", source, "姓名为空", actor=actor,
                         amount_cents=init_balance)
            raise ServiceError("姓名不能为空")
        try:
            staff_bytes = (staff or "").encode("ascii")
        except UnicodeEncodeError:
            self._denied("issue_lf", source, "工号含非 ASCII 字符", actor=actor,
                         amount_cents=init_balance)
            raise ServiceError("工号只能使用 ASCII 字符") from None
        if not 1 <= len(staff_bytes) <= 8:
            self._denied("issue_lf", source, "工号长度不在 1 至 8 字节", actor=actor,
                         amount_cents=init_balance)
            raise ServiceError("工号长度须为 1 至 8 字节")
        if not isinstance(init_balance, int) or isinstance(init_balance, bool) \
                or not 0 <= init_balance <= MAX_LOCAL_BALANCE:
            self._denied("issue_lf", source, "初始金额超出范围", actor=actor,
                         amount_cents=init_balance)
            raise ServiceError("初始金额超出范围")

        with self._device_session():
            result = self._read_lf_card()
            if result["state"] != lf.STATE_TAG:
                raise ServiceError("未读到低频领用卡")
            uid = result["uid"]
            if expected_uid is not None and uid != expected_uid:
                self._denied("issue_lf", source, "确认后卡片已更换", actor=actor,
                             target_uid=uid, amount_cents=init_balance)
                raise ServiceError("卡片已更换，请重新读卡确认")
            if self.ledger.get_card(uid) is not None:
                self._denied("issue_lf", source, "该 UID 已登记", actor=actor,
                             target_uid=uid, amount_cents=init_balance)
                raise ServiceError("卡 %s 已登记，不能重复发卡" % uid)
            detail = "低频卡发卡，姓名 %s，工号 %s" % (name, staff)
            operation_id = self._start_audit(
                actor, "issue_lf", source, target_uid=uid,
                amount_cents=init_balance, balance_before=0,
                balance_after=init_balance, detail=detail)
            try:
                ledger_id = self.ledger.insert_lf_card(uid, staff, name,
                                                       init_balance, detail=detail)
            except sqlite3.IntegrityError:
                self.ledger.finish_audit(operation_id, "failed", "卡 %s 已登记" % uid)
                raise ServiceError("卡 %s 已登记，不能重复发卡" % uid) from None
            except Exception as exc:
                self.ledger.finish_audit(operation_id, "failed", "发卡失败：%s" % exc)
                raise ServiceError("发卡失败：%s" % exc) from None
            self.ledger.finish_audit(operation_id, "success", detail,
                                     balance_after=init_balance, ledger_id=ledger_id)
        return {"uid": uid, "name": name, "staff": staff, "balance": init_balance,
                "operation_id": operation_id, "ledger_id": ledger_id}

    def recharge_lf(self, amount, expected_uid=None, source=None):
        """管理员为低频卡充值，本地事务，写流水和管理员审计。"""
        actor = self._require_admin("topup_lf", source, amount_cents=amount)
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            self._denied("topup_lf", source, "充值金额必须大于 0", actor=actor,
                         amount_cents=amount)
            raise ServiceError("充值金额必须大于 0")

        with self._device_session():
            result = self._read_lf_card()
            if result["state"] != lf.STATE_TAG:
                raise ServiceError("未读到低频领用卡")
            uid = result["uid"]
            if expected_uid is not None and uid != expected_uid:
                self._denied("topup_lf", source, "确认后卡片已更换", actor=actor,
                             target_uid=uid, amount_cents=amount)
                raise ServiceError("卡片已更换，请重新读卡确认")
            card = self.ledger.get_card(uid)
            if card is None:
                self._denied("topup_lf", source, "卡未登记", actor=actor,
                             target_uid=uid, amount_cents=amount)
                raise ServiceError("卡 %s 未登记" % uid)
            if card["kind"] != "lf":
                self._denied("topup_lf", source, "历史高频卡不进入低频账户",
                             actor=actor, target_uid=uid, amount_cents=amount)
                raise ServiceError("卡 %s 是历史高频卡，低频充值只面向低频领用卡" % uid)
            if not card["enabled"]:
                self._denied("topup_lf", source, "卡已停用", actor=actor,
                             target_uid=uid, amount_cents=amount)
                raise ServiceError("卡 %s 已停用" % uid)

            operation_id = self._start_audit(
                actor, "topup_lf", source, target_uid=uid, amount_cents=amount,
                balance_before=card["balance"], balance_after=card["balance"] + amount,
                detail="低频卡充值 %s" % money(amount))
            try:
                before, after, ledger_id = self.ledger.topup_lf(uid, amount)
            except ValueError as exc:
                self.ledger.finish_audit(operation_id, "failed", str(exc))
                raise ServiceError(str(exc)) from None
            self.ledger.finish_audit(
                operation_id, "success",
                "低频卡充值 %s，余额 %s → %s" % (money(amount), money(before),
                                                 money(after)),
                balance_after=after, ledger_id=ledger_id)
        return {"uid": uid, "amount": amount, "balance": after,
                "operation_id": operation_id, "ledger_id": ledger_id}

    # ---------------------------------------------------------------- 标签入库
    def preview_slot(self, slot, source=None):
        """管理员按柜格读标签，用于入库预览。"""
        self._require_admin("bind_tag", source, target_device="slot %d" % slot)
        if int(slot) not in self.slots:
            raise ServiceError("柜格 %s 未在配置的通道内" % slot)
        with self._device_session():
            return self._slot_uid(int(slot))

    def bind_tag(self, goods_id, slot, expected_uid=None, source=None):
        """管理员把柜格内实际读到的标签绑定到耗材目录。"""
        actor = self._require_admin("bind_tag", source, target_device="slot %d" % slot)
        goods = self.ledger.get_goods(goods_id)
        if goods is None:
            self._denied("bind_tag", source, "耗材不存在", actor=actor,
                         target_device="slot %d" % slot)
            raise ServiceError("耗材 %s 不存在" % goods_id)
        if int(slot) not in self.slots:
            self._denied("bind_tag", source, "柜格不在配置通道内", actor=actor,
                         target_device="slot %d" % slot)
            raise ServiceError("柜格 %s 未在配置的通道内" % slot)

        with self._device_session():
            if self.ledger.has_unfinished_session(cabinet="main"):
                self._denied("bind_tag", source, "柜子有未结束的领用会话",
                             actor=actor, target_device="slot %d" % slot)
                raise ServiceError("柜子有未结束的领用会话，不能入库或更换柜格绑定")
            result = self._slot_uid(int(slot))
            if result["state"] != "tag":
                raise ServiceError("柜格 %s 未读到标签（%s）"
                                   % (slot, result.get("detail") or "空" ))
            uid = result["uid"]
            if expected_uid is not None and uid != expected_uid:
                self._denied("bind_tag", source, "确认后柜格标签已更换", actor=actor,
                             target_uid=uid, target_device="slot %d" % slot)
                raise ServiceError("柜格标签已更换，请重新读取")
            if self.ledger.get_tag_item(uid) is not None:
                self._denied("bind_tag", source, "标签已绑定", actor=actor,
                             target_uid=uid, target_device="slot %d" % slot)
                raise ServiceError("标签 %s 已绑定，不能重复入库" % uid)
            for item in self.ledger.list_tag_items("in_stock"):
                if int(item["slot"]) == int(slot):
                    self._denied("bind_tag", source, "柜格已有在柜标签", actor=actor,
                                 target_uid=uid, target_device="slot %d" % slot)
                    raise ServiceError("柜格 %s 已绑定标签 %s" % (slot, item["uid"]))

            detail = "标签入库：%s，柜格 %s，耗材 %s" % (uid, slot, goods["name"])
            operation_id = self._start_audit(
                actor, "bind_tag", source, target_uid=uid,
                target_device="slot %d" % slot, amount_cents=goods["price"],
                detail=detail)
            try:
                self.ledger.insert_tag_item(uid, goods_id, slot, actor)
            except sqlite3.IntegrityError:
                self.ledger.finish_audit(operation_id, "failed", "标签或柜格已占用")
                raise ServiceError("标签 %s 已绑定或柜格 %s 已被占用"
                                   % (uid, slot)) from None
            except Exception as exc:
                self.ledger.finish_audit(operation_id, "failed", "入库失败：%s" % exc)
                raise ServiceError("标签入库失败：%s" % exc) from None

            snapshot, snap_detail, _last = self._trusted_snapshot()
            if snapshot is not None:
                self.ledger.set_meta("inventory_snapshot",
                                     json.dumps(snapshot, ensure_ascii=False))
                note = detail
            else:
                note = detail + "；盘点暂不稳定：%s" % snap_detail
            self.ledger.finish_audit(operation_id, "success", note)
        return {"uid": uid, "slot": int(slot), "goods_id": goods_id,
                "goods": goods["name"], "price": goods["price"],
                "trusted": snapshot is not None, "snapshot": snapshot,
                "detail": snap_detail, "operation_id": operation_id}

    def delete_tag(self, item, source=None):
        actor = self._require_admin("delete_tag", source, target_uid=item["uid"])
        self._require_ledger()
        with self._device_session(require_transport=False):
            try:
                return self.ledger.delete_tag_item(item, actor, source or self.source)
            except ValueError as exc:
                raise ServiceError(str(exc)) from None

    def return_tag(self, uid, slot, reason, source=None):
        """复扫确认原包装已放回指定柜格，只恢复库存。"""
        uid = uid.strip().upper()
        actor = self._require_admin("return_tag", source, target_uid=uid,
                                    target_device=f"slot {slot}")
        self._require_ledger()
        reason = reason.strip()
        if not reason:
            raise ServiceError("请填写退回原因")
        if slot not in self.slots:
            raise ServiceError(f"柜格 {slot} 未在配置的通道内")

        with self._device_session():
            if self.ledger.has_unfinished_session(cabinet="main"):
                raise ServiceError("柜子有未结束的领用会话，不能退回入库")
            item = self.ledger.get_tag_item(uid)
            if item is None or item["status"] != "borrowed":
                raise ServiceError("只有已领用的包装可以退回入库")
            snapshot, detail, _ = self._trusted_snapshot()
            if snapshot is None:
                raise ServiceError(f"退回盘点不稳定：{detail}")
            reading = self._slot_state(snapshot, slot)
            if reading != {"state": "tag", "uid": uid}:
                actual = reading.get("uid") if reading else None
                raise ServiceError(f"柜格 {slot} 应读到 {uid}，实际为 {actual or '空柜格'}")
            try:
                operation_id = self.ledger.return_tag_item(
                    uid, slot, actor, source or self.source, reason,
                    json.dumps(snapshot, ensure_ascii=False))
            except ValueError as exc:
                raise ServiceError(str(exc)) from None
        return operation_id

    def list_tag_items(self):
        """管理员查看柜内标签台账。"""
        self._require_view()
        return self.ledger.list_tag_items()

    def set_card_enabled(self, uid, enabled, source=None):
        """管理员启用或停用已登记卡，只改台账状态。"""
        action = "enable_card" if enabled else "disable_card"
        actor = self._require_admin(action, source, target_uid=uid)
        card = self.ledger.get_card(uid)
        if card is None:
            self._denied(action, source, "卡未登记", actor=actor, target_uid=uid)
            raise ServiceError("卡 %s 未登记" % uid)
        detail = "%s → %s，卡种 %s，账面余额 %s" % (
            "启用" if card["enabled"] else "停用",
            "启用" if enabled else "停用",
            "低频领用卡" if card["kind"] == "lf" else "历史高频卡",
            money(card["balance"]))
        operation_id = self._start_audit(
            actor, action, source, target_uid=uid,
            balance_before=card["balance"], balance_after=card["balance"],
            detail=detail)
        try:
            result = self.ledger.set_card_enabled(uid, enabled)
            if result is None:
                raise ServiceError("卡 %s 已被删除，请刷新卡台账" % uid)
        except Exception as exc:
            self.ledger.finish_audit(operation_id, "failed", "更新台账失败：%s" % exc)
            raise ServiceError("更新卡片状态失败：%s" % exc) from None
        self.ledger.finish_audit(
            operation_id, "success",
            "%s；状态 %d → %d" % (detail, result["before"], result["after"]),
            balance_after=card["balance"])
        return {"operation_id": operation_id, "uid": uid,
                "before": result["before"], "after": result["after"]}

    def delete_card(self, uid, source=None):
        actor = self._require_admin("delete_card", source, target_uid=uid)
        self._require_ledger()
        with self._device_session(require_transport=False):
            try:
                return self.ledger.delete_card(uid, actor, source or self.source)
            except ValueError as exc:
                raise ServiceError(str(exc)) from None

    def lock_set_hold(self, slave, hold_ms, source=None):
        actor = self._require_admin("set_hold", source, target_device=slave)
        if not 100 <= int(hold_ms) <= 60000:
            self._denied("set_hold", source, "开锁时长超出 100 至 60000 毫秒",
                         actor=actor, target_device=slave)
            raise ServiceError("开锁时长取值范围 100 至 60000 毫秒")
        with self._device_session():
            operation_id = self._start_audit(
                actor, "set_hold", source, target_device=slave,
                detail="开锁时长 → %d ms" % hold_ms)
            try:
                self._lock_xfer(lp.build_write(slave, 0x0080, [hold_ms]), slave)
                self.lock_hold_ms = int(hold_ms)
            except Exception as exc:
                self.ledger.finish_audit(operation_id, "failed", "写入开锁时长失败：%s" % exc)
                raise ServiceError("写入开锁时长失败：%s" % exc) from None
            self.ledger.finish_audit(operation_id, "success", "开锁时长 %d ms" % hold_ms)
            return {"operation_id": operation_id}

    def lock_reset_count(self, slave, source=None):
        actor = self._require_admin("reset_count", source, target_device=slave)
        with self._device_session():
            operation_id = self._start_audit(
                actor, "reset_count", source, target_device=slave, detail="清零开锁计数")
            try:
                self._lock_xfer(lp.build_write(slave, 0x0081, [0]), slave)
            except Exception as exc:
                self.ledger.finish_audit(operation_id, "failed", "清零计数失败：%s" % exc)
                raise ServiceError("清零计数失败：%s" % exc) from None
            self.ledger.finish_audit(operation_id, "success", "开锁计数已清零")
            return {"operation_id": operation_id}

    # ---------------------------------------------------------------- 受保护查询
    def list_cards(self):
        self._require_view()
        return self.ledger.list_cards()

    def list_ledger(self, limit=200):
        self._require_view()
        return self.ledger.list_ledger(limit=limit)

    def delete_ledger_entry(self, ledger_id, source=None):
        actor = self._require_admin("delete_ledger", source)
        self._require_ledger()
        try:
            return self.ledger.delete_ledger_entry(ledger_id, actor, source or self.source)
        except ValueError as exc:
            raise ServiceError(str(exc)) from None

    def summary(self):
        self._require_view()
        return self.ledger.summary()

    def list_audit(self, limit=200):
        self._require_view()
        return self.ledger.list_audit(limit=limit)

    def pending_audits(self):
        self._require_view()
        return self.ledger.pending_audits()

    def export_csv(self, path, source=None):
        actor = self._require_admin("export", source)
        operation_id = self._start_audit(
            actor, "export", source, detail="导出到 %s" % path)
        try:
            count = self.ledger.export_csv(path)
        except Exception as exc:
            self.ledger.finish_audit(operation_id, "failed", "导出失败：%s" % exc)
            raise ServiceError("导出失败：%s" % exc) from None
        self.ledger.finish_audit(operation_id, "success", "导出 %d 条到 %s" % (count, path))
        return {"operation_id": operation_id, "count": count}

    # ---------------------------------------------------------------- 待核对
    def reconcile(self, operation_id, executed=None, source=None):
        """按原操作编号核对手动开门结果。"""
        self._require_ledger()
        record = self.ledger.get_audit(operation_id)
        if record is None:
            raise ServiceError("操作编号不存在")
        actor = self._require_admin(
            "reconcile", source, target_uid=record["target_uid"],
            target_device=record["target_device"])
        if record["status"] not in ("pending", "unknown"):
            raise ServiceError("该操作不需要核对")

        if record["action"] == "manual_open":
            if executed is None:
                raise ServiceError("手动开门需管理员现场确认结果")
            status = "reconciled" if executed else "failed"
            detail = ("核对（%s）：管理员确认已执行开门" % actor if executed
                      else "核对（%s）：管理员确认未执行开门" % actor)
            self.ledger.resolve_audit(operation_id, status, detail)
            return {"operation_id": operation_id, "status": status}

        raise ServiceError("该操作类型不支持核对")

    # ---------------------------------------------------------------- 状态
    def status_text(self):
        if self.ledger is None:
            raise ServiceError("本地台账未打开")
        out = ["传输：%s" % (self.t.name if self.t is not None else "未连接")]
        try:
            self._require_transport()
            out.append("高频节点：%s" % self.ping_hf())
        except Exception as exc:
            out.append("高频节点：异常 %s" % exc)
        try:
            self._require_lf()
            state = self.ping_lf()
            out.append("低频节点：%s" % ("在线，已读到卡" if state == lf.STATE_TAG
                                        else "在线，当前无卡"))
        except Exception as exc:
            out.append("低频节点：异常 %s" % exc)
        try:
            self._require_transport()
            cfg = self.lock_config(0x0C)
            out.append("门禁节点：开锁 %d ms，已开 %d 次" % (cfg["hold_ms"], cfg["count"]))
        except Exception as exc:
            out.append("门禁节点：异常 %s" % exc)
        if self.auth is not None and self.auth.is_admin():
            s = self.ledger.summary()
            out.append("流水：共 %d 条，成功 %d，失败 %d，累计消费 %d 分"
                       % (s["total"], s["ok"], s["fail"], s["spent"]))
        return "\n".join(out)
