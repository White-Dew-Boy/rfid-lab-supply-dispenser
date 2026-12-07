# -*- coding: utf-8 -*-
"""门禁节点 Modbus 探针：多发几次，打印收到的原始字节。"""
import time

import serial

FRAMES = [
    "0C 03 00 80 00 03 05 3E",
    "0C 03 00 80 00 01 85 BE",
    "0C 03 00 00 00 01 85 D5",
]

for port in ("COM2",):
    for frame in FRAMES:
        data = bytes(int(x, 16) for x in frame.split())
        try:
            s = serial.Serial(port, 9600, bytesize=8, parity="N",
                              stopbits=1, timeout=1.5)
            s.reset_input_buffer()
            s.reset_output_buffer()
            time.sleep(0.2)
            s.write(data)
            s.flush()
            buf = s.read(64)
            s.close()
            print("%s 发送 %-26s 收到 %2d 字节: %s" % (
                port, frame, len(buf), " ".join("%02X" % b for b in buf) or "（无）"))
        except Exception as e:
            print("%s 异常: %r" % (port, e))
        time.sleep(0.3)
