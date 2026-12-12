"""
osm_layer.py : OpenStreetMap places (schools, hospitals, ...) from the Overpass API.
"""
import csv
import io
import json
import socket
import threading
import time
from datetime import date, datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import config
from cache import memo

log = config.get_logger("osm")

ENDPOINTS = config.OVERPASS_ENDPOINTS
HEADERS = {"User-Agent": config.USER_AGENT, "Accept": "application/json"}
if not config.CONTACT:
    log.warning("TERRALENS_CONTACT is not set: Overpass asks clients to identify themselves. "
                "Put your e-mail or project page in .env")
MIN_GAP = config.OVERPASS_MIN_GAP
_lock, _last = threading.Lock(), [0.0]
SOURCE = "OpenStreetMap contributors via the Overpass API (ODbL licence)"

CATEGORIES = {
    "Education": ('["amenity"~"^(school|college|university|kindergarten)$"]',),
    "Health": ('["amenity"~"^(hospital|clinic|doctors|pharmacy)$"]',),
    "Worship": ('["amenity"="place_of_worship"]',),
    "Commerce": ('["amenity"~"^(marketplace|bank)$"]', '["shop"~"^(mall|supermarket)$"]'),
    "Tourism": ('["tourism"~"^(hotel|guest_house|attraction|viewpoint|museum)$"]',),
    "Government": ('["amenity"~"^(townhall|police|fire_station|courthouse)$"]',),
}
COLORS = {"Education": "#f4b400", "Health": "#e53935", "Worship": "#1e9e6a",
          "Commerce": "#fb8c00", "Tourism": "#8e44ad", "Government": "#3949ab"}


def _category(tags):
    a, s, t = tags.get("amenity"), tags.get("shop"), tags.get("tourism")
    if a in ("school", "college", "university", "kindergarten"):
        return "Education"
    if a in ("hospital", "clinic", "doctors", "pharmacy"):
        return "Health"
    if a == "place_of_worship":
        return "Worship"
    if a in ("marketplace", "bank") or s in ("mall", "supermarket"):
        return "Commerce"
    if t in ("hotel", "guest_house", "attraction", "viewpoint", "museum"):
        return "Tourism"
    if a in ("townhall", "police", "fire_station", "courthouse"):
        return "Government"
    return None


def _query(bbox, cats, year):
    s, w, n, e = bbox
    head = f"[out:json][timeout:{max(10, config.OVERPASS_TIMEOUT - 20)}]"
    if year is not None:
        head += f'[date:"{year}-12-31T23:59:59Z"]'
    parts = "".join(f"nwr{sel}({s:.5f},{w:.5f},{n:.5f},{e:.5f});" for c in cats for sel in CATEGORIES[c])
    return f"{head};({parts});out center tags 1500;"


def _post(url, query):
    with _lock:
        wait = MIN_GAP - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        try:
            req = Request(url, data=urlencode({"data": query}).encode(), headers=HEADERS)
            with urlopen(req, timeout=config.OVERPASS_TIMEOUT) as r:
                return json.load(r)
        finally:
            _last[0] = time.time()


def describe_error(exc, host=""):
    h = f"{host}: " if host else ""
    if isinstance(exc, HTTPError):
        why = {429: "the server is rate-limiting requests (too many requests)",
               504: "the server timed out (query too heavy or server busy)",
               503: "the server is overloaded or down", 502: "bad gateway (server restarting)",
               400: "the query was rejected (bad request)"}.get(exc.code, "the server returned an error")
        return f"{h}HTTP {exc.code}: {why}"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return f"{h}no answer within {config.OVERPASS_TIMEOUT} s (timeout)"
    if isinstance(exc, URLError):
        return f"{h}network problem ({exc.reason})"
    if isinstance(exc, json.JSONDecodeError):
        return f"{h}the server did not return valid JSON (it is probably overloaded)"
    return f"{h}{type(exc).__name__}: {str(exc)[:100]}"


@memo(ttl=24 * 3600)
def _fetch(bbox, cats, year):
    query, errors = _query(bbox, list(cats), year), []
    for url in ENDPOINTS:
        host = url.split("/")[2]
        for attempt in range(1, config.OVERPASS_RETRIES + 1):
            try:
                data = _post(url, query)
                if "elements" not in data:
                    raise ValueError(str(data.get("remark", "empty answer"))[:120])
                out = []
                for el in data["elements"]:
                    tags = el.get("tags", {})
                    cat = _category(tags)
                    pt = el if "lat" in el else el.get("center")
                    if cat is None or cat not in cats or not pt:
                        continue
                    out.append({"id": f"{el['type'][0]}{el['id']}", "name": tags.get("name") or tags.get("name:en") or "",
                                "cat": cat, "lat": pt["lat"], "lon": pt["lon"]})
                log.info("Overpass %s answered: %d places", host, len(out))
                return {"items": out, "retrieved_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat()}
            except HTTPError as e:
                errors.append(describe_error(e, host))
                if e.code == 429 and attempt < config.OVERPASS_RETRIES:
                    try:
                        time.sleep(min(int(e.headers.get("Retry-After", "8")), config.OVERPASS_MAX_RETRY_AFTER))
                    except ValueError:
                        time.sleep(8)
                    continue
                break
            except Exception as e:
                errors.append(describe_error(e, host))
                break
    log.warning("all Overpass servers failed: %s", "; ".join(errors[-4:]))
    raise RuntimeError("; ".join(errors[-4:]) or "no answer")


def get_places(bbox, cats, year=None):
    base = {"items": [], "error": None, "status": "empty", "retrieved_at": None, "source": SOURCE}
    if not cats:
        return base
    if year is not None and year >= date.today().year:
        year = None
    try:
        r = _fetch(tuple(round(v, 4) for v in bbox), tuple(sorted(cats)), year)
    except Exception as e:
        return dict(base, error=str(e), status="failed")
    return dict(base, items=r["items"], retrieved_at=r["retrieved_at"], status="ok" if r["items"] else "empty")


def places_to_csv(items):
    extra = [k for k in ("status", "risk") if any(k in i for i in items)]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["osm_id", "name", "category", "latitude", "longitude"] + extra)
    for i in items:
        w.writerow([i["id"], i.get("name", ""), i["cat"], f"{i['lat']:.6f}", f"{i['lon']:.6f}"] + [i.get(k, "") for k in extra])
    return buf.getvalue()
