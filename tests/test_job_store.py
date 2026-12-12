import tempfile
import unittest
from pathlib import Path

from tests import helpers  # noqa: F401
from job_store import SQLiteJobStore


class JobStorePersistence(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()) / "jobs.db"
        self.store = SQLiteJobStore(db_path=self.tmp)

    def test_create_progress_complete_and_reload(self):
        jid = self.store.create("change", {"lat": 34.0, "lon": 72.7}, owner="alice")
        self.store.update_progress(jid, 0.45, "Computing NDVI")
        self.store.complete(jid, {"tool": "change", "sections": []})

        # Simulate server restart / separate Gunicorn worker reading same SQLite file
        reloaded = SQLiteJobStore(db_path=self.tmp)
        job = reloaded.get(jid)
        self.assertIsNotNone(job)
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["owner"], "alice")
        self.assertEqual(job["progress"], 1.0)
        self.assertEqual(job["result"]["tool"], "change")

    def test_progress_is_monotonic_and_capped_until_done(self):
        jid = self.store.create("hazard", {"lat": 35.0, "lon": 74.0})
        self.store.update_progress(jid, 0.7, "Step 2")
        self.store.update_progress(jid, 0.2, "Earlier")
        self.store.update_progress(jid, 1.5, "Too high")
        j = self.store.get(jid)
        self.assertEqual(j["progress"], 0.98)

    def test_failure_and_prune(self):
        jid = self.store.create("air", {"lat": 31.5, "lon": 74.3})
        self.store.fail(jid, "No data", kind="nodata")
        j = self.store.get(jid)
        self.assertEqual((j["status"], j["kind"], j["error"]), ("error", "nodata", "No data"))
        stats = self.store.stats()
        self.assertEqual(stats["backend"], "sqlite")
        self.assertEqual(stats["counts"]["error"], 1)
        removed = self.store.prune(ttl_seconds=-1)
        self.assertEqual(removed, 1)
        self.assertIsNone(self.store.get(jid))


if __name__ == "__main__":
    unittest.main()
