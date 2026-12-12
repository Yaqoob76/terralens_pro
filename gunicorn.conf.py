"""gunicorn -c gunicorn.conf.py server:app
Jobs are stored in SQLite (WAL mode) or Redis (`TERRALENS_JOB_STORE=redis`),
so multiple Gunicorn workers can safely share job state across processes."""
import os

bind = f"{os.environ.get('HOST', '0.0.0.0')}:{os.environ.get('PORT', '8000')}"
workers = max(1, int(os.environ.get("TERRALENS_WORKERS", "2")))
threads = max(2, int(os.environ.get("GUNICORN_THREADS", "8")))
timeout = 300            # Earth Engine thumbnails and GeoTIFF downloads can be slow
graceful_timeout = 30
accesslog = "-"
errorlog = "-"
