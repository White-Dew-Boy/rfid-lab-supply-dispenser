# -*- coding: utf-8 -*-
"""门禁节点完整验证：清次数、开锁、读次数，每步清空接收缓冲。"""
import sys
import time

import serial

sys.path.insert(0, r"D:\1\1university\31\RFID实验\课设\tools")
from lock_cmd import frame_read, frame_write

ADDR = 0x0C


def crc16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b & 0xFF
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def unlock_frame():
    body = bytes([ADDR, 0x10, 0x00, 0x78, 0x00, 0x01, 0x02, 0x00, 0x01])
    c = crc16(body)
    return body + bytes([c & 0xFF, (c >> 8) & 0xFF])


def hx(b):
    return " ".join("%02X" % x for x in b)


class Link:
    def __init__(self, port):
        self.s = serial.Serial(port, 9600, bytesize=8, parity="N",
                               stopbits=1, timeout=1.0)

    def xfer(self, data, note):
        self.s.reset_input_buffer()
        time.sleep(0.3)
        self.s.write(data)
        self.s.flush()
        time.sleep(0.5)
        buf = self.s.read(64)
        print("%-12s 发: %s" % (note, hx(data)))
        print("%-12s 收: %s" % ("", hx(buf) if buf else "（无）"))
        return buf

    def read_cfg(self, note):
        buf = self.xfer(frame_read(0x0080, 3), note)
        if len(buf) >= 9:
            print("%-12s   -> 时长=%d ms 次数=%d 版本=%d" % (
                "", buf[3] | (buf[4] << 8), buf[5] | (buf[6] << 8),
                buf[7] | (buf[8] << 8)))
        return buf

    def close(self):
        self.s.close()


def main():
    port = sys.argv[1] if len(sys.argv) > 1 else "COM2"
    L = Link(port)
    try:
        L.xfer(frame_write(0x0081, [0x00, 0x00]), "清次数")
        L.read_cfg("确认归零")
        L.xfer(unlock_frame(), "开锁")
        print("   >>> 观察电控锁动作，等待 3 秒 <<<")
        time.sleep(3)
        L.read_cfg("开锁后")
    finally:
        L.close()


if __name__ == "__main__":
    main()
