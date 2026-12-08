"""本机模拟节点的配置和启动窗口。"""

import tkinter as tk
from tkinter import ttk

from simulator.nodes import HfNode, LfNode, LockNode
from simulator.server import serve_nodes


LF_STATES = {
    "tag": "有卡",
    "absent": "无卡",
    "empty": "空应答",
    "uncertain": "截短帧",
    "drop": "不应答",
}


class SimulatorApp(tk.Tk):
    def __init__(self, hf_port, lock_port, lf_port=4103,
                 lf_uid="A1B2C3D4E5", lf_state="tag", slot1="", slot2=""):
        super().__init__()
        self.title("RFID 模拟节点")
        self.minsize(520, 0)
        self.resizable(True, False)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.session = None
        self.hf = None
        self.lf = None

        self.hf_port = tk.StringVar(value=str(hf_port))
        self.lock_port = tk.StringVar(value=str(lock_port))
        self.lf_port = tk.StringVar(value=str(lf_port))
        self.lf_uid = tk.StringVar(value=lf_uid)
        self.lf_state = tk.StringVar(value=LF_STATES[lf_state])
        self.slot1 = tk.StringVar(value=slot1)
        self.slot2 = tk.StringVar(value=slot2)
        self.hf_address = tk.StringVar(value="—")
        self.lock_address = tk.StringVar(value="—")
        self.lf_address = tk.StringVar(value="—")
        self.status = tk.StringVar(value="模拟节点未启动")

        page = ttk.Frame(self, padding=16)
        page.pack(fill="both", expand=True)
        settings = ttk.LabelFrame(page, text="模拟配置", padding=12)
        settings.pack(fill="x")
        settings.columnconfigure(1, weight=1)

        self.lf_choice = ttk.Combobox(
            settings, textvariable=self.lf_state, values=tuple(LF_STATES.values()),
            state="readonly",
        )
        self.lf_choice.bind("<<ComboboxSelected>>", self.change_lf_state)
        fields = (
            ("低频卡号（10 位十六进制）", ttk.Entry(settings, textvariable=self.lf_uid)),
            ("低频应答状态", self.lf_choice),
            ("高频端口", ttk.Entry(settings, textvariable=self.hf_port)),
            ("低频端口", ttk.Entry(settings, textvariable=self.lf_port)),
            ("门禁端口", ttk.Entry(settings, textvariable=self.lock_port)),
        )
        self.inputs = [widget for _, widget in fields if widget is not self.lf_choice]
        for row, (label, widget) in enumerate(fields):
            self.add_field(settings, row, label, widget)

        tags = ttk.LabelFrame(page, text="柜格标签（启动后也可随时放入或取出）", padding=12)
        tags.pack(fill="x", pady=(12, 0))
        tags.columnconfigure(1, weight=1)
        ttk.Label(tags, text="1 号柜格标签").grid(row=0, column=0, sticky="w", padx=(0, 12), pady=4)
        ttk.Entry(tags, textvariable=self.slot1).grid(row=0, column=1, sticky="ew", pady=4)
        self.slot1_in = ttk.Button(tags, text="放入", command=lambda: self.place(1))
        self.slot1_in.grid(row=0, column=2, padx=(8, 0))
        self.slot1_out = ttk.Button(tags, text="取出", command=lambda: self.remove(1))
        self.slot1_out.grid(row=0, column=3, padx=(4, 0))
        ttk.Label(tags, text="2 号柜格标签").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=4)
        ttk.Entry(tags, textvariable=self.slot2).grid(row=1, column=1, sticky="ew", pady=4)
        self.slot2_in = ttk.Button(tags, text="放入", command=lambda: self.place(2))
        self.slot2_in.grid(row=1, column=2, padx=(8, 0))
        self.slot2_out = ttk.Button(tags, text="取出", command=lambda: self.remove(2))
        self.slot2_out.grid(row=1, column=3, padx=(4, 0))
        endpoints = ttk.LabelFrame(page, text="上位机连接地址", padding=12)
        endpoints.pack(fill="x", pady=(12, 0))
        endpoints.columnconfigure(1, weight=1)
        for row, (label, value) in enumerate(
            (("低频节点", self.lf_address), ("高频节点", self.hf_address),
             ("门禁节点", self.lock_address))
        ):
            self.add_field(
                endpoints, row, label, ttk.Entry(endpoints, textvariable=value, state="readonly")
            )

        actions = ttk.Frame(page)
        actions.pack(fill="x", pady=(12, 0))
        self.start_button = ttk.Button(actions, text="启动模拟", command=self.start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(actions, text="停止模拟", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=(8, 0))
        ttk.Label(page, textvariable=self.status, wraplength=480).pack(fill="x", pady=(8, 0))
        self.set_running(False)

    @staticmethod
    def add_field(parent, row, label, widget):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=4)
        widget.grid(row=row, column=1, sticky="ew", pady=4)

    def set_running(self, running):
        for widget in self.inputs:
            widget.state(["disabled" if running else "!disabled"])
        for widget in (self.slot1_in, self.slot2_in, self.slot1_out, self.slot2_out):
            widget.state(["!disabled" if running else "disabled"])
        self.start_button.state(["disabled" if running else "!disabled"])
        self.stop_button.state(["!disabled" if running else "disabled"])

    @staticmethod
    def _uid(text, length):
        raw = (text or "").strip().upper()
        if not raw or any(c not in "0123456789ABCDEF" for c in raw) or len(raw) != length:
            raise ValueError("标签 UID 须为 %d 位十六进制" % length)
        return bytes.fromhex(raw)

    def place(self, channel):
        try:
            uid = self._uid(self.slot1.get() if channel == 1 else self.slot2.get(), 8)
        except ValueError as exc:
            self.status.set(str(exc))
            return
        if self.hf is not None:
            self.hf.place_on(channel, uid)
        self.status.set("柜格 %d 已放入标签 %s" % (channel, uid.hex().upper()))

    def remove(self, channel):
        (self.slot1 if channel == 1 else self.slot2).set("")
        if self.hf is not None:
            self.hf.remove_from(channel)
        self.status.set("柜格 %d 的标签已取出" % channel)

    def _lf_mode(self):
        return next(mode for mode, label in LF_STATES.items() if label == self.lf_state.get())

    def change_lf_state(self, _event):
        if self.lf is not None:
            self.lf.set_mode(self._lf_mode())
            self.status.set(f"低频应答状态已切换为「{self.lf_state.get()}」")

    def _lf_uid(self):
        try:
            return self._uid(self.lf_uid.get(), 10)
        except ValueError:
            return bytes.fromhex("A1B2C3D4E5")

    def start(self):
        if self.session is not None:
            return
        try:
            hf = HfNode()
            lf = LfNode(self._lf_uid(), mode=self._lf_mode())
            session = serve_nodes(
                hf, LockNode(slave=0x0C), lf,
                int(self.hf_port.get()), int(self.lock_port.get()), int(self.lf_port.get()),
            )
            hf_addr, lock_addr, lf_addr = session.__enter__()
        except (OSError, ValueError) as exc:
            self.status.set(f"启动失败 · {exc}")
            return

        self.hf, self.lf = hf, lf
        for channel, text in ((1, self.slot1.get()), (2, self.slot2.get())):
            if (text or "").strip():
                try:
                    hf.place_on(channel, self._uid(text, 8))
                except ValueError:
                    pass
        self.session = session
        self.hf_address.set("%s:%d" % hf_addr)
        self.lock_address.set("%s:%d" % lock_addr)
        self.lf_address.set("%s:%d" % lf_addr)
        self.status.set("正在监听。可在上位机选择 WiFi 并连接以上地址。")
        self.set_running(True)

    def stop(self):
        if self.session is None:
            return
        session, self.session = self.session, None
        self.hf = self.lf = None
        session.__exit__(None, None, None)
        self.set_running(False)
        self.hf_address.set("—")
        self.lock_address.set("—")
        self.lf_address.set("—")
        self.status.set("模拟节点已停止")

    def close(self):
        self.stop()
        self.destroy()
