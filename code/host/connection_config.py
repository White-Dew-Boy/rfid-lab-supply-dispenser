"""保存上位机最近一次成功的连接配置。"""

import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile


APP_DIR = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
CONFIG_PATH = APP_DIR / "config.ini"
DATA_DIR = APP_DIR / "data"
AUTH_PATH = DATA_DIR / "admin_auth.json"


def save_connection(path, mode, hf, lock, lf=None):
    path = Path(path)
    updates = {"net": {"mode": mode}}
    if mode == "wifi":
        updates["net"].update(hf_host=hf, lock_host=lock)
        if lf:
            updates["net"]["lf_host"] = lf
    else:
        updates["port"] = {"hf": hf, "lock": lock}
        if lf:
            updates["port"]["lf"] = lf

    try:
        with path.open(encoding="utf-8", newline="") as config:
            original = config.read()
    except FileNotFoundError:
        original = ""

    # 仅更新连接相关字段，保留已有注释和其他设置。
    output = []
    pending = {}
    for line in original.splitlines():
        section = re.match(r"\s*\[([^\]]+)\]", line)
        if section:
            output.extend(f"{key} = {value}" for key, value in pending.items())
            pending = updates.pop(section[1], {})
        option = re.match(r"(\s*([\w]+)\s*[:=]\s*)", line) if pending else None
        if option and option[2].lower() in pending:
            line = option[1] + pending.pop(option[2].lower())
        output.append(line)
    output.extend(f"{key} = {value}" for key, value in pending.items())
    for section, options in updates.items():
        if output and output[-1]:
            output.append("")
        output.append(f"[{section}]")
        output.extend(f"{key} = {value}" for key, value in options.items())

    newline = "\r\n" if "\r\n" in original else "\n"
    updated = newline.join(output) + newline
    if updated == original:
        return

    temp_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False
        ) as temp:
            temp_path = Path(temp.name)
            temp.write(updated)
        temp_path.replace(path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
