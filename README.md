# TerraLens Pro — Earth Change Explorer (v3.2)

Satellite and open-data analysis of vegetation, water, built-up land, glaciers, flood exposure, air quality, and places — featuring **user accounts & persistent workspaces**, **automated monitoring with threshold alerts**, **observation-confidence maps & 95% confidence margins**, **true custom polygon/shapefile AOI clipping**, **persistent SQLite/Redis job queues**, and **API rate/quota protection**.

---

## Quick Start

1. **Python 3.10 – 3.13** (3.12 recommended):
   ```bash
   python -m venv .venv
   source .venv/bin/activate   # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```
2. **Authenticate Earth Engine** (first time only):
   ```bash
   earthengine authenticate
   ```
3. **Configure environment variables**:
   ```bash
   cp .env.example .env
   ```
   Open `.env` and set:
   - `EE_PROJECT=<your-gcp-earth-engine-project-id>` (no default personal GCP project ID is hardcoded)
   - `TERRALENS_CONTACT=<your-email>` (required by OpenStreetMap / Overpass User-Agent policy)
   - `TERRALENS_SECRET_KEY=<long-random-hex-secret>` (required in production so sessions survive restarts)
4. **Run locally**:
   ```bash
   python server.py
   ```
   Open **http://127.0.0.1:8000** (`#/workspace` for My Workspace, `/about` for Methodology).

### Production (Gunicorn / Docker)
```bash
docker compose up --build
```
Or with Redis enabled for multi-node job state:
```bash
# In .env: TERRALENS_JOB_STORE=redis and REDIS_URL=redis://redis:6379/0
docker compose --profile redis up --build
```
Or directly via Gunicorn:
```bash
pip install gunicorn
gunicorn -c gunicorn.conf.py server:app
```

---

## Tests & Live Scientific Verification

Run the automated test suite (no internet or Earth Engine credentials required):
```bash
python -m unittest discover -s tests -t .
# or
pytest
```

Verify every analysis type and validation dataset against live Google Earth Engine and reference data (Issue 6):
```bash
python scripts/verify_live_ee.py
# optionally include specific checks or output JSON report:
python scripts/verify_live_ee.py --out verification_report.json
```

---

## What Changed in v3.2 (Resolution of Issues 1–6 & Product Upgrades)

| Area | Change | Files |
|---|---|---|
| Config & Security | Documented `.env.example`; removed hardcoded GCP project ID from `config.py`; added user accounts (`auth.py`), PBKDF2-SHA256 + signed HMAC cookies, strict/accounts auth modes, sliding-window rate limits & daily EE quota (`rate_limit.py`), `/api/usage` | `.env.example`, `config.py`, `auth.py`, `rate_limit.py`, `server.py` |
| Persistent Job Queue | Replaced in-memory `JOBS` dict with SQLite WAL (`TERRALENS_JOB_STORE=sqlite`) and optional Redis (`redis`), bounded `ThreadPoolExecutor`, multi-worker `gunicorn.conf.py` | `job_store.py`, `gunicorn.conf.py`, `server.py`, `docker-compose.yml`, `Dockerfile` |
| True Custom Polygon AOI | Validated GeoJSON `Polygon` / `MultiPolygon` / `FeatureCollection` (max 500 vertices, 2,500 km²), geodesic area/perimeter stats, server-side Earth Engine clipping & reduction, fixed Leaflet.draw toolbar CSS & `V.init` hooks | `inputs.py`, `gee_core.py`, `exporter.py`, `web/js/app.js`, `web/css/style.css` |
| Uncertainty & Science | Added clear-observation count maps (`uncertainty_overlay`), `Confidence` KPIs (`High`/`Moderate`/`Low`), 95% Wilson confidence margins on validation accuracy, sensor warnings on `timelapse` & `hazard` | `gee_core.py`, `validation.py`, `tasks.py`, `methodology.py` |
| Monitoring & Alerts | Automated metric extraction, configurable watchlist rules (`ndvi_drop_pct`, `water_change_pct`, `glacier_loss_pct`, `aqi_threshold`), alert feed, optional `TERRALENS_ALERT_WEBHOOK`, thread-safe `.projects/` writes | `monitoring.py`, `projects.py`, `web/index.html`, `web/js/app.js` |
| Tests & Package Setup | Added `tests/__init__.py` and `pytest.ini`, fixed validation PDF test, added unit tests for job store, auth, rate limiting, monitoring, and custom polygon AOIs + live verification script | `tests/__init__.py`, `pytest.ini`, `tests/test_*.py`, `scripts/verify_live_ee.py` |

---

## API Overview

* **Auth & Usage**: `GET /api/auth/status`, `POST /api/auth/register`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/usage`, `GET /api/health`
* **Analysis & Validation**: `POST /api/run/<timelapse|change|hazard|air|places|validate>` (accepts optional `polygon` GeoJSON) &rarr; `{job}`; poll `GET /api/job/<id>`
* **Exports**: `GET /api/export/<pdf|csv|geojson|places|png>/<job>`, `POST /api/export/raster`, `POST /api/export/vectors`
* **Workspace & Monitoring**: `GET /api/workspace`, `GET/POST /api/projects`, `PATCH/DELETE /api/projects/<pid>`, `GET/POST /api/history`, `GET/POST /api/watchlist`, `DELETE /api/watchlist/<wid>`, `POST /api/watchlist/<wid>/check`, `GET /api/alerts`, `POST /api/alerts/read`

## Honest Limits
* Earth Engine image processing paths depend on external Google Earth Engine datasets and valid credentials (`EE_PROJECT` + `earthengine authenticate`). Run `python scripts/verify_live_ee.py` in an authenticated environment before scientific publication.
* HAND-based flood zones (`MERIT/Hydro`) are terrain exposure screening, not hydrodynamic flood probability models.
* OpenAQ validation requires `OPENAQ_API_KEY`.
