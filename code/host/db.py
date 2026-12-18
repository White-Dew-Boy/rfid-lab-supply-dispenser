# -*- coding: utf-8 -*-
"""
本地库：卡台账、商品目录、流水、管理审计

为什么放在上位机
  板上两块单片机都没有文件系统与网络栈，SST89E554RC 只有 32 KB 程序区，
  STC12C5A16S2 的 EEPROM 512 字节一扇区，装不下目录与流水。
  低频卡提供身份编号，余额、耗材标签和领用会话存于上位机 SQLite。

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

SCHEMA_VERSION = 4
MAX_LOCAL_BALANCE = 0x7FFFFFFF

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

            card_columns = [row[1] for row in self.db.execute("PRAGMA table_info(cards)")]
            if "kind" not in card_columns:
                self.db.execute(
                    "ALTER TABLE cards ADD COLUMN kind TEXT NOT NULL DEFAULT 'hf'")
            if "balance" not in card_columns:
                self.db.execute(
                    "ALTER TABLE cards ADD COLUMN balance INTEGER NOT NULL DEFAULT 0")

            if "tag_uid" not in columns:
                self.db.execute("ALTER TABLE ledger ADD COLUMN tag_uid TEXT")
            if "goods_id" not in columns:
                self.db.execute("ALTER TABLE ledger ADD COLUMN goods_id INTEGER")
            if "price" not in columns:
                self.db.execute("ALTER TABLE ledger ADD COLUMN price INTEGER")
            if "session_id" not in columns:
                self.db.execute("ALTER TABLE ledger ADD COLUMN session_id TEXT")
            self.db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_ledger_session "
                "ON ledger(session_id) WHERE session_id IS NOT NULL")

            self.db.execute(
                "CREATE TABLE IF NOT EXISTS tag_items ("
                "uid TEXT PRIMARY KEY, goods_id INTEGER NOT NULL, "
                "slot INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'in_stock', "
                "last_seen TEXT NOT NULL DEFAULT '', bound_at TEXT NOT NULL DEFAULT '', "
                "bound_by TEXT NOT NULL DEFAULT '')")
            self.db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_tag_slot_instock "
                "ON tag_items(slot) WHERE status='in_stock'")

            self.db.execute(
                "CREATE TABLE IF NOT EXISTS borrow_sessions ("
                "session_id TEXT PRIMARY KEY, cabinet TEXT NOT NULL DEFAULT 'main', "
                "card_uid TEXT NOT NULL, tag_uid TEXT NOT NULL, goods_id INTEGER NOT NULL, "
                "slot INTEGER NOT NULL, price INTEGER NOT NULL, hold_cents INTEGER NOT NULL, "
                "snapshot_before TEXT NOT NULL DEFAULT '{}', snapshot_after TEXT, "
                "status TEXT NOT NULL, open_state TEXT NOT NULL DEFAULT 'none', "
                "note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, "
                "updated_at TEXT NOT NULL)")
            self.db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_session_open "
                "ON borrow_sessions(cabinet) "
                "WHERE status IN ('opening','awaiting_close','review')")
            self.db.execute(
                "CREATE INDEX IF NOT EXISTS idx_session_card "
                "ON borrow_sessions(card_uid)")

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

    def has_unfinished_session(self, cabinet=None, card_uid=None):
        """柜体或账户是否存在未结束的领用会话。"""
        sql = ("SELECT 1 FROM borrow_sessions WHERE "
               "status IN ('opening','awaiting_close','review')")
        params = []
        if cabinet is not None:
            sql += " AND cabinet=?"
            params.append(cabinet)
        if card_uid is not None:
            sql += " AND card_uid=?"
            params.append(card_uid)
        return self.db.execute(sql + " LIMIT 1", params).fetchone() is not None

    def delete_card(self, uid, actor, source):
        operation_id = uuid.uuid4().hex
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            card = self.get_card(uid)
            if card is None:
                raise ValueError("卡 %s 未登记" % uid)
            if self.has_unfinished_session(card_uid=uid):
                raise ValueError("卡 %s 有未结束的领用会话，不能删除" % uid)
            if card["kind"] == "lf" and int(card["balance"]) != 0:
                raise ValueError(
                    "低频卡 %s 账面余额为 %s，只能停用，不能删除；"
                    "余额为 0 且无未结束会话时才可注销"
                    % (uid, money(card["balance"])))
            self.db.execute("DELETE FROM cards WHERE uid=?", (uid,))
            self._insert_audit(
                operation_id, actor, source, "delete_card", target_uid=uid,
                balance_before=int(card["balance"]),
                detail="删除卡登记，卡种 %s，姓名 %s，工号 %s，注销时余额 %s"
                       % (card["kind"], card["name"], card["staff"],
                          money(card["balance"])))
        return operation_id

    # ------------------------------------------------------------ 低频卡与本地余额
    def insert_lf_card(self, uid, staff, name, balance, detail="低频卡发卡"):
        """仅新增低频领用卡，余额直接保存在本地库，返回流水主键。"""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute(
                "INSERT INTO cards(uid, staff, name, permission, enabled, updated, "
                "kind, balance) VALUES(?,?,?,?,?,?,?,?)",
                (uid, staff, name, 1, 1, _now(), "lf", int(balance)),
            )
            cursor = self.db.execute(
                "INSERT INTO ledger(ts, uid, kind, amount, balance, result, note) "
                "VALUES(?,?,?,?,?,?,?)",
                (_now(), uid, "issue", int(balance), int(balance), 0, detail),
            )
            ledger_id = cursor.lastrowid
        return ledger_id

    def topup_lf(self, uid, amount, detail="低频卡充值"):
        """低频卡充值，返回 (充值前余额, 充值后余额, 流水主键)。"""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            card = self.get_card(uid)
            if card is None:
                raise ValueError("卡 %s 未登记" % uid)
            if card["kind"] != "lf":
                raise ValueError("卡 %s 不是低频领用卡" % uid)
            if not card["enabled"]:
                raise ValueError("卡 %s 已停用" % uid)
            before = int(card["balance"])
            after = before + int(amount)
            if after > MAX_LOCAL_BALANCE:
                raise ValueError("充值后余额超出上限")
            self.db.execute(
                "UPDATE cards SET balance=?, updated=? WHERE uid=?",
                (after, _now(), uid),
            )
            cursor = self.db.execute(
                "INSERT INTO ledger(ts, uid, kind, amount, balance, result, note) "
                "VALUES(?,?,?,?,?,?,?)",
                (_now(), uid, "topup", int(amount), after, 0, detail),
            )
            ledger_id = cursor.lastrowid
        return before, after, ledger_id

    def available_balance(self, uid):
        """账面余额减去未结束会话占用的金额。卡未登记时返回 None。"""
        card = self.get_card(uid)
        if card is None:
            return None
        held = self.db.execute(
            "SELECT COALESCE(SUM(hold_cents), 0) FROM borrow_sessions "
            "WHERE card_uid=? AND status IN ('opening','awaiting_close','review')",
            (uid,)).fetchone()[0]
        return int(card["balance"]) - int(held)

    # ------------------------------------------------------------ 柜内标签
    def insert_tag_item(self, uid, goods_id, slot, actor=""):
        """登记一包贴标耗材为在柜。UID 或柜格冲突时抛出 sqlite3.IntegrityError。"""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute(
                "INSERT INTO tag_items(uid, goods_id, slot, status, last_seen, "
                "bound_at, bound_by) VALUES(?,?,?,?,?,?,?)",
                (uid, int(goods_id), int(slot), "in_stock", _now(), _now(), actor),
            )

    def get_tag_item(self, uid):
        row = self.db.execute("SELECT * FROM tag_items WHERE uid=?", (uid,)).fetchone()
        return dict(row) if row else None

    def delete_tag_item(self, expected, actor, source):
        """只移除确认过的绑定，保留历史流水和实际盘点结果。"""
        uid = expected["uid"]
        operation_id = uuid.uuid4().hex
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.has_unfinished_session(cabinet="main"):
                raise ValueError("请先处理未结束的领用会话，再删除标签")
            item = self.get_tag_item(uid)
            if item != expected:
                raise ValueError("标签记录已变化，请刷新台账后重新选择")
            if item["status"] not in ("in_stock", "borrowed"):
                raise ValueError("标签状态待核对，不能删除")
            self.db.execute("DELETE FROM tag_items WHERE uid=?", (uid,))
            self._insert_audit(
                operation_id, actor, source, "delete_tag", target_uid=uid,
                target_device=f"slot {item['slot']}",
                detail=f"删除标签绑定，耗材编号 {item['goods_id']}，原状态 {item['status']}")
        return operation_id

    def return_tag_item(self, uid, slot, actor, source, reason, snapshot):
        """恢复一个已领用包装的库存，并在同一事务记录盘点与审计。"""
        operation_id = uuid.uuid4().hex
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.has_unfinished_session(cabinet="main"):
                raise ValueError("柜子有未结束的领用会话，不能退回入库")
            item = self.get_tag_item(uid)
            if item is None or item["status"] != "borrowed":
                raise ValueError("只有已领用的包装可以退回入库")
            occupied = self.db.execute(
                "SELECT uid FROM tag_items WHERE slot=? AND status='in_stock'", (slot,)
            ).fetchone()
            if occupied is not None:
                raise ValueError(f"柜格 {slot} 已绑定在柜标签 {occupied[0]}")
            self.db.execute(
                "UPDATE tag_items SET status='in_stock', slot=?, last_seen=? WHERE uid=?",
                (slot, _now(), uid))
            self._set_meta("inventory_snapshot", snapshot)
            self._insert_audit(
                operation_id, actor, source, "return_tag", target_uid=uid,
                target_device=f"slot {slot}",
                detail=f"已领用 → 在柜，柜格 {item['slot']} → {slot}，退回原因 {reason}")
        return operation_id

    def list_tag_items(self, status=None):
        sql = "SELECT * FROM tag_items"
        params = ()
        if status is not None:
            sql += " WHERE status=?"
            params = (status,)
        sql += " ORDER BY slot, uid"
        return [dict(r) for r in self.db.execute(sql, params)]

    # ------------------------------------------------------------ 领用会话
    def create_borrow_session(self, card_uid, tag_uid, goods_id, slot, price,
                              snapshot_before, cabinet="main"):
        """
        创建一笔待开柜会话并在同一事务内检查卡状态、柜体占用和可用余额。

        同一柜体只允许一笔未结束会话；可用余额为账面余额减去已占用金额。
        """
        session_id = uuid.uuid4().hex
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            card = self.get_card(card_uid)
            if card is None:
                raise ValueError("卡 %s 未登记" % card_uid)
            if card["kind"] != "lf":
                raise ValueError("卡 %s 不是低频领用卡" % card_uid)
            if not card["enabled"]:
                raise ValueError("卡 %s 已停用" % card_uid)
            busy = self.db.execute(
                "SELECT session_id FROM borrow_sessions WHERE cabinet=? "
                "AND status IN ('opening','awaiting_close','review') LIMIT 1",
                (cabinet,)).fetchone()
            if busy is not None:
                raise ValueError("柜子已有未结束的领用会话 %s" % busy[0])
            held = self.db.execute(
                "SELECT COALESCE(SUM(hold_cents), 0) FROM borrow_sessions "
                "WHERE card_uid=? AND status IN ('opening','awaiting_close','review')",
                (card_uid,)).fetchone()[0]
            if int(card["balance"]) - int(held) < int(price):
                raise ValueError("余额不足，可用 %d 分，需 %d 分"
                                 % (int(card["balance"]) - int(held), int(price)))
            now = _now()
            self.db.execute(
                "INSERT INTO borrow_sessions(session_id, cabinet, card_uid, tag_uid, "
                "goods_id, slot, price, hold_cents, snapshot_before, status, "
                "open_state, note, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (session_id, cabinet, card_uid, tag_uid, int(goods_id), int(slot),
                 int(price), int(price), snapshot_before, "opening", "none", "",
                 now, now),
            )
        return self.get_session(session_id)

    def get_session(self, session_id):
        row = self.db.execute(
            "SELECT * FROM borrow_sessions WHERE session_id=?", (session_id,)).fetchone()
        return dict(row) if row else None

    def list_sessions(self, statuses=None, limit=200):
        sql = "SELECT * FROM borrow_sessions"
        params = []
        if statuses:
            sql += " WHERE status IN (%s)" % ",".join("?" * len(statuses))
            params.extend(statuses)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        return [dict(r) for r in self.db.execute(sql, params)]

    def unfinished_sessions(self):
        return self.list_sessions(("opening", "awaiting_close", "review"), limit=50)

    def set_session_open_state(self, session_id, open_state, note=None):
        with self.db:
            if note is None:
                self.db.execute(
                    "UPDATE borrow_sessions SET open_state=?, updated_at=? "
                    "WHERE session_id=?", (open_state, _now(), session_id))
            else:
                self.db.execute(
                    "UPDATE borrow_sessions SET open_state=?, note=?, updated_at=? "
                    "WHERE session_id=?", (open_state, note, _now(), session_id))

    def prepare_session(self, session_id):
        """
        条件更新为已准备发送。只有仍处于 opening/none 的会话才能成功。

        返回 True 表示持久化成功，调用方可以发送开锁；False 表示会话已被
        其他进程取消、恢复或推进，禁止发送开锁。
        """
        with self.db:
            cursor = self.db.execute(
                "UPDATE borrow_sessions SET open_state='prepared', updated_at=? "
                "WHERE session_id=? AND status='opening' AND open_state='none'",
                (_now(), session_id))
        return cursor.rowcount == 1

    def mark_session_awaiting(self, session_id, open_state="ack", note=""):
        """开锁应答确认后推进到待关柜。返回 False 表示会话状态已被改变。"""
        with self.db:
            cursor = self.db.execute(
                "UPDATE borrow_sessions SET status='awaiting_close', open_state=?, "
                "note=?, updated_at=? WHERE session_id=? AND status='opening' "
                "AND open_state='prepared'",
                (open_state, note, _now(), session_id))
        return cursor.rowcount == 1

    def mark_session_review(self, session_id, note, snapshot_after=None,
                            open_state=None):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            session = self.get_session(session_id)
            if session is None:
                raise ValueError("会话 %s 不存在" % session_id)
            if session["status"] in ("settled", "cancelled"):
                return session
            sets = ["status='review'", "note=?", "updated_at=?"]
            params = [note, _now()]
            if snapshot_after is not None:
                sets.append("snapshot_after=?")
                params.append(snapshot_after)
            if open_state is not None:
                sets.append("open_state=?")
                params.append(open_state)
            params.append(session_id)
            self.db.execute(
                "UPDATE borrow_sessions SET %s WHERE session_id=?" % ", ".join(sets),
                params)
        return self.get_session(session_id)

    def cancel_session(self, session_id, note, snapshot_after=None):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            session = self.get_session(session_id)
            if session is None:
                raise ValueError("会话 %s 不存在" % session_id)
            if session["status"] in ("settled", "cancelled"):
                return session
            if snapshot_after is None:
                self.db.execute(
                    "UPDATE borrow_sessions SET status='cancelled', note=?, updated_at=? "
                    "WHERE session_id=?", (note, _now(), session_id))
            else:
                self.db.execute(
                    "UPDATE borrow_sessions SET status='cancelled', note=?, "
                    "snapshot_after=?, updated_at=? WHERE session_id=?",
                    (note, snapshot_after, _now(), session_id))
        return self.get_session(session_id)

    def settle_session(self, session_id, snapshot_after, note="", price=None):
        """
        结算一笔会话：扣本地余额、标记标签已领用、写带会话编号的流水并关闭会话。

        同一会话重复调用返回既有结果；流水表上的会话唯一索引兜底防重复记账。
        """
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            session = self.get_session(session_id)
            if session is None:
                raise ValueError("会话 %s 不存在" % session_id)
            if session["status"] == "settled":
                return session
            if session["status"] == "cancelled":
                raise ValueError("会话 %s 已取消，不能结算" % session_id)
            if session["status"] not in ("opening", "awaiting_close", "review"):
                raise ValueError("会话 %s 状态为 %s，不能结算"
                                 % (session_id, session["status"]))
            card = self.get_card(session["card_uid"])
            if card is None:
                raise ValueError("会话的目标卡已删除")
            amount = int(session["price"] if price is None else price)
            balance = int(card["balance"]) - amount
            if balance < 0:
                raise ValueError("账面余额不足，无法结算")
            item = self.get_tag_item(session["tag_uid"])
            if item is None or item["status"] != "in_stock":
                raise ValueError("目标标签不在柜，不能按原会话结算")
            self.db.execute(
                "UPDATE cards SET balance=?, updated=? WHERE uid=?",
                (balance, _now(), session["card_uid"]))
            existing = self.db.execute(
                "SELECT id FROM ledger WHERE session_id=?", (session_id,)).fetchone()
            if existing is None:
                self.db.execute(
                    "INSERT INTO ledger(ts, uid, kind, amount, balance, result, note, "
                    "tag_uid, goods_id, price, session_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (_now(), session["card_uid"], "borrow", amount, balance, 0, note,
                     session["tag_uid"], session["goods_id"], amount, session_id))
            self.db.execute(
                "UPDATE tag_items SET status='borrowed', last_seen=? WHERE uid=?",
                (_now(), session["tag_uid"]))
            self.db.execute(
                "UPDATE borrow_sessions SET status='settled', snapshot_after=?, "
                "note=?, updated_at=? WHERE session_id=?",
                (snapshot_after, note, _now(), session_id))
        return self.get_session(session_id)

    def reconcile_session(self, session_id, actor, source, note, settle_target,
                          adjustments):
        """
        管理员核对结案：目标包装扣费、库存调整、会话状态和审计在同一事务提交。

        adjustments 为 [{"uid": 标签, "status": "missing"/"borrowed"/"in_stock"/"hold",
        "slot": 柜格}]。只对原会话确认交付的目标包装扣费，其他标签只改库存状态。
        返回 (会话, 审计操作编号)；已结束会话返回 (会话, None)。
        """
        operation_id = uuid.uuid4().hex
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            session = self.get_session(session_id)
            if session is None:
                raise ValueError("会话 %s 不存在" % session_id)
            if session["status"] in ("settled", "cancelled"):
                return session, None
            if session["status"] not in ("opening", "awaiting_close", "review"):
                raise ValueError("会话 %s 状态为 %s，不能核对"
                                 % (session_id, session["status"]))

            card = self.get_card(session["card_uid"])
            if card is None:
                raise ValueError("会话的目标卡已删除")
            before = int(card["balance"])
            amount = 0
            ledger_id = None
            status = "cancelled"
            if settle_target:
                item = self.get_tag_item(session["tag_uid"])
                if item is None or item["status"] != "in_stock":
                    raise ValueError("目标标签不在柜，不能按原会话结算")
                amount = int(session["price"])
                after = before - amount
                if after < 0:
                    raise ValueError("账面余额不足，无法结算")
                self.db.execute(
                    "UPDATE cards SET balance=?, updated=? WHERE uid=?",
                    (after, _now(), session["card_uid"]))
                existing = self.db.execute(
                    "SELECT id FROM ledger WHERE session_id=?", (session_id,)).fetchone()
                if existing is None:
                    cursor = self.db.execute(
                        "INSERT INTO ledger(ts, uid, kind, amount, balance, result, note, "
                        "tag_uid, goods_id, price, session_id) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (_now(), session["card_uid"], "borrow", amount, after, 0,
                         note, session["tag_uid"], session["goods_id"], amount,
                         session_id))
                    ledger_id = cursor.lastrowid
                else:
                    ledger_id = existing[0]
                status = "settled"
            else:
                after = before

            applied = []
            for adj in adjustments:
                uid = str(adj.get("uid", "")).upper()
                state = adj.get("status", "")
                slot = adj.get("slot")
                item = self.get_tag_item(uid)
                if item is None:
                    raise ValueError("标签 %s 不在台账，不能登记库存调整" % uid)
                if uid == session["tag_uid"] and settle_target:
                    state = "borrowed"
                if state == "in_stock":
                    if slot is None:
                        raise ValueError("标签 %s 归位时必须给出柜格" % uid)
                    self.db.execute(
                        "UPDATE tag_items SET status='in_stock', slot=?, last_seen=? "
                        "WHERE uid=?", (int(slot), _now(), uid))
                    applied.append("%s→柜格%s" % (uid, slot))
                elif state in ("missing", "borrowed", "hold"):
                    self.db.execute(
                        "UPDATE tag_items SET status=?, last_seen=? WHERE uid=?",
                        (state, _now(), uid))
                    applied.append("%s→%s" % (uid, state))
                else:
                    raise ValueError("标签 %s 的调整状态不合法：%s" % (uid, state))

            if settle_target:
                self.db.execute(
                    "UPDATE tag_items SET status='borrowed', last_seen=? WHERE uid=?",
                    (_now(), session["tag_uid"]))
            self.db.execute(
                "UPDATE borrow_sessions SET status=?, note=?, updated_at=? "
                "WHERE session_id=?", (status, note, _now(), session_id))
            detail = "会话 %s 核对为 %s：%s" % (session_id, status, note)
            if applied:
                detail += "；库存调整 " + "，".join(applied)
            self._insert_audit(
                operation_id, actor, source, "review_session",
                target_uid=session["tag_uid"],
                target_device="slot %d" % session["slot"],
                amount_cents=amount, balance_before=before, balance_after=after,
                status="success", detail=detail, ledger_id=ledger_id)
        return self.get_session(session_id), operation_id

    # ------------------------------------------------------------ 通用键值
    def get_meta(self, key, default=None):
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key, value):
        with self.db:
            self._set_meta(key, value)

    def _set_meta(self, key, value):
        self.db.execute(
            "INSERT INTO meta(key, value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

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
        head = ["时间", "卡号", "类型", "金额（分）", "余额（分）", "结果码", "备注",
                "标签 UID", "耗材 ID", "价格快照（分）", "会话编号"]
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
                        row["tag_uid"] or "", row["goods_id"] or "",
                        row["price"] if row["price"] is not None else "",
                        row["session_id"] or "",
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
            "SELECT * FROM admin_audit WHERE action='manual_open' AND status IN ('pending','unknown') "
            "ORDER BY started_at")]

    def resolve_audit(self, operation_id, status, detail, balance_after=None):
        self.finish_audit(operation_id, status, detail, balance_after=balance_after,
                          finished=True)

    def close(self):
        self.db.close()
