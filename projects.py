"""
projects.py : thread-safe local project, history, watchlist and alert storage.

Improvements over v3.1:
  * All reads/writes are protected by an RLock (eliminating concurrent read-modify-write races),
  * Atomic temp-file writes,
  * Watchlist items support automated monitoring thresholds, cadence, baseline snapshots and alert feed.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import config

log = config.get_logger("projects")

PROJ_DIR = Path(os.environ.get("TERRALENS_PROJECTS_DIR", "/tmp/.projects" if os.environ.get("VERCEL") == "1" else config.BASE_DIR / ".projects"))
PROJ_DIR.mkdir(parents=True, exist_ok=True)
_LOCK = threading.RLock()


def _user_file(user: str = "demo") -> Path:
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in (user or "demo"))[:40]
    return PROJ_DIR / f"{safe}.json"


def _empty(user: str) -> dict[str, Any]:
    return {"user": user, "created": time.time(), "projects": [], "history": [], "watchlist": [], "alerts": []}


def _load(user: str = "demo") -> dict[str, Any]:
    p = _user_file(user)
    if not p.exists():
        return _empty(user)
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        for k in ("projects", "history", "watchlist", "alerts"):
            data.setdefault(k, [])
        return data
    except Exception as e:
        log.warning("Could not read projects for %s: %s", user, e)
        return _empty(user)


def _save(data: dict[str, Any], user: str = "demo") -> None:
    p = _user_file(user)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=p.parent, prefix=p.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_name, p)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def list_projects(user: str = "demo") -> list[dict]:
    with _LOCK:
        return _load(user)["projects"]


def list_history(user: str = "demo", limit: int = 50) -> list[dict]:
    with _LOCK:
        return _load(user)["history"][:limit]


def list_watchlist(user: str = "demo") -> list[dict]:
    with _LOCK:
        return _load(user)["watchlist"]


def list_alerts(user: str = "demo", limit: int = 50) -> list[dict]:
    with _LOCK:
        return _load(user)["alerts"][:limit]


def save_project(user: str, title: str, tool: str, params: dict, result_summary: dict | None = None,
                 job_id: str | None = None, notes: str = "") -> dict:
    with _LOCK:
        data = _load(user)
        pid = uuid.uuid4().hex[:10]
        now = time.time()
        entry = {
            "id": pid,
            "title": title or f"{tool} analysis",
            "tool": tool,
            "params": params,
            "summary": result_summary or {},
            "job_id": job_id,
            "notes": notes,
            "saved_at": now,
            "updated_at": now,
        }
        data["projects"].insert(0, entry)
        data["projects"] = data["projects"][:100]
        _save(data, user)
        log.info("project %s saved for %s", pid, user)
        return entry


def update_project_notes(user: str, pid: str, notes: str, title: str | None = None) -> dict | None:
    with _LOCK:
        data = _load(user)
        for p in data["projects"]:
            if p.get("id") == pid:
                p["notes"] = notes
                if title:
                    p["title"] = title
                p["updated_at"] = time.time()
                _save(data, user)
                return p
        return None


def delete_project(user: str, pid: str) -> bool:
    with _LOCK:
        data = _load(user)
        before = len(data["projects"])
        data["projects"] = [p for p in data["projects"] if p.get("id") != pid]
        if len(data["projects"]) == before:
            return False
        _save(data, user)
        return True


def add_history(user: str, tool: str, params: dict, status: str = "done",
                job_id: str | None = None, summary: dict | None = None) -> dict:
    with _LOCK:
        data = _load(user)
        entry = {
            "id": uuid.uuid4().hex[:10],
            "tool": tool,
            "params": params,
            "status": status,
            "job_id": job_id,
            "summary": summary or {},
            "at": time.time(),
        }
        data["history"].insert(0, entry)
        data["history"] = data["history"][:200]
        _save(data, user)
        return entry


def add_watch(user: str, name: str, lat: float, lon: float, radius: float = 5.0,
              tools: list | None = None, notes: str = "", rules: dict | None = None,
              cadence: str = "weekly", polygon: dict | None = None) -> dict:
    with _LOCK:
        data = _load(user)
        for w in data["watchlist"]:
            if abs(w["lat"] - lat) < 0.001 and abs(w["lon"] - lon) < 0.001 and abs(w.get("radius", 5) - radius) < 0.1:
                if rules is not None:
                    w["rules"] = rules
                if cadence:
                    w["cadence"] = cadence
                _save(data, user)
                return w
        entry = {
            "id": uuid.uuid4().hex[:10],
            "name": name or f"{lat:.3f}, {lon:.3f}",
            "lat": lat,
            "lon": lon,
            "radius": radius,
            "polygon": polygon,
            "tools": tools or ["change", "hazard"],
            "notes": notes,
            "cadence": cadence if cadence in ("daily", "weekly", "manual") else "weekly",
            "rules": rules or {
                "ndvi_drop_pct": 10.0,
                "water_change_pct": 15.0,
                "glacier_loss_pct": 5.0,
                "aqi_threshold": 150,
            },
            "added_at": time.time(),
            "last_check": None,
            "last_result": None,
            "baseline": None,
        }
        data["watchlist"].insert(0, entry)
        data["watchlist"] = data["watchlist"][:50]
        _save(data, user)
        return entry


def remove_watch(user: str, wid: str) -> bool:
    with _LOCK:
        data = _load(user)
        before = len(data["watchlist"])
        data["watchlist"] = [w for w in data["watchlist"] if w.get("id") != wid]
        if len(data["watchlist"]) == before:
            return False
        _save(data, user)
        return True


def update_watch_check(user: str, wid: str, result_summary: dict | None = None,
                       alerts_triggered: list[dict] | None = None) -> dict | None:
    with _LOCK:
        data = _load(user)
        for w in data["watchlist"]:
            if w.get("id") == wid:
                w["last_check"] = time.time()
                if result_summary is not None:
                    if w.get("baseline") is None:
                        w["baseline"] = result_summary
                    w["last_result"] = result_summary
                if alerts_triggered:
                    for al in alerts_triggered:
                        data["alerts"].insert(0, al)
                    data["alerts"] = data["alerts"][:200]
                _save(data, user)
                return w
        return None


def mark_alerts_read(user: str, alert_id: str | None = None) -> int:
    with _LOCK:
        data = _load(user)
        changed = 0
        for a in data["alerts"]:
            if alert_id is None or a.get("id") == alert_id:
                if not a.get("read"):
                    a["read"] = True
                    changed += 1
        if changed:
            _save(data, user)
        return changed


def all_users_with_data() -> list[str]:
    with _LOCK:
        return [p.stem for p in PROJ_DIR.glob("*.json")]


def workspace_summary(user: str = "demo") -> dict[str, Any]:
    with _LOCK:
        data = _load(user)
        unread = sum(1 for a in data["alerts"] if not a.get("read"))
        return {
            "user": data.get("user", user),
            "project_count": len(data["projects"]),
            "history_count": len(data["history"]),
            "watch_count": len(data["watchlist"]),
            "unread_alerts": unread,
            "projects": data["projects"][:20],
            "history": data["history"][:30],
            "watchlist": data["watchlist"],
            "alerts": data["alerts"][:30],
        }
