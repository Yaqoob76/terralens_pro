import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import helpers  # noqa: F401
import monitoring
import projects as proj


class ProjectsAndMonitoring(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.patch = mock.patch.object(proj, "PROJ_DIR", self.tmp)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def test_project_notes_edit_and_delete(self):
        entry = proj.save_project("alice", "Tarbela", "change", {"lat": 34.0, "lon": 72.7}, notes="Initial run")
        self.assertEqual(entry["notes"], "Initial run")
        updated = proj.update_project_notes("alice", entry["id"], "Verified with JRC", title="Tarbela Dam")
        self.assertEqual(updated["notes"], "Verified with JRC")
        self.assertEqual(updated["title"], "Tarbela Dam")
        self.assertTrue(proj.delete_project("alice", entry["id"]))
        self.assertEqual(proj.list_projects("alice"), [])

    def test_threshold_monitoring_triggers_and_marks_alerts(self):
        w = proj.add_watch(
            "alice",
            "Margalla Hills",
            33.74,
            73.06,
            5.0,
            rules={"ndvi_drop_pct": 8.0, "water_change_pct": 12.0, "glacier_loss_pct": 5.0, "aqi_threshold": 150},
        )
        fake_res = {
            "sections": [
                {
                    "id": "ndvi_Full Year",
                    "kpis": [
                        {"label": "Mean NDVI 2024", "value": "0.340"},
                        {"label": "Became less green", "value": "14.2%"},
                    ],
                },
                {
                    "id": "water_Full Year",
                    "kpis": [{"label": "Change", "value": "-18.5%"}],
                },
            ]
        }
        outcome = monitoring.record_check("alice", w["id"], result=fake_res)
        self.assertEqual(len(outcome["alerts"]), 2)
        summary = proj.workspace_summary("alice")
        self.assertEqual(summary["unread_alerts"], 2)
        marked = proj.mark_alerts_read("alice")
        self.assertEqual(marked, 2)
        self.assertEqual(proj.workspace_summary("alice")["unread_alerts"], 0)


if __name__ == "__main__":
    unittest.main()
