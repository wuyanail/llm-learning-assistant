"""账号系统存储：用户（管理员/普通用户）、密码哈希、登录会话。"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from app.config import get_settings

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-\u4e00-\u9fff]{2,24}$")
SESSION_TTL_SECONDS = 30 * 24 * 3600


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _hash_password(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000).hex()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AuthStore:
    def __init__(self, store_dir: Path, filename: str = "auth.sqlite3") -> None:
        store_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = store_dir / filename
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA temp_store = MEMORY")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS users ("
                "id TEXT PRIMARY KEY,"
                "username TEXT NOT NULL UNIQUE COLLATE NOCASE,"
                "display_name TEXT NOT NULL DEFAULT '',"
                "password_hash TEXT NOT NULL,"
                "password_salt TEXT NOT NULL,"
                "role TEXT NOT NULL DEFAULT 'user',"
                "is_super_admin INTEGER NOT NULL DEFAULT 0,"
                "active INTEGER NOT NULL DEFAULT 1,"
                "created_at TEXT NOT NULL"
                ")"
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
            if "is_super_admin" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN is_super_admin INTEGER NOT NULL DEFAULT 0")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS sessions ("
                "token_hash TEXT PRIMARY KEY,"
                "user_id TEXT NOT NULL,"
                "created_at REAL NOT NULL,"
                "expires_at REAL NOT NULL"
                ")"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_auth_sessions_user ON sessions(user_id)")

    @staticmethod
    def _public(row: sqlite3.Row | dict) -> dict:
        d = dict(row)
        is_super = bool(d.get("is_super_admin"))
        role = d.get("role") or "user"
        return {
            "id": d["id"],
            "username": d["username"],
            "display_name": d.get("display_name") or d["username"],
            "role": role,
            "is_super_admin": is_super,
            "role_label": "超级管理员" if is_super else ("管理员" if role == "admin" else "普通用户"),
            "active": bool(d.get("active", 1)),
            "created_at": d.get("created_at") or "",
        }

    def ensure_admin(self, username: str, password: str) -> dict:
        """确保系统有且仅有一个“超级管理员”（初始管理员），旧数据自动标记最早的 admin。"""
        username = (username or "admin").strip() or "admin"
        password = password or "admin123456"
        with self._lock, self._connect() as conn:
            super_row = conn.execute(
                "SELECT * FROM users WHERE role='admin' AND is_super_admin=1 ORDER BY created_at, rowid LIMIT 1"
            ).fetchone()
            if super_row:
                # 防御：异常情况下只保留最早的超级管理员
                conn.execute(
                    "UPDATE users SET is_super_admin=0 WHERE is_super_admin=1 AND id<>?",
                    (super_row["id"],),
                )
                return self._public(super_row)
            admin = conn.execute("SELECT * FROM users WHERE role='admin' ORDER BY created_at, rowid LIMIT 1").fetchone()
            if admin:
                conn.execute("UPDATE users SET is_super_admin=1, active=1 WHERE id=?", (admin["id"],))
                row = conn.execute("SELECT * FROM users WHERE id=?", (admin["id"],)).fetchone()
                return self._public(row)
            existing = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
            if existing:
                # 用户名已被占用则提升为超级管理员，避免无管理员可用
                conn.execute("UPDATE users SET role='admin', is_super_admin=1, active=1 WHERE id=?", (existing["id"],))
                row = conn.execute("SELECT * FROM users WHERE id=?", (existing["id"],)).fetchone()
                return self._public(row)
            salt = secrets.token_bytes(16)
            uid = "u_" + uuid.uuid4().hex[:10]
            conn.execute(
                "INSERT INTO users (id, username, display_name, password_hash, password_salt, role, is_super_admin, active, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (uid, username, "系统管理员", _hash_password(password, salt), salt.hex(), "admin", 1, 1, _now_iso()),
            )
            row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            return self._public(row)

    def get_user(self, user_id: str) -> dict | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return self._public(row) if row else None

    def list_users(self) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY created_at, rowid").fetchall()
            return [self._public(r) for r in rows]

    @staticmethod
    def _validate_username(username: str) -> str:
        username = (username or "").strip()
        if not USERNAME_RE.match(username):
            raise ValueError("用户名需为 2~24 位，仅支持中文、字母、数字、下划线、短横线和点")
        return username

    @staticmethod
    def _validate_password(password: str) -> str:
        password = password or ""
        if len(password) < 6:
            raise ValueError("密码至少需要 6 位")
        if len(password) > 128:
            raise ValueError("密码不能超过 128 位")
        return password

    def register(self, username: str, password: str, display_name: str = "") -> dict:
        username = self._validate_username(username)
        password = self._validate_password(password)
        display = (display_name or username).strip()[:30] or username
        salt = secrets.token_bytes(16)
        uid = "u_" + uuid.uuid4().hex[:10]
        with self._lock, self._connect() as conn:
            if conn.execute("SELECT 1 FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone():
                raise ValueError("用户名已存在")
            try:
                conn.execute(
                    "INSERT INTO users (id, username, display_name, password_hash, password_salt, role, active, created_at) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (uid, username, display, _hash_password(password, salt), salt.hex(), "user", 1, _now_iso()),
                )
            except sqlite3.IntegrityError:
                raise ValueError("用户名已存在")
            row = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
            return self._public(row)

    def create_user(self, username: str, password: str, display_name: str = "", role: str = "user") -> dict:
        if role not in ("admin", "user"):
            raise ValueError("角色无效")
        username = self._validate_username(username)
        password = self._validate_password(password)
        display = (display_name or username).strip()[:30] or username
        salt = secrets.token_bytes(16)
        uid = "u_" + uuid.uuid4().hex[:10]
        with self._lock, self._connect() as conn:
            if conn.execute("SELECT 1 FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone():
                raise ValueError("用户名已存在")
            conn.execute(
                "INSERT INTO users (id, username, display_name, password_hash, password_salt, role, active, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (uid, username, display, _hash_password(password, salt), salt.hex(), role, 1, _now_iso()),
            )
            row = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
            return self._public(row)

    def login(self, username: str, password: str) -> dict:
        username = (username or "").strip()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone()
            if not row:
                raise ValueError("用户名或密码错误")
            salt = bytes.fromhex(row["password_salt"])
            expected = row["password_hash"]
            if not hmac.compare_digest(_hash_password(password or "", salt), expected):
                raise ValueError("用户名或密码错误")
            if not row["active"]:
                raise ValueError("账号已注销或停用，请联系管理员")
            return self._public(row)

    def update_user(self, user_id: str, display_name: str | None = None, role: str | None = None, active: bool | None = None, password: str | None = None) -> dict:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                raise KeyError("用户不存在")
            new_role = row["role"] if role is None else role
            new_active = bool(row["active"]) if active is None else bool(active)
            if new_role not in ("admin", "user"):
                raise ValueError("角色无效")
            if row["is_super_admin"]:
                if new_role != "admin":
                    raise ValueError("初始超级管理员不可转为普通用户")
                if not new_active:
                    raise ValueError("初始超级管理员不可注销或停用")
            elif row["role"] == "admin" and new_role != "admin":
                raise ValueError("管理员账号不可转为普通用户；请使用注销功能或由超级管理员删除账号")
            elif row["role"] == "admin" and not new_active:
                raise ValueError("管理员账号不可停用；请使用注销账号功能，或由超级管理员删除账号")
            updates = ["display_name=?", "role=?", "active=?"]
            params: list = [
                (display_name.strip()[:30] or row["display_name"] or row["username"]) if display_name is not None else (row["display_name"] or row["username"]),
                new_role,
                1 if new_active else 0,
            ]
            if password is not None:
                password = self._validate_password(password)
                salt = secrets.token_bytes(16)
                updates += ["password_hash=?", "password_salt=?"]
                params += [_hash_password(password, salt), salt.hex()]
            params.append(user_id)
            conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE id=?", params)
            if not new_active:
                conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            updated = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            return self._public(updated)

    def delete_user(self, user_id: str) -> dict:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                raise KeyError("用户不存在")
            if row["is_super_admin"]:
                raise ValueError("初始超级管理员不可删除（系统唯一超级管理员）")
            conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            conn.execute("DELETE FROM users WHERE id=?", (user_id,))
            return self._public(row)

    def cancel_account(self, user_id: str, password: str) -> dict:
        """账号自行注销：校验密码后将账号停用并删除其全部登录会话（超级管理员不可注销）。"""
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                raise KeyError("用户不存在")
            if row["is_super_admin"]:
                raise ValueError("初始超级管理员不可注销（系统唯一超级管理员）")
            salt = bytes.fromhex(row["password_salt"])
            if not hmac.compare_digest(_hash_password(password or "", salt), row["password_hash"]):
                raise ValueError("密码不正确，无法注销账号")
            conn.execute("UPDATE users SET active=0 WHERE id=?", (user_id,))
            conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            updated = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            return self._public(updated)

    def change_password(self, user_id: str, old_password: str, new_password: str) -> None:
        new_password = self._validate_password(new_password)
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                raise KeyError("用户不存在")
            salt = bytes.fromhex(row["password_salt"])
            if not hmac.compare_digest(_hash_password(old_password or "", salt), row["password_hash"]):
                raise ValueError("当前密码不正确")
            new_salt = secrets.token_bytes(16)
            conn.execute(
                "UPDATE users SET password_hash=?, password_salt=? WHERE id=?",
                (_hash_password(new_password, new_salt), new_salt.hex(), user_id),
            )

    # ------------------------------------------------------------------ 会话
    def create_session(self, user_id: str) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
            conn.execute(
                "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?,?,?,?)",
                (_token_hash(token), user_id, now, now + SESSION_TTL_SECONDS),
            )
        return token

    def get_user_by_token(self, token: str) -> dict | None:
        if not token:
            return None
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ? AND s.expires_at >= ?",
                (_token_hash(token), time.time()),
            ).fetchone()
            if not row:
                return None
            if not row["active"]:
                return None
            return self._public(row)

    def delete_session(self, token: str) -> None:
        if not token:
            return
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


@lru_cache
def get_auth_store() -> AuthStore:
    store = AuthStore(get_settings().store_dir)
    settings = get_settings()
    store.ensure_admin(settings.admin_username, settings.admin_password)
    return store
