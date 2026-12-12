"""
cache.py : bounded disk + memory cache, so a repeated request never hits Earth Engine (or any
web service) twice. Images are stored once on disk and served as /img/<name>.png.
"""
from collections import OrderedDict
import functools
import hashlib
import json
import os
import tempfile
import threading
import time
from datetime import date
from pathlib import Path

import config

log = config.get_logger("cache")

ROOT = Path(config.CACHE_DIR)
VERSION = config.CACHE_VERSION
DATA, IMG, OUT = ROOT / "data" / VERSION, ROOT / "img", ROOT / "out"
for _p in (DATA, IMG, OUT):
    _p.mkdir(parents=True, exist_ok=True)

# expiry classes (seconds)
HISTORICAL, CURRENT_YEAR, LIVE, STATIC = 14 * 86400, 6 * 3600, 1800, 90 * 86400

_mem: OrderedDict = OrderedDict()
_locks, _glock = {}, threading.Lock()
_stats = {"mem_hits": 0, "disk_hits": 0, "misses": 0, "errors": 0, "writes": 0, "evictions": 0, "since": time.time()}
_slock = threading.Lock()


def _count(name):
    with _slock:
        _stats[name] = _stats.get(name, 0) + 1


def _mem_get(key):
    with _glock:
        item = _mem.get(key)
        if item is not None:
            _mem.move_to_end(key)
        return item


def _mem_put(key, ts, val):
    with _glock:
        _mem[key] = (ts, val)
        _mem.move_to_end(key)
        while len(_mem) > config.MEM_CACHE_MAX:
            _mem.popitem(last=False)
            _count("evictions")


def ttl_for(args, kwargs):
    """Past years never change (14 days); the current year is refreshed every 6 hours."""
    nums = [a for a in list(args) + list(kwargs.values())
            if isinstance(a, int) and not isinstance(a, bool) and 1900 < a < 2100]
    return CURRENT_YEAR if nums and max(nums) >= date.today().year else HISTORICAL


def _lock_for(key):
    with _glock:
        if len(_locks) > config.MEM_CACHE_MAX * 4:
            # prune unlocked entries to keep lock dict bounded
            idle = [k for k, lk in _locks.items() if not lk.locked()]
            for k in idle[:len(idle) // 2]:
                _locks.pop(k, None)
        return _locks.setdefault(key, threading.Lock())


def make_key(fn, args, kwargs):
    clean = [round(a, 5) if isinstance(a, float) else a for a in args]
    ident = f"{fn.__module__}.{fn.__qualname__}"
    raw = json.dumps([VERSION, ident, clean, kwargs], sort_keys=True, default=str)
    return hashlib.sha1(raw.encode()).hexdigest()


def _atomic_write(path: Path, data: bytes):
    """Write to a temporary file in the same folder, then rename (atomic on every platform)."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def memo(ttl=ttl_for):
    """Cache a function whose result is JSON-serialisable. Failures are never cached."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            key = make_key(fn, args, kwargs)
            life = ttl(args, kwargs) if callable(ttl) else ttl
            hit = _mem_get(key)
            if hit and time.time() - hit[0] < life:
                _count("mem_hits")
                return hit[1]
            path = DATA / f"{key}.json"
            with _lock_for(key):                 # identical parallel requests run only once
                hit = _mem_get(key)
                if hit and time.time() - hit[0] < life:
                    _count("mem_hits")
                    return hit[1]
                if path.exists() and time.time() - path.stat().st_mtime < life:
                    try:
                        mtime = path.stat().st_mtime
                        val = json.loads(path.read_text("utf-8"))["v"]
                        _mem_put(key, mtime, val)
                        _count("disk_hits")
                        return val
                    except Exception as e:       # corrupt file: ignore it and recompute
                        _count("errors")
                        log.warning("unreadable cache file %s (%s); recomputing", path.name, e)
                _count("misses")
                val = fn(*args, **kwargs)
                try:
                    _atomic_write(path, json.dumps({"v": val}).encode("utf-8"))
                    _count("writes")
                except Exception as e:
                    _count("errors")
                    log.warning("could not write cache file %s: %s", path.name, e)
                _mem_put(key, time.time(), val)
                return val
        return wrapper
    return deco


def save_png(data: bytes) -> str:
    name = hashlib.sha1(data).hexdigest()[:20] + ".png"
    p = IMG / name
    if not p.exists():
        _atomic_write(p, data)
    return f"/img/{name}"


def img_path(url: str) -> Path:
    return IMG / url.rsplit("/", 1)[-1]


def save_output(data: bytes, suffix: str, stem=None) -> str:
    """Store a generated file (video, report, export) in the output folder; returns its /media/ URL."""
    name = f"{stem or hashlib.sha1(data).hexdigest()[:16]}{suffix}"
    _atomic_write(OUT / name, data)
    return f"/media/{name}"


# ----------------------------------------------------------------------
# monitoring and housekeeping
# ----------------------------------------------------------------------
def _files(folders=None):
    for folder in folders or (ROOT / "data", IMG, OUT):
        if not folder.exists():
            continue
        for f in folder.rglob("*"):
            if f.is_file():
                yield f


def disk_usage():
    total, count = 0, 0
    for f in _files():
        try:
            total += f.stat().st_size
            count += 1
        except OSError:
            pass
    return {"bytes": total, "mb": round(total / 1e6, 2), "files": count, "limit_mb": config.CACHE_MAX_MB}


def stats():
    with _slock:
        s = dict(_stats)
    asked = s["mem_hits"] + s["disk_hits"] + s["misses"]
    with _glock:
        mem_len = len(_mem)
    s.update(version=VERSION, hit_rate=round((s["mem_hits"] + s["disk_hits"]) / asked, 3) if asked else None,
             memory_entries=mem_len, memory_limit=config.MEM_CACHE_MAX,
             uptime_s=int(time.time() - s["since"]), disk=disk_usage())
    return s


def prune(days=None, max_mb=None):
    """Remove (1) folders of old cache versions, (2) files older than `days`, (3) the oldest files while the cache
    is bigger than `max_mb`, and (4) expired in-memory entries."""
    days = config.CACHE_MAX_AGE_DAYS if days is None else days
    max_mb = config.CACHE_MAX_MB if max_mb is None else max_mb
    removed = 0
    for d in (ROOT / "data").iterdir() if (ROOT / "data").exists() else []:
        if d.is_dir() and d.name != VERSION:
            for f in d.rglob("*"):
                if f.is_file():
                    f.unlink(missing_ok=True)
                    removed += 1
            try:
                for sub in sorted(d.rglob("*"), reverse=True):
                    sub.rmdir() if sub.is_dir() else None
                d.rmdir()
            except OSError:
                pass
        elif d.is_file():
            d.unlink(missing_ok=True)
            removed += 1
    cutoff = time.time() - days * 86400
    keep = []
    for f in _files():
        try:
            st = f.stat()
        except OSError:
            continue
        if f.suffix == ".tmp" or st.st_mtime < cutoff:
            f.unlink(missing_ok=True)
            removed += 1
        else:
            keep.append((st.st_mtime, st.st_size, f))
    total, limit = sum(k[1] for k in keep), max_mb * 1e6
    for _, size, f in sorted(keep):
        if total <= limit:
            break
        f.unlink(missing_ok=True)
        total -= size
        removed += 1
    with _glock:
        stale = [k for k, (ts, _) in _mem.items() if ts < cutoff]
        for k in stale:
            _mem.pop(k, None)
    if removed:
        log.info("cache cleanup removed %d files; now %.1f MB", removed, total / 1e6)
    return removed
