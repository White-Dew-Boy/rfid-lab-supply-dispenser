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
    parser.add_argument("--uid", default="6920C896", help="模拟卡号，8 位十六进制，默认 6920C896")
    parser.add_argument(
        "--card", choices=("wallet", "blank", "absent"), default="wallet",
        help="模拟卡状态。wallet 表示卡内余额 20 元，blank 表示钱包未初始化，absent 表示天线上无卡",
    )
    args = parser.parse_args()
    if args.gui:
        from simulator.ui import SimulatorApp

        SimulatorApp(args.uid, args.card, args.hf_port, args.lock_port).mainloop()
        return 0

    try:
        with simulate_nodes(args.uid, args.card, args.hf_port, args.lock_port) as (hf_addr, lock_addr):
            print("高频节点 %s:%d" % hf_addr, flush=True)
            print("门禁节点 %s:%d" % lock_addr, flush=True)
            if args.card != "absent":
                print("模拟卡号 %s" % args.uid.upper(), flush=True)
            print("卡片状态 %s，按 Ctrl+C 停止模拟" % args.card, flush=True)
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
