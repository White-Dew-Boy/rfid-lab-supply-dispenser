# -*- coding: utf-8 -*-
"""
实验室耗材自助领用终端的图形界面。

默认只显示「耗材领用」。管理员登录后可使用终端管理、柜内标签台账、柜格诊断、领用卡管理和操作记录。
充值、发卡、卡片启停、门禁写操作、完整台账和导出都由服务层再次校验会话。
"""

from concurrent.futures import Future, ThreadPoolExecutor
from functools import wraps
import os
import sys
from threading import Thread, current_thread
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import auth as auth_mod
import db
import lf_proto as lf
import link
import service as svc
from connection_config import AUTH_PATH, CONFIG_PATH, save_connection

DEFAULT_CFG = {
    "mode": "wifi",
    "hf_addr": ("192.168.0.160", 4001),
    "lock_addr": ("192.168.0.166", 4001),
    "lf_addr": ("192.168.0.162", 4001),
    "hf_channels": [1, 2],
    "timeout": 2.0,
    "lf_timeout": 2.0,
    "port_hf": "COM8",
    "port_lock": "COM2",
    "port_lf": "COM4",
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
    "issue_lf": "发放低频领用卡",
    "topup": "领用卡充值",
    "topup_lf": "低频卡充值",
    "bind_tag": "柜格标签入库",
    "return_tag": "退回入库",
    "delete_tag": "删除标签",
    "review_session": "核对领用会话",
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


def _open_and_probe(transport, slave, slots, future):
    """在后台打开链路并检查三个节点，只将结果交回界面。"""
    if not future.set_running_or_notify_cancel():
        return
    phase = "打开传输链路"
    try:
        transport.open()
        service = svc.Service(transport, None, slots=slots)
        phase = "低频读卡器"
        try:
            lf_state = service.ping_lf()
        except Exception as exc:
            if "未连接低频" in str(exc) or "未配置低频" in str(exc):
                lf_state = "unconfigured"
            else:
                raise
        phase = "柜内高频读卡器"
        hf_status = service.ping_hf()
        phase = "耗材柜门锁"
        gate = service.lock_config(slave)
    except Exception as exc:
        try:
            transport.close()
        except OSError:
            pass
        future.set_exception(svc.ServiceError(f"{phase}：{exc}"))
    else:
        future.set_result((transport, hf_status, lf_state, gate))


def _close_unused_connection(future):
    if not future.cancelled() and future.exception() is None:
        try:
            future.result()[0].close()
        except OSError:
            pass


def _display_detail(text):
    return str(text).replace("商品 ", "耗材 ")


def _parse_adjustments(text):
    """解析界面输入的 UID=missing 或 UID=柜格。"""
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


def _device_call(method, label):
    """只调度设备通信。盘点内的选路和读卡直接在同一个工作线程执行。"""
    @wraps(method)
    def call(self, *args, **kwargs):
        if current_thread() is not self.ui_thread:
            return method(self, *args, **kwargs)
        return self.run_io(label, method, self, *args, **kwargs)
    return call


class GuiService(svc.Service):
    """业务事务、权限检查和 SQLite 连接仍归界面线程所有。"""
    def __init__(self, run_io, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ui_thread = current_thread()
        self.run_io = run_io
        self.scan_round = 0

    _trusted_snapshot = _device_call(svc.Service._trusted_snapshot, "正在盘点")
    _slot_uid = _device_call(svc.Service._slot_uid, "正在读取柜格标签")
    _read_lf_card = _device_call(svc.Service._read_lf_card, "正在读取领用卡")
    _lock_xfer = _device_call(svc.Service._lock_xfer, "正在与门禁通信")
    _open_gate = _device_call(svc.Service._open_gate, "正在开柜")
    _send_unlock_once = _device_call(svc.Service._send_unlock_once, "正在开柜")
    health_check = _device_call(svc.Service.health_check, "正在检查连接")

    def _inventory_round(self, *args, **kwargs):
        self.scan_round += 1
        return super()._inventory_round(*args, **kwargs)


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
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rfid")
        self._io_busy = False
        self._close_pending = False
        self.service = GuiService(self._run_io,
            None, self.ledger, self.auth, source="gui",
            slots=self.cfg.get("hf_channels"),
            inventory=self.cfg.get("inventory"))
        self.connected = False
        self.connection_future = None
        self.connection_poll = None
        self.node_buttons = []
        self.goods_index = {}
        self.inventory_failure = None
        self.pending_index = {}
        self.session_index = {}
        self.tag_index = {}
        self.admin_tabs_visible = False
        self.issue_uid = None
        self.issue_preview_at = None
        self.topup_uid = None
        self.topup_balance = None
        self.topup_preview_at = None
        self.bind_preview_uid = None
        self.lf_card_uid = None
        self.current_session_id = None
        self._action_running = False
        self._last_health_state = None
        self._health_failures = 0
        self.startup_warning_text = ""
        try:
            pending_count = len(self.ledger.pending_audits())
        except Exception:
            pending_count = 0
        try:
            recovered = self.service.resume_sessions()
        except Exception:
            recovered = []
        open_sessions = []
        try:
            open_sessions = self.ledger.unfinished_sessions()
        except Exception:
            open_sessions = []
        if open_sessions:
            self.current_session_id = open_sessions[0]["session_id"]
        if getattr(self.ledger, "migration_error", None):
            self.startup_warning_text = (
                "数据库迁移失败：%s\n管理写操作已暂停，请联系维护者修复数据库。"
                % self.ledger.migration_error)
        elif pending_count:
            self.startup_warning_text = (
                "存在 %d 条待核对管理操作，请管理员登录后核对。" % pending_count)
        if recovered:
            self.startup_warning_text += (
                "\n已恢复 %d 笔未结束的领用会话，请按实际柜况复盘。" % len(recovered))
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

        ttk.Label(bar, text="低频").pack(side="left")
        self.lf_entry = ttk.Entry(bar, width=18)
        self.lf_entry.pack(side="left", padx=(4, 10))

        ttk.Label(bar, text="柜内高频").pack(side="left")
        self.hf_entry = ttk.Entry(bar, width=18)
        self.hf_entry.pack(side="left", padx=(4, 10))

        ttk.Label(bar, text="柜门锁").pack(side="left")
        self.lock_entry = ttk.Entry(bar, width=18)
        self.lock_entry.pack(side="left", padx=(4, 10))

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

        log_panel = ttk.Frame(self)
        log_panel.pack(fill="x", padx=10)
        self.status = tk.Text(log_panel, height=2, wrap="word")
        log_scrollbar = ttk.Scrollbar(log_panel, orient="vertical", command=self.status.yview)
        log_scrollbar.pack(side="right", fill="y")
        self.status.pack(side="left", fill="x", expand=True)
        self.status.configure(yscrollcommand=log_scrollbar.set)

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
            lf_addr = self.cfg.get("lf_addr")
            hf = link.fmt_addr(self.cfg["hf_addr"])
            lock = link.fmt_addr(self.cfg["lock_addr"])
            lf = link.fmt_addr(lf_addr) if lf_addr else ""
        else:
            hf = self.cfg["port_hf"]
            lock = self.cfg["port_lock"]
            lf = self.cfg.get("port_lf", "")
        self._set_entry(self.lf_entry, lf)
        self._set_entry(self.hf_entry, hf)
        self._set_entry(self.lock_entry, lock)

    def build_transport(self):
        """按界面上的连接方式与地址造一个传输层对象。"""
        if self.is_wifi():
            lf_text = self.lf_entry.get().strip()
            return link.SocketTransport(
                link.parse_addr(self.hf_entry.get().strip()),
                link.parse_addr(self.lock_entry.get().strip()),
                link.parse_addr(lf_text) if lf_text else None,
                self.cfg.get("timeout", 2.0),
                lf_timeout=self.cfg.get("lf_timeout", 2.0),
                lock_timeout=self.cfg.get("lock_timeout", 5.0))
        return svc.SerialTransport(
            self.hf_entry.get().strip(), self.lock_entry.get().strip(),
            self.lf_entry.get().strip() or None,
            lf_timeout=self.cfg.get("lf_timeout", 2.0))

    def _build_tabs(self):
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=8)

        self.tab_borrow = ttk.Frame(nb, padding=10)
        self.tab_admin = ttk.Frame(nb, padding=10)
        self.tab_tags = ttk.Frame(nb, padding=10)
        self.tab_diagnostics = ttk.Frame(nb, padding=10)
        self.tab_cards = ttk.Frame(nb, padding=10)
        self.tab_ledger = ttk.Frame(nb, padding=10)
        nb.add(self.tab_borrow, text="耗材领用")
        nb.add(self.tab_admin, text="终端管理")
        nb.add(self.tab_tags, text="柜内标签台账")
        nb.add(self.tab_diagnostics, text="柜格诊断")
        nb.add(self.tab_cards, text="领用卡管理")
        nb.add(self.tab_ledger, text="操作记录")
        self.nb = nb

        self._build_borrow()
        self._build_admin()
        self._build_tags()
        self._build_diagnostics()
        self._build_cards()
        self._build_ledger()

        nb.hide(self.tab_admin)
        nb.hide(self.tab_tags)
        nb.hide(self.tab_diagnostics)
        nb.hide(self.tab_cards)
        nb.hide(self.tab_ledger)

    def _node_button(self, parent, text, command):
        button = ttk.Button(parent, text=text, command=command, state="disabled")
        self.node_buttons.append(button)
        return button

    def _build_borrow(self):
        f = self.tab_borrow

        card = ttk.LabelFrame(f, text="低频领用卡", padding=10)
        card.pack(fill="x")
        row = ttk.Frame(card)
        row.pack(side="right", anchor="s", padx=(8, 0))
        details = ttk.Frame(card)
        details.pack(side="left", fill="x", expand=True)
        self.card_uid = ttk.Label(details, text="请将低频领用卡放在读卡区", font=FONT_UI_BIG)
        self.card_uid.pack(anchor="w")
        self.card_info = ttk.Label(details, text="")
        self.card_info.pack(anchor="w")
        self.card_balance = ttk.Label(details, text="", font=FONT_UI_MID)
        self.card_balance.pack(anchor="w")

        self._node_button(row, "读取领用卡", self.do_read_card).pack(side="left")
        self._node_button(row, "刷新余额", self.do_refresh_balance).pack(side="left", padx=6)

        goods = ttk.LabelFrame(f, text="在柜耗材（标签与柜格位置匹配）", padding=10)
        goods.pack(fill="both", expand=True, pady=(8, 0))
        goods.columnconfigure(0, weight=1)
        goods.rowconfigure(1, weight=1)
        self.inventory_summary = ttk.Label(goods)
        self.inventory_summary.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))

        self.goods_tree = ttk.Treeview(
            goods, columns=("name", "price", "slot", "tag"),
            show="headings", height=6, selectmode="browse")
        self.goods_tree.heading("name", text="耗材名称", anchor="center")
        self.goods_tree.heading("price", text="单价", anchor="center")
        self.goods_tree.heading("slot", text="柜格", anchor="center")
        self.goods_tree.heading("tag", text="标签 UID", anchor="center")
        self.goods_tree.column("name", width=330, anchor="center")
        self.goods_tree.column("price", width=100, anchor="center")
        self.goods_tree.column("slot", width=70, anchor="center")
        self.goods_tree.column("tag", width=150, anchor="center")
        self.goods_tree.grid(row=1, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(goods, orient="vertical", command=self.goods_tree.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.goods_tree.configure(yscrollcommand=scrollbar.set)

        self.session_label = ttk.Label(goods, text="")
        self.session_label.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        act = ttk.Frame(goods)
        act.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self._node_button(act, "刷新柜内盘点", self.do_refresh_inventory).pack(side="left")
        self._node_button(act, "确认开柜", self.do_borrow).pack(side="left", padx=6)
        self._node_button(act, "关柜复盘", self.do_finish_borrow).pack(side="left")

    def _build_admin(self):
        canvas = tk.Canvas(self.tab_admin, highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(self.tab_admin, orient="vertical", command=canvas.yview)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.configure(yscrollcommand=scrollbar.set)
        f = ttk.Frame(canvas)
        content = canvas.create_window(0, 0, window=f, anchor="nw")
        f.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox(content)))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(content, width=event.width))

        def scroll_admin(event):
            if event.delta:
                steps = max(1, abs(event.delta) // 120)
                canvas.yview_scroll(-steps if event.delta > 0 else steps, "units")
            return "break"

        def show_focused_control(event):
            widget = event.widget
            top = widget.winfo_rooty() - canvas.winfo_rooty()
            bottom = top + widget.winfo_height()
            if top < 0 or bottom > canvas.winfo_height():
                offset = top if top < 0 else bottom - canvas.winfo_height()
                canvas.yview_moveto((canvas.canvasy(0) + offset) / f.winfo_height())

        issue = ttk.LabelFrame(f, text="发放低频领用卡", padding=10)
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

        self.issue_preview = ttk.Label(issue, text="尚未读取待发放的低频卡")
        self.issue_preview.pack(anchor="w", pady=(6, 0))
        row = ttk.Frame(issue)
        row.pack(fill="x", pady=(6, 0))
        self._node_button(row, "读取待发放卡", self.do_preview_issue).pack(side="left")
        self._node_button(row, "确认发卡", self.do_issue).pack(side="left", padx=6)

        topup = ttk.LabelFrame(f, text="低频卡充值", padding=10)
        topup.pack(fill="x", pady=10)
        self.topup_card = ttk.Label(topup, text="尚未读取待充值的低频卡")
        self.topup_card.pack(anchor="w")
        row = ttk.Frame(topup)
        row.pack(fill="x", pady=(6, 0))
        self._node_button(row, "读取领用卡", self.do_preview_topup).pack(side="left")
        ttk.Label(row, text="充值金额（元）").pack(side="left", padx=(12, 4))
        self.topup_amount = ttk.Entry(row, width=8)
        self.topup_amount.insert(0, "10")
        self.topup_amount.pack(side="left")
        self._node_button(row, "确认充值", self.do_topup).pack(side="left", padx=6)

        bind = ttk.LabelFrame(f, text="柜格标签入库", padding=10)
        bind.pack(fill="x", pady=(0, 10))
        row = ttk.Frame(bind)
        row.pack(fill="x")
        ttk.Label(row, text="耗材").pack(side="left")
        self.bind_goods = ttk.Combobox(row, width=22, state="readonly")
        self.bind_goods.pack(side="left", padx=(4, 12))
        ttk.Label(row, text="柜格").pack(side="left")
        self.bind_slot = ttk.Combobox(
            row, width=5, state="readonly",
            values=tuple(str(s) for s in self.service.slots))
        if self.service.slots:
            self.bind_slot.current(0)
        self.bind_slot.pack(side="left", padx=(4, 12))
        self._node_button(row, "读取柜格标签", self.do_preview_bind).pack(side="left")
        self._node_button(row, "确认入库", self.do_bind).pack(side="left", padx=6)
        self.bind_preview = ttk.Label(bind, text="尚未读取柜格标签")
        self.bind_preview.pack(anchor="w", pady=(6, 0))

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

        canvas.bind("<MouseWheel>", scroll_admin)
        widgets = [f]
        while widgets:
            widget = widgets.pop()
            widgets.extend(widget.winfo_children())
            if not isinstance(widget, ttk.Combobox):
                widget.bind("<MouseWheel>", scroll_admin)
            if isinstance(widget, (ttk.Button, ttk.Entry, ttk.Combobox, ttk.Spinbox)):
                widget.bind("<FocusIn>", show_focused_control)

    def _build_tags(self):
        table = ttk.Frame(self.tab_tags)
        self.tag_tree = ttk.Treeview(
            table, columns=("tag", "goods", "slot", "status", "seen"),
            show="headings", selectmode="browse")
        for key, label, width in (("tag", "标签 UID", 140), ("goods", "耗材", 200),
                                  ("slot", "柜格", 70), ("status", "状态", 90),
                                  ("seen", "最后盘点", 150)):
            self.tag_tree.heading(key, text=label)
            self.tag_tree.column(key, width=width, anchor="w")
        self.tag_tree.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(table, orient="vertical", command=self.tag_tree.yview)
        scrollbar.pack(side="right", fill="y")
        self.tag_tree.configure(yscrollcommand=scrollbar.set)
        actions = ttk.Frame(self.tab_tags)
        actions.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(actions, text="刷新标签台账", command=self.refresh_tag_items).pack(side="left")
        ttk.Label(actions, text="退回柜格").pack(side="left", padx=(16, 4))
        self.return_slot = ttk.Combobox(
            actions, width=5, state="readonly",
            values=tuple(str(slot) for slot in self.service.slots))
        self.return_slot.pack(side="left")
        ttk.Label(actions, text="退回原因").pack(side="left", padx=(12, 4))
        self.return_reason = ttk.Entry(actions, width=24)
        self.return_reason.pack(side="left")
        self._node_button(actions, "退回入库", self.do_return_tag).pack(side="left", padx=6)
        ttk.Button(actions, text="删除标签", command=self.do_delete_tag).pack(side="right")
        table.pack(fill="both", expand=True)

    def _build_diagnostics(self):
        table = ttk.Frame(self.tab_diagnostics)
        self.inventory_details_tree = ttk.Treeview(
            table, columns=("slot", "uid", "status", "detail"),
            show="headings", selectmode="none")
        for key, title, width in (("slot", "柜格", 60), ("uid", "实际标签 UID", 140),
                                  ("status", "台账状态", 90), ("detail", "盘点诊断", 520)):
            self.inventory_details_tree.heading(key, text=title)
            self.inventory_details_tree.column(key, width=width, stretch=key == "detail")
        self.inventory_details_tree.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(table, orient="vertical",
                                  command=self.inventory_details_tree.yview)
        scrollbar.pack(side="right", fill="y")
        self.inventory_details_tree.config(yscrollcommand=scrollbar.set)
        self.diagnostics_refresh_button = self._node_button(
            self.tab_diagnostics, "刷新柜内盘点", self.do_refresh_inventory)
        self.diagnostics_refresh_button.pack(side="bottom", anchor="w", pady=(6, 0))
        table.pack(fill="both", expand=True)

    def _build_cards(self):
        f = self.tab_cards

        cards = ttk.LabelFrame(f, text="已登记的领用卡", padding=10)
        cards.pack(fill="both", expand=True)
        self.card_tree = ttk.Treeview(
            cards, columns=("uid", "name", "staff", "kind", "balance", "enabled"),
            show="headings", height=8, selectmode="browse")
        for key, label, width in [("uid", "卡号", 140), ("name", "持卡人", 110),
                                  ("staff", "学工号", 110), ("kind", "卡种", 90),
                                  ("balance", "本地余额", 90), ("enabled", "使用状态", 80)]:
            self.card_tree.heading(key, text=label)
            self.card_tree.column(key, width=width, anchor="w")
        row = ttk.Frame(cards)
        row.pack(side="bottom", fill="x", pady=(6, 0))
        self._node_button(row, "刷新", self.refresh_cards).pack(side="left")
        self._node_button(row, "启用", lambda: self.do_toggle_card(True)).pack(side="left", padx=6)
        self._node_button(row, "停用", lambda: self.do_toggle_card(False)).pack(side="left")
        ttk.Button(row, text="删除卡登记", command=self.do_delete_card).pack(side="left", padx=6)
        self.card_tree.pack(fill="both", expand=True)

    def _build_ledger(self):
        sub = ttk.Notebook(self.tab_ledger)
        sub.pack(fill="both", expand=True)
        self.ledger_nb = sub

        flow = ttk.Frame(sub, padding=6)
        audit = ttk.Frame(sub, padding=6)
        pending = ttk.Frame(sub, padding=6)
        sessions = ttk.Frame(sub, padding=6)
        sub.add(flow, text="业务记录")
        sub.add(audit, text="管理员操作")
        sub.add(pending, text="待核对")
        sub.add(sessions, text="待核对领用")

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
                                  ("balance", "余额", 90), ("result", "结果", 80),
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

        bar = ttk.Frame(sessions)
        bar.pack(fill="x")
        ttk.Label(bar, text="未结束或待核对的领用会话").pack(side="left")
        ttk.Button(bar, text="刷新", command=self.refresh_sessions).pack(side="right")
        ttk.Button(bar, text="取消并释放", command=lambda: self.do_review_session("cancel")).pack(
            side="right", padx=6)
        ttk.Button(bar, text="按原价结算", command=lambda: self.do_review_session("settle")).pack(
            side="right")
        ttk.Button(bar, text="归位后重新复盘", command=self.do_session_reinventory).pack(
            side="right", padx=6)
        ttk.Button(bar, text="查看逐格差异", command=self.do_session_diff).pack(side="right")
        self.session_tree = ttk.Treeview(
            sessions, columns=("session", "card", "tag", "goods", "slot", "price",
                               "status", "created", "note"),
            show="headings", selectmode="browse")
        for key, label, width in [("session", "会话编号", 200), ("card", "卡号", 100),
                                  ("tag", "标签 UID", 100), ("goods", "耗材", 140),
                                  ("slot", "柜格", 55), ("price", "价格", 75),
                                  ("status", "状态", 90), ("created", "创建时间", 140),
                                  ("note", "说明", 220)]:
            self.session_tree.heading(key, text=label)
            self.session_tree.column(key, width=width, anchor="w")
        self.session_tree.pack(fill="both", expand=True, pady=(6, 0))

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
                self.nb.add(self.tab_tags, text="柜内标签台账")
                self.nb.add(self.tab_diagnostics, text="柜格诊断")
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
            self.refresh_tag_items()
            self.refresh_sessions()
            self.refresh_bind_goods()
            self.refresh_inventory_details()
        else:
            if self.admin_tabs_visible:
                self.nb.hide(self.tab_admin)
                self.nb.hide(self.tab_tags)
                self.nb.hide(self.tab_diagnostics)
                self.nb.hide(self.tab_cards)
                self.nb.hide(self.tab_ledger)
                self.admin_tabs_visible = False
            self.nb.select(self.tab_borrow)
            self.auth_label.config(text="普通模式")
            self.auth_button.config(text="管理员登录")
            self._clear_admin_forms()
            self.tag_tree.delete(*self.tag_tree.get_children())
            self.tag_index.clear()
            self.return_slot.set("")
            self.return_reason.delete(0, "end")
            self.inventory_details_tree.delete(*self.inventory_details_tree.get_children())

    def _clear_admin_forms(self):
        self.issue_uid = None
        self.issue_preview_at = None
        self.issue_preview.config(text="尚未读取待发放的低频卡")
        self.topup_uid = None
        self.topup_balance = None
        self.topup_preview_at = None
        self.topup_card.config(text="尚未读取待充值的低频卡")
        self.bind_preview_uid = None
        if hasattr(self, "bind_preview"):
            self.bind_preview.config(text="尚未读取柜格标签")
        if self.card_tree.selection():
            self.card_tree.selection_remove(*self.card_tree.selection())

    def _update_session_label(self):
        if not self.auth.is_admin():
            return
        actor = self.auth.session.actor if self.auth.session is not None else ""
        self.auth_label.config(
            text="管理员：%s（剩余 %d 秒）" % (actor, int(self.auth.remaining())))

    def _run_io(self, label, method, *args, **kwargs):
        """等待设备期间继续处理 Tk 消息，禁止重入和中途关闭串口。"""
        if self._io_busy:
            raise svc.ServiceError("设备正在通信，请稍后再试")

        def controls(parent):
            for child in parent.winfo_children():
                if isinstance(child, (ttk.Button, ttk.Entry, ttk.Combobox, ttk.Radiobutton)):
                    if not child.instate(["disabled"]):
                        yield child
                else:
                    yield from controls(child)

        enabled = list(controls(self))
        previous = self.link_status.cget("text")
        done = tk.BooleanVar(self)
        self._io_busy = True
        self.service.scan_round = 0
        try:
            for widget in enabled:
                widget.state(["disabled"])
            future = self._worker.submit(method, *args, **kwargs)

            def poll():
                if future.done():
                    done.set(True)
                    return
                count = self.service.scan_round
                suffix = f" · 第 {count}/{self.service.inventory.max_rounds} 轮" if count else ""
                self.link_status.config(text=label + suffix + "…")
                self.after(20, poll)

            self.after(0, poll)
            self.wait_variable(done)
            return future.result()
        finally:
            self._io_busy = False
            self.link_status.config(text=previous)
            for widget in enabled:
                widget.state(["!disabled"])
            if self._close_pending:
                self._close_pending = False
                self.after_idle(self.close)

    def _session_tick(self):
        if self._io_busy:
            self.after(1000, self._session_tick)
            return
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
        """定时检查三个节点，继电器动作期间跳过门禁查询。"""
        if (self.connected and self.connection_future is None and not self._action_running
                and not self._io_busy and self.grab_current() is None):
            try:
                result = self.service.health_check(self.slave)
            except Exception as exc:
                self._register_health_failure("连接检查失败", str(exc))
            else:
                if result.get("gate"):
                    self._show_gate_config(result["gate"])
                if result["busy"]:
                    self._health_failures = 0
                    self._set_link_status("节点被占用，未探测", "warn")
                elif result.get("lock_busy") and result["hf"] and result["lf"]:
                    self._set_link_status("开锁中，稍后检查门禁", "warn")
                elif result["hf"] and result["lf"] and result["lock"]:
                    self._health_failures = 0
                    if result.get("hf_warning"):
                        self._set_link_status("高频在线，当前天线" + result["hf_detail"], "warn")
                    else:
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
                    if not result["lf"]:
                        parts.append("低频节点无响应")
                        if result["lf_detail"]:
                            detail.append("低频：%s" % result["lf_detail"])
                    if not result["lock"] and not result.get("lock_busy"):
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
        self.lf_entry.config(state=state)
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
            args=(transport, self.slave, self.service.slots,
                  self.connection_future),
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
            transport, hf_status, lf_state, gate = future.result()
        except svc.ServiceError as exc:
            self._set_connection_state(False)
            self._set_link_status("连接失败", "error")
            self.log(f"连接失败：{exc}")
            return

        self.service.t = transport
        self.service.lock_hold_ms = gate["hold_ms"]
        self.service.lock_ready_at = 0.0
        self.connected = True
        self._set_connection_state(False)
        if mode == "wifi":
            self.cfg.update(mode=mode, hf_addr=transport.hf_addr,
                            lock_addr=transport.lock_addr, lf_addr=transport.lf_addr)
        else:
            self.cfg.update(mode=mode, port_hf=transport.port_hf,
                            port_lock=transport.port_lock, port_lf=transport.port_lf)
        self._sync_conn_fields()
        self._set_connection_state(True)
        self._last_health_state = True

        warning = ""
        try:
            save_connection(self.config_path, mode, self.hf_entry.get(),
                            self.lock_entry.get(), self.lf_entry.get())
        except (OSError, UnicodeError) as exc:
            warning = f"连接配置保存失败：{exc}\n"
        if lf_state == "unconfigured":
            lf_status = "未配置"
        elif lf_state == lf.STATE_TAG:
            lf_status = "在线，已读到卡"
        else:
            lf_status = "在线，当前无卡"
        prefix = self.startup_warning_text + "\n" if self.startup_warning_text else ""
        self.log(prefix + warning +
                 f"低频：{lf_status}\n柜内高频：{hf_status}\n柜门锁：在线")
        self._show_gate_config(gate)
        self.refresh_goods()
        if self.current_session_id:
            self.session_label.config(
                text="未结束会话 %s，请在关柜后点击「关柜复盘」" % self.current_session_id[:12])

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
        self.lf_card_uid = None
        self.card_uid.config(text="请将低频领用卡放在读卡区")
        self.card_info.config(text="")
        self.card_balance.config(text="")
        self.goods_tree.delete(*self.goods_tree.get_children())
        self.goods_index.clear()
        self.inventory_failure = None
        self.inventory_summary.config(text="连接节点后可刷新柜内盘点")
        self.refresh_gate()
        if self.current_session_id:
            message += "\n未结束会话 %s 已保留，可重新连接后复盘" % self.current_session_id[:12]
        self.log(message)

    def close(self):
        if self._io_busy:
            self._close_pending = True
            return
        self._worker.shutdown(wait=False)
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
            self.refresh_tag_items()
            self.refresh_sessions()
            self.refresh_bind_goods()

    def refresh_goods(self):
        """普通清单：标签已绑定、在柜、且与最近可信盘点位置一致。"""
        self.goods_tree.delete(*self.goods_tree.get_children())
        self.goods_index.clear()
        if not self.connected:
            self.inventory_summary.config(text="连接节点后可刷新柜内盘点")
            return
        try:
            items = self.service.available_tags()
            snapshot = self.service.last_snapshot()
        except Exception as exc:
            self.log("读取在柜耗材失败：%s" % exc)
            return
        for item in items:
            iid = self.goods_tree.insert("", "end", values=(
                item["goods"], money(item["price"]), item["slot"], item["uid"]))
            self.goods_index[iid] = item
        if snapshot is None:
            summary = "暂无可信盘点，请刷新柜内盘点"
        else:
            count = sum(state["state"] == "tag" for state in snapshot["slots"].values())
            summary = f"最近可信盘点 {snapshot['at']} · 读到 {count} 枚标签 · 可领用 {len(items)} 件"
        if self.inventory_failure is not None:
            summary = "本轮盘点未确认 · " + summary
        elif snapshot is not None and count and not items:
            summary += " · 请联系管理员核对标签台账"
        self.inventory_summary.config(text=summary)
        self.refresh_inventory_details()

    def refresh_inventory_details(self):
        if not self.auth.is_admin():
            return
        tree = self.inventory_details_tree
        tree.delete(*tree.get_children())
        try:
            if self.inventory_failure is None:
                snapshot = self.service.last_snapshot()
                slots = snapshot["slots"] if snapshot else {}
            else:
                slots = self.inventory_failure.get("last") or {}
            rows = self.service.inventory_details(slots)
        except Exception as exc:
            tree.insert("", "end", values=("—", "—", "—", str(exc)))
            return
        if self.inventory_failure is not None:
            tree.insert("", "end", values=("—", "—", "—", self.inventory_failure["detail"]))
        elif not rows:
            tree.insert("", "end", values=("—", "—", "—", "暂无盘点，请先刷新"))
        elif snapshot:
            for note in snapshot.get("notes", []):
                tree.insert("", "end", values=("—", "—", "重试记录", note))
        for row in rows:
            tree.insert("", "end", values=row)

    def refresh_bind_goods(self):
        goods = self.ledger.list_goods(only_enabled=False)
        values = ["%d  %s  %s" % (g["id"], g["name"], money(g["price"])) for g in goods]
        self.bind_goods["values"] = values
        if values and not self.bind_goods.get().strip():
            self.bind_goods.current(0)

    def refresh_tag_items(self):
        self.tag_tree.delete(*self.tag_tree.get_children())
        self.tag_index.clear()
        if not self.auth.is_admin():
            return
        try:
            rows = self.service.list_tag_items()
        except Exception as exc:
            self.log("读取柜内标签失败：%s" % exc)
            return
        goods = {g["id"]: g for g in self.ledger.list_goods(only_enabled=False)}
        status_labels = {"in_stock": "在柜", "borrowed": "已领用", "hold": "待核对"}
        for item in rows:
            product = goods.get(item["goods_id"])
            row = self.tag_tree.insert("", "end", values=(
                item["uid"], product["name"] if product else item["goods_id"],
                item["slot"], status_labels.get(item["status"], item["status"]),
                item["last_seen"]))
            self.tag_index[row] = item

    def refresh_sessions(self):
        self.session_tree.delete(*self.session_tree.get_children())
        self.session_index.clear()
        if not self.auth.is_admin():
            return
        try:
            rows = self.service.list_sessions(("opening", "awaiting_close", "review"))
        except Exception as exc:
            self.log("读取领用会话失败：%s" % exc)
            return
        status_labels = {"opening": "待开柜", "awaiting_close": "待关柜复盘",
                         "review": "待核对"}
        for row in rows:
            iid = self.session_tree.insert("", "end", values=(
                row["session_id"], row["card_uid"], row["tag_uid"], row["goods"],
                row["slot"], money(row["price"]),
                status_labels.get(row["status"], row["status"]),
                row["created_at"], row["note"]))
            self.session_index[iid] = row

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
                c["uid"], c["name"], c["staff"],
                "低频领用卡" if c["kind"] == "lf" else "历史高频卡",
                money(c["balance"]), "已启用" if c["enabled"] else "已停用"))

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
                AUDIT_STATUS_LABELS.get(r["status"], r["status"]), _display_detail(r["detail"])))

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
                _display_detail(r["detail"])))
            self.pending_index[iid] = r

    # ------------------------------------------------------------ 普通业务
    def _show_lf_account(self, info):
        if info["state"] == lf.STATE_NO_CARD:
            self.lf_card_uid = None
            self.card_uid.config(text="请将低频领用卡放在读卡区")
            self.card_info.config(text="当前无卡")
            self.card_balance.config(text="")
            return
        uid = info["uid"]
        self.lf_card_uid = uid
        self.card_uid.config(text="低频卡号 %s" % uid)
        card = info["card"]
        if card is None:
            self.card_info.config(text="此卡尚未登记，请联系管理员")
            self.card_balance.config(text="")
        else:
            self.card_info.config(
                text="持卡人 %s　学工号 %s　%s"
                     % (card["name"], card["staff"],
                        "已启用" if card["enabled"] else "已停用"))
            self.card_balance.config(
                text="账面余额 %s　可用余额 %s"
                     % (money(card["balance"]), money(info["available"])))

    def do_read_card(self):
        try:
            info = self.service.read_lf_account()
            self._show_lf_account(info)
            if info["state"] == lf.STATE_TAG:
                self.log("读卡成功 %s" % info["uid"])
            else:
                self.log("低频读卡：%s" % (info["detail"] or "本轮未读到卡"))
        except Exception as exc:
            self.lf_card_uid = None
            self.card_uid.config(text="请将低频领用卡放在读卡区")
            self.card_info.config(text="")
            self.card_balance.config(text="")
            self.log("读卡失败：%s" % _display_detail(exc))

    def do_refresh_balance(self):
        try:
            info = self.service.read_lf_account()
            if info["state"] == lf.STATE_TAG:
                self._show_lf_account(info)
        except Exception as exc:
            self.log("查询可用余额失败：%s" % _display_detail(exc))

    def do_refresh_inventory(self):
        try:
            result = self.service.refresh_inventory()
        except Exception as exc:
            self.inventory_failure = {"detail": str(exc)}
            self.log("柜内盘点失败：%s" % _display_detail(exc))
        else:
            self.inventory_failure = None if result["trusted"] else result
            if result["trusted"]:
                self.log("柜内盘点完成：%s" % result["snapshot"]["at"])
            else:
                self.log("柜内盘点不稳定：%s" % result["detail"])
        self.refresh_goods()

    @_guarded
    def do_borrow(self):
        sel = self.goods_tree.selection()
        if not sel:
            messagebox.showinfo("耗材领用", "请先在在柜清单中选择要领取的包装。")
            return
        item = self.goods_index.get(sel[0])
        if item is None:
            return
        if self.lf_card_uid is None:
            messagebox.showinfo("耗材领用", "请先点「读取领用卡」确认低频卡。")
            return
        if not messagebox.askyesno(
                "确认开柜", "卡号 %s\n领取 %s（柜格 %d，标签 %s）\n确认开柜？"
                % (self.lf_card_uid, item["goods"], item["slot"], item["uid"])):
            return
        try:
            r = self.service.start_borrow(item["uid"],
                                           expected_card_uid=self.lf_card_uid,
                                           slave=self.slave)
            self.current_session_id = r["session_id"]
            self.session_label.config(
                text="会话 %s：柜门已开锁，请取走 %s，关好柜门后点击「关柜复盘」"
                     % (r["session_id"][:12], item["goods"]))
            self.log("已开柜：%s。请取走标签 %s 对应的包装，关好柜门后点击「关柜复盘」。"
                     % (item["goods"], item["uid"]))
            self.do_refresh_balance()
        except Exception as exc:
            self.log("领用失败：%s" % _display_detail(exc))
            self.refresh_sessions()

    @_guarded
    def do_finish_borrow(self):
        session_id = self.current_session_id
        if not session_id:
            messagebox.showinfo("关柜复盘", "当前没有未结束的领用会话。")
            return
        try:
            r = self.service.finish_borrow(session_id, source="gui")
            status_labels = {"settled": "已结算", "cancelled": "已取消",
                             "review": "待核对"}
            label = status_labels.get(r["status"], r["status"])
            self.log("会话 %s 复盘：%s。%s"
                     % (session_id[:12], label, r["note"]))
            if r["status"] in ("settled", "cancelled"):
                self.current_session_id = None
                self.session_label.config(text="会话 %s %s" % (session_id[:12], label))
            else:
                self.session_label.config(
                    text="会话 %s 待核对，请管理员现场核查后处理" % session_id[:12])
            self.refresh_goods()
            self.refresh_ledger()
            self.do_refresh_balance()
            if self.auth.is_admin():
                self.refresh_sessions()
                self.refresh_tag_items()
        except Exception as exc:
            self.log("复盘失败：%s" % _display_detail(exc))
            self.refresh_sessions()

    # ------------------------------------------------------------ 管理业务
    def do_preview_issue(self):
        try:
            info = self.service.read_lf_account()
        except Exception as exc:
            self._action_failed("读取待发放卡失败", exc)
            return
        if info["state"] != lf.STATE_TAG:
            self.issue_uid = None
            self.issue_preview.config(text="未读到低频领用卡")
            self.log("读取待发放卡：未读到低频卡")
            return
        uid = info["uid"]
        self.issue_uid = uid
        self.issue_preview_at = time.monotonic()
        card = info["card"]
        state = "已登记" if card else "未登记"
        balance_text = "本地余额 %s" % money(card["balance"]) if card else "无本地余额"
        self.issue_preview.config(text="卡号 %s，%s，%s" % (uid, state, balance_text))
        self.log("已读取待发放的低频卡 %s" % uid)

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
            r = self.service.issue_lf_card(name, staff, cents,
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
            info = self.service.read_lf_account()
        except Exception as exc:
            self._action_failed("读卡失败", exc)
            return
        if info["state"] != lf.STATE_TAG:
            self.topup_uid = None
            self.topup_balance = None
            self.topup_preview_at = None
            self.topup_card.config(text="未读到低频领用卡")
            self.log("读取待充值卡：未读到低频卡")
            return
        uid = info["uid"]
        card = info["card"]
        if card is None:
            self.topup_uid = None
            self.topup_balance = None
            self.topup_preview_at = None
            self.topup_card.config(text="卡号 %s　未登记，暂不能充值" % uid)
            self.log("低频卡 %s 未登记" % uid)
            return
        balance = card["balance"]
        self.topup_uid = uid
        self.topup_balance = balance
        self.topup_preview_at = time.monotonic()
        text = "卡号 %s　%s　学工号 %s　%s　账面余额 %s" % (
            uid, card["name"], card["staff"],
            "已启用" if card["enabled"] else "已停用", money(balance))
        self.topup_card.config(text=text)
        self.log("已读取低频卡 %s，账面余额 %s" % (uid, money(balance)))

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
        expected = balance + cents
        if not messagebox.askyesno(
                "确认充值",
                "卡号 %s\n当前账面余额 %s\n充值 %s\n预计余额 %s"
                % (uid, money(balance), money(cents), money(expected))):
            return
        self.topup_uid = None
        self.topup_balance = None
        self.topup_preview_at = None
        self.topup_card.config(text="本次充值已提交，请重新读卡")
        try:
            r = self.service.recharge_lf(
                cents, expected_uid=uid, source="gui")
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

    def do_preview_bind(self):
        try:
            slot = int(self.bind_slot.get())
        except ValueError:
            messagebox.showwarning("柜格标签", "请选择柜格")
            return
        try:
            result = self.service.preview_slot(slot)
        except Exception as exc:
            self._action_failed("读取柜格标签失败", exc)
            return
        if result["state"] == "tag":
            self.bind_preview_uid = result["uid"]
            self.bind_preview.config(text="柜格 %d 读到标签 %s" % (slot, result["uid"]))
            self.log("柜格 %d 读到标签 %s" % (slot, result["uid"]))
        else:
            self.bind_preview_uid = None
            detail = "空" if result["state"] == "empty" else result.get("detail", "不确定")
            self.bind_preview.config(text="柜格 %d 未读到标签（%s）" % (slot, detail))
            self.log("柜格 %d 未读到标签：%s" % (slot, detail))

    @_guarded
    def do_bind(self):
        if self.bind_preview_uid is None:
            messagebox.showinfo("柜格标签入库", "请先点「读取柜格标签」确认实际 UID。")
            return
        text = self.bind_goods.get().strip()
        try:
            goods_id = int(text.split()[0])
            slot = int(self.bind_slot.get())
        except (ValueError, IndexError):
            messagebox.showwarning("柜格标签入库", "请选择耗材和柜格")
            return
        if not messagebox.askyesno(
                "确认标签入库",
                "柜格 %d\n标签 %s\n耗材 %s\n确认登记为在柜包装？"
                % (slot, self.bind_preview_uid, text)):
            return
        uid = self.bind_preview_uid
        self.bind_preview_uid = None
        self.bind_preview.config(text="尚未读取柜格标签")
        try:
            r = self.service.bind_tag(goods_id, slot, expected_uid=uid, source="gui")
            self.inventory_failure = None if r["trusted"] else r
            self.log("标签 %s 已入库到柜格 %d（%s）"
                     % (r["uid"], r["slot"], r["goods"]))
            if not r["trusted"]:
                self.log("入库后盘点暂不稳定：%s" % r["detail"])
            self.refresh_tag_items()
            self.refresh_goods()
            self.refresh_sessions()
            self.refresh_bind_goods()
            self.refresh_audit()
        except Exception as exc:
            self._action_failed("标签入库失败", exc)
            self.refresh_audit()

    @_guarded
    def do_delete_tag(self):
        selected = self.tag_tree.selection()
        item = self.tag_index.get(selected[0]) if selected else None
        if item is None:
            messagebox.showinfo("删除标签", "请先在台账中选中要删除的标签。")
            return
        uid = item["uid"]
        goods = self.tag_tree.set(selected[0], "goods")
        if item["status"] == "in_stock":
            effect = "删除后可重新绑定该柜格。请同步移走或更换原标签。"
        elif item["status"] == "borrowed":
            effect = "该包装已领用，删除后将无法通过原记录退回入库。"
        else:
            messagebox.showinfo("删除标签", "请先核对标签状态。")
            return
        if not messagebox.askyesno(
                "确认删除标签",
                f"确定删除柜格 {item['slot']} 的「{goods}」标签 {uid} 吗？\n\n"
                f"{effect}\n历史流水和账户余额不变。",
                icon="warning", default="no"):
            return
        try:
            operation_id = self.service.delete_tag(item, source="gui")
        except Exception as exc:
            self._action_failed("删除标签失败", exc)
            self.refresh_tag_items()
            return
        self.refresh_tag_items()
        self.refresh_goods()
        self.refresh_audit()
        self.log(f"已删除标签 {uid} 的绑定（操作 {operation_id[:8]}）")

    @_guarded
    def do_return_tag(self):
        selected = self.tag_tree.selection()
        item = self.tag_index.get(selected[0]) if selected else None
        if item is None or item["status"] != "borrowed":
            messagebox.showinfo("退回入库", "请在台账中选中一件已领用的包装。")
            return
        slot = self.return_slot.get()
        reason = self.return_reason.get().strip()
        if not slot or not reason:
            messagebox.showinfo("退回入库", "请选择退回柜格并填写原因。")
            return
        uid = item["uid"]
        if not messagebox.askyesno(
                "确认退回入库",
                f"请将原包装 {uid} 放入 {slot} 号柜格。\n"
                "确认后将重新盘点，只恢复库存，原领用记录和余额保留。"):
            return
        try:
            operation_id = self.service.return_tag(uid, int(slot), reason, source="gui")
        except Exception as exc:
            self._action_failed("退回入库失败", exc)
            return
        self.inventory_failure = None
        self.return_slot.set("")
        self.return_reason.delete(0, "end")
        self.refresh_tag_items()
        self.refresh_goods()
        self.refresh_audit()
        self.log(f"标签 {uid} 已退回 {slot} 号柜格（操作 {operation_id[:8]}）")

    def _selected_session(self):
        sel = self.session_tree.selection()
        if not sel:
            messagebox.showinfo("核对领用会话", "请先在待核对列表中选择一笔会话。")
            return None
        return self.session_index.get(sel[0])

    def _diff_text(self, diff):
        lines = []
        for row in diff["rows"]:
            before = row["before"] or {"state": "missing"}
            after = row["after"] or {"state": "missing"}
            def text(state):
                if state.get("state") == "tag":
                    return state.get("uid") or "标签"
                if state.get("state") == "empty":
                    return "空"
                return "未记录"
            lines.append("柜格 %s：开柜前 %s，关柜后 %s（%s）"
                         % (row["slot"], text(before), text(after), row["change"]))
        for issue in diff["issues"]:
            if issue["kind"] == "missing":
                lines.append("缺失：%s（原柜格 %s）" % (issue["uid"], issue["from"]))
            elif issue["kind"] == "moved":
                lines.append("错位：%s（柜格 %s → %s）"
                             % (issue["uid"], issue["from"], issue["to"]))
            else:
                lines.append("未登记标签：%s（柜格 %s）" % (issue["uid"], issue["to"]))
        return "\n".join(lines) if lines else "没有逐格差异"

    def do_session_diff(self):
        record = self._selected_session()
        if record is None:
            return
        try:
            diff = self.service.session_diff(record["session_id"])
            messagebox.showinfo("会话逐格差异", self._diff_text(diff))
        except Exception as exc:
            self._action_failed("读取会话差异失败", exc)

    @_guarded
    def do_session_reinventory(self):
        record = self._selected_session()
        if record is None:
            return
        try:
            r = self.service.finish_borrow(record["session_id"], source="gui")
            self.log("会话 %s 重新复盘：%s。%s"
                     % (record["session_id"][:12], r["status"], r["note"]))
            if r["status"] in ("settled", "cancelled"):
                if self.current_session_id == record["session_id"]:
                    self.current_session_id = None
            self.refresh_sessions()
            self.refresh_goods()
            self.refresh_tag_items()
            self.refresh_ledger()
            self.refresh_audit()
        except Exception as exc:
            self._action_failed("重新复盘失败", exc)
            self.refresh_sessions()

    @_guarded
    def do_review_session(self, decision):
        record = self._selected_session()
        if record is None:
            return
        action = "按原价结算一次" if decision == "settle" else "取消并释放占用"
        try:
            diff = self.service.session_diff(record["session_id"])
        except Exception as exc:
            self._action_failed("读取会话差异失败", exc)
            return
        adjustments = []
        issues = [issue for issue in diff["issues"]
                  if not (decision == "settle"
                          and issue["uid"] == record["tag_uid"])]
        if issues:
            prompt = ("以下差异需要先处理或登记：\n\n%s\n\n"
                      "归位并点「归位后重新复盘」可不登记；未登记标签需先取出后重新盘点。\n"
                      "否则输入 UID=missing 或 UID=柜格，多个用逗号分隔："
                      % self._diff_text(diff))
            text = simpledialog.askstring("登记库存差异", prompt, parent=self)
            if text is None:
                return
            try:
                adjustments = _parse_adjustments(text)
            except ValueError as exc:
                messagebox.showwarning("库存调整", str(exc))
                return
        note = simpledialog.askstring(
            "核对理由", "会话 %s\n%s\n请填写核对理由："
            % (record["session_id"][:12], action), parent=self)
        if note is None:
            return
        note = note.strip()
        if not note:
            messagebox.showwarning("核对理由", "核对理由不能为空")
            return
        try:
            r = self.service.reconcile_session(
                record["session_id"], decision == "settle", note, adjustments,
                source="gui")
            self.log("会话 %s 已核对为 %s" % (r["session_id"][:12], r["status"]))
            if self.current_session_id == record["session_id"]:
                self.current_session_id = None
            self.refresh_sessions()
            self.refresh_goods()
            self.refresh_tag_items()
            self.refresh_ledger()
            self.refresh_cards()
            self.refresh_audit()
            self.do_refresh_balance()
        except Exception as exc:
            self._action_failed("核对会话失败", exc)
            self.refresh_sessions()

    @_guarded
    def do_toggle_card(self, enabled):
        sel = self.card_tree.selection()
        if not sel:
            messagebox.showinfo("卡片状态", "先在卡台账里选中一张卡")
            return
        uid, name, staff, kind, balance, _state = self.card_tree.item(sel[0], "values")
        action = "启用" if enabled else "停用"
        if not enabled and kind == "低频领用卡":
            prompt = ("确认停用低频卡 %s（%s）？\n"
                      "停用后不能领用或充值，本地余额 %s 仍保留在台账，可重新启用。"
                      % (uid, name, balance))
        else:
            prompt = "确认%s卡 %s（%s）？" % (action, uid, name)
        if not messagebox.askyesno("确认%s" % action, prompt):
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
        uid, name, staff, kind, balance, _state = self.card_tree.item(selected[0], "values")
        if kind == "低频领用卡":
            prompt = ("注销低频卡 %s（%s）的本机登记？\n"
                      "有未结束领用会话时禁止注销；余额不为 0 时只能停用，"
                      "当前余额 %s。\n余额为 0 且无未结束会话时注销，"
                      "历史流水和管理员审计仍会保留。" % (uid, name, balance))
        else:
            prompt = ("删除历史高频卡 %s（%s）的本机登记？\n"
                      "本机登记将删除，历史流水和管理员审计仍会保留。" % (uid, name))
        if not messagebox.askyesno("确认删除卡登记", prompt, default=messagebox.NO):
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
                "该记录将从列表、汇总和导出中移除，账户余额不会变化。"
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
            self._show_gate_config(r)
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
        executed = messagebox.askyesnocancel(
            "核对手动开柜", "请现场确认耗材柜是否已解锁。\n是 = 已解锁，否 = 未解锁")
        if executed is None:
            return
        try:
            r = self.service.reconcile(record["operation_id"], executed=executed,
                                       source="gui")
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
    from unittest.mock import patch

    code_dir = os.path.dirname(HERE)
    if code_dir not in sys.path:
        sys.path.insert(0, code_dir)
    from simulator import nodes as sim
    from simulator.server import serve_nodes

    cases = []

    def check(name, cond, detail=""):
        cases.append((name, bool(cond), detail))

    T1 = bytes.fromhex("11111111")
    T2 = bytes.fromhex("22222222")
    LFC = bytes.fromhex("A1B2C3D4E5")
    LFC2 = bytes.fromhex("B1B2C3D4E5")
    hf = sim.HfNode()
    hf.place_on(1, T1)
    hf.place_on(2, T2)
    lf_node = sim.LfNode(LFC)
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
        with serve_nodes(hf, lock, lf_node) as (hf_addr, lock_addr, lf_addr):
            db_path = os.path.join(temp.name, "ledger.db")
            auth_path = os.path.join(temp.name, "admin_auth.json")
            seed = db.Ledger(db_path)
            seed.insert_lf_card(LFC.hex().upper(), "20240001", "张三", 2000)
            seed.close()
            auth_mod.initialize_credentials(auth_path, "admin", "test-password")

            cfg = {"mode": "wifi", "hf_addr": hf_addr, "lock_addr": lock_addr,
                   "lf_addr": lf_addr, "hf_channels": [1, 2],
                   "timeout": 2.0, "lf_timeout": 2.0}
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
            check("三路节点连接", app.connected)
            check("连接状态提示正常", app.link_status.cget("text") == "连接正常")
            check("启动为普通模式",
                  not app.admin_tabs_visible
                  and app.auth_button.cget("text") == "管理员登录")
            check("管理页初始隐藏", app.nb.tab(app.tab_admin, "state") == "hidden")
            check("普通模式隐藏柜内标签台账",
                  app.nb.tab(app.tab_tags, "state") == "hidden")

            # 模拟高频帧分两段返回，确认等待期间 Tk 仍然能处理事件。
            heartbeat = []
            hf.split_next = True
            app.after(40, lambda: heartbeat.append(
                app._io_busy and app.connection_button.instate(["disabled"])
                and app.diagnostics_refresh_button.instate(["disabled"])))
            app.do_refresh_inventory()
            check("慢速盘点期间界面响应且禁止重复操作",
                  heartbeat == [True] and not app._io_busy
                  and app.connection_button.instate(["!disabled"]))
            summary = app.inventory_summary.cget("text")
            check("未入库标签计入读到数量但不可领用",
                  "读到 2 枚标签" in summary and "可领用 0 件" in summary)
            check("普通模式隐藏逐柜格诊断",
                  app.nb.tab(app.tab_diagnostics, "state") == "hidden")

            app.do_read_card()
            check("普通模式读取低频卡",
                  app.lf_card_uid == LFC.hex().upper()
                  and "卡号" in app.card_uid.cget("text"))

            before = app.ledger.get_card(LFC.hex().upper())["balance"]
            try:
                app.service.recharge_lf(100, expected_uid=LFC.hex().upper())
                check("普通模式充值被拒", False, "未抛异常")
            except svc.ServiceError:
                check("普通模式充值被拒",
                      app.ledger.get_card(LFC.hex().upper())["balance"] == before)
            try:
                app.service.issue_lf_card("李四", "20240202", 0)
                check("普通模式发卡被拒", False, "未抛异常")
            except svc.ServiceError:
                check("普通模式发卡被拒", app.ledger.get_card(LFC2.hex().upper()) is None)
            try:
                app.service.bind_tag(1, 1)
                check("普通模式标签入库被拒", False, "未抛异常")
            except svc.ServiceError:
                check("普通模式标签入库被拒", app.ledger.list_tag_items() == [])

            app.service.login("admin", "test-password")
            app._apply_session(True)
            settle()
            check("管理员登录后开放页签",
                  app.admin_tabs_visible
                  and app.nb.tab(app.tab_admin, "state") == "normal")
            app.nb.select(app.tab_diagnostics)
            check("管理员可进入独立的柜格诊断页签",
                  app.nb.tab(app.tab_diagnostics, "text") == "柜格诊断"
                  and app.inventory_details_tree.master.master == app.tab_diagnostics
                  and app.nb.select() == str(app.tab_diagnostics))
            check("管理员能查看未入库标签",
                  any("标签未入库" in app.inventory_details_tree.item(row, "values")
                      for row in app.inventory_details_tree.get_children()))
            app.bind_goods.set(app.bind_goods["values"][0])
            app.bind_slot.set("1")
            app.do_preview_bind()
            app.do_bind()
            settle()
            app.bind_goods.set(app.bind_goods["values"][1])
            app.bind_slot.set("2")
            app.do_preview_bind()
            app.do_bind()
            settle()
            tags = {item["uid"]: item for item in app.ledger.list_tag_items()}
            check("管理员绑定两个柜格",
                  tags.get(T1.hex().upper(), {}).get("slot") == 1
                  and tags.get(T2.hex().upper(), {}).get("slot") == 2)
            check("普通清单按位置显示两包", len(app.service.available_tags()) == 2)
            app.nb.select(app.tab_tags)
            check("柜内标签台账是独立页签并显示入库标签",
                  app.nb.tab(app.tab_tags, "text") == "柜内标签台账"
                  and app.nb.index(app.tab_tags) == app.nb.index(app.tab_admin) + 1
                  and app.tag_tree.master.master == app.tab_tags
                  and len(app.tag_tree.get_children()) == 2)

            row = next(row for row, item in app.tag_index.items() if item["slot"] == 1)
            app.tag_tree.selection_set(row)
            with patch.object(messagebox, "askyesno", return_value=False):
                app.do_delete_tag()
            settle()
            check("取消删除保留标签", len(app.ledger.list_tag_items()) == 2)
            app.do_delete_tag()
            settle()
            check("删除仅解除选中绑定并刷新可领用清单",
                  app.ledger.get_tag_item(T1.hex().upper()) is None
                  and len(app.tag_index) == len(app.goods_index) == 1)
            app.service.bind_tag(1, 1)
            app.refresh_goods()
            check("释放的柜格可以重新入库", len(app.goods_index) == 2)

            app.nb.select(app.tab_diagnostics)
            app.service.logout(source="gui")
            app._apply_session(False)
            settle()
            check("退出后管理页隐藏",
                  not app.admin_tabs_visible
                  and app.nb.tab(app.tab_cards, "state") == "hidden")
            check("退出时隐藏并清空台账和诊断并返回领用页",
                  app.nb.tab(app.tab_tags, "state") == "hidden"
                  and app.nb.tab(app.tab_diagnostics, "state") == "hidden"
                  and not app.inventory_details_tree.get_children()
                  and not app.tag_tree.get_children()
                  and app.nb.select() == str(app.tab_borrow))

            app.do_read_card()
            app.refresh_goods()
            first = app.goods_tree.get_children()[0]
            app.goods_tree.selection_set(first)
            opens = len(lock.open_events)
            with patch.object(app.service.t, "xfer_lock", wraps=app.service.t.xfer_lock) as io:
                app.do_borrow()
                check("领用开锁后不立即查询门禁", io.call_count == 1)
                app.service.lock_ready_at = time.monotonic() + 10
                result = app.service.health_check(app.slave)
                check("开锁中跳过门禁检查", result.get("lock_busy") and io.call_count == 1)
            settle()
            session_id = app.current_session_id
            check("开柜只发一次指令",
                  session_id is not None and len(lock.open_events) == opens + 1)
            hf.remove_from(1)
            with patch.object(app.service.t, "xfer_lock", wraps=app.service.t.xfer_lock) as io:
                app.do_finish_borrow()
                check("关柜复盘不访问门禁", io.call_count == 0)
            app.service.lock_ready_at = 0
            settle()
            card = app.ledger.get_card(LFC.hex().upper())
            borrows = [row for row in app.ledger.list_ledger(1000)
                       if row["kind"] == "borrow" and row["session_id"] == session_id]
            check("关柜复盘结算", card["balance"] == 1700 and len(borrows) == 1)
            check("目标标签标记已领用",
                  app.ledger.get_tag_item(T1.hex().upper())["status"] == "borrowed")
            app.do_finish_borrow()
            settle()
            check("重复复盘不重复扣费",
                  app.ledger.get_card(LFC.hex().upper())["balance"] == 1700
                  and len([row for row in app.ledger.list_ledger(1000)
                           if row["session_id"] == session_id]) == 1)

            app.do_read_card()
            app.refresh_goods()
            if app.goods_tree.get_children():
                app.goods_tree.selection_set(app.goods_tree.get_children()[0])
                app.do_borrow()
                settle()
                app.do_finish_borrow()
                settle()
            check("不取物不扣费",
                  app.ledger.get_card(LFC.hex().upper())["balance"] == 1700)

            def check_return_denied(name, slot, expected):
                try:
                    app.service.return_tag(T1.hex(), slot, "测试退回")
                except svc.ServiceError as exc:
                    check(name, expected in str(exc), str(exc))
                else:
                    check(name, False, "退回未被拒绝")

            check_return_denied("普通模式无法退回包装", 1, "管理员")
            app.service.login("admin", "test-password")
            app._apply_session(True)
            settle()
            hf.remove_from(2)
            hf.place_on(1, T1)
            app.nb.select(app.tab_diagnostics)
            app.diagnostics_refresh_button.invoke()
            summary = app.inventory_summary.cget("text")
            detail_table = app.inventory_details_tree
            check("读到已领用标签时清单为空且诊断说明原因",
                  "读到 1 枚标签" in summary and "可领用 0 件" in summary
                  and ("1", "11111111", "已领用", "台账为已领用")
                  in [detail_table.item(row, "values") for row in detail_table.get_children()])
            hf.move_tag(T2, 1)
            app.do_refresh_inventory()
            check("诊断区说明标签位置不符",
                  any("位置不符" in row for row in
                      (detail_table.set(iid, "detail") for iid in detail_table.get_children())))
            hf.request_fault = 29
            app.do_refresh_inventory()
            check("盘点不稳定时标记上次可信结果并显示读卡异常",
                  "本轮盘点未确认" in app.inventory_summary.cget("text")
                  and any("读卡结果不确定" in detail_table.set(row, "detail")
                          for row in detail_table.get_children()))
            hf.request_fault = None
            hf.move_tag(T2, 2)
            app.do_refresh_inventory()
            check("盘点恢复时清除失败提示",
                  "本轮盘点未确认" not in app.inventory_summary.cget("text"))

            check_return_denied("目标柜格读到不同标签时拒绝退回", 2, "22222222")
            hf.move_tag(T1, 2)
            check_return_denied("台账已有在柜标签的柜格拒绝退回", 2, "已绑定")
            hf.move_tag(T1, 1)
            hf.place_on(2, T2)
            hf.request_fault = 29
            check_return_denied("读卡不稳定时拒绝退回", 1, "盘点不稳定")
            hf.request_fault = None

            with patch.object(app.ledger, "_insert_audit", side_effect=OSError("audit failed")):
                try:
                    app.service.return_tag(T1.hex(), 1, "测试事务回滚")
                except OSError:
                    check("写入审计失败时回滚库存状态",
                          app.ledger.get_tag_item(T1.hex().upper())["status"] == "borrowed")
                else:
                    check("写入审计失败时回滚库存状态", False, "未触发回滚")

            app.nb.select(app.tab_tags)
            tag_row = next(row for row, item in app.tag_index.items()
                           if item["uid"] == T1.hex().upper())
            app.tag_tree.selection_set(tag_row)
            app.return_slot.set("1")
            app.return_reason.insert(0, "原包装完好")
            app.do_return_tag()
            settle()
            restored = app.ledger.get_tag_item(T1.hex().upper())
            check("台账界面完成退回后立即恢复可领用",
                  restored["status"] == "in_stock" and restored["slot"] == 1
                  and any(item["uid"] == T1.hex().upper() for item in app.goods_index.values()))
            audit = [row for row in app.ledger.list_audit()
                     if row["action"] == "return_tag" and row["status"] == "success"]
            check("退回记录审计并保留原扣款和流水",
                  len(audit) == 1 and audit[0]["actor"] == "admin"
                  and "原包装完好" in audit[0]["detail"]
                  and app.ledger.get_card(LFC.hex().upper())["balance"] == 1700
                  and [row for row in app.ledger.list_ledger(1000)
                       if row["kind"] == "borrow" and row["session_id"] == session_id] == borrows)
            check_return_denied("不能重复退回在柜包装", 1, "只有已领用")

            app.do_preview_topup()
            app.topup_amount.delete(0, "end")
            app.topup_amount.insert(0, "5")
            app.do_topup()
            settle()
            check("管理员低频卡充值",
                  app.ledger.get_card(LFC.hex().upper())["balance"] == 2200)

            lf_node.set_uid(LFC2)
            app.do_preview_issue()
            app.issue_name.delete(0, "end")
            app.issue_name.insert(0, "李四")
            app.issue_staff.delete(0, "end")
            app.issue_staff.insert(0, "20240202")
            app.issue_balance.delete(0, "end")
            app.issue_balance.insert(0, "20")
            app.do_issue()
            settle()
            issued = app.ledger.get_card(LFC2.hex().upper())
            check("管理员发低频卡",
                  issued is not None and issued["kind"] == "lf"
                  and issued["balance"] == 2000)
            app.do_preview_issue()
            app.do_issue()
            settle()
            check("重复发卡被拒",
                  app.ledger.get_card(LFC2.hex().upper())["balance"] == 2000)
            lf_node.set_uid(LFC)

            app._health_tick()
            settle()
            check("定时探测保持正常",
                  app.link_status.cget("text") == "连接正常")
            actual_health = app.service.health_check
            app.service.health_check = lambda slave=SLAVE: {
                "hf": False, "lf": True, "lock": True, "busy": False,
                "hf_detail": "模拟超时", "lf_detail": "", "lock_detail": ""}
            app._health_tick()
            settle()
            check("定时探测提示高频异常",
                  "高频节点无响应" in app.link_status.cget("text"))
            app.service.health_check = actual_health
            app._health_tick()
            settle()
            check("恢复后连接正常", app.link_status.cget("text") == "连接正常")

            audit = app.ledger.list_audit()
            actions = {row["action"] for row in audit}
            check("审计含登录、入库、发卡和充值",
                  {"login", "bind_tag", "issue_lf", "topup_lf"} <= actions)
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
        line = "%-28s %s" % (name, "PASS" if ok else "FAIL")
        if detail and not ok:
            line += "   " + str(detail)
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
