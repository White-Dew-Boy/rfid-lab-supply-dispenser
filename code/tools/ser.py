# -*- coding: utf-8 -*-
"""串口收发助手：向节点发 AA BB 帧，打印十六进制返回。

用法：
  python ser.py COM8 "AA BB 06 00 00 00 01 02 52 51"
  python ser.py COM8 --raw "AA BB 06 ..."     不解析，只打印原始字节
"""
import sys
import time

import serial


def hexs(b):
    return " ".join("%02X" % x for x in b)


def parse_aa_bb(buf):
    """从缓冲区里切出 AA BB 帧，返回 [(帧字节, 状态)]。"""
    out = []
    i = 0
    while i < len(buf) - 1:
        if buf[i] != 0xAA or buf[i + 1] != 0xBB:
            i += 1
            continue
        if i + 6 > len(buf):
            break
        ln = buf[i + 2] | (buf[i + 3] << 8)
        total = 2 + 2 + ln
        if i + total > len(buf):
            break
        frame = buf[i:i + total]
        # 校验：命令码起算。错误帧为 设备号^状态码。
        d = frame[4:]
        body = d[2:]           # 命令码(2) + 数据
        chk = frame[-1]
        calc_all = 0
        for x in body[:-1]:
            calc_all ^= x
        ok_all = (calc_all == chk)
        # 错误帧：长度 06 时 body = 命令(2) + 状态码(1) + 校验(1)
        ok_err = False
        if len(body) == 3:
            ok_err = ((frame[6] ^ frame[7] ^ body[0]) & 0xFF) == chk
        out.append((frame, "ok" if ok_all else ("err-ok" if ok_err else "chk?")))
        i += total
    return out


def main():
    port = sys.argv[1]
    raw_mode = "--raw" in sys.argv
    payload = [a for a in sys.argv[2:] if a != "--raw"][0]
    data = bytes(int(x, 16) for x in payload.split())

    ser = serial.Serial(port, 9600, bytesize=8, parity="N", stopbits=1, timeout=1.0)
    ser.reset_input_buffer()
    time.sleep(0.15)
    ser.write(data)
    ser.flush()
    time.sleep(0.35)
    buf = ser.read(256)
    ser.close()

    print("发送: " + hexs(data))
    if not buf:
        print("返回: （无）")
        return 0
    print("原始: " + hexs(buf))
    if raw_mode:
        return 0
    for frame, st in parse_aa_bb(buf):
        print("帧[%s]: %s" % (st, hexs(frame)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
