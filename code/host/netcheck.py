# -*- coding: utf-8 -*-
"""WiFi 链路自检工具。

用法
  python netcheck.py                     按 config.ini 探测两个真机节点
  python netcheck.py --selftest          本机回环 + 模拟节点，跑业务与权限边界
  python netcheck.py --hf 192.168.0.161:4001 --lock 192.168.0.166:4001
  python netcheck.py --scan              只列出 config.ini 解析出的连接参数

--selftest 不需要任何硬件：在 127.0.0.1 起两个 TCP 服务器，把 simulator 里的
假节点接到 socket 上，再用 link.SocketTransport + service.Service 跑一遍
发卡、读卡、扣款开锁、充值、余额不足、门禁配置读写，验证 TCP 的粘包/拆包、
超时与收发是否正常。同时使用临时 SQLite 和临时管理员凭据检查权限边界、
充值超时后的待核对流程以及旧库迁移。改动 link.py 或 service.py 后先跑它。

探测真机时如果连不上，先在上位机所在 PC 上确认：
  1 节点已上电，S1 拨到中间（STC 串口与 WiFi 模块相连）
  2 PC 已连上 12 号节点的 AP（FRO-RFID-xxxx，密码 12345678）
  3 两个 TCP 地址与 config.ini 一致（出厂 192.168.0.161 / 192.168.0.166:4001）
"""

import argparse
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
import link
import lock_proto as lp
import rfid_proto as rp
import service as svc


def _command_of(frame):
    body = rp._unescape(frame, 4, len(frame) - 1)
    return body[2] | (body[3] << 8)


class _ApplyThenFail:
    """先让模拟节点执行，再对指定命令抛出超时，用于制造结果未知。"""

    def __init__(self, inner, command):
        self.inner = inner
        self.command = command
        self.failed = False

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def xfer_hf(self, frame):
        command = _command_of(frame)
        response = self.inner.xfer_hf(frame)
        if command == self.command and not self.failed:
            self.failed = True
            raise TimeoutError("注入应答超时")
        return response


class _FailBefore(_ApplyThenFail):
    """对指定命令不发给模拟节点，直接抛出写入失败。"""

    def xfer_hf(self, frame):
        command = _command_of(frame)
        if command == self.command and not self.failed:
            self.failed = True
            raise TimeoutError("注入写入失败")
        return self.inner.xfer_hf(frame)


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
        check("旧卡保留", ledger.get_card("AABBCCDD")["name"] == "老卡")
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
    """另一个进程占用节点时，预读必须在发送任何高频帧之前被拒绝。"""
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

                def xfer_hf(self, frame):
                    self.calls += 1
                    raise AssertionError("预读不应发送高频帧")

            transport = CountingTransport()
            parent_ledger = db.Ledger(path)
            service = svc.Service(transport, parent_ledger)
            try:
                service.read_card()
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


def selftest():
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

    # 2 高频两帧粘连
    two = bytearray(frame + frame)
    g1 = link.hf_frame_slice(two)
    first = bytes(two[g1[0]:g1[1]]) if g1 else b""
    if g1:
        del two[:g1[1]]
    g2 = link.hf_frame_slice(two)
    second = bytes(two[g2[0]:g2[1]]) if g2 else b""
    check("高频两帧粘连可切分", first == frame and second == frame)

    # 3 半帧应继续等
    check("高频半帧等待", link.hf_frame_slice(bytearray(frame[:-1])) is None)

    # 4 Modbus 请求切分
    rq = lp.build_read(0x0C, 0x0080, 3)
    wq = lp.build_write(0x0C, 0x0080, [800])
    check("Modbus 读请求 8 字节", link.lock_request_end(bytearray(rq)) == len(rq) == 8)
    check("Modbus 写请求 11 字节", link.lock_request_end(bytearray(wq)) == len(wq) == 11)

    # 5 Modbus 应答切分：固件回显 11、模拟器标准 8
    resp_read = lp._with_crc(bytes([0x0C, 0x03, 0x06, 0xD0, 0x07, 0x00, 0x00, 0x01, 0x00]))
    resp_write8 = lp._with_crc(bytes([0x0C, 0x10, 0x00, 0x80, 0x00, 0x01]))
    check("Modbus 读应答 11 字节", link.lock_response_end(bytearray(resp_read), 8) == 11)
    check("Modbus 写应答 8 字节", link.lock_response_end(bytearray(resp_write8), 11) == 8)
    check("Modbus 写应答回显 11", link.lock_response_end(bytearray(wq), len(wq)) == 11)

    # 6 金额解析
    check("金额两位小数", db.yuan_to_cents("12.34") == 1234)
    for bad in ("1.234", "-1", "abc", ""):
        try:
            db.yuan_to_cents(bad)
            check("金额非法 %r 被拒" % bad, False, "未抛异常")
        except ValueError:
            check("金额非法 %r 被拒" % bad, True)

    # 7 端到端：TCP 回环 + 模拟节点 + 权限边界
    hf = sim.HfNode()
    uid_registered = bytes([0x39, 0x8B, 0xBE, 0x96])
    uid_new = bytes([0xE9, 0xBB, 0xBE, 0x96])
    uid_partial = bytes([0x12, 0x34, 0x56, 0x78])
    uid_refuse = bytes([0x87, 0x65, 0x43, 0x21])
    uid_history_admin = bytes([0x11, 0x22, 0x33, 0x44])
    card_registered = sim.MifareCard(uid_registered, balance=2000)
    card_new = sim.MifareCard(uid_new, balance=321)
    card_partial = sim.MifareCard(uid_partial, balance=300)
    card_refuse = sim.MifareCard(uid_refuse, balance=55)
    card_refuse.blocks[5] = bytes(16)
    card_history_admin = sim.MifareCard(uid_history_admin, balance=500, permission=2)
    for card in (card_registered, card_new, card_partial, card_refuse, card_history_admin):
        hf.insert(card)
    hf.place(uid_registered)
    lock = sim.LockNode(slave=0x0C)

    try:
        with serve_nodes(hf, lock) as (hf_addr, lock_addr):
            transport = link.SocketTransport(hf_addr, lock_addr, timeout=2.0)
            ledger = db.Ledger(":memory:")
            try:
                transport.open()
                ledger.insert_card("398BBE96", "20240001", "张三", 1, 1)
                ledger.insert_card("11223344", "20240003", "历史管理员卡", 2, 1)
                with tempfile.TemporaryDirectory() as folder:
                    auth_path = os.path.join(folder, "admin_auth.json")
                    auth_mod.initialize_credentials(auth_path, "admin", "test-password")
                    adm = auth_mod.AuthManager(auth_path)
                    service = svc.Service(transport, ledger, adm, source="cli")

                    check("普通模式不持有会话", not service.auth.is_admin())

                    health = service.health_check()
                    check("健康探测高频在线", health["hf"])
                    check("健康探测门禁在线", health["lock"])
                    hf.remove()
                    health = service.health_check()
                    check("无卡时链路仍在线", health["hf"] and health["lock"])
                    hf.place(uid_registered)

                    # A05 凭据缺失或损坏时不建立会话
                    missing = os.path.join(folder, "missing_auth.json")
                    missing_service = svc.Service(
                        transport, ledger, auth_mod.AuthManager(missing), source="cli")
                    try:
                        missing_service.login("admin", "x")
                        check("凭据缺失时登录被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("凭据缺失时登录被拒", not missing_service.auth.is_admin())
                    broken = os.path.join(folder, "broken_auth.json")
                    with open(broken, "w", encoding="utf-8") as handle:
                        handle.write("{not json")
                    broken_service = svc.Service(
                        transport, ledger, auth_mod.AuthManager(broken), source="cli")
                    try:
                        broken_service.login("admin", "x")
                        check("凭据损坏时登录被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("凭据损坏时登录被拒", not broken_service.auth.is_admin())

                    # A02 未登录的管理操作全部拒绝且无副作用
                    before = card_registered.balance()
                    try:
                        service.recharge(500, expected_uid="398BBE96")
                        check("未登录充值被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("未登录充值被拒", card_registered.balance() == before)
                    try:
                        service.issue("李四", "20240202", 0)
                        check("未登录发卡被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("未登录发卡被拒",
                              ledger.get_card("E9BBBE96") is None
                              and card_new.balance() == 321)
                    try:
                        service.set_card_enabled("398BBE96", False)
                        check("未登录改卡状态被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("未登录改卡状态被拒",
                              ledger.get_card("398BBE96")["enabled"] == 1)
                    opens = len(lock.open_events)
                    try:
                        service.manual_open_gate()
                        check("未登录手动开门被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("未登录手动开门被拒", len(lock.open_events) == opens)
                    denied_csv = os.path.join(folder, "denied.csv")
                    try:
                        service.export_csv(denied_csv)
                        check("未登录导出被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("未登录导出被拒", not os.path.exists(denied_csv))

                    # A04 permission=2 只按普通卡使用，不建立管理会话
                    hf.place(uid_history_admin)
                    r = service.borrow(1, 0x0C)
                    check("历史管理员卡按普通卡领用",
                          r["balance"] == 200 and not service.auth.is_admin())

                    # A03/A05 认证
                    try:
                        service.login("admin", "wrong")
                        check("错误密码被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("错误密码被拒", not service.auth.is_admin())
                    check("正确密码登录", service.login("admin", "test-password") == "admin")

                    # A08 未登记卡不能充值
                    hf.place(uid_partial)
                    before = card_partial.balance()
                    try:
                        service.recharge(100, expected_uid="12345678")
                        check("未登记卡充值被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("未登记卡充值被拒", card_partial.balance() == before)

                    # A09 首次发卡与重复发卡
                    hf.place(uid_new)
                    r = service.issue("李四", "20240202", 200,
                                      expected_uid="E9BBBE96", source="cli")
                    check("发卡成功", r["uid"] == "E9BBBE96" and card_new.balance() == 200)
                    check("新卡固定普通权限",
                          ledger.get_card("E9BBBE96")["permission"] == 1
                          and card_new.profile()["permission"] == 1)
                    before = card_new.balance()
                    try:
                        service.issue("李四", "20240202", 900, expected_uid="E9BBBE96")
                        check("重复发卡在写钱包前被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("重复发卡在写钱包前被拒", card_new.balance() == before)

                    # A07 已登记启用卡充值
                    hf.place(uid_registered)
                    r = service.recharge(500, expected_uid="398BBE96", source="cli")
                    check("管理员充值", r["balance"] == 2500 and card_registered.balance() == 2500)
                    check("充值审计关联账号与 UID",
                          any(row["action"] == "topup" and row["actor"] == "admin"
                              and row["target_uid"] == "398BBE96"
                              and row["amount_cents"] == 500
                              for row in ledger.list_audit()))
                    before = card_registered.balance()
                    for amount in (0, -5):
                        try:
                            service.recharge(amount, expected_uid="398BBE96")
                            check("非法充值 %d 被拒" % amount, False, "未抛异常")
                        except svc.ServiceError:
                            check("非法充值 %d 被拒" % amount,
                                  card_registered.balance() == before)
                    try:
                        service.recharge(100, expected_uid="00000000")
                        check("UID 不符被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("UID 不符被拒", card_registered.balance() == before)
                    try:
                        service.recharge(100, expected_uid="398BBE96", expected_balance=1)
                        check("预览余额变化被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("预览余额变化被拒", card_registered.balance() == before)

                    # A14 停用后领用和充值都被拒，再启用恢复
                    service.set_card_enabled("398BBE96", False, source="cli")
                    before = card_registered.balance()
                    try:
                        service.borrow(1, 0x0C)
                        check("停用卡领用被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("停用卡领用被拒", card_registered.balance() == before)
                    try:
                        service.recharge(100, expected_uid="398BBE96")
                        check("停用卡充值被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("停用卡充值被拒", card_registered.balance() == before)
                    service.set_card_enabled("398BBE96", True, source="cli")
                    check("停用卡重新启用",
                          ledger.get_card("398BBE96")["enabled"] == 1)

                    # A15 手动开门、改时长、清零、导出
                    opens = len(lock.open_events)
                    service.manual_open_gate(source="cli")
                    check("管理员手动开门", len(lock.open_events) == opens + 1)
                    service.lock_set_hold(0x0C, 800, source="cli")
                    check("管理员改开锁时长", lock.eeprom[0x0080] == 800)
                    service.lock_reset_count(0x0C, source="cli")
                    check("管理员清零计数", lock.eeprom[0x0081] == 0)
                    exported = os.path.join(folder, "flow.csv")
                    result = service.export_csv(exported, source="cli")
                    check("管理员导出流水",
                          result["count"] >= 3 and os.path.isfile(exported))
                    with open(exported, encoding="utf-8-sig") as handle:
                        text = handle.read()
                    check("导出 CSV 含表头", text.startswith("时间,卡号,类型"))

                    # A12 充值应答超时但设备已写入，核对后只补记一次
                    hf.place(uid_registered)
                    flaky_transport = _ApplyThenFail(transport, rp.CMD_TOP)
                    flaky = svc.Service(flaky_transport, ledger, adm, source="cli")
                    before = card_registered.balance()
                    try:
                        flaky.recharge(500, expected_uid="398BBE96")
                        check("充值超时提示待核对", False, "未抛异常")
                    except svc.ServiceError as exc:
                        check("充值超时提示待核对",
                              "待核对" in str(exc) and card_registered.balance() == before + 500)
                    pending = [row for row in ledger.pending_audits()
                               if row["action"] == "topup"]
                    check("充值超时保留待核对审计",
                          len(pending) == 1 and pending[0]["status"] == "unknown")
                    op_topup = pending[0]["operation_id"]
                    paused = card_registered.balance()
                    try:
                        service.borrow(1, 0x0C)
                        check("待核对卡暂停领用", False, "未抛异常")
                    except svc.ServiceError:
                        check("待核对卡暂停领用", card_registered.balance() == paused)
                    try:
                        service.recharge(100, expected_uid="398BBE96")
                        check("待核对卡暂停充值", False, "未抛异常")
                    except svc.ServiceError:
                        check("待核对卡暂停充值", card_registered.balance() == paused)
                    service.reconcile(op_topup, source="cli")
                    rows = [row for row in ledger.list_ledger(1000)
                            if row["operation_id"] == op_topup]
                    check("核对后只补记一次流水", len(rows) == 1)
                    check("核对后审计为 reconciled",
                          ledger.get_audit(op_topup)["status"] == "reconciled")
                    try:
                        service.reconcile(op_topup, source="cli")
                        check("已完成操作不可重复核对", False, "未抛异常")
                    except svc.ServiceError:
                        check("已完成操作不可重复核对",
                              len([row for row in ledger.list_ledger(1000)
                                   if row["operation_id"] == op_topup]) == 1)

                    # A13 钱包初始化后写附属块失败，保留待核对且不重复初始化
                    hf.place(uid_partial)
                    failing_transport = _ApplyThenFail(transport, rp.CMD_PROFILE)
                    failing = svc.Service(failing_transport, ledger, adm, source="cli")
                    try:
                        failing.issue("王五", "20240303", 700,
                                      expected_uid="12345678")
                        check("发卡附属块失败保留待核对", False, "未抛异常")
                    except svc.ServiceError as exc:
                        check("发卡附属块失败保留待核对",
                              "待核对" in str(exc) and card_partial.balance() == 700)
                    pending = [row for row in ledger.pending_audits()
                               if row["target_uid"] == "12345678"
                               and row["action"] == "issue"]
                    check("发卡失败保留待处理审计",
                          len(pending) == 1 and pending[0]["status"] == "unknown")
                    op_issue = pending[0]["operation_id"]
                    before = card_partial.balance()
                    try:
                        service.issue("王五", "20240303", 700,
                                      expected_uid="12345678")
                        check("待核对 UID 常规发卡被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("待核对 UID 常规发卡被拒",
                              card_partial.balance() == before
                              and ledger.get_card("12345678") is None)
                    service.reconcile(op_issue, source="cli")
                    check("核对后恢复发卡登记",
                          ledger.get_card("12345678")["name"] == "王五")
                    check("核对不重新初始化钱包", card_partial.balance() == 700)
                    check("回包丢失路径块 5 已写入",
                          card_partial.blocks[5][:2] == bytes([1, 1]))
                    check("回包丢失路径只记一条发卡流水",
                          len([row for row in ledger.list_ledger(1000)
                               if row["operation_id"] == op_issue]) == 1)

                    # 设备明确拒绝写块 5：核对先保留，确认后只补写块 5
                    hf.place(uid_refuse)
                    refusing_transport = _FailBefore(transport, rp.CMD_PROFILE)
                    refusing = svc.Service(refusing_transport, ledger, adm, source="cli")
                    try:
                        refusing.issue("赵六", "20240404", 700,
                                      expected_uid="87654321")
                        check("设备拒绝写块 5 保留待核对", False, "未抛异常")
                    except svc.ServiceError:
                        check("设备拒绝写块 5 保留待核对",
                              card_refuse.balance() == 700
                              and card_refuse.blocks[5] == bytes(16))
                    pending = [row for row in ledger.pending_audits()
                               if row["target_uid"] == "87654321"
                               and row["action"] == "issue"]
                    check("拒绝写块 5 保留待处理审计",
                          len(pending) == 1 and pending[0]["status"] == "unknown")
                    op_refuse = pending[0]["operation_id"]
                    try:
                        service.reconcile(op_refuse, source="cli")
                        check("块 5 缺失时核对暂停", False, "未抛异常")
                    except svc.ProfileIncomplete:
                        check("块 5 缺失时核对暂停",
                              ledger.get_card("87654321") is None
                              and card_refuse.blocks[5] == bytes(16))
                    service.reconcile(op_refuse, rewrite_profile=True, source="cli")
                    check("确认后只补写块 5 并恢复登记",
                          ledger.get_card("87654321")["name"] == "赵六"
                          and card_refuse.blocks[5][:2] == bytes([1, 1]))
                    check("补写块 5 不重新初始化钱包", card_refuse.balance() == 700)
                    check("拒绝写块 5 路径只记一条发卡流水",
                          len([row for row in ledger.list_ledger(1000)
                               if row["operation_id"] == op_refuse]) == 1)

                    # status 的权限口径
                    service.logout(source="cli")
                    ordinary_status = service.status_text()
                    check("普通状态不显示流水汇总", "流水：" not in ordinary_status)
                    service.login("admin", "test-password", source="cli")
                    admin_status = service.status_text()
                    check("管理员状态显示流水汇总", "流水：" in admin_status)
                    service.logout(source="cli")
                    after_logout_csv = os.path.join(folder, "after_logout.csv")
                    try:
                        service.export_csv(after_logout_csv)
                        check("退出后导出被拒", False, "未抛异常")
                    except svc.ServiceError:
                        check("退出后导出被拒", not os.path.exists(after_logout_csv))
            finally:
                transport.close()
                ledger.close()
    except Exception as exc:
        check("端到端未抛异常", False, "%s: %s" % (type(exc).__name__, exc))

    _migration_cases(check)
    _preview_lock_cases(check)

    passed = 0
    for name, ok, detail in cases:
        passed += ok
        line = "%-26s %s" % (name, "PASS" if ok else "FAIL")
        if detail and not ok:
            line += "   " + str(detail)
        print(line)
    print("")
    print("%d / %d 通过" % (passed, len(cases)))
    return passed == len(cases)


# ------------------------------------------------------------------- 真机探测
def probe(cfg):
    print("连接方式：WiFi %s / %s"
          % (link.fmt_addr(cfg["hf_addr"]), link.fmt_addr(cfg["lock_addr"])))
    transport = link.SocketTransport(cfg["hf_addr"], cfg["lock_addr"], cfg["timeout"])
    try:
        transport.open()
    except OSError as exc:
        print("连接失败：%s" % exc)
        print("")
        print("排查顺序：")
        print("  1 节点是否上电，S1 是否拨到中间")
        print("  2 PC 是否连上 12 号节点的 AP（FRO-RFID-xxxx，密码 12345678）")
        print("  3 地址是否与 config.ini 一致（出厂 .161:4001 / .166:4001）")
        print("  4 也可先用 TCP&UDP 测试工具手动连一次确认")
        return 1

    ok = True
    try:
        print("高频节点 %s" % link.fmt_addr(cfg["hf_addr"]))
        t0 = time.time()
        resp = transport.xfer_hf(rp.build(rp.CMD_REQUEST, bytes([0x52])))
        cost = (time.time() - t0) * 1000
        cmd, status, data, rule = rp.parse(resp)
        if status == 0:
            print("  寻卡成功：ATQA %s（校验规则 %s，往返 %.0f ms）"
                  % (" ".join("%02X" % b for b in data), rule, cost))
        else:
            print("  链路正常，但寻卡返回 %s（卡没放天线上？）"
                  % rp.fault_text(status))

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
    print("结论：%s" % ("两条 WiFi 链路都通，可以演示" if ok else "存在失败项，见上面的提示"))
    return 0 if ok else 1


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    from start import load_config

    ap = argparse.ArgumentParser(description="WiFi 链路自检")
    ap.add_argument("--selftest", action="store_true", help="本机回环自测，不需要硬件")
    ap.add_argument("--scan", action="store_true", help="只打印 config.ini 的解析结果")
    ap.add_argument("--hf", default=None, help="高频节点地址，覆盖 config.ini")
    ap.add_argument("--lock", default=None, help="门禁节点地址，覆盖 config.ini")
    ap.add_argument("--timeout", type=float, default=None, help="单次收发超时秒数")
    args = ap.parse_args()

    if args.selftest:
        return 0 if selftest() else 1

    cfg = load_config()
    if args.hf:
        cfg["hf_addr"] = link.parse_addr(args.hf)
    if args.lock:
        cfg["lock_addr"] = link.parse_addr(args.lock)
    if args.timeout:
        cfg["timeout"] = float(args.timeout)

    if args.scan:
        print("模式：%s" % cfg["mode"])
        print("高频：%s" % link.fmt_addr(cfg["hf_addr"]))
        print("门禁：%s" % link.fmt_addr(cfg["lock_addr"]))
        print("超时：%.1f 秒" % cfg["timeout"])
        print("串口回退：%s / %s" % (cfg["port_hf"], cfg["port_lock"]))
        return 0

    return probe(cfg)


if __name__ == "__main__":
    sys.exit(main())
