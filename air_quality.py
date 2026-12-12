"""
air_quality.py : air quality for a city from the free Open-Meteo Air Quality API.

DATA KIND: the numbers are MODELLED by the Copernicus Atmosphere Monitoring Service (CAMS global model,
about 45 km grid), not measured by a monitor. Data exists from August 2022 onward; for earlier years the website uses
Sentinel-5P satellite maps instead (see gee_core.s5p_*).

Daily AQI: the US EPA daily AQI is NOT the average of hourly AQI values. For each day we take the pollutant
concentrations the EPA averaging times ask for (PM2.5 and PM10 24-hour mean, ozone and CO highest 8-hour mean, NO2 and
SO2 highest 1-hour value), convert each to a sub-index with the EPA breakpoints, and the daily AQI is the highest
sub-index. The Open-Meteo hourly AQI is still kept (key 'us_aqi_hourly_mean') for comparison.
"""
import json
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import config
from cache import memo

URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
HEADERS = {"User-Agent": config.USER_AGENT}
FIRST_DATE = date(2022, 8, 1)
VARS = ["us_aqi", "pm2_5", "pm10", "nitrogen_dioxide", "ozone", "sulphur_dioxide", "carbon_monoxide"]
POLLUTANTS = [v for v in VARS if v != "us_aqi"]
MIN_HOURS_FOR_DAY = 18          # a day needs at least 18 of 24 valid hours (75 %)
MIN_DAYS_FOR_MONTH = 7          # a monthly average needs at least 7 valid days

SOURCE = {"name": "Open-Meteo Air Quality API", "model": "CAMS global atmospheric composition (ECMWF / Copernicus)",
          "kind": "modelled (not a ground measurement)", "resolution": "about 45 km", "url": "https://open-meteo.com"}
METHOD = {
    "daily": "Daily AQI = highest EPA sub-index of the day (PM2.5/PM10 24-h mean, O3 and CO highest 8-h mean, NO2 and SO2 "
             f"highest 1-h value). A day needs at least {MIN_HOURS_FOR_DAY} valid hours.",
    "monthly": f"Monthly value = mean of the valid daily values of that month (at least {MIN_DAYS_FOR_MONTH} days needed).",
    "yearly": "Yearly value = mean of all valid daily values (a mean of daily AQI, not the AQI of the mean concentration).",
    "units": "Concentrations in ug/m3 (CO in ug/m3). AQI has no unit.",
    "breakpoints": "US EPA AQI breakpoints, PM2.5 as revised in 2024. Ozone/NO2/SO2/CO are converted from ug/m3 to ppb/ppm at 25 C.",
}

AQI_LEVELS = [(50, "Good", "#2e9e5b"), (100, "Moderate", "#e5c100"), (150, "Unhealthy for sensitive groups", "#f08a24"),
              (200, "Unhealthy", "#d7263d"), (300, "Very unhealthy", "#8e3b9e"), (10 ** 6, "Hazardous", "#7a1f2b")]

BREAKPOINTS = {
    "pm2_5": [(0.0, 9.0, 0, 50), (9.1, 35.4, 51, 100), (35.5, 55.4, 101, 150), (55.5, 125.4, 151, 200),
              (125.5, 225.4, 201, 300), (225.5, 325.4, 301, 400), (325.5, 500.4, 401, 500)],
    "pm10": [(0, 54, 0, 50), (55, 154, 51, 100), (155, 254, 101, 150), (255, 354, 151, 200),
             (355, 424, 201, 300), (425, 504, 301, 400), (505, 604, 401, 500)],
    "ozone": [(0, 54, 0, 50), (55, 70, 51, 100), (71, 85, 101, 150), (86, 105, 151, 200), (106, 200, 201, 300)],
    "nitrogen_dioxide": [(0, 53, 0, 50), (54, 100, 51, 100), (101, 360, 101, 150), (361, 649, 151, 200),
                         (650, 1249, 201, 300), (1250, 1649, 301, 400), (1650, 2049, 401, 500)],
    "sulphur_dioxide": [(0, 35, 0, 50), (36, 75, 51, 100), (76, 185, 101, 150), (186, 304, 151, 200),
                        (305, 604, 201, 300), (605, 804, 301, 400), (805, 1004, 401, 500)],
    "carbon_monoxide": [(0, 4.4, 0, 50), (4.5, 9.4, 51, 100), (9.5, 12.4, 101, 150), (12.5, 15.4, 151, 200),
                        (15.5, 30.4, 201, 300), (30.5, 40.4, 301, 400), (40.5, 50.4, 401, 500)],
}
UNIT_FACTOR = {"pm2_5": 1.0, "pm10": 1.0, "ozone": 24.45 / 48.00, "nitrogen_dioxide": 24.45 / 46.01,
               "sulphur_dioxide": 24.45 / 64.07, "carbon_monoxide": 24.45 / 28.01 / 1000}
DECIMALS = {"pm2_5": 1, "carbon_monoxide": 1}


def level(v):
    for top, label, color in AQI_LEVELS:
        if v <= top:
            return label, color
    return AQI_LEVELS[-1][1:]


def _trunc(x, decimals):
    f = 10 ** decimals
    return int(x * f + 1e-9) / f


def sub_index(pollutant, conc_ugm3):
    """EPA sub-index (0-500) of one pollutant for a concentration in ug/m3 (already averaged as the EPA requires)."""
    if conc_ugm3 is None or conc_ugm3 < 0:
        return None
    c = _trunc(conc_ugm3 * UNIT_FACTOR[pollutant], DECIMALS.get(pollutant, 0))
    table = BREAKPOINTS[pollutant]
    for lo, hi, ilo, ihi in table:
        if c <= hi:
            c = max(c, lo)
            return round((ihi - ilo) / (hi - lo) * (c - lo) + ilo)
    return table[-1][3]


def _valid(xs):
    return [x for x in xs if x is not None]


def _mean(xs):
    xs = _valid(xs)
    return sum(xs) / len(xs) if xs else None


def _rolling8_max(xs, min_valid=6):
    best = None
    for i in range(0, len(xs) - 7):
        w = _valid(xs[i:i + 8])
        if len(w) >= min_valid:
            m = sum(w) / len(w)
            best = m if best is None else max(best, m)
    return best


def daily_aqi(hours):
    """hours = {pollutant: [24 hourly values or None]} -> (aqi, dominant pollutant, {sub-indices}) or (None, None, {})."""
    conc = {}
    for p in ("pm2_5", "pm10"):
        v = _valid(hours.get(p, []))
        conc[p] = sum(v) / len(v) if len(v) >= MIN_HOURS_FOR_DAY else None
    for p in ("ozone", "carbon_monoxide"):
        h = hours.get(p, [])
        conc[p] = _rolling8_max(h) if len(_valid(h)) >= MIN_HOURS_FOR_DAY else None
    for p in ("nitrogen_dioxide", "sulphur_dioxide"):
        v = _valid(hours.get(p, []))
        conc[p] = max(v) if len(v) >= MIN_HOURS_FOR_DAY else None
    subs = {p: sub_index(p, c) for p, c in conc.items() if c is not None}
    if not subs:
        return None, None, {}
    dom = max(subs, key=subs.get)
    return subs[dom], dom, subs


def _get(params):
    req = Request(f"{URL}?{urlencode(params)}", headers=HEADERS)
    with urlopen(req, timeout=config.AIR_TIMEOUT) as r:
        return json.load(r)


def _utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _ttl(a, k):
    return 3 * 3600 if a[2] >= date.today().year else 30 * 86400


@memo(ttl=_ttl)
def daily(lat, lon, year):
    """Daily values for one calendar year (or the part that exists). Missing hours are counted, never filled in."""
    start, end = max(date(year, 1, 1), FIRST_DATE), min(date(year, 12, 31), date.today())
    if start > end:
        return None
    d = _get({"latitude": round(lat, 3), "longitude": round(lon, 3), "start_date": start.isoformat(),
              "end_date": end.isoformat(), "hourly": ",".join(VARS), "timezone": "auto"})
    h = d["hourly"]
    by_day = {}
    for i, t in enumerate(h["time"]):
        row = by_day.setdefault(t[:10], {v: [] for v in VARS})
        for v in VARS:
            row[v].append(h[v][i])
    days, total_h, missing_h = {}, 0, 0
    for day, row in by_day.items():
        total_h += len(row["pm2_5"]) * len(POLLUTANTS)
        missing_h += sum(x is None for p in POLLUTANTS for x in row[p])
        aqi, dom, subs = daily_aqi(row)
        if aqi is None:
            continue
        rec = {p: (_mean(row[p]) if len(_valid(row[p])) >= MIN_HOURS_FOR_DAY else None) for p in POLLUTANTS}
        rec.update(us_aqi=aqi, dominant=dom, us_aqi_hourly_mean=_mean(row["us_aqi"]), valid_hours=len(_valid(row["pm2_5"])))
        days[day] = rec
    return {"days": days, "start": start.isoformat(), "end": end.isoformat(), "hours_total": total_h,
            "hours_missing": missing_h, "retrieved_at": _utc_now()}


@memo(ttl=_ttl)
def year_summary(lat, lon, year):
    """Daily / monthly AQI, PM2.5 and gases for one calendar year (or the part of it that exists)."""
    raw = daily(lat, lon, year)
    if not raw or not raw["days"]:
        return None
    days = raw["days"]
    months = []
    for m in range(1, 13):
        rows = [v for k, v in days.items() if int(k[5:7]) == m]
        if len(rows) < MIN_DAYS_FOR_MONTH:
            months.append(None)
        else:
            mo = {v: _mean([r[v] for r in rows]) for v in VARS}
            mo["days"] = len(rows)
            months.append(mo)
    cats = {label: 0 for _, label, _ in AQI_LEVELS}
    dom = {}
    for v in days.values():
        cats[level(v["us_aqi"])[0]] += 1
        dom[v["dominant"]] = dom.get(v["dominant"], 0) + 1
    worst = max(days.items(), key=lambda kv: kv[1]["us_aqi"])
    expected = (date.fromisoformat(raw["end"]) - date.fromisoformat(raw["start"])).days + 1
    cur = date.fromisoformat(raw["end"]) >= date.today() - timedelta(days=1) and year >= date.today().year
    return {"year": year, "days": len(days), "start": raw["start"], "end": raw["end"],
            "mean": {v: _mean([r[v] for r in days.values()]) for v in VARS},
            "months": months, "categories": cats, "dominant_pollutant": dom,
            "worst_day": worst[0], "worst_aqi": worst[1]["us_aqi"],
            "coverage": {"days_expected": expected, "days_valid": len(days), "days_pct": 100.0 * len(days) / expected,
                         "hours_missing": raw["hours_missing"], "hours_total": raw["hours_total"],
                         "missing_pct": 100.0 * raw["hours_missing"] / raw["hours_total"] if raw["hours_total"] else None},
            "meta": {**SOURCE, "retrieved_at": raw["retrieved_at"], "method": METHOD,
                     "data_kind": "historical model data" + (" (current year, not final)" if cur else "")}}


@memo(ttl=1800)
def now(lat, lon):
    """Air quality right now: a CURRENT MODEL ESTIMATE (hourly-style AQI), not an observation."""
    d = _get({"latitude": round(lat, 3), "longitude": round(lon, 3), "timezone": "auto",
              "current": ",".join(VARS)})
    c = d.get("current", {})
    return {"time": c.get("time"), **{v: c.get(v) for v in VARS},
            "meta": {**SOURCE, "retrieved_at": _utc_now(), "data_kind": "current model estimate"}}


@memo(ttl=1800)
def seven_days(lat, lon):
    """Hourly US AQI of the last 3 days (recent model data) and the next 2 days (FORECAST), each hour labelled."""
    d = _get({"latitude": round(lat, 3), "longitude": round(lon, 3), "timezone": "auto", "hourly": "us_aqi",
              "past_days": 3, "forecast_days": 2})
    local_now = (datetime.now(timezone.utc) + timedelta(seconds=d.get("utc_offset_seconds", 0))).strftime("%Y-%m-%dT%H:00")
    times = d["hourly"]["time"]
    return {"times": times, "us_aqi": d["hourly"]["us_aqi"],
            "kind": ["forecast" if t > local_now else "recent" for t in times],
            "meta": {**SOURCE, "retrieved_at": _utc_now()}}
