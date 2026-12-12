# Changelog

## 3.2 — Production Hardening, Scientific Uncertainty & True Custom GIS AOIs
Addresses all 6 technical inspection issues and expands the four product pillars:

### Technical Inspection Fixes
- **Issue 1 (.env.example & config hygiene)**: Added full documented `.env.example`; removed the hardcoded GCP `EE_PROJECT` from `config.py` and `gee_core.py` (reads from environment and instructs operator if unset).
- **Issue 2 (`tests/__init__.py` & `pytest.ini`)**: Made `tests/` an importable package so `python -m unittest discover -s tests -t .` and `pytest` both work out of the box.
- **Issue 3 (Complete test verification + expanded tests)**: Fixed `test_validation_sections_can_be_added_to_the_pdf` to verify PDF export too, and added tests for `job_store`, `auth`, `rate_limit`, `projects`/`monitoring`, and custom AOI polygons.
- **Issue 4 (Persistent background jobs)**: Replaced in-memory `JOBS` dictionary with SQLite (WAL mode) + optional Redis store (`job_store.py`) and bounded `ThreadPoolExecutor` (`JOB_POOL`). Multi-worker Gunicorn (`gunicorn.conf.py`) is now safe.
- **Issue 5 (Production protection)**: Added real user registration/login with salted PBKDF2-SHA256 + signed HMAC cookies (`auth.py`), sliding-window per-user/IP rate limits & daily Earth Engine quota tracking (`rate_limit.py`), and `/api/usage`.
- **Issue 6 (Live Earth Engine verification harness)**: Added `scripts/verify_live_ee.py` to test every analysis type and validation dataset against live Earth Engine and output a JSON verification report.
- **Docker & Bounded Cache**: Added missing `Dockerfile`, updated `docker-compose.yml` (`.data`/`.projects` volumes + optional Redis profile), and converted `cache._mem` to a bounded `OrderedDict` LRU cache.

### Product Pillars (A–D)
- **A. Professional Dashboard**: Account modal (Sign In / Register / Exhibition Demo mode), saved project notes (`PATCH /api/projects/<pid>`), direct PDF/CSV report links from saved projects, and real-time alert notifications.
- **B. Scientific Uncertainty & Confidence**: Added observation-count overlays (`uncertainty_overlay`), `Confidence` KPIs (`High`/`Moderate`/`Low`), 95% Wilson confidence margins on validation overall accuracy, and sensor consistency warnings on `timelapse` and `hazard`.
- **C. Automated Monitoring & Change Alerts**: Added threshold-based metric evaluation (`monitoring.py`), alert feed (`/api/alerts`, `/api/alerts/read`), optional webhook dispatch (`TERRALENS_ALERT_WEBHOOK`), and thread-safe `RLock` around `.projects/` persistence.
- **D. True Custom Polygon GIS**: Normalized GeoJSON `Polygon` / `MultiPolygon` / `FeatureCollection` geometries (`inputs.py`) passed all the way to Earth Engine clipping/reduction (`gee_core.py`) and exports (`exporter.py`), fixed Leaflet.draw icon CSS bug, fixed duplicate `V.init` / `showResult` hook in `web/js/app.js`, and added live AOI spatial stats (`area_km2`, `perimeter_km`, vertices).

## 3.1 — Professional edition (exhibition)
- Added My Workspace (`#/workspace`), Leaflet.draw + shapefile upload (centroid+radius), extra basemaps, and watchlist.

## 3.0
- Added scientific validation (`validation.py`), image quality tables, EPA daily AQI, PDF/GeoTIFF/vector exports, and cache versioning.
