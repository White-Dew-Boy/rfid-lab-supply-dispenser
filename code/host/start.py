# -*- coding: utf-8 -*-
"""图形界面与命令行并存的上位机入口。

连接方式（config.ini）
  默认 WiFi：走实验箱自带的 HLK-RM04 串口转 WiFi 模块，TCP 透传。
      12 号门禁节点出厂为 AP（192.168.0.166:4001），
      3 号高频节点加入同一个 AP（192.168.0.161:4001），
      PC 连 12 号的 AP 后各开一条 TCP 客户端。
  串口回退：USB 转串口线，9600-8-N-1；烧固件与配置 WiFi 模块时必须用这条。

图形界面
  python start.py gui              打开窗口，普通模式
  python start.py gui --real       打开窗口并按配置连接节点

管理员凭据
  python start.py admin-init       交互式创建本机管理员账号，密码不落命令行

命令行
  python start.py status           查看两个节点状态
  python start.py status --admin   登录后同时查看流水汇总
  python start.py borrow --goods 1
  python start.py issue --name 张三 --staff 20240101 --balance 20
  python start.py recharge --amount 5
  python start.py hold --ms 800
  python start.py open
  python start.py reset-count
  python start.py card --uid 398BBE96 --disable
  python start.py export --out 流水.csv
  python start.py reconcile --op <操作编号>
  python start.py selftest         本机模拟节点与临时库自测

管理子命令会交互式读取管理员密码，未登录或密码错误时返回非零且不执行写入。
临时覆盖连接参数（写在子命令前面）
  python start.py --serial status                    强制走串口
  python start.py --hf-ip 192.168.0.161:4001 status  改高频节点地址
  python start.py --lock-ip 192.168.0.166:4001 status
  python start.py --net-timeout 3 status             放宽 WiFi 超时
"""

import argparse
import configparser
import getpass
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import auth as auth_mod
import db
import link
import service as svc
from connection_config import APP_DIR, AUTH_PATH, CONFIG_PATH as CONF_PATH

DB_PATH = os.path.join(APP_DIR, "data", "ledger.db")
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


def open_service(cfg):
    """按配置打开串口或 TCP 链路，并加载管理员凭据。"""
    ledger = db.Ledger(DB_PATH)
    adm = auth_mod.AuthManager(AUTH_PATH)
    if cfg["mode"] == "serial":
        transport = svc.SerialTransport(cfg["port_hf"], cfg["port_lock"])
    else:
        transport = link.SocketTransport(cfg["hf_addr"], cfg["lock_addr"], cfg["timeout"])
    try:
        transport.open()
    except OSError:
        transport.close()
        ledger.close()
        raise
    service = svc.Service(transport, ledger, adm, source="cli")
    _OPEN_SERVICES.append(service)
    return service


def open_data_service():
    """只打开本地台账和凭据，用于导出等不需要节点的管理操作。"""
    service = svc.Service(None, db.Ledger(DB_PATH), auth_mod.AuthManager(AUTH_PATH),
                          source="cli")
    _OPEN_SERVICES.append(service)
    return service


_OPEN_SERVICES = []


def close_services():
    """命令结束释放链路、会话与 SQLite 连接。"""
    while _OPEN_SERVICES:
        service = _OPEN_SERVICES.pop()
        try:
            if service.auth is not None and service.auth.session is not None:
                service.logout(source="cli", detail="命令结束")
        except Exception:
            pass
        try:
            if service.t is not None:
                service.t.close()
        except OSError:
            pass
        try:
            if service.ledger is not None:
                service.ledger.close()
        except Exception:
            pass


def authenticate(service, args):
    """交互式读取管理员密码。密码只进入内存，不写命令行或日志。"""
    username = getattr(args, "user", None) or "admin"
    password = getpass.getpass("管理员密码（%s）：" % username)
    return service.login(username, password, source="cli")


def confirm(prompt):
    try:
        answer = input(prompt + " [y/N] ").strip().lower()
    except EOFError:
        return False
    return answer in ("y", "yes")


# ------------------------------------------------------------------ 子命令实现
def cmd_status(args, cfg):
    s = open_service(cfg)
    if args.admin:
        authenticate(s, args)
    print("连接方式：%s" % conn_text(cfg))
    print(s.status_text())
    return 0


def cmd_admin_init(args, cfg):
    if auth_mod.credentials_exist(AUTH_PATH):
        raise auth_mod.AuthError("管理员凭据已存在，拒绝覆盖；离线重置请先关闭终端")
    username = args.user
    password = getpass.getpass("新管理员密码：")
    repeated = getpass.getpass("再次输入：")
    if password != repeated:
        print("两次输入不一致，未创建凭据")
        return 1
    auth_mod.initialize_credentials(AUTH_PATH, username, password)
    print("管理员凭据已创建：%s" % username)
    return 0


def cmd_issue(args, cfg):
    s = open_service(cfg)
    authenticate(s, args)
    cents = db.yuan_to_cents(args.balance)
    info = s.read_card(allow_uninitialized=True)
    uid = info["uid"]
    card = s.ledger.get_card(uid)
    print("预读卡号：%s" % uid)
    if info["balance"] is None:
        print("钱包未初始化")
    else:
        print("当前余额：%s" % db.money(info["balance"]))
    if card is not None:
        raise svc.ServiceError("卡 %s 已登记，不能重复发卡" % uid)
    if not confirm("确认向卡 %s 写入姓名 %s、工号 %s、初始金额 %s？"
                   % (uid, args.name.strip(), args.staff, db.money(cents))):
        print("已取消，未写卡")
        return 1
    r = s.issue(args.name, args.staff, cents, expected_uid=uid, source="cli")
    print("发卡成功 %s 工号 %s 余额 %s"
          % (r["uid"], r["staff"], db.money(r["balance"])))
    return 0


def cmd_borrow(args, cfg):
    s = open_service(cfg)
    r = s.borrow(args.goods, SLAVE)
    print("借出 %s %s，余额 %s，开锁 %d ms"
          % (r["goods"], db.money(r["paid"]), db.money(r["balance"]), r["hold_ms"]))
    return 0


def cmd_recharge(args, cfg):
    s = open_service(cfg)
    authenticate(s, args)
    cents = db.yuan_to_cents(args.amount)
    if cents <= 0:
        raise ValueError("充值金额必须大于 0")
    info = s.read_card()
    uid = info["uid"]
    balance = info["balance"]
    card = s.ledger.get_card(uid)
    if card is None:
        raise svc.ServiceError("卡 %s 未登记" % uid)
    print("预读卡号：%s，姓名 %s，%s，余额 %s"
          % (uid, card["name"], "已启用" if card["enabled"] else "已停用",
             db.money(balance)))
    if not confirm("确认向卡 %s 充值 %s，预计余额 %s？"
                   % (uid, db.money(cents), db.money(balance + cents))):
        print("已取消，未写卡")
        return 1
    r = s.recharge(cents, expected_uid=uid, expected_balance=balance, source="cli")
    print("充值 %s，余额 %s（操作 %s）"
          % (db.money(r["amount"]), db.money(r["balance"]), r["operation_id"]))
    return 0


def cmd_hold(args, cfg):
    s = open_service(cfg)
    authenticate(s, args)
    s.lock_set_hold(SLAVE, args.ms, source="cli")
    conf = s.lock_config(SLAVE)
    print("开锁时长已改为 %d ms，当前配置 %d ms" % (args.ms, conf["hold_ms"]))
    return 0


def cmd_config(args, cfg):
    s = open_service(cfg)
    conf = s.lock_config(SLAVE)
    print("开锁时长 %d ms，累计开锁 %d 次，配置版本 %04X"
          % (conf["hold_ms"], conf["count"], conf["version"]))
    return 0


def cmd_open(args, cfg):
    s = open_service(cfg)
    authenticate(s, args)
    if not confirm("确认对门禁节点 0x%02X 手动开门？" % SLAVE):
        print("已取消")
        return 1
    r = s.manual_open_gate(SLAVE, source="cli")
    print("开门指令已发送，当前时长 %d ms（操作 %s）"
          % (r["hold_ms"], r["operation_id"]))
    return 0


def cmd_reset_count(args, cfg):
    s = open_service(cfg)
    authenticate(s, args)
    if not confirm("确认清零门禁开锁计数？"):
        print("已取消")
        return 1
    r = s.lock_reset_count(SLAVE, source="cli")
    print("开锁计数已清零（操作 %s）" % r["operation_id"])
    return 0


def cmd_card(args, cfg):
    s = open_service(cfg)
    authenticate(s, args)
    enabled = bool(args.enable)
    action = "启用" if enabled else "停用"
    print("目标卡号：%s" % args.uid)
    if not confirm("确认%s该卡？" % action):
        print("已取消，未改台账")
        return 1
    r = s.set_card_enabled(args.uid, enabled, source="cli")
    print("卡 %s 已%s（状态 %d → %d，操作 %s）"
          % (r["uid"], action, r["before"], r["after"], r["operation_id"]))
    return 0


def cmd_export(args, cfg):
    s = open_data_service()
    authenticate(s, args)
    r = s.export_csv(args.out, source="cli")
    print("已导出 %d 条到 %s（操作 %s）"
          % (r["count"], os.path.abspath(args.out), r["operation_id"]))
    return 0


def cmd_reconcile(args, cfg):
    s = open_service(cfg)
    authenticate(s, args)
    executed = None
    if args.executed is not None:
        executed = args.executed
    r = s.reconcile(args.op, executed=executed,
                    rewrite_profile=args.rewrite_profile, source="cli")
    print("操作 %s 已核对：%s" % (r["operation_id"], r["status"]))
    return 0


def cmd_gui(args, cfg):
    import ui
    app = ui.App(db_path=DB_PATH, slave=SLAVE, auto_connect=args.real, cfg=cfg,
                 config_path=CONF_PATH, auth_path=AUTH_PATH)
    app.mainloop()
    return 0


def cmd_selftest(args, cfg):
    import ui
    return ui.selftest()


# ------------------------------------------------------------------ 参数解析
def add_user(parser):
    parser.add_argument("--user", default="admin", help="管理员账号，默认 admin")


def build_parser():
    p = argparse.ArgumentParser(description="RFID 实验室耗材领用机上位机")
    p.add_argument("--serial", action="store_true", help="强制走 USB 转串口线")
    p.add_argument("--tcp", action="store_true", help="强制走 WiFi（TCP）")
    p.add_argument("--hf-ip", default=None, help="高频节点地址，形如 192.168.0.161:4001")
    p.add_argument("--lock-ip", default=None, help="门禁节点地址，形如 192.168.0.166:4001")
    p.add_argument("--net-timeout", type=float, default=None, help="WiFi 单次收发超时秒数")
    p.add_argument("--port-hf", default=None, help="串口回退时的高频端口，覆盖 config.ini")
    p.add_argument("--port-lock", default=None, help="串口回退时的门禁端口，覆盖 config.ini")

    sub = p.add_subparsers(dest="cmd", required=True)

    q = sub.add_parser("gui", help="打开图形界面")
    q.add_argument("--real", action="store_true", help="启动时直接连接已配置的节点")
    q.set_defaults(func=cmd_gui)

    q = sub.add_parser("selftest", help="本机模拟节点与临时库自测")
    q.set_defaults(func=cmd_selftest)

    q = sub.add_parser("admin-init", help="创建本机管理员凭据")
    q.add_argument("--user", default="admin", help="管理员账号，默认 admin")
    q.set_defaults(func=cmd_admin_init)

    q = sub.add_parser("status", help="查看节点状态")
    q.add_argument("--admin", action="store_true", help="登录后同时查看流水汇总")
    add_user(q)
    q.set_defaults(func=cmd_status)

    q = sub.add_parser("config", help="读门禁配置")
    q.set_defaults(func=cmd_config)

    q = sub.add_parser("issue", help="发卡（管理员）")
    q.add_argument("--name", required=True)
    q.add_argument("--staff", required=True)
    q.add_argument("--balance", default="0", help="初始余额，单位元，例如 20 或 12.5")
    add_user(q)
    q.set_defaults(func=cmd_issue)

    q = sub.add_parser("borrow", help="领用")
    q.add_argument("--goods", type=int, required=True)
    q.set_defaults(func=cmd_borrow)

    q = sub.add_parser("recharge", help="充值（管理员）")
    q.add_argument("--amount", required=True, help="充值金额，单位元，例如 5 或 12.5")
    add_user(q)
    q.set_defaults(func=cmd_recharge)

    q = sub.add_parser("hold", help="改开锁时长（管理员）")
    q.add_argument("--ms", type=int, required=True)
    add_user(q)
    q.set_defaults(func=cmd_hold)

    q = sub.add_parser("open", help="手动开门（管理员）")
    add_user(q)
    q.set_defaults(func=cmd_open)

    q = sub.add_parser("reset-count", help="清零开锁计数（管理员）")
    add_user(q)
    q.set_defaults(func=cmd_reset_count)

    q = sub.add_parser("card", help="启用或停用卡（管理员）")
    q.add_argument("--uid", required=True)
    group = q.add_mutually_exclusive_group(required=True)
    group.add_argument("--enable", action="store_true")
    group.add_argument("--disable", action="store_true")
    add_user(q)
    q.set_defaults(func=cmd_card)

    q = sub.add_parser("export", help="导出流水（管理员）")
    q.add_argument("--out", required=True)
    add_user(q)
    q.set_defaults(func=cmd_export)

    q = sub.add_parser("reconcile", help="核对未完成的写入操作（管理员）")
    q.add_argument("--op", required=True, help="操作编号")
    q.add_argument("--executed", type=lambda v: v.lower() in ("1", "true", "yes", "y"),
                   default=None, help="手动开门是否已执行")
    q.add_argument("--rewrite-profile", action="store_true",
                   help="发卡核对时确认只补写块 5")
    add_user(q)
    q.set_defaults(func=cmd_reconcile)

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
    except auth_mod.AuthError as exc:
        print("失败：%s" % exc)
        return 1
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
    finally:
        close_services()


if __name__ == "__main__":
    sys.exit(main())
