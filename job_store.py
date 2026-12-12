"""
job_store.py : persistent background job store for TerraLens Pro.

Replaces the volatile in-memory `JOBS` dictionary so that:
  * jobs survive server restarts,
  * multi-worker Gunicorn deployments share the same job status & results,
  * SQLite (WAL mode) works out of the box with zero external services,
  * Redis is supported automatically when `REDIS_URL` is configured and `redis` is installed.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import config

log = config.get_logger("job_store")


class SQLiteJobStore:
    def __init__(self, db_path: Path | None = None):
        self.db_path = Path(db_path or (config.DATA_DIR / "jobs.db"))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        return con

    def _init_db(self) -> None:
        with self._lock, self._conn() as con:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    tool TEXT NOT NULL,
                    status TEXT NOT NULL,
                    progress REAL NOT NULL DEFAULT 0.0,
                    message TEXT NOT NULL DEFAULT '',
                    params_json TEXT NOT NULL,
                    result_json TEXT,
                    error TEXT,
                    kind TEXT,
                    owner TEXT NOT NULL DEFAULT 'demo',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            con.execute("CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)")

    def create(self, tool: str, params: dict, owner: str = "demo") -> str:
        self.prune()
        jid = uuid.uuid4().hex[:12]
        now = time.time()
        with self._lock, self._conn() as con:
            con.execute(
                """
                INSERT INTO jobs (id, tool, status, progress, message, params_json, owner, created_at, updated_at)
                VALUES (?, ?, 'running', 0.0, 'Queued', ?, ?, ?, ?)
                """,
                (jid, tool, json.dumps(params), owner, now, now),
            )
        return jid

    def get(self, jid: str) -> dict[str, Any] | None:
        with self._lock, self._conn() as con:
            row = con.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
        if not row:
            return None
        return self._row_to_dict(row)

    def update_progress(self, jid: str, progress: float, message: str) -> None:
        now = time.time()
        with self._lock, self._conn() as con:
            row = con.execute("SELECT progress FROM jobs WHERE id = ?", (jid,)).fetchone()
            cur = float(row["progress"]) if row else 0.0
            nxt = max(cur, min(0.98, float(progress)))
            con.execute(
                "UPDATE jobs SET progress = ?, message = ?, updated_at = ? WHERE id = ? AND status = 'running'",
                (nxt, message, now, jid),
            )

    def complete(self, jid: str, result: dict) -> None:
        now = time.time()
        with self._lock, self._conn() as con:
            con.execute(
                """
                UPDATE jobs
                SET status = 'done', progress = 1.0, message = 'Done', result_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (json.dumps(result), now, jid),
            )

    def fail(self, jid: str, error: str, kind: str = "failed") -> None:
        now = time.time()
        with self._lock, self._conn() as con:
            con.execute(
                """
                UPDATE jobs
                SET status = 'error', error = ?, kind = ?, updated_at = ?
                WHERE id = ?
                """,
                (error, kind, now, jid),
            )

    def active_count(self) -> int:
        with self._lock, self._conn() as con:
            row = con.execute("SELECT COUNT(*) AS n FROM jobs WHERE status = 'running'").fetchone()
        return int(row["n"] if row else 0)

    def stats(self) -> dict[str, Any]:
        with self._lock, self._conn() as con:
            rows = con.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status").fetchall()
        counts = {r["status"]: int(r["n"]) for r in rows}
        return {"backend": "sqlite", "counts": counts, "total": sum(counts.values())}

    def prune(self, ttl_seconds: int | None = None) -> int:
        ttl = config.JOB_TTL_SECONDS if ttl_seconds is None else ttl_seconds
        cutoff = time.time() - ttl
        with self._lock, self._conn() as con:
            cur = con.execute("DELETE FROM jobs WHERE created_at < ?", (cutoff,))
            return cur.rowcount

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "tool": row["tool"],
            "status": row["status"],
            "progress": float(row["progress"]),
            "message": row["message"],
            "params": json.loads(row["params_json"]),
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
            "error": row["error"],
            "kind": row["kind"],
            "owner": row["owner"],
            "t": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }


class RedisJobStore:
    """Optional Redis-backed store when scaling horizontally across multiple nodes."""

    def __init__(self, url: str):
        import redis  # type: ignore[import-not-found]
        self._r = redis.from_url(url, decode_responses=True)
        self._prefix = "terralens:job:"

    def _key(self, jid: str) -> str:
        return f"{self._prefix}{jid}"

    def create(self, tool: str, params: dict, owner: str = "demo") -> str:
        jid = uuid.uuid4().hex[:12]
        now = time.time()
        doc = {
            "id": jid, "tool": tool, "status": "running", "progress": 0.0, "message": "Queued",
            "params": params, "result": None, "error": None, "kind": None, "owner": owner,
            "t": now, "updated_at": now,
        }
        self._r.setex(self._key(jid), config.JOB_TTL_SECONDS, json.dumps(doc))
        return jid

    def get(self, jid: str) -> dict[str, Any] | None:
        raw = self._r.get(self._key(jid))
        return json.loads(raw) if raw else None

    def update_progress(self, jid: str, progress: float, message: str) -> None:
        doc = self.get(jid)
        if not doc or doc["status"] != "running":
            return
        doc["progress"] = max(doc["progress"], min(0.98, float(progress)))
        doc["message"] = message
        doc["updated_at"] = time.time()
        self._r.setex(self._key(jid), config.JOB_TTL_SECONDS, json.dumps(doc))

    def complete(self, jid: str, result: dict) -> None:
        doc = self.get(jid)
        if not doc:
            return
        doc.update(status="done", progress=1.0, message="Done", result=result, updated_at=time.time())
        self._r.setex(self._key(jid), config.JOB_TTL_SECONDS, json.dumps(doc))

    def fail(self, jid: str, error: str, kind: str = "failed") -> None:
        doc = self.get(jid)
        if not doc:
            return
        doc.update(status="error", error=error, kind=kind, updated_at=time.time())
        self._r.setex(self._key(jid), config.JOB_TTL_SECONDS, json.dumps(doc))

    def active_count(self) -> int:
        n = 0
        for key in self._r.scan_iter(f"{self._prefix}*"):
            raw = self._r.get(key)
            if raw and json.loads(raw).get("status") == "running":
                n += 1
        return n

    def stats(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for key in self._r.scan_iter(f"{self._prefix}*"):
            raw = self._r.get(key)
            if raw:
                st = json.loads(raw).get("status", "unknown")
                counts[st] = counts.get(st, 0) + 1
        return {"backend": "redis", "counts": counts, "total": sum(counts.values())}

    def prune(self, ttl_seconds: int | None = None) -> int:
        return 0  # Redis TTL expires keys automatically


def build_store() -> SQLiteJobStore | RedisJobStore:
    if config.JOB_STORE == "redis" or config.REDIS_URL:
        try:
            store = RedisJobStore(config.REDIS_URL or "redis://localhost:6379/0")
            log.info("Using Redis job store")
            return store
        except Exception as e:
            log.warning("Redis job store requested but unavailable (%s); falling back to SQLite", e)
    return SQLiteJobStore()
