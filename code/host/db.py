# -*- coding: utf-8 -*-
"""
本地库：卡台账、商品目录、流水

为什么放在上位机
  板上两块单片机都没有文件系统与网络栈，SST89E554RC 只有 32 KB 程序区，
  STC12C5A16S2 的 EEPROM 512 字节一扇区，装不下目录与流水。
  卡上只存余额与身份，其余全部落在 PC 的 sqlite 里。

表结构
  cards   卡台账，以 UID 为键，记录持卡人、权限、是否启用
  goods   商品目录，单价以分计
  ledger  流水，每次操作一行，含结果码与失败原因
  meta    键值对，存初始化标记与上次同步时间
"""

import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (
    uid         TEXT PRIMARY KEY,
    staff       TEXT NOT NULL DEFAULT '',
    name        TEXT NOT NULL DEFAULT '',
    permission  INTEGER NOT NULL DEFAULT 1,
    enabled     INTEGER NOT NULL DEFAULT 1,
    updated     TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS goods (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    price       INTEGER NOT NULL,
    enabled     INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS ledger (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    uid         TEXT NOT NULL DEFAULT '',
    kind        TEXT NOT NULL,
    amount      INTEGER NOT NULL DEFAULT 0,
    balance     INTEGER NOT NULL DEFAULT 0,
    result      INTEGER NOT NULL DEFAULT 0,
    note        TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS meta (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL DEFAULT ''
);
"""

DEFAULT_GOODS = [
    ("电阻包 100 只", 300),
    ("杜邦线 40 根", 500),
    ("面包板", 1200),
    ("焊锡丝 1 米", 200),
]


def yuan_to_cents(text):
    """把界面或命令行输入的元金额转成分。字符串与数字都接受。"""
    yuan = float(str(text).strip())
    cents = int(round(yuan * 100))
    if cents < 0:
        raise ValueError("金额不能为负")
    return cents


def money(cents):
    """把以分存储的金额格式化为两位小数的元金额。"""
    cents = int(cents)
    yuan, remainder = divmod(abs(cents), 100)
    sign = "-" if cents < 0 else ""
    return f"{sign}{yuan}.{remainder:02d} 元"


class Ledger:
    def __init__(self, path):
        self.path = path
        d = os.path.dirname(path)
        if d and not os.path.isdir(d):
            os.makedirs(d)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()
        self._seed()

    def _seed(self):
        n = self.db.execute("SELECT COUNT(*) FROM goods").fetchone()[0]
        if n == 0:
            self.db.executemany("INSERT INTO goods(name, price) VALUES(?, ?)", DEFAULT_GOODS)
            self.db.commit()

    def upsert_card(self, uid, staff, name, permission, enabled=1):
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        self.db.execute(
            "INSERT INTO cards(uid, staff, name, permission, enabled, updated) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(uid) DO UPDATE SET staff=excluded.staff, name=excluded.name, "
            "permission=excluded.permission, enabled=excluded.enabled, updated=excluded.updated",
            (uid, staff, name, permission, enabled, now),
        )
        self.db.commit()

    def get_card(self, uid):
        row = self.db.execute("SELECT * FROM cards WHERE uid=?", (uid,)).fetchone()
        return dict(row) if row else None

    def list_cards(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM cards ORDER BY uid")]

    def list_goods(self, only_enabled=True):
        sql = "SELECT * FROM goods"
        if only_enabled:
            sql += " WHERE enabled=1"
        sql += " ORDER BY id"
        return [dict(r) for r in self.db.execute(sql)]

    def add_ledger(self, uid, kind, amount, balance, result, note=""):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        self.db.execute(
            "INSERT INTO ledger(ts, uid, kind, amount, balance, result, note) VALUES(?,?,?,?,?,?,?)",
            (ts, uid, kind, amount, balance, result, note),
        )
        self.db.commit()
        return ts

    def list_ledger(self, limit=200):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM ledger ORDER BY id DESC LIMIT ?", (limit,))]

    def export_csv(self, path):
        rows = self.list_ledger(limit=100000)
        head = ["时间", "卡号", "类型", "金额（分）", "余额（分）", "结果码", "备注"]
        lines = [",".join(head)]
        for r in reversed(rows):
            lines.append(",".join([
                r["ts"], r["uid"], r["kind"], str(r["amount"]),
                str(r["balance"]), str(r["result"]), r["note"],
            ]))
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            f.write("\r\n".join(lines))
        return len(rows)

    def summary(self):
        total = self.db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0]
        good = self.db.execute("SELECT COUNT(*) FROM ledger WHERE result=0").fetchone()[0]
        spent = self.db.execute(
            "SELECT COALESCE(SUM(amount),0) FROM ledger WHERE kind='borrow' AND result=0").fetchone()[0]
        return {"total": total, "ok": good, "fail": total - good, "spent": spent}

    def close(self):
        self.db.close()
