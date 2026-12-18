# -*- coding: utf-8 -*-
"""用 --selftest 进行本地模拟回归，--scan 显示配置，默认探测实际节点。"""

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import auth as auth_mod
import db
import lf_proto as lf
import link
import lock_proto as lp
import rfid_proto as rp
import service as svc


def _migration_cases(check):
    """旧库迁移：保留卡台账和流水，迁移可重复启动。"""
    old_schema = """
    CREATE TABLE cards (
        uid TEXT PRIMARY KEY, staff TEXT NOT NULL DEFAULT '',
        name TEXT NOT NULL DEFAULT '', permission INTEGER NOT NULL DEFAULT 1,
        enabled INTEGER NOT NULL DEFAULT 1, updated TEXT NOT NULL DEFAULT '');
    CREATE TABLE goods (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
        price INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,
        uid TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL,
        amount INTEGER NOT NULL DEFAULT 0, balance INTEGER NOT NULL DEFAULT 0,
        result INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '');
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '');
    """
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "ledger.db")
        con = sqlite3.connect(path)
        con.executescript(old_schema)
        con.execute("INSERT INTO cards(uid, staff, name, permission, enabled, updated) "
                    "VALUES('AABBCCDD','20240009','老卡',2,1,'2026-01-01 00:00:00')")
        con.execute("INSERT INTO ledger(ts, uid, kind, amount, balance, result, note) "
                    "VALUES('2026-01-01 00:00:00','AABBCCDD','borrow',300,700,0,'旧流水')")
        con.commit()
        con.close()

        ledger = db.Ledger(path)
        version = ledger.db.execute("PRAGMA user_version").fetchone()[0]
        check("旧库迁移到当前版本", version == db.SCHEMA_VERSION, str(version))
        card = ledger.get_card("AABBCCDD")
        check("旧卡保留", card["name"] == "老卡")
        check("旧卡标记为历史高频卡", card["kind"] == "hf" and card["balance"] == 0,
              "%s/%s" % (card["kind"], card["balance"]))
        check("旧流水保留", len(ledger.list_ledger()) == 1)
        ledger.close()
        backups = [name for name in os.listdir(folder) if ".bak-" in name]
        check("迁移前已备份", len(backups) == 1, ",".join(backups))

        ledger = db.Ledger(path)
        check("重复启动不重复迁移",
              ledger.db.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION)
        check("重复启动不重复写流水", len(ledger.list_ledger()) == 1)
        ledger.close()


def _preview_lock_cases(check):
    """另一个进程占用节点时，预读必须在发送任何低频帧之前被拒绝。"""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "ledger.db")
        seed = db.Ledger(path)
        seed.close()
        holder = (
            "import sys, time\n"
            "sys.path.insert(0, %r)\n"
            "import db, service as svc\n"
            "class T:\n"
            "    name = 'dummy'\n"
            "s = svc.Service(T(), db.Ledger(%r))\n"
            "with s._device_session():\n"
            "    print('locked', flush=True)\n"
            "    time.sleep(5)\n"
        ) % (HERE, path)
        child = subprocess.Popen([sys.executable, "-c", holder],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True)
        try:
            line = child.stdout.readline().strip()
            check("子进程持有设备锁", line == "locked", line)

            class CountingTransport:
                name = "counting"

                def __init__(self):
                    self.calls = 0

                def xfer_lf(self, frame):
                    self.calls += 1
                    raise AssertionError("预读不应发送低频帧")

            transport = CountingTransport()
            parent_ledger = db.Ledger(path)
            service = svc.Service(transport, parent_ledger)
            try:
                service.read_lf_card()
                check("占用期间预读被拒", False, "未抛异常")
            except svc.ServiceError as exc:
                check("占用期间预读被拒",
                      "占用" in str(exc) and transport.calls == 0, str(exc))
            finally:
                parent_ledger.close()
        finally:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()


def _recovery_lock_cases(check):
    """R1：启动恢复与活动开柜共用设备锁，不取消另一进程正在执行的会话。"""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "ledger.db")
        seed = db.Ledger(path)
        seed.insert_lf_card("A1B2C3D4E5", "20240001", "张三", 2000)
        seed.insert_tag_item("11111111", 1, 1)
        snapshot = {"slots": {"1": {"state": "tag", "uid": "11111111"}},
                    "channels": [1]}
        session = seed.create_borrow_session(
            "A1B2C3D4E5", "11111111", 1, 1, 300,
            json.dumps(snapshot, ensure_ascii=False))
        seed.close()

        holder = (
            "import sys, time\n"
            "sys.path.insert(0, %r)\n"
            "import db, service as svc\n"
            "class T:\n"
            "    name = 'dummy'\n"
            "s = svc.Service(T(), db.Ledger(%r))\n"
            "with s._device_session(require_transport=False):\n"
            "    print('locked', flush=True)\n"
            "    time.sleep(5)\n"
        ) % (HERE, path)
        child = subprocess.Popen([sys.executable, "-c", holder],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True)
        ledger = None
        try:
            line = child.stdout.readline().strip()
            check("R1 子进程持有设备锁", line == "locked", line)
            ledger = db.Ledger(path)
            service = svc.Service(None, ledger, slots=[1])
            recovered = service.resume_sessions()
            check("R1 恢复遇到设备占用时跳过",
                  recovered == []
                  and ledger.get_session(session["session_id"])["status"] == "opening"
                  and ledger.available_balance("A1B2C3D4E5") == 1700)
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
            time.sleep(0.3)
            recovered = service.resume_sessions()
            check("R1 真正中断且未发送时取消",
                  len(recovered) == 1
                  and ledger.get_session(session["session_id"])["status"] == "cancelled"
                  and ledger.available_balance("A1B2C3D4E5") == 2000)
            check("R1 条件准备更新拒绝已取消会话",
                  ledger.prepare_session(session["session_id"]) is False)

            manual = ledger.create_borrow_session(
                "A1B2C3D4E5", "11111111", 1, 1, 300,
                json.dumps(snapshot, ensure_ascii=False))
            ledger.set_session_open_state(manual["session_id"], "prepared")
            recovered = service.resume_sessions()
            check("R1 已记录发送准备时恢复待核对",
                  len(recovered) == 1
                  and ledger.get_session(manual["session_id"])["status"] == "review")
        finally:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
            if ledger is not None:
                ledger.close()


def selftest():
    from unittest.mock import patch

    sys.path.insert(0, os.path.dirname(HERE))
    from simulator import nodes as sim
    from simulator.server import serve_nodes

    cases = []

    def check(name, cond, detail=""):
        cases.append((name, bool(cond), detail))

    # 1 高频帧拆包：逐字节喂入，含 0xAA 转义
    body = bytes([0x00, 0x00, 0x01, 0x06, 0x00, 0xAA, 0x00, 0x2C, 0x01])
    chk = rp._xor(body)
    frame = (bytes([0xAA, 0xBB, (len(body) + 1) & 0xFF, 0x00])
             + rp._escape(body) + bytes([chk]))
    buf = bytearray()
    got = None
    for byte in frame:
        buf.append(byte)
        got = link.hf_frame_slice(buf)
        if got is not None:
            break
    check("高频帧含转义逐字节组装",
          got is not None and bytes(buf[got[0]:got[1]]) == frame)
    check("高频半帧等待", link.hf_frame_slice(bytearray(frame[:-1])) is None)

    # 2 Modbus 请求切分
    rq = lp.build_read(0x0C, 0x0080, 3)
    wq = lp.build_write(0x0C, 0x0080, [800])
    check("Modbus 读请求 8 字节", link.lock_request_end(bytearray(rq)) == len(rq) == 8)
    check("Modbus 写请求 11 字节", link.lock_request_end(bytearray(wq)) == len(wq) == 11)

    # 3 低频请求切分
    lf_req = lf.build_request()
    check("低频请求 3 字节", link.lf_request_end(bytearray(lf_req)) == 3)

    # 4 金额解析
    check("金额两位小数", db.yuan_to_cents("12.34") == 1234)
    for bad in ("1.234", "-1", "abc", ""):
        try:
            db.yuan_to_cents(bad)
            check("金额非法 %r 被拒" % bad, False, "未抛异常")
        except ValueError:
            check("金额非法 %r 被拒" % bad, True)

    T1 = bytes.fromhex("11111111")
    T2 = bytes.fromhex("22222222")
    TX = bytes.fromhex("EEEEEEEE")
    LFC = bytes.fromhex("A1B2C3D4E5")
    LFC_ZERO = bytes.fromhex("0001020304")
    LFC_FF = bytes.fromhex("FF01020304")
    LFC_OTHER = bytes.fromhex("B1B2C3D4E5")
    LFC_UNREG = bytes.fromhex("C1B2C3D4E5")

    hf = sim.HfNode()
    lf_node = sim.LfNode(LFC)
    lock = sim.LockNode(slave=0x0C)

    with tempfile.TemporaryDirectory() as folder:
        db_path = os.path.join(folder, "ledger.db")
        auth_path = os.path.join(folder, "admin_auth.json")
        auth_mod.initialize_credentials(auth_path, "admin", "test-password")
        ledger = db.Ledger(db_path)
        adm = auth_mod.AuthManager(auth_path)

        def reset():
            with ledger.db:
                for table in ("ledger", "borrow_sessions", "tag_items",
                              "admin_audit", "cards", "meta"):
                    ledger.db.execute("DELETE FROM " + table)
            hf.antennas.clear()
            hf.miss_next.clear()
            hf.drop = False
            hf.request_fault = None
            hf.current_ant = 1
            lf_node.set_uid(LFC)
            lf_node.set_mode("tag")
            lf_node.split_next = False
            lock.drop_ack_once_on_open = False
            lock.reply_register_override = None
            lock.reply_count_override = None
            lock.echo_write_reply = False
            lock.eeprom[0x0081] = 0
            lock.open_events.clear()

        def setup(balance=2000, tags=((1, T1), (2, T2)), lf_uid=LFC):
            reset()
            lf_node.set_uid(lf_uid)
            ledger.insert_lf_card(lf_uid.hex().upper(), "20240001", "张三", balance)
            for slot, uid in tags:
                hf.place_on(slot, uid)
                ledger.insert_tag_item(uid.hex().upper(), slot, slot)
            return service.refresh_inventory()

        try:
            with serve_nodes(hf, lock, lf_node) as (hf_addr, lock_addr, lf_addr):
                transport = link.SocketTransport(
                    hf_addr, lock_addr, lf_addr, timeout=0.5, lf_timeout=0.6)
                transport.open()
                service = svc.Service(transport, ledger, adm, source="cli",
                                      slots=[1, 2])
                service.login("admin", "test-password")

                # ---------------------------------------------------- 低频协议
                setup()
                info = service.read_lf_account()
                check("读低频卡", info["state"] == lf.STATE_TAG
                      and info["uid"] == LFC.hex().upper())
                setup(lf_uid=LFC_ZERO)
                check("前导零低频卡号",
                      service.read_lf_account()["uid"] == "0001020304")
                setup(lf_uid=LFC_FF)
                check("FF 开头低频卡号",
                      service.read_lf_account()["uid"] == "FF01020304")
                setup()
                lf_node.split_next = True
                check("低频分包仍可组装",
                      service.read_lf_account()["uid"] == LFC.hex().upper())
                lf_node.set_mode("absent")
                check("低频明确无卡",
                      service.read_lf_account()["state"] == lf.STATE_NO_CARD)
                lf_node.set_mode("uncertain")
                check("低频截短帧为不确定",
                      service.read_lf_account()["state"] == lf.STATE_UNCERTAIN)
                lf_node.set_mode("empty")
                try:
                    service.read_lf_account()
                    check("低频空应答报错", False, "未抛异常")
                except svc.ServiceError:
                    check("低频空应答报错", True)
                lf_node.set_mode("drop")
                try:
                    service.read_lf_account()
                    check("低频无应答按链路错误", False, "未抛异常")
                except svc.ServiceError:
                    check("低频无应答按链路错误", True)
                lf_node.set_mode("tag")

                # ---------------------------------------------------- 盘点
                setup()
                snapshot = service.last_snapshot()
                check("全柜盘点两格都有货",
                      snapshot["slots"]["1"]["uid"] == T1.hex().upper()
                      and snapshot["slots"]["2"]["uid"] == T2.hex().upper())
                hf.remove_from(2)
                result = service.refresh_inventory()
                check("单格为空可识别",
                      result["trusted"]
                      and result["snapshot"]["slots"]["2"]["state"] == "empty")
                hf.place_on(1, T1)
                hf.place_on(2, T1)
                result = service.refresh_inventory()
                check("重复 UID 盘点不可信", not result["trusted"])

                # ---------------------------------------------------- 正常领用
                setup()
                opens = len(lock.open_events)
                session = service.start_borrow(T1.hex().upper())
                check("开柜前占用金额", session["status"] == "awaiting_close"
                      and len(lock.open_events) == opens + 1)
                held = ledger.get_card(LFC.hex().upper())["balance"]
                check("开柜不立即扣款", held == 2000)
                hf.remove_from(1)
                result = service.finish_borrow(session["session_id"])
                borrows = [row for row in ledger.list_ledger(1000)
                           if row["kind"] == "borrow"
                           and row["session_id"] == session["session_id"]]
                check("正常领用结算", result["status"] == "settled"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 1700
                      and len(borrows) == 1)
                check("目标标签转为已领用",
                      ledger.get_tag_item(T1.hex().upper())["status"] == "borrowed")
                again = service.finish_borrow(session["session_id"])
                check("重复复盘返回既有结论", again["status"] == "settled"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 1700
                      and len([row for row in ledger.list_ledger(1000)
                               if row["session_id"] == session["session_id"]]) == 1)
                check("重复复盘不重发开锁", len(lock.open_events) == opens + 1)

                # ---------------------------------------------------- 余额与卡状态
                setup(balance=200)
                opens = len(lock.open_events)
                try:
                    service.start_borrow(T1.hex().upper())
                    check("余额不足拒绝开柜", False, "未抛异常")
                except svc.ServiceError:
                    check("余额不足拒绝开柜",
                          len(lock.open_events) == opens
                          and ledger.list_sessions() == [])
                setup()
                lf_node.set_uid(LFC_UNREG)
                opens = len(lock.open_events)
                try:
                    service.start_borrow(T1.hex().upper())
                    check("未登记卡拒绝开柜", False, "未抛异常")
                except svc.ServiceError:
                    check("未登记卡拒绝开柜", len(lock.open_events) == opens)
                setup()
                with ledger.db:
                    ledger.db.execute("UPDATE cards SET enabled=0")
                opens = len(lock.open_events)
                try:
                    service.start_borrow(T1.hex().upper())
                    check("停用卡拒绝开柜", False, "未抛异常")
                except svc.ServiceError:
                    check("停用卡拒绝开柜", len(lock.open_events) == opens)

                # ---------------------------------------------------- 不取物
                setup()
                opens = len(lock.open_events)
                session = service.start_borrow(T1.hex().upper())
                result = service.finish_borrow(session["session_id"])
                check("不取物取消并释放",
                      result["status"] == "cancelled"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 2000
                      and ledger.get_tag_item(T1.hex().upper())["status"] == "in_stock"
                      and len(lock.open_events) == opens + 1)

                # ---------------------------------------------------- 异常柜况
                setup()
                session = service.start_borrow(T1.hex().upper())
                hf.remove_from(1)
                hf.place_on(1, TX)
                result = service.finish_borrow(session["session_id"])
                check("错拿陌生标签进入待核对",
                      result["status"] == "review"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 2000)

                setup()
                session = service.start_borrow(T1.hex().upper())
                hf.remove_from(1)
                hf.remove_from(2)
                result = service.finish_borrow(session["session_id"])
                check("多拿进入待核对", result["status"] == "review")

                setup()
                session = service.start_borrow(T1.hex().upper())
                hf.move_tag(T1, 2)
                result = service.finish_borrow(session["session_id"])
                check("移格进入待核对", result["status"] == "review")

                # ---------------------------------------------------- 单次漏读
                setup()
                hf.miss_once(1)
                result = service.refresh_inventory()
                check("单次漏读不改变可信快照",
                      result["trusted"]
                      and result["snapshot"]["slots"]["1"]["uid"] == T1.hex().upper())
                session = service.start_borrow(T1.hex().upper())
                hf.remove_from(1)
                hf.miss_once(2)
                result = service.finish_borrow(session["session_id"])
                check("关柜单次漏读仍结算", result["status"] == "settled")

                # ---------------------------------------------------- 链路掉线
                setup()
                session = service.start_borrow(T1.hex().upper())
                hf.drop = True
                result = service.finish_borrow(session["session_id"])
                check("高频掉线不结算", result["status"] == "review"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 2000)
                hf.drop = False
                hf.remove_from(1)
                result = service.finish_borrow(session["session_id"])
                check("链路恢复后按原会话结算",
                      result["status"] == "settled"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 1700)

                # ---------------------------------------------------- 开锁应答丢失
                setup()
                lock.drop_ack_once_on_open = True
                opens = len(lock.open_events)
                try:
                    service.start_borrow(T1.hex().upper())
                    check("开锁应答丢失提示待核对", False, "未抛异常")
                except svc.ServiceError as exc:
                    check("开锁应答丢失提示待核对",
                          "待确认" in str(exc)
                          and len(lock.open_events) == opens + 1)
                open_sessions = ledger.unfinished_sessions()
                check("开锁应答丢失保留会话",
                      len(open_sessions) == 1 and open_sessions[0]["status"] == "review")
                hf.remove_from(1)
                result = service.finish_borrow(open_sessions[0]["session_id"])
                check("应答丢失不重发开锁并结算",
                      result["status"] == "settled"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 1700
                      and len(lock.open_events) == opens + 1)

                # ---------------------------------------------------- 重启恢复
                setup()
                session = service.start_borrow(T1.hex().upper())
                service2 = svc.Service(transport, ledger, adm, source="cli",
                                       slots=[1, 2])
                service2.resume_sessions()
                check("重启保留待关柜会话",
                      ledger.get_session(session["session_id"])["status"]
                      == "awaiting_close")
                hf.remove_from(1)
                result = service2.finish_borrow(session["session_id"])
                check("重启后复盘只结算一次",
                      result["status"] == "settled"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 1700
                      and len([row for row in ledger.list_ledger(1000)
                               if row["session_id"] == session["session_id"]]) == 1)

                setup()
                snapshot = service.last_snapshot()
                manual = ledger.create_borrow_session(
                    LFC.hex().upper(), T1.hex().upper(), 1, 1, 300,
                    json.dumps(snapshot, ensure_ascii=False))
                service2.resume_sessions()
                check("未发送开锁的会话重启后取消",
                      ledger.get_session(manual["session_id"])["status"] == "cancelled"
                      and ledger.available_balance(LFC.hex().upper()) == 2000)

                setup()
                snapshot = service.last_snapshot()
                manual = ledger.create_borrow_session(
                    LFC.hex().upper(), T1.hex().upper(), 1, 1, 300,
                    json.dumps(snapshot, ensure_ascii=False))
                ledger.set_session_open_state(manual["session_id"], "prepared")
                service2.resume_sessions()
                check("已进入发送阶段的会话重启后待核对",
                      ledger.get_session(manual["session_id"])["status"] == "review")

                # ---------------------------------------------------- R2 柜格集合
                setup()
                session = service.start_borrow(T1.hex().upper())
                hf.remove_from(1)
                narrowed = svc.Service(transport, ledger, adm, source="cli",
                                       slots=[1])
                result = narrowed.finish_borrow(session["session_id"])
                check("R2 配置缩减不结算",
                      result["status"] == "review"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 2000
                      and ledger.get_tag_item(T1.hex().upper())["status"] == "in_stock"
                      and not [row for row in ledger.list_ledger(1000)
                               if row["session_id"] == session["session_id"]])
                widened = svc.Service(transport, ledger, adm, source="cli",
                                      slots=[1, 2, 3])
                result = widened.finish_borrow(session["session_id"])
                check("R2 配置增加不结算", result["status"] == "review"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 2000)
                renumbered = svc.Service(transport, ledger, adm, source="cli",
                                         slots=[2, 3])
                result = renumbered.finish_borrow(session["session_id"])
                check("R2 柜格编号更换不结算", result["status"] == "review"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 2000)
                result = service.finish_borrow(session["session_id"])
                check("R2 原柜格集合完整复盘后结算",
                      result["status"] == "settled"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 1700)

                # ---------------------------------------------------- R3 射频错误
                setup()
                bit_error = hf._err(rp.CMD_REQUEST, 27)
                success = hf._ok(rp.CMD_REQUEST, b"\x04\x00")
                no_tag = hf._err(rp.CMD_REQUEST, 20)
                with patch.object(transport, "xfer_hf", return_value=bit_error) as send:
                    check("连接自检收到 27 仍在线", "在线" in service.ping_hf() and send.call_count == 1)
                    health = service.health_check()
                    check("射频错误与掉线分别报告", health["hf"] and health["hf_warning"]
                          and "27" in health["hf_detail"])
                select = rp.build_ant_select(1)
                diag = rp.build(rp.CMD_REQUEST, bytes([28, 0x1C, 2, 1, 3]))
                with patch.object(transport, "xfer_hf", side_effect=[select, diag, select, no_tag]):
                    result = service._slot_uid(1)
                    check("无卡应答不能覆盖 28 和寄存器现场", result["state"] == "unknown"
                          and "IRQ=1C ERR=02 FIFO=1" in result["detail"])
                with patch.object(service, "_inventory_round", side_effect=[
                        ({}, False, "柜格 5：射频应答位数错误（27）"),
                        ({5: {"state": "empty", "uid": None}}, True, "")]):
                    snap, detail, _ = service._trusted_snapshot([5], rounds=2, max_attempts=2)
                    check("最后一轮正常仍能定位前一轮故障", snap is None and "柜格 5" in detail
                          and "27" in detail)
                with patch.object(transport, "xfer_hf",
                                  side_effect=[select, bit_error, select, no_tag]):
                    check("异常后紧接无卡不能确认空柜", service._slot_uid(1)["state"] == "unknown")
                notes = []
                with patch.object(transport, "xfer_hf", side_effect=[
                    select, bit_error, select, success, hf._ok(rp.CMD_ANTICOLL, T1)
                ]):
                    recovered = service._slot_uid(1, notes)
                    check("同格重试恢复 UID 并记录原因",
                          recovered["uid"] == T1.hex().upper() and "27" in notes[0])
                with service._device_session():
                    hf.request_fault = 20
                    empty_result = service._slot_uid(1)
                    hf.request_fault = 13
                    generic_result = service._slot_uid(1)
                    hf.request_fault = 29
                    rf_result = service._slot_uid(1)
                check("R3 状态 20 作为空柜", empty_result["state"] == "empty")
                check("R3 通用无卡为不确定", generic_result["state"] == "unknown")
                check("R3 射频异常为不确定", rf_result["state"] == "unknown")
                hf.request_fault = None

                setup()
                session = service.start_borrow(T1.hex().upper())
                hf.remove_from(1)
                hf.request_fault = 29
                result = service.finish_borrow(session["session_id"])
                check("R3 连续射频异常不扣款",
                      result["status"] == "review"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 2000
                      and ledger.get_tag_item(T1.hex().upper())["status"] == "in_stock"
                      and not [row for row in ledger.list_ledger(1000)
                               if row["session_id"] == session["session_id"]])
                hf.request_fault = None
                result = service.finish_borrow(session["session_id"])
                check("R3 射频恢复后按原会话结算",
                      result["status"] == "settled"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 1700)

                # ---------------------------------------------------- R4 删除低频卡
                setup()
                session = service.start_borrow(T1.hex().upper())
                try:
                    service.delete_card(LFC.hex().upper())
                    check("R4 有未结束会话禁止删除", False, "未抛异常")
                except svc.ServiceError:
                    check("R4 有未结束会话禁止删除",
                          ledger.get_card(LFC.hex().upper()) is not None
                          and ledger.get_session(session["session_id"])["status"]
                          == "awaiting_close")
                hf.remove_from(1)
                service.finish_borrow(session["session_id"])
                try:
                    service.delete_card(LFC.hex().upper())
                    check("R4 有余额低频卡禁止删除", False, "未抛异常")
                except svc.ServiceError as exc:
                    check("R4 有余额低频卡禁止删除",
                          "余额" in str(exc)
                          and ledger.get_card(LFC.hex().upper())["balance"] == 1700)
                with ledger.db:
                    ledger.db.execute("UPDATE cards SET balance=0 WHERE uid=?",
                                      (LFC.hex().upper(),))
                service.delete_card(LFC.hex().upper())
                check("R4 零余额注销保留历史",
                      ledger.get_card(LFC.hex().upper()) is None
                      and len([row for row in ledger.list_ledger(1000)
                               if row["uid"] == LFC.hex().upper()]) >= 1)
                setup()
                service.set_card_enabled(LFC.hex().upper(), False, source="cli")
                try:
                    service.start_borrow(T1.hex().upper())
                    check("R4 停用卡禁止领用", False, "未抛异常")
                except svc.ServiceError:
                    card = ledger.get_card(LFC.hex().upper())
                    check("R4 停用保留余额",
                          card["enabled"] == 0 and card["balance"] == 2000)
                service.set_card_enabled(LFC.hex().upper(), True, source="cli")
                session = service.start_borrow(T1.hex().upper())
                check("R4 重新启用后可领用", session["status"] == "awaiting_close")

                setup()
                session = service.start_borrow(T1.hex().upper())
                hf.remove_from(1)
                hf.remove_from(2)
                service.finish_borrow(session["session_id"])
                try:
                    service.delete_card(LFC.hex().upper())
                    check("R4 待核对会话禁止删除", False, "未抛异常")
                except svc.ServiceError:
                    check("R4 待核对会话禁止删除",
                          ledger.get_card(LFC.hex().upper()) is not None
                          and ledger.get_session(session["session_id"])["status"]
                          == "review")
                service.reconcile_session(
                    session["session_id"], False, "清理待核对",
                    [{"uid": T1.hex().upper(), "status": "missing"},
                     {"uid": T2.hex().upper(), "status": "missing"}])

                # ---------------------------------------------------- R5 柜体占用
                setup()
                opening = ledger.create_borrow_session(
                    LFC.hex().upper(), T1.hex().upper(), 1, 1, 300,
                    json.dumps(service.last_snapshot(), ensure_ascii=False))
                opens = len(lock.open_events)
                try:
                    service.manual_open_gate(source="cli")
                    check("R5 待开柜会话禁止手动开柜", False, "未抛异常")
                except svc.ServiceError:
                    check("R5 待开柜会话禁止手动开柜",
                          len(lock.open_events) == opens)
                tags_before = ledger.list_tag_items()
                try:
                    service.bind_tag(1, 2, expected_uid=T2.hex().upper())
                    check("R5 待开柜会话禁止标签入库", False, "未抛异常")
                except svc.ServiceError:
                    check("R5 待开柜会话禁止标签入库",
                          ledger.list_tag_items() == tags_before)
                ledger.cancel_session(opening["session_id"], "测试清理")

                setup()
                session = service.start_borrow(T1.hex().upper())
                opens = len(lock.open_events)
                try:
                    service.manual_open_gate(source="cli")
                    check("R5 会话期间禁止手动开柜", False, "未抛异常")
                except svc.ServiceError:
                    check("R5 会话期间禁止手动开柜",
                          len(lock.open_events) == opens)
                tags_before = ledger.list_tag_items()
                try:
                    service.bind_tag(1, 2, expected_uid=T2.hex().upper())
                    check("R5 会话期间禁止标签入库", False, "未抛异常")
                except svc.ServiceError:
                    check("R5 会话期间禁止标签入库",
                          ledger.list_tag_items() == tags_before)
                hf.remove_from(1)
                hf.remove_from(2)
                service.finish_borrow(session["session_id"])
                opens = len(lock.open_events)
                try:
                    service.manual_open_gate(source="cli")
                    check("R5 待核对会话禁止手动开柜", False, "未抛异常")
                except svc.ServiceError:
                    check("R5 待核对会话禁止手动开柜",
                          len(lock.open_events) == opens)
                service.reconcile_session(
                    session["session_id"], False, "多拿清理",
                    [{"uid": T1.hex().upper(), "status": "missing"},
                     {"uid": T2.hex().upper(), "status": "missing"}])
                opens = len(lock.open_events)
                service.manual_open_gate(source="cli")
                check("R5 会话结案后恢复手动开柜",
                      len(lock.open_events) == opens + 1)

                # ---------------------------------------------------- R6 人工核对
                setup()
                session = service.start_borrow(T1.hex().upper())
                hf.remove_from(1)
                hf.remove_from(2)
                result = service.finish_borrow(session["session_id"])
                diff = service.session_diff(session["session_id"])
                check("R6 差异列出两个柜格",
                      result["status"] == "review"
                      and len(diff["rows"]) == 2
                      and any(issue["uid"] == T2.hex().upper()
                              and issue["kind"] == "missing"
                              for issue in diff["issues"]))
                try:
                    service.reconcile_session(session["session_id"], True, "直接结算", [])
                    check("R6 未登记差异拒绝结案", False, "未抛异常")
                except svc.ServiceError:
                    check("R6 未登记差异拒绝结案",
                          ledger.get_session(session["session_id"])["status"] == "review"
                          and ledger.get_card(LFC.hex().upper())["balance"] == 2000)
                result = service.reconcile_session(
                    session["session_id"], True, "多拿第二包登记缺失",
                    [{"uid": T2.hex().upper(), "status": "missing"}])
                borrows = [row for row in ledger.list_ledger(1000)
                           if row["session_id"] == session["session_id"]]
                audits = [row for row in ledger.list_audit()
                          if row["action"] == "review_session"
                          and "多拿第二包" in row["detail"]]
                check("R6 只按目标包装扣费并登记缺失",
                      result["status"] == "settled"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 1700
                      and ledger.get_tag_item(T1.hex().upper())["status"] == "borrowed"
                      and ledger.get_tag_item(T2.hex().upper())["status"] == "missing"
                      and len(borrows) == 1 and borrows[0]["amount"] == 300
                      and len(audits) == 1)

                setup()
                session = service.start_borrow(T1.hex().upper())
                hf.remove_from(2)
                service.finish_borrow(session["session_id"])
                result = service.reconcile_session(
                    session["session_id"], False, "错拿取消",
                    [{"uid": T2.hex().upper(), "status": "missing"}])
                check("R6 错拿取消不动目标余额",
                      result["status"] == "cancelled"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 2000
                      and ledger.get_tag_item(T1.hex().upper())["status"] == "in_stock"
                      and ledger.get_tag_item(T2.hex().upper())["status"] == "missing"
                      and not [row for row in ledger.list_ledger(1000)
                               if row["session_id"] == session["session_id"]])

                setup()
                session = service.start_borrow(T1.hex().upper())
                hf.remove_from(1)
                hf.remove_from(2)
                service.finish_borrow(session["session_id"])
                hf.place_on(2, T2)
                result = service.finish_borrow(session["session_id"])
                check("R6 归位后重新复盘结算",
                      result["status"] == "settled"
                      and ledger.get_card(LFC.hex().upper())["balance"] == 1700)

                setup()
                session = service.start_borrow(T1.hex().upper())
                hf.remove_from(1)
                hf.remove_from(2)
                service.finish_borrow(session["session_id"])
                original_insert = ledger._insert_audit
                def _boom(*_args, **_kwargs):
                    raise sqlite3.OperationalError("注入审计写入失败")
                ledger._insert_audit = _boom
                try:
                    service.reconcile_session(
                        session["session_id"], True, "事务失败",
                        [{"uid": T2.hex().upper(), "status": "missing"}])
                    check("R6 结案事务失败整体回滚", False, "未抛异常")
                except Exception:
                    check("R6 结案事务失败整体回滚",
                          ledger.get_session(session["session_id"])["status"] == "review"
                          and ledger.get_card(LFC.hex().upper())["balance"] == 2000
                          and ledger.get_tag_item(T1.hex().upper())["status"] == "in_stock"
                          and ledger.get_tag_item(T2.hex().upper())["status"] == "in_stock")
                finally:
                    ledger._insert_audit = original_insert

                # ---------------------------------------------------- R7 开锁应答
                setup()
                opens = len(lock.open_events)
                session = service.start_borrow(T1.hex().upper())
                check("R7 标准写应答完成开柜",
                      session["status"] == "awaiting_close"
                      and len(lock.open_events) == opens + 1)
                setup()
                lock.echo_write_reply = True
                opens = len(lock.open_events)
                session = service.start_borrow(T1.hex().upper())
                check("R7 实验箱整帧回显完成开柜",
                      session["status"] == "awaiting_close"
                      and len(lock.open_events) == opens + 1)
                lock.echo_write_reply = False

                setup()
                lock.reply_register_override = 0x0080
                opens = len(lock.open_events)
                try:
                    service.start_borrow(T1.hex().upper())
                    check("R7 寄存器不符保留待核对", False, "未抛异常")
                except svc.ServiceError:
                    pending = ledger.unfinished_sessions()
                    check("R7 寄存器不符保留待核对",
                          len(pending) == 1 and pending[0]["status"] == "review"
                          and len(lock.open_events) == opens + 1
                          and ledger.get_card(LFC.hex().upper())["balance"] == 2000)
                hf.remove_from(1)
                result = service.finish_borrow(pending[0]["session_id"])
                check("R7 应答不匹配不重发开锁",
                      result["status"] == "settled"
                      and len(lock.open_events) == opens + 1)
                lock.reply_register_override = None

                setup()
                lock.reply_count_override = 2
                opens = len(lock.open_events)
                try:
                    service.start_borrow(T1.hex().upper())
                    check("R7 数量不符保留待核对", False, "未抛异常")
                except svc.ServiceError:
                    pending = ledger.unfinished_sessions()
                    check("R7 数量不符保留待核对",
                          len(pending) == 1 and pending[0]["status"] == "review"
                          and len(lock.open_events) == opens + 1)
                lock.reply_count_override = None

                # ---------------------------------------------------- 约束
                setup()
                try:
                    ledger.insert_tag_item(T1.hex().upper(), 1, 2)
                    check("重复 UID 入库被约束拦截", False, "未抛异常")
                except sqlite3.IntegrityError:
                    check("重复 UID 入库被约束拦截", True)
                try:
                    ledger.insert_tag_item(TX.hex().upper(), 1, 1)
                    check("占用柜格入库被约束拦截", False, "未抛异常")
                except sqlite3.IntegrityError:
                    check("占用柜格入库被约束拦截", True)
                setup()
                session = service.start_borrow(T1.hex().upper())
                opens = len(lock.open_events)
                try:
                    service.start_borrow(T2.hex().upper())
                    check("同柜第二笔领用被拒", False, "未抛异常")
                except svc.ServiceError:
                    check("同柜第二笔领用被拒", len(lock.open_events) == opens)

                # ---------------------------------------------------- 权限
                setup()
                service.logout(source="cli")
                before = ledger.get_card(LFC.hex().upper())["balance"]
                for name, call in (
                    ("发卡", lambda: service.issue_lf_card("李四", "20240202", 0)),
                    ("充值", lambda: service.recharge_lf(100)),
                    ("入库", lambda: service.bind_tag(1, 1)),
                ):
                    try:
                        call()
                        check("普通模式%s被拒" % name, False, "未抛异常")
                    except svc.ServiceError:
                        check("普通模式%s被拒" % name,
                              ledger.get_card(LFC.hex().upper())["balance"] == before)
                service.login("admin", "test-password")

                # ---------------------------------------------------- 发卡与充值
                setup()
                lf_node.set_uid(LFC_OTHER)
                service.issue_lf_card("李四", "20240202", 500,
                                      expected_uid=LFC_OTHER.hex().upper(), source="cli")
                check("发低频卡", ledger.get_card(LFC_OTHER.hex().upper())["kind"] == "lf")
                try:
                    service.issue_lf_card("李四", "20240202", 500,
                                          expected_uid=LFC_OTHER.hex().upper())
                    check("重复发卡被拒", False, "未抛异常")
                except svc.ServiceError:
                    check("重复发卡被拒",
                          ledger.get_card(LFC_OTHER.hex().upper())["balance"] == 500)
                lf_node.set_uid(LFC)
                result = service.recharge_lf(500, expected_uid=LFC.hex().upper())
                check("低频卡充值", result["balance"] == 2500)

                # ---------------------------------------------------- CSV
                export_path = os.path.join(folder, "flow.csv")
                exported = service.export_csv(export_path, source="cli")
                with open(export_path, encoding="utf-8-sig") as handle:
                    text = handle.read()
                check("导出 CSV 含新增列",
                      exported["count"] >= 2
                      and text.startswith("时间,卡号,类型")
                      and "标签 UID" in text.splitlines()[0])

                transport.close()
                ledger.close()
        except Exception as exc:
            check("端到端未抛异常", False, "%s: %s" % (type(exc).__name__, exc))
            try:
                transport.close()
            except Exception:
                pass
            try:
                ledger.close()
            except Exception:
                pass

    _migration_cases(check)
    _preview_lock_cases(check)
    _recovery_lock_cases(check)

    # 旧配置可读，新低频参数可补录
    with tempfile.TemporaryDirectory() as folder:
        cfg_path = os.path.join(folder, "config.ini")
        with open(cfg_path, "w", encoding="utf-8") as handle:
            handle.write(
                "[net]\nmode = wifi\nhf_host = 192.168.0.160:4001\n"
                "lock_host = 192.168.0.166:4001\ntimeout = 2.0\n"
                "[port]\nhf = COM8\nlock = COM2\n")
        import start as start_mod
        original = start_mod.CONF_PATH
        start_mod.CONF_PATH = cfg_path
        try:
            old_cfg = start_mod.load_config()
        finally:
            start_mod.CONF_PATH = original
        check("旧配置可读并补默认低频",
              link.fmt_addr(old_cfg["lf_addr"]) == "192.168.0.162:4001"
              and old_cfg["port_lf"] == "COM4"
              and old_cfg["hf_channels"] == [1, 2])
        with open(cfg_path, "w", encoding="utf-8") as handle:
            handle.write(
                "[net]\nmode = wifi\nhf_host = 10.0.0.2:4001\n"
                "lock_host = 10.0.0.3:4001\nlf_host = 10.0.0.4:4001\n"
                "hf_channels = 3\n")
        start_mod.CONF_PATH = cfg_path
        try:
            new_cfg = start_mod.load_config()
        finally:
            start_mod.CONF_PATH = original
        check("低频地址与高频通道可配置",
              link.fmt_addr(new_cfg["lf_addr"]) == "10.0.0.4:4001"
              and new_cfg["hf_channels"] == [3])

    passed = 0
    for name, ok, detail in cases:
        passed += ok
        line = "%-28s %s" % (name, "PASS" if ok else "FAIL")
        if detail and not ok:
            line += "   " + str(detail)
        print(line)
    print("")
    print("%d / %d 通过" % (passed, len(cases)))
    return passed == len(cases)


# ------------------------------------------------------------------- 真机探测
def probe(cfg):
    print("连接方式：WiFi %s / %s / %s"
          % (link.fmt_addr(cfg["hf_addr"]), link.fmt_addr(cfg["lock_addr"]),
             link.fmt_addr(cfg["lf_addr"]) if cfg.get("lf_addr") else "无低频"))
    transport = link.SocketTransport(
        cfg["hf_addr"], cfg["lock_addr"], cfg.get("lf_addr"), cfg["timeout"],
        lf_timeout=cfg.get("lf_timeout"), lock_timeout=cfg.get("lock_timeout"))
    try:
        transport.open()
    except OSError as exc:
        print("连接失败：%s" % exc)
        print("")
        print("排查顺序：")
        print("  1 节点是否上电，S1 是否拨到中间")
        print("  2 PC 和三个节点是否接入同一个无线网络")
        print("  3 三个节点的地址和端口是否与 config.ini 一致")
        print("  4 也可先用 TCP&UDP 测试工具手动连一次确认")
        return 1

    ok = True
    try:
        print("高频节点 %s" % link.fmt_addr(cfg["hf_addr"]))
        t0 = time.time()
        status, data = svc.Service(transport, None)._read_hf_once(None)
        cost = (time.time() - t0) * 1000
        if status == 0:
            print("  寻卡成功：ATQA %s（耗时 %.0f ms）" % (data.hex(" ").upper(), cost))
        else:
            print("  节点在线，寻卡返回 %s" % svc.Service._rf_detail(status, data))
            ok = status == 20

        if cfg.get("lf_addr"):
            print("低频节点 %s" % link.fmt_addr(cfg["lf_addr"]))
            t0 = time.time()
            raw = transport.xfer_lf(lf.build_request())
            cost = (time.time() - t0) * 1000
            state, uid, detail = lf.classify(raw, timed_out=True)
            if state == lf.STATE_TAG:
                print("  读卡成功：%s（往返 %.0f ms）" % (uid, cost))
            elif state == lf.STATE_NO_CARD:
                print("  链路正常，当前无卡（往返 %.0f ms）" % cost)
            else:
                print("  应答异常：%s（%s）" % (detail, raw.hex(" ").upper()))
                ok = False

        print("门禁节点 %s" % link.fmt_addr(cfg["lock_addr"]))
        t0 = time.time()
        resp = transport.xfer_lock(lp.build_read(0x0C, 0x0080, 3))
        cost = (time.time() - t0) * 1000
        slave, func, payload = lp.parse_response(resp, expect_slave=0x0C)
        vals = lp.regs_from_bytes(payload)
        print("  开锁时长 %d ms，累计开锁 %d 次，配置版本 %04X（往返 %.0f ms）"
              % (vals[0], vals[1], vals[2], cost))
    except Exception as exc:
        print("  探测失败：%s" % exc)
        ok = False
    finally:
        transport.close()

    print("")
    print("结论：%s" % ("低频、高频和门禁链路都通，可以演示"
                      if ok else "存在失败项，见上面的提示"))
    return 0 if ok else 1


def main():
    from start import load_config

    ap = argparse.ArgumentParser(description="WiFi 链路自检")
    ap.add_argument("--selftest", action="store_true", help="本机回环自测，不需要硬件")
    ap.add_argument("--scan", action="store_true", help="只打印 config.ini 的解析结果")
    ap.add_argument("--hf", default=None, help="高频节点地址，覆盖 config.ini")
    ap.add_argument("--lock", default=None, help="门禁节点地址，覆盖 config.ini")
    ap.add_argument("--lf", default=None, help="低频节点地址，覆盖 config.ini")
    ap.add_argument("--timeout", type=float, default=None, help="单次收发超时秒数")
    args = ap.parse_args()

    if args.selftest:
        return 0 if selftest() else 1

    cfg = load_config()
    if args.hf:
        cfg["hf_addr"] = link.parse_addr(args.hf)
    if args.lock:
        cfg["lock_addr"] = link.parse_addr(args.lock)
    if args.lf:
        cfg["lf_addr"] = link.parse_addr(args.lf)
    if args.timeout:
        cfg["timeout"] = float(args.timeout)
        cfg["lf_timeout"] = float(args.timeout)
        cfg["lock_timeout"] = float(args.timeout)

    if args.scan:
        print("模式：%s" % cfg["mode"])
        print("多路高频：%s" % link.fmt_addr(cfg["hf_addr"]))
        print("低频：%s" % (link.fmt_addr(cfg["lf_addr"]) if cfg.get("lf_addr") else "未配置"))
        print("门禁：%s" % link.fmt_addr(cfg["lock_addr"]))
        print("柜格通道：%s" % ",".join(str(c) for c in cfg["hf_channels"]))
        print("超时：%.1f 秒" % cfg["timeout"])
        print("串口回退：%s / %s / %s"
              % (cfg["port_hf"], cfg["port_lock"], cfg["port_lf"]))
        return 0

    return probe(cfg)


if __name__ == "__main__":
    sys.exit(main())
