"""
tasks.py : turns a request into a result the website can draw.
Includes confidence / uncertainty quantification, true custom polygon AOI metrics, and sensor consistency checks.
"""
import math
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from functools import partial

import air_quality as aq
import config
import gee_core as gc
import methodology as meth
import osm_layer as osm
import validation
import viz
from cache import OUT, img_path

log = config.get_logger("tasks")
VERSION = "3.2"
POOL = ThreadPoolExecutor(max_workers=config.WORKERS)
DIRS = ["North", "North-East", "East", "South-East", "South", "South-West", "West", "North-West"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class Err:
    def __init__(self, e):
        self.msg = f"{type(e).__name__}: {e}"


def ok(x):
    return x is not None and not isinstance(x, Err)


def gather(jobs, progress=None, lo=0.0, hi=1.0, label=""):
    futs = {POOL.submit(f): k for k, f in jobs.items()}
    out, done = {}, 0
    for fu in as_completed(futs):
        try:
            out[futs[fu]] = fu.result()
        except Exception as e:
            out[futs[fu]] = Err(e)
        done += 1
        if progress:
            progress(lo + (hi - lo) * done / len(futs), label)
    return out


# ----------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------
def pct(a, b):
    return None if a is None or b is None or abs(a) < 1e-9 else (b - a) / a * 100


def sp(p, d=1):
    return "n/a" if p is None else f"{p:+.{d}f}%"


def kpi(label, value, sub=None, tone=None):
    return {"label": label, "value": value, "sub": sub, "tone": tone}


def pnl(title, base=None, overlay=None, legend=None, sub=None, markers=None):
    return {"title": title, "sub": sub, "base": base, "overlay": overlay, "legend": legend, "markers": markers or []}


def section(id_, title, **kw):
    return {"id": id_, "title": title, "kpis": [], "panels": [], "charts": [], "tables": [], "findings": [],
            "notes": [], "media": None, "bg": "sat", "filters": False, **kw}


def bar(title, labels, datasets, unit="", horizontal=False, stacked=False):
    return {"type": "bar", "title": title, "labels": labels, "datasets": datasets, "unit": unit,
            "horizontal": horizontal, "stacked": stacked}


def line(title, labels, datasets, unit=""):
    return {"type": "line", "title": title, "labels": labels, "datasets": datasets, "unit": unit}


def table(title, columns, rows):
    return {"title": title, "columns": columns, "rows": rows}


def legends():
    items = lambda pairs: [{"label": l, "color": c} for l, c in pairs]
    W = gc.WATER_CLASSES
    return {
        "ndvi": {"title": "NDVI", "type": "gradient", "colors": gc.NDVI_PALETTE, "left": "Water / bare", "right": "Dense vegetation"},
        "ndvi_change": {"title": "NDVI change", "type": "classes",
                        "items": items([(f"{n} ({r})", c) for n, r, c in gc.CHANGE_CLASSES if n != "Stable"])},
        "water": {"title": "Surface water", "type": "classes", "items": items(W[1:])},
        "river": {"title": "River channel change", "type": "classes",
                  "items": items([("Bank erosion / widening (land became water)", W[2][1]),
                                  ("Dried channel / new bar (water became land)", W[1][1]), ("Stable channel", W[3][1])])},
        "urban": {"title": "Built-up land (GHSL)", "type": "classes", "items": items(gc.URBAN_CLASSES)},
        "density": {"title": "Population density", "type": "gradient", "colors": gc.POP_PALETTE,
                    "left": "10 / km2", "right": f"{gc.POP_MAX}+ / km2"},
        "ice": {"title": "Glacier change", "type": "classes", "items": items(gc.ICE_CHANGE_CLASSES[1:])},
        "melt": {"title": "Melt exposure (by elevation, exploratory)", "type": "classes",
                 "items": items(list(zip(["Low (top of glacier)", "Moderate", "High", "Very high (lowest ice)"], gc.RISK_COLORS)))},
        "risk": {"title": "Flood exposure screening (height above river)", "type": "classes",
                 "items": items(list(zip([f"{n} exposure" for n in gc.RISK_NAMES], gc.RISK_COLORS)))},
        "confidence": {"title": "Observation confidence (clear scenes per pixel)", "type": "classes",
                       "items": items([("No clear data (gap / cloud)", gc.CONF_COLORS[0]),
                                       ("Low (1-2 clear scenes)", gc.CONF_COLORS[1]),
                                       ("High (3+ clear scenes)", gc.CONF_COLORS[2])])},
        "no2": {"title": "Tropospheric NO2", "type": "gradient", "colors": gc.AQ_PALETTE, "left": "0",
                "right": f"{gc.S5P['no2']['vmax']} umol/m2"},
        "aai": {"title": "UV aerosol index", "type": "gradient", "colors": gc.AQ_PALETTE, "left": "-1", "right": "2 (dust / smoke)"},
        "diff": {"title": "Change", "type": "gradient", "colors": gc.DIFF_PALETTE, "left": "Decrease", "right": "Increase"},
    }


def study_km2(p):
    """Area of the study polygon (when supplied) or study square (km2)."""
    if p.get("aoi_stats") and p["aoi_stats"].get("area_km2"):
        return float(p["aoi_stats"]["area_km2"])
    s, w, n, e = gc.region_bounds(p["lat"], p["lon"], p["radius"], p.get("polygon"))
    return (n - s) * 110.57 * (e - w) * 111.32 * math.cos(math.radians(p["lat"]))


def base(p):
    s, w, n, e = gc.region_bounds(p["lat"], p["lon"], p["radius"], p.get("polygon"))
    return {
        "tool": p["tool"],
        "area": {
            "lat": p["lat"], "lon": p["lon"], "radius": p["radius"],
            "bounds": [[s, w], [n, e]],
            "polygon": p.get("polygon"),
            "aoi_stats": p.get("aoi_stats"),
        },
        "years": [p["y1"], p["y2"]],
        "legends": legends(),
        "sections": [],
        "notes": list(p.get("adjusted", [])),
        "meta": {
            "app": "TerraLens",
            "version": VERSION,
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "study_area_km2": round(study_km2(p), 2),
            "aoi_mode": "custom_polygon" if p.get("polygon") else "radius_square",
            "season": p["season"],
            "source_mode": p["source"],
            "params": {k: p.get(k) for k in ("lat", "lon", "radius", "y1", "y2", "season", "source", "polygon")},
        },
    }


def need(res, keys, what):
    bad = [res[k].msg for k in keys if isinstance(res[k], Err)]
    if bad:
        raise RuntimeError(f"{what}: {bad[0]}")
    if any(res[k] is None for k in keys):
        raise LookupError(f"No cloud-free satellite imagery was found for {what}.")


def seasons_of(p):
    return ["Summer", "Winter"] if p["season"] == "Both" else [p["season"]]


def stitle(title, S, both):
    return f"{title} · {S}" if both else title


def sat_sub(p, y, n):
    return f"{gc.sensor_label(y, p['source'])} · {n} scenes"


def share(part, whole):
    return None if not whole or part is None else part / whole * 100


def sh(part, whole, d=1):
    v = share(part, whole)
    return "n/a" if v is None else f"{v:.{d}f}%"


def confidence_summary(q1, q2, consistency=None):
    """Derive a plain-language data confidence tier from clear coverage, scenes, and sensor consistency."""
    cf1 = q1.get("cloud_free_pct") if ok(q1) else None
    cf2 = q2.get("cloud_free_pct") if ok(q2) else None
    sc1 = q1.get("scenes", 0) if ok(q1) else 0
    sc2 = q2.get("scenes", 0) if ok(q2) else 0
    min_cf = min([x for x in (cf1, cf2) if x is not None], default=None)
    min_sc = min(sc1, sc2)
    level = (consistency or {}).get("level", "none")

    if min_cf is None:
        return "Unknown", "Coverage unavailable", "neutral"
    if min_cf >= 85 and min_sc >= 3 and level != "major":
        return "High", f"{min_cf:.0f}% clear coverage · >= {min_sc} scenes/yr", "good"
    if min_cf >= 60 and min_sc >= 1:
        reason = f"{min_cf:.0f}% min clear coverage"
        if level == "major":
            reason += " · cross-sensor jump"
        return "Moderate", reason, "neutral"
    return "Low", f"{min_cf:.0f}% clear coverage · {min_sc} min scenes", "bad"


SEASON_TEXT = {"Full Year": "January - December", "Summer": "June - September", "Winter": "December - March",
               "Both": "Summer (Jun-Sep) and Winter (Dec-Mar)", "Glacier": "August - October (glacier season)"}

INFO = {
    "ndvi": ("Mean NDVI, land-cover class areas, greener / less green area",
             "NDVI (no unit); km2; % of valid area",
             "NDVI = (NIR - Red) / (NIR + Red) on median composites (clouds, shadows, cirrus and snow masked); fixed class and change thresholds",
             "Landsat Collection 2 Level 2 / Sentinel-2 SR Harmonized (Google Earth Engine)"),
    "water": ("Water surface area, change classes, estimated shoreline elevation", "km2; % of valid area; m",
              "MNDWI = (Green - SWIR1) / (Green + SWIR1) above a threshold, with NIR and slope filters; snow masked",
              "Landsat Collection 2 Level 2 / Sentinel-2 SR Harmonized; SRTM elevation"),
    "urban": ("Built-up land, population, direction of growth", "km2; people; people per km2",
              "Built-up cell = at least 10 % built in a 100 m cell; five-year steps interpolated",
              "JRC Global Human Settlement Layer P2023A (modelled; values after 2020 are projections)"),
    "glacier": ("Ice and snow area, elevation bands, ice lost / gained", "km2; % of valid area; m",
                "NDSI = (Green - SWIR1) / (Green + SWIR1) > 0.4 with NIR filter on Aug-Oct composites; area per 250 m SRTM band",
                "Landsat Collection 2 Level 2 / Sentinel-2 SR Harmonized; SRTM elevation"),
    "melt": ("Ice area per melt-exposure zone", "km2", "Ice split into elevation quartiles (exploratory, elevation only)",
             "Landsat / Sentinel-2 ice map; SRTM elevation"),
    "lakes": ("Lake area at glacier elevations", "km2", "Water detection (MNDWI) above a minimum elevation", "Landsat / Sentinel-2; SRTM"),
    "flood": ("Area, population and built-up land per exposure zone", "km2; people; km2 built-up",
              "Height above nearest drainage compared with the chosen water rise (screening, not probability)",
              "MERIT Hydro v1.0.1 (HAND, 90 m); JRC GHSL population and built-up"),
    "aqi": ("Daily, monthly and yearly AQI and pollutant means", "AQI (no unit); ug/m3",
            "EPA daily AQI from CAMS modelled pollutants; monthly / yearly = mean of valid daily values",
            "CAMS global model via Open-Meteo Air Quality API (modelled, about 45 km)"),
    "sat": ("Sentinel-5P NO2 and aerosol index maps", "umol/m2 (NO2); index (aerosol)", "Yearly mean of satellite column data",
            "Copernicus Sentinel-5P TROPOMI (Google Earth Engine)"),
    "places": ("Places per category and their change", "count", "OpenStreetMap features at the end of each year (Overpass date query)",
               "OpenStreetMap contributors via Overpass API"),
}


def quality_table(quals):
    rows = []
    for y, q in quals:
        if not ok(q):
            rows.append([y, "unavailable", "-", "-", "-", "-", "-"])
            continue
        sats = ", ".join(f"{x['label']} ({x['scenes']})" for x in q["satellites"] if x["scenes"]) or "-"
        per = q["period"]
        cf = q["cloud_free_pct"]
        cc = q["mean_scene_cloud_pct"]
        rows.append([y, sats, q["scenes"], f"{q['resolution_m']} m (statistics at {q['analysis_scale_m']} m)",
                     f"{per['first_image'] or '-'} to {per['last_image'] or '-'}",
                     "n/a" if cf is None else f"{cf:.0f}%", "n/a" if cc is None else f"{cc:.0f}%"])
    return table("Image quality", ["Year", "Satellite (scenes)", "Scenes", "Resolution", "Acquisition period",
                                   "Cloud-free coverage", "Mean scene cloud"], rows)


def info_table(p, key, season_text=None, q=(), fixed=None):
    res, unit, method, src = INFO[key]
    y1, y2 = p["y1"], p["y2"]
    sat = " / ".join(f"{y}: {gc.sensor_label(y, p['source'])}" for y in (y1, y2)) if not fixed else fixed["satellite"]
    avail = fixed["availability"] if fixed else "; ".join(
        f"{y}: {x['cloud_free_pct']:.0f}% of the area has a clear observation" if ok(x) and x["cloud_free_pct"] is not None
        else f"{y}: unknown" for y, x in q) or "see image quality"
    if p.get("aoi_stats"):
        st = p["aoi_stats"]
        area_desc = f"{st['area_km2']:.2f} km2 custom polygon ({st['vertices']} vertices, perimeter {st['perimeter_km']:.1f} km)"
    else:
        area_desc = f"{study_km2(p):.0f} km2 (square of +/-{p['radius']:g} km around {p['lat']:.4f}, {p['lon']:.4f})"
    rows = [["Study area", area_desc],
            ["Analysis period", f"{y1} - {y2}, season: {season_text or SEASON_TEXT.get(p['season'], p['season'])}"],
            ["Satellite", sat], ["Resolution", fixed["resolution"] if fixed else "30 m statistics (Landsat 30 m, Sentinel-2 10 m)"],
            ["Data availability", avail], ["Result", res], ["Unit", unit], ["Methodology", method], ["Data source", src]]
    return table("Analysis information", ["Item", "Value"], rows)


def _std_tables(p, key, q1=None, q2=None, S=None, fixed=None, season_text=None):
    out = [info_table(p, key, season_text or (SEASON_TEXT["Glacier"] if key in ("glacier", "melt", "lakes") else None),
                      [(p["y1"], q1), (p["y2"], q2)], fixed)]
    if not fixed and (q1 is not None or q2 is not None):
        out.append(quality_table([(p["y1"], q1), (p["y2"], q2)]))
    return out


def _trend_years(y1, y2, n=10):
    step = max(1, -(-(y2 - y1) // (n - 1)))
    return sorted(set(range(y1, y2 + 1, step)) | {y2})


# ----------------------------------------------------------------------
# 1. Timelapse
# ----------------------------------------------------------------------
def _video_section(sid, title, frames, fps, rows, note):
    gif, mp4 = viz.build_outputs(frames, fps)
    name = f"tl_{uuid.uuid4().hex[:10]}"
    (OUT / f"{name}.gif").write_bytes(gif)
    if mp4:
        (OUT / f"{name}.mp4").write_bytes(mp4)
    sec = section(sid, title, media={"video": f"/media/{name}.mp4" if mp4 else None, "gif": f"/media/{name}.gif"})
    sec["kpis"] = [kpi("Frames", str(len(frames))), kpi("Period", f"{rows[0][0]} - {rows[-1][0]}")]
    sec["tables"] = [table("Satellite and scenes per year", ["Year", "Satellite", "Scenes"], rows)]
    sec["notes"] = [note]
    return sec


def run_timelapse(p, progress):
    lat, lon, r, src, fps = p["lat"], p["lon"], p["radius"], p["source"], p["fps"]
    poly = p.get("polygon")
    years = sorted(set(range(p["y1"], p["y2"] + 1, p["step"])) | {p["y2"]})
    seasons, both = seasons_of(p), p["season"] == "Both"
    progress(0.03, "Fetching satellite images")
    res = gather({(y, s): partial(gc.rgb_layer, lat, lon, r, y, s, source=src, polygon=poly) for y in years for s in seasons},
                 progress, 0.03, 0.8, "Fetching satellite images")
    frames = {s: [] for s in seasons}
    rows = {s: [] for s in seasons}
    side = []
    for y in years:
        tag = gc.sensor_label(y, src, short=True)
        got = {s: res[(y, s)] for s in seasons if ok(res[(y, s)])}
        if not got:
            continue
        arr = {s: viz.load_rgb(img_path(g["url"])) for s, g in got.items()}
        for s, g in got.items():
            frames[s].append(viz.stamp(arr[s], f"{y} {s} - {tag}" if both else f"{y} - {tag}"))
            rows[s].append([y, gc.sensor_label(y, src), g["n"]])
        if both:
            ref = next(iter(arr.values()))
            side.append(viz.hstack([viz.stamp(arr.get(s, viz.blank_like(ref)), f"{y} {s} - {tag}") for s in seasons]))
    progress(0.88, "Building the video")
    note = ("Each frame is a cloud-free median composite of all scenes in the chosen season. Landsat frames are 30 m, "
            "Sentinel-2 frames are 10 m.")
    out = base(p)
    cons = gc.comparison_consistency(p["y1"], p["y2"], src)
    out["meta"]["consistency"] = cons
    out["notes"].extend(cons["warnings"])
    secs = []
    for s in seasons:
        if len(frames[s]) >= 2:
            secs.append(_video_section(s.lower().replace(" ", "_"), s if both else "Timelapse", frames[s], fps, rows[s], note))
    if both and len(side) >= 2 and len(secs) == 2:
        both_rows = [[y, gc.sensor_label(y, src), sum(1 for s in seasons if ok(res[(y, s)]))] for y in years
                     if any(ok(res[(y, s)]) for s in seasons)]
        secs.append(_video_section("side", "Summer and Winter side by side", side, fps, both_rows, note))
    if not secs:
        raise LookupError("At least two years with cloud-free imagery are needed. Try the 'Full Year' season "
                          "or a different year range.")
    out["sections"] = secs
    return out


# ----------------------------------------------------------------------
# 2. Change detection
# ----------------------------------------------------------------------
def _describe(m):
    for lim, text in ((0.1, "water, bare ground or built-up land"), (0.2, "sparse vegetation"),
                      (0.35, "moderate vegetation"), (0.5, "healthy vegetation")):
        if m < lim:
            return text
    return "dense, very green vegetation"


def _veg(a):
    return (a[4] + a[5]) / (sum(a) or 1) * 100


def _ndvi_section(p, res, im, S, both, trend, cons):
    y1, y2 = p["y1"], p["y2"]
    s1, s2, ch = res["s1"], res["s2"], res["ca"]
    a1, a2 = s1["areas"], s2["areas"]
    tot, gain, loss = sum(ch) or 1, ch[3] + ch[4], ch[0] + ch[1]
    m1, m2 = s1["mean"] or 0.0, s2["mean"] or 0.0
    conf_lbl, conf_sub, conf_tone = confidence_summary(res.get("q1"), res.get("q2"), cons)
    sec = section(f"ndvi_{S}", stitle("Vegetation (NDVI)", S, both))
    sec["kpis"] = [kpi(f"Mean NDVI {y1}", f"{m1:.3f}"),
                   kpi(f"Mean NDVI {y2}", f"{m2:.3f}", f"{m2 - m1:+.3f}", "good" if m2 >= m1 else "bad"),
                   kpi(f"Healthy vegetation {y1}", f"{_veg(a1):.1f}%"),
                   kpi(f"Healthy vegetation {y2}", f"{_veg(a2):.1f}%", f"{_veg(a2) - _veg(a1):+.1f} pts", "good" if _veg(a2) >= _veg(a1) else "bad"),
                   kpi("Became greener (% of valid area)", f"{gain / tot * 100:.1f}%", f"{gain:.2f} km2", "good"),
                   kpi("Became less green (% of valid area)", f"{loss / tot * 100:.1f}%", f"{loss:.2f} km2", "bad"),
                   kpi("Valid area analysed", f"{tot:.1f} km2", f"{sh(tot, study_km2(p), 0)} of the study area (both years clear)"),
                   kpi("Data confidence", conf_lbl, conf_sub, conf_tone)]
    u1, u2 = im["rgb1"], im["rgb2"]
    sec["panels"] = [pnl(f"Satellite {y1}", u1["url"], sub=sat_sub(p, y1, u1["n"])),
                     pnl(f"Satellite {y2}", u2["url"], sub=sat_sub(p, y2, u2["n"])),
                     pnl(f"NDVI change {y1} to {y2}", u2["url"], res["co"], "ndvi_change", "Only areas that changed are coloured"),
                     pnl(f"NDVI {y1}", u1["url"], res["o1"], "ndvi"), pnl(f"NDVI {y2}", u2["url"], res["o2"], "ndvi")]
    if ok(res.get("unc")):
        sec["panels"].append(pnl("Observation confidence map", u2["url"], res["unc"], "confidence",
                                 "Minimum clear observations per pixel across both years"))
    names = [n for n, _, _ in gc.NDVI_CLASSES]
    sec["charts"] = [
        bar("Land cover by NDVI class", names, [{"label": str(y1), "data": [round(x, 3) for x in a1], "color": "#9db8c9"},
                                                {"label": str(y2), "data": [round(x, 3) for x in a2], "color": "#0f9d8a"}], "km2", horizontal=True),
        bar("NDVI change classes", [n for n, _, _ in gc.CHANGE_CLASSES],
            [{"label": "Area", "data": [round(x, 3) for x in ch], "color": [c for _, _, c in gc.CHANGE_CLASSES]}], "km2")]
    if trend:
        xs = [str(t[0]) for t in trend]
        sec["charts"] += [line("Mean NDVI over time", xs, [{"label": "NDVI", "data": [round(t[1], 3) for t in trend], "color": "#238443"}], "NDVI"),
                          line("Healthy vegetation over time", xs, [{"label": "% of area", "data": [round(t[2], 1) for t in trend], "color": "#0f9d8a"}], "%")]
    sec["tables"] = [table("Land-cover classes", ["Class", "NDVI", f"{y1} km2", f"{y2} km2", "Change km2"],
                           [[n, r, round(a, 2), round(b, 2), round(b - a, 2)] for (n, r, _), a, b in zip(gc.NDVI_CLASSES, a1, a2)])]
    sec["tables"] += _std_tables(p, "ndvi", res.get("q1"), res.get("q2"))
    verdict = "greener" if gain > loss else "less green" if loss > gain else "almost unchanged"
    sec["findings"] = [f"Mean NDVI moved from **{m1:.3f}** to **{m2:.3f}**: the area is mostly **{_describe(m2)}**.",
                       f"From {y1} to {y2} the area became **{verdict}**: {gain / tot * 100:.1f}% greener, "
                       f"{loss / tot * 100:.1f}% less green, {ch[2] / tot * 100:.1f}% stable (all as a share of the valid area, {tot:.1f} km2)."]
    sec["notes"] = ["Snow, cloud and shadow pixels are masked, so percentages use the valid (clear in both years) area."] + meth.limits_for("ndvi")
    return sec


def water_text(pc):
    if pc is None:
        return "No water was detected in the start year, so a percentage change cannot be computed."
    if pc > 5:
        return "The water surface has **expanded**, which points to a higher water level or new water bodies."
    if pc < -5:
        return "The water surface has **shrunk**, which points to a lower water level or drying."
    return "The water surface is **about the same**."


def _water_section(p, res, im, S, both, trend, sid="water", title="Water", river=False, dam=False, cons=None):
    y1, y2 = p["y1"], p["y2"]
    w1, w2, wa = res["w1"], res["w2"], res["wa"]
    a1, a2, pc = wa[1] + wa[3], wa[2] + wa[3], pct(wa[1] + wa[3], wa[2] + wa[3])
    conf_lbl, conf_sub, conf_tone = confidence_summary(res.get("q1"), res.get("q2"), cons)
    sec = section(f"{sid}_{S}", stitle(title, S, both))
    valid = sum(wa) or 0.0
    sec["kpis"] = [kpi(f"Water surface {y1}", f"{a1:.2f} km2", f"{sh(a1, valid)} of valid area"),
                   kpi(f"Water surface {y2}", f"{a2:.2f} km2", f"{a2 - a1:+.2f} km2 · {sh(a2, valid)} of valid area"),
                   kpi("Change", sp(pc), None, "neutral"),
                   kpi("Water lost (% of valid area)", sh(wa[1], valid, 2), f"{wa[1]:.2f} km2", "neutral"),
                   kpi("Water gained (% of valid area)", sh(wa[2], valid, 2), f"{wa[2]:.2f} km2", "neutral"),
                   kpi("Data confidence", conf_lbl, conf_sub, conf_tone)]
    lv1, lv2 = w1.get("level_m"), w2.get("level_m")
    has_level = lv1 is not None and lv2 is not None and w1["level_n"] > 30 and w2["level_n"] > 30
    if has_level:
        sec["kpis"].append(kpi("Estimated shoreline level", f"{lv2:.0f} m", f"{lv2 - lv1:+.1f} m vs {y1}", "neutral"))
    u1, u2 = im["rgb1"], im["rgb2"]
    kind = "River channel" if river else "Water"
    sec["panels"] = [pnl(f"Satellite {y1}", u1["url"], sub=sat_sub(p, y1, u1["n"])),
                     pnl(f"Satellite {y2}", u2["url"], sub=sat_sub(p, y2, u2["n"])),
                     pnl(f"{kind} change {y1} to {y2}", u2["url"], res["wo"], "river" if river else "water")]
    if ok(res.get("unc")):
        sec["panels"].append(pnl("Observation confidence map", u2["url"], res["unc"], "confidence",
                                 "Minimum clear observations per pixel across both years"))
    names = (["Dried channel / new bar", "Bank erosion / widening", "Stable channel"] if river
             else [n for n, _ in gc.WATER_CLASSES[1:]])
    sec["charts"] = [bar("Water change", names, [{"label": "Area", "data": [round(x, 3) for x in wa[1:]],
                                                   "color": [c for _, c in gc.WATER_CLASSES[1:]]}], "km2")]
    sec["findings"] = [f"Water surface changed from **{a1:.2f} km2** to **{a2:.2f} km2** ({sp(pc)}). {water_text(pc)}"]
    if has_level:
        sec["findings"].append(f"The estimated shoreline elevation changed from **{lv1:.0f} m** to **{lv2:.0f} m** ({lv2 - lv1:+.1f} m).")
    if river:
        shifted = wa[1] + wa[2]
        sec["kpis"] += [kpi("Channel shifted", f"{shifted:.2f} km2", "erosion + dried channel", "bad"), kpi("Stable channel", f"{wa[3]:.2f} km2")]
        sec["findings"].append(f"**{wa[2]:.2f} km2** of land became water (bank erosion or widening) and **{wa[1]:.2f} km2** of water "
                               f"became land (dried channel or new sand bar). The shifted area equals **{shifted / (wa[3] or 1) * 100:.0f}%** "
                               "of the stable channel.")
    if dam:
        sec["findings"].append(f"**{wa[1]:.2f} km2** of former water is now land (drawdown zone), while **{wa[2]:.2f} km2** is newly flooded.")
    if trend:
        sec["charts"].append(line("Water surface over time", [str(t[0]) for t in trend],
                                  [{"label": "Water area (km2)", "data": [round(t[1], 3) for t in trend], "color": "#1864ab"}], "km2"))
        lv = [t[2] for t in trend]
        if sum(v is not None for v in lv) >= 3:
            sec["charts"].append(line("Estimated shoreline elevation", [str(t[0]) for t in trend],
                                      [{"label": "Elevation (m)", "data": [None if v is None else round(v, 1) for v in lv], "color": "#e8590c"}], "m"))
    sec["tables"] += _std_tables(p, "water", res.get("q1"), res.get("q2"))
    sec["notes"] = [f"Percentages use the valid area ({valid:.1f} km2, clear in both years).",
                    "Water is found from satellite colour (MNDWI) with snow and steep-terrain filters."] + meth.limits_for("water")
    return sec


def _urban_section(p, res, im):
    y1, y2 = p["y1"], p["y2"]
    u = res["us"]
    rows, area = u["rows"], u["area_km2"] or study_km2(p)
    r1, r2 = rows[0], rows[-1]
    b1, b2, p1, p2 = r1["built_km2"], r2["built_km2"], r1["pop"], r2["pop"]
    d1, d2 = p1 / area, p2 / area
    sec = section("urban", "Urban and population")
    sec["kpis"] = [kpi(f"Built-up area {y2}", f"{b2:.2f} km2", f"{b2 - b1:+.2f} km2"), kpi("Built-up growth", sp(pct(b1, b2)), None, "neutral"),
                   kpi(f"Population {y2} (est.)", f"{p2:,.0f}", sp(pct(p1, p2)), "neutral"),
                   kpi(f"Density {y2}", f"{d2:,.0f} /km2", f"{d2 - d1:+,.0f} vs {y1}", "neutral"),
                   kpi(f"Built-up share {y2}", f"{b2 / area * 100:.1f}%"),
                   kpi("People per km2 of built-up land", f"{p2 / b2:,.0f}" if b2 > 0 else "n/a")]
    u1, u2 = im["rgb1"], im["rgb2"]
    sec["panels"] = [pnl(f"Built-up land: existing and new, {y1} to {y2}", u2["url"], res["uo"], "urban", f"Drawn over the {y2} satellite image"),
                     pnl(f"Population density {y1}", u1["url"], res["d1"], "density"),
                     pnl(f"Population density {y2}", u2["url"], res["d2"], "density")]
    xs = [str(r["year"]) for r in rows]
    sec["charts"] = [line("Built-up land", xs, [{"label": "km2", "data": [round(r["built_km2"], 3) for r in rows], "color": "#4b4b4b"}], "km2"),
                     line("Estimated population", xs, [{"label": "People", "data": [round(r["pop"]) for r in rows], "color": "#d95f0e"}], "people")]
    sec["tables"] = [table("Built-up land and population", ["Year", "Built-up km2", "Population", "Density /km2"],
                           [[r["year"], round(r["built_km2"], 2), round(r["pop"]), round(r["pop"] / area)] for r in rows])]
    sec["findings"] = [f"Built-up land grew from **{b1:.2f}** to **{b2:.2f} km2** ({sp(pct(b1, b2))}).",
                       f"Estimated population moved from **{p1:,.0f}** to **{p2:,.0f}** ({sp(pct(p1, p2))}); average density from "
                       f"**{d1:,.0f}** to **{d2:,.0f}** people per km2."]
    ud = res.get("ud")
    if ok(ud) and sum(ud["sectors"]) > 0:
        tot, top = sum(ud["sectors"]), max(range(8), key=lambda i: ud["sectors"][i])
        rad = p["radius"]
        rl = [f"{rad * i / 4:.1f}-{rad * (i + 1) / 4:.1f} km" for i in range(4)]
        sec["charts"] += [bar("Where the new built-up land is (direction from the centre)", DIRS,
                              [{"label": "New built-up km2", "data": [round(x, 3) for x in ud["sectors"]], "color": "#e03131"}], "km2"),
                          bar("New built-up land by distance from the centre", rl,
                              [{"label": "New built-up km2", "data": [round(x, 3) for x in ud["rings"]], "color": "#e03131"}], "km2")]
        outer = ud["rings"][3] / (sum(ud["rings"]) or 1) * 100
        sec["findings"].append(f"Most new building is towards the **{DIRS[top]}** ({ud['sectors'][top] / tot * 100:.0f}% of new built-up land), "
                               f"and **{outer:.0f}%** of it is in the outer quarter of the study radius (sprawl).")
    sec["tables"] += _std_tables(p, "urban", fixed={"satellite": "JRC GHSL (modelled from Landsat and Sentinel-2)",
                                                    "resolution": "100 m", "availability": "Complete coverage (modelled product)"},
                                 season_text="not season dependent")
    sec["notes"] = ["Built-up land and population come from the JRC Global Human Settlement Layer (100 m, 5-year steps). "
                    "Values after 2020 are projections."] + meth.limits_for("urban")
    return sec


def summary_section(sections):
    sec = section("summary", "Summary")
    for s in sections:
        if s["findings"]:
            sec["findings"].append(f"**{s['title']}:** {s['findings'][0]}")
    sec["notes"] = ["Open the other tabs for maps, charts and tables. Summer and Winter results are in separate tabs."]
    return sec


def _water_jobs(p, S, with_trend=False):
    a, src, poly = (p["lat"], p["lon"], p["radius"]), p["source"], p.get("polygon")
    jobs = {"w1": partial(gc.water_year, *a, p["y1"], S, source=src, polygon=poly),
            "w2": partial(gc.water_year, *a, p["y2"], S, source=src, polygon=poly),
            "wa": partial(gc.water_areas, *a, p["y1"], p["y2"], S, source=src, polygon=poly),
            "wo": partial(gc.water_overlay, *a, p["y1"], p["y2"], S, source=src, polygon=poly),
            "unc": partial(gc.uncertainty_overlay, *a, p["y1"], p["y2"], S, src, "water", poly),
            "q1": partial(gc.image_quality, *a, p["y1"], S, src, "water", poly),
            "q2": partial(gc.image_quality, *a, p["y2"], S, src, "water", poly)}
    if with_trend:
        for y in _trend_years(p["y1"], p["y2"]):
            jobs[f"t{y}"] = partial(gc.water_year, *a, y, S, source=src, polygon=poly)
    return jobs


def _trend_rows(res):
    rows = [(int(k[1:]), v["water_km2"], v["level_m"] if v["level_n"] > 30 else None) for k, v in res.items() if k.startswith("t") and ok(v)]
    return sorted(rows) if len(rows) >= 2 else None


def run_change(p, progress):
    y1, y2, src, mods, poly = p["y1"], p["y2"], p["source"], p["modules"], p.get("polygon")
    a, both, notes, ims = (p["lat"], p["lon"], p["radius"]), p["season"] == "Both", [], {}
    out = base(p)
    progress(0.03, "Fetching satellite images")
    for S in seasons_of(p):
        got = gather({"rgb1": partial(gc.rgb_layer, *a, y1, S, source=src, polygon=poly),
                      "rgb2": partial(gc.rgb_layer, *a, y2, S, source=src, polygon=poly)},
                     progress, 0.03, 0.2, "Fetching satellite images")
        try:
            need(got, ["rgb1", "rgb2"], f"{y1} or {y2} ({S})")
            ims[S] = got
        except LookupError as e:
            notes.append(str(e))
    if not ims:
        raise LookupError(notes[0])
    first = next(iter(ims.values()))
    cons = gc.comparison_consistency(y1, y2, src)
    out["meta"].update({"scenes": {str(y1): first["rgb1"]["n"], str(y2): first["rgb2"]["n"]},
                        "sensors": {str(y): gc.sensor_label(y, src) for y in (y1, y2)}, "consistency": cons})
    notes += cons["warnings"]
    units = [(m, S) for m in mods if m != "urban" for S in ims] + ([("urban", next(iter(ims)))] if "urban" in mods else [])
    share_frac, done = 0.78 / max(len(units), 1), 0.2
    secs = []
    for m, S in units:
        lo, hi = done, done + share_frac
        im = ims[S]
        try:
            if m == "ndvi":
                jobs = {"s1": partial(gc.ndvi_year, *a, y1, S, source=src, polygon=poly),
                        "s2": partial(gc.ndvi_year, *a, y2, S, source=src, polygon=poly),
                        "o1": partial(gc.ndvi_overlay, *a, y1, S, source=src, polygon=poly),
                        "o2": partial(gc.ndvi_overlay, *a, y2, S, source=src, polygon=poly),
                        "co": partial(gc.change_overlay, *a, y1, y2, S, source=src, polygon=poly),
                        "ca": partial(gc.change_areas, *a, y1, y2, S, source=src, polygon=poly),
                        "unc": partial(gc.uncertainty_overlay, *a, y1, y2, S, src, "veg", poly),
                        "q1": partial(gc.image_quality, *a, y1, S, src, "veg", poly),
                        "q2": partial(gc.image_quality, *a, y2, S, src, "veg", poly)}
                if p.get("trend"):
                    jobs.update({f"t{y}": partial(gc.ndvi_year, *a, y, S, source=src, polygon=poly) for y in _trend_years(y1, y2)})
                res = gather(jobs, progress, lo, hi, f"Vegetation analysis ({S})")
                need(res, ["s1", "s2", "o1", "o2", "co", "ca"], "the vegetation analysis")
                tr = sorted((int(k[1:]), v["mean"] or 0.0, _veg(v["areas"])) for k, v in res.items() if k.startswith("t") and ok(v))
                secs.append(_ndvi_section(p, res, im, S, both, tr if len(tr) >= 2 else None, cons))
            elif m == "water":
                res = gather(_water_jobs(p, S, p.get("trend")), progress, lo, hi, f"Water analysis ({S})")
                need(res, ["w1", "w2", "wa", "wo"], "the water analysis")
                secs.append(_water_section(p, res, im, S, both, _trend_rows(res), cons=cons))
            else:
                res = gather({"us": partial(gc.urban_series, *a, y1, y2, polygon=poly),
                              "uo": partial(gc.urban_overlay, *a, y1, y2, polygon=poly),
                              "d1": partial(gc.density_overlay, *a, y1, polygon=poly),
                              "d2": partial(gc.density_overlay, *a, y2, polygon=poly),
                              "ud": partial(gc.urban_direction, *a, y1, y2, polygon=poly)}, progress, lo, hi, "Urban analysis")
                need(res, ["us", "uo", "d1", "d2"], "the urban analysis")
                secs.append(_urban_section(p, res, im))
        except Exception as e:
            notes.append(f"{m.upper()} analysis ({S}) failed - {e}")
        done = hi
    if not secs:
        raise RuntimeError(notes[-1] if notes else "Nothing to analyse.")
    out["sections"] = ([summary_section(secs)] if len(secs) > 1 else []) + secs
    out["notes"] = notes
    return out


# ----------------------------------------------------------------------
# 3. Hazard
# ----------------------------------------------------------------------
def _flood_section(p, rise, sid, title, what, base_url):
    a, y2, poly = (p["lat"], p["lon"], p["radius"]), p["y2"], p.get("polygon")
    fz = gc.flood_zones(*a, rise, y2, polygon=poly)
    pl = osm.get_places(gc.region_bounds(*a, poly), ["Education", "Health", "Government"], None)
    cp = []
    if pl["items"]:
        try:
            risk_at = gc.zone_at_points([(i["lat"], i["lon"]) for i in pl["items"]], rise)
            cp = [dict(i, risk=z) for i, z in zip(pl["items"], risk_at) if z >= 1]
        except Exception as e:
            pl["error"] = str(e)
    cp.sort(key=lambda i: -i["risk"])
    A, P, B = fz["area_km2"], fz["pop"], fz["built_km2"]
    direct = slice(1, 4)
    sec = section(sid, title)
    sec["kpis"] = [kpi(f"Area at or below +{rise:g} m above drainage", f"{sum(A[direct]):.2f} km2", f"{sh(sum(A[direct]), study_km2(p))} of the study area", "bad"),
                   kpi("People exposed (est.)", f"{sum(P[direct]):,.0f}", f"of {sum(P):,.0f} in all zones", "bad"),
                   kpi("Built-up land exposed", f"{sum(B[direct]):.2f} km2", None, "bad"),
                   kpi("Schools / hospitals in high exposure zones", str(sum(1 for i in cp if i["risk"] >= 3)), f"{len(cp)} in exposure zones", "bad")]
    mk = [{"lat": i["lat"], "lon": i["lon"], "label": f"{i['name'] or '(unnamed)'} - {i['cat']} - {gc.RISK_NAMES[i['risk'] - 1]} exposure",
           "color": gc.RISK_COLORS[i["risk"] - 1]} for i in cp]
    sec["panels"] = [pnl(f"Flood exposure screening (+{rise:g} m)", base_url, fz["url"], "risk", "Red = lowest land next to the water (screening, not a forecast)", mk),
                     pnl("Schools, hospitals and offices in exposure zones", base_url, None, None,
                         "Dot colour = exposure class of the place" if mk else "No places found in exposure zones", mk)]
    sec["charts"] = [bar("People by exposure zone", gc.RISK_NAMES, [{"label": "People", "data": [round(x) for x in P], "color": gc.RISK_COLORS}], "people"),
                     bar("Area by exposure zone", gc.RISK_NAMES, [{"label": "km2", "data": [round(x, 3) for x in A], "color": gc.RISK_COLORS}], "km2")]
    heights = [f"up to {t:g} m" for t in fz["thresholds_m"]]
    slope = fz.get("slope_deg") or [None] * 4
    sec["tables"] = [table("Exposure by zone", ["Exposure", "Height above drainage (HAND)", "Area km2", "% of study area", "People", "Built-up km2", "Mean slope (deg)"],
                           [[gc.RISK_NAMES[i], heights[i], round(A[i], 2), sh(A[i], study_km2(p)), round(P[i]), round(B[i], 2),
                             "-" if slope[i] is None else round(slope[i], 1)] for i in (3, 2, 1, 0)]),
                   table("How the zones are defined (assumptions)", ["Item", "Value"],
                         [["Terrain data", fz["method"]["dataset"]], ["Rule", fz["method"]["rule"]],
                          ["Water rise assumed", f"{rise:g} m (your input; a scenario, not a forecast)"],
                          ["Meaning", fz["method"]["meaning"]],
                          ["Slope", "Mean slope is shown for information; zones are defined by height above drainage only."],
                          ["Check against history", "Run Scientific Validation > Flood exposure to compare with recorded floods."]])]
    sec["tables"] += _std_tables(p, "flood", fixed={"satellite": "none (terrain model)", "resolution": "about 90 m (HAND), 100 m (population)",
                                                    "availability": "Complete coverage (static terrain model)"}, season_text="not season dependent")
    if cp:
        sec["tables"].append(table("Critical places inside exposure zones (OpenStreetMap)", ["Place", "Type", "Exposure"],
                                   [[i["name"] or "(unnamed)", i["cat"], gc.RISK_NAMES[i["risk"] - 1]] for i in cp[:40]]))
    worst = max(range(4), key=lambda i: P[i]) if sum(P) > 0 else None
    sec["findings"] = [f"Screening for a rise of **{rise:g} m** in {what}: about **{sum(P[direct]):,.0f} people** and **{sum(B[direct]):.2f} km2** of "
                       "built-up land lie within that height above the river or water body. This is potential exposure, not a predicted flood."]
    if worst is not None:
        sec["findings"].append(f"Most people live in the **{gc.RISK_NAMES[worst].lower()}-exposure** zone ({P[worst]:,.0f}); "
                               f"the **very high** zone holds {P[3]:,.0f}.")
    if pl["error"]:
        sec["notes"].append(f"OpenStreetMap places could not be loaded ({pl['error']}), so critical places are missing.")
    sec["notes"].append("Exposure is based on height above the nearest drainage (MERIT Hydro, about 90 m).")
    sec["notes"] += meth.limits_for("flood")
    return sec


def _glacier_sections(p, rise, cons=None):
    a, y1, y2, src, poly = (p["lat"], p["lon"], p["radius"]), p["y1"], p["y2"], p["source"], p.get("polygon")
    jobs = {"i1": partial(gc.ice_year, *a, y1, src, polygon=poly),
            "i2": partial(gc.ice_year, *a, y2, src, polygon=poly),
            "ic": partial(gc.ice_change, *a, y1, y2, src, polygon=poly),
            "mz": partial(gc.melt_zones, *a, y2, src, polygon=poly),
            "g1": partial(gc.rgb_layer, *a, y1, gc.ICE_SEASON, source=src, polygon=poly),
            "g2": partial(gc.rgb_layer, *a, y2, gc.ICE_SEASON, source=src, polygon=poly),
            "unc": partial(gc.uncertainty_overlay, *a, y1, y2, gc.ICE_SEASON, src, "ice", poly),
            "q1": partial(gc.image_quality, *a, y1, gc.ICE_SEASON, src, "ice", poly),
            "q2": partial(gc.image_quality, *a, y2, gc.ICE_SEASON, src, "ice", poly)}
    if p.get("trend"):
        jobs.update({f"t{y}": partial(gc.ice_year, *a, y, src, polygon=poly) for y in _trend_years(y1, y2, 8)})
    res = gather(jobs)
    need(res, ["i1", "i2", "ic", "g1", "g2"], f"glacier imagery for {y1} or {y2} (Aug-Oct)")
    i1, i2, ic, g1, g2 = res["i1"], res["i2"], res["ic"], res["g1"], res["g2"]
    pc = pct(i1["ice_km2"], i2["ice_km2"])
    per_decade = None if pc is None else pc / max(y2 - y1, 1) * 10
    lo1, lo2 = i1["p10"], i2["p10"]
    dlow = None if lo1 is None or lo2 is None else lo2 - lo1
    verdict = ("Retreating (melting)" if (pc is not None and pc <= -5) or (dlow is not None and dlow >= 50)
               else "Advancing" if pc is not None and pc >= 5 and dlow is not None and dlow <= -50 else "Broadly stable")
    tone = "bad" if verdict.startswith("Retreating") else "good" if verdict == "Advancing" else "neutral"
    rate = (i2["ice_km2"] - i1["ice_km2"]) / max(y2 - y1, 1)
    conf_lbl, conf_sub, conf_tone = confidence_summary(res.get("q1"), res.get("q2"), cons)
    sec = section("glacier", "Glacier change")
    v_ice = sum(ic["areas"]) or 0.0
    sec["kpis"] = [kpi(f"Ice and snow area {y1}", f"{i1['ice_km2']:.2f} km2", f"{sh(i1['ice_km2'], i1['valid_km2'])} of valid area"),
                   kpi(f"Ice and snow area {y2}", f"{i2['ice_km2']:.2f} km2", f"{sp(pc)} · {sh(i2['ice_km2'], i2['valid_km2'])} of valid area", "bad" if (pc or 0) < 0 else "good"),
                   kpi("Average change", f"{rate:+.2f} km2 / year", f"{sp(per_decade)} per decade", tone),
                   kpi("Glacier status", verdict, None, tone),
                   kpi("Data confidence", conf_lbl, conf_sub, conf_tone)]
    if dlow is not None:
        sec["kpis"].append(kpi("Lower limit of ice", f"{lo2:.0f} m", f"{dlow:+.0f} m vs {y1}", "bad" if dlow > 0 else "good"))
    lost, gained = ic["areas"][1], ic["areas"][2]
    sec["kpis"] += [kpi("Ice lost (% of valid area)", sh(lost, v_ice, 2), f"{lost:.2f} km2", "bad"),
                    kpi("Ice gained (% of valid area)", sh(gained, v_ice, 2), f"{gained:.2f} km2", "good")]
    sec["panels"] = [pnl(f"Satellite {y1} (Aug-Oct)", g1["url"], sub=sat_sub(p, y1, g1["n"])),
                     pnl(f"Satellite {y2} (Aug-Oct)", g2["url"], sub=sat_sub(p, y2, g2["n"])),
                     pnl(f"Glacier change {y1} to {y2}", g2["url"], ic["url"], "ice", "Red = ice lost, blue = ice gained")]
    if ok(res.get("unc")):
        sec["panels"].append(pnl("Observation confidence map", g2["url"], res["unc"], "confidence",
                                 "Minimum clear observations per pixel across both years"))
    keys = sorted(set(i1["bands"]) | set(i2["bands"]) | set(ic["lost_bands"]), key=float)
    lab = [f"{k}-{int(k) + gc.BAND_M} m" for k in keys]
    sec["charts"] = [bar("Ice area by elevation band", lab,
                         [{"label": str(y1), "data": [round(i1["bands"].get(k, 0), 3) for k in keys], "color": "#9db8c9"},
                          {"label": str(y2), "data": [round(i2["bands"].get(k, 0), 3) for k in keys], "color": "#1d4ed8"}], "km2"),
                    bar(f"Where ice was lost, {y1} to {y2}", lab,
                        [{"label": "Ice lost", "data": [round(ic["lost_bands"].get(k, 0), 3) for k in keys], "color": "#d7263d"}], "km2")]
    tr = sorted((int(k[1:]), v["ice_km2"], v["p10"]) for k, v in res.items() if k.startswith("t") and ok(v))
    if len(tr) >= 2:
        xs = [str(t[0]) for t in tr]
        sec["charts"].append(line("Ice and snow area over time", xs, [{"label": "km2", "data": [round(t[1], 3) for t in tr], "color": "#1d4ed8"}], "km2"))
        if sum(t[2] is not None for t in tr) >= 2:
            sec["charts"].append(line("Lower limit of the ice (10th percentile elevation)", xs,
                                      [{"label": "m", "data": [None if t[2] is None else round(t[2]) for t in tr], "color": "#d7263d"}], "m"))
    top_lost = max(ic["lost_bands"], key=ic["lost_bands"].get) if ic["lost_bands"] else None
    sec["findings"] = [f"Ice and snow cover changed from **{i1['ice_km2']:.2f}** to **{i2['ice_km2']:.2f} km2** ({sp(pc)}), about "
                       f"**{rate:+.2f} km2 per year**; **{lost:.2f} km2** was lost and **{gained:.2f} km2** gained.",
                       f"Verdict: **{verdict}**." + (f" The lower limit of the ice moved from {lo1:.0f} m to {lo2:.0f} m ({dlow:+.0f} m)." if dlow is not None else "")]
    if top_lost:
        sec["findings"].append(f"Most melt happened at **{top_lost}-{int(top_lost) + gc.BAND_M} m** elevation.")
    sec["tables"] += _std_tables(p, "glacier", res.get("q1"), res.get("q2"))
    sec["notes"] = ["Ice is mapped from late-summer imagery (Aug-Oct) with NDSI."] + meth.limits_for("glacier")
    out = [sec]
    mz = res["mz"]
    if ok(mz):
        z = section("melt", "Melt exposure (exploratory)")
        names = ["Low (upper quarter)", "Moderate", "High", "Very high (lowest quarter)"]
        mv = sum(mz["areas"]) or 0.0
        z["kpis"] = [kpi("Very high exposure ice", f"{mz['areas'][3]:.2f} km2", f"{sh(mz['areas'][3], mv, 0)} of mapped ice · below {mz['p25']:.0f} m", "bad"),
                     kpi("High exposure ice", f"{mz['areas'][2]:.2f} km2", f"{mz['p25']:.0f} - {mz['p50']:.0f} m", "bad"),
                     kpi("Moderate", f"{mz['areas'][1]:.2f} km2", f"{mz['p50']:.0f} - {mz['p75']:.0f} m"),
                     kpi("Low exposure ice", f"{mz['areas'][0]:.2f} km2", f"above {mz['p75']:.0f} m", "good")]
        z["panels"] = [pnl(f"Satellite {y2} (Aug-Oct)", g2["url"], sub=sat_sub(p, y2, g2["n"])),
                       pnl(f"Melt exposure zones {y2}", g2["url"], mz["url"], "melt", "Red = lowest ice (exploratory, elevation only)")]
        z["charts"] = [bar(f"Glacier area by melt-exposure zone ({y2})", names, [{"label": "km2", "data": [round(x, 3) for x in mz["areas"]], "color": gc.RISK_COLORS}], "km2")]
        z["findings"] = [f"The lowest quarter of the glacier (below **{mz['p25']:.0f} m**) is in the **very high** melt-exposure zone."]
        z["notes"] = ["Zones split the mapped ice into elevation quartiles."] + meth.limits_for("melt")
        z["tables"] = _std_tables(p, "melt", res.get("q2"), res.get("q2"))[:1]
        out.append(z)
    try:
        emin = max(2000.0, (i1["p5"] if i1["p5"] is not None else (i1["min"] or 3000.0)) - 300.0)
        gl = gc.glacial_lakes(*a, y1, y2, round(emin), src, polygon=poly)
        if ok(gl) and gl["areas"][1] + gl["areas"][2] + gl["areas"][3] > 0:
            l1, l2 = gl["areas"][1] + gl["areas"][3], gl["areas"][2] + gl["areas"][3]
            lk = section("lakes", "Glacial lakes")
            lk["kpis"] = [kpi(f"Lake area {y1}", f"{l1:.3f} km2"), kpi(f"Lake area {y2}", f"{l2:.3f} km2", sp(pct(l1, l2)), "bad" if l2 > l1 else "good"),
                          kpi("New lake area", f"{gl['areas'][2]:.3f} km2", None, "bad")]
            lk["panels"] = [pnl(f"Lakes at glacier height, {y1} to {y2}", g2["url"], gl["url"], "water", f"Water above {emin:.0f} m")]
            warn = ("Growing lakes beside melting ice can burst suddenly (GLOF risk); verify locally." if l2 > l1 else "No growth of lakes was detected.")
            lk["findings"] = [f"Water above **{emin:.0f} m** changed from **{l1:.3f}** to **{l2:.3f} km2** ({sp(pct(l1, l2))}). {warn}"]
            lk["notes"] = ["Detected from satellite colour."] + meth.limits_for("lakes")
            out.append(lk)
    except Exception as e:
        out[0]["notes"].append(f"Glacial lake check failed - {e}")
    try:
        out.append(_flood_section(p, rise, "flood", "Downstream flood exposure (screening)", "melt-water or a glacial lake", g2["url"]))
    except Exception as e:
        out[0]["notes"].append(f"Downstream flood risk failed - {e}")
    return out


def run_hazard(p, progress):
    target, rise, src, poly = p["target"], p["rise"], p["source"], p.get("polygon")
    a, out, both = (p["lat"], p["lon"], p["radius"]), base(p), p["season"] == "Both"
    cons = gc.comparison_consistency(p["y1"], p["y2"], src)
    out["meta"]["consistency"] = cons
    out["meta"]["sensors"] = {str(y): gc.sensor_label(y, src) for y in (p["y1"], p["y2"])}
    progress(0.05, "Analysing satellite imagery")
    if target == "glacier":
        out["sections"] = _glacier_sections(p, rise, cons)
        out["notes"].extend(cons["warnings"])
        return out
    ims, notes = {}, list(cons["warnings"])
    for S in seasons_of(p):
        got = gather({"rgb1": partial(gc.rgb_layer, *a, p["y1"], S, source=src, polygon=poly),
                      "rgb2": partial(gc.rgb_layer, *a, p["y2"], S, source=src, polygon=poly)})
        try:
            need(got, ["rgb1", "rgb2"], f"{p['y1']} or {p['y2']} ({S})")
            ims[S] = got
        except LookupError as e:
            notes.append(str(e))
    if not ims:
        raise LookupError(notes[-1] if notes else "No satellite imagery found.")
    title = "River channel change" if target == "river" else "Reservoir water extent"
    share_frac, done = 0.6 / len(ims), 0.1
    for S, im in ims.items():
        res = gather(_water_jobs(p, S, p.get("trend")), progress, done, done + share_frac, f"Measuring the water surface ({S})")
        need(res, ["w1", "w2", "wa", "wo"], "the water analysis")
        out["sections"].append(_water_section(p, res, im, S, both, _trend_rows(res), "extent", title, river=target == "river", dam=target == "dam", cons=cons))
        done += share_frac
    progress(0.8, "Mapping flood risk from terrain")
    what = "the reservoir behind the dam" if target == "dam" else "the river"
    first = next(iter(ims.values()))
    out["sections"].append(_flood_section(p, rise, "flood", "Downstream and shoreline flood exposure (screening)" if target == "dam" else "Flood exposure (screening)",
                                          what, first["rgb2"]["url"]))
    out["notes"].extend(notes)
    return out


# ----------------------------------------------------------------------
# 4. Air quality
# ----------------------------------------------------------------------
WHO = {"pm2_5": 5, "pm10": 15, "nitrogen_dioxide": 10}
LABELS = {"us_aqi": "US AQI", "pm2_5": "PM2.5", "pm10": "PM10", "nitrogen_dioxide": "NO2", "ozone": "Ozone",
          "sulphur_dioxide": "SO2", "carbon_monoxide": "CO"}


def _aqi_section(p, res):
    y1, y2 = p["y1"], p["y2"]
    s1, s2, now = res.get("s1"), res.get("s2"), res.get("now")
    sec = section("aqi", "Air quality index", bg="street")
    if ok(now) and now.get("us_aqi") is not None:
        lab, _ = aq.level(now["us_aqi"])
        sec["kpis"].append(kpi("Air quality now (US AQI, model estimate)", f"{now['us_aqi']:.0f}", f"{lab} · current model estimate", "bad" if now["us_aqi"] > 100 else "good"))
    for y, s in ((y1, s1), (y2, s2)):
        if ok(s):
            lab, _ = aq.level(s["mean"]["us_aqi"])
            sec["kpis"].append(kpi(f"Average of daily AQI {y}", f"{s['mean']['us_aqi']:.0f}", f"{lab} · {s['coverage']['days_pct']:.0f}% of days valid", "bad" if s["mean"]["us_aqi"] > 100 else "good"))
    if ok(s1) and ok(s2):
        d = pct(s1["mean"]["us_aqi"], s2["mean"]["us_aqi"])
        sec["kpis"].append(kpi("Change in average AQI", sp(d), "lower is better", "good" if (d or 0) <= 0 else "bad"))
        sec["findings"].append(f"Average AQI moved from **{s1['mean']['us_aqi']:.0f}** ({y1}) to **{s2['mean']['us_aqi']:.0f}** ({y2}), a change of "
                               f"**{sp(d)}**. PM2.5 went from {s1['mean']['pm2_5']:.1f} to {s2['mean']['pm2_5']:.1f} ug/m3 (WHO yearly guideline: 5).")
    for y, s in ((y1, s1), (y2, s2)):
        if ok(s):
            sec["findings"].append(f"In **{y}** {s['categories']['Good'] / s['days'] * 100:.0f}% of days had Good air; the worst day was "
                                   f"**{s['worst_day']}** (AQI {s['worst_aqi']:.0f}).")
    ds = [{"label": str(y), "data": [None if m is None else round(m["us_aqi"], 1) for m in s["months"]], "color": c}
          for (y, s), c in zip(((y1, s1), (y2, s2)), ("#94a3b8", "#0f9d8a")) if ok(s)]
    if ds:
        sec["charts"].append(line("Monthly average AQI", MONTHS, ds, "AQI"))
    ds = [{"label": l, "color": c, "data": [round(s["categories"][l] / s["days"] * 100, 1) if ok(s) else 0 for s in (s1, s2)]} for _, l, c in aq.AQI_LEVELS]
    sec["charts"].append(bar("Share of days by AQI level", [str(y1), str(y2)], ds, "% of days", horizontal=True, stacked=True))
    if ok(s1) or ok(s2):
        rows = [[LABELS[v]] + [("-" if not ok(s) or s["mean"][v] is None else round(s["mean"][v], 1)) for s in (s1, s2)] + [WHO.get(v, "-")] for v in aq.VARS]
        sec["tables"].append(table("Average pollutant levels (ug/m3; AQI has no unit)", ["Pollutant", str(y1), str(y2), "WHO yearly guide"], rows))
    dq = [[y, s["meta"]["data_kind"], f"{s['coverage']['days_valid']} of {s['coverage']['days_expected']} days ({s['coverage']['days_pct']:.0f}%)",
           "n/a" if s["coverage"]["missing_pct"] is None else f"{s['coverage']['missing_pct']:.1f}%",
           s["meta"]["retrieved_at"].replace("T", " ").replace("+00:00", " UTC")] for y, s in ((y1, s1), (y2, s2)) if ok(s)]
    if dq:
        sec["tables"].append(table("Data source and quality (CAMS model data, not ground measurements)",
                                   ["Year", "Data kind", "Valid days", "Missing hourly values", "Retrieved"], dq))
    wk = res.get("week")
    if ok(wk):
        sec["charts"].append(line("Hourly AQI: last 3 days (recent model data) and next 2 days (FORECAST)",
                                  [t.replace("T", " ") for t in wk["times"]],
                                  [{"label": "Recent (model)", "data": [v if k == "recent" else None for v, k in zip(wk["us_aqi"], wk["kind"])], "color": "#0f9d8a"},
                                   {"label": "Forecast", "data": [v if k == "forecast" else None for v, k in zip(wk["us_aqi"], wk["kind"])], "color": "#e8590c"}], "AQI"))
    sec["tables"].append(table("Analysis information", ["Item", "Value"],
                               [["Study area", f"{study_km2(p):.0f} km2 around {p['lat']:.4f}, {p['lon']:.4f} (model cell about 45 km)"],
                                ["Analysis period", f"{y1} and {y2}, all days with enough hourly data"],
                                ["Source", f"{aq.SOURCE['name']} ({aq.SOURCE['model']}); {aq.SOURCE['kind']}"],
                                ["Daily AQI", aq.METHOD["daily"]], ["Monthly", aq.METHOD["monthly"]], ["Yearly", aq.METHOD["yearly"]],
                                ["Breakpoints", aq.METHOD["breakpoints"]], ["Unit", aq.METHOD["units"]]]))
    miss = [y for y, s in ((y1, s1), (y2, s2)) if not ok(s)]
    if miss:
        sec["notes"].append(f"No model data for {', '.join(map(str, miss))}: model data starts in August 2022.")
    sec["notes"].append("AQI = US EPA index calculated from CAMS atmospheric-MODEL data (about 45 km resolution).")
    sec["notes"] += meth.limits_for("aqi")
    return sec


def _sat_section(p, res):
    y1, y2 = p["y1"], p["y2"]
    sec = section("sat", "Satellite pollution maps", bg="street")
    for key, s in gc.S5P.items():
        name = s["label"].split(" (")[0]
        a, b = res.get(f"{key}1"), res.get(f"{key}2")
        if ok(a) and ok(b) and a["mean"] is not None and b["mean"] is not None:
            d = pct(a["mean"], b["mean"])
            sec["kpis"] += [kpi(f"{name} {y1}", f"{a['mean']:.2f}", s["unit"]), kpi(f"{name} {y2}", f"{b['mean']:.2f}", f"{sp(d)} vs {y1}", "bad" if (d or 0) > 0 else "good")]
            sec["charts"].append(line(f"{s['label']}: monthly mean", MONTHS,
                                      [{"label": str(y1), "data": [None if v is None else round(v, 3) for v in a["months"]], "color": "#94a3b8"},
                                       {"label": str(y2), "data": [None if v is None else round(v, 3) for v in b["months"]], "color": "#d7263d"}], s["unit"]))
            sec["findings"].append(f"{s['label']} over the study area changed by **{sp(d)}** between {y1} and {y2}.")
        for tag, y in (("1", y1), ("2", y2)):
            if ok(res.get(f"o_{key}{tag}")):
                sec["panels"].append(pnl(f"{name} {y}", None, res[f"o_{key}{tag}"], key, "Yearly mean"))
        if ok(res.get(f"c_{key}")):
            sec["panels"].append(pnl(f"{name} change {y1} to {y2}", None, res[f"c_{key}"], "diff", "Red = more pollution, blue = less"))
    sec["tables"].append(info_table(p, "sat", "yearly mean", fixed={"satellite": "Sentinel-5P TROPOMI", "resolution": "about 1 km",
                                                                    "availability": "see maps (gaps where clouds block the sensor)"}))
    sec["notes"] = ["Sentinel-5P/TROPOMI measures pollutant amounts in the whole atmospheric column (1 km pixels, from mid-2018)."]
    return sec


def run_air(p, progress):
    a, y1, y2, poly = (p["lat"], p["lon"], p["radius"]), p["y1"], p["y2"], p.get("polygon")
    out = base(p)
    progress(0.05, "Reading air-quality data")
    res = gather({"s1": partial(aq.year_summary, p["lat"], p["lon"], y1), "s2": partial(aq.year_summary, p["lat"], p["lon"], y2),
                  "now": partial(aq.now, p["lat"], p["lon"]), "week": partial(aq.seven_days, p["lat"], p["lon"])},
                 progress, 0.05, 0.4, "Reading air-quality data")
    if isinstance(res["s1"], Err) and isinstance(res["s2"], Err):
        raise RuntimeError(f"Air-quality service unavailable ({res['s1'].msg}). Check the internet connection.")
    sat_ok = y1 >= 2018 and y2 >= 2018
    if sat_ok:
        sj = {}
        for key in gc.S5P:
            for t, y in (("1", y1), ("2", y2)):
                sj[f"{key}{t}"] = partial(gc.s5p_year, *a, y, key, polygon=poly)
                sj[f"o_{key}{t}"] = partial(gc.s5p_overlay, *a, y, key, polygon=poly)
            sj[f"c_{key}"] = partial(gc.s5p_change_overlay, *a, y1, y2, key, polygon=poly)
        res.update(gather(sj, progress, 0.4, 0.95, "Reading Sentinel-5P satellite data"))
    out["sections"].append(_aqi_section(p, res))
    if sat_ok:
        out["sections"].append(_sat_section(p, res))
    else:
        out["notes"].append("Satellite pollution maps need years from 2018 onward.")
    return out


# ----------------------------------------------------------------------
# 5. Places (OpenStreetMap)
# ----------------------------------------------------------------------
def run_places(p, progress):
    cats, y1, y2 = p["cats"], p["y1"], p["y2"]
    bbox = gc.region_bounds(p["lat"], p["lon"], p["radius"], p.get("polygon"))
    out = base(p)
    progress(0.1, f"Loading places mapped by the end of {y2}")
    now = osm.get_places(bbox, cats, y2)
    progress(0.5, f"Loading places mapped by the end of {y1}")
    then = osm.get_places(bbox, cats, y1)
    if now["error"] and then["error"]:
        raise RuntimeError(f"OpenStreetMap servers did not answer: {now['error']}.")
    ids1, ids2 = {i["id"] for i in then["items"]}, {i["id"] for i in now["items"]}
    items = [dict(i, status="existing" if i["id"] in ids1 else "new") for i in now["items"]]
    items += [dict(i, status="removed") for i in then["items"] if i["id"] not in ids2]
    mk = lambda i: {"lat": i["lat"], "lon": i["lon"], "label": i["name"] or f"({i['cat']}, unnamed)", "color": osm.COLORS[i["cat"]],
                    "cat": i["cat"], "status": i["status"]}
    n_new, n_gone = sum(i["status"] == "new" for i in items), sum(i["status"] == "removed" for i in items)
    out["meta"]["places_retrieved"] = {str(y2): now.get("retrieved_at"), str(y1): then.get("retrieved_at")}
    sec = section("places", "Places", bg="street", filters=True)
    sec["kpis"] = [kpi(f"Mapped by end of {y1}", str(len(ids1))), kpi(f"Mapped by end of {y2}", str(len(ids2))),
                   kpi(f"New since {y1}", str(n_new), None, "good"), kpi("No longer mapped", str(n_gone), None, "bad")]
    sec["panels"] = [pnl(f"Mapped by end of {y1}", None, None, None, f"{len(ids1)} places", [mk(i) for i in items if i["status"] in ("existing", "removed")]),
                     pnl(f"Mapped by end of {y2}", None, None, None, f"{len(ids2)} places", [mk(i) for i in items if i["status"] in ("existing", "new")]),
                     pnl(f"What changed, {y1} to {y2}", None, None, None, "Green ring = new, dashed = no longer mapped", [mk(i) for i in items if i["status"] != "existing"])]
    rows = [[c, sum(1 for i in then["items"] if i["cat"] == c), sum(1 for i in now["items"] if i["cat"] == c),
             sum(1 for i in items if i["cat"] == c and i["status"] == "new"), sum(1 for i in items if i["cat"] == c and i["status"] == "removed")] for c in cats]
    sec["charts"] = [bar("Places by category", cats, [{"label": str(y1), "data": [r[1] for r in rows], "color": "#94a3b8"},
                                                      {"label": str(y2), "data": [r[2] for r in rows], "color": "#0f9d8a"}], "places")]
    sec["tables"] = [table("Change by category", ["Category", str(y1), str(y2), "New", "No longer mapped"], rows)]
    new = [i for i in items if i["status"] == "new"]
    if new:
        sec["tables"].append(table(f"New places since {y1} (first 60)", ["Name", "Category"], [[i["name"] or "(unnamed)", i["cat"]] for i in new[:60]]))
    top = max(rows, key=lambda r: r[3]) if rows and n_new else None
    sec["findings"] = [f"**{n_new}** places were added and **{n_gone}** are no longer mapped between {y1} and {y2}."]
    if now["status"] == "empty" and then["status"] == "empty":
        sec["findings"] = ["The OpenStreetMap server answered correctly: **no places of the chosen categories are mapped** in this area "
                           "(this is not a server failure)."]
    rt = lambda r: (r["retrieved_at"] or "-").replace("T", " ").replace("+00:00", " UTC")
    sec["tables"].append(table("Data retrieval", ["Year", "Result", "Places", "Last successful retrieval"],
                               [[y, {"ok": "places found", "empty": "answered: none found", "failed": "FAILED"}[r["status"]],
                                 len(r["items"]), rt(r)] for y, r in ((y1, then), (y2, now))]))
    if top:
        sec["findings"].append(f"Most new places are in the **{top[0]}** category ({top[3]}).")
    for lab, r in ((str(y2), now), (str(y1), then)):
        if r["error"]:
            sec["notes"].append(f"Could not load OpenStreetMap for {lab}: {r['error']}. Counts for that year are incomplete.")
    sec["tables"].append(info_table(p, "places", "dates as stated", fixed={"satellite": "none (vector data)", "resolution": "vector (exact positions)",
                                                                           "availability": "see 'Data retrieval'"}))
    sec["notes"] += meth.limits_for("places")
    out["sections"] = [sec]
    return out


# ----------------------------------------------------------------------
# 6. Scientific validation
# ----------------------------------------------------------------------
def _pc(x, d=1):
    return "n/a" if x is None else f"{x * 100:.{d}f}%"


def validation_section(p, res):
    a = res["analysis"]
    sec = section(f"validation_{a}", f"Scientific validation: {validation.ANALYSES.get(a, a)}", bg="street")
    ref = res.get("reference")
    if not res["available"]:
        sec["findings"] = [f"**No validation could be made.** {res['reason']}"]
        sec["notes"] = ["TerraLens never reports an accuracy it did not measure."]
        if isinstance(ref, str):
            sec["tables"] = [table("Reference", ["Item", "Value"], [["Dataset", ref]])]
        return sec
    c = res.get("classification")
    if c:
        pos = c["classes"][1]
        ci = c.get("overall_ci95")
        ci_txt = f" (±{_pc(ci, 1)})" if ci is not None else ""
        sec["kpis"] = [kpi("Overall accuracy", f"{_pc(c['overall_accuracy'])}{ci_txt}", f"{c['total']:,} pixels compared (95% CI)"),
                       kpi(f"Producer's accuracy ({pos['label']})", _pc(pos["producers_accuracy"]), "share of reference pixels the map found"),
                       kpi(f"User's accuracy ({pos['label']})", _pc(pos["users_accuracy"]), "share of mapped pixels that are correct"),
                       kpi(f"F1-score ({pos['label']})", "n/a" if pos["f1"] is None else f"{pos['f1']:.3f}"),
                       kpi("Cohen's kappa", "n/a" if c["kappa"] is None else f"{c['kappa']:.3f}")]
        labs = c["labels"]
        sec["tables"].append(table("Confusion matrix (pixels; rows = reference, columns = TerraLens map)",
                                   ["Reference \\ Map"] + labs + ["Total", "Producer's accuracy"],
                                   [[labs[i]] + c["matrix"][i] + [sum(c["matrix"][i]), _pc(c["classes"][i]["producers_accuracy"])] for i in range(len(labs))]
                                   + [["Total"] + [sum(c["matrix"][i][j] for i in range(len(labs))) for j in range(len(labs))] + [c["total"], ""]]
                                   + [["User's accuracy"] + [_pc(k["users_accuracy"]) for k in c["classes"]] + ["", f"Overall {_pc(c['overall_accuracy'])}"]]))
        sec["tables"].append(table("Accuracy per class", ["Class", "Reference pixels", "Mapped pixels", "Producer's", "User's", "F1"],
                                   [[k["label"], k["reference_pixels"], k["mapped_pixels"], _pc(k["producers_accuracy"]), _pc(k["users_accuracy"]),
                                     "n/a" if k["f1"] is None else f"{k['f1']:.3f}"] for k in c["classes"]]))
        sec["charts"].append(bar("Accuracy by class (%)", labs,
                                 [{"label": "Producer's", "data": [None if k["producers_accuracy"] is None else round(k["producers_accuracy"] * 100, 1) for k in c["classes"]], "color": "#0f9d8a"},
                                  {"label": "User's", "data": [None if k["users_accuracy"] is None else round(k["users_accuracy"] * 100, 1) for k in c["classes"]], "color": "#1864ab"},
                                  {"label": "F1", "data": [None if k["f1"] is None else round(k["f1"] * 100, 1) for k in c["classes"]], "color": "#e8590c"}], "%"))
        f1_text = "n/a" if pos["f1"] is None else format(pos["f1"], ".2f")
        sec["findings"].append(f"Compared with **{ref['name']}**, {c['total']:,} pixels agree in **{_pc(c['overall_accuracy'])}{ci_txt}** of cases. "
                               f"For '{pos['label']}': producer's accuracy **{_pc(pos['producers_accuracy'])}**, user's accuracy "
                               f"**{_pc(pos['users_accuracy'])}**, F1 **{f1_text}**.")
    k = res.get("continuous")
    if k:
        sec["kpis"] += [kpi("MAE", f"{k['mae']:.3g} {k.get('unit', '')}".strip(), f"{k['n']} pairs"),
                        kpi("RMSE", f"{k['rmse']:.3g} {k.get('unit', '')}".strip()), kpi("Bias (map - reference)", f"{k['bias']:+.3g}"),
                        kpi("Correlation r", "n/a" if k["r"] is None else f"{k['r']:.2f}")]
        sec["tables"].append(table(f"Continuous comparison with {k.get('reference', 'reference')}", ["Measure", "Value"],
                                   [["Pairs", k["n"]], ["MAE", round(k["mae"], 4)], ["RMSE", round(k["rmse"], 4)], ["Bias", round(k["bias"], 4)],
                                    ["Correlation r", "n/a" if k["r"] is None else round(k["r"], 3)],
                                    ["Reference mean", round(k["reference_mean"], 4)], ["TerraLens mean", round(k["estimate_mean"], 4)]]))
        sec["findings"].append(f"Against {k.get('reference', 'the reference')}: MAE **{k['mae']:.3g}**, RMSE **{k['rmse']:.3g}**, bias **{k['bias']:+.3g}** "
                               f"{k.get('unit', '')} over {k['n']} paired values.")
    if res.get("areas"):
        ar = res["areas"]
        sec["tables"].append(table("Area comparison (approximate)", ["Dataset", "km2"],
                                   [["Reference", round(ar["reference_km2"], 2)], ["TerraLens", round(ar["terralens_km2"], 2)]]))
    sec["tables"].append(table("Reference dataset", ["Item", "Value"], [[k2.replace("_", " ").capitalize(), v] for k2, v in ref.items() if v is not None]))
    sec["notes"] = list(res.get("notes", [])) + ["Accuracy describes agreement with the reference dataset, which has its own errors."]
    return sec


def run_validate(p, progress):
    out = base(p)
    progress(0.1, "Comparing with independent reference data")
    res = validation.run(p["analysis"], p)
    progress(0.9, "Building the validation report")
    out["sections"] = [validation_section(p, res)]
    out["validation"] = res
    return out


RUNNERS = {"timelapse": run_timelapse, "change": run_change, "hazard": run_hazard, "air": run_air, "places": run_places,
           "validate": run_validate}
