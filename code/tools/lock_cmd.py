"""串口台架配置：设置门锁保持时间为 800 ms，清零并回读。"""
from pathlib import Path
import sys

import serial

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from host import lock_proto as protocol

ADDR = 0x0C


def exchange(port, frame):
    port.reset_input_buffer()
    port.write(frame)
    port.flush()
    reply = port.read(11)
    print("发送", frame.hex(" ").upper(), "收到", reply.hex(" ").upper())
    if frame[1] == 0x10:
        protocol.parse_write_response(reply, ADDR, int.from_bytes(frame[2:4], "big"), 1)
    return reply


def read_config(port):
    reply = exchange(port, protocol.build_read(ADDR, 0x0080, 3))
    _, func, payload = protocol.parse_response(reply, ADDR)
    if func != 3 or len(payload) != 6:
        raise ValueError("门禁配置应答不匹配")
    duration, count, version = protocol.regs_from_bytes(payload)
    print(f"时长 {duration} ms，次数 {count}，版本 {version}")


if __name__ == "__main__":
    with serial.Serial(sys.argv[1] if len(sys.argv) > 1 else "COM2", 9600, timeout=1.2) as port:
        read_config(port)
        exchange(port, protocol.build_write(ADDR, 0x0080, [800]))
        exchange(port, protocol.build_write(ADDR, 0x0081, [0]))
        read_config(port)
