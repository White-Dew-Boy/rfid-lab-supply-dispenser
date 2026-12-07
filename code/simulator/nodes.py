# -*- coding: utf-8 -*-
"""
假串口：在内存里模拟 hf_node 与 lock_node，行为对齐固件实现

用途
  实验箱只在课堂开放，无法边写边测。本模块让上位机的完整流程
  （寻卡、读钱包、扣款、余额不足、开锁、流水）在无硬件时跑通，
  课堂现场只需把 serial_port 换成真实端口。

对齐依据
  hf_node 侧：命令码分派见 MAIN.C 第 98 行起，值块原语见 0x020A 至 0x020D，
             新增命令 0x0601 至 0x0605 为本课设实现，帧格式见 rfid_proto。
  lock_node 侧：Modbus 帧与 CRC 见固件 Write_Sense 与 crc.c，
             寄存器 0x0080 与 0x0081 为本课设实现，帧格式见 lock_proto。

模拟的物理约束
  - 一张 M1 卡同一时刻只在一个读头上，拔卡后寻卡返回 FAULT20
  - 值块余额不足返回 25，不写卡，不回绕
  - 加值溢出返回 28
  - 非值块格式的块做值块运算返回 26
  - 开锁时长与次数存在模拟 EEPROM 里，掉电不丢
"""

from host import lock_proto as lp
from host import rfid_proto as rp

FAULT_NO_CARD = 20
FAULT_AUTH = 22
FAULT_READ = 23
FAULT_WRITE = 24


class MifareCard:
    """一张 M1 卡。块 0 为出厂区，块 4 为钱包，块 5 为附属信息。"""

    def __init__(self, uid, balance=0, permission=1, card_type=1, staff="00000000"):
        self.uid = bytes(uid)
        self.blocks = {}
        self.blocks[0] = bytes(uid) + bytes(12)
        for b in range(1, 64):
            if b % 4 == 3:
                self.blocks[b] = bytes([0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x07, 0x80, 0x69,
                                        0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF])
            else:
                self.blocks[b] = bytes(16)
        self.blocks[4] = rp.build_value_block(balance, 4)
        self.blocks[5] = self._profile(permission, card_type, staff)

    @staticmethod
    def _profile(permission, card_type, staff):
        raw = staff.encode("ascii")[:8].ljust(8, b"0")
        return bytes([permission, card_type]) + raw + bytes([0x01, 0x00, 0x00, 0x00, 0x00, 0x00])

    def balance(self):
        return rp.from_u32(self.blocks[4])

    def profile(self):
        b = self.blocks[5]
        return {
            "permission": b[0],
            "card_type": b[1],
            "staff": b[2:10].decode("ascii", "replace").rstrip("0") or "0",
            "version": b[10],
        }


class HfNode:
    """模拟 3 号高频节点。命令分派与应答组帧都照固件走。"""

    def __init__(self, cards=None, uid_map=None):
        self.cards = cards or []
        self.present = None
        self.snr = None
        self.selected = False
        self.uid_map = uid_map or {}

    def insert(self, card):
        self.cards.append(card)
        if card.uid not in self.uid_map:
            self.uid_map[card.uid] = card

    def place(self, uid):
        self.present = self.uid_map.get(uid)
        self.selected = False
        return self.present is not None

    def remove(self):
        self.present = None
        self.snr = None
        self.selected = False

    def _ok(self, command, data=b""):
        body = bytes([0x00, 0x00, command & 0xFF, (command >> 8) & 0xFF, 0x00]) + bytes(data)
        return bytes([rp.HEAD1, rp.HEAD2, (len(body) + 1) & 0xFF, 0x00]) + self._esc(body) + bytes([rp._xor(body)])

    def _err(self, command, code):
        body = bytes([0x00, 0x00, command & 0xFF, (command >> 8) & 0xFF, code])
        return bytes([rp.HEAD1, rp.HEAD2, (len(body) + 1) & 0xFF, 0x00]) + self._esc(body) + bytes([code])

    @staticmethod
    def _esc(body):
        out = bytearray()
        for b in body:
            out.append(b)
            if b == rp.HEAD1:
                out.append(0x00)
        return bytes(out)

    def handle(self, frame):
        """接收一帧下发，返回一帧应答。帧格式按 rfid_proto 校验。"""
        command = frame[6] | (frame[7] << 8)
        payload = rp._unescape(frame, 8, len(frame) - 1)

        if command == rp.CMD_REQUEST:
            if self.present is None:
                return self._err(command, FAULT_NO_CARD)
            return self._ok(command, bytes([0x04, 0x00]))

        if command == rp.CMD_ANTICOLL:
            if self.present is None:
                return self._err(command, FAULT_NO_CARD)
            self.snr = self.present.uid
            return self._ok(command, self.snr)

        if command == rp.CMD_SELECT:
            if self.present is None or self.snr is None:
                return self._err(command, FAULT_NO_CARD)
            if bytes(payload[:4]) != self.snr:
                return self._err(command, 10)
            self.selected = True
            return self._ok(command, bytes([0x08]))

        if command == rp.CMD_AUTH:
            if self.present is None or not self.selected:
                return self._err(command, 22)
            return self._ok(command)

        if command in (rp.CMD_PAY, rp.CMD_TOP, rp.CMD_READ, rp.CMD_INIT, rp.CMD_PROFILE):
            return self._wallet(command, payload)

        if command == rp.CMD_READ_BLOCK:
            return self._read_block(command, payload)

        if command in (rp.CMD_INITVAL, rp.CMD_DECREMENT, rp.CMD_INCREMENT, rp.CMD_READVAL):
            return self._raw_value(command, payload)

        return self._err(command, 11)

    def _wallet(self, command, payload):
        if self.present is None:
            return self._err(command, FAULT_NO_CARD)

        card = self.present
        block_no = payload[0]
        if block_no < 1 or block_no > 63:
            return self._err(command, 11)

        if command == rp.CMD_READ:
            block = card.blocks[block_no]
            if not rp.value_block_ok(block, block_no):
                return self._err(command, 26)
            return self._ok(command, block + rp.u32(rp.from_u32(block)))

        if command == rp.CMD_INIT:
            amount = rp.from_u32(payload, 1)
            if amount > 0x7FFFFFFF:
                return self._err(command, 11)
            card.blocks[block_no] = rp.build_value_block(amount, block_no)
            if not rp.value_block_ok(card.blocks[block_no], block_no):
                return self._err(command, 27)
            return self._ok(command)

        if command == rp.CMD_PROFILE:
            perm = payload[1]
            ctype = payload[2]
            staff = bytes(payload[3:11])
            card.blocks[block_no] = bytes([perm, ctype]) + staff + bytes([0x01, 0, 0, 0, 0, 0])
            back = card.blocks[block_no]
            if back[0] != perm or back[1] != ctype:
                return self._err(command, 27)
            return self._ok(command)

        amount = rp.from_u32(payload, 1)
        block = card.blocks[block_no]
        if not rp.value_block_ok(block, block_no):
            return self._err(command, 26)

        old = rp.from_u32(block)
        if command == rp.CMD_PAY:
            if old < amount:
                return self._err(command, 25)
            new = old - amount
        else:
            if old > 0xFFFFFFFF - amount:
                return self._err(command, 28)
            new = old + amount

        card.blocks[block_no] = rp.build_value_block(new, block_no)
        back = rp.from_u32(card.blocks[block_no])
        if back != new or not rp.value_block_ok(card.blocks[block_no], block_no):
            card.blocks[block_no] = rp.build_value_block(old, block_no)
            return self._err(command, 27)
        return self._ok(command, rp.u32(new))

    def _read_block(self, command, payload):
        if self.present is None:
            return self._err(command, FAULT_NO_CARD)
        block_no = payload[0]
        if block_no > 63:
            return self._err(command, 11)
        return self._ok(command, self.present.blocks[block_no])

    def _raw_value(self, command, payload):
        """0x020A 至 0x020D 的原语行为，保留以复现原固件的缺陷。"""
        if self.present is None:
            return self._err(command, FAULT_NO_CARD)
        card = self.present
        block_no = payload[0]
        block = card.blocks[block_no]

        if command == rp.CMD_READVAL:
            return self._ok(command, rp.u32(rp.from_u32(block)))

        if command == rp.CMD_INITVAL:
            value = rp.from_u32(payload, 1)
            card.blocks[block_no] = rp.build_value_block(value, block_no)
            return self._ok(command)

        amount = rp.from_u32(payload, 1)
        old = rp.from_u32(block)
        if command == rp.CMD_DECREMENT:
            new = (old - amount) & 0xFFFFFFFF
        else:
            new = (old + amount) & 0xFFFFFFFF
        card.blocks[block_no] = rp.build_value_block(new, block_no)
        return self._ok(command)


class LockNode:
    """模拟 12 号门禁节点。除 Modbus 外还有 FF 30 专用帧用于配地址。"""

    def __init__(self, slave=0x0C):
        self.slave = slave
        self.eeprom = {
            0x0080: 2000,
            0x0081: 0,
            0x0082: 0x0001,
        }
        self.last_open_ms = 0
        self.open_events = []

    def handle(self, frame):
        if len(frame) >= 2 and frame[0] == 0xFF and frame[1] == 0x30:
            self.eeprom[0x0080] = (frame[2] << 8) | frame[3]
            return bytes([frame[0], 0x30]) + bytes(frame[2:6])

        if len(frame) < 8:
            return b""

        func = frame[1]
        if func == 0x03:
            start = (frame[2] << 8) | frame[3]
            count = (frame[4] << 8) | frame[5]
            if start == 0x0080 and count == 3:
                vals = [self.eeprom[0x0080], self.eeprom[0x0081], self.eeprom[0x0082]]
            else:
                vals = [self.eeprom.get(start + i, 0) for i in range(count)]
            body = bytes([self.slave, 0x03, len(vals) * 2])
            for v in vals:
                body += bytes([v & 0xFF, (v >> 8) & 0xFF])
            return lp._with_crc(body)

        if func == 0x10:
            start = (frame[2] << 8) | frame[3]
            nbytes = frame[6]
            data = frame[7:7 + nbytes]
            for i in range(0, len(data), 2):
                reg = start + i // 2
                self.eeprom[reg] = data[i] | (data[i + 1] << 8)
                if reg == 0x0078 and data[i + 1] == 0x01:
                    self.open_lock()
            return lp._with_crc(bytes([self.slave, 0x10,
                                       (start >> 8) & 0xFF, start & 0xFF,
                                       ((nbytes // 2) >> 8) & 0xFF, (nbytes // 2) & 0xFF]))

        return b""

    def open_lock(self):
        self.eeprom[0x0081] += 1
        self.open_events.append(self.eeprom[0x0080])
        return self.eeprom[0x0080]
