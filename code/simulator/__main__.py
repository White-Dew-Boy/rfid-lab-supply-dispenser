"""独立启动高频读卡和门禁模拟节点。"""

import argparse
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from simulator.server import simulate_nodes


def main():
    parser = argparse.ArgumentParser(description="RFID 本机节点模拟器")
    parser.add_argument("--gui", action="store_true", help="打开模拟节点配置窗口")
    parser.add_argument("--hf-port", type=int, default=4101, help="高频节点端口，默认 4101")
    parser.add_argument("--lock-port", type=int, default=4102, help="门禁节点端口，默认 4102")
    parser.add_argument("--lf-port", type=int, default=4103, help="低频节点端口，默认 4103")
    parser.add_argument("--lf-uid", default="A1B2C3D4E5",
                        help="模拟低频卡号，10 位十六进制，默认 A1B2C3D4E5")
    parser.add_argument(
        "--lf-card", choices=("tag", "absent", "empty", "uncertain", "drop"),
        default="tag", help="低频应答状态，默认 tag 表示有卡",
    )
    parser.add_argument("--slot1", default=None, help="1 号柜格标签 UID，8 位十六进制")
    parser.add_argument("--slot2", default=None, help="2 号柜格标签 UID，8 位十六进制")
    args = parser.parse_args()
    if args.gui:
        from simulator.ui import SimulatorApp

        SimulatorApp(args.hf_port, args.lock_port, args.lf_port, args.lf_uid, args.lf_card,
                     args.slot1 or "", args.slot2 or "").mainloop()
        return 0

    antennas = {}
    if args.slot1:
        antennas[1] = args.slot1
    if args.slot2:
        antennas[2] = args.slot2
    try:
        with simulate_nodes(args.hf_port, args.lock_port,
                            args.lf_port, args.lf_uid, args.lf_card,
                            antennas) as (hf_addr, lock_addr, lf_addr):
            print("高频节点 %s:%d" % hf_addr, flush=True)
            print("门禁节点 %s:%d" % lock_addr, flush=True)
            print("低频节点 %s:%d" % lf_addr, flush=True)
            print("模拟低频卡号 %s，应答状态 %s"
                  % (args.lf_uid.upper(), args.lf_card), flush=True)
            if antennas:
                print("柜格标签 %s" % antennas, flush=True)
            print("按 Ctrl+C 停止模拟", flush=True)
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        return 0
    except ValueError as exc:
        parser.error(str(exc))
    except OSError as exc:
        parser.exit(1, "模拟节点启动失败：%s\n" % exc)


if __name__ == "__main__":
    sys.exit(main())
