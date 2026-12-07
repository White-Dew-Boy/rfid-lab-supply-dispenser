# -*- coding: utf-8 -*-
"""
实验室耗材自助领用终端的图形界面。

默认只显示「耗材领用」。管理员登录后显示终端管理、领用卡和操作记录。
充值、发卡、卡片启停、门禁写操作、完整台账和导出都由服务层再次校验会话。
"""

from concurrent.futures import Future
from functools import wraps
import json
import os
import sys
from threading import Thread
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import auth as auth_mod
import db
import link
import service as svc
from connection_config import AUTH_PATH, CONFIG_PATH, save_connection

DEFAULT_CFG = {
    "mode": "wifi",
    "hf_addr": ("192.168.0.161", 4001),
    "lock_addr": ("192.168.0.166", 4001),
    "timeout": 2.0,
    "port_hf": "COM8",
    "port_lock": "COM2",
}

DB_PATH = os.path.join(HERE, "data", "ledger.db")
SLAVE = 0x0C
HEALTH_INTERVAL_MS = 10000
money = db.money

FONT_UI = ("Microsoft YaHei UI", 10)
FONT_UI_BIG = ("Microsoft YaHei UI", 13)
FONT_UI_MID = ("Microsoft YaHei UI", 11)

ACTION_LABELS = {
    "borrow": "耗材领用",
    "issue": "发放领用卡",
    "topup": "领用卡充值",
    "login": "管理员登录",
    "logout": "退出管理",
    "enable_card": "启用领用卡",
    "disable_card": "停用领用卡",
    "delete_card": "删除卡登记",
    "delete_ledger": "删除业务记录",
    "set_hold": "设置开锁时长",
    "reset_count": "开柜次数清零",
    "manual_open": "手动开柜",
    "export": "导出业务记录",
    "reconcile": "核对操作结果",
}
AUDIT_STATUS_LABELS = {
    "pending": "待处理",
    "unknown": "待核对",
    "success": "成功",
    "failed": "失败",
    "denied": "已拒绝",
    "reconciled": "已核对",
}
UNINITIALIZED_BALANCE = "领用卡余额未初始化"


def _open_and_probe(transport, slave, future):
    """在后台打开链路并检查两个节点，只将结果交回界面。"""
    if not future.set_running_or_notify_cancel():
        return
    phase = "打开传输链路"
    try:
        transport.open()
        service = svc.Service(transport, None)
        phase = "读卡器"
        card_present = service.ping_hf()
        phase = "耗材柜门锁"
        gate = service.lock_config(slave, tries=1)
    except Exception as exc:
        try:
            transport.close()
        except OSError:
            pass
        future.set_exception(svc.ServiceError(f"{phase}：{exc}"))
    else:
        future.set_result((transport, card_present, gate))


def _close_unused_connection(future):
    if not future.cancelled() and future.exception() is None:
        try:
            future.result()[0].close()
        except OSError:
            pass


def _audit_detail(text):
    """审计详情可能是 JSON，显示时整理为一行。"""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return _display_detail(text)
    if not isinstance(data, dict):
        return _display_detail(text)
    parts = []
    message = data.get("message", "")
    if message:
        parts.append(_display_detail(message))
    if data.get("name"):
        parts.append("姓名 %s" % data["name"])
    if data.get("staff"):
        parts.append("学工号 %s" % data["staff"])
    return "，".join(parts) if parts else _display_detail(text)


def _display_detail(text):
    """将服务层提示和历史记录中的技术用语转换成界面文案。"""
    return (str(text)
            .replace("回读钱包", "复核卡内余额")
            .replace("读钱包", "读取卡内余额")
            .replace("钱包已写入", "卡内余额已更新")
            .replace("钱包余额", "卡内余额")
            .replace("钱包未初始化", UNINITIALIZED_BALANCE)
            .replace("目标块不是值块", "领用卡余额区未初始化或损坏")
            .replace("块 5", "领用卡资料")
            .replace("商品 ", "耗材 "))


def _guarded(method):
    """阻止连续点击提交带来的第二次写入。"""
    @wraps(method)
    def wrapper(self, *args, **kwargs):
        if self._action_running:
            self.log("操作正在进行，请勿重复提交")
            return
        self._action_running = True
        try:
            return method(self, *args, **kwargs)
        finally:
            self.after(300, self._release_action)
    return wrapper


class App(tk.Tk):
    def __init__(self, db_path=None, slave=SLAVE, auto_connect=False, cfg=None,
                 config_path=CONFIG_PATH, auth_path=AUTH_PATH):
        super().__init__()
        self.title("实验室耗材自助领用机")
        self.geometry("1020x680")
        self.minsize(940, 620)

        self.option_add("*Font", FONT_UI)
        self.option_add("*TCombobox*Listbox.font", FONT_UI)
        style = ttk.Style(self)
        for name in ("TLabel", "TButton", "TEntry", "TNotebook.Tab",
                     "TLabelframe.Label", "TCombobox"):
            style.configure(name, font=FONT_UI)
        style.configure("Treeview", font=FONT_UI, rowheight=24)
        style.configure("Treeview.Heading", font=FONT_UI)

        self.slave = slave
        self.config_path = config_path
        self.cfg = dict(DEFAULT_CFG)
        if cfg:
            self.cfg.update(cfg)
        self.ledger = db.Ledger(db_path or DB_PATH)
        self.auth = auth_mod.AuthManager(auth_path)
        self.service = svc.Service(None, self.ledger, self.auth, source="gui")
        self.connected = False
        self.connection_future = None
        self.connection_poll = None
        self.node_buttons = []
        self.goods_index = {}
        self.pending_index = {}
        self.admin_tabs_visible = False
        self.issue_uid = None
        self.issue_preview_at = None
        self.topup_uid = None
        self.topup_balance = None
        self.topup_preview_at = None
        self._action_running = False
        self._last_health_state = None
        self._health_failures = 0
        self.startup_warning_text = ""
        try:
            pending_count = len(self.ledger.pending_audits())
        except Exception:
            pending_count = 0
        if getattr(self.ledger, "migration_error", None):
            self.startup_warning_text = (
                "数据库迁移失败：%s\n管理写操作已暂停，请联系维护者修复数据库。"
                % self.ledger.migration_error)
        elif pending_count:
            self.startup_warning_text = (
                "存在 %d 条待核对管理操作，请管理员登录后核对。" % pending_count)
        self.protocol("WM_DELETE_WINDOW", self.close)

        self._build_top()
        self._build_tabs()
        self._apply_session(False)
        self.refresh_all()
        if auto_connect:
            self.attach()
        elif self.startup_warning_text:
            self.log(self.startup_warning_text)
        else:
            self.log("请填写节点地址或串口号，再点击「连接」。")
        self.after(1000, self._session_tick)
        self.after(HEALTH_INTERVAL_MS, self._health_tick)

    def _build_top(self):
        bar = ttk.Frame(self, padding=(10, 8))
        bar.pack(fill="x")

        ttk.Label(bar, text="连接方式").pack(side="left")
        self.conn_mode = ttk.Combobox(bar, width=8, state="readonly",
                                      values=("WiFi", "串口"))
        self.conn_mode.current(0 if self.cfg.get("mode") == "wifi" else 1)
        self.conn_mode.pack(side="left", padx=(4, 12))
        self.conn_mode.bind("<<ComboboxSelected>>",
                            lambda _event: self._sync_conn_fields())

        ttk.Label(bar, text="读卡器").pack(side="left")
        self.hf_entry = ttk.Entry(bar, width=21)
        self.hf_entry.pack(side="left", padx=(4, 12))

        ttk.Label(bar, text="柜门锁").pack(side="left")
        self.lock_entry = ttk.Entry(bar, width=21)
        self.lock_entry.pack(side="left", padx=(4, 12))

        self.connection_button = ttk.Button(bar, text="连接", command=self.toggle_connection)
        self.connection_button.pack(side="left", padx=4)

        authbar = ttk.Frame(self, padding=(10, 0, 10, 6))
        authbar.pack(fill="x")
        self.auth_label = ttk.Label(authbar, text="普通模式")
        self.auth_label.pack(side="left")
        self.link_status = ttk.Label(authbar, text="未连接")
        self.link_status.pack(side="left", padx=(18, 0))
        self.auth_button = ttk.Button(authbar, text="管理员登录", command=self.toggle_login)
        self.auth_button.pack(side="right")

        self._sync_conn_fields()

        self.status = tk.Text(self, height=4, wrap="word")
        self.status.pack(fill="x", padx=10)

    # ------------------------------------------------------------ 连接参数
    def is_wifi(self):
        return self.conn_mode.current() == 0

    @staticmethod
    def _set_entry(entry, text):
        entry.delete(0, "end")
        entry.insert(0, text)

    def _sync_conn_fields(self):
        """切换连接方式时，把输入框换成对应的默认值（WiFi 地址 / 串口号）。"""
        if self.is_wifi():
            hf = link.fmt_addr(self.cfg["hf_addr"])
            lock = link.fmt_addr(self.cfg["lock_addr"])
        else:
            hf = self.cfg["port_hf"]
            lock = self.cfg["port_lock"]
        self._set_entry(self.hf_entry, hf)
        self._set_entry(self.lock_entry, lock)

    def build_transport(self):
        """按界面上的连接方式与地址造一个传输层对象。"""
        if self.is_wifi():
            return link.SocketTransport(
                link.parse_addr(self.hf_entry.get().strip()),
                link.parse_addr(self.lock_entry.get().strip()),
                self.cfg.get("timeout", 2.0))
        return svc.SerialTransport(self.hf_entry.get().strip(),
                                   self.lock_entry.get().strip())

    def _build_tabs(self):
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=8)

        self.tab_borrow = ttk.Frame(nb, padding=10)
        self.tab_admin = ttk.Frame(nb, padding=10)
        self.tab_cards = ttk.Frame(nb, padding=10)
        self.tab_ledger = ttk.Frame(nb, padding=10)
        nb.add(self.tab_borrow, text="耗材领用")
        nb.add(self.tab_admin, text="终端管理")
        nb.add(self.tab_cards, text="领用卡管理")
        nb.add(self.tab_ledger, text="操作记录")
        self.nb = nb

        self._build_borrow()
        self._build_admin()
        self._build_cards()
        self._build_ledger()

        nb.hide(self.tab_admin)
        nb.hide(self.tab_cards)
        nb.hide(self.tab_ledger)

    def _node_button(self, parent, text, command):
        button = ttk.Button(parent, text=text, command=command, state="disabled")
        self.node_buttons.append(button)
        return button

    def _build_borrow(self):
        f = self.tab_borrow

        card = ttk.LabelFrame(f, text="领用卡", padding=10)
        card.pack(fill="x")
        self.card_uid = ttk.Label(card, text="请将领用卡放在读卡区", font=FONT_UI_BIG)
        self.card_uid.pack(anchor="w")
        self.card_info = ttk.Label(card, text="")
        self.card_info.pack(anchor="w")
        self.card_balance = ttk.Label(card, text="", font=FONT_UI_MID)
        self.card_balance.pack(anchor="w")

        row = ttk.Frame(card)
        row.pack(fill="x", pady=(8, 0))
        self._node_button(row, "读取领用卡", self.do_read_card).pack(side="left")
        self._node_button(row, "刷新余额", self.do_refresh_balance).pack(side="left", padx=6)

        goods = ttk.LabelFrame(f, text="耗材清单", padding=10)
        goods.pack(fill="both", expand=True, pady=10)
        self.goods_tree = ttk.Treeview(goods, columns=("name", "price"), show="headings", height=6)
        self.goods_tree.heading("name", text="耗材名称", anchor="center")
        self.goods_tree.heading("price", text="单价", anchor="center")
        self.goods_tree.column("name", width=420, anchor="center")
        self.goods_tree.column("price", width=120, anchor="center")
        self.goods_tree.pack(fill="both", expand=True)

        act = ttk.Frame(goods)
        act.pack(fill="x", pady=(8, 0))
        self._node_button(act, "确认领用并开柜", self.do_borrow).pack(side="left")

    def _build_admin(self):
        f = self.tab_admin

        issue = ttk.LabelFrame(f, text="发放领用卡", padding=10)
        issue.pack(fill="x")
        grid = ttk.Frame(issue)
        grid.pack(fill="x")

        ttk.Label(grid, text="姓名").grid(row=0, column=0, sticky="w")
        self.issue_name = ttk.Entry(grid, width=16)
        self.issue_name.grid(row=0, column=1, padx=(4, 16))

        ttk.Label(grid, text="学工号").grid(row=0, column=2, sticky="w")
        self.issue_staff = ttk.Entry(grid, width=16)
        self.issue_staff.grid(row=0, column=3, padx=(4, 16))

        ttk.Label(grid, text="初始余额（元）").grid(row=0, column=4, sticky="w")
        self.issue_balance = ttk.Entry(grid, width=8)
        self.issue_balance.insert(0, "20")
        self.issue_balance.grid(row=0, column=5, padx=(4, 16))

        self.issue_preview = ttk.Label(issue, text="尚未读取待发放的卡")
        self.issue_preview.pack(anchor="w", pady=(6, 0))
        row = ttk.Frame(issue)
        row.pack(fill="x", pady=(6, 0))
        self._node_button(row, "读取待发放卡", self.do_preview_issue).pack(side="left")
        self._node_button(row, "确认发卡", self.do_issue).pack(side="left", padx=6)

        topup = ttk.LabelFrame(f, text="领用卡充值", padding=10)
        topup.pack(fill="x", pady=10)
        self.topup_card = ttk.Label(topup, text="尚未读取待充值的领用卡")
        self.topup_card.pack(anchor="w")
        row = ttk.Frame(topup)
        row.pack(fill="x", pady=(6, 0))
        self._node_button(row, "读取领用卡", self.do_preview_topup).pack(side="left")
        ttk.Label(row, text="充值金额（元）").pack(side="left", padx=(12, 4))
        self.topup_amount = ttk.Entry(row, width=8)
        self.topup_amount.insert(0, "10")
        self.topup_amount.pack(side="left")
        self._node_button(row, "确认充值", self.do_topup).pack(side="left", padx=6)

        gate = ttk.LabelFrame(f, text="耗材柜门锁", padding=10)
        gate.pack(fill="x", pady=(0, 10))
        self.gate_info = ttk.Label(gate, text="")
        self.gate_info.pack(anchor="w")
        row = ttk.Frame(gate)
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="开锁时长（毫秒）").pack(side="left")
        self.hold_ms = ttk.Entry(row, width=8)
        self.hold_ms.insert(0, "2000")
        self.hold_ms.pack(side="left", padx=(4, 12))
        self._node_button(row, "保存开锁时长", self.do_set_hold).pack(side="left")
        self._node_button(row, "刷新门锁状态", self.refresh_gate).pack(side="left", padx=6)
        self._node_button(row, "开柜次数清零", self.do_clear_count).pack(side="left", padx=6)
        self._node_button(row, "手动开柜", self.do_manual_open).pack(side="left", padx=6)

    def _build_cards(self):
        f = self.tab_cards

        cards = ttk.LabelFrame(f, text="已登记的领用卡", padding=10)
        cards.pack(fill="both", expand=True)
        self.card_tree = ttk.Treeview(cards, columns=("uid", "name", "staff", "perm", "enabled"),
                                      show="headings", height=8, selectmode="browse")
        for key, label, width in [("uid", "卡号", 140), ("name", "持卡人", 120),
                                  ("staff", "学工号", 120), ("perm", "卡片权限值", 90),
                                  ("enabled", "使用状态", 80)]:
            self.card_tree.heading(key, text=label)
            self.card_tree.column(key, width=width, anchor="w")
        self.card_tree.pack(fill="both", expand=True)

        row = ttk.Frame(cards)
        row.pack(fill="x", pady=(6, 0))
        self._node_button(row, "刷新", self.refresh_cards).pack(side="left")
        self._node_button(row, "启用", lambda: self.do_toggle_card(True)).pack(side="left", padx=6)
        self._node_button(row, "停用", lambda: self.do_toggle_card(False)).pack(side="left")
        ttk.Button(row, text="删除卡登记", command=self.do_delete_card).pack(side="left", padx=6)

    def _build_ledger(self):
        sub = ttk.Notebook(self.tab_ledger)
        sub.pack(fill="both", expand=True)
        self.ledger_nb = sub

        flow = ttk.Frame(sub, padding=6)
        audit = ttk.Frame(sub, padding=6)
        pending = ttk.Frame(sub, padding=6)
        sub.add(flow, text="业务记录")
        sub.add(audit, text="管理员操作")
        sub.add(pending, text="待核对")

        bar = ttk.Frame(flow)
        bar.pack(fill="x")
        self.summary = ttk.Label(bar, text="")
        self.summary.pack(side="left")
        ttk.Button(bar, text="刷新", command=self.refresh_ledger).pack(side="right")
        ttk.Button(bar, text="导出 CSV", command=self.do_export).pack(side="right", padx=6)
        ttk.Button(bar, text="删除选中记录", command=self.do_delete_ledger).pack(side="right")

        self.ledger_tree = ttk.Treeview(
            flow, columns=("ts", "uid", "kind", "amount", "balance", "result", "note"),
            show="headings", selectmode="browse")
        for key, label, width in [("ts", "时间", 150), ("uid", "卡号", 120),
                                  ("kind", "操作", 105), ("amount", "金额", 90),
                                  ("balance", "卡内余额", 90), ("result", "结果", 80),
                                  ("note", "备注", 260)]:
            self.ledger_tree.heading(key, text=label)
            self.ledger_tree.column(key, width=width, anchor="w")
        self.ledger_tree.pack(fill="both", expand=True, pady=(6, 0))

        bar = ttk.Frame(audit)
        bar.pack(fill="x")
        ttk.Label(bar, text="管理操作记录").pack(side="left")
        ttk.Button(bar, text="刷新", command=self.refresh_audit).pack(side="right")
        self.audit_tree = ttk.Treeview(
            audit, columns=("op", "started", "actor", "action", "target", "amount",
                            "status", "detail"),
            show="headings")
        for key, label, width in [("op", "操作编号", 230), ("started", "开始时间", 140),
                                  ("actor", "管理员", 80), ("action", "操作", 110),
                                  ("target", "目标", 100), ("amount", "金额/分", 80),
                                  ("status", "状态", 80), ("detail", "详情", 220)]:
            self.audit_tree.heading(key, text=label)
            self.audit_tree.column(key, width=width, anchor="w")
        self.audit_tree.pack(fill="both", expand=True, pady=(6, 0))

        bar = ttk.Frame(pending)
        bar.pack(fill="x")
        ttk.Label(bar, text="执行结果待核对的操作").pack(side="left")
        ttk.Button(bar, text="刷新", command=self.refresh_pending).pack(side="right")
        ttk.Button(bar, text="核对选中", command=self.do_reconcile).pack(side="right", padx=6)
        self.pending_tree = ttk.Treeview(
            pending, columns=("op", "started", "actor", "action", "target",
                              "amount", "before", "balance", "detail"),
            show="headings")
        for key, label, width in [("op", "操作编号", 230), ("started", "开始时间", 140),
                                  ("actor", "管理员", 80), ("action", "操作", 110),
                                  ("target", "目标", 100), ("amount", "金额/分", 80),
                                  ("before", "操作前余额", 90),
                                  ("balance", "预计余额", 90), ("detail", "详情", 220)]:
            self.pending_tree.heading(key, text=label)
            self.pending_tree.column(key, width=width, anchor="w")
        self.pending_tree.pack(fill="both", expand=True, pady=(6, 0))

    # ------------------------------------------------------------ 会话
    def toggle_login(self):
        if self.auth.is_admin():
            self.do_logout()
        else:
            self.do_login()

    def do_login(self):
        if not self.auth.has_credentials():
            messagebox.showwarning(
                "管理员登录", "未初始化管理员凭据，请联系维护者运行 admin-init")
            return

        dialog = tk.Toplevel(self)
        dialog.title("管理员登录")
        dialog.transient(self)
        dialog.resizable(False, False)
        dialog.grab_set()

        ttk.Label(dialog, text="账号").grid(row=0, column=0, sticky="w", padx=10, pady=(10, 4))
        user = ttk.Entry(dialog, width=22)
        user.insert(0, "admin")
        user.grid(row=0, column=1, padx=(0, 10), pady=(10, 4))
        ttk.Label(dialog, text="密码").grid(row=1, column=0, sticky="w", padx=10, pady=4)
        password = ttk.Entry(dialog, width=22, show="*")
        password.grid(row=1, column=1, padx=(0, 10), pady=4)

        def submit(_event=None):
            username = user.get().strip()
            secret = password.get()
            password.delete(0, "end")
            try:
                self.service.login(username, secret, source="gui")
            except Exception as exc:
                messagebox.showerror("登录失败", str(exc), parent=dialog)
                password.focus_set()
                return
            dialog.destroy()
            self._apply_session(True)
            self.log("管理员 %s 已登录" % username)

        buttons = ttk.Frame(dialog)
        buttons.grid(row=2, column=0, columnspan=2, pady=(6, 10))
        ttk.Button(buttons, text="登录", command=submit).pack(side="left", padx=4)
        ttk.Button(buttons, text="取消", command=dialog.destroy).pack(side="left", padx=4)
        dialog.bind("<Return>", submit)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        password.focus_set()

    def do_logout(self):
        if not messagebox.askyesno("退出管理", "确认退出管理员会话？"):
            return
        self.service.logout(source="gui")
        self._apply_session(False)
        self.log("已退出管理，回到普通模式")

    def _apply_session(self, admin):
        if admin:
            if not self.admin_tabs_visible:
                self.nb.add(self.tab_admin, text="终端管理")
                self.nb.add(self.tab_cards, text="领用卡管理")
                self.nb.add(self.tab_ledger, text="操作记录")
                self.admin_tabs_visible = True
            actor = self.auth.session.actor if self.auth.session is not None else ""
            self.auth_label.config(text="管理员：%s" % actor)
            self.auth_button.config(text="退出管理")
            self._update_session_label()
            self.refresh_cards()
            self.refresh_ledger()
            self.refresh_audit()
            self.refresh_pending()
        else:
            if self.admin_tabs_visible:
                self.nb.hide(self.tab_admin)
                self.nb.hide(self.tab_cards)
                self.nb.hide(self.tab_ledger)
                self.admin_tabs_visible = False
            self.nb.select(self.tab_borrow)
            self.auth_label.config(text="普通模式")
            self.auth_button.config(text="管理员登录")
            self._clear_admin_forms()

    def _clear_admin_forms(self):
        self.issue_uid = None
        self.issue_preview_at = None
        self.issue_preview.config(text="尚未读取待发放的卡")
        self.topup_uid = None
        self.topup_balance = None
        self.topup_preview_at = None
        self.topup_card.config(text="尚未读取待充值的领用卡")
        if self.card_tree.selection():
            self.card_tree.selection_remove(*self.card_tree.selection())

    def _update_session_label(self):
        if not self.auth.is_admin():
            return
        actor = self.auth.session.actor if self.auth.session is not None else ""
        self.auth_label.config(
            text="管理员：%s（剩余 %d 秒）" % (actor, int(self.auth.remaining())))

    def _session_tick(self):
        if self.admin_tabs_visible and not self.auth.is_admin():
            try:
                self.service.logout(source="gui", detail="空闲超时")
            except Exception:
                pass
            self._apply_session(False)
            self.log("管理员会话已超时，已切回普通模式")
        elif self.admin_tabs_visible:
            self._update_session_label()
        self.after(1000, self._session_tick)

    def _session_lost(self):
        if self.admin_tabs_visible:
            try:
                self.service.logout(source="gui", detail="会话失效")
            except Exception:
                pass
            self._apply_session(False)
            self.log("管理员会话已失效，已切回普通模式")

    def _set_link_status(self, text, level="idle"):
        colors = {"ok": "#1a7f37", "warn": "#9a6700",
                  "error": "#c62828", "idle": "#555555"}
        self.link_status.config(text=text, foreground=colors.get(level, "#555555"))

    def _health_tick(self):
        """定时轻量探测两个节点，只更新提示，不延长管理员会话。"""
        if self.connected and self.connection_future is None and not self._action_running:
            try:
                result = self.service.health_check(self.slave)
            except Exception as exc:
                self._register_health_failure("连接检查失败", str(exc))
            else:
                if result["busy"]:
                    self._health_failures = 0
                    self._set_link_status("节点被占用，未探测", "warn")
                elif result["hf"] and result["lock"]:
                    self._health_failures = 0
                    self._set_link_status("连接正常", "ok")
                    if self._last_health_state is False:
                        self.log("连接检查恢复正常")
                    self._last_health_state = True
                else:
                    parts = []
                    detail = []
                    if not result["hf"]:
                        parts.append("高频节点无响应")
                        if result["hf_detail"]:
                            detail.append("高频：%s" % result["hf_detail"])
                    if not result["lock"]:
                        parts.append("门禁节点无响应")
                        if result["lock_detail"]:
                            detail.append("门禁：%s" % result["lock_detail"])
                    self._register_health_failure(
                        "连接异常：%s" % "、".join(parts), "；".join(detail))
        self.after(HEALTH_INTERVAL_MS, self._health_tick)

    def _register_health_failure(self, text, detail=""):
        self._health_failures += 1
        if self._health_failures >= 3:
            self.disconnect("连续 3 次连接检查失败，已自动断开并退出管理员会话。")
            self._set_link_status("连接异常，已自动断开", "error")
            self._health_failures = 0
            self._last_health_state = None
            return
        self._set_link_status("%s（%d/3）" % (text, self._health_failures), "error")
        if self._last_health_state is not False:
            suffix = "（%s）" % detail if detail else ""
            self.log(text + suffix)
        self._last_health_state = False

    def _action_failed(self, prefix, exc):
        self.log("%s：%s" % (prefix, _display_detail(exc)))
        if self.admin_tabs_visible and not self.auth.is_admin():
            self._session_lost()

    def _release_action(self):
        try:
            if self.winfo_exists():
                self._action_running = False
        except tk.TclError:
            pass

    # ------------------------------------------------------------ 连接
    def _close_transport(self):
        if self.service.t is not None:
            transport, self.service.t = self.service.t, None
            self.connected = False
            transport.close()

    def _set_connection_state(self, connected, connecting=False):
        label = "连接中…" if connecting else "断开" if connected else "连接"
        self.connection_button.config(text=label, state="disabled" if connecting else "normal")
        if connecting:
            self._set_link_status("连接中…", "warn")
        elif connected:
            self._set_link_status("连接正常", "ok")
        else:
            self._set_link_status("未连接", "idle")
        locked = connected or connecting
        self.conn_mode.config(state="disabled" if locked else "readonly")
        state = "disabled" if locked else "normal"
        self.hf_entry.config(state=state)
        self.lock_entry.config(state=state)
        for button in self.node_buttons:
            button.state(["!disabled" if connected else "disabled"])

    def toggle_connection(self):
        if not self.connected:
            self.attach()
        else:
            self.disconnect()

    def attach(self):
        if self.connected or self.connection_future is not None:
            return
        mode = "wifi" if self.is_wifi() else "serial"
        try:
            transport = self.build_transport()
        except ValueError as exc:
            self.log(f"连接失败：{exc}")
            return

        self.connection_future = Future()
        self._last_health_state = None
        self._health_failures = 0
        self._set_connection_state(False, connecting=True)
        self.log("正在连接读卡器和耗材柜门锁…")
        Thread(
            target=_open_and_probe,
            args=(transport, self.slave, self.connection_future),
            daemon=True,
        ).start()
        self.connection_poll = self.after(50, self._finish_connection, mode)

    def _finish_connection(self, mode):
        future = self.connection_future
        if not future.done():
            self.connection_poll = self.after(50, self._finish_connection, mode)
            return

        self.connection_future = self.connection_poll = None
        try:
            transport, card_present, gate = future.result()
        except svc.ServiceError as exc:
            self._set_connection_state(False)
            self._set_link_status("连接失败", "error")
            self.log(f"连接失败：{exc}")
            return

        self.service.t = transport
        self.connected = True
        self._set_connection_state(False)
        if mode == "wifi":
            self.cfg.update(mode=mode, hf_addr=transport.hf_addr, lock_addr=transport.lock_addr)
        else:
            self.cfg.update(mode=mode, port_hf=transport.port_hf, port_lock=transport.port_lock)
        self._sync_conn_fields()
        self._set_connection_state(True)
        self._last_health_state = True

        warning = ""
        try:
            save_connection(self.config_path, mode, self.hf_entry.get(), self.lock_entry.get())
        except (OSError, UnicodeError) as exc:
            warning = f"连接配置保存失败：{exc}\n"
        hf_status = "在线" if card_present else "在线，未检测到卡片"
        prefix = self.startup_warning_text + "\n" if self.startup_warning_text else ""
        self.log(prefix + warning + f"读卡器：{hf_status}\n柜门锁：在线")
        self._show_gate_config(gate)

    def disconnect(self, message="已断开连接"):
        self._last_health_state = None
        self._health_failures = 0
        if self.admin_tabs_visible:
            try:
                self.service.logout(source="gui", detail="设备断开")
            except Exception:
                pass
            self._apply_session(False)
        try:
            self._close_transport()
        except OSError as exc:
            message = f"关闭连接时出错：{exc}"
        self._set_connection_state(False)
        self.card_uid.config(text="请将领用卡放在读卡区")
        self.card_info.config(text="")
        self.card_balance.config(text="")
        self.refresh_gate()
        self.log(message)

    def close(self):
        if self.connection_future is not None:
            self.after_cancel(self.connection_poll)
            self.connection_future.add_done_callback(_close_unused_connection)
            self.connection_future.cancel()
        try:
            if self.auth.session is not None:
                self.service.logout(source="gui", detail="关闭程序")
        except Exception:
            pass
        self._close_transport()
        self.ledger.close()
        self.destroy()

    def log(self, text):
        self.status.delete("1.0", "end")
        self.status.insert("end", text)

    # ------------------------------------------------------------ 刷新
    def refresh_all(self):
        self.refresh_goods()
        self.refresh_gate()
        if self.auth.is_admin():
            self.refresh_cards()
            self.refresh_ledger()
            self.refresh_audit()
            self.refresh_pending()

    def refresh_goods(self):
        self.goods_tree.delete(*self.goods_tree.get_children())
        self.goods_index.clear()
        for g in self.ledger.list_goods():
            iid = self.goods_tree.insert("", "end", values=(g["name"], money(g["price"])))
            self.goods_index[iid] = g["id"]

    def refresh_cards(self):
        self.card_tree.delete(*self.card_tree.get_children())
        if not self.auth.is_admin():
            return
        try:
            rows = self.service.list_cards()
        except Exception as exc:
            self.log("读取领用卡登记失败：%s" % exc)
            return
        for c in rows:
            self.card_tree.insert("", "end", values=(
                c["uid"], c["name"], c["staff"], c["permission"],
                "已启用" if c["enabled"] else "已停用"))

    def refresh_gate(self):
        if not self.connected:
            self.gate_info.config(text="柜门锁未连接")
            return
        try:
            cfg = self.service.lock_config(self.slave)
        except Exception as exc:
            self.gate_info.config(text="无法读取柜门锁状态：%s" % exc)
        else:
            self._show_gate_config(cfg)

    def _show_gate_config(self, cfg):
        self.gate_info.config(text="开锁时长 %d 毫秒，累计开柜 %d 次，配置版本 %04X"
                              % (cfg["hold_ms"], cfg["count"], cfg["version"]))

    def refresh_ledger(self):
        self.ledger_tree.delete(*self.ledger_tree.get_children())
        if not self.auth.is_admin():
            self.summary.config(text="")
            return
        try:
            rows = self.service.list_ledger()
            s = self.service.summary()
        except Exception as exc:
            self.log("读取业务记录失败：%s" % exc)
            return
        for r in rows:
            note = r["note"]
            if r["kind"] == "borrow" and r["result"] == 25 and note.startswith("余额不足，需 "):
                note = f"余额不足，需 {money(r['amount'])}"
            self.ledger_tree.insert("", "end", iid=str(r["id"]), values=(
                r["ts"], r["uid"], ACTION_LABELS.get(r["kind"], r["kind"]), money(r["amount"]),
                money(r["balance"]), "成功" if r["result"] == 0 else "失败 (%d)" % r["result"], note))
        self.summary.config(text="共 %d 条，成功 %d，失败 %d，领用扣费合计 %s"
                            % (s["total"], s["ok"], s["fail"], money(s["spent"])))

    def refresh_audit(self):
        self.audit_tree.delete(*self.audit_tree.get_children())
        if not self.auth.is_admin():
            return
        try:
            rows = self.service.list_audit()
        except Exception as exc:
            self.log("读取管理员操作记录失败：%s" % exc)
            return
        for r in rows:
            self.audit_tree.insert("", "end", values=(
                r["operation_id"], r["started_at"], r["actor"], ACTION_LABELS.get(r["action"], r["action"]),
                r["target_uid"] or r["target_device"],
                "" if r["amount_cents"] is None else r["amount_cents"],
                AUDIT_STATUS_LABELS.get(r["status"], r["status"]), _audit_detail(r["detail"])))

    def refresh_pending(self):
        self.pending_tree.delete(*self.pending_tree.get_children())
        self.pending_index.clear()
        if not self.auth.is_admin():
            return
        try:
            rows = self.service.pending_audits()
        except Exception as exc:
            self.log("读取待核对操作失败：%s" % exc)
            return
        for r in rows:
            iid = self.pending_tree.insert("", "end", values=(
                r["operation_id"], r["started_at"], r["actor"], ACTION_LABELS.get(r["action"], r["action"]),
                r["target_uid"] or r["target_device"],
                "" if r["amount_cents"] is None else r["amount_cents"],
                "" if r["balance_before"] is None else r["balance_before"],
                "" if r["balance_after"] is None else r["balance_after"],
                _audit_detail(r["detail"])))
            self.pending_index[iid] = r

    # ------------------------------------------------------------ 普通业务
    def do_read_card(self):
        try:
            info = self.service.read_card(allow_uninitialized=True)
            uid = info["uid"]
            self.card_uid.config(text="卡号 %s" % uid)
            card = self.ledger.get_card(uid)
            if card:
                self.card_info.config(text="持卡人 %s　学工号 %s　%s"
                                      % (card["name"], card["staff"],
                                         "已启用" if card["enabled"] else "已停用"))
            else:
                self.card_info.config(text="此卡尚未登记，请联系管理员")
            if info["balance"] is None:
                self.card_balance.config(text=UNINITIALIZED_BALANCE)
            else:
                self.card_balance.config(text="卡内余额 %s" % money(info["balance"]))
            self.log("读卡成功 %s" % uid)
        except Exception as exc:
            self.card_uid.config(text="请将领用卡放在读卡区")
            self.card_info.config(text="")
            self.card_balance.config(text="")
            self.log("读卡失败：%s" % _display_detail(exc))

    def do_refresh_balance(self):
        try:
            info = self.service.read_card(allow_uninitialized=True)
            if info["balance"] is None:
                self.card_balance.config(text=UNINITIALIZED_BALANCE)
            else:
                self.card_balance.config(text="卡内余额 %s" % money(info["balance"]))
        except Exception as exc:
            self.log("查询卡内余额失败：%s" % _display_detail(exc))

    @_guarded
    def do_borrow(self):
        sel = self.goods_tree.selection()
        if not sel:
            messagebox.showinfo("耗材领用", "请先在耗材清单中选择要领用的物品。")
            return
        goods_id = self.goods_index[sel[0]]
        try:
            r = self.service.borrow(goods_id, self.slave)
            self.log("领用成功：%s。已扣费 %s，卡内余额 %s。请打开耗材柜取用。"
                     % (r["goods"], money(r["paid"]), money(r["balance"])))
            self.refresh_ledger()
            self.refresh_gate()
            self.do_refresh_balance()
        except Exception as exc:
            self.log("领用失败：%s" % _display_detail(exc))
            self.refresh_ledger()

    # ------------------------------------------------------------ 管理业务
    def do_preview_issue(self):
        try:
            info = self.service.read_card(allow_uninitialized=True)
        except Exception as exc:
            self._action_failed("读取待发放卡失败", exc)
            return
        uid = info["uid"]
        self.issue_uid = uid
        self.issue_preview_at = time.monotonic()
        card = self.ledger.get_card(uid)
        state = "已登记" if card else "未登记"
        if info["balance"] is None:
            balance_text = UNINITIALIZED_BALANCE
        else:
            balance_text = "卡内余额 %s" % money(info["balance"])
        self.issue_preview.config(text="卡号 %s，%s，%s" % (uid, state, balance_text))
        self.log("已读取待发放卡 %s" % uid)

    @_guarded
    def do_issue(self):
        if self.issue_uid is None:
            messagebox.showinfo("发放领用卡", "请先点「读取待发放卡」确认卡号。")
            return
        if self.issue_preview_at is None or time.monotonic() - self.issue_preview_at > 30:
            self.issue_uid = None
            self.issue_preview_at = None
            self.issue_preview.config(text="卡片信息已过期，请重新读取")
            messagebox.showinfo("发放领用卡", "距上次读卡已超过 30 秒，请重新读取待发放的卡。")
            return
        uid = self.issue_uid
        name = self.issue_name.get().strip()
        staff = self.issue_staff.get().strip()
        if not name or not staff:
            messagebox.showwarning("持卡人信息不完整", "请填写姓名和学工号。")
            return
        try:
            cents = db.yuan_to_cents(self.issue_balance.get())
        except ValueError as exc:
            messagebox.showwarning("金额格式", str(exc))
            return
        if not messagebox.askyesno(
                "确认发卡",
                "卡号 %s\n姓名 %s\n学工号 %s\n初始余额 %s"
                % (uid, name, staff, money(cents))):
            return
        self.issue_uid = None
        self.issue_preview_at = None
        self.issue_preview.config(text="尚未读取待发放的卡")
        try:
            r = self.service.issue(name, staff, cents,
                                   expected_uid=uid, source="gui")
            self.log("发卡成功 %s，姓名 %s，初始 %s"
                     % (r["uid"], name, money(r["balance"])))
            self.refresh_cards()
            self.refresh_ledger()
            self.refresh_audit()
            self.refresh_pending()
        except Exception as exc:
            self._action_failed("发卡失败", exc)
            self.refresh_audit()
            self.refresh_pending()

    def do_preview_topup(self):
        try:
            info = self.service.read_card(allow_uninitialized=True)
        except Exception as exc:
            self._action_failed("读卡失败", exc)
            return
        uid = info["uid"]
        if info["balance"] is None:
            self.topup_uid = None
            self.topup_balance = None
            self.topup_preview_at = None
            self.topup_card.config(text="卡号 %s　%s，暂不能充值" % (uid, UNINITIALIZED_BALANCE))
            self.log("领用卡 %s：%s" % (uid, UNINITIALIZED_BALANCE))
            return
        balance = info["balance"]
        card = self.ledger.get_card(uid)
        self.topup_uid = uid
        self.topup_balance = balance
        self.topup_preview_at = time.monotonic()
        if card:
            text = "卡号 %s　%s　学工号 %s　%s　卡内余额 %s" % (
                uid, card["name"], card["staff"],
                "已启用" if card["enabled"] else "已停用", money(balance))
        else:
            text = "卡号 %s　未登记　卡内余额 %s" % (uid, money(balance))
        self.topup_card.config(text=text)
        self.log("已读取领用卡 %s，卡内余额 %s" % (uid, money(balance)))

    @_guarded
    def do_topup(self):
        if self.topup_uid is None:
            messagebox.showinfo("领用卡充值", "请先点「读取领用卡」确认卡号。")
            return
        if self.topup_preview_at is None or time.monotonic() - self.topup_preview_at > 30:
            self.topup_uid = None
            self.topup_balance = None
            self.topup_preview_at = None
            self.topup_card.config(text="卡片信息已过期，请重新读取")
            messagebox.showinfo("领用卡充值", "距上次读卡已超过 30 秒，请重新读取领用卡。")
            return
        uid = self.topup_uid
        balance = self.topup_balance
        try:
            cents = db.yuan_to_cents(self.topup_amount.get())
        except ValueError as exc:
            messagebox.showwarning("金额格式", str(exc))
            return
        if cents <= 0:
            messagebox.showwarning("金额", "充值金额需大于 0")
            return
        expected = None if balance is None else balance + cents
        if not messagebox.askyesno(
                "确认充值",
                "卡号 %s\n当前余额 %s\n充值 %s\n预计余额 %s"
                % (uid, money(balance), money(cents), money(expected))):
            return
        self.topup_uid = None
        self.topup_balance = None
        self.topup_preview_at = None
        self.topup_card.config(text="本次充值已提交，请重新读卡")
        try:
            r = self.service.recharge(
                cents, expected_uid=uid,
                expected_balance=balance, source="gui")
            self.log("充值 %s，余额 %s（操作 %s）"
                     % (money(r["amount"]), money(r["balance"]),
                        r["operation_id"][:8]))
            self.refresh_ledger()
            self.refresh_audit()
            self.refresh_pending()
            self.do_refresh_balance()
        except Exception as exc:
            self._action_failed("充值失败", exc)
            self.refresh_audit()
            self.refresh_pending()

    @_guarded
    def do_toggle_card(self, enabled):
        sel = self.card_tree.selection()
        if not sel:
            messagebox.showinfo("卡片状态", "先在卡台账里选中一张卡")
            return
        uid = self.card_tree.item(sel[0], "values")[0]
        action = "启用" if enabled else "停用"
        if not messagebox.askyesno("确认%s" % action,
                                   "确认%s卡 %s？" % (action, uid)):
            return
        try:
            r = self.service.set_card_enabled(uid, enabled, source="gui")
            self.log("卡 %s 已%s（操作 %s）" % (uid, action, r["operation_id"][:8]))
            self.refresh_cards()
            self.refresh_audit()
        except Exception as exc:
            self._action_failed("%s失败" % action, exc)

    @_guarded
    def do_delete_card(self):
        selected = self.card_tree.selection()
        if not selected:
            messagebox.showinfo("删除卡登记", "请先选中一张卡。")
            return
        uid, name, *_ = self.card_tree.item(selected[0], "values")
        if not messagebox.askyesno(
                "确认删除卡登记",
                "删除卡 %s（%s）的本机登记？\n"
                "卡内余额和历史记录会保留。这张卡将无法领用或充值，重新发卡会重设卡内余额。"
                % (uid, name), default=messagebox.NO):
            return
        try:
            self.service.delete_card(uid, source="gui")
        except Exception as exc:
            self._action_failed("删除卡登记失败", exc)
            messagebox.showwarning("删除卡登记失败", str(exc))
            return
        self.log("已删除卡 %s 的登记" % uid)
        self.refresh_cards()
        self.refresh_audit()

    @_guarded
    def do_delete_ledger(self):
        selected = self.ledger_tree.selection()
        if not selected:
            messagebox.showinfo("删除业务记录", "请先选中一条业务记录。")
            return
        ledger_id = int(selected[0])
        ts, uid, kind, amount, *_ = self.ledger_tree.item(selected[0], "values")
        if not messagebox.askyesno(
                "确认删除业务记录",
                "删除记录 #%d？\n时间 %s，卡号 %s，操作 %s，金额 %s。\n"
                "该记录将从列表、汇总和导出中移除，卡内余额不会变化。"
                % (ledger_id, ts, uid, kind, amount), default=messagebox.NO):
            return
        try:
            self.service.delete_ledger_entry(ledger_id, source="gui")
        except Exception as exc:
            self._action_failed("删除业务记录失败", exc)
            messagebox.showwarning("删除业务记录失败", str(exc))
            return
        self.log("已删除业务记录 #%d" % ledger_id)
        self.refresh_ledger()
        self.refresh_audit()

    @_guarded
    def do_set_hold(self):
        current = self.gate_info.cget("text")
        try:
            ms = int(self.hold_ms.get())
        except ValueError:
            messagebox.showwarning("时长", "请填整数毫秒")
            return
        if not 100 <= ms <= 60000:
            messagebox.showwarning("时长", "取值范围 100 至 60000 毫秒")
            return
        if not messagebox.askyesno(
                "设置柜门开锁时长", "当前状态：%s\n新开锁时长：%d 毫秒" % (current, ms)):
            return
        try:
            r = self.service.lock_set_hold(self.slave, ms, source="gui")
            self.log("开锁时长已写入 %d ms（操作 %s）" % (ms, r["operation_id"][:8]))
            self.refresh_gate()
            self.refresh_audit()
        except Exception as exc:
            self._action_failed("写开锁时长失败", exc)

    @_guarded
    def do_clear_count(self):
        current = self.gate_info.cget("text")
        if not messagebox.askyesno("开柜次数清零", "当前状态：%s\n确认将累计开柜次数清零？" % current):
            return
        try:
            r = self.service.lock_reset_count(self.slave, source="gui")
            self.log("开柜次数已清零（操作 %s）" % r["operation_id"][:8])
            self.refresh_gate()
            self.refresh_audit()
        except Exception as exc:
            self._action_failed("清零失败", exc)

    @_guarded
    def do_manual_open(self):
        if not messagebox.askyesno("手动开柜", "确认解锁耗材柜？"):
            return
        try:
            r = self.service.manual_open_gate(self.slave, source="gui")
            self.log("耗材柜已解锁，时长 %d 毫秒（操作 %s）"
                     % (r["hold_ms"], r["operation_id"][:8]))
            self.refresh_gate()
            self.refresh_audit()
        except Exception as exc:
            self._action_failed("手动开柜失败", exc)
            self.refresh_pending()
            self.refresh_audit()

    @_guarded
    def do_export(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".csv", filetypes=[("CSV", "*.csv")],
            initialfile="耗材领用机业务记录.csv")
        if not path:
            return
        try:
            r = self.service.export_csv(path, source="gui")
            self.log("已导出 %d 条到 %s（操作 %s）"
                     % (r["count"], path, r["operation_id"][:8]))
            self.refresh_audit()
        except Exception as exc:
            self._action_failed("导出失败", exc)

    @_guarded
    def do_reconcile(self):
        sel = self.pending_tree.selection()
        if not sel:
            messagebox.showinfo("核对", "先在待核对列表里选中一项")
            return
        record = self.pending_index.get(sel[0])
        if record is None:
            return
        executed = None
        if record["action"] == "manual_open":
            choice = messagebox.askyesnocancel(
                "核对手动开柜", "请现场确认耗材柜是否已解锁。\n是 = 已解锁，否 = 未解锁")
            if choice is None:
                return
            executed = bool(choice)
        try:
            try:
                r = self.service.reconcile(record["operation_id"], executed=executed,
                                           source="gui")
            except svc.ProfileIncomplete as exc:
                if not messagebox.askyesno(
                        "补写领用卡资料",
                        "%s\n\n是否补写领用卡资料后继续核对？卡内余额会保留。"
                        % _display_detail(exc)):
                    self.log("核对暂停：领用卡资料尚未补写")
                    self.refresh_pending()
                    return
                r = self.service.reconcile(
                    record["operation_id"], executed=executed,
                    rewrite_profile=True, source="gui")
            self.log("操作 %s：%s"
                     % (r["operation_id"][:8], AUDIT_STATUS_LABELS.get(r["status"], r["status"])))
            self.refresh_cards()
            self.refresh_ledger()
            self.refresh_audit()
            self.refresh_pending()
        except Exception as exc:
            self._action_failed("核对失败", exc)
            self.refresh_pending()


def selftest():
    """使用本机模拟节点、临时 SQLite 和临时凭据跑一遍界面与权限边界。"""
    import tempfile

    code_dir = os.path.dirname(HERE)
    if code_dir not in sys.path:
        sys.path.insert(0, code_dir)
    from simulator import nodes as sim
    from simulator.server import serve_nodes

    cases = []

    def check(name, cond, detail=""):
        cases.append((name, bool(cond), detail))

    uid_registered = bytes([0x39, 0x8B, 0xBE, 0x96])
    uid_new = bytes([0xA1, 0xB2, 0xC3, 0xD4])
    hf = sim.HfNode()
    card_registered = sim.MifareCard(uid_registered, balance=2000)
    card_new = sim.MifareCard(uid_new, balance=0)
    card_new.blocks[4] = bytes(16)
    card_new.blocks[5] = bytes(16)
    hf.insert(card_registered)
    hf.insert(card_new)
    hf.place(uid_registered)
    lock = sim.LockNode(slave=SLAVE)

    original = {
        "askyesno": messagebox.askyesno,
        "askyesnocancel": messagebox.askyesnocancel,
        "showinfo": messagebox.showinfo,
        "showwarning": messagebox.showwarning,
        "showerror": messagebox.showerror,
        "timeout": auth_mod.IDLE_TIMEOUT,
    }
    messagebox.askyesno = lambda *a, **k: True
    messagebox.askyesnocancel = lambda *a, **k: True
    messagebox.showinfo = lambda *a, **k: None
    messagebox.showwarning = lambda *a, **k: None
    messagebox.showerror = lambda *a, **k: None

    app = None
    temp = tempfile.TemporaryDirectory()
    try:
        with serve_nodes(hf, lock) as (hf_addr, lock_addr):
            db_path = os.path.join(temp.name, "ledger.db")
            auth_path = os.path.join(temp.name, "admin_auth.json")
            seed = db.Ledger(db_path)
            seed.insert_card("398BBE96", "20240001", "张三", 1, 1)
            seed.close()
            auth_mod.initialize_credentials(auth_path, "admin", "test-password")

            cfg = {"mode": "wifi", "hf_addr": hf_addr, "lock_addr": lock_addr,
                   "timeout": 2.0}
            app = App(db_path=db_path, slave=SLAVE, auto_connect=True, cfg=cfg,
                      config_path=os.path.join(temp.name, "config.ini"),
                      auth_path=auth_path)

            def settle():
                app.update()
                app._action_running = False

            while app.connection_future is not None:
                app.update()
                time.sleep(0.01)
            settle()
            check("节点连接", app.connected)
            if app.connected:
                check("连接状态提示正常",
                      app.link_status.cget("text") == "连接正常")
                app._health_tick()
                settle()
                check("定时探测保持正常",
                      app.link_status.cget("text") == "连接正常")
                actual_health = app.service.health_check
                app.service.health_check = lambda slave=SLAVE: {
                    "hf": False, "lock": True, "busy": False,
                    "hf_detail": "模拟超时", "lock_detail": ""}
                app._health_tick()
                settle()
                check("定时探测提示高频异常",
                      "高频节点无响应" in app.link_status.cget("text"))
                app.service.health_check = lambda slave=SLAVE: {
                    "hf": True, "lock": True, "busy": False,
                    "hf_detail": "成功", "lock_detail": "2000 ms"}
                app._health_tick()
                settle()
                check("定时探测恢复正常提示",
                      app.link_status.cget("text") == "连接正常")
                app.service.health_check = lambda slave=SLAVE: {
                    "hf": False, "lock": False, "busy": True,
                    "hf_detail": "", "lock_detail": ""}
                app._health_tick()
                settle()
                check("定时探测提示节点占用",
                      "占用" in app.link_status.cget("text"))
                app.service.health_check = actual_health
                check("启动为普通模式",
                      not app.admin_tabs_visible
                      and app.auth_button.cget("text") == "管理员登录")
                app.do_read_card()
                check("领用页显示领用卡和卡内余额",
                      app.nb.tab(app.tab_borrow, "text") == "耗材领用"
                      and app.card_balance.cget("text").startswith("卡内余额 "))
                check("管理页初始隐藏",
                      app.nb.tab(app.tab_admin, "state") == "hidden")
                check("卡台账初始隐藏",
                      app.nb.tab(app.tab_cards, "state") == "hidden"
                      and app.nb.tab(app.tab_admin, "state") == "hidden")
                check("充值控件位于管理页",
                      str(app.topup_amount).startswith(str(app.tab_admin)))

                before = card_registered.balance()
                try:
                    app.service.recharge(500)
                    check("普通模式充值被拒", False, "未抛异常")
                except svc.ServiceError:
                    check("普通模式充值被拒", card_registered.balance() == before)
                try:
                    app.service.issue("李四", "20240202", 0)
                    check("普通模式发卡被拒", False, "未抛异常")
                except svc.ServiceError:
                    check("普通模式发卡被拒", app.ledger.get_card("A1B2C3D4") is None)
                opens = len(lock.open_events)
                try:
                    app.service.manual_open_gate()
                    check("普通模式开门被拒", False, "未抛异常")
                except svc.ServiceError:
                    check("普通模式开门被拒", len(lock.open_events) == opens)
                out_denied = os.path.join(temp.name, "denied.csv")
                try:
                    app.service.export_csv(out_denied)
                    check("普通模式导出被拒", False, "未抛异常")
                except svc.ServiceError:
                    check("普通模式导出被拒", not os.path.exists(out_denied))

                kids = app.goods_tree.get_children()
                app.goods_tree.selection_set(kids[0])
                app.do_borrow()
                settle()
                check("普通领用并开锁",
                      "领用成功" in app.status.get("1.0", "end")
                      and card_registered.balance() == before - 300)

                try:
                    app.service.login("admin", "wrong")
                    check("错误密码被拒", False, "未抛异常")
                except svc.ServiceError:
                    check("错误密码被拒", not app.auth.is_admin())
                app.service.login("admin", "test-password")
                app._apply_session(True)
                settle()
                check("管理员登录后开放页签",
                      app.admin_tabs_visible
                      and app.nb.tab(app.tab_admin, "state") == "normal"
                      and app.nb.tab(app.tab_cards, "state") == "normal")
                check("操作记录显示中文操作和结果",
                      app.nb.tab(app.tab_ledger, "text") == "操作记录"
                      and any(app.ledger_tree.set(row, "kind") == "耗材领用"
                              and app.ledger_tree.set(row, "result") == "成功"
                              for row in app.ledger_tree.get_children())
                      and any(app.audit_tree.set(row, "action") == "管理员登录"
                              and app.audit_tree.set(row, "status") == "成功"
                              for row in app.audit_tree.get_children()))

                app.service.logout(source="gui")
                app._apply_session(False)
                settle()
                check("主动退出后管理页隐藏",
                      not app.admin_tabs_visible
                      and app.nb.tab(app.tab_cards, "state") == "hidden")
                balance_after_logout = card_registered.balance()
                try:
                    app.service.recharge(100, expected_uid="398BBE96")
                    check("主动退出后管理请求被拒", False, "未抛异常")
                except svc.ServiceError:
                    check("主动退出后管理请求被拒",
                          card_registered.balance() == balance_after_logout)
                app.service.login("admin", "test-password")
                app._apply_session(True)
                settle()
                check("重新登录恢复管理页",
                      app.admin_tabs_visible
                      and app.nb.tab(app.tab_cards, "state") == "normal")

                hf.place(uid_new)
                app.do_preview_issue()
                check("空白卡发卡预读不报错",
                      app.issue_uid == "A1B2C3D4"
                      and UNINITIALIZED_BALANCE in app.issue_preview.cget("text"))
                app.issue_name.delete(0, "end")
                app.issue_name.insert(0, "李四")
                app.issue_staff.delete(0, "end")
                app.issue_staff.insert(0, "20240202")
                app.issue_balance.delete(0, "end")
                app.issue_balance.insert(0, "20")
                app.do_issue()
                settle()
                issued = app.ledger.get_card("A1B2C3D4")
                check("空白卡首次发卡成功",
                      issued is not None and issued["permission"] == 1
                      and card_new.balance() == 2000
                      and card_new.blocks[5][:2] == bytes([1, 1]))
                balance_after_issue = card_new.balance()
                app.do_preview_issue()
                app.do_issue()
                settle()
                check("重复发卡在写卡前被拒",
                      "发卡失败" in app.status.get("1.0", "end")
                      and card_new.balance() == balance_after_issue)

                hf.place(uid_registered)
                app.do_preview_topup()
                app.topup_amount.delete(0, "end")
                app.topup_amount.insert(0, "5")
                app.do_topup()
                app.do_topup()
                settle()
                check("管理员充值且连续点击只执行一次",
                      card_registered.balance() == before - 300 + 500)
                app.do_topup()
                settle()
                check("本次预览不能再次充值",
                      card_registered.balance() == before - 300 + 500)
                topups = [row for row in app.ledger.list_ledger(1000)
                          if row["uid"] == "398BBE96" and row["kind"] == "topup"]
                check("本次预览只产生一条充值流水", len(topups) == 1)
                app.do_preview_topup()
                app.do_topup()
                settle()
                check("重新读卡后可以继续充值",
                      card_registered.balance() == before - 300 + 1000)

                app.service.set_card_enabled("398BBE96", False)
                disabled_balance = card_registered.balance()
                try:
                    app.service.borrow(1)
                    check("停用卡领用被拒", False, "未抛异常")
                except svc.ServiceError:
                    check("停用卡领用被拒", card_registered.balance() == disabled_balance)
                try:
                    app.service.recharge(100, expected_uid="398BBE96")
                    check("停用卡充值被拒", False, "未抛异常")
                except svc.ServiceError:
                    check("停用卡充值被拒", card_registered.balance() == disabled_balance)
                app.service.set_card_enabled("398BBE96", True)

                opens = len(lock.open_events)
                app.service.manual_open_gate()
                check("管理员手动开门", len(lock.open_events) == opens + 1)
                app.service.lock_set_hold(SLAVE, 800)
                check("管理员改开锁时长", lock.eeprom[0x0080] == 800)
                app.service.lock_reset_count(SLAVE)
                check("管理员清零计数", lock.eeprom[0x0081] == 0)

                out = os.path.join(temp.name, "flow.csv")
                result = app.service.export_csv(out)
                check("管理员导出流水",
                      result["count"] >= 2 and os.path.isfile(out))

                audit = app.service.list_audit()
                actions = {row["action"] for row in audit}
                check("审计含登录与管理动作",
                      {"login", "issue", "topup", "manual_open"} <= actions)

                issued_uid = uid_new.hex().upper()
                issue_row = next(row for row in app.service.list_ledger()
                                 if row["uid"] == issued_uid and row["kind"] == "issue")
                entry_id = issue_row["id"]
                original_wallet = card_new.blocks[4]
                app.refresh_cards()
                card_item = next(item for item in app.card_tree.get_children()
                                 if app.card_tree.set(item, "uid") == issued_uid)
                app.card_tree.selection_set(card_item)
                app.do_delete_card()
                settle()
                check("删除卡登记保留卡内钱包及流水",
                      app.ledger.get_card(issued_uid) is None
                      and card_new.blocks[4] == original_wallet
                      and not app.card_tree.exists(card_item)
                      and any(row["id"] == entry_id for row in app.service.list_ledger()))

                app.refresh_ledger()
                total_before_delete = app.service.summary()["total"]
                app.ledger_tree.selection_set(str(entry_id))
                app.do_delete_ledger()
                settle()
                check("删除流水后列表、汇总和导出同时更新",
                      not app.ledger_tree.exists(str(entry_id))
                      and app.service.summary()["total"] == total_before_delete - 1
                      and app.service.export_csv(out)["count"] == total_before_delete - 1
                      and card_new.blocks[4] == original_wallet)
                audit = app.service.list_audit()
                check("删除记录关联管理员和原流水",
                      any(row["action"] == "delete_card" and row["actor"] == "admin"
                          and row["target_uid"] == issued_uid for row in audit)
                      and any(row["action"] == "delete_ledger" and row["actor"] == "admin"
                              and row["ledger_id"] == entry_id for row in audit))

                auth_mod.IDLE_TIMEOUT = 0.2
                time.sleep(0.3)
                app._session_tick()
                settle()
                check("空闲超时退回普通模式",
                      not app.admin_tabs_visible and not app.auth.is_admin())
                balance_before_timeout = card_registered.balance()
                try:
                    app.service.recharge(100, expected_uid="398BBE96")
                    check("超时后管理请求被拒", False, "未抛异常")
                except svc.ServiceError:
                    check("超时后管理请求被拒",
                          card_registered.balance() == balance_before_timeout)
                existing_entry = app.ledger.list_ledger()[0]["id"]
                try:
                    app.service.delete_card(uid_registered.hex().upper())
                    check("普通模式删除卡登记被拒", False, "未抛异常")
                except svc.ServiceError:
                    check("普通模式删除卡登记被拒",
                          app.ledger.get_card(uid_registered.hex().upper()) is not None)
                try:
                    app.service.delete_ledger_entry(existing_entry)
                    check("普通模式删除流水被拒", False, "未抛异常")
                except svc.ServiceError:
                    check("普通模式删除流水被拒",
                          any(row["id"] == existing_entry for row in app.ledger.list_ledger()))

                auth_mod.IDLE_TIMEOUT = original["timeout"]
                app.service.login("admin", "test-password")
                app._apply_session(True)
                settle()
                check("自动断开前管理员已登录", app.admin_tabs_visible)
                actual_health = app.service.health_check
                app.service.health_check = lambda slave=SLAVE: {
                    "hf": False, "lock": False, "busy": False,
                    "hf_detail": "模拟超时", "lock_detail": "模拟超时"}
                app._health_tick()
                settle()
                check("第 1 次失败保持连接",
                      app.connected and "1/3" in app.link_status.cget("text"))
                app._health_tick()
                settle()
                check("第 2 次失败保持连接",
                      app.connected and "2/3" in app.link_status.cget("text"))
                app._health_tick()
                settle()
                check("连续 3 次失败自动断开",
                      not app.connected
                      and app.connection_button.cget("text") == "连接")
                check("自动断开退出管理员会话",
                      not app.admin_tabs_visible and not app.auth.is_admin())
                check("自动断开状态提示",
                      "已自动断开" in app.link_status.cget("text"))
                app.service.health_check = actual_health
    except Exception as exc:
        check("执行过程未抛异常", False, "%s: %s" % (type(exc).__name__, exc))
    finally:
        messagebox.askyesno = original["askyesno"]
        messagebox.askyesnocancel = original["askyesnocancel"]
        messagebox.showinfo = original["showinfo"]
        messagebox.showwarning = original["showwarning"]
        messagebox.showerror = original["showerror"]
        auth_mod.IDLE_TIMEOUT = original["timeout"]
        if app is not None:
            try:
                app.close()
            except tk.TclError:
                pass
        temp.cleanup()

    passed = 0
    for name, ok, detail in cases:
        passed += ok
        line = "%-22s %s" % (name, "PASS" if ok else "FAIL")
        if detail:
            line += "   " + detail
        print(line)
    print("")
    print("%d / %d 通过" % (passed, len(cases)))
    return 0 if passed == len(cases) else 1


def main():
    cfg = None
    try:
        from start import load_config
        cfg = load_config()
    except Exception:
        pass
    app = App(cfg=cfg)
    app.mainloop()


if __name__ == "__main__":
    main()
