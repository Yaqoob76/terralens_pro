"""
config.py : every setting in one place, read from environment variables (see .env.example).
Nothing here talks to the network, so it is safe to import anywhere (also in tests).
"""
import logging
import os
import secrets
from logging.handlers import RotatingFileHandler
from pathlib import Path

try:                                    # optional: load a local .env file when python-dotenv is installed
    from dotenv import load_dotenv      # type: ignore[import-not-found]
    load_dotenv()
except ImportError:
    pass


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return int(default)


def _float(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


BASE_DIR = Path(__file__).parent

def _serverless_writable_path(name: str, fallback: Path) -> Path:
    env_value = os.environ.get(name, "").strip()
    if env_value:
        return Path(env_value)
    if os.environ.get("VERCEL") == "1":
        return Path("/tmp") / fallback.name
    return fallback

# --- server & concurrency ---------------------------------------------------
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = _int("PORT", 8000)
WORKERS = max(1, _int("TERRALENS_WORKERS", 4))
MAX_ACTIVE_JOBS = max(1, _int("TERRALENS_MAX_ACTIVE_JOBS", 8))
JOB_TTL_SECONDS = max(60, _int("TERRALENS_JOB_TTL", 7200))

# --- persistent job store ---------------------------------------------------
JOB_STORE = os.environ.get("TERRALENS_JOB_STORE", "sqlite").strip().lower()
REDIS_URL = os.environ.get("REDIS_URL", "").strip()
DATA_DIR = _serverless_writable_path("TERRALENS_DATA_DIR", BASE_DIR / ".data")
DATA_DIR.mkdir(parents=True, exist_ok=True)

# --- security, auth & rate limiting -----------------------------------------
SECRET_KEY = os.environ.get("TERRALENS_SECRET_KEY", "").strip() or secrets.token_hex(32)
AUTH_MODE = os.environ.get("TERRALENS_AUTH_MODE", "accounts").strip().lower()
if AUTH_MODE not in ("accounts", "required"):
    AUTH_MODE = "accounts"
RATE_LIMIT_RPM = max(5, _int("TERRALENS_RATE_LIMIT_RPM", 60))
RATE_LIMIT_COMPUTE_RPM = max(1, _int("TERRALENS_RATE_LIMIT_COMPUTE_RPM", 12))
EE_DAILY_QUOTA = max(10, _int("TERRALENS_EE_DAILY_QUOTA", 500))

# --- Earth Engine -----------------------------------------------------------
EE_PROJECT = os.environ.get("EE_PROJECT", "steam-airfoil-516216-u0").strip() or "steam-airfoil-516216-u0"

# --- cache ------------------------------------------------------------------
CACHE_DIR = _serverless_writable_path("TERRALENS_CACHE", BASE_DIR / ".cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)
CACHE_MAX_MB = _int("TERRALENS_CACHE_MAX_MB", 1024)
CACHE_MAX_AGE_DAYS = _int("TERRALENS_CACHE_MAX_AGE_DAYS", 30)
CACHE_VERSION = os.environ.get("TERRALENS_CACHE_VERSION", "2026-12-v3.2")
MEM_CACHE_MAX = max(32, _int("TERRALENS_MEM_CACHE_MAX", 512))

# --- external web services --------------------------------------------------
CONTACT = os.environ.get("TERRALENS_CONTACT", "").strip()
USER_AGENT = f"TerraLens/3.2 ({CONTACT or 'contact not configured'})"
OVERPASS_ENDPOINTS = [u.strip() for u in os.environ.get(
    "OVERPASS_ENDPOINTS",
    "https://overpass-api.de/api/interpreter,https://overpass.private.coffee/api/interpreter,"
    "https://overpass.kumi.systems/api/interpreter,https://maps.mail.ru/osm/tools/overpass/api/interpreter",
).split(",") if u.strip()]
OVERPASS_TIMEOUT = _int("OVERPASS_TIMEOUT", 70)
OVERPASS_RETRIES = max(1, _int("OVERPASS_RETRIES", 2))
OVERPASS_MIN_GAP = _float("OVERPASS_MIN_GAP", 2.0)
OVERPASS_MAX_RETRY_AFTER = _int("TERRALENS_OVERPASS_MAX_RETRY_AFTER", _int("OVERPASS_MAX_RETRY_AFTER", 20))
AIR_TIMEOUT = _int("AIR_TIMEOUT", 40)
OPENAQ_API_KEY = os.environ.get("OPENAQ_API_KEY", "").strip()

# --- automated monitoring ---------------------------------------------------
MONITOR_INTERVAL_MIN = max(0, _int("TERRALENS_MONITOR_INTERVAL_MIN", 0))
ALERT_WEBHOOK = os.environ.get("TERRALENS_ALERT_WEBHOOK", "").strip()

# --- logging ----------------------------------------------------------------
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()
LOG_FILE = os.environ.get("TERRALENS_LOG_FILE", "").strip()

_configured = False


def setup_logging():
    """One logging set-up for the whole application (idempotent)."""
    global _configured
    if _configured:
        return logging.getLogger("terralens")
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger("terralens")
    root.setLevel(getattr(logging, LOG_LEVEL, logging.INFO))
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    if LOG_FILE:
        fh = RotatingFileHandler(LOG_FILE, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)
    root.propagate = False
    _configured = True
    return root


def get_logger(name):
    setup_logging()
    return logging.getLogger(f"terralens.{name}")
