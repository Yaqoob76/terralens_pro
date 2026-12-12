"""Test set-up: private cache & data folders, and a stand-in for Earth Engine when not installed
(the tests never call live Earth Engine or the internet)."""
import os
import sys
import tempfile

_TMP_CACHE = tempfile.mkdtemp(prefix="terralens_test_cache_")
_TMP_DATA = tempfile.mkdtemp(prefix="terralens_test_data_")
os.environ.setdefault("TERRALENS_CACHE", _TMP_CACHE)
os.environ.setdefault("TERRALENS_DATA_DIR", _TMP_DATA)
os.environ.setdefault("TERRALENS_CONTACT", "tests@example.com")
os.environ.setdefault("LOG_LEVEL", "CRITICAL")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    __import__("ee")
except ImportError:
    from unittest.mock import MagicMock
    sys.modules["ee"] = MagicMock()


def fake_result(tool="change"):
    """A small but complete result dictionary (same shape the website receives)."""
    import tasks
    p = {"tool": tool, "lat": 34.0, "lon": 72.7, "radius": 5, "y1": 2000, "y2": 2020, "season": "Full Year", "source": "Auto"}
    r = tasks.base(p)
    s = tasks.section("ndvi_Full Year", "Vegetation (NDVI)")
    s["kpis"] = [tasks.kpi("Mean NDVI 2000", "0.312", "x"), tasks.kpi("Confidence", "High (14 clear scenes/yr)", "88% clear observations", "good")]
    s["findings"] = ["Mean NDVI moved from **0.31** to **0.35**."]
    s["tables"] = [tasks.table("Classes", ["Class", "km2"], [["a", 1.5], ["b", None]])]
    s["charts"] = [tasks.bar("Land cover", ["a", "b"], [{"label": "2000", "data": [1, 2], "color": "#999999"}], "km2"),
                   tasks.line("Trend", ["2000", "2010"], [{"label": "NDVI", "data": [0.3, None], "color": "#238443"}], "NDVI")]
    s["panels"] = [tasks.pnl("Map", None, None, "ndvi", "sub", [{"lat": 34.0, "lon": 72.7, "color": "#ff0000", "label": "School", "cat": "Education", "status": "new"}])]
    r["sections"] = [s]
    return r
