# -*- coding: utf-8 -*-
"""图形界面与命令行并存的上位机入口。

连接方式（config.ini）
  默认 WiFi：走实验箱自带的 HLK-RM04 串口转 WiFi 模块，TCP 透传。
      12 号门禁节点出厂为 AP（192.168.0.166:4001），
      3 号高频节点加入同一个 AP（192.168.0.161:4001），
      PC 连 12 号的 AP 后各开一条 TCP 客户端。
  串口回退：USB 转串口线，9600-8-N-1；烧固件与配置 WiFi 模块时必须用这条。

图形界面
  python start.py gui              打开窗口，默认连模拟节点（无硬件也能看）
  python start.py gui --real       打开窗口并直连真机（按 config.ini 的连接方式）

命令行
  python start.py status           查看两个节点与流水状态
  python start.py issue --name 张三 --staff 20240101 --balance 20
  python start.py borrow --goods 1
  python start.py recharge --amount 5
  python start.py hold --ms 800
  python start.py config           读门禁配置
  python start.py export --out 流水.csv
  python start.py selftest         程序化点一遍界面，不需要鼠标

临时覆盖连接参数（写在子命令前面）
  python start.py --serial status                    强制走串口
  python start.py --hf-ip 192.168.0.161:4001 status  改高频节点地址
  python start.py --lock-ip 192.168.0.166:4001 status
  python start.py --net-timeout 3 status             放宽 WiFi 超时
"""

import argparse
import configparser
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
APP_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else HERE

import db
import link
import service as svc

DB_PATH = os.path.join(APP_DIR, "data", "ledger.db")
CONF_PATH = os.path.join(APP_DIR, "config.ini")
SLAVE = 0x0C

DEFAULT_CFG = {
    "mode": "wifi",                     # wifi | serial
    "hf": "192.168.0.161:4001",
    "lock": "192.168.0.166:4001",
    "timeout": 2.0,
    "port_hf": "COM8",
    "port_lock": "COM2",
}


def load_config():
    """读 config.ini，返回带解析好的地址与串口的配置字典。"""
    cfg = dict(DEFAULT_CFG)
    if os.path.isfile(CONF_PATH):
        cp = configparser.ConfigParser()
        cp.read(CONF_PATH, encoding="utf-8")
        if cp.has_section("net"):
            if cp.has_option("net", "mode"):
                cfg["mode"] = cp.get("net", "mode").strip().lower() or cfg["mode"]
            if cp.has_option("net", "hf_host"):
                cfg["hf"] = cp.get("net", "hf_host").strip() or cfg["hf"]
            if cp.has_option("net", "lock_host"):
                cfg["lock"] = cp.get("net", "lock_host").strip() or cfg["lock"]
            if cp.has_option("net", "timeout"):
                try:
                    cfg["timeout"] = float(cp.get("net", "timeout"))
                except ValueError:
                    pass
        if cp.has_section("port"):
            if cp.has_option("port", "hf"):
                cfg["port_hf"] = cp.get("port", "hf").strip() or cfg["port_hf"]
            if cp.has_option("port", "lock"):
                cfg["port_lock"] = cp.get("port", "lock").strip() or cfg["port_lock"]
    if cfg["mode"] not in ("wifi", "serial"):
        raise ValueError("config.ini 的 mode 只能是 wifi 或 serial，当前为 %r" % cfg["mode"])
    cfg["hf_addr"] = link.parse_addr(cfg["hf"])
    cfg["lock_addr"] = link.parse_addr(cfg["lock"])
    cfg["timeout"] = float(cfg["timeout"])
    return cfg


def apply_overrides(cfg, args):
    """命令行参数覆盖 config.ini，方便现场临时切换链路。"""
    if getattr(args, "serial", False):
        cfg["mode"] = "serial"
    if getattr(args, "tcp", False):
        cfg["mode"] = "wifi"
    if getattr(args, "hf_ip", None):
        cfg["hf_addr"] = link.parse_addr(args.hf_ip)
    if getattr(args, "lock_ip", None):
        cfg["lock_addr"] = link.parse_addr(args.lock_ip)
    if getattr(args, "port_hf", None):
        cfg["port_hf"] = args.port_hf
    if getattr(args, "port_lock", None):
        cfg["port_lock"] = args.port_lock
    if getattr(args, "net_timeout", None):
        cfg["timeout"] = float(args.net_timeout)
    return cfg


def conn_text(cfg):
    """给命令行与日志用的一行连接描述。"""
    if cfg["mode"] == "serial":
        return "串口 %s / %s" % (cfg["port_hf"], cfg["port_lock"])
    return "WiFi %s / %s" % (link.fmt_addr(cfg["hf_addr"]), link.fmt_addr(cfg["lock_addr"]))


def open_service(cfg, sim=False):
    """按配置打开模拟或真机链路。真机失败时异常原样抛给调用方。"""
    ledger = db.Ledger(DB_PATH)
    if sim:
        s, card = svc.build_sim(ledger, balance=2000)
        return s, ledger, card
    if cfg["mode"] == "serial":
        transport = svc.SerialTransport(cfg["port_hf"], cfg["port_lock"])
    else:
        transport = link.SocketTransport(cfg["hf_addr"], cfg["lock_addr"], cfg["timeout"])
    transport.open()
    return svc.Service(transport, ledger), ledger, None


# ------------------------------------------------------------------ 子命令实现
def cmd_status(args, cfg):
    s, _, _ = open_service(cfg, sim=args.sim)
    print("连接方式：%s" % conn_text(cfg))
    print(s.status_text())
    return 0


def cmd_issue(args, cfg):
    s, _, _ = open_service(cfg, sim=args.sim)
    r = s.issue(args.name, args.staff, args.permission, 1,
                db.yuan_to_cents(args.balance))
    print("发卡成功 %s 工号 %s 余额 %s" % (r["uid"], r["staff"], db.money(r["balance"])))
    return 0


def cmd_borrow(args, cfg):
    s, _, _ = open_service(cfg, sim=args.sim)
    r = s.borrow(args.goods, SLAVE)
    print("借出 %s %s，余额 %s，开锁 %d ms"
          % (r["goods"], db.money(r["paid"]), db.money(r["balance"]), r["hold_ms"]))
    return 0


def cmd_recharge(args, cfg):
    s, _, _ = open_service(cfg, sim=args.sim)
    r = s.recharge(db.yuan_to_cents(args.amount), SLAVE)
    print("充值 %s，余额 %s" % (db.money(r["amount"]), db.money(r["balance"])))
    return 0


def cmd_hold(args, cfg):
    s, _, _ = open_service(cfg, sim=args.sim)
    s.lock_set_hold(SLAVE, args.ms)
    conf = s.lock_config(SLAVE)
    print("开锁时长已改为 %d ms，当前配置 %d ms" % (args.ms, conf["hold_ms"]))
    return 0


def cmd_config(args, cfg):
    s, _, _ = open_service(cfg, sim=args.sim)
    conf = s.lock_config(SLAVE)
    print("开锁时长 %d ms，累计开锁 %d 次，配置版本 %04X"
          % (conf["hold_ms"], conf["count"], conf["version"]))
    return 0


def cmd_sim(args, cfg):
    s, ledger, card = open_service(cfg, sim=True)
    print("== 模拟环境 ==")
    print(s.status_text())
    print("")
    r = s.issue("张三", "20240101", permission=1, init_balance=2000)
    print("发卡：%s 工号 %s 余额 %s" % (r["uid"], r["staff"], db.money(r["balance"])))
    goods = ledger.list_goods()[0]
    r = s.borrow(goods["id"], SLAVE)
    print("领用：%s %s，余额 %s" % (r["goods"], db.money(r["paid"]), db.money(r["balance"])))
    r = s.recharge(500, SLAVE)
    print("充值：%s，余额 %s" % (db.money(r["amount"]), db.money(r["balance"])))
    print("")
    print(s.status_text())
    return 0


def cmd_export(args, cfg):
    ledger = db.Ledger(DB_PATH)
    n = ledger.export_csv(args.out)
    print("已导出 %d 条到 %s" % (n, os.path.abspath(args.out)))
    return 0


def cmd_gui(args, cfg):
    import ui
    app = ui.App(db_path=DB_PATH, slave=SLAVE, start_sim=not args.real, cfg=cfg)
    app.mainloop()
    return 0


def cmd_selftest(args, cfg):
    import ui
    return ui.selftest(DB_PATH, SLAVE, cfg, real=args.real)


# ------------------------------------------------------------------ 参数解析
def build_parser():
    p = argparse.ArgumentParser(description="RFID 实验室耗材领用机上位机")
    p.add_argument("--sim", action="store_true", help="使用模拟节点，不碰串口与网络")
    p.add_argument("--serial", action="store_true", help="强制走 USB 转串口线")
    p.add_argument("--tcp", action="store_true", help="强制走 WiFi（TCP）")
    p.add_argument("--hf-ip", default=None, help="高频节点地址，形如 192.168.0.161:4001")
    p.add_argument("--lock-ip", default=None, help="门禁节点地址，形如 192.168.0.166:4001")
    p.add_argument("--net-timeout", type=float, default=None, help="WiFi 单次收发超时秒数")
    p.add_argument("--port-hf", default=None, help="串口回退时的高频端口，覆盖 config.ini")
    p.add_argument("--port-lock", default=None, help="串口回退时的门禁端口，覆盖 config.ini")

    sub = p.add_subparsers(dest="cmd", required=True)

    q = sub.add_parser("gui", help="打开图形界面")
    q.add_argument("--real", action="store_true", help="直接连真机，不先起模拟")
    q.set_defaults(func=cmd_gui)

    q = sub.add_parser("selftest", help="程序化点一遍界面")
    q.add_argument("--real", action="store_true", help="在真机上跑，不连模拟")
    q.set_defaults(func=cmd_selftest)

    sub.add_parser("status", help="查看节点与流水状态").set_defaults(func=cmd_status)
    sub.add_parser("config", help="读门禁配置").set_defaults(func=cmd_config)
    sub.add_parser("sim", help="模拟环境全流程").set_defaults(func=cmd_sim)

    q = sub.add_parser("issue", help="发卡")
    q.add_argument("--name", required=True)
    q.add_argument("--staff", required=True)
    q.add_argument("--permission", type=int, default=1)
    q.add_argument("--balance", default="0", help="初始余额，单位元，例如 20 或 12.5")
    q.set_defaults(func=cmd_issue)

    q = sub.add_parser("borrow", help="领用")
    q.add_argument("--goods", type=int, required=True)
    q.set_defaults(func=cmd_borrow)

    q = sub.add_parser("recharge", help="充值")
    q.add_argument("--amount", required=True, help="充值金额，单位元，例如 5 或 12.5")
    q.set_defaults(func=cmd_recharge)

    q = sub.add_parser("hold", help="改开锁时长")
    q.add_argument("--ms", type=int, required=True)
    q.set_defaults(func=cmd_hold)

    q = sub.add_parser("export", help="导出流水")
    q.add_argument("--out", required=True)
    q.set_defaults(func=cmd_export)

    return p


def main(argv=None):
    if argv is None and getattr(sys, "frozen", False) and len(sys.argv) == 1:
        argv = ["gui"]
    args = build_parser().parse_args(argv)
    try:
        cfg = apply_overrides(load_config(), args)
    except ValueError as exc:
        print("配置错误：%s" % exc)
        return 2
    try:
        return args.func(args, cfg)
    except svc.ServiceError as exc:
        print("失败：%s" % exc)
        return 1
    except ValueError as exc:
        print("失败：%s" % exc)
        return 1
    except TimeoutError as exc:
        print("链路错误：%s" % exc)
        print("提示：确认节点已上电、S1 拨到中间、PC 已连上节点 WiFi；"
              "也可用 --serial 临时回退到串口。")
        return 1
    except OSError as exc:
        print("链路错误：%s" % exc)
        print("提示：WiFi 模式下先确认 PC 已连上实验 AP，"
              "或改用 --serial 回退。")
        return 1


if __name__ == "__main__":
    sys.exit(main())
