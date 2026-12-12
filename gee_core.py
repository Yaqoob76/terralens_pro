"""
gee_core.py : all Google Earth Engine logic (no UI code).

Speed & accuracy design
* every public function is cached on disk (cache.memo) - repeating a request never hits EE twice;
* related numbers (stats + classes + water ...) are fetched with ONE getInfo() call;
* map overlays are transparent PNGs (the browser blends them);
* custom GeoJSON polygons / multipolygons clip and aggregate to the exact AOI when supplied;
* clear-observation count maps (`uncertainty_overlay`) surface spatial data gaps.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import time
from datetime import date, datetime, timedelta, timezone
from urllib.request import urlopen

import ee  # type: ignore[reportMissingImports]
from google.oauth2 import service_account

import config
from cache import OUT, memo, save_png, save_output

PROJECT = config.EE_PROJECT
STATS_SCALE = 30      # metres, comparable for Landsat and Sentinel-2
IMG_DIM = 900

# ----------------------------------------------------------------------
# Satellites
# ----------------------------------------------------------------------
COMMON = ["red", "green", "blue", "nir", "swir1"]
_OLI = ["SR_B4", "SR_B3", "SR_B2", "SR_B5", "SR_B6"]   # Landsat 8/9
_TM = ["SR_B3", "SR_B2", "SR_B1", "SR_B4", "SR_B5"]    # Landsat 4/5/7

SOURCES = {
    "S2": dict(label="Sentinel-2", tag="S2", res=10, id="COPERNICUS/S2_SR_HARMONIZED",
               cloud="CLOUDY_PIXEL_PERCENTAGE"),
    "L9": dict(label="Landsat 9", tag="L9", res=30, bands=_OLI, id="LANDSAT/LC09/C02/T1_L2", cloud="CLOUD_COVER"),
    "L8": dict(label="Landsat 8", tag="L8", res=30, bands=_OLI, id="LANDSAT/LC08/C02/T1_L2", cloud="CLOUD_COVER"),
    "L7": dict(label="Landsat 7", tag="L7", res=30, bands=_TM, id="LANDSAT/LE07/C02/T1_L2", cloud="CLOUD_COVER"),
    "L5": dict(label="Landsat 5", tag="L5", res=30, bands=_TM, id="LANDSAT/LT05/C02/T1_L2", cloud="CLOUD_COVER"),
    "L4": dict(label="Landsat 4", tag="L4", res=30, bands=_TM, id="LANDSAT/LT04/C02/T1_L2", cloud="CLOUD_COVER"),
}
SOURCE_MODES = {"Auto": "Auto (best satellite per year)",
                "Landsat": "Landsat only (consistent, 1984 - today)",
                "S2": "Sentinel-2 only (2017 - today)"}
LANDSAT_FIRST_YEAR, S2_ONLY_FROM, AUTO_S2_FROM = 1984, 2017, 2019

LANDSAT_PLAN = [(2022, ["L8", "L9"]), (2013, ["L8"]), (2012, ["L7"]),
                (1999, ["L5", "L7"]), (1994, ["L5"]), (1982, ["L4", "L5"])]

# ----------------------------------------------------------------------
# Colours / legends
# ----------------------------------------------------------------------
NDVI_MIN, NDVI_MAX = -0.2, 0.8
NDVI_PALETTE = ["#3b82c4", "#d9c7a0", "#f2eec4", "#c2e699", "#78c679", "#238443", "#004529"]
NDVI_CLASSES = [("Water / no vegetation", "< 0", "#4a90c8"), ("Bare land / built-up", "0 - 0.1", "#d9c7a0"),
                ("Sparse vegetation", "0.1 - 0.2", "#ece28a"), ("Moderate vegetation", "0.2 - 0.3", "#b5d96b"),
                ("High vegetation", "0.3 - 0.5", "#52a84f"), ("Dense vegetation", "> 0.5", "#1a6b35")]
CHANGE_CLASSES = [("Major loss", "< -0.20", "#b2182b"), ("Loss", "-0.20 to -0.05", "#f4a582"),
                  ("Stable", "within +/-0.05", "#d0d0d0"), ("Gain", "+0.05 to +0.20", "#a6dba0"),
                  ("Major gain", "> +0.20", "#1b7837")]
WATER_CLASSES = [("Land (no water in either year)", "#d9d9d9"), ("Water lost", "#e8590c"),
                 ("Water gained", "#1864ab"), ("Permanent water", "#74c0fc")]
WATER_MNDWI, WATER_MAX_NIR, WATER_MAX_SLOPE = 0.0, 2500, 12
URBAN_CLASSES = [("Existing built-up (start year)", "#4b4b4b"), ("New built-up (since start year)", "#e03131")]
BUILT_CELL_MIN = 1000
POP_PALETTE = ["#fff7bc", "#fec44f", "#fe9929", "#d95f0e", "#993404", "#4a1500"]
POP_MAX = 5000
GHSL_POP, GHSL_BUILT = "JRC/GHSL/P2023A/GHS_POP", "JRC/GHSL/P2023A/GHS_BUILT_S"

RISK_NAMES = ["Low", "Moderate", "High", "Very high"]
RISK_COLORS = ["#a7c957", "#fcbf49", "#f77f00", "#d7263d"]
CONF_COLORS = ["#d7263d", "#f59e0b", "#0f9d8a"]
ICE_CHANGE_CLASSES = [("No ice", "#000000"), ("Ice lost (melted / retreated)", "#d7263d"),
                      ("Ice gained (advance / new snow)", "#1d4ed8"), ("Stable ice", "#bfe3f5")]
ICE_SEASON, BAND_M = "Late Summer", 250

S5P = {"no2": dict(id="COPERNICUS/S5P/OFFL/L3_NO2", band="tropospheric_NO2_column_number_density",
                   scale=1e6, unit="umol/m2", vmin=0, vmax=200, span=60, label="Tropospheric NO2"),
       "aai": dict(id="COPERNICUS/S5P/OFFL/L3_AER_AI", band="absorbing_aerosol_index",
                   scale=1, unit="index", vmin=-1, vmax=2, span=0.8, label="UV aerosol index (dust and smoke)")}
AQ_PALETTE = ["#1a9850", "#91cf60", "#d9ef8b", "#fee08b", "#fc8d59", "#d73027"]
DIFF_PALETTE = ["#2166ac", "#67a9cf", "#f7f7f7", "#ef8a62", "#b2182b"]


def _p(palette):
    return [c.lstrip("#") for c in palette]


def init_ee():
    proj = config.EE_PROJECT
    if not proj:
        raise RuntimeError(
            "EE_PROJECT is not configured. Copy .env.example to .env and set EE_PROJECT to your "
            "Google Cloud Earth Engine project ID."
        )
    credentials_json = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS_JSON", "").strip()
    if credentials_json:
        service_account_info = json.loads(credentials_json)
        credentials = service_account.Credentials.from_service_account_info(
            service_account_info,
            scopes=[
                "https://www.googleapis.com/auth/earthengine",
                "https://www.googleapis.com/auth/cloud-platform",
            ],
        )
        ee.Initialize(credentials=credentials, project=proj)
        return
    try:
        ee.Initialize(project=proj)
    except Exception as exc:
        raise RuntimeError(
            "Earth Engine credentials are not configured for this environment"
        ) from exc


# ----------------------------------------------------------------------
# Satellite selection & geometry helpers
# ----------------------------------------------------------------------
def first_year(mode):
    return S2_ONLY_FROM if mode == "S2" else LANDSAT_FIRST_YEAR


def plan_for_year(year, mode="Auto"):
    if mode == "S2":
        return ["S2"] if year >= S2_ONLY_FROM else []
    if mode == "Auto" and year >= AUTO_S2_FROM:
        return ["S2"]
    for start, keys in LANDSAT_PLAN:
        if year >= start:
            return keys
    return []


def sensor_label(year, mode="Auto", short=False):
    keys = plan_for_year(year, mode)
    if not keys:
        return "no satellite"
    if short:
        return "+".join(SOURCES[k]["tag"] for k in keys)
    return f"{' + '.join(SOURCES[k]['label'] for k in keys)} ({SOURCES[keys[0]]['res']} m)"


def _poly_coords(polygon):
    if not polygon:
        return []
    t = polygon.get("type")
    if t == "Polygon":
        return polygon.get("coordinates", [[]])[0]
    if t == "MultiPolygon":
        pts = []
        for poly in polygon.get("coordinates", []):
            if poly:
                pts.extend(poly[0])
        return pts
    return []


def poly_key(polygon):
    return None if not polygon else hashlib.sha1(json.dumps(polygon, sort_keys=True).encode()).hexdigest()[:14]


def region_bounds(lat, lon, radius_km, polygon=None):
    """(south, west, north, east) of the custom polygon or study square."""
    pts = _poly_coords(polygon)
    if pts:
        lons = [p[0] for p in pts]
        lats = [p[1] for p in pts]
        return min(lats), min(lons), max(lats), max(lons)
    d = radius_km * 1000.0 / 6378137.0
    dlat = math.degrees(d)
    dlon = math.degrees(math.asin(min(1.0, math.sin(d) / math.cos(math.radians(lat)))))
    return lat - dlat, lon - dlon, lat + dlat, lon + dlon


def _region(lat, lon, radius_km, polygon=None):
    if polygon:
        t = polygon.get("type")
        if t == "Polygon":
            return ee.Geometry.Polygon(polygon["coordinates"], proj=None, geodesic=False)
        if t == "MultiPolygon":
            return ee.Geometry.MultiPolygon(polygon["coordinates"], proj=None, geodesic=False)
    return ee.Geometry.Point([lon, lat]).buffer(radius_km * 1000).bounds()


def _thumb_region(lat, lon, radius_km, polygon=None):
    s, w, n, e = region_bounds(lat, lon, radius_km, polygon)
    return ee.Geometry.Rectangle([w, s, e, n], proj=None, geodesic=False)


def _dates(year, season):
    if season == "Summer":
        return f"{year}-06-01", f"{year}-10-01"
    if season == "Late Summer":
        return f"{year}-08-01", f"{year}-11-01"
    if season == "Winter":
        return f"{year - 1}-12-01", f"{year}-04-01"
    return f"{year}-01-01", f"{year + 1}-01-01"


# ----------------------------------------------------------------------
# Imagery & masking
# ----------------------------------------------------------------------
MASK_PROFILES = {
    "veg":   dict(snow=True,  note="clouds, shadows, cirrus and snow removed (snow is not vegetation)"),
    "water": dict(snow=True,  note="clouds, shadows, cirrus and snow removed (snow/ice gives false water)"),
    "ice":   dict(snow=False, note="clouds, shadows and cirrus removed; snow and ice are kept (they are the target)"),
    "view":  dict(snow=False, note="clouds, shadows and cirrus removed; snow kept for the true-colour picture"),
}
_LS_BAD, _LS_SNOW = 31, 32
_S2_BAD, _S2_SNOW = (1, 3, 8, 9, 10), (11,)


def _prep(key, profile="veg"):
    s = SOURCES[key]
    snow = MASK_PROFILES[profile]["snow"]
    if key == "S2":
        def f(img):
            scl = img.select("SCL")
            bad = ee.Image(0)
            for c in _S2_BAD + (_S2_SNOW if snow else ()):
                bad = bad.Or(scl.eq(c))
            return img.select(["B4", "B3", "B2", "B8", "B11"], COMMON).updateMask(bad.Not())
    else:
        def f(img):
            bad = img.select("QA_PIXEL").bitwiseAnd(_LS_BAD | (_LS_SNOW if snow else 0)).neq(0)
            sr = img.select(s["bands"], COMMON).multiply(0.0000275).add(-0.2).multiply(10000)
            return sr.updateMask(bad.Not())
    return f


def _collection(key, region, start, end):
    s = SOURCES[key]
    return (ee.ImageCollection(s["id"]).filterBounds(region).filterDate(start, end)
            .filter(ee.Filter.lt(s["cloud"], 40)))


@memo()
def _scene_count(lat, lon, radius_km, year, season, source, polygon=None):
    keys = plan_for_year(year, source)
    if not keys:
        return 0
    region, (start, end) = _region(lat, lon, radius_km, polygon), _dates(year, season)
    sizes = [_collection(k, region, start, end).size() for k in keys]
    return int(sum(ee.List(sizes).getInfo()))


def _composite_col(lat, lon, radius_km, year, season, source, profile="veg", polygon=None):
    n = _scene_count(lat, lon, radius_km, year, season, source, polygon)
    if not n:
        return None
    region, (start, end) = _region(lat, lon, radius_km, polygon), _dates(year, season)
    merged = None
    for k in plan_for_year(year, source):
        c = _collection(k, region, start, end).map(_prep(k, profile))
        merged = c if merged is None else merged.merge(c)
    return merged, region, n


def _composite(lat, lon, radius_km, year, season, source, profile="veg", polygon=None):
    r = _composite_col(lat, lon, radius_km, year, season, source, profile, polygon)
    if r is None:
        return None
    merged, region, n = r
    return merged.median().clip(region), region, n


def _rgb_vis(comp):
    return comp.visualize(bands=["red", "green", "blue"], min=0, max=3000)


def _thumb(image, region, tries=3):
    last = None
    for i in range(tries):
        try:
            url = image.getThumbURL({"region": region, "dimensions": IMG_DIM,
                                     "format": "png", "crs": "EPSG:3857"})
            with urlopen(url, timeout=180) as r:
                return r.read()
        except Exception as e:
            last = e
            time.sleep(1 + i)
    raise last


def _png_url(image, region):
    return save_png(_thumb(image, region))


def _dem():
    return ee.Image("USGS/SRTMGL1_003")


def _group_dict(res, key="cls"):
    return {int(g[key]): g["sum"] / 1e6 for g in (res or {}).get("groups", [])}


def _group_server(cls_img, region, scale=STATS_SCALE):
    img = ee.Image.pixelArea().addBands(cls_img)
    return img.reduceRegion(reducer=ee.Reducer.sum().group(groupField=1, groupName="cls"),
                            geometry=region, scale=scale, maxPixels=1e9)


def _list_areas(res, n):
    d = _group_dict(res)
    return [d.get(i, 0.0) for i in range(n)]


# ----------------------------------------------------------------------
# Sensor consistency, image quality & uncertainty map
# ----------------------------------------------------------------------
def _family(key):
    return {"S2": "Sentinel-2 MSI", "L8": "Landsat OLI", "L9": "Landsat OLI"}.get(key, "Landsat TM/ETM+")


def sensor_summary(year, source="Auto"):
    keys = plan_for_year(year, source)
    return {"year": year, "keys": keys, "label": sensor_label(year, source),
            "families": sorted({_family(k) for k in keys}),
            "res_m": min((SOURCES[k]["res"] for k in keys), default=None)}


def comparison_consistency(y1, y2, source="Auto"):
    a, b = sensor_summary(y1, source), sensor_summary(y2, source)
    fa, fb = set(a["families"]), set(b["families"])
    warn, level = [], "none"
    if fa != fb:
        level = "major" if any("Sentinel" in f for f in fa ^ fb) else "minor"
    if level == "major":
        warn.append(f"{y1} uses {a['label']} but {y2} uses {b['label']}: different resolution and sensor. "
                    f"Statistics are computed at {STATS_SCALE} m for both, but part of a difference may come "
                    "from the sensor change, not from the ground. 'Landsat only' mode avoids this.")
    elif level == "minor":
        warn.append("Landsat TM/ETM+ and OLI differ slightly in band response. No cross-sensor harmonisation "
                    "is applied, so treat small changes with caution.")
    if len(a["keys"]) > 1 or len(b["keys"]) > 1:
        warn.append("Some years combine two Landsat satellites in one composite.")
    if ("L7" in a["keys"] and y1 >= 2003) or ("L7" in b["keys"] and y2 >= 2003):
        warn.append("Landsat 7 after 2003 has scan-line gaps (about 22 % of each scene); coverage is lower.")
    return {"level": level, "year1": a, "year2": b, "warnings": warn}


def _iso(ms):
    return None if ms is None else datetime.fromtimestamp(ms / 1000, timezone.utc).date().isoformat()


@memo()
def image_quality(lat, lon, radius_km, year, season, source="Auto", profile="veg", polygon=None):
    keys = plan_for_year(year, source)
    if not keys:
        return None
    region, (start, end) = _region(lat, lon, radius_km, polygon), _dates(year, season)
    cols = {k: _collection(k, region, start, end) for k in keys}
    merged = None
    for k in keys:
        c = cols[k].map(_prep(k, profile))
        merged = c if merged is None else merged.merge(c)
    area = ee.Image.pixelArea()
    clear = area.updateMask(merged.median().select("red").mask())
    per = {k: ee.Dictionary({"n": cols[k].size(), "t0": cols[k].aggregate_min("system:time_start"),
                             "t1": cols[k].aggregate_max("system:time_start"),
                             "cc": cols[k].aggregate_mean(SOURCES[k]["cloud"])}) for k in keys}
    o = ee.Dictionary({
        "per": ee.Dictionary(per),
        "clear": clear.reduceRegion(ee.Reducer.sum(), region, STATS_SCALE, maxPixels=1e9),
        "total": area.reduceRegion(ee.Reducer.sum(), region, STATS_SCALE, maxPixels=1e9)}).getInfo()
    total = (o["total"].get("area") or 0) / 1e6
    clear_km2 = (o["clear"].get("area") or 0) / 1e6
    sats, t0s, t1s, ccs, ws = [], [], [], [], []
    for k in keys:
        d = o["per"][k]
        sats.append({"key": k, "label": SOURCES[k]["label"], "res_m": SOURCES[k]["res"], "scenes": int(d["n"] or 0)})
        if d["n"]:
            t0s.append(d["t0"]); t1s.append(d["t1"]); ccs.append(d["cc"]); ws.append(d["n"])
    n = sum(x["scenes"] for x in sats)
    mean_cc = sum(c * w for c, w in zip(ccs, ws)) / sum(ws) if ws else None
    last_day = (date.fromisoformat(end) - timedelta(days=1)).isoformat()
    return {"satellites": sats, "scenes": n, "resolution_m": min(SOURCES[k]["res"] for k in keys),
            "analysis_scale_m": STATS_SCALE,
            "period": {"requested_start": start, "requested_end": last_day,
                       "first_image": _iso(min(t0s)) if t0s else None, "last_image": _iso(max(t1s)) if t1s else None},
            "mean_scene_cloud_pct": mean_cc,
            "study_area_km2": total, "clear_km2": clear_km2,
            "cloud_free_pct": 100.0 * clear_km2 / total if total else None,
            "profile": profile, "masking": MASK_PROFILES[profile]["note"],
            "scene_filter": "scenes with more than 40 % cloud cover are excluded before masking"}


@memo()
def uncertainty_overlay(lat, lon, radius_km, y1, y2, season, source="Auto", profile="veg", polygon=None):
    """Spatial observation-confidence map: counts minimum clear pixels across y1 & y2.
    0 = gap / no data (red), 1-2 = sparse observations (amber), 3+ = high confidence (teal)."""
    c1 = _composite_col(lat, lon, radius_km, y1, season, source, profile, polygon)
    c2 = _composite_col(lat, lon, radius_km, y2, season, source, profile, polygon)
    if c1 is None or c2 is None:
        return None
    region = c1[1]
    cnt1 = c1[0].select("red").count().unmask(0)
    cnt2 = c2[0].select("red").count().unmask(0)
    mn = cnt1.min(cnt2).clip(region)
    tier = ee.Image(0).where(mn.gte(1), 1).where(mn.gte(3), 2).clip(region)
    tbox = _thumb_region(lat, lon, radius_km, polygon)
    return _png_url(tier.visualize(min=0, max=2, palette=_p(CONF_COLORS)), tbox)


# ----------------------------------------------------------------------
# RGB + NDVI
# ----------------------------------------------------------------------
@memo()
def rgb_layer(lat, lon, radius_km, year, season, source="Auto", polygon=None):
    r = _composite(lat, lon, radius_km, year, season, source, "view", polygon)
    if r is None:
        return None
    comp, _, n = r
    return {"url": _png_url(_rgb_vis(comp), _thumb_region(lat, lon, radius_km, polygon)), "n": n}


def _ndvi_image(lat, lon, radius_km, year, season, source, polygon=None):
    r = _composite(lat, lon, radius_km, year, season, source, "veg", polygon)
    if r is None:
        return None
    comp, region, n = r
    return comp.normalizedDifference(["nir", "red"]).rename("NDVI").clamp(-1, 1), comp, region, n


def _classify(ndvi):
    c = (ee.Image(5).where(ndvi.lt(0.5), 4).where(ndvi.lt(0.3), 3).where(ndvi.lt(0.2), 2)
         .where(ndvi.lt(0.1), 1).where(ndvi.lt(0), 0))
    return c.updateMask(ndvi.mask()).rename("cls")


def _change_classes(diff):
    c = (ee.Image(4).where(diff.lt(0.2), 3).where(diff.lt(0.05), 2)
         .where(diff.lt(-0.05), 1).where(diff.lt(-0.2), 0))
    return c.updateMask(diff.mask()).rename("cls")


@memo()
def ndvi_year(lat, lon, radius_km, year, season, source="Auto", polygon=None):
    r = _ndvi_image(lat, lon, radius_km, year, season, source, polygon)
    if r is None:
        return None
    ndvi, _, region, n = r
    red = (ee.Reducer.mean().combine(ee.Reducer.median(), sharedInputs=True)
           .combine(ee.Reducer.stdDev(), sharedInputs=True))
    out = ee.Dictionary({
        "stats": ndvi.reduceRegion(reducer=red, geometry=region, scale=STATS_SCALE, maxPixels=1e9),
        "areas": _group_server(_classify(ndvi), region)}).getInfo()
    s = out["stats"]
    return {"mean": s.get("NDVI_mean"), "median": s.get("NDVI_median"), "std": s.get("NDVI_stdDev"),
            "areas": _list_areas(out["areas"], len(NDVI_CLASSES)), "n": n}


@memo()
def ndvi_overlay(lat, lon, radius_km, year, season, source="Auto", polygon=None):
    r = _ndvi_image(lat, lon, radius_km, year, season, source, polygon)
    if r is None:
        return None
    ndvi, _, _, _ = r
    return _png_url(ndvi.visualize(min=NDVI_MIN, max=NDVI_MAX, palette=_p(NDVI_PALETTE)),
                    _thumb_region(lat, lon, radius_km, polygon))


def _diff(lat, lon, radius_km, y1, y2, season, source, polygon=None):
    a = _ndvi_image(lat, lon, radius_km, y1, season, source, polygon)
    b = _ndvi_image(lat, lon, radius_km, y2, season, source, polygon)
    if a is None or b is None:
        return None
    return b[0].subtract(a[0]).rename("dNDVI"), b[2]


@memo()
def change_overlay(lat, lon, radius_km, y1, y2, season, source="Auto", polygon=None):
    d = _diff(lat, lon, radius_km, y1, y2, season, source, polygon)
    if d is None:
        return None
    diff, _ = d
    cls = _change_classes(diff)
    top = cls.updateMask(cls.neq(2)).visualize(min=0, max=4, palette=_p([c[2] for c in CHANGE_CLASSES]))
    return _png_url(top, _thumb_region(lat, lon, radius_km, polygon))


@memo()
def change_areas(lat, lon, radius_km, y1, y2, season, source="Auto", polygon=None):
    d = _diff(lat, lon, radius_km, y1, y2, season, source, polygon)
    if d is None:
        return None
    diff, region = d
    return _list_areas(_group_server(_change_classes(diff), region).getInfo(), len(CHANGE_CLASSES))


# ----------------------------------------------------------------------
# Water
# ----------------------------------------------------------------------
def _water_mask(comp):
    mndwi = comp.normalizedDifference(["green", "swir1"])
    slope = ee.Terrain.slope(_dem()).unmask(0)
    w = mndwi.gt(WATER_MNDWI).And(comp.select("nir").lt(WATER_MAX_NIR)).And(slope.lt(WATER_MAX_SLOPE))
    return w.updateMask(mndwi.mask())


def _water_change(lat, lon, radius_km, y1, y2, season, source, polygon=None):
    a = _composite(lat, lon, radius_km, y1, season, source, "water", polygon)
    b = _composite(lat, lon, radius_km, y2, season, source, "water", polygon)
    if a is None or b is None:
        return None
    return _water_mask(a[0]).add(_water_mask(b[0]).multiply(2)).rename("cls"), a[1]


@memo()
def water_year(lat, lon, radius_km, year, season, source="Auto", polygon=None):
    r = _composite(lat, lon, radius_km, year, season, source, "water", polygon)
    if r is None:
        return None
    comp, region, n = r
    w = _water_mask(comp)
    area = ee.Image.pixelArea()
    sums = (area.rename("valid").updateMask(w.mask()).addBands(area.rename("water").updateMask(w))
            .reduceRegion(ee.Reducer.sum(), region, STATS_SCALE, maxPixels=1e9))
    edge = w.And(w.focalMin(1, "square", "pixels").Not())
    lvl = _dem().updateMask(edge).reduceRegion(
        ee.Reducer.median().combine(ee.Reducer.count(), sharedInputs=True), region, 30, maxPixels=1e9)
    o = ee.Dictionary({"sums": sums, "lvl": lvl}).getInfo()
    return {"water_km2": (o["sums"].get("water") or 0) / 1e6, "valid_km2": (o["sums"].get("valid") or 0) / 1e6,
            "level_m": o["lvl"].get("elevation_median"), "level_n": o["lvl"].get("elevation_count") or 0, "n": n}


@memo()
def water_areas(lat, lon, radius_km, y1, y2, season, source="Auto", polygon=None):
    r = _water_change(lat, lon, radius_km, y1, y2, season, source, polygon)
    if r is None:
        return None
    cls, region = r
    return _list_areas(_group_server(cls, region).getInfo(), len(WATER_CLASSES))


@memo()
def water_overlay(lat, lon, radius_km, y1, y2, season, source="Auto", polygon=None):
    r = _water_change(lat, lon, radius_km, y1, y2, season, source, polygon)
    if r is None:
        return None
    cls, _ = r
    top = cls.updateMask(cls.gt(0)).visualize(min=0, max=3, palette=_p([c[1] for c in WATER_CLASSES]))
    return _png_url(top, _thumb_region(lat, lon, radius_km, polygon))


# ----------------------------------------------------------------------
# Built-up land + population (JRC GHSL)
# ----------------------------------------------------------------------
def _ghsl(col_id, band, year):
    y = min(max(year, 1975), 2030)
    lo = (y // 5) * 5
    hi = min(lo + 5, 2030)
    col = ee.ImageCollection(col_id).select(band)

    def at(e):
        return ee.Image(col.filterDate(f"{e}-01-01", f"{e + 1}-01-01").first())

    if hi == lo or y == lo:
        return at(lo)
    f = (y - lo) / 5.0
    return at(lo).multiply(1 - f).add(at(hi).multiply(f))


@memo()
def urban_series(lat, lon, radius_km, y1, y2, polygon=None):
    region = _region(lat, lon, radius_km, polygon)
    years = sorted({y1, y2} | {e for e in range(1975, 2031, 5) if y1 <= e <= y2})
    img = None
    for y in years:
        b = _ghsl(GHSL_BUILT, "built_surface", y).rename(f"b{y}")
        p = _ghsl(GHSL_POP, "population_count", y).rename(f"p{y}")
        img = b.addBands(p) if img is None else img.addBands(b).addBands(p)
    o = ee.Dictionary({"s": img.reduceRegion(ee.Reducer.sum(), region, 100, maxPixels=1e9),
                       "a": region.area(1)}).getInfo()
    return {"area_km2": o["a"] / 1e6,
            "rows": [{"year": y, "built_km2": (o["s"].get(f"b{y}") or 0) / 1e6,
                      "pop": o["s"].get(f"p{y}") or 0} for y in years]}


@memo()
def urban_overlay(lat, lon, radius_km, y1, y2, polygon=None):
    region = _region(lat, lon, radius_km, polygon)
    b1, b2 = _ghsl(GHSL_BUILT, "built_surface", y1), _ghsl(GHSL_BUILT, "built_surface", y2)
    existing = b1.gte(BUILT_CELL_MIN)
    new = b2.gte(BUILT_CELL_MIN).And(existing.Not())
    cls = ee.Image(0).where(existing, 1).where(new, 2).clip(region)
    top = cls.updateMask(cls.gt(0)).visualize(min=1, max=2, palette=_p([c[1] for c in URBAN_CLASSES]))
    return _png_url(top, _thumb_region(lat, lon, radius_km, polygon))


@memo()
def density_overlay(lat, lon, radius_km, year, polygon=None):
    region = _region(lat, lon, radius_km, polygon)
    d = _ghsl(GHSL_POP, "population_count", year).multiply(100).clip(region)
    return _png_url(d.updateMask(d.gt(10)).visualize(min=0, max=POP_MAX, palette=_p(POP_PALETTE)),
                    _thumb_region(lat, lon, radius_km, polygon))


# ----------------------------------------------------------------------
# Glaciers (snow + ice) and elevation
# ----------------------------------------------------------------------
def _ice_mask(comp):
    ndsi = comp.normalizedDifference(["green", "swir1"])
    return ndsi.gt(0.4).And(comp.select("nir").gt(1100)).updateMask(ndsi.mask())


def _band_img():
    return _dem().divide(BAND_M).floor().int().rename("b")


@memo()
def ice_year(lat, lon, radius_km, year, source="Auto", polygon=None):
    r = _composite(lat, lon, radius_km, year, ICE_SEASON, source, "ice", polygon)
    if r is None:
        return None
    comp, region, n = r
    ice, dem, area = _ice_mask(comp), _dem(), ee.Image.pixelArea()
    sums = (area.rename("valid").updateMask(ice.mask()).addBands(area.rename("ice").updateMask(ice))
            .reduceRegion(ee.Reducer.sum(), region, STATS_SCALE, maxPixels=1e9))
    red = (ee.Reducer.min().combine(ee.Reducer.percentile([5, 10, 25, 50, 75]), sharedInputs=True)
           .combine(ee.Reducer.max(), sharedInputs=True))
    elev = dem.updateMask(ice).reduceRegion(red, region, 30, maxPixels=1e9)
    bands = (ee.Image.pixelArea().addBands(_band_img()).updateMask(ice)
             .reduceRegion(ee.Reducer.sum().group(1, "cls"), region, 30, maxPixels=1e9))
    o = ee.Dictionary({"sums": sums, "elev": elev, "bands": bands}).getInfo()
    e = o["elev"]
    return {"ice_km2": (o["sums"].get("ice") or 0) / 1e6, "valid_km2": (o["sums"].get("valid") or 0) / 1e6,
            "min": e.get("elevation_min"), "p5": e.get("elevation_p5"), "p10": e.get("elevation_p10"),
            "p25": e.get("elevation_p25"), "p50": e.get("elevation_p50"), "p75": e.get("elevation_p75"),
            "max": e.get("elevation_max"),
            "bands": {str(k * BAND_M): v for k, v in sorted(_group_dict(o["bands"]).items())}, "n": n}


def _ice_change(lat, lon, radius_km, y1, y2, source, polygon=None):
    a = _composite(lat, lon, radius_km, y1, ICE_SEASON, source, "ice", polygon)
    b = _composite(lat, lon, radius_km, y2, ICE_SEASON, source, "ice", polygon)
    if a is None or b is None:
        return None
    return _ice_mask(a[0]).add(_ice_mask(b[0]).multiply(2)).rename("cls"), a[1]


@memo()
def ice_change(lat, lon, radius_km, y1, y2, source="Auto", polygon=None):
    r = _ice_change(lat, lon, radius_km, y1, y2, source, polygon)
    if r is None:
        return None
    cls, region = r
    lost = (ee.Image.pixelArea().addBands(_band_img()).updateMask(cls.eq(1))
            .reduceRegion(ee.Reducer.sum().group(1, "cls"), region, 30, maxPixels=1e9))
    o = ee.Dictionary({"a": _group_server(cls, region), "lost": lost}).getInfo()
    top = cls.updateMask(cls.gt(0)).visualize(min=0, max=3, palette=_p([c[1] for c in ICE_CHANGE_CLASSES]))
    return {"url": _png_url(top, _thumb_region(lat, lon, radius_km, polygon)), "areas": _list_areas(o["a"], 4),
            "lost_bands": {str(k * BAND_M): v for k, v in sorted(_group_dict(o["lost"]).items())}}


@memo()
def melt_zones(lat, lon, radius_km, year, source="Auto", polygon=None):
    stats = ice_year(lat, lon, radius_km, year, source, polygon)
    r = _composite(lat, lon, radius_km, year, ICE_SEASON, source, "ice", polygon)
    if not stats or r is None or stats["p25"] is None:
        return None
    comp, region, _ = r
    dem = _dem()
    zone = (ee.Image(1).where(dem.lt(stats["p75"]), 2).where(dem.lt(stats["p50"]), 3)
            .where(dem.lt(stats["p25"]), 4).updateMask(_ice_mask(comp)).rename("cls"))
    areas = _list_areas(_group_server(zone, region).getInfo(), 5)
    top = zone.visualize(min=1, max=4, palette=_p(RISK_COLORS))
    return {"url": _png_url(top, _thumb_region(lat, lon, radius_km, polygon)), "areas": areas[1:],
            "p25": stats["p25"], "p50": stats["p50"], "p75": stats["p75"]}


# ----------------------------------------------------------------------
# Flood exposure by height above nearest drainage (HAND)
# ----------------------------------------------------------------------
def flood_thresholds(rise):
    r = float(rise)
    return [("Very high", r * 0.25), ("High", r * 0.5), ("Moderate", r), ("Low", r * 2)]


FLOOD_METHOD = {
    "dataset": "MERIT Hydro v1.0.1, band 'hnd' (height above nearest drainage), about 90 m",
    "rule": "A cell is in a zone when its height above the nearest drainage is at or below the limit: "
            "very high <= rise/4, high <= rise/2, moderate <= rise, low <= 2 x rise.",
    "assumption": "'rise' is the water-level rise typed by the user. It is a scenario, not a forecast.",
    "meaning": "Flood EXPOSURE SCREENING: it shows which land lies low relative to the nearest channel. "
               "It is not a flood probability and does not model rainfall, discharge, dam operation or defences.",
}


def _risk_zone(rise):
    h = ee.Image("MERIT/Hydro/v1_0_1").select("hnd")
    z = (ee.Image(0).where(h.lte(2 * rise), 1).where(h.lte(rise), 2)
         .where(h.lte(rise * 0.5), 3).where(h.lte(rise * 0.25), 4))
    return z.updateMask(h.mask()).rename("zone")


@memo()
def flood_zones(lat, lon, radius_km, rise, year, polygon=None):
    region = _region(lat, lon, radius_km, polygon)
    zone = _risk_zone(float(rise)).clip(region)
    pop = _ghsl(GHSL_POP, "population_count", year).rename("v")
    built = _ghsl(GHSL_BUILT, "built_surface", year).rename("v")

    def grouped(img):
        return (img.addBands(zone).updateMask(zone.gt(0))
                .reduceRegion(ee.Reducer.sum().group(1, "cls"), region, 100, maxPixels=1e9))

    slope = ee.Terrain.slope(_dem()).rename("v")
    slope_g = (slope.addBands(zone).updateMask(zone.gt(0))
               .reduceRegion(ee.Reducer.mean().group(1, "cls"), region, 100, maxPixels=1e9))
    o = ee.Dictionary({"area": grouped(ee.Image.pixelArea().rename("v")), "pop": grouped(pop),
                       "built": grouped(built), "slope": slope_g}).getInfo()
    sl = {int(g["cls"]): g.get("mean") for g in (o["slope"] or {}).get("groups", [])}
    a, p, b = _group_dict(o["area"]), _group_dict(o["pop"]), _group_dict(o["built"])
    top = zone.updateMask(zone.gt(0)).visualize(min=1, max=4, palette=_p(RISK_COLORS))
    return {"url": _png_url(top, _thumb_region(lat, lon, radius_km, polygon)),
            "area_km2": [a.get(i, 0.0) for i in range(1, 5)],
            "pop": [p.get(i, 0.0) * 1e6 for i in range(1, 5)],
            "built_km2": [b.get(i, 0.0) for i in range(1, 5)],
            "slope_deg": [sl.get(i) for i in range(1, 5)],
            "thresholds_m": [t for _, t in flood_thresholds(rise)][::-1],
            "method": FLOOD_METHOD}


def zone_at_points(points, rise):
    if not points:
        return []
    fc = ee.FeatureCollection([ee.Feature(ee.Geometry.Point([lon, lat]), {"i": i})
                               for i, (lat, lon) in enumerate(points)])
    res = _risk_zone(float(rise)).unmask(0).reduceRegions(fc, ee.Reducer.first(), 90).getInfo()
    out = [0] * len(points)
    for f in res.get("features", []):
        pr = f["properties"]
        out[int(pr["i"])] = int(pr.get("first") or 0)
    return out


# ----------------------------------------------------------------------
# Air pollution from Sentinel-5P
# ----------------------------------------------------------------------
def _s5p_col(key, region, year):
    s = S5P[key]
    return (ee.ImageCollection(s["id"]).select(s["band"]).filterBounds(region)
            .filterDate(f"{year}-01-01", f"{year + 1}-01-01"))


@memo()
def s5p_year(lat, lon, radius_km, year, key, polygon=None):
    region, s = _region(lat, lon, radius_km, polygon), S5P[key]
    col = _s5p_col(key, region, year)

    def monthly(m):
        im = col.filter(ee.Filter.calendarRange(m, m, "month")).mean()
        return im.reduceRegion(ee.Reducer.mean(), region, 1113, maxPixels=1e9).get(s["band"])

    o = ee.Dictionary({"mean": col.mean().reduceRegion(ee.Reducer.mean(), region, 1113, maxPixels=1e9),
                       "months": ee.List.sequence(1, 12).map(monthly)}).getInfo()
    sc = s["scale"]
    v = o["mean"].get(s["band"])
    return {"mean": None if v is None else v * sc,
            "months": [None if x is None else x * sc for x in o["months"]]}


@memo()
def s5p_overlay(lat, lon, radius_km, year, key, polygon=None):
    region, s = _region(lat, lon, radius_km, polygon), S5P[key]
    img = _s5p_col(key, region, year).mean().multiply(s["scale"]).clip(region)
    return _png_url(img.visualize(min=s["vmin"], max=s["vmax"], palette=_p(AQ_PALETTE)),
                    _thumb_region(lat, lon, radius_km, polygon))


@memo()
def s5p_change_overlay(lat, lon, radius_km, y1, y2, key, polygon=None):
    region, s = _region(lat, lon, radius_km, polygon), S5P[key]
    a = _s5p_col(key, region, y1).mean().multiply(s["scale"])
    b = _s5p_col(key, region, y2).mean().multiply(s["scale"])
    d = b.subtract(a).clip(region)
    return _png_url(d.visualize(min=-s["span"], max=s["span"], palette=_p(DIFF_PALETTE)),
                    _thumb_region(lat, lon, radius_km, polygon))


@memo()
def glacial_lakes(lat, lon, radius_km, y1, y2, elev_min, source="Auto", polygon=None):
    r = _water_change(lat, lon, radius_km, y1, y2, ICE_SEASON, source, polygon)
    if r is None:
        return None
    cls, region = r
    cls = cls.updateMask(_dem().gte(float(elev_min)))
    areas = _list_areas(_group_server(cls, region).getInfo(), len(WATER_CLASSES))
    top = cls.updateMask(cls.gt(0)).visualize(min=0, max=3, palette=_p([c[1] for c in WATER_CLASSES]))
    return {"url": _png_url(top, _thumb_region(lat, lon, radius_km, polygon)), "areas": areas}


@memo()
def urban_direction(lat, lon, radius_km, y1, y2, polygon=None):
    region = _region(lat, lon, radius_km, polygon)
    new_m2 = (_ghsl(GHSL_BUILT, "built_surface", y2).subtract(_ghsl(GHSL_BUILT, "built_surface", y1))
              .max(0).rename("v"))
    ll = ee.Image.pixelLonLat()
    dx = ll.select("longitude").subtract(lon).multiply(math.cos(math.radians(lat)) * 111.32)
    dy = ll.select("latitude").subtract(lat).multiply(110.57)
    bearing = dx.atan2(dy).multiply(180 / math.pi).add(360 + 22.5).mod(360)
    sector = bearing.divide(45).floor().int()
    ring = dx.hypot(dy).divide(radius_km / 4.0).floor().min(3).int()

    def grouped(idx):
        return (new_m2.addBands(idx.rename("g"))
                .reduceRegion(ee.Reducer.sum().group(1, "cls"), region, 100, maxPixels=1e9))

    o = ee.Dictionary({"s": grouped(sector), "r": grouped(ring)}).getInfo()
    s, r = _group_dict(o["s"]), _group_dict(o["r"])
    return {"sectors": [s.get(i, 0.0) for i in range(8)], "rings": [r.get(i, 0.0) for i in range(4)]}


# ----------------------------------------------------------------------
# Exports
# ----------------------------------------------------------------------
RASTER_LAYERS = {
    "rgb": "True-colour composite (surface reflectance x 10000, bands red/green/blue) of year 2",
    "ndvi": "Mean NDVI of year 2 (float, -1 to 1; no data = -9999)",
    "ndvi_change": "NDVI of year 2 minus NDVI of year 1 (float; no data = -9999)",
    "water_change": "Water change class: 0 land, 1 water lost, 2 water gained, 3 stable water (no data = 255)",
    "ice_change": "Ice change class: 0 no ice, 1 ice lost, 2 ice gained, 3 stable ice (no data = 255)",
    "flood_zones": "Flood exposure screening zone: 0 outside, 1 low, 2 moderate, 3 high, 4 very high (no data = 255)",
    "built_up": "GHSL built-up surface of year 2 in m2 per 100 m cell (float)",
}
VECTOR_LAYERS = {
    "water_change": ["Land", "Water lost", "Water gained", "Stable water"],
    "ice_change": ["No ice", "Ice lost", "Ice gained", "Stable ice"],
    "ndvi_change": [c[0] for c in CHANGE_CLASSES],
    "flood_zones": ["Outside", "Low", "Moderate", "High", "Very high"],
    "built_up_new": ["Other", "Existing built-up", "New built-up"],
}


def layer_image(layer, lat, lon, radius_km, y1, y2, season="Full Year", source="Auto", rise=5.0, polygon=None):
    if layer not in RASTER_LAYERS:
        raise ValueError(f"Unknown raster layer '{layer}'. Choose one of: {', '.join(RASTER_LAYERS)}")
    region = _region(lat, lon, radius_km, polygon)
    scale = STATS_SCALE
    if layer == "rgb":
        r = _composite(lat, lon, radius_km, y2, season, source, "view", polygon)
        img = None if r is None else r[0].select(["red", "green", "blue"]).toInt16().unmask(-1)
    elif layer == "ndvi":
        r = _ndvi_image(lat, lon, radius_km, y2, season, source, polygon)
        img = None if r is None else r[0].toFloat().unmask(-9999)
    elif layer == "ndvi_change":
        d = _diff(lat, lon, radius_km, y1, y2, season, source, polygon)
        img = None if d is None else d[0].toFloat().unmask(-9999)
    elif layer == "water_change":
        r = _water_change(lat, lon, radius_km, y1, y2, season, source, polygon)
        img = None if r is None else r[0].toByte().unmask(255)
    elif layer == "ice_change":
        r = _ice_change(lat, lon, radius_km, y1, y2, source, polygon)
        img = None if r is None else r[0].toByte().unmask(255)
    elif layer == "flood_zones":
        img, scale = _risk_zone(float(rise)).unmask(255).toByte(), 90
    else:
        img, scale = _ghsl(GHSL_BUILT, "built_surface", y2).toFloat().unmask(-9999), 100
    if img is None:
        return None
    return img.clip(region), region, scale, RASTER_LAYERS[layer]


def export_geotiff(layer, lat, lon, radius_km, y1, y2, season="Full Year", source="Auto", rise=5.0, polygon=None):
    stem = "gt_" + hashlib.sha1(json.dumps(
        [layer, round(lat, 5), round(lon, 5), radius_km, y1, y2, season, source, rise,
         poly_key(polygon), config.CACHE_VERSION]).encode()).hexdigest()[:18]
    path = OUT / f"{stem}.tif"
    r = layer_image(layer, lat, lon, radius_km, y1, y2, season, source, rise, polygon)
    if r is None:
        raise LookupError("No cloud-free satellite imagery was found for this layer, so no raster can be exported.")
    img, region, scale, desc = r
    if not path.exists():
        url = img.getDownloadURL({"region": region, "scale": scale, "crs": "EPSG:4326", "format": "GEO_TIFF"})
        with urlopen(url, timeout=300) as resp:
            data = resp.read()
        if data[:4] not in (b"II*\x00", b"MM\x00*"):
            raise RuntimeError("Earth Engine did not return a GeoTIFF (the area may be too large for one download: "
                               "use a smaller radius). First bytes: " + repr(data[:80]))
        save_output(data, ".tif", stem)
    return {"url": f"/media/{stem}.tif", "layer": layer, "description": desc, "scale_m": scale, "crs": "EPSG:4326"}


def export_vectors(layer, lat, lon, radius_km, y1, y2, season="Full Year", source="Auto", rise=5.0, max_features=4000, polygon=None):
    if layer not in VECTOR_LAYERS:
        raise ValueError(f"Unknown vector layer '{layer}'. Choose one of: {', '.join(VECTOR_LAYERS)}")
    region, scale = _region(lat, lon, radius_km, polygon), max(60, int(radius_km * 8))
    if layer == "water_change":
        r = _water_change(lat, lon, radius_km, y1, y2, season, source, polygon)
        cls = None if r is None else r[0].updateMask(r[0].gt(0))
    elif layer == "ice_change":
        r = _ice_change(lat, lon, radius_km, y1, y2, source, polygon)
        cls = None if r is None else r[0].updateMask(r[0].gt(0))
    elif layer == "ndvi_change":
        d = _diff(lat, lon, radius_km, y1, y2, season, source, polygon)
        cls = None if d is None else _change_classes(d[0]).updateMask(_change_classes(d[0]).neq(2))
    elif layer == "flood_zones":
        cls = _risk_zone(float(rise)).updateMask(_risk_zone(float(rise)).gt(0))
    else:
        b1, b2 = _ghsl(GHSL_BUILT, "built_surface", y1), _ghsl(GHSL_BUILT, "built_surface", y2)
        ex = b1.gte(BUILT_CELL_MIN)
        c = ee.Image(0).where(ex, 1).where(b2.gte(BUILT_CELL_MIN).And(ex.Not()), 2)
        cls = c.updateMask(c.gt(0))
    if cls is None:
        raise LookupError("No cloud-free satellite imagery was found for this layer, so no vectors can be exported.")
    fc = cls.rename("cls").toInt().reduceToVectors(geometry=region, scale=scale, geometryType="polygon",
                                                   eightConnected=False, bestEffort=True, maxPixels=1e9,
                                                   labelProperty="cls").limit(max_features)
    gj = fc.getInfo()
    names = VECTOR_LAYERS[layer]
    for f in gj.get("features", []):
        k = int(f["properties"].get("cls", 0))
        f["properties"] = {"layer": layer, "class_id": k, "class": names[k] if k < len(names) else str(k),
                           "years": f"{y1}-{y2}", "scale_m": scale}
    gj["truncated"] = len(gj.get("features", [])) >= max_features
    return gj
