"""
validation.py : Scientific Validation.

Every number returned here comes from a real comparison with an INDEPENDENT reference dataset.
Includes 95% confidence margins for sampled/pixel overall accuracy and supports custom polygon AOIs.
"""
import json
import math
from datetime import date, timedelta
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import config

log = config.get_logger("validation")


# ----------------------------------------------------------------------
# metrics (pure Python)
# ----------------------------------------------------------------------
def wilson_ci95(p: float, n: int) -> float:
    """95% half-width confidence margin around a proportion p over n observations."""
    if n <= 0:
        return 0.0
    z = 1.96
    return z * math.sqrt((p * (1.0 - p)) / n + (z * z) / (4.0 * n * n)) / (1.0 + (z * z) / n)


def classification_metrics(matrix, labels):
    """matrix[i][j] = pixels whose reference class is i and map class is j."""
    n = len(labels)
    if len(matrix) != n or any(len(r) != n for r in matrix):
        raise ValueError("matrix and labels do not match")
    total = sum(sum(r) for r in matrix)
    if total == 0:
        raise ValueError("empty confusion matrix: no pixels were compared")
    row = [sum(r) for r in matrix]
    col = [sum(matrix[i][j] for i in range(n)) for j in range(n)]
    diag = [matrix[i][i] for i in range(n)]
    pa = [d / row[i] if row[i] else None for i, d in enumerate(diag)]
    ua = [d / col[i] if col[i] else None for i, d in enumerate(diag)]
    f1 = [None if p is None or u is None or (p + u) == 0 else 2 * p * u / (p + u) for p, u in zip(pa, ua)]
    oa = sum(diag) / total
    pe = sum(row[i] * col[i] for i in range(n)) / total ** 2
    kappa = None if pe == 1 else (oa - pe) / (1 - pe)
    return {
        "labels": list(labels),
        "matrix": [list(map(int, r)) for r in matrix],
        "total": int(total),
        "overall_accuracy": oa,
        "overall_ci95": wilson_ci95(oa, total),
        "kappa": kappa,
        "classes": [
            {
                "label": labels[i],
                "reference_pixels": int(row[i]),
                "mapped_pixels": int(col[i]),
                "producers_accuracy": pa[i],
                "users_accuracy": ua[i],
                "f1": f1[i],
            }
            for i in range(n)
        ],
    }


def continuous_metrics(pairs):
    """pairs = [(reference, estimate), ...]. MAE, RMSE, bias and Pearson r."""
    pts = [(float(a), float(b)) for a, b in pairs if a is not None and b is not None
           and not math.isnan(a) and not math.isnan(b)]
    n = len(pts)
    if n == 0:
        raise ValueError("no paired values to compare")
    err = [b - a for a, b in pts]
    mae = sum(abs(e) for e in err) / n
    rmse = math.sqrt(sum(e * e for e in err) / n)
    ma, mb = sum(a for a, _ in pts) / n, sum(b for _, b in pts) / n
    va, vb = sum((a - ma) ** 2 for a, _ in pts), sum((b - mb) ** 2 for _, b in pts)
    r = None if n < 3 or va == 0 or vb == 0 else sum((a - ma) * (b - mb) for a, b in pts) / math.sqrt(va * vb)
    return {"n": n, "mae": mae, "rmse": rmse, "bias": sum(err) / n, "r": r,
            "reference_mean": ma, "estimate_mean": mb}


def matrix_from_histogram(hist, n=2):
    m = [[0] * n for _ in range(n)]
    for k, v in (hist or {}).items():
        k = int(float(k))
        if 0 <= k < n * n:
            m[k // n][k % n] = int(round(v))
    return m


def unavailable(analysis, reason, reference=None):
    return {"analysis": analysis, "available": False, "reason": reason, "reference": reference}


def _result(analysis, reference, matrix=None, labels=None, scale=None, notes=None, extra=None):
    out = {"analysis": analysis, "available": True, "reference": reference, "scale_m": scale, "notes": notes or []}
    if matrix is not None:
        out["classification"] = classification_metrics(matrix, labels)
    out.update(extra or {})
    return out


# ----------------------------------------------------------------------
# Earth Engine comparisons
# ----------------------------------------------------------------------
def _gc():
    import gee_core
    return gee_core


def _binary_cm(ref, pred, region, scale):
    import ee  # type: ignore[import-not-found]
    ok = ref.mask().And(pred.mask())
    code = ref.multiply(2).add(pred).updateMask(ok).rename("code")
    h = code.reduceRegion(ee.Reducer.frequencyHistogram(), region, scale, maxPixels=1e9).getInfo()
    return matrix_from_histogram((h or {}).get("code"), 2)


def validate_water(lat, lon, radius_km, year, season="Full Year", source="Auto", min_elev=None, polygon=None):
    import ee  # type: ignore[import-not-found]
    gc = _gc()
    name = "lakes" if min_elev else "water"
    if year > 2021 or year < 1984:
        return unavailable(name, f"The JRC Global Surface Water yearly history covers 1984-2021; {year} has no reference.",
                           "JRC/GSW1_4/YearlyHistory")
    r = gc._composite(lat, lon, radius_km, year, season, source, "water", polygon)
    if r is None:
        return unavailable(name, "No cloud-free satellite imagery for this year, so nothing could be compared.")
    comp, region, n = r
    cls = (ee.ImageCollection("JRC/GSW1_4/YearlyHistory").filter(ee.Filter.eq("year", year)).first()
           .select("waterClass").clip(region))
    ref = cls.gte(2).updateMask(cls.gt(0))
    pred = gc._water_mask(comp)
    if min_elev:
        high = gc._dem().gte(float(min_elev))
        ref, pred = ref.updateMask(high), pred.updateMask(high)
    m = _binary_cm(ref, pred, region, gc.STATS_SCALE)
    if sum(map(sum, m)) == 0:
        return unavailable(name, "No pixels could be compared (no valid pixels" +
                           (f" above {min_elev:.0f} m" if min_elev else "") + ").")
    notes = ["Reference water = 'seasonal' or 'permanent' water in the JRC yearly classification.",
             "JRC water is itself derived from Landsat, so this comparison is with an independent, validated "
             "product and method, not with ground survey."]
    if min_elev:
        notes.append(f"Only pixels above {min_elev:.0f} m were compared (glacial-lake zone).")
    return _result(name, {"name": "JRC Global Surface Water (YearlyHistory)", "dataset": "JRC/GSW1_4/YearlyHistory",
                          "year": year, "resolution_m": 30, "n_scenes": n},
                   m, ["Not water", "Water"], gc.STATS_SCALE, notes)


def validate_ndvi(lat, lon, radius_km, season="Summer", source="Auto", polygon=None):
    import ee  # type: ignore[import-not-found]
    gc = _gc()
    year = 2021
    r = gc._ndvi_image(lat, lon, radius_km, year, season, source, polygon)
    if r is None:
        return unavailable("ndvi", "No cloud-free satellite imagery for 2021 (the year of the reference map).")
    ndvi, _, region, n = r
    wc = ee.ImageCollection("ESA/WorldCover/v200").first().select("Map")
    ref = (wc.eq(10).Or(wc.eq(20)).Or(wc.eq(30)).Or(wc.eq(40))).toInt().updateMask(wc.mask())
    pred = ndvi.gte(0.3).toInt()
    m = _binary_cm(ref, pred, region, gc.STATS_SCALE)
    notes = ["Vegetation reference = ESA WorldCover 2021 classes tree, shrub, grassland and cropland (10 m).",
             "TerraLens 'vegetation' = NDVI >= 0.3 (the 'healthy vegetation' class used in the app)."]
    start, end = gc._dates(year, season)
    extra = {}
    try:
        col = ee.ImageCollection("MODIS/061/MOD13A1").filterDate(start, end).select("NDVI")
        proj = ee.Image(col.first()).projection()
        ref_nd = col.mean().multiply(0.0001).rename("ref").setDefaultProjection(proj)
        ours = ndvi.reduceResolution(ee.Reducer.mean(), maxPixels=2048).reproject(proj).rename("ours")
        fc = ours.addBands(ref_nd).sample(region=region, projection=proj, numPixels=1500, seed=7, dropNulls=True)
        pairs = [(f["properties"]["ref"], f["properties"]["ours"]) for f in fc.getInfo().get("features", [])]
        if len(pairs) >= 10:
            extra["continuous"] = continuous_metrics(pairs)
            extra["continuous"].update(reference="MODIS MOD13A1 v061 NDVI (500 m, mean of the season)",
                                       unit="NDVI units")
        else:
            notes.append(f"MODIS comparison skipped: only {len(pairs)} paired 500 m cells fit in the study area.")
    except Exception as e:
        log.warning("MODIS NDVI comparison failed: %s", e)
        notes.append(f"MODIS comparison failed: {str(e)[:150]}")
    if sum(map(sum, m)) == 0:
        return unavailable("ndvi", "No pixels could be compared.")
    return _result("ndvi", {"name": "ESA WorldCover 2021 (+ MODIS MOD13A1 for continuous NDVI)",
                            "dataset": "ESA/WorldCover/v200", "year": year, "resolution_m": 10, "n_scenes": n},
                   m, ["Not vegetation", "Vegetation"], gc.STATS_SCALE, notes, extra)


def validate_urban(lat, lon, radius_km, polygon=None):
    import ee  # type: ignore[import-not-found]
    gc = _gc()
    region, year = gc._region(lat, lon, radius_km, polygon), 2020
    built = gc._ghsl(gc.GHSL_BUILT, "built_surface", year)
    pred = built.gte(gc.BUILT_CELL_MIN).toInt()
    wc = ee.ImageCollection("ESA/WorldCover/v100").first().select("Map")
    frac = wc.eq(50).toFloat().reduceResolution(ee.Reducer.mean(), maxPixels=512).reproject(built.projection())
    ref = frac.gte(gc.BUILT_CELL_MIN / 10000.0).toInt().updateMask(frac.mask())
    m = _binary_cm(ref, pred, region, 100)
    if sum(map(sum, m)) == 0:
        return unavailable("urban", "No pixels could be compared.")
    notes = ["WorldCover (Sentinel-1/2, 10 m) is the independent reference here; GHSL (100 m) is what the Urban analysis uses.",
             f"A 100 m cell counts as built-up when at least {gc.BUILT_CELL_MIN / 100:.0f} % of it is built."]
    return _result("urban", {"name": "ESA WorldCover 2020 built-up class", "dataset": "ESA/WorldCover/v100",
                             "year": year, "resolution_m": 10}, m, ["Not built-up", "Built-up"], 100, notes)


def validate_glacier(lat, lon, radius_km, year, source="Auto", polygon=None):
    import ee  # type: ignore[import-not-found]
    gc = _gc()
    r = gc._composite(lat, lon, radius_km, year, gc.ICE_SEASON, source, "ice", polygon)
    if r is None:
        return unavailable("glacier", "No cloud-free late-summer imagery for this year.")
    comp, region, n = r
    fc = ee.FeatureCollection("GLIMS/20230607").filterBounds(region)
    o = ee.Dictionary({"n": fc.size()}).getInfo()
    if not o["n"]:
        return unavailable("glacier", "The GLIMS glacier inventory has no outlines inside the study area.",
                           "GLIMS/20230607")
    ref = ee.Image(0).byte().paint(fc, 1).clip(region).updateMask(comp.select("red").mask())
    pred = gc._ice_mask(comp)
    m = _binary_cm(ref, pred, region, gc.STATS_SCALE)
    if sum(map(sum, m)) == 0:
        return unavailable("glacier", "No pixels could be compared.")
    area_ref, area_map = (m[1][0] + m[1][1]) * 900 / 1e6, (m[0][1] + m[1][1]) * 900 / 1e6
    notes = ["GLIMS outlines come from many analysts and dates (mostly 2000-2020), so part of the disagreement is real "
             "glacier change since the outline was drawn.",
             "Areas are pixel counts x 900 m2 and are approximate."]
    return _result("glacier", {"name": "GLIMS glacier outlines", "dataset": "GLIMS/20230607", "year": "various",
                               "n_outlines": o["n"], "n_scenes": n}, m, ["Not glacier", "Glacier"], gc.STATS_SCALE,
                   notes, {"areas": {"reference_km2": area_ref, "terralens_km2": area_map}})


def validate_flood(lat, lon, radius_km, rise, min_zone=1, polygon=None):
    import ee  # type: ignore[import-not-found]
    gc = _gc()
    region = gc._region(lat, lon, radius_km, polygon)
    col = ee.ImageCollection("GLOBAL_FLOOD_DB/MODIS_EVENTS/V1").filterBounds(region)
    info = ee.Dictionary({"n": col.size(), "t0": col.aggregate_min("system:time_start"),
                          "t1": col.aggregate_max("system:time_start")}).getInfo()
    if not info["n"]:
        return unavailable("flood", "No flood event of the Global Flood Database (2000-2018) touches this area.",
                           "GLOBAL_FLOOD_DB/MODIS_EVENTS/V1")
    flooded = col.select("flooded").max().unmask(0)
    perm = col.select("jrc_perm_water").max().unmask(0)
    ref = flooded.gte(1).updateMask(perm.eq(0))
    zone = gc._risk_zone(float(rise))
    pred = zone.gte(int(min_zone)).updateMask(zone.mask())
    m = _binary_cm(ref.clip(region), pred, region, 250)
    if sum(map(sum, m)) == 0:
        return unavailable("flood", "No pixels could be compared.")
    iso = lambda ms: date(1970, 1, 1) + timedelta(milliseconds=ms)
    notes = ["Reference = pixels flooded in at least one recorded event (permanent water excluded), 250 m.",
             f"Prediction = terrain exposure zone {min_zone} or higher for a rise of {rise:g} m."]
    return _result("flood", {"name": "Global Flood Database",
                             "dataset": "GLOBAL_FLOOD_DB/MODIS_EVENTS/V1", "events": info["n"],
                             "first_event": iso(info["t0"]).isoformat(), "last_event": iso(info["t1"]).isoformat(),
                             "resolution_m": 250}, m, ["Not flooded", "Flooded"], 250, notes)


def _openaq(path, params):
    req = Request(f"https://api.openaq.org/v3/{path}?{urlencode(params)}",
                  headers={"X-API-Key": config.OPENAQ_API_KEY, "User-Agent": config.USER_AGENT})
    with urlopen(req, timeout=config.AIR_TIMEOUT) as r:
        return json.load(r)


def validate_air(lat, lon, year, max_km=25):
    import air_quality as aq
    if not config.OPENAQ_API_KEY:
        return unavailable("air", "Ground-monitor validation needs a free OpenAQ API key. Create one at "
                           "https://explore.openaq.org and set OPENAQ_API_KEY. Without it no comparison is made.",
                           "OpenAQ")
    if year < aq.FIRST_DATE.year or (year == aq.FIRST_DATE.year and date.today() < aq.FIRST_DATE):
        return unavailable("air", "Model data starts in August 2022.")
    try:
        locs = _openaq("locations", {"coordinates": f"{lat:.4f},{lon:.4f}", "radius": int(max_km * 1000),
                                     "parameters_id": 2, "limit": 20}).get("results", [])
        best = None
        for loc in locs:
            for sen in loc.get("sensors", []):
                if (sen.get("parameter") or {}).get("name") == "pm25":
                    c = loc.get("coordinates") or {}
                    d = _km(lat, lon, c.get("latitude"), c.get("longitude"))
                    if best is None or d < best[0]:
                        best = (d, loc, sen)
        if best is None:
            return unavailable("air", f"No OpenAQ PM2.5 monitor within {max_km} km.", "OpenAQ")
        dist, loc, sen = best
        start, end = max(date(year, 1, 1), aq.FIRST_DATE), min(date(year, 12, 31), date.today())
        days = _openaq(f"sensors/{sen['id']}/days", {"datetime_from": start.isoformat(), "datetime_to": end.isoformat(),
                                                      "limit": 1000}).get("results", [])
        obs = {}
        for d in days:
            key = ((d.get("period") or {}).get("datetimeFrom") or {}).get("local", "")[:10]
            if key and d.get("value") is not None and d["value"] >= 0:
                obs[key] = d["value"]
        model = (aq.daily(lat, lon, year) or {}).get("days", {})
        pairs = [(obs[k], model[k]["pm2_5"]) for k in obs if k in model and model[k]["pm2_5"] is not None]
        if len(pairs) < 10:
            return unavailable("air", f"Only {len(pairs)} days overlap between the monitor and the model (need 10).", "OpenAQ")
        cm = continuous_metrics(pairs)
    except Exception as e:
        log.warning("OpenAQ validation failed: %s", e)
        return unavailable("air", f"The OpenAQ service could not be used: {str(e)[:200]}", "OpenAQ")
    return _result("air", {"name": "OpenAQ ground monitor", "station": loc.get("name"), "distance_km": round(dist, 1),
                           "dataset": "OpenAQ v3 daily PM2.5", "year": year}, None, None, None,
                   ["Model = CAMS (about 45 km cells) vs one point monitor: street-level pollution makes the monitor "
                    "differ even for a perfect model.",
                    "Positive bias = the model is higher than the monitor."],
                   {"continuous": dict(cm, reference="OpenAQ daily PM2.5 mean", unit="ug/m3")})


def _km(lat1, lon1, lat2, lon2):
    if lat2 is None or lon2 is None:
        return 1e9
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


ANALYSES = {
    "water": "Water detection vs JRC Global Surface Water",
    "ndvi": "Vegetation (NDVI) vs ESA WorldCover and MODIS NDVI",
    "urban": "Built-up land vs ESA WorldCover",
    "glacier": "Glacier mapping vs GLIMS glacier inventory",
    "lakes": "Glacial-lake detection vs JRC Global Surface Water",
    "flood": "Flood exposure screening vs historical flood extents",
    "air": "Air quality (CAMS) vs ground monitors",
}


def run(analysis, p):
    lat, lon, r, y, S, src = p["lat"], p["lon"], p["radius"], p["y2"], p["season"], p["source"]
    poly = p.get("polygon")
    if analysis == "water":
        return validate_water(lat, lon, r, y, S, src, polygon=poly)
    if analysis == "lakes":
        return validate_water(lat, lon, r, y, S, src, min_elev=p.get("elev_min", 3500), polygon=poly)
    if analysis == "ndvi":
        return validate_ndvi(lat, lon, r, S if S in ("Summer", "Winter", "Full Year") else "Summer", src, polygon=poly)
    if analysis == "urban":
        return validate_urban(lat, lon, r, polygon=poly)
    if analysis == "glacier":
        return validate_glacier(lat, lon, r, y, src, polygon=poly)
    if analysis == "flood":
        return validate_flood(lat, lon, r, p.get("rise", 5), polygon=poly)
    if analysis == "air":
        return validate_air(lat, lon, y)
    raise ValueError(f"Unknown validation '{analysis}'")
