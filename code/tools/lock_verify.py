"""门禁台架验证：清零、单次开锁、回读计数。"""
import sys
import time

import serial

from lock_cmd import ADDR, exchange, protocol, read_config


if __name__ == "__main__":
    with serial.Serial(sys.argv[1] if len(sys.argv) > 1 else "COM2", 9600, timeout=1.2) as port:
        exchange(port, protocol.build_write(ADDR, 0x0081, [0]))
        read_config(port)
        exchange(port, protocol.build_unlock(ADDR))
        time.sleep(3)
        read_config(port)
