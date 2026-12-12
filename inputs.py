"""
inputs.py : validation and normalisation of every request, including custom GeoJSON polygons.
"""
import math
from datetime import date

import gee_core as gc
import osm_layer as osm
import validation

SEASONS = ("Full Year", "Summer", "Winter", "Both")
TOOLS = ("timelapse", "change", "hazard", "air", "places", "validate")
MAX_POLY_VERTICES = 500
MAX_POLY_KM2 = 2500.0


def _number(d, key, default, lo, hi, what, strict=False, adjusted=None):
    raw = d.get(key, default)
    try:
        v = float(raw)
    except (TypeError, ValueError):
        if strict:
            raise ValueError(f"{what} must be a number (got {raw!r}).")
        v = float(default)
    if math.isnan(v) or math.isinf(v):
        raise ValueError(f"{what} must be a finite number.")
    if not lo <= v <= hi:
        if strict:
            raise ValueError(f"{what} must be between {lo:g} and {hi:g} (got {v:g}).")
        if adjusted is not None:
            adjusted.append(f"{what} {v:g} was outside {lo:g}-{hi:g} and was changed to {max(lo, min(hi, v)):g}.")
        v = max(lo, min(hi, v))
    return v


def _extract_rings(obj):
    """Extract outer polygon rings [[[lon, lat], ...], ...] from GeoJSON Feature/FeatureCollection/Polygon/MultiPolygon."""
    if not isinstance(obj, dict):
        return []
    t = obj.get("type")
    if t == "FeatureCollection":
        rings = []
        for f in obj.get("features") or []:
            rings.extend(_extract_rings(f))
        return rings
    if t == "Feature":
        return _extract_rings(obj.get("geometry"))
    if t == "Polygon":
        coords = obj.get("coordinates") or []
        return [coords[0]] if coords and isinstance(coords[0], list) else []
    if t == "MultiPolygon":
        out = []
        for poly in obj.get("coordinates") or []:
            if poly and isinstance(poly[0], list):
                out.append(poly[0])
        return out
    return []


def _ring_area_km2(ring):
    """Approximate geodesic spherical-excess area of a lon/lat ring in km2."""
    if len(ring) < 3:
        return 0.0
    pts = ring if ring[0] == ring[-1] else ring + [ring[0]]
    lats = [p[1] for p in pts]
    lat0 = sum(lats) / len(lats)
    kx = 111.32 * math.cos(math.radians(lat0))
    ky = 110.57
    area = 0.0
    for i in range(len(pts) - 1):
        x1, y1 = pts[i][0] * kx, pts[i][1] * ky
        x2, y2 = pts[i + 1][0] * kx, pts[i + 1][1] * ky
        area += x1 * y2 - x2 * y1
    return abs(area) * 0.5


def _ring_perimeter_km(ring):
    if len(ring) < 2:
        return 0.0
    pts = ring if ring[0] == ring[-1] else ring + [ring[0]]
    total = 0.0
    for i in range(len(pts) - 1):
        lon1, lat1 = pts[i][0], pts[i][1]
        lon2, lat2 = pts[i + 1][0], pts[i + 1][1]
        lat_mid = math.radians((lat1 + lat2) * 0.5)
        dx = (lon2 - lon1) * 111.32 * math.cos(lat_mid)
        dy = (lat2 - lat1) * 110.57
        total += math.hypot(dx, dy)
    return total


def normalize_polygon(raw):
    """Validate and normalize an optional GeoJSON polygon/multipolygon. Returns None or {geometry, stats}."""
    if raw is None:
        return None
    rings = _extract_rings(raw)
    if not rings:
        raise ValueError("Custom AOI must be a valid GeoJSON Polygon, MultiPolygon, Feature, or FeatureCollection.")
    clean_polys = []
    total_vertices = 0
    all_lons, all_lats = [], []
    area_km2 = 0.0
    perimeter_km = 0.0
    for ring in rings:
        if len(ring) < 3:
            raise ValueError("Each polygon ring must contain at least 3 coordinates.")
        pts = []
        for pt in ring:
            if not isinstance(pt, (list, tuple)) or len(pt) < 2:
                raise ValueError("Invalid coordinate pair in custom AOI.")
            lon, lat = float(pt[0]), float(pt[1])
            if math.isnan(lon) or math.isnan(lat) or not (-180 <= lon <= 180 and -80 <= lat <= 80):
                raise ValueError("Custom AOI coordinates must be within lon [-180, 180] and lat [-80, 80].")
            pts.append([round(lon, 6), round(lat, 6)])
            all_lons.append(lon)
            all_lats.append(lat)
        if pts[0] != pts[-1]:
            pts.append(pts[0])
        total_vertices += len(pts) - 1
        if total_vertices > MAX_POLY_VERTICES:
            raise ValueError(f"Custom AOI has too many vertices (max {MAX_POLY_VERTICES}; simplify geometry first).")
        area_km2 += _ring_area_km2(pts)
        perimeter_km += _ring_perimeter_km(pts)
        clean_polys.append([pts])

    if area_km2 <= 0.001:
        raise ValueError("Custom AOI area is too small or degenerate.")
    if area_km2 > MAX_POLY_KM2:
        raise ValueError(f"Custom AOI area ({area_km2:.0f} km2) exceeds maximum allowed ({MAX_POLY_KM2:.0f} km2).")

    geom = ({"type": "Polygon", "coordinates": clean_polys[0]}
            if len(clean_polys) == 1 else {"type": "MultiPolygon", "coordinates": clean_polys})
    s, n = min(all_lats), max(all_lats)
    w, e = min(all_lons), max(all_lons)
    return {
        "geometry": geom,
        "bounds": [[s, w], [n, e]],
        "centroid": [(s + n) * 0.5, (w + e) * 0.5],
        "area_km2": round(area_km2, 3),
        "perimeter_km": round(perimeter_km, 2),
        "vertices": total_vertices,
        "polygons": len(clean_polys),
    }


def normalize(tool, d, today=None):
    if tool not in TOOLS:
        raise ValueError(f"Unknown tool '{tool}'.")
    d = d if isinstance(d, dict) else {}
    cur = (today or date.today()).year
    adj = []
    src = d.get("source") if d.get("source") in gc.SOURCE_MODES else "Auto"
    poly = normalize_polygon(d.get("polygon"))
    default_lat = poly["centroid"][0] if poly else 34.0886
    default_lon = poly["centroid"][1] if poly else 72.6989
    p = {
        "tool": tool,
        "lat": _number(d, "lat", default_lat, -80, 80, "Latitude", strict=True),
        "lon": _number(d, "lon", default_lon, -180, 180, "Longitude", strict=True),
        "radius": _number(d, "radius", 5, 1, 25, "Radius (km)", adjusted=adj),
        "polygon": poly["geometry"] if poly else None,
        "aoi_stats": {k: poly[k] for k in ("area_km2", "perimeter_km", "vertices", "polygons", "bounds")} if poly else None,
        "source": src,
        "season": d.get("season") if d.get("season") in SEASONS else "Full Year",
        "adjusted": adj,
    }
    first = 2018 if tool == "air" else gc.first_year(src)
    if tool == "validate":
        first = 1984
    for key in ("y1", "y2"):
        v = d.get(key)
        if v is not None and not isinstance(v, bool):
            try:
                float(v)
            except (TypeError, ValueError):
                raise ValueError(f"Year must be a number (got {v!r}).")
    y1 = int(_number(d, "y1", 2000, first, cur, "Start year", adjusted=adj))
    y2 = int(_number(d, "y2", cur, first, cur, "End year", adjusted=adj))
    if y1 > y2:
        y1, y2 = y2, y1
    if tool not in ("timelapse", "validate") and y1 == y2:
        raise ValueError("Choose two different years to compare.")
    if tool == "validate":
        y1 = y2
    p.update(y1=y1, y2=y2)
    if tool not in ("timelapse", "change", "hazard") and p["season"] == "Both":
        p["season"] = "Full Year"
    if tool == "timelapse":
        p.update(step=int(_number(d, "step", 1, 1, 5, "Step")), fps=_number(d, "fps", 1, 0.5, 3, "Frames per second"))
    elif tool == "change":
        mods = [m for m in d.get("modules", []) if m in ("ndvi", "water", "urban")]
        if not mods:
            raise ValueError("Select at least one analysis (Vegetation, Water or Urban).")
        p.update(modules=mods, trend=bool(d.get("trend")))
    elif tool == "hazard":
        t = d.get("target") if d.get("target") in ("glacier", "river", "dam") else "dam"
        p.update(target=t, rise=_number(d, "rise", 5, 1, 30, "Water rise (m)", adjusted=adj), trend=bool(d.get("trend")))
    elif tool == "places":
        cats = [c for c in d.get("cats", []) if c in osm.CATEGORIES]
        if not cats:
            raise ValueError("Select at least one place category.")
        p["cats"] = cats
    elif tool == "validate":
        a = d.get("analysis")
        if a not in validation.ANALYSES:
            raise ValueError("Choose what to validate: " + ", ".join(validation.ANALYSES))
        p.update(analysis=a, rise=_number(d, "rise", 5, 1, 30, "Water rise (m)", adjusted=adj),
                 elev_min=_number(d, "elev_min", 3500, 0, 8000, "Minimum lake elevation (m)", adjusted=adj))
    return p


def normalize_export(d):
    """Parameters of a GeoTIFF / GeoJSON raster-or-vector export request (one year is allowed)."""
    p = normalize("timelapse", d)
    p["layer"] = str((d or {}).get("layer", ""))
    p["rise"] = _number(d or {}, "rise", 5, 1, 30, "Water rise (m)")
    return p
