"""
auth.py : user accounts, password hashing (PBKDF2-HMAC-SHA256) and signed session tokens.

Supports both:
  * Real accounts (register / login / logout / personal API token) backed by SQLite,
  * Demo guest workspace ("demo") when TERRALENS_AUTH_MODE=accounts (default for exhibitions),
  * Strict auth mode when TERRALENS_AUTH_MODE=required (blocks anonymous compute requests).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import config

log = config.get_logger("auth")

USERNAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,38}$")
TOKEN_TTL = 7 * 86400


class AuthStore:
    def __init__(self, db_path: Path | None = None):
        self.db_path = Path(db_path or (config.DATA_DIR / "users.db"))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=20.0, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        return con

    def _init_db(self) -> None:
        with self._lock, self._conn() as con:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    email TEXT NOT NULL DEFAULT '',
                    pw_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'analyst',
                    created_at REAL NOT NULL
                )
                """
            )

    @staticmethod
    def hash_password(password: str, salt: bytes | None = None) -> str:
        salt = salt or os.urandom(16)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
        return f"{salt.hex()}:{dk.hex()}"

    @staticmethod
    def verify_password(password: str, stored: str) -> bool:
        try:
            salt_hex, dk_hex = stored.split(":", 1)
            salt = bytes.fromhex(salt_hex)
            expected = bytes.fromhex(dk_hex)
            actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
            return hmac.compare_digest(actual, expected)
        except Exception:
            return False

    @staticmethod
    def clean_username(raw: str) -> str:
        name = (raw or "").strip()
        if not USERNAME_RE.match(name):
            raise ValueError("Username must be 2-39 characters (letters, numbers, '.', '-', '_').")
        return name.lower()

    def register(self, username: str, password: str, display_name: str = "", email: str = "") -> dict[str, Any]:
        uname = self.clean_username(username)
        if uname == "demo":
            raise ValueError("The 'demo' workspace name is reserved for guest sessions.")
        if not password or len(password) < 6:
            raise ValueError("Password must be at least 6 characters.")
        pw_hash = self.hash_password(password)
        now = time.time()
        disp = (display_name or uname).strip()[:60]
        em = (email or "").strip()[:120]
        with self._lock, self._conn() as con:
            existing = con.execute("SELECT username FROM users WHERE username = ?", (uname,)).fetchone()
            if existing:
                raise ValueError(f"User '{uname}' already exists.")
            con.execute(
                "INSERT INTO users (username, display_name, email, pw_hash, role, created_at) VALUES (?, ?, ?, ?, 'analyst', ?)",
                (uname, disp, em, pw_hash, now),
            )
        return {"username": uname, "display_name": disp, "email": em, "role": "analyst", "created_at": now}

    def authenticate(self, username: str, password: str) -> dict[str, Any] | None:
        try:
            uname = self.clean_username(username)
        except ValueError:
            return None
        with self._lock, self._conn() as con:
            row = con.execute("SELECT * FROM users WHERE username = ?", (uname,)).fetchone()
        if not row or not self.verify_password(password, row["pw_hash"]):
            return None
        return {
            "username": row["username"],
            "display_name": row["display_name"],
            "email": row["email"],
            "role": row["role"],
            "created_at": row["created_at"],
        }

    def get_user(self, username: str) -> dict[str, Any] | None:
        with self._lock, self._conn() as con:
            row = con.execute("SELECT username, display_name, email, role, created_at FROM users WHERE username = ?", (username,)).fetchone()
        return dict(row) if row else None


def sign_token(username: str, role: str = "analyst", ttl: int = TOKEN_TTL) -> str:
    payload = {"u": username, "r": role, "exp": int(time.time()) + ttl, "jti": secrets.token_hex(6)}
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii")
    sig = hmac.new(config.SECRET_KEY.encode("utf-8"), body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_token(token: str) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    try:
        body, sig = token.split(".", 1)
        expected = hmac.new(config.SECRET_KEY.encode("utf-8"), body.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(body.encode("ascii")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None
