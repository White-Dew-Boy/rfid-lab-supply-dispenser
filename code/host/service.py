# -*- coding: utf-8 -*-
"""
业务层：把两个节点、本地库与界面串起来

一层一件事
  Transport  只管字节收发，三种实现：模拟（内存）、串口（USB 转串口线）、
             WiFi（节点自带的 HLK-RM04，TCP 透传，见 link.SocketTransport）
  Service    只管业务动作：读卡、扣款开锁、充值、发卡、改配置
  UI / CLI   只管呈现

扣款与开锁分两条链路，先扣款成功再开锁，扣款失败绝不开锁。
这一点与实训 4 的差别在于顺序被判据约束，不再是两条互不相关的指令。
"""

from pathlib import Path
import sys
import time

import lock_proto as lp
import rfid_proto as rp
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from simulator import nodes as sim


class SimTransport:
    """内存传输，用来在无硬件时跑通全流程。"""

    def __init__(self, hf, lock):
        self.hf = hf
        self.lock = lock
        self.name = "模拟"

    def open(self):
        return True

    def close(self):
        return True

    def xfer_hf(self, frame):
        return self.hf.handle(frame)

    def xfer_lock(self, frame):
        return self.lock.handle(frame)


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


class Service:
    def __init__(self, transport, ledger):
        self.t = transport
        self.ledger = ledger
        self.current = None

    # ---------------------------------------------------------------- 卡与节点
    def ping_hf(self):
        r = self.t.xfer_hf(rp.build(rp.CMD_REQUEST, bytes([0x52])))
        cmd, st, data, _ = rp.parse(r)
        return st == 0

    def read_uid(self):
        """
        寻卡、防冲突、选卡，返回 4 字节 UID 的大写十六进制串。

        选卡必须做：卡片只有收到含自身 UID 的 SELECT 后进入激活状态，
        此后才接受认证与读写。缺这一步认证会返回 FAULT22。
        """
        r = self.t.xfer_hf(rp.build(rp.CMD_REQUEST, bytes([0x52])))
        cmd, st, data, _ = rp.parse(r)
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

    def pay(self, block, amount):
        r = self.t.xfer_hf(rp.build(rp.CMD_PAY, bytes([block]) + rp.u32(amount)))
        cmd, st, data, _ = rp.parse(r)
        if st != 0:
            raise ServiceError(rp.fault_text(st))
        return rp.from_u32(data) if len(data) >= 4 else 0

    def topup(self, block, amount):
        r = self.t.xfer_hf(rp.build(rp.CMD_TOP, bytes([block]) + rp.u32(amount)))
        cmd, st, data, _ = rp.parse(r)
        if st != 0:
            raise ServiceError(rp.fault_text(st))
        return rp.from_u32(data) if len(data) >= 4 else 0

    def init_wallet(self, block, amount):
        r = self.t.xfer_hf(rp.build(rp.CMD_INIT, bytes([block]) + rp.u32(amount)))
        cmd, st, data, _ = rp.parse(r)
        if st != 0:
            raise ServiceError(rp.fault_text(st))

    def write_profile(self, block, permission, card_type, staff):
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
        """
        last = None
        for _ in range(tries):
            r = self.t.xfer_lock(frame)
            try:
                return lp.parse_response(r, expect_slave=slave)
            except ValueError as exc:
                last = exc
                time.sleep(0.8)
        raise last

    def lock_config(self, slave):
        s, f, data = self._lock_xfer(lp.build_read(slave, 0x0080, 3), slave)
        vals = lp.regs_from_bytes(data)
        return {"hold_ms": vals[0], "count": vals[1], "version": vals[2]}

    def lock_set_hold(self, slave, hold_ms):
        self._lock_xfer(lp.build_write(slave, 0x0080, [hold_ms]), slave)

    def open_gate(self, slave):
        """
        发开锁指令：写寄存器 0x0078，帧由 lp.build_unlock 生成。

        读配置放在开锁之后。开锁本身会占住固件主循环一个完整时长，
        先读再开会让下一次领用的读配置撞上尚未结束的动作。
        """
        self._lock_xfer(lp.build_unlock(slave), slave)
        cfg = self.lock_config(slave)
        return {"hold_ms": cfg["hold_ms"], "count": cfg["count"]}

    def lock_reset_count(self, slave):
        self._lock_xfer(lp.build_write(slave, 0x0081, [0]), slave)

    # ---------------------------------------------------------------- 业务流程
    def borrow(self, goods_id, slave=0x0C, block=4):
        """
        借出一次。顺序固定：读卡、查台账、查余额、扣款、开锁、记账。

        扣款成功后才发开锁，开锁失败只记账不退款，由界面提示人工处理。
        """
        uid = self.read_uid()
        card = self.ledger.get_card(uid)
        if card is None:
            self.ledger.add_ledger(uid, "borrow", 0, 0, 99, "卡未登记")
            raise ServiceError("卡 %s 未登记，请先在管理页发卡" % uid)
        if not card["enabled"]:
            self.ledger.add_ledger(uid, "borrow", 0, 0, 98, "卡已停用")
            raise ServiceError("卡 %s 已停用" % uid)

        goods = None
        for g in self.ledger.list_goods(only_enabled=False):
            if g["id"] == goods_id:
                goods = g
                break
        if goods is None:
            raise ServiceError("商品 %d 不存在" % goods_id)

        balance, _ = self.read_wallet(block)
        if balance < goods["price"]:
            self.ledger.add_ledger(uid, "borrow", goods["price"], balance, 25,
                                   "余额不足，需 %d 分" % goods["price"])
            raise ServiceError("余额不足：余额 %d 分，需 %d 分" % (balance, goods["price"]))

        new_balance = self.pay(block, goods["price"])

        try:
            hold = self.open_gate(slave)["hold_ms"]
            self.ledger.add_ledger(uid, "borrow", goods["price"], new_balance, 0,
                                   "%s，开锁 %d ms" % (goods["name"], hold))
        except Exception as exc:
            self.ledger.add_ledger(uid, "borrow", goods["price"], new_balance, 97,
                                   "已扣款但开锁失败：%s" % exc)
            raise ServiceError("已扣款 %d 分，但开锁失败：%s" % (goods["price"], exc))

        return {"uid": uid, "goods": goods["name"], "paid": goods["price"],
                "balance": new_balance, "hold_ms": hold}

    def recharge(self, amount, slave=0x0C, block=4):
        uid = self.read_uid()
        if self.ledger.get_card(uid) is None:
            self.ledger.add_ledger(uid, "topup", amount, 0, 99, "卡未登记")
            raise ServiceError("卡 %s 未登记" % uid)
        balance, _ = self.read_wallet(block)
        new_balance = self.topup(block, amount)
        self.ledger.add_ledger(uid, "topup", amount, new_balance, 0, "充值")
        return {"uid": uid, "amount": amount, "balance": new_balance}

    def issue(self, name, staff, permission=1, card_type=1, init_balance=0, block=4):
        """发卡：初始化钱包块、写附属信息、登记台账。"""
        uid = self.read_uid()
        self.init_wallet(block, init_balance)
        self.write_profile(5, permission, card_type, staff)
        self.ledger.upsert_card(uid, staff, name, permission)
        self.ledger.add_ledger(uid, "issue", init_balance, init_balance, 0, "发卡")
        return {"uid": uid, "staff": staff, "name": name, "balance": init_balance}

    def status_text(self):
        out = ["传输：%s" % self.t.name]
        try:
            out.append("高频节点：%s" % ("在线" if self.ping_hf() else "寻卡无响应"))
        except Exception as exc:
            out.append("高频节点：异常 %s" % exc)
        try:
            cfg = self.lock_config(0x0C)
            out.append("门禁节点：开锁 %d ms，已开 %d 次" % (cfg["hold_ms"], cfg["count"]))
        except Exception as exc:
            out.append("门禁节点：异常 %s" % exc)
        s = self.ledger.summary()
        out.append("流水：共 %d 条，成功 %d，失败 %d，累计消费 %d 分"
                   % (s["total"], s["ok"], s["fail"], s["spent"]))
        return "\n".join(out)


def build_sim(ledger, balance=2000):
    """构造一套模拟环境，供自测与演示排练使用。"""
    uid = bytes([0x69, 0x20, 0xC8, 0x96])
    card = sim.MifareCard(uid, balance=balance)
    hf = sim.HfNode()
    hf.insert(card)
    hf.place(uid)
    lock = sim.LockNode(slave=0x0C)
    return Service(SimTransport(hf, lock), ledger), card
