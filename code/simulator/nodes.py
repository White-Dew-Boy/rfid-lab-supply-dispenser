# -*- coding: utf-8 -*-
"""低频读卡、柜内高频盘点和门禁节点模拟。"""

from host import lock_proto as lp
from host import rfid_proto as rp

FAULT_NO_CARD = 20


class LfNode:
    """模拟 4 号低频节点。请求固定 FF FF 0A，应答为 5 字节卡号或单字节 FF。"""

    def __init__(self, uid=None, mode="tag"):
        self.uid = bytes(uid) if uid is not None else None
        self.mode = mode              # tag / absent / empty / uncertain / drop
        self.split_next = False       # 下一次应答拆成两段发送
        self.requests = 0

    def set_uid(self, uid):
        self.uid = bytes(uid) if uid is not None else None

    def set_mode(self, mode):
        self.mode = mode

    def handle(self, frame):
        if bytes(frame) != b"\xFF\xFF\x0A":
            return b""
        self.requests += 1
        if self.mode == "drop":
            return b""
        if self.mode == "empty":
            return b""
        if self.mode == "uncertain":
            return (self.uid or bytes([0x11, 0x22, 0x33, 0x44, 0x55]))[:3]
        if self.mode == "absent" or self.uid is None:
            return b"\xFF"
        return self.uid


class HfNode:
    """
    模拟高频节点，按天线通道保存标签 UID。

    多路选路按实训 5 固件把请求帧原样回显（AA BB 06 00 00 00 FF 11 通道 校验），
    没有状态字节。放入、移走和单轮漏读通过 antennas 与 miss_next 控制。
    """

    def __init__(self):
        self.antennas = {}
        self.current_ant = 1
        self.miss_next = {}
        self.drop = False
        self.request_fault = None    # 强制寻卡返回的状态码，用于模拟射频异常

    def place_on(self, channel, uid):
        self.antennas[int(channel)] = bytes(uid)

    def remove_from(self, channel):
        self.antennas.pop(int(channel), None)

    def move_tag(self, uid, channel):
        uid = bytes(uid)
        for key in list(self.antennas):
            if self.antennas[key] == uid:
                del self.antennas[key]
        self.place_on(channel, uid)

    def miss_once(self, channel):
        """让指定通道下一次寻卡返回无卡，用于模拟单轮漏读。"""
        channel = int(channel)
        self.miss_next[channel] = self.miss_next.get(channel, 0) + 1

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
        if self.drop:
            return b""
        command = frame[6] | (frame[7] << 8)
        payload = rp._unescape(frame, 8, len(frame) - 1)

        if command == rp.CMD_ANT_SELECT:
            channel = payload[0] if payload else 0
            if 1 <= channel <= 8:
                self.current_ant = channel
            # 实训 5 固件的 antsel() 把请求帧原样回显，没有状态字节
            return bytes(frame[:10])

        uid = self.antennas.get(self.current_ant)

        if command == rp.CMD_REQUEST:
            if self.request_fault is not None:
                return self._err(command, int(self.request_fault))
            if self.antennas and self.miss_next.get(self.current_ant, 0) > 0:
                self.miss_next[self.current_ant] -= 1
                return self._err(command, FAULT_NO_CARD)
            if uid is None:
                return self._err(command, FAULT_NO_CARD)
            return self._ok(command, bytes([0x04, 0x00]))

        if command == rp.CMD_ANTICOLL:
            if uid is None:
                return self._err(command, FAULT_NO_CARD)
            return self._ok(command, uid)

        return self._err(command, 11)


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
        self.drop_ack_once_on_open = False
        self.reply_register_override = None   # 用有效 CRC 回一个错误寄存器
        self.reply_count_override = None
        self.echo_write_reply = False         # True 时整帧回显写请求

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
            drop_ack = False
            for i in range(0, len(data), 2):
                reg = start + i // 2
                self.eeprom[reg] = data[i] | (data[i + 1] << 8)
                if reg == 0x0078 and data[i + 1] == 0x01:
                    self.open_lock()
                    if self.drop_ack_once_on_open:
                        self.drop_ack_once_on_open = False
                        drop_ack = True
            if drop_ack:
                return b""
            if self.echo_write_reply:
                return bytes(frame)
            reply_start = (self.reply_register_override
                           if self.reply_register_override is not None else start)
            reply_count = (self.reply_count_override
                           if self.reply_count_override is not None else nbytes // 2)
            return lp._with_crc(bytes([self.slave, 0x10,
                                       (reply_start >> 8) & 0xFF, reply_start & 0xFF,
                                       (reply_count >> 8) & 0xFF, reply_count & 0xFF]))

        return b""

    def open_lock(self):
        self.eeprom[0x0081] += 1
        self.open_events.append(self.eeprom[0x0080])
        return self.eeprom[0x0080]
