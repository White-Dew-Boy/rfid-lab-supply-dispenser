# -*- coding: utf-8 -*-
"""
业务层：把两个节点、本地库与界面串起来

一层一件事
  Transport  只管字节收发，支持串口（USB 转串口线）和 WiFi（TCP 透传）
  Service    只管业务动作：读卡、扣款开锁、充值、发卡、改配置
  UI / CLI   只管呈现

权限约束
  读卡、查余额和领用对普通操作员开放。充值、发卡、卡片启停、门禁写操作、
  完整台账查询和导出都要求有效管理员会话，校验在服务层完成。
  钱包写入和开锁是内部方法，只由受控业务流程调用。

扣款与开锁分两条链路，先扣款成功再开锁，扣款失败绝不开锁。
"""

from contextlib import contextmanager
import json
import os
import threading
import time
import uuid

import lock_proto as lp
import rfid_proto as rp
from auth import AuthError
from db import money

try:
    import msvcrt
except ImportError:                                  # pragma: no cover - 非 Windows
    msvcrt = None
try:
    import fcntl
except ImportError:                                  # pragma: no cover - Windows
    fcntl = None

MAX_BALANCE = 0x7FFFFFFF


class SerialTransport:
    """真机传输。两个节点各占一条串口，波特率 9600-8-N-1。"""

    def __init__(self, port_hf, port_lock, baud=9600, timeout=0.6):
        self.port_hf = port_hf
        self.port_lock = port_lock
        self.baud = baud
        self.timeout = timeout
        self.sp = None
        self.sl = None
        self.name = "%s / %s" % (port_hf, port_lock)

    def open(self):
        import serial
        self.sp = serial.Serial(self.port_hf, self.baud, timeout=self.timeout)
        self.sl = serial.Serial(self.port_lock, self.baud, timeout=self.timeout)
        return True

    def close(self):
        for p in (self.sp, self.sl):
            if p is not None:
                p.close()
        self.sp = None
        self.sl = None

    def _xfer(self, port, frame, expect_min):
        port.reset_input_buffer()
        port.write(frame)
        port.flush()
        buf = bytearray()
        deadline = time.time() + self.timeout * 4
        while time.time() < deadline:
            chunk = port.read(256)
            if chunk:
                buf += chunk
                if len(buf) >= expect_min:
                    break
            else:
                if buf:
                    break
        return bytes(buf)

    def xfer_hf(self, frame):
        return self._xfer(self.sp, frame, 10)

    def xfer_lock(self, frame):
        return self._xfer(self.sl, frame, 8)


class ServiceError(Exception):
    pass


class ProfileIncomplete(ServiceError):
    """发卡恢复时块 5 缺失或不一致，需要管理员确认补写。"""


class Service:
    def __init__(self, transport, ledger, auth=None, source="gui"):
        self.t = transport
        self.ledger = ledger
        self.auth = auth
        self.source = source
        self.current = None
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
    def _request_card(self):
        r = self.t.xfer_hf(rp.build(rp.CMD_REQUEST, bytes([0x52])))
        cmd, status, _, _ = rp.parse(r)
        if cmd != rp.CMD_REQUEST:
            raise ServiceError("寻卡应答的命令码不匹配")
        return status

    def ping_hf(self):
        status = self._request_card()
        if status in (13, 20):  # 无卡或寻卡失败，应答本身有效。
            return False
        if status != 0:
            raise ServiceError(rp.fault_text(status))
        return True

    def read_uid(self):
        """
        寻卡、防冲突、选卡，返回 4 字节 UID 的大写十六进制串。

        选卡必须做：卡片只有收到含自身 UID 的 SELECT 后进入激活状态，
        此后才接受认证与读写。缺这一步认证会返回 FAULT22。
        """
        self._require_transport()
        st = self._request_card()
        if st != 0:
            raise ServiceError("寻卡失败：%s" % rp.fault_text(st))

        r = self.t.xfer_hf(rp.build(rp.CMD_ANTICOLL))
        cmd, st, data, _ = rp.parse(r)
        if st != 0:
            raise ServiceError("防冲突失败：%s" % rp.fault_text(st))
        uid = bytes(data[:4])

        r = self.t.xfer_hf(rp.build(rp.CMD_SELECT, uid))
        cmd, st, data, _ = rp.parse(r)
        if st != 0:
            raise ServiceError("选卡失败：%s" % rp.fault_text(st))
        return uid.hex().upper()

    def read_wallet(self, block=4):
        """
        读钱包。应答数据区为 16 字节值块在前、4 字节余额在后。

        固件 ComWalletRead 把块内容留在 g_cReceBuf[0..15]，
        再把余额写到 g_cReceBuf[16..19]，然后 AnswerOk(g_cReceBuf, 20)。
        AnswerOk 会先发 1 字节状态位，而 rp.parse 已经剥掉状态位，
        因此 data 直接就是 20 字节：前 16 是块，后 4 是余额。
        """
        self._require_transport()
        r = self.t.xfer_hf(rp.build(rp.CMD_READ, bytes([block])))
        cmd, st, data, _ = rp.parse(r)
        if st != 0:
            raise ServiceError("读钱包失败：%s" % rp.fault_text(st))
        if len(data) < 20:
            raise ServiceError("读钱包应答只有 %d 字节" % len(data))
        block_bytes = data[:16]
        balance = rp.from_u32(data[16:20])
        if not rp.value_block_ok(block_bytes, block):
            raise ServiceError("块 %d 不是合法值块" % block)
        return balance, block_bytes

    def read_card(self, block=4, allow_uninitialized=False):
        """
        寻卡、选卡并读取余额，整个过程持有设备锁。

        GUI 与 CLI 的预读都走这里，避免写卡流程占用节点时另一个进程
        仍然发送寻卡、防冲突和选卡帧。空白卡可选返回余额为空。
        """
        with self._device_session():
            uid = self.read_uid()
            try:
                balance, block_bytes = self.read_wallet(block)
            except ServiceError as exc:
                if allow_uninitialized and "值块" in str(exc):
                    return {"uid": uid, "balance": None, "block": None}
                raise
            return {"uid": uid, "balance": balance, "block": block_bytes}

    def health_check(self, slave=0x0C):
        """
        只读探测两个节点是否仍然可通信。

        只发寻卡帧和读门禁配置，不做防冲突与选卡，不改变当前卡片状态。
        与业务写操作共用设备锁；节点被其他进程占用时返回 busy。
        """
        result = {"hf": False, "lock": False, "busy": False,
                  "hf_detail": "", "lock_detail": ""}
        try:
            with self._device_session(wait=0.2):
                try:
                    status = self._request_card()
                    result["hf"] = True
                    result["hf_detail"] = rp.fault_text(status)
                except Exception as exc:
                    result["hf_detail"] = str(exc)
                try:
                    cfg = self.lock_config(slave, tries=1)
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

    def _read_block(self, block):
        r = self.t.xfer_hf(rp.build(rp.CMD_READ_BLOCK, bytes([block])))
        cmd, st, data, _ = rp.parse(r)
        if st != 0:
            raise ServiceError("读块 %d 失败：%s" % (block, rp.fault_text(st)))
        if len(data) < 16:
            raise ServiceError("读块 %d 应答只有 %d 字节" % (block, len(data)))
        return bytes(data[:16])

    @staticmethod
    def _profile_matches(block5, staff):
        if len(block5) < 10:
            return False
        if block5[0] != 1 or block5[1] != 1:
            return False
        expected = staff.encode("ascii")[:8].ljust(8, b"0")
        return block5[2:10] == expected

    def _pay(self, block, amount):
        r = self.t.xfer_hf(rp.build(rp.CMD_PAY, bytes([block]) + rp.u32(amount)))
        cmd, st, data, _ = rp.parse(r)
        if st != 0:
            raise ServiceError(rp.fault_text(st))
        return rp.from_u32(data) if len(data) >= 4 else 0

    def _topup(self, block, amount):
        r = self.t.xfer_hf(rp.build(rp.CMD_TOP, bytes([block]) + rp.u32(amount)))
        cmd, st, data, _ = rp.parse(r)
        if st != 0:
            raise ServiceError(rp.fault_text(st))
        return rp.from_u32(data) if len(data) >= 4 else 0

    def _init_wallet(self, block, amount):
        r = self.t.xfer_hf(rp.build(rp.CMD_INIT, bytes([block]) + rp.u32(amount)))
        cmd, st, data, _ = rp.parse(r)
        if st != 0:
            raise ServiceError(rp.fault_text(st))

    def _write_profile(self, block, permission, card_type, staff):
        staff_bytes = staff.encode("ascii")[:8].ljust(8, b"0")
        payload = bytes([block, permission, card_type]) + staff_bytes
        r = self.t.xfer_hf(rp.build(rp.CMD_PROFILE, payload))
        cmd, st, data, _ = rp.parse(r)
        if st != 0:
            raise ServiceError(rp.fault_text(st))

    # ---------------------------------------------------------------- 门禁
    def _lock_xfer(self, frame, slave, tries=3):
        """
        门禁收发带重试。固件在继电器动作期间主循环被延时占用，
        此间到达的帧不被处理，因此单次超时属正常，重发即可。

        开锁帧可能重复触发继电器，调用方对开锁只允许一次发送。
        """
        last = None
        for attempt in range(tries):
            r = self.t.xfer_lock(frame)
            try:
                return lp.parse_response(r, expect_slave=slave)
            except ValueError as exc:
                last = exc
                if attempt + 1 < tries:
                    time.sleep(0.8)
        raise last

    def lock_config(self, slave, tries=3):
        self._require_transport()
        _, function, data = self._lock_xfer(lp.build_read(slave, 0x0080, 3), slave, tries=tries)
        if function != 0x03 or len(data) != 6:
            raise ServiceError("门禁配置应答的功能码或数据长度不匹配")
        vals = lp.regs_from_bytes(data)
        return {"hold_ms": vals[0], "count": vals[1], "version": vals[2]}

    def _open_gate(self, slave):
        """
        发一次开锁指令，再读配置。开锁不自动重发，避免重复触发继电器。

        读配置放在开锁之后。开锁本身会占住固件主循环一个完整时长，
        先读再开会让下一次领用的读配置撞上尚未结束的动作。
        """
        self._lock_xfer(lp.build_unlock(slave), slave, tries=1)
        cfg = self.lock_config(slave)
        return {"hold_ms": cfg["hold_ms"], "count": cfg["count"]}

    def manual_open_gate(self, slave=0x0C, source=None):
        """管理员手动开门。与领用后的自动开锁分开审计。"""
        actor = self._require_admin("manual_open", source, target_device=slave)
        with self._device_session():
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

    # ---------------------------------------------------------------- 业务流程
    def borrow(self, goods_id, slave=0x0C, block=4):
        """
        借出一次。顺序固定：读卡、查台账、查余额、扣款、开锁、记账。

        普通操作员可用。扣款成功后才发开锁，开锁失败只记账不退款。
        """
        self._require_ledger()
        with self._device_session():
            uid = self.read_uid()
            card = self.ledger.get_card(uid)
            if card is None:
                self.ledger.add_ledger(uid, "borrow", 0, 0, 99, "卡未登记")
                raise ServiceError("卡 %s 未登记，请先在管理页发卡" % uid)
            if not card["enabled"]:
                self.ledger.add_ledger(uid, "borrow", 0, 0, 98, "卡已停用")
                raise ServiceError("卡 %s 已停用" % uid)
            if self.ledger.has_open_write(uid):
                self.ledger.add_ledger(uid, "borrow", 0, 0, 96, "存在待核对写入")
                raise ServiceError("卡 %s 存在待核对写入，暂停余额变更" % uid)

            goods = None
            for g in self.ledger.list_goods(only_enabled=False):
                if g["id"] == goods_id:
                    goods = g
                    break
            if goods is None:
                raise ServiceError("商品 %d 不存在" % goods_id)

            balance, _ = self.read_wallet(block)
            if balance < goods["price"]:
                required = money(goods["price"])
                self.ledger.add_ledger(uid, "borrow", goods["price"], balance, 25,
                                       f"余额不足，需 {required}")
                raise ServiceError(f"余额不足：余额 {money(balance)}，需 {required}")

            new_balance = self._pay(block, goods["price"])

            try:
                hold = self._open_gate(slave)["hold_ms"]
                self.ledger.add_ledger(uid, "borrow", goods["price"], new_balance, 0,
                                       "%s，开锁 %d ms" % (goods["name"], hold))
            except Exception as exc:
                self.ledger.add_ledger(uid, "borrow", goods["price"], new_balance, 97,
                                       "已扣款但开锁失败：%s" % exc)
                raise ServiceError(f"已扣款 {money(goods['price'])}，但开锁失败：{exc}") from None

            return {"uid": uid, "goods": goods["name"], "paid": goods["price"],
                    "balance": new_balance, "hold_ms": hold}

    def recharge(self, amount, slave=0x0C, block=4, expected_uid=None,
                 expected_balance=None, source=None):
        """管理员充值。只接受已登记且启用的卡，写卡前重新核对 UID。"""
        actor = self._require_admin("topup", source, amount_cents=amount)
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            self._denied("topup", source, "充值金额必须大于 0", actor=actor,
                         amount_cents=amount)
            raise ServiceError("充值金额必须大于 0")

        with self._device_session():
            uid = self.read_uid()
            if expected_uid is not None and uid != expected_uid:
                self._denied("topup", source, "确认后卡片已更换", actor=actor,
                             target_uid=uid, amount_cents=amount)
                raise ServiceError("卡片已更换，请重新读卡确认")
            card = self.ledger.get_card(uid)
            if card is None:
                self._denied("topup", source, "卡未登记", actor=actor,
                             target_uid=uid, amount_cents=amount)
                raise ServiceError("卡 %s 未登记" % uid)
            if not card["enabled"]:
                self._denied("topup", source, "卡已停用", actor=actor,
                             target_uid=uid, amount_cents=amount)
                raise ServiceError("卡 %s 已停用" % uid)
            if self.ledger.has_open_write(uid):
                self._denied("topup", source, "该卡存在待核对写入", actor=actor,
                             target_uid=uid, amount_cents=amount)
                raise ServiceError("卡 %s 存在待核对写入，暂停充值" % uid)

            balance_before, _ = self.read_wallet(block)
            if expected_balance is not None and balance_before != expected_balance:
                self._denied("topup", source, "确认后余额已变化", actor=actor,
                             target_uid=uid, amount_cents=amount)
                raise ServiceError("卡片余额已变化，请重新读卡确认")
            new_balance = balance_before + amount
            if new_balance > MAX_BALANCE:
                self._denied("topup", source, "充值后余额超出设备范围", actor=actor,
                             target_uid=uid, amount_cents=amount)
                raise ServiceError("充值后余额超出设备支持范围")

            operation_id = self._start_audit(
                actor, "topup", source, target_uid=uid, amount_cents=amount,
                balance_before=balance_before, balance_after=new_balance,
                detail="充值 %s" % money(amount))

            try:
                self._topup(block, amount)
            except Exception as exc:
                self._mark_unknown(operation_id, "充值指令后未收到有效应答：%s" % exc)
                raise ServiceError(
                    "充值结果待核对，请勿重复提交（操作 %s）：%s" % (operation_id, exc)) from None

            try:
                actual, _ = self.read_wallet(block)
            except Exception as exc:
                self._mark_unknown(operation_id, "写入后回读失败：%s" % exc)
                raise ServiceError(
                    "充值已发送但回读失败，结果待核对（操作 %s）：%s"
                    % (operation_id, exc)) from None
            if actual != new_balance:
                self._mark_unknown(
                    operation_id, "回读余额 %d 分与预计 %d 分不符" % (actual, new_balance))
                raise ServiceError(
                    "充值结果待核对，请勿重复提交（操作 %s）" % operation_id)

            try:
                ledger_id = self.ledger.commit_topup(
                    operation_id, uid, amount, actual, detail="充值")
            except Exception as exc:
                self._mark_unknown(operation_id, "钱包已写入但台账提交失败：%s" % exc)
                raise ServiceError(
                    "钱包已写入，台账提交失败；请暂停对该卡的写入并按操作 %s 核对"
                    % operation_id) from None

            return {"uid": uid, "amount": amount, "balance": actual,
                    "operation_id": operation_id, "ledger_id": ledger_id}

    def issue(self, name, staff, init_balance=0, block=4, expected_uid=None, source=None):
        """管理员发卡。只允许新增，新卡固定为普通卡。"""
        actor = self._require_admin("issue", source, amount_cents=init_balance)
        name = (name or "").strip()
        if not name:
            self._denied("issue", source, "姓名为空", actor=actor,
                         amount_cents=init_balance)
            raise ServiceError("姓名不能为空")
        try:
            staff_bytes = (staff or "").encode("ascii")
        except UnicodeEncodeError:
            self._denied("issue", source, "工号含非 ASCII 字符", actor=actor,
                         amount_cents=init_balance)
            raise ServiceError("工号只能使用 ASCII 字符") from None
        if not 1 <= len(staff_bytes) <= 8:
            self._denied("issue", source, "工号长度不在 1 至 8 字节", actor=actor,
                         amount_cents=init_balance)
            raise ServiceError("工号长度须为 1 至 8 字节")
        if not isinstance(init_balance, int) or isinstance(init_balance, bool) \
                or not 0 <= init_balance <= MAX_BALANCE:
            self._denied("issue", source, "初始金额超出范围", actor=actor,
                         amount_cents=init_balance)
            raise ServiceError("初始金额超出设备支持范围")

        detail = json.dumps({"name": name, "staff": staff, "message": "发卡"},
                            ensure_ascii=False)

        def issue_detail(message):
            return json.dumps({"name": name, "staff": staff, "message": message},
                              ensure_ascii=False)

        with self._device_session():
            uid = self.read_uid()
            if expected_uid is not None and uid != expected_uid:
                self._denied("issue", source, "确认后卡片已更换", actor=actor,
                             target_uid=uid, amount_cents=init_balance)
                raise ServiceError("卡片已更换，请重新读卡确认")
            if self.ledger.get_card(uid) is not None:
                self._denied("issue", source, "该 UID 已登记", actor=actor,
                             target_uid=uid, amount_cents=init_balance)
                raise ServiceError("卡 %s 已登记，不能重复发卡" % uid)
            if self.ledger.has_open_write(uid):
                self._denied("issue", source, "该 UID 存在待核对写入", actor=actor,
                             target_uid=uid, amount_cents=init_balance)
                raise ServiceError("卡 %s 存在待核对写入，请先核对" % uid)

            operation_id = self._start_audit(
                actor, "issue", source, target_uid=uid, amount_cents=init_balance,
                balance_before=0, balance_after=init_balance, detail=detail)

            try:
                self._init_wallet(block, init_balance)
                self._write_profile(5, 1, 1, staff)
            except Exception as exc:
                self._mark_unknown(operation_id, issue_detail("发卡写入中断：%s" % exc))
                raise ServiceError(
                    "发卡写入未完成，结果待核对（操作 %s）：%s"
                    % (operation_id, exc)) from None

            try:
                actual, _ = self.read_wallet(block)
            except Exception as exc:
                self._mark_unknown(operation_id, issue_detail("发卡后回读钱包失败：%s" % exc))
                raise ServiceError(
                    "发卡已写入但回读失败，结果待核对（操作 %s）" % operation_id) from None
            if actual != init_balance:
                self._mark_unknown(
                    operation_id,
                    issue_detail("回读余额 %d 分与初始 %d 分不符"
                                 % (actual, init_balance)))
                raise ServiceError(
                    "发卡结果待核对，请勿重复提交（操作 %s）" % operation_id)

            try:
                ledger_id = self.ledger.commit_issue(
                    operation_id, uid, staff, name, init_balance, actual, detail=detail)
            except Exception as exc:
                self._mark_unknown(
                    operation_id, issue_detail("钱包已写入但台账登记失败：%s" % exc))
                raise ServiceError(
                    "钱包已写入，台账登记失败；请暂停对该卡的写入并按操作 %s 核对"
                    % operation_id) from None

            return {"uid": uid, "staff": staff, "name": name, "balance": actual,
                    "operation_id": operation_id, "ledger_id": ledger_id}

    def set_card_enabled(self, uid, enabled, source=None):
        """管理员启用或停用已登记卡，只改台账状态。"""
        action = "enable_card" if enabled else "disable_card"
        actor = self._require_admin(action, source, target_uid=uid)
        card = self.ledger.get_card(uid)
        if card is None:
            self._denied(action, source, "卡未登记", actor=actor, target_uid=uid)
            raise ServiceError("卡 %s 未登记" % uid)
        operation_id = self._start_audit(
            actor, action, source, target_uid=uid,
            detail="%s → %s" % ("启用" if card["enabled"] else "停用",
                                "启用" if enabled else "停用"))
        try:
            result = self.ledger.set_card_enabled(uid, enabled)
            if result is None:
                raise ServiceError("卡 %s 已被删除，请刷新卡台账" % uid)
        except Exception as exc:
            self.ledger.finish_audit(operation_id, "failed", "更新台账失败：%s" % exc)
            raise ServiceError("更新卡片状态失败：%s" % exc) from None
        self.ledger.finish_audit(
            operation_id, "success",
            "状态 %d → %d" % (result["before"], result["after"]))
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
    def reconcile(self, operation_id, executed=None, rewrite_profile=False, source=None):
        """按原操作编号核对可能已执行的充值、发卡或手动开门。"""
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

        with self._device_session():
            uid = self.read_uid()
            if uid != record["target_uid"]:
                raise ServiceError("当前卡与操作编号的目标卡不一致")
            balance, _ = self.read_wallet()

            if record["action"] == "topup":
                expected = record["balance_after"]
                before = record["balance_before"]
                amount = record["amount_cents"] or 0
                if expected is not None and balance == expected:
                    self.ledger.commit_topup(
                        operation_id, uid, amount, balance,
                        detail="充值（核对：%s）" % actor, status="reconciled")
                    return {"operation_id": operation_id, "status": "reconciled",
                            "balance": balance}
                if before is not None and balance == before:
                    self.ledger.resolve_audit(
                        operation_id, "failed",
                        "核对（%s）：设备余额未变化，充值未执行" % actor,
                        balance_after=balance)
                    return {"operation_id": operation_id, "status": "failed",
                            "balance": balance}
                self.ledger.finish_audit(
                    operation_id, "unknown", "核对（%s）：余额既非操作前也非预计值" % actor,
                    finished=False)
                raise ServiceError("余额与操作前后均不符，保留待核对状态")

            if record["action"] == "issue":
                try:
                    meta = json.loads(record["detail"])
                except (TypeError, ValueError):
                    meta = {}
                name = meta.get("name", "")
                staff = meta.get("staff", "")
                if not name or not staff:
                    raise ServiceError("审计缺少姓名或工号，无法恢复登记")

                def issue_detail(message):
                    return json.dumps({"name": name, "staff": staff,
                                       "message": message}, ensure_ascii=False)

                expected = record["balance_after"]
                if expected is not None and balance != expected:
                    self.ledger.finish_audit(
                        operation_id, "unknown",
                        issue_detail("核对（%s）：钱包余额与初始金额不符" % actor),
                        finished=False)
                    raise ServiceError("钱包余额与初始金额不符，保留待核对状态")

                try:
                    block5 = self._read_block(5)
                except Exception as exc:
                    self.ledger.finish_audit(
                        operation_id, "unknown",
                        issue_detail("核对（%s）：无法读取块 5，保留待核对：%s"
                                     % (actor, exc)),
                        finished=False)
                    raise ServiceError(
                        "无法读取块 5，保留待核对状态：%s" % exc) from None

                if not self._profile_matches(block5, staff):
                    if not rewrite_profile:
                        self.ledger.finish_audit(
                            operation_id, "unknown",
                            issue_detail("核对（%s）：块 5 缺失或不一致，需管理员确认补写"
                                         % actor),
                            finished=False)
                        raise ProfileIncomplete(
                            "块 5 缺失或不一致，需管理员确认后只补写块 5")
                    try:
                        self._write_profile(5, 1, 1, staff)
                        block5 = self._read_block(5)
                    except Exception as exc:
                        self.ledger.finish_audit(
                            operation_id, "unknown",
                            issue_detail("核对（%s）：补写块 5 失败：%s" % (actor, exc)),
                            finished=False)
                        raise ServiceError(
                            "补写块 5 失败，保留待核对状态：%s" % exc) from None
                    if not self._profile_matches(block5, staff):
                        self.ledger.finish_audit(
                            operation_id, "unknown",
                            issue_detail("核对（%s）：补写块 5 后回读不符" % actor),
                            finished=False)
                        raise ServiceError("补写块 5 后回读不符，保留待核对状态")

                detail = issue_detail("发卡（核对：%s）" % actor)
                self.ledger.commit_issue(
                    operation_id, uid, staff, name, record["amount_cents"] or 0,
                    balance, detail=detail, status="reconciled", allow_existing=True)
                return {"operation_id": operation_id, "status": "reconciled",
                        "balance": balance}

            raise ServiceError("该操作类型不支持核对")

    # ---------------------------------------------------------------- 状态
    def status_text(self):
        if self.ledger is None:
            raise ServiceError("本地台账未打开")
        out = ["传输：%s" % (self.t.name if self.t is not None else "未连接")]
        try:
            self._require_transport()
            out.append("高频节点：%s" % ("在线" if self.ping_hf() else "在线，未检测到卡片"))
        except Exception as exc:
            out.append("高频节点：异常 %s" % exc)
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
