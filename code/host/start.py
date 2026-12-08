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
  python start.py status           查看低频、高频和门禁节点状态
  python start.py status --admin   登录后同时查看流水汇总
  python start.py lf-card          读取低频领用卡与可用余额
  python start.py items            查看在柜可领用包装
  python start.py borrow --tag <标签 UID> [--card <卡号>] [--no-wait]
  python start.py finish --session <会话编号>
  python start.py sessions         查看未结束的领用会话
  python start.py inventory        盘点所有柜格并保存可信快照
  python start.py issue --name 张三 --staff 20240101 --balance 20
  python start.py recharge --amount 5
  python start.py bind --goods 1 --slot 1
  python start.py session-diff --session <编号>
  python start.py review-session --session <编号> --settle|--cancel --note <理由> \
      [--adjust <标签>=missing|<标签>=<柜格>]
  python start.py hold --ms 800
  python start.py open
  python start.py reset-count
  python start.py card --uid A1B2C3D4E5 --disable
  python start.py export --out 流水.csv
  python start.py reconcile --op <操作编号>
  python start.py selftest         本机模拟节点与临时库自测

管理子命令会交互式读取管理员密码，未登录或密码错误时返回非零且不执行写入。
临时覆盖连接参数（写在子命令前面）
  python start.py --serial status                    强制走串口
  python start.py --hf-ip 192.168.0.160:4001 status  改多路高频节点地址
  python start.py --lf-ip 192.168.0.162:4001 status  改低频节点地址
  python start.py --lock-ip 192.168.0.166:4001 status
  python start.py --hf-mode single status            单路高频模式
  python start.py --hf-channels 1,2 status           启用两个柜格通道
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
import lf_proto as lf
import link
import service as svc
from connection_config import APP_DIR, AUTH_PATH, CONFIG_PATH as CONF_PATH

DB_PATH = os.path.join(APP_DIR, "data", "ledger.db")
SLAVE = 0x0C

DEFAULT_CFG = {
    "mode": "wifi",                     # wifi | serial
    "hf": "192.168.0.160:4001",         # 2 号多路高频节点
    "lock": "192.168.0.166:4001",       # 12 号门禁节点
    "lf": "192.168.0.162:4001",         # 4 号低频节点
    "hf_mode": "multi",                 # single | multi
    "hf_channels": [1, 2],
    "timeout": 2.0,
    "lf_timeout": 2.0,
    "port_hf": "COM8",
    "port_lock": "COM2",
    "port_lf": "COM4",
}


def parse_channels(text):
    """把 "1,2" 解析为通道号列表，范围 1 至 8。"""
    raw = (text or "").replace("，", ",")
    try:
        channels = [int(part.strip()) for part in raw.split(",") if part.strip()]
    except ValueError:
        raise ValueError("高频通道号须为逗号分隔的整数，例如 1,2") from None
    if not channels or any(not 1 <= c <= 8 for c in channels):
        raise ValueError("高频通道号须在 1 至 8 之间")
    return channels


def load_config():
    """读 config.ini，返回带解析好的地址与串口的配置字典。"""
    cfg = dict(DEFAULT_CFG)
    cfg["hf_channels"] = list(DEFAULT_CFG["hf_channels"])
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
            if cp.has_option("net", "lf_host"):
                cfg["lf"] = cp.get("net", "lf_host").strip()
            if cp.has_option("net", "hf_mode"):
                cfg["hf_mode"] = cp.get("net", "hf_mode").strip().lower() or cfg["hf_mode"]
            if cp.has_option("net", "hf_channels"):
                cfg["hf_channels"] = parse_channels(cp.get("net", "hf_channels"))
            if cp.has_option("net", "timeout"):
                try:
                    cfg["timeout"] = float(cp.get("net", "timeout"))
                except ValueError:
                    pass
            if cp.has_option("net", "lf_timeout"):
                try:
                    cfg["lf_timeout"] = float(cp.get("net", "lf_timeout"))
                except ValueError:
                    pass
        if cp.has_section("port"):
            if cp.has_option("port", "hf"):
                cfg["port_hf"] = cp.get("port", "hf").strip() or cfg["port_hf"]
            if cp.has_option("port", "lock"):
                cfg["port_lock"] = cp.get("port", "lock").strip() or cfg["port_lock"]
            if cp.has_option("port", "lf"):
                cfg["port_lf"] = cp.get("port", "lf").strip()
    if cfg["mode"] not in ("wifi", "serial"):
        raise ValueError("config.ini 的 mode 只能是 wifi 或 serial，当前为 %r" % cfg["mode"])
    if cfg["hf_mode"] not in ("single", "multi"):
        raise ValueError("config.ini 的 hf_mode 只能是 single 或 multi，当前为 %r"
                         % cfg["hf_mode"])
    cfg["hf_addr"] = link.parse_addr(cfg["hf"])
    cfg["lock_addr"] = link.parse_addr(cfg["lock"])
    cfg["lf_addr"] = link.parse_addr(cfg["lf"]) if cfg["lf"] else None
    cfg["timeout"] = float(cfg["timeout"])
    cfg["lf_timeout"] = float(cfg["lf_timeout"])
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
    if getattr(args, "lf_ip", None):
        cfg["lf_addr"] = link.parse_addr(args.lf_ip)
    if getattr(args, "port_hf", None):
        cfg["port_hf"] = args.port_hf
    if getattr(args, "port_lock", None):
        cfg["port_lock"] = args.port_lock
    if getattr(args, "port_lf", None):
        cfg["port_lf"] = args.port_lf
    if getattr(args, "hf_mode", None):
        cfg["hf_mode"] = args.hf_mode
    if getattr(args, "hf_channels", None):
        cfg["hf_channels"] = parse_channels(args.hf_channels)
    if getattr(args, "net_timeout", None):
        cfg["timeout"] = float(args.net_timeout)
    if getattr(args, "lf_timeout", None):
        cfg["lf_timeout"] = float(args.lf_timeout)
    return cfg


def conn_text(cfg):
    """给命令行与日志用的一行连接描述。"""
    if cfg["mode"] == "serial":
        return "串口 %s / %s / %s" % (cfg["port_hf"], cfg["port_lock"], cfg["port_lf"])
    return "WiFi %s / %s / %s" % (link.fmt_addr(cfg["hf_addr"]),
                                  link.fmt_addr(cfg["lock_addr"]),
                                  link.fmt_addr(cfg["lf_addr"]) if cfg["lf_addr"] else "无低频")


def open_service(cfg):
    """按配置打开串口或 TCP 链路，并加载管理员凭据。"""
    ledger = db.Ledger(DB_PATH)
    adm = auth_mod.AuthManager(AUTH_PATH)
    if cfg["mode"] == "serial":
        transport = svc.SerialTransport(
            cfg["port_hf"], cfg["port_lock"], cfg.get("port_lf"),
            lf_timeout=cfg.get("lf_timeout"))
    else:
        transport = link.SocketTransport(
            cfg["hf_addr"], cfg["lock_addr"], cfg.get("lf_addr"), cfg["timeout"],
            lf_timeout=cfg.get("lf_timeout"))
    try:
        transport.open()
    except OSError:
        transport.close()
        ledger.close()
        raise
    service = svc.Service(transport, ledger, adm, source="cli",
                          slots=cfg.get("hf_channels"), hf_mode=cfg.get("hf_mode", "multi"))
    service.resume_sessions()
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


def cmd_lf_card(args, cfg):
    s = open_service(cfg)
    info = s.read_lf_account()
    if info["state"] != lf.STATE_TAG:
        print("低频读卡结果：%s" % (info["detail"] or "本轮未读到卡"))
        return 1
    print("低频卡号：%s" % info["uid"])
    card = info["card"]
    if card is None:
        print("此卡尚未登记")
    else:
        print("持卡人：%s　学工号：%s　卡种：%s　%s"
              % (card["name"], card["staff"],
                 "低频领用卡" if card["kind"] == "lf" else "历史高频卡",
                 "已启用" if card["enabled"] else "已停用"))
        print("账面余额：%s，可用余额：%s"
              % (db.money(card["balance"]), db.money(info["available"])))
    return 0


def cmd_items(args, cfg):
    s = open_service(cfg)
    items = s.available_tags()
    if not items:
        print("没有位置匹配的在柜包装，请先运行 inventory 或由管理员完成标签入库")
        return 1
    for item in items:
        print("标签 %s　柜格 %d　%s　%s"
              % (item["uid"], item["slot"], item["goods"], db.money(item["price"])))
    return 0


def cmd_inventory(args, cfg):
    s = open_service(cfg)
    result = s.refresh_inventory()
    if not result["trusted"]:
        print("盘点不稳定：%s" % result["detail"])
        return 1
    snapshot = result["snapshot"]
    for slot in sorted(snapshot["slots"]):
        state = snapshot["slots"][slot]
        print("柜格 %s：%s" % (slot, state["uid"] if state["state"] == "tag" else "空"))
    print("快照时间：%s" % snapshot["at"])
    return 0


def cmd_sessions(args, cfg):
    s = open_service(cfg)
    rows = s.list_sessions(("opening", "awaiting_close", "review"))
    if not rows:
        print("没有未结束的领用会话")
        return 0
    for row in rows:
        print("会话 %s　卡 %s　标签 %s　柜格 %d　%s　%s"
              % (row["session_id"], row["card_uid"], row["tag_uid"], row["slot"],
                 row["goods"], row["status"]))
    return 0


def cmd_finish(args, cfg):
    s = open_service(cfg)
    r = s.finish_borrow(args.session, source="cli")
    print("会话 %s 状态：%s" % (r["session_id"], r["status"]))
    if r["status"] == "settled":
        print("已扣费 %s，账面余额 %s"
              % (db.money(r["price"]), db.money(s.ledger.get_card(r["card_uid"])["balance"])))
        return 0
    if r["status"] == "cancelled":
        print("未扣费，占用已释放")
        return 0
    print("保留待核对：%s" % r["note"])
    return 1


def cmd_issue(args, cfg):
    s = open_service(cfg)
    authenticate(s, args)
    cents = db.yuan_to_cents(args.balance)
    info = s.read_lf_account()
    if info["state"] != lf.STATE_TAG:
        raise svc.ServiceError("未读到低频领用卡")
    uid = info["uid"]
    print("预读低频卡号：%s" % uid)
    if info["card"] is not None:
        raise svc.ServiceError("卡 %s 已登记，不能重复发卡" % uid)
    if not confirm("确认把卡 %s 登记为姓名 %s、工号 %s、初始金额 %s 的低频领用卡？"
                   % (uid, args.name.strip(), args.staff, db.money(cents))):
        print("已取消，未发卡")
        return 1
    r = s.issue_lf_card(args.name, args.staff, cents, expected_uid=uid, source="cli")
    print("发卡成功 %s 工号 %s 余额 %s"
          % (r["uid"], r["staff"], db.money(r["balance"])))
    return 0


def cmd_borrow(args, cfg):
    s = open_service(cfg)
    if args.tag:
        tag_uid = args.tag.strip().upper()
    else:
        items = s.available_tags()
        if args.goods is not None:
            items = [item for item in items if item["goods_id"] == args.goods]
        if len(items) != 1:
            raise svc.ServiceError("请用 --tag 指定包装，或让 --goods 只匹配一个在柜包装")
        tag_uid = items[0]["uid"]

    item = s.ledger.get_tag_item(tag_uid)
    if item is None:
        raise svc.ServiceError("标签 %s 未入库" % tag_uid)
    goods = s.ledger.get_goods(item["goods_id"])
    account = s.read_lf_account()
    if account["state"] != lf.STATE_TAG:
        raise svc.ServiceError("未读到低频领用卡")
    if args.card and account["uid"] != args.card.strip().upper():
        raise svc.ServiceError("当前卡号与 --card 不一致，请重新读卡")
    print("领用卡 %s，可用余额 %s"
          % (account["uid"],
             db.money(account["available"]) if account["available"] is not None else "未登记"))
    print("目标包装 %s，柜格 %d，%s，%s"
          % (tag_uid, item["slot"], goods["name"] if goods else "",
             db.money(goods["price"]) if goods else ""))
    if not confirm("确认开柜领取该包装？"):
        print("已取消，未开柜")
        return 1
    r = s.start_borrow(tag_uid, expected_card_uid=account["uid"], source="cli")
    print("会话 %s 已开柜，请取走选中的包装并关好柜门" % r["session_id"])
    if args.no_wait:
        print("稍后运行 finish --session %s 复盘" % r["session_id"])
        return 0
    try:
        input("关好柜门后按回车开始复盘...")
    except EOFError:
        print("未收到回车，保留会话 %s，可稍后复盘" % r["session_id"])
        return 0
    r = s.finish_borrow(r["session_id"], source="cli")
    print("复盘结果：%s" % r["status"])
    if r["status"] == "settled":
        print("已扣费 %s，账面余额 %s"
              % (db.money(r["price"]),
                 db.money(s.ledger.get_card(r["card_uid"])["balance"])))
        return 0
    if r["status"] == "cancelled":
        print("未扣费，占用已释放")
        return 0
    print("保留待核对：%s" % r["note"])
    return 1


def cmd_recharge(args, cfg):
    s = open_service(cfg)
    authenticate(s, args)
    cents = db.yuan_to_cents(args.amount)
    if cents <= 0:
        raise ValueError("充值金额必须大于 0")
    info = s.read_lf_account()
    if info["state"] != lf.STATE_TAG:
        raise svc.ServiceError("未读到低频领用卡")
    uid = info["uid"]
    card = info["card"]
    if card is None:
        raise svc.ServiceError("卡 %s 未登记" % uid)
    print("预读低频卡号：%s，姓名 %s，%s，账面余额 %s"
          % (uid, card["name"], "已启用" if card["enabled"] else "已停用",
             db.money(card["balance"])))
    if not confirm("确认向卡 %s 充值 %s，预计余额 %s？"
                   % (uid, db.money(cents), db.money(card["balance"] + cents))):
        print("已取消，未充值")
        return 1
    r = s.recharge_lf(cents, expected_uid=uid, source="cli")
    print("充值 %s，余额 %s（操作 %s）"
          % (db.money(r["amount"]), db.money(r["balance"]), r["operation_id"]))
    return 0


def cmd_bind(args, cfg):
    s = open_service(cfg)
    authenticate(s, args)
    preview = s.preview_slot(args.slot)
    if preview["state"] != "tag":
        print("柜格 %s 未读到标签（%s）" % (args.slot, preview.get("detail") or "空"))
        return 1
    goods = s.ledger.get_goods(args.goods)
    if goods is None:
        raise svc.ServiceError("耗材 %s 不存在" % args.goods)
    print("柜格 %s 读到标签 %s，耗材 %s，单价 %s"
          % (args.slot, preview["uid"], goods["name"], db.money(goods["price"])))
    if not confirm("确认把该标签绑定为在柜包装？"):
        print("已取消，未入库")
        return 1
    r = s.bind_tag(args.goods, args.slot, expected_uid=preview["uid"], source="cli")
    print("标签 %s 已入库到柜格 %d" % (r["uid"], r["slot"]))
    if not r["trusted"]:
        print("入库后盘点暂不稳定：%s" % r["detail"])
    return 0


def parse_adjustments(text):
    """解析 UID=missing 或 UID=柜格的库存调整串。"""
    out = []
    for part in (text or "").replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise ValueError("库存调整格式应为 UID=missing 或 UID=柜格")
        uid, value = part.split("=", 1)
        uid = uid.strip().upper()
        value = value.strip().lower()
        if not uid:
            raise ValueError("库存调整缺少 UID")
        if value in ("missing", "borrowed", "in_stock", "hold"):
            out.append({"uid": uid, "status": value})
        else:
            try:
                slot = int(value)
            except ValueError:
                raise ValueError("库存调整状态只能是 missing/borrowed/hold 或柜格号") from None
            out.append({"uid": uid, "status": "in_stock", "slot": slot})
    return out


def cmd_session_diff(args, cfg):
    s = open_service(cfg)
    authenticate(s, args)
    diff = s.session_diff(args.session)
    print("会话 %s　状态 %s　目标标签 %s"
          % (diff["session_id"], diff["status"], diff["target_uid"]))
    for row in diff["rows"]:
        before = row["before"] or {"state": "未记录"}
        after = row["after"] or {"state": "未记录"}
        print("柜格 %s：开柜前 %s　关柜后 %s　%s"
              % (row["slot"], _state_text(before), _state_text(after), row["change"]))
    for issue in diff["issues"]:
        print("差异：%s %s（%s → %s）"
              % (issue["uid"], issue["kind"], issue["from"], issue["to"]))
    return 0


def _state_text(state):
    if not state:
        return "未记录"
    if state.get("state") == "tag":
        return state.get("uid") or "标签"
    if state.get("state") == "empty":
        return "空"
    return "不确定"


def cmd_review_session(args, cfg):
    s = open_service(cfg)
    authenticate(s, args)
    decision = "settle" if args.settle else "cancel"
    adjustments = parse_adjustments(args.adjust)
    if not confirm("确认将会话 %s 核对为 %s？" % (args.session, decision)):
        print("已取消")
        return 1
    r = s.reconcile_session(args.session, decision == "settle", args.note,
                            adjustments, source="cli")
    print("会话 %s 已核对为 %s" % (r["session_id"], r["status"]))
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
    r = s.reconcile(args.op, executed=args.executed, source="cli")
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
    p.add_argument("--hf-ip", default=None, help="高频节点地址，形如 192.168.0.160:4001")
    p.add_argument("--lock-ip", default=None, help="门禁节点地址，形如 192.168.0.166:4001")
    p.add_argument("--lf-ip", default=None, help="低频节点地址，形如 192.168.0.162:4001")
    p.add_argument("--net-timeout", type=float, default=None, help="WiFi 单次收发超时秒数")
    p.add_argument("--lf-timeout", type=float, default=None, help="低频应答截止秒数")
    p.add_argument("--hf-mode", choices=("single", "multi"), default=None,
                   help="高频单路或多路模式")
    p.add_argument("--hf-channels", default=None, help="启用的柜格通道，例如 1,2")
    p.add_argument("--port-hf", default=None, help="串口回退时的高频端口，覆盖 config.ini")
    p.add_argument("--port-lock", default=None, help="串口回退时的门禁端口，覆盖 config.ini")
    p.add_argument("--port-lf", default=None, help="串口回退时的低频端口，覆盖 config.ini")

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

    q = sub.add_parser("lf-card", help="读取低频领用卡与可用余额")
    q.set_defaults(func=cmd_lf_card)

    q = sub.add_parser("items", help="查看在柜可领用包装")
    q.set_defaults(func=cmd_items)

    q = sub.add_parser("inventory", help="盘点柜格并保存可信快照")
    q.set_defaults(func=cmd_inventory)

    q = sub.add_parser("sessions", help="查看未结束的领用会话")
    q.set_defaults(func=cmd_sessions)

    q = sub.add_parser("finish", help="按会话编号关柜复盘")
    q.add_argument("--session", required=True, help="领用会话编号")
    q.set_defaults(func=cmd_finish)

    q = sub.add_parser("issue", help="发低频领用卡（管理员）")
    q.add_argument("--name", required=True)
    q.add_argument("--staff", required=True)
    q.add_argument("--balance", default="0", help="初始余额，单位元，例如 20 或 12.5")
    add_user(q)
    q.set_defaults(func=cmd_issue)

    q = sub.add_parser("borrow", help="低频刷卡领用一包耗材")
    q.add_argument("--tag", default=None, help="目标标签 UID，优先使用")
    q.add_argument("--goods", type=int, default=None,
                   help="按耗材选择唯一在柜包装（与 --tag 二选一）")
    q.add_argument("--card", default=None, help="预先读取的低频卡号，用于核对")
    q.add_argument("--no-wait", action="store_true", help="只开柜并保留会话，稍后复盘")
    q.set_defaults(func=cmd_borrow)

    q = sub.add_parser("recharge", help="低频卡充值（管理员）")
    q.add_argument("--amount", required=True, help="充值金额，单位元，例如 5 或 12.5")
    add_user(q)
    q.set_defaults(func=cmd_recharge)

    q = sub.add_parser("bind", help="柜格标签入库（管理员）")
    q.add_argument("--goods", type=int, required=True, help="耗材目录 ID")
    q.add_argument("--slot", type=int, required=True, help="柜格通道号")
    add_user(q)
    q.set_defaults(func=cmd_bind)

    q = sub.add_parser("session-diff", help="查看会话开柜前后逐格差异（管理员）")
    q.add_argument("--session", required=True, help="领用会话编号")
    add_user(q)
    q.set_defaults(func=cmd_session_diff)

    q = sub.add_parser("review-session", help="管理员核对未结束的领用会话")
    q.add_argument("--session", required=True, help="领用会话编号")
    group = q.add_mutually_exclusive_group(required=True)
    group.add_argument("--settle", action="store_true", help="按原价结算一次")
    group.add_argument("--cancel", action="store_true", help="取消并释放占用")
    q.add_argument("--note", required=True, help="核对理由")
    q.add_argument("--adjust", default="",
                   help="库存调整，例如 EEEEEEEE=missing 或 EEEEEEEE=2")
    add_user(q)
    q.set_defaults(func=cmd_review_session)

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

    q = sub.add_parser("reconcile", help="核对手动开门结果（管理员）")
    q.add_argument("--op", required=True, help="操作编号")
    q.add_argument("--executed", type=lambda v: v.lower() in ("1", "true", "yes", "y"),
                   default=None, help="手动开门是否已执行")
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
