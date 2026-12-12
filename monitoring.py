"""
monitoring.py : automated watchlist evaluation, change threshold detection and alert dispatch.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from urllib.request import Request, urlopen

import config
import projects as proj

log = config.get_logger("monitoring")


def _parse_float(s: str) -> float | None:
    if s is None:
        return None
    m = re.search(r"[-+]?\d+(?:,\d+)*(?:\.\d+)?", str(s))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def extract_metrics(result: dict) -> dict[str, float]:
    """Extract comparable scalar metrics from a finished TerraLens result dictionary."""
    metrics: dict[str, float] = {}
    for sec in result.get("sections", []):
        sid = sec.get("id", "")
        for k in sec.get("kpis", []):
            lab = (k.get("label") or "").lower()
            val = _parse_float(k.get("value"))
            if val is None:
                continue
            if sid.startswith("ndvi") and "became less green" in lab:
                metrics["ndvi_loss_pct"] = val
            elif sid.startswith("ndvi") and "mean ndvi" in lab:
                metrics["mean_ndvi_latest"] = val
            elif (sid.startswith("water") or sid.startswith("extent")) and lab == "change":
                metrics["water_change_pct"] = val
            elif sid == "glacier" and "ice lost" in lab:
                metrics["glacier_loss_pct"] = val
            elif sid == "aqi" and "average of daily aqi" in lab:
                metrics["aqi_latest"] = val
            elif sid == "aqi" and "air quality now" in lab:
                metrics["aqi_now"] = val
    return metrics


def evaluate_watch(watch: dict, metrics: dict[str, float]) -> list[dict]:
    """Compare extracted metrics against watchlist rules and return triggered alert dicts."""
    rules = watch.get("rules") or {}
    now = time.time()
    alerts = []

    def add(metric_key: str, severity: str, title: str, detail: str):
        alerts.append({
            "id": uuid.uuid4().hex[:10],
            "watch_id": watch["id"],
            "watch_name": watch.get("name", ""),
            "metric": metric_key,
            "severity": severity,
            "title": title,
            "detail": detail,
            "at": now,
            "read": False,
        })

    ndvi_drop_lim = float(rules.get("ndvi_drop_pct", 10.0))
    if "ndvi_loss_pct" in metrics and metrics["ndvi_loss_pct"] >= ndvi_drop_lim:
        add("ndvi_loss_pct", "warning", "Vegetation loss exceeded threshold",
            f"Vegetation loss of {metrics['ndvi_loss_pct']:.1f}% exceeded {ndvi_drop_lim:.1f}% limit at {watch['name']}.")

    water_lim = float(rules.get("water_change_pct", 15.0))
    if "water_change_pct" in metrics and abs(metrics["water_change_pct"]) >= water_lim:
        add("water_change_pct", "warning", "Significant surface water change",
            f"Water extent changed by {metrics['water_change_pct']:+.1f}% (threshold +/-{water_lim:.1f}%) at {watch['name']}.")

    glacier_lim = float(rules.get("glacier_loss_pct", 5.0))
    if "glacier_loss_pct" in metrics and metrics["glacier_loss_pct"] >= glacier_lim:
        add("glacier_loss_pct", "critical", "Glacier ice loss alert",
            f"Glacier ice loss of {metrics['glacier_loss_pct']:.1f}% exceeded {glacier_lim:.1f}% at {watch['name']}.")

    aqi_lim = float(rules.get("aqi_threshold", 150))
    aqi_val = metrics.get("aqi_now") or metrics.get("aqi_latest")
    if aqi_val is not None and aqi_val >= aqi_lim:
        add("aqi", "critical", "Air quality threshold exceeded",
            f"US AQI {aqi_val:.0f} reached or exceeded {aqi_lim:.0f} at {watch['name']}.")

    return alerts


def dispatch_webhook(alerts: list[dict]) -> bool:
    if not alerts or not config.ALERT_WEBHOOK:
        return False
    payload = json.dumps({"source": "TerraLens Pro", "alerts": alerts}).encode("utf-8")
    try:
        req = Request(config.ALERT_WEBHOOK, data=payload,
                      headers={"Content-Type": "application/json", "User-Agent": config.USER_AGENT})
        with urlopen(req, timeout=10):
            return True
    except Exception as e:
        log.warning("alert webhook failed: %s", e)
        return False


def record_check(user: str, wid: str, result: dict | None = None, summary: dict | None = None) -> dict | None:
    metrics = extract_metrics(result) if result else {}
    watch_list = proj.list_watchlist(user)
    watch = next((w for w in watch_list if w.get("id") == wid), None)
    if not watch:
        return None
    alerts = evaluate_watch(watch, metrics) if metrics else []
    snap = summary or ({"metrics": metrics, "checked_at": time.time()} if metrics else {"note": "Manual check recorded", "at": time.time()})
    updated = proj.update_watch_check(user, wid, snap, alerts)
    if alerts:
        dispatch_webhook(alerts)
    return {"watch": updated, "metrics": metrics, "alerts": alerts}
