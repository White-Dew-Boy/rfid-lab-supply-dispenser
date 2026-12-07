# -*- coding: utf-8 -*-
"""管理员凭据与进程内会话。

凭据保存在独立的 JSON 文件中，只记录账号、随机盐、PBKDF2 参数和派生结果，
不保存明文密码。会话只存在于当前进程内存，程序重启后回到普通模式。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import tempfile
import time
from pathlib import Path

FORMAT_VERSION = 1
ALGORITHM = "pbkdf2_sha256"
ITERATIONS = 200_000
SALT_BYTES = 16
IDLE_TIMEOUT = 300.0
MAX_FAILURES = 5
LOCK_SECONDS = 30.0


class AuthError(Exception):
    """凭据缺失、密码错误或会话失效。"""


def _write_atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".admin-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.replace(temp_path, path)
    finally:
        try:
            os.unlink(temp_path)
        except FileNotFoundError:
            pass


def _derive(password, salt, iterations):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


def credentials_exist(path):
    return Path(path).is_file()


def load_credentials(path):
    path = Path(path)
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        raise AuthError("未初始化管理员凭据，请联系维护者") from None
    except (OSError, ValueError):
        raise AuthError("管理员凭据文件无效，请联系维护者") from None

    try:
        if int(data["version"]) != FORMAT_VERSION:
            raise ValueError("版本不符")
        if data["algorithm"] != ALGORITHM:
            raise ValueError("算法不符")
        username = str(data["username"])
        salt = bytes.fromhex(data["salt"])
        digest = bytes.fromhex(data["digest"])
        iterations = int(data["iterations"])
    except (KeyError, TypeError, ValueError):
        raise AuthError("管理员凭据文件无效，请联系维护者") from None

    if not username or len(salt) < SALT_BYTES or iterations <= 0 or not digest:
        raise AuthError("管理员凭据文件无效，请联系维护者")
    return {
        "username": username,
        "salt": salt,
        "digest": digest,
        "iterations": iterations,
    }


def initialize_credentials(path, username, password):
    """创建唯一管理员账号。已存在时拒绝覆盖。"""
    path = Path(path)
    username = (username or "").strip()
    if not username:
        raise ValueError("管理员账号不能为空")
    if not password:
        raise ValueError("管理员密码不能为空")
    if path.exists():
        raise AuthError("管理员凭据已存在，拒绝覆盖；离线重置请先关闭终端")

    salt = secrets.token_bytes(SALT_BYTES)
    digest = _derive(password, salt, ITERATIONS)
    data = {
        "version": FORMAT_VERSION,
        "username": username,
        "salt": salt.hex(),
        "algorithm": ALGORITHM,
        "iterations": ITERATIONS,
        "digest": digest.hex(),
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


class Session:
    def __init__(self, actor, now):
        self.actor = actor
        self.started = now
        self.last_active = now

    def touch(self, now):
        self.last_active = now

    def idle(self, now):
        return now - self.last_active

    def valid(self, now):
        return self.idle(now) < IDLE_TIMEOUT


class AuthManager:
    """校验管理员密码并持有当前进程的会话。"""

    def __init__(self, path):
        self.path = Path(path)
        self.session = None
        self._failures = 0
        self._blocked_until = 0.0

    def has_credentials(self):
        return self.path.is_file()

    def is_admin(self):
        return self.session is not None and self.session.valid(time.monotonic())

    def remaining(self):
        if not self.is_admin():
            return 0.0
        return max(0.0, IDLE_TIMEOUT - self.session.idle(time.monotonic()))

    def login(self, username, password):
        now = time.monotonic()
        if now < self._blocked_until:
            wait = int(self._blocked_until - now) + 1
            raise AuthError("尝试次数过多，请 %d 秒后重试" % wait)

        credentials = load_credentials(self.path)
        username_ok = hmac.compare_digest(
            username.encode("utf-8"), credentials["username"].encode("utf-8"))
        digest = _derive(password, credentials["salt"], credentials["iterations"])
        password_ok = hmac.compare_digest(digest, credentials["digest"])
        if not (username_ok and password_ok):
            self._failures += 1
            if self._failures >= MAX_FAILURES:
                self._blocked_until = now + LOCK_SECONDS
                self._failures = 0
            raise AuthError("账号或密码错误")

        self._failures = 0
        self.session = Session(credentials["username"], now)
        return self.session.actor

    def logout(self):
        actor = self.session.actor if self.session is not None else ""
        self.session = None
        return actor

    def require_admin(self):
        """有效会话返回管理员账号，并刷新最后交互时间。"""
        now = time.monotonic()
        if self.session is None or not self.session.valid(now):
            self.session = None
            raise AuthError("需要管理员登录或会话已超时")
        self.session.touch(now)
        return self.session.actor
