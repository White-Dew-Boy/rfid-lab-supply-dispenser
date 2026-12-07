"""本机模拟节点的配置和启动窗口。"""

import tkinter as tk
from tkinter import ttk

from simulator.server import simulate_nodes


CARD_STATES = {
    "wallet": "已初始化（20.00 元）",
    "blank": "钱包未初始化",
    "absent": "天线上无卡",
}


class SimulatorApp(tk.Tk):
    def __init__(self, uid, card_state, hf_port, lock_port):
        super().__init__()
        self.title("RFID 模拟节点")
        self.minsize(460, 0)
        self.resizable(True, False)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.session = None

        self.uid = tk.StringVar(value=uid)
        self.card_state = tk.StringVar(value=CARD_STATES[card_state])
        self.hf_port = tk.StringVar(value=hf_port)
        self.lock_port = tk.StringVar(value=lock_port)
        self.hf_address = tk.StringVar(value="—")
        self.lock_address = tk.StringVar(value="—")
        self.status = tk.StringVar(value="模拟节点未启动")

        page = ttk.Frame(self, padding=16)
        page.pack(fill="both", expand=True)
        settings = ttk.LabelFrame(page, text="模拟配置", padding=12)
        settings.pack(fill="x")
        settings.columnconfigure(1, weight=1)

        self.card_choice = ttk.Combobox(
            settings, textvariable=self.card_state, values=tuple(CARD_STATES.values()),
            state="readonly",
        )
        fields = (
            ("卡号（8 位十六进制）", ttk.Entry(settings, textvariable=self.uid)),
            ("卡片状态", self.card_choice),
            ("高频端口", ttk.Entry(settings, textvariable=self.hf_port)),
            ("门禁端口", ttk.Entry(settings, textvariable=self.lock_port)),
        )
        self.inputs = [widget for _, widget in fields]
        for row, (label, widget) in enumerate(fields):
            self.add_field(settings, row, label, widget)

        endpoints = ttk.LabelFrame(page, text="上位机连接地址", padding=12)
        endpoints.pack(fill="x", pady=(12, 0))
        endpoints.columnconfigure(1, weight=1)
        for row, (label, value) in enumerate(
            (("高频节点", self.hf_address), ("门禁节点", self.lock_address))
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
        ttk.Label(page, textvariable=self.status, wraplength=420).pack(fill="x", pady=(8, 0))

    @staticmethod
    def add_field(parent, row, label, widget):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=4)
        widget.grid(row=row, column=1, sticky="ew", pady=4)

    def set_running(self, running):
        for widget in self.inputs:
            widget.state(["disabled" if running else "!disabled"])
        self.start_button.state(["disabled" if running else "!disabled"])
        self.stop_button.state(["!disabled" if running else "disabled"])

    def start(self):
        if self.session is not None:
            return
        card_state = next(key for key, label in CARD_STATES.items() if label == self.card_state.get())
        try:
            session = simulate_nodes(
                self.uid.get().strip(), card_state, self.hf_port.get(), self.lock_port.get()
            )
            hf_addr, lock_addr = session.__enter__()
        except (OSError, ValueError) as exc:
            self.status.set(f"启动失败 · {exc}")
            return

        self.session = session
        self.hf_address.set("%s:%d" % hf_addr)
        self.lock_address.set("%s:%d" % lock_addr)
        self.status.set("正在监听。可在上位机选择 WiFi 并连接以上地址。")
        self.set_running(True)

    def stop(self):
        if self.session is None:
            return
        session, self.session = self.session, None
        session.__exit__(None, None, None)
        self.set_running(False)
        self.hf_address.set("—")
        self.lock_address.set("—")
        self.status.set("模拟节点已停止")

    def close(self):
        self.stop()
        self.destroy()
