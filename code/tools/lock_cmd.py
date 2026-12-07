# -*- coding: utf-8 -*-
"""按固件 crc.c 的算法算 Modbus CRC-16，并发送帧。

cal_crc 为初值 0xFFFF、多项式 0xA001 的标准 Modbus CRC，
发送时低字节在前（见 Write_Sense/RX1_Buffer 的比对方式）。
"""
import sys
import time

import serial

ADDR = 0x0C


def crc16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b & 0xFF
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


def frame_read(reg, count):
    body = bytes([ADDR, 0x03, (reg >> 8) & 0xFF, reg & 0xFF,
                  (count >> 8) & 0xFF, count & 0xFF])
    c = crc16(body)
    return body + bytes([c & 0xFF, (c >> 8) & 0xFF])


def frame_write(reg, values):
    nbytes = len(values)
    nregs = nbytes // 2
    body = bytes([ADDR, 0x10, (reg >> 8) & 0xFF, reg & 0xFF,
                  (nregs >> 8) & 0xFF, nregs & 0xFF, nbytes]) + bytes(values)
    c = crc16(body)
    return body + bytes([c & 0xFF, (c >> 8) & 0xFF])


def send(port, data, note=""):
    s = serial.Serial(port, 9600, bytesize=8, parity="N", stopbits=1, timeout=1.2)
    s.reset_input_buffer()
    time.sleep(0.15)
    s.write(data)
    s.flush()
    time.sleep(0.4)
    buf = s.read(64)
    s.close()
    hx = lambda b: " ".join("%02X" % x for x in b)
    print("%-16s 发送: %s" % (note, hx(data)))
    print("%-16s 返回: %s" % ("", hx(buf) if buf else "（无）"))
    return buf


def main():
    port = sys.argv[1] if len(sys.argv) > 1 else "COM2"

    buf = send(port, frame_read(0x0080, 3), "读配置")
    if len(buf) >= 9:
        print("   时长=%d ms  次数=%d  版本=%d" % (
            buf[3] | (buf[4] << 8), buf[5] | (buf[6] << 8), buf[7] | (buf[8] << 8)))

    send(port, frame_write(0x0080, [0x20, 0x03]), "写800ms")
    send(port, frame_write(0x0081, [0x00, 0x00]), "清次数")

    buf = send(port, frame_read(0x0080, 3), "回读")
    if len(buf) >= 9:
        print("   时长=%d ms  次数=%d  版本=%d" % (
            buf[3] | (buf[4] << 8), buf[5] | (buf[6] << 8), buf[7] | (buf[8] << 8)))


if __name__ == "__main__":
    main()
