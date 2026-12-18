"""串口帧调试，例如 python ser.py COM8 "AA BB 06 00 00 00 01 02 52 51"。"""
import argparse
from pathlib import Path
import sys

import serial

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from host import link, rfid_proto as rp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port")
    parser.add_argument("frame", type=bytes.fromhex)
    parser.add_argument("--raw", action="store_true", help="只输出原始字节")
    args = parser.parse_args()
    with serial.Serial(args.port, 9600, timeout=1) as port:
        port.reset_input_buffer()
        port.write(args.frame)
        buf = port.read(256)
    print("发送", args.frame.hex(" ").upper())
    print("收到", buf.hex(" ").upper() or "（无）")
    if args.raw:
        return
    while (span := link.hf_frame_slice(buf)) is not None:
        start, end = span
        frame, buf = buf[start:end], buf[end:]
        try:
            if frame[6:8] == b"\xff\x11" and len(args.frame) == 10:
                print("天线通道", rp.parse_ant_select(frame, args.frame[8]))
            else:
                cmd, status, payload, rule = rp.parse(frame)
                print(f"命令 {cmd:04X}，{rp.fault_text(status)}，校验 {rule}", payload.hex(" ").upper())
        except ValueError as exc:
            print("应答异常", exc)


if __name__ == "__main__":
    main()
