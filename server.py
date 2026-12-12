"""
server.py : TerraLens Pro website and API (v3.2).
Run:        python server.py   ->  http://127.0.0.1:8000
Production: gunicorn -c gunicorn.conf.py server:app

Upgrades in v3.2:
  * Persistent background jobs via SQLite/Redis (`job_store.py`) instead of volatile memory,
  * Bounded executor pool (`JOB_POOL`) instead of unbounded raw threads,
  * Real account authentication + signed session cookies (`auth.py`) alongside Exhibition Demo mode,
  * Sliding-window rate limiting and daily Earth Engine quota tracking (`rate_limit.py`),
  * Automated change monitoring & alert dispatch (`monitoring.py`).
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import io
import json
from pathlib import Path
import threading
import time
import traceback
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import zipfile

try:
    from flask import Flask, Response, abort, jsonify, request, send_from_directory  # pyright: ignore[reportMissingImports]
except ImportError as exc:
    raise RuntimeError(
        "Flask is not installed. Install it in the Python environment used for this project with: pip install flask"
    ) from exc

import auth as auth_mod
import cache
import config
import exporter
import gee_core as gc
import inputs
import job_store
import methodology
import monitoring
import projects as proj
import rate_limit
import tasks
import validation

log = config.get_logger("server")
WEB = Path(__file__).parent / "web"
app = Flask(__name__, static_folder=None)

JOBS = job_store.build_store()
AUTH = auth_mod.AuthStore()
LIMITER = rate_limit.RateLimiter()
JOB_POOL = ThreadPoolExecutor(max_workers=config.MAX_ACTIVE_JOBS)

EE = {"ready": False, "error": None}
EE_LOCK = threading.Lock()
COOKIE_NAME = "terralens_session"


def ensure_ee():
    with EE_LOCK:
        if EE["ready"]:
            return
        try:
            gc.init_ee()
            EE.update(ready=True, error=None)
            log.info("Earth Engine connected (project %s)", gc.PROJECT)
        except Exception as e:
            EE["error"] = str(e)
            log.error("Earth Engine connection failed: %s", e)
            raise RuntimeError("Could not connect to Google Earth Engine. Set EE_PROJECT in .env and run "
                               f"'earthengine authenticate'. Details: {e}")


def make_json(payload, code):
    resp = jsonify(payload)
    resp.status_code = code
    return resp


def _client_ip() -> str:
    fwd = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return fwd or (request.remote_addr or "local")


def _session_user() -> dict | None:
    """Verify signed Bearer token or HTTP-only session cookie."""
    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else request.cookies.get(COOKIE_NAME, "")
    return auth_mod.verify_token(token) if token else None


def _user() -> str:
    sess = _session_user()
    if sess and sess.get("u"):
        return str(sess["u"])
    if config.AUTH_MODE == "required":
        return ""
    raw = (request.headers.get("X-TerraLens-User") or request.args.get("user") or "demo").strip()[:40]
    cleaned = "".join(c if c.isalnum() or c in "-_." else "_" for c in raw)
    return cleaned or "demo"


def _require_auth_if_strict():
    if config.AUTH_MODE == "required" and not _session_user():
        return make_json({"error": "Authentication required. Sign in via /api/auth/login."}, 401)
    return None


def _check_rate(compute: bool = False):
    who = _user() or _client_ip()
    ok_flag, wait = LIMITER.check(f"{who}:{_client_ip()}", compute=compute)
    if not ok_flag:
        resp = make_json({"error": "Rate limit or daily compute quota exceeded. Try again shortly.", "retry_after_s": wait}, 429)
        resp.headers["Retry-After"] = str(wait)
        return resp
    return None


# ----------------------------------------------------------------------
# authentication endpoints
# ----------------------------------------------------------------------
@app.get("/api/auth/status")
def api_auth_status():
    sess = _session_user()
    user_rec = AUTH.get_user(sess["u"]) if sess else None
    return jsonify(
        mode=config.AUTH_MODE,
        authenticated=bool(user_rec),
        user=user_rec,
        active_workspace=_user() or None,
    )


@app.post("/api/auth/register")
def api_auth_register():
    denied = _check_rate(compute=False)
    if denied:
        return denied
    body = request.get_json(force=True, silent=True) or {}
    try:
        user = AUTH.register(
            body.get("username", ""),
            body.get("password", ""),
            body.get("display_name", ""),
            body.get("email", ""),
        )
    except ValueError as e:
        return make_json({"error": str(e)}, 400)
    token = auth_mod.sign_token(user["username"], user["role"])
    resp = make_json({"user": user, "token": token}, 201)
    resp.set_cookie(COOKIE_NAME, token, httponly=True, samesite="Lax", max_age=auth_mod.TOKEN_TTL)
    return resp


@app.post("/api/auth/login")
def api_auth_login():
    denied = _check_rate(compute=False)
    if denied:
        return denied
    body = request.get_json(force=True, silent=True) or {}
    user = AUTH.authenticate(body.get("username", ""), body.get("password", ""))
    if not user:
        return make_json({"error": "Invalid username or password."}, 401)
    token = auth_mod.sign_token(user["username"], user["role"])
    resp = make_json({"user": user, "token": token}, 200)
    resp.set_cookie(COOKIE_NAME, token, httponly=True, samesite="Lax", max_age=auth_mod.TOKEN_TTL)
    return resp


@app.post("/api/auth/logout")
def api_auth_logout():
    resp = make_json({"ok": True}, 200)
    resp.delete_cookie(COOKIE_NAME)
    return resp


# ----------------------------------------------------------------------
# background jobs
# ----------------------------------------------------------------------
def _new_job(tool, p):
    return JOBS.create(tool, p, owner=_user() or "demo")


def _run(jid, work, p, tool):
    def progress(frac, msg):
        JOBS.update_progress(jid, frac, msg)

    started = time.time()
    try:
        progress(0.01, "Connecting to Earth Engine")
        ensure_ee()
        result = work(p, progress)
        JOBS.complete(jid, result)
        log.info("job %s (%s) finished in %.1f s", jid, tool, time.time() - started)
    except LookupError as e:
        log.info("job %s: no data: %s", jid, e)
        JOBS.fail(jid, str(e), kind="nodata")
    except Exception as e:
        log.error("job %s failed: %s\n%s", jid, e, traceback.format_exc())
        JOBS.fail(jid, str(e)[:600], kind="failed")


@app.post("/api/run/<tool>")
def api_run(tool):
    if tool not in tasks.RUNNERS:
        abort(404)
    unauth = _require_auth_if_strict()
    if unauth:
        return unauth
    limited = _check_rate(compute=True)
    if limited:
        return limited
    try:
        p = inputs.normalize(tool, request.get_json(force=True, silent=True) or {})
    except ValueError as e:
        return jsonify(error=str(e)), 400
    LIMITER.record("compute_jobs", tool=tool)
    jid = _new_job(tool, p)
    JOB_POOL.submit(_run, jid, tasks.RUNNERS[tool], p, tool)
    return jsonify(job=jid)


@app.get("/api/job/<jid>")
def api_job(jid):
    j = JOBS.get(jid)
    if not j:
        abort(404)
    return jsonify({k: j.get(k) for k in ("status", "progress", "message", "error", "kind", "result")})


def _done_job(jid):
    j = JOBS.get(jid)
    if not j:
        abort(make_json({"error": "This result is no longer available (results are kept for a limited time). Run the analysis again."}, 404))
    if j["status"] != "done":
        abort(make_json({"error": "The analysis has not finished, so there is nothing to export yet."}, 409))
    return j


def _file_name(j, ext):
    p = j["params"]
    return f"terralens_{j['tool']}_{p['y1']}-{p['y2']}_{p['lat']:.3f}_{p['lon']:.3f}.{ext}"


def _download(data, mimetype, name):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return Response(data, mimetype=mimetype, headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ----------------------------------------------------------------------
# exports
# ----------------------------------------------------------------------
def _merged_result(j):
    res = dict(j["result"])
    extra = [x for x in request.args.get("include", "").split(",") if x]
    secs = list(res.get("sections", []))
    for k in extra:
        o = JOBS.get(k)
        if o and o["status"] == "done" and o["tool"] == "validate":
            secs += o["result"]["sections"]
    res["sections"] = secs
    return res


@app.get("/api/export/<fmt>/<jid>")
def api_export(fmt, jid):
    j = _done_job(jid)
    LIMITER.record("exports")
    try:
        if fmt == "pdf":
            return _download(exporter.build_pdf(_merged_result(j)), "application/pdf", _file_name(j, "pdf"))
        if fmt == "csv":
            return _download(exporter.result_to_csv(_merged_result(j)), "text/csv; charset=utf-8", _file_name(j, "csv"))
        if fmt == "places":
            return _download(exporter.places_csv(j["result"]), "text/csv; charset=utf-8", _file_name(j, "places.csv"))
        if fmt == "geojson":
            return _download(json.dumps(exporter.result_to_geojson(j["result"])), "application/geo+json", _file_name(j, "geojson"))
        if fmt == "png":
            sid = request.args.get("section")
            if request.args.get("all"):
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                    for s in j["result"]["sections"]:
                        for i, pnl in enumerate(s["panels"]):
                            png, title = exporter.panel_png(j["result"], s["id"], i)
                            safe = "".join(c if c.isalnum() else "_" for c in f"{s['id']}_{i + 1}_{title}")[:80]
                            z.writestr(f"{safe}.png", png)
                return _download(buf.getvalue(), "application/zip", _file_name(j, "maps.zip"))
            png, title = exporter.panel_png(j["result"], sid, int(request.args.get("panel", 0)))
            return _download(png, "image/png", _file_name(j, "png").replace(".png", "") + "_" + "".join(c if c.isalnum() else "_" for c in title)[:40] + ".png")
    except (KeyError, IndexError, ValueError) as e:
        return make_json({"error": str(e) or "Nothing to export."}, 400)
    except Exception as e:
        log.error("export %s failed: %s\n%s", fmt, e, traceback.format_exc())
        return make_json({"error": f"Export failed: {e}"}, 500)
    abort(404)


def _raster_work(p, progress):
    progress(0.2, "Preparing the raster in Earth Engine")
    r = gc.export_geotiff(p["layer"], p["lat"], p["lon"], p["radius"], p["y1"], p["y2"], p["season"], p["source"], p["rise"], polygon=p.get("polygon"))
    return {"file": r}


def _vector_work(p, progress):
    progress(0.2, "Vectorising the classes in Earth Engine")
    gj = gc.export_vectors(p["layer"], p["lat"], p["lon"], p["radius"], p["y1"], p["y2"], p["season"], p["source"], p["rise"], polygon=p.get("polygon"))
    url = cache.save_output(json.dumps(gj).encode("utf-8"), ".geojson")
    return {"file": {"url": url, "layer": p["layer"], "features": len(gj.get("features", [])), "truncated": gj.get("truncated", False)}}


def _export_job(kind, work, layers):
    unauth = _require_auth_if_strict()
    if unauth:
        return unauth
    limited = _check_rate(compute=True)
    if limited:
        return limited
    try:
        p = inputs.normalize_export(request.get_json(force=True, silent=True) or {})
        if p["layer"] not in layers:
            raise ValueError(f"Choose a layer: {', '.join(layers)}")
    except ValueError as e:
        return jsonify(error=str(e)), 400
    LIMITER.record("exports", tool=kind)
    jid = _new_job(kind, p)
    JOB_POOL.submit(_run, jid, work, p, kind)
    return jsonify(job=jid)


@app.post("/api/export/raster")
def api_export_raster():
    return _export_job("geotiff", _raster_work, gc.RASTER_LAYERS)


@app.post("/api/export/vectors")
def api_export_vectors():
    return _export_job("vectors", _vector_work, gc.VECTOR_LAYERS)


@app.get("/api/export/layers")
def api_export_layers():
    return jsonify(raster=gc.RASTER_LAYERS, vector=list(gc.VECTOR_LAYERS))


# ----------------------------------------------------------------------
# place search
# ----------------------------------------------------------------------
@cache.memo(ttl=7 * 86400)
def _geocode(q):
    url = "https://nominatim.openstreetmap.org/search?" + urlencode({"q": q, "format": "json", "limit": 6})
    with urlopen(Request(url, headers={"User-Agent": config.USER_AGENT}), timeout=15) as r:
        return [{"name": i["display_name"], "lat": float(i["lat"]), "lon": float(i["lon"])} for i in json.load(r)]


@app.get("/api/geocode")
def api_geocode():
    limited = _check_rate(compute=False)
    if limited:
        return limited
    q = request.args.get("q", "").strip()
    if len(q) < 3:
        return jsonify([])
    LIMITER.record("geocode")
    try:
        return jsonify(_geocode(q))
    except Exception as e:
        log.warning("geocode failed for %r: %s", q, e)
        return jsonify(error=f"Place search failed: {e}"), 502


# ----------------------------------------------------------------------
# workspace / projects / monitoring / alerts
# ----------------------------------------------------------------------
@app.get("/api/workspace")
def api_workspace():
    u = _user()
    if not u:
        return make_json({"error": "Authentication required."}, 401)
    return jsonify(proj.workspace_summary(u))


@app.get("/api/projects")
def api_projects():
    u = _user()
    if not u:
        return make_json({"error": "Authentication required."}, 401)
    return jsonify(projects=proj.list_projects(u))


@app.post("/api/projects")
def api_projects_save():
    u = _user()
    if not u:
        return make_json({"error": "Authentication required."}, 401)
    body = request.get_json(force=True, silent=True) or {}
    title = (body.get("title") or "").strip() or "Untitled analysis"
    tool = body.get("tool") or "change"
    params = body.get("params") or {}
    summary = body.get("summary") or {}
    job_id = body.get("job_id")
    notes = body.get("notes") or ""
    entry = proj.save_project(u, title, tool, params, summary, job_id, notes)
    return jsonify(project=entry), 201


@app.patch("/api/projects/<pid>")
def api_projects_update(pid):
    u = _user()
    if not u:
        return make_json({"error": "Authentication required."}, 401)
    body = request.get_json(force=True, silent=True) or {}
    updated = proj.update_project_notes(u, pid, str(body.get("notes", "")), body.get("title"))
    if not updated:
        abort(404)
    return jsonify(project=updated)


@app.delete("/api/projects/<pid>")
def api_projects_delete(pid):
    u = _user()
    if not u:
        return make_json({"error": "Authentication required."}, 401)
    if not proj.delete_project(u, pid):
        abort(404)
    return jsonify(ok=True)


@app.get("/api/history")
def api_history():
    u = _user()
    if not u:
        return make_json({"error": "Authentication required."}, 401)
    return jsonify(history=proj.list_history(u, limit=int(request.args.get("limit", 50))))


@app.post("/api/history")
def api_history_add():
    u = _user()
    if not u:
        return make_json({"error": "Authentication required."}, 401)
    body = request.get_json(force=True, silent=True) or {}
    entry = proj.add_history(
        u,
        body.get("tool") or "change",
        body.get("params") or {},
        body.get("status") or "done",
        body.get("job_id"),
        body.get("summary") or {},
    )
    return jsonify(entry=entry), 201


@app.get("/api/watchlist")
def api_watchlist():
    u = _user()
    if not u:
        return make_json({"error": "Authentication required."}, 401)
    return jsonify(watchlist=proj.list_watchlist(u))


@app.post("/api/watchlist")
def api_watchlist_add():
    u = _user()
    if not u:
        return make_json({"error": "Authentication required."}, 401)
    body = request.get_json(force=True, silent=True) or {}
    try:
        lat = float(body["lat"])
        lon = float(body["lon"])
    except (KeyError, TypeError, ValueError):
        return jsonify(error="lat and lon are required numbers"), 400
    radius = float(body.get("radius") or 5)
    name = (body.get("name") or "").strip()
    tools = body.get("tools") or ["change", "hazard"]
    notes = body.get("notes") or ""
    rules = body.get("rules")
    cadence = body.get("cadence") or "weekly"
    polygon = body.get("polygon")
    entry = proj.add_watch(u, name, lat, lon, radius, tools, notes, rules=rules, cadence=cadence, polygon=polygon)
    return jsonify(watch=entry), 201


@app.delete("/api/watchlist/<wid>")
def api_watchlist_delete(wid):
    u = _user()
    if not u:
        return make_json({"error": "Authentication required."}, 401)
    if not proj.remove_watch(u, wid):
        abort(404)
    return jsonify(ok=True)


@app.post("/api/watchlist/<wid>/check")
def api_watchlist_check(wid):
    u = _user()
    if not u:
        return make_json({"error": "Authentication required."}, 401)
    body = request.get_json(force=True, silent=True) or {}
    job_id = body.get("job_id")
    result = None
    if job_id:
        j = JOBS.get(job_id)
        if j and j.get("status") == "done":
            result = j.get("result")
    outcome = monitoring.record_check(u, wid, result=result, summary=body.get("summary"))
    if not outcome:
        abort(404)
    return jsonify(outcome)


@app.get("/api/alerts")
def api_alerts():
    u = _user()
    if not u:
        return make_json({"error": "Authentication required."}, 401)
    return jsonify(alerts=proj.list_alerts(u))


@app.post("/api/alerts/read")
def api_alerts_read():
    u = _user()
    if not u:
        return make_json({"error": "Authentication required."}, 401)
    body = request.get_json(force=True, silent=True) or {}
    count = proj.mark_alerts_read(u, body.get("id"))
    return jsonify(marked=count)


# ----------------------------------------------------------------------
# information & telemetry endpoints
# ----------------------------------------------------------------------
@app.get("/api/status")
def api_status():
    return jsonify(ee=EE["ready"], error=EE["error"], project=gc.PROJECT or None, year=date.today().year,
                   version=tasks.VERSION, auth_mode=config.AUTH_MODE)


@app.get("/api/usage")
def api_usage():
    return jsonify(rate_limits=LIMITER.snapshot(), jobs=JOBS.stats(), cache=cache.stats())


@app.get("/api/health")
def api_health():
    return jsonify(status="ok", version=tasks.VERSION, job_store=JOBS.stats()["backend"])


@app.get("/api/cache")
def api_cache():
    return jsonify(cache.stats())


@app.get("/api/validations")
def api_validations():
    return jsonify(validation.ANALYSES)


@app.get("/api/methodology")
def api_methodology():
    return jsonify(datasets=methodology.DATASETS, tools={k: {"title": v[0], "text": v[1]} for k, v in methodology.TOOLS.items()},
                   masking=methodology.MASKING, limitations=methodology.LIMITATIONS, references=methodology.REFERENCES)


@app.get("/about")
def about():
    return Response(methodology.about_html(), mimetype="text/html")


@app.errorhandler(404)
def not_found(e):
    if request.path.startswith("/api/"):
        return make_json({"error": "Not found."}, 404)
    return e


@app.errorhandler(500)
def server_error(e):
    log.error("unhandled error on %s: %s", request.path, e)
    if request.path.startswith("/api/"):
        return make_json({"error": "Internal server error. See the server log."}, 500)
    return e


# ----------------------------------------------------------------------
# pages and files
# ----------------------------------------------------------------------
NEEDED = ("index.html", "css/style.css", "js/app.js")


def missing_files():
    return [f for f in NEEDED if not (WEB / f).exists()]


@app.get("/")
def index():
    miss = missing_files()
    if miss:
        return ("<h2>TerraLens: website files are missing</h2>"
                f"<p>Folder checked: <code>{WEB}</code></p><p>Missing: <code>{', '.join('web/' + m for m in miss)}</code></p>"), 500
    return send_from_directory(WEB, "index.html")


@app.get("/assets/<path:p>")
def assets(p):
    return send_from_directory(WEB, p, max_age=300)


@app.get("/img/<name>")
def img(name):
    return send_from_directory(cache.IMG, name, max_age=86400 * 7)


@app.get("/media/<name>")
def media(name):
    return send_from_directory(cache.OUT, name, max_age=3600, as_attachment=name.endswith((".tif", ".geojson")))


def _janitor():
    while True:
        time.sleep(6 * 3600)
        try:
            cache.prune()
            JOBS.prune()
        except Exception as e:
            log.warning("janitor cleanup failed: %s", e)


def start_background():
    cache.prune()
    JOBS.prune()
    threading.Thread(target=_janitor, daemon=True).start()


start_background()

if __name__ == "__main__":
    if missing_files():
        log.error("these files are missing inside %s: %s", WEB, ", ".join(missing_files()))
    try:
        ensure_ee()
    except Exception as e:
        log.warning("%s", e)
    log.info("TerraLens Pro %s running -> http://%s:%s", tasks.VERSION, config.HOST, config.PORT)
    app.run(host=config.HOST, port=config.PORT, threaded=True, debug=False)
