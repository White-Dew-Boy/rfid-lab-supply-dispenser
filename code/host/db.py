# -*- coding: utf-8 -*-
"""
本地库：卡台账、商品目录、流水、管理审计

为什么放在上位机
  板上两块单片机都没有文件系统与网络栈，SST89E554RC 只有 32 KB 程序区，
  STC12C5A16S2 的 EEPROM 512 字节一扇区，装不下目录与流水。
  卡上只存余额与身份，其余全部落在 PC 的 sqlite 里。

表结构
  cards        卡台账，以 UID 为键，记录持卡人、权限、是否启用
  goods        商品目录，单价以分计
  ledger       流水，每次操作一行，含结果码与失败原因
  meta         键值对，存初始化标记与上次同步时间
  admin_audit  管理操作审计，记录操作编号、操作者、目标、余额与结果

迁移
  用 PRAGMA user_version 记录版本。打开旧库时先备份 ledger.db，
  再在同一事务中新增审计表和流水关联、删除标记字段。
  旧表、旧流水和旧卡台账保持不变。
"""

import csv
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import os
import shutil
import sqlite3
import time
import uuid

SCHEMA_VERSION = 3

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


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def yuan_to_cents(text):
    """把界面或命令行输入的元金额转成分，最多两位小数。"""
    raw = str(text).strip()
    if not raw:
        raise ValueError("金额不能为空")
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ValueError("金额不是数字") from None
    if not value.is_finite():
        raise ValueError("金额不是有限数字")
    if value.as_tuple().exponent < -2:
        raise ValueError("金额最多两位小数")
    if value < 0:
        raise ValueError("金额不能为负")
    return int((value * 100).to_integral_value(rounding=ROUND_HALF_UP))


def money(cents):
    """把以分存储的金额格式化为两位小数的元金额。"""
    cents = int(cents)
    yuan, remainder = divmod(abs(cents), 100)
    sign = "-" if cents < 0 else ""
    return f"{sign}{yuan}.{remainder:02d} 元"


class Ledger:
    def __init__(self, path):
        self.path = path
        if path != ":memory:":
            directory = os.path.dirname(path)
            if directory and not os.path.isdir(directory):
                os.makedirs(directory)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()
        self._migrate()
        self._seed()

    # ------------------------------------------------------------ 迁移
    def _migrate(self):
        self.migration_error = None
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version >= SCHEMA_VERSION:
            return
        if self.path != ":memory:" and os.path.isfile(self.path) and os.path.getsize(self.path):
            self._backup()
        try:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS admin_audit ("
                "operation_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, "
                "finished_at TEXT, actor TEXT NOT NULL DEFAULT '', "
                "source TEXT NOT NULL DEFAULT '', action TEXT NOT NULL, "
                "target_uid TEXT NOT NULL DEFAULT '', "
                "target_device TEXT NOT NULL DEFAULT '', "
                "amount_cents INTEGER, balance_before INTEGER, balance_after INTEGER, "
                "status TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', ledger_id INTEGER)")
            self.db.execute(
                "CREATE INDEX IF NOT EXISTS idx_admin_audit_status "
                "ON admin_audit(status)")
            self.db.execute(
                "CREATE INDEX IF NOT EXISTS idx_admin_audit_target "
                "ON admin_audit(target_uid)")
            columns = [row[1] for row in self.db.execute("PRAGMA table_info(ledger)")]
            if "operation_id" not in columns:
                self.db.execute("ALTER TABLE ledger ADD COLUMN operation_id TEXT")
            if "deleted_at" not in columns:
                self.db.execute("ALTER TABLE ledger ADD COLUMN deleted_at TEXT")
            self.db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_ledger_operation "
                "ON ledger(operation_id) WHERE operation_id IS NOT NULL")
            self.db.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)
            self.db.commit()
        except Exception as exc:
            try:
                self.db.rollback()
            except sqlite3.Error:
                pass
            self.migration_error = str(exc)

    def _backup(self):
        stamp = time.strftime("%Y%m%d-%H%M%S")
        source = os.path.abspath(self.path)
        target = "%s.bak-%s" % (source, stamp)
        suffix = 1
        while os.path.exists(target):
            target = "%s.bak-%s-%d" % (source, stamp, suffix)
            suffix += 1
        shutil.copy2(source, target)

    def _seed(self):
        n = self.db.execute("SELECT COUNT(*) FROM goods").fetchone()[0]
        if n == 0:
            self.db.executemany("INSERT INTO goods(name, price) VALUES(?, ?)", DEFAULT_GOODS)
            self.db.commit()

    # ------------------------------------------------------------ 卡片
    def insert_card(self, uid, staff, name, permission=1, enabled=1):
        """仅新增登记。UID 已存在时抛出 sqlite3.IntegrityError。"""
        with self.db:
            self.db.execute(
                "INSERT INTO cards(uid, staff, name, permission, enabled, updated) "
                "VALUES(?,?,?,?,?,?)",
                (uid, staff, name, permission, enabled, _now()),
            )

    def get_card(self, uid):
        row = self.db.execute("SELECT * FROM cards WHERE uid=?", (uid,)).fetchone()
        return dict(row) if row else None

    def list_cards(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM cards ORDER BY uid")]

    def set_card_enabled(self, uid, enabled):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            card = self.get_card(uid)
            if card is None:
                return None
            self.db.execute(
                "UPDATE cards SET enabled=?, updated=? WHERE uid=?",
                (1 if enabled else 0, _now(), uid),
            )
        return {"before": card["enabled"], "after": 1 if enabled else 0}

    def delete_card(self, uid, actor, source):
        operation_id = uuid.uuid4().hex
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            card = self.get_card(uid)
            if card is None:
                raise ValueError("卡 %s 未登记" % uid)
            if self.has_open_write(uid):
                raise ValueError("卡 %s 有待核对的写入，请先完成核对" % uid)
            self.db.execute("DELETE FROM cards WHERE uid=?", (uid,))
            self._insert_audit(operation_id, actor, source, "delete_card", target_uid=uid,
                               detail="删除卡登记，姓名 %s，工号 %s" % (card["name"], card["staff"]))
        return operation_id

    # ------------------------------------------------------------ 商品与流水
    def list_goods(self, only_enabled=True):
        sql = "SELECT * FROM goods"
        if only_enabled:
            sql += " WHERE enabled=1"
        sql += " ORDER BY id"
        return [dict(r) for r in self.db.execute(sql)]

    def get_goods(self, goods_id):
        row = self.db.execute("SELECT * FROM goods WHERE id=?", (goods_id,)).fetchone()
        return dict(row) if row else None

    def add_ledger(self, uid, kind, amount, balance, result, note="", operation_id=None):
        ts = _now()
        self.db.execute(
            "INSERT INTO ledger(ts, uid, kind, amount, balance, result, note, operation_id) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (ts, uid, kind, amount, balance, result, note, operation_id),
        )
        self.db.commit()
        return ts

    def list_ledger(self, limit=200):
        where = "" if self.migration_error else "WHERE deleted_at IS NULL "
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM ledger " + where + "ORDER BY id DESC LIMIT ?", (limit,))]

    def delete_ledger_entry(self, ledger_id, actor, source):
        operation_id = uuid.uuid4().hex
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute(
                "SELECT * FROM ledger WHERE id=? AND deleted_at IS NULL", (ledger_id,),
            ).fetchone()
            if row is None:
                raise ValueError("流水 #%s 不存在或已删除" % ledger_id)
            self.db.execute("UPDATE ledger SET deleted_at=? WHERE id=?", (_now(), ledger_id))
            self._insert_audit(
                operation_id, actor, source, "delete_ledger", target_uid=row["uid"],
                amount_cents=row["amount"], ledger_id=ledger_id,
                detail="删除流水 #%s，类型 %s，原结果码 %s" % (ledger_id, row["kind"], row["result"]),
            )
        return operation_id

    def export_csv(self, path):
        rows = self.list_ledger(limit=100000)
        head = ["时间", "卡号", "类型", "金额（分）", "余额（分）", "结果码", "备注"]
        directory = os.path.dirname(os.path.abspath(path)) or "."
        temp = os.path.join(directory, ".export-%s.tmp" % uuid.uuid4().hex)
        try:
            with open(temp, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(head)
                for row in reversed(rows):
                    writer.writerow([
                        row["ts"], row["uid"], row["kind"], row["amount"],
                        row["balance"], row["result"], row["note"],
                    ])
            os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        return len(rows)

    def summary(self):
        where = "" if self.migration_error else " WHERE deleted_at IS NULL"
        total, good, spent = self.db.execute(
            "SELECT COUNT(*), COUNT(CASE WHEN result=0 THEN 1 END), "
            "COALESCE(SUM(CASE WHEN kind='borrow' AND result=0 THEN amount END), 0) "
            "FROM ledger" + where
        ).fetchone()
        return {"total": total, "ok": good, "fail": total - good, "spent": spent}

    # ------------------------------------------------------------ 管理审计
    def start_audit(self, operation_id, actor, source, action, target_uid="",
                    target_device="", amount_cents=None, balance_before=None,
                    balance_after=None, detail=""):
        self.db.execute(
            "INSERT INTO admin_audit(operation_id, started_at, finished_at, actor, source, "
            "action, target_uid, target_device, amount_cents, balance_before, balance_after, "
            "status, detail, ledger_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (operation_id, _now(), None, actor, source, action, target_uid,
             str(target_device), amount_cents, balance_before, balance_after,
             "pending", detail, None),
        )
        self.db.commit()

    def record_audit(self, operation_id, actor, source, action, target_uid="",
                     target_device="", amount_cents=None, balance_before=None,
                     balance_after=None, status="success", detail="", ledger_id=None):
        with self.db:
            self._insert_audit(operation_id, actor, source, action, target_uid, target_device,
                               amount_cents, balance_before, balance_after, status, detail, ledger_id)

    def _insert_audit(self, operation_id, actor, source, action, target_uid="",
                      target_device="", amount_cents=None, balance_before=None,
                      balance_after=None, status="success", detail="", ledger_id=None):
        now = _now()
        self.db.execute(
            "INSERT INTO admin_audit(operation_id, started_at, finished_at, actor, source, "
            "action, target_uid, target_device, amount_cents, balance_before, balance_after, "
            "status, detail, ledger_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (operation_id, now, now, actor, source, action, target_uid,
             str(target_device), amount_cents, balance_before, balance_after,
             status, detail, ledger_id),
        )

    def add_denied_audit(self, source, action, target_uid="", target_device="",
                         detail="", amount_cents=None):
        self.record_audit(uuid.uuid4().hex, "", source, action, target_uid, target_device,
                          amount_cents=amount_cents, status="denied", detail=detail)

    def finish_audit(self, operation_id, status, detail="", balance_after=None,
                     ledger_id=None, finished=True):
        sets = ["status=?", "detail=?"]
        params = [status, detail]
        if balance_after is not None:
            sets.append("balance_after=?")
            params.append(balance_after)
        if ledger_id is not None:
            sets.append("ledger_id=?")
            params.append(ledger_id)
        if finished:
            sets.append("finished_at=?")
            params.append(_now())
        params.append(operation_id)
        self.db.execute("UPDATE admin_audit SET %s WHERE operation_id=?" % ", ".join(sets),
                        params)
        self.db.commit()

    def get_audit(self, operation_id):
        row = self.db.execute(
            "SELECT * FROM admin_audit WHERE operation_id=?", (operation_id,)).fetchone()
        return dict(row) if row else None

    def list_audit(self, limit=200):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM admin_audit ORDER BY started_at DESC LIMIT ?", (limit,))]

    def pending_audits(self):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM admin_audit WHERE status IN ('pending','unknown') "
            "ORDER BY started_at")]

    def has_open_audit(self, uid, action):
        row = self.db.execute(
            "SELECT 1 FROM admin_audit WHERE target_uid=? AND action=? "
            "AND status IN ('pending','unknown') LIMIT 1", (uid, action)).fetchone()
        return row is not None

    def has_open_write(self, uid):
        row = self.db.execute(
            "SELECT 1 FROM admin_audit WHERE target_uid=? "
            "AND action IN ('topup','issue') "
            "AND status IN ('pending','unknown') LIMIT 1", (uid,)).fetchone()
        return row is not None

    # ------------------------------------------------------------ 事务内提交
    def _ensure_ledger(self, operation_id, uid, kind, amount, balance, note):
        row = self.db.execute(
            "SELECT id FROM ledger WHERE operation_id=?", (operation_id,)).fetchone()
        if row is not None:
            return row[0]
        cursor = self.db.execute(
            "INSERT INTO ledger(ts, uid, kind, amount, balance, result, note, operation_id) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (_now(), uid, kind, amount, balance, 0, note, operation_id),
        )
        return cursor.lastrowid

    def _finish_audit_row(self, operation_id, status, detail, balance_after, ledger_id):
        self.db.execute(
            "UPDATE admin_audit SET status=?, detail=?, balance_after=?, ledger_id=?, "
            "finished_at=? WHERE operation_id=?",
            (status, detail, balance_after, ledger_id, _now(), operation_id),
        )

    def commit_topup(self, operation_id, uid, amount, balance_after, detail="充值",
                     status="success"):
        with self.db:
            ledger_id = self._ensure_ledger(operation_id, uid, "topup", amount,
                                            balance_after, detail)
            self._finish_audit_row(operation_id, status, detail, balance_after, ledger_id)
        return ledger_id

    def commit_issue(self, operation_id, uid, staff, name, amount, balance_after,
                     detail="发卡", status="success", allow_existing=False):
        with self.db:
            if allow_existing:
                self.db.execute(
                    "INSERT OR IGNORE INTO cards(uid, staff, name, permission, enabled, updated) "
                    "VALUES(?,?,?,?,?,?)",
                    (uid, staff, name, 1, 1, _now()),
                )
            else:
                self.db.execute(
                    "INSERT INTO cards(uid, staff, name, permission, enabled, updated) "
                    "VALUES(?,?,?,?,?,?)",
                    (uid, staff, name, 1, 1, _now()),
                )
            ledger_id = self._ensure_ledger(operation_id, uid, "issue", amount,
                                            balance_after, detail)
            self._finish_audit_row(operation_id, status, detail, balance_after, ledger_id)
        return ledger_id

    def resolve_audit(self, operation_id, status, detail, balance_after=None):
        self.finish_audit(operation_id, status, detail, balance_after=balance_after,
                          finished=True)

    def close(self):
        self.db.close()
