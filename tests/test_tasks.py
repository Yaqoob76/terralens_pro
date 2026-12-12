import unittest
from unittest import mock

from tests import helpers  # noqa: F401
import tasks
import validation


class EmptyAndFailedResults(unittest.TestCase):
    def test_need_raises_lookup_for_missing_imagery(self):
        with self.assertRaises(LookupError):
            tasks.need({"a": None}, ["a"], "the analysis")

    def test_need_raises_runtime_for_failed_call(self):
        with self.assertRaises(RuntimeError) as cm:
            tasks.need({"a": tasks.Err(ValueError("boom"))}, ["a"], "the analysis")
        self.assertIn("boom", str(cm.exception))

    def test_need_passes_complete_results(self):
        tasks.need({"a": 1, "b": 2}, ["a", "b"], "x")

    def test_summary_section_with_no_findings(self):
        s = tasks.summary_section([tasks.section("a", "A"), tasks.section("b", "B")])
        self.assertEqual(s["findings"], [])

    def test_percent_helpers_handle_zero_and_none(self):
        self.assertIsNone(tasks.pct(0, 5))
        self.assertIsNone(tasks.pct(None, 5))
        self.assertEqual(tasks.sp(None), "n/a")
        self.assertIsNone(tasks.share(5, 0))
        self.assertIsNone(tasks.share(None, 10))
        self.assertEqual(tasks.sh(5, 0), "n/a")
        self.assertEqual(tasks.sh(2, 8), "25.0%")

    def test_percentages_use_valid_area(self):
        self.assertEqual(tasks.sh(3, 12, 0), "25%")

    def test_quality_table_survives_missing_and_failed_years(self):
        t = tasks.quality_table([(2000, None), (2020, tasks.Err(RuntimeError("x")))])
        self.assertEqual(len(t["rows"]), 2)
        self.assertEqual(t["rows"][0][1], "unavailable")

    def test_quality_table_with_data(self):
        q = {"satellites": [{"label": "Landsat 8", "scenes": 12}], "scenes": 12, "resolution_m": 30, "analysis_scale_m": 30,
             "period": {"first_image": "2020-01-03", "last_image": "2020-12-20"}, "cloud_free_pct": 91.4, "mean_scene_cloud_pct": 12.0}
        row = tasks.quality_table([(2020, q)])["rows"][0]
        self.assertIn("Landsat 8 (12)", row[1])
        self.assertEqual(row[5], "91%")

    def test_confidence_summary_levels(self):
        hi = tasks.confidence_summary(
            {"scenes": 14, "cloud_free_pct": 92.0},
            {"scenes": 16, "cloud_free_pct": 94.0},
        )
        lo = tasks.confidence_summary(
            {"scenes": 2, "cloud_free_pct": 40.0},
            {"scenes": 3, "cloud_free_pct": 45.0},
        )
        self.assertEqual(hi[0], "High")
        self.assertEqual(lo[0], "Low")

    def test_info_table_has_every_required_item(self):
        p = {"lat": 34.0, "lon": 72.7, "radius": 5, "y1": 2000, "y2": 2020, "season": "Summer", "source": "Landsat"}
        t = tasks.info_table(p, "ndvi")
        items = [r[0] for r in t["rows"]]
        for need in ("Study area", "Analysis period", "Satellite", "Resolution", "Data availability", "Result", "Unit", "Methodology", "Data source"):
            self.assertIn(need, items)

    def test_study_area(self):
        p = {"lat": 0.0, "lon": 0.0, "radius": 5}
        self.assertAlmostEqual(tasks.study_km2(p), 100, delta=2)

    def test_every_info_key_is_complete(self):
        for k, v in tasks.INFO.items():
            self.assertEqual(len(v), 4, k)

    def test_places_with_no_results_and_with_failures(self):
        p = {"tool": "places", "lat": 34.0, "lon": 72.7, "radius": 5, "y1": 2000, "y2": 2020, "season": "Full Year", "source": "Auto",
             "cats": ["Health"]}
        empty = {"items": [], "error": None, "status": "empty", "retrieved_at": "2026-01-01T00:00:00+00:00"}
        failed = {"items": [], "error": "HTTP 504", "status": "failed", "retrieved_at": None}
        with mock.patch.object(tasks.osm, "get_places", return_value=empty):
            out = tasks.run_places(p, lambda *a: None)
        sec = out["sections"][0]
        self.assertIn("not a server failure", sec["findings"][0])
        with mock.patch.object(tasks.osm, "get_places", return_value=failed):
            with self.assertRaises(RuntimeError) as cm:
                tasks.run_places(p, lambda *a: None)
        self.assertIn("HTTP 504", str(cm.exception))

    def test_air_both_services_down(self):
        p = {"tool": "air", "lat": 34.0, "lon": 72.7, "radius": 5, "y1": 2022, "y2": 2024, "season": "Full Year", "source": "Auto"}
        with mock.patch.object(tasks.aq, "year_summary", side_effect=OSError("offline")), \
                mock.patch.object(tasks.aq, "now", side_effect=OSError("offline")), \
                mock.patch.object(tasks.aq, "seven_days", side_effect=OSError("offline")):
            with self.assertRaises(RuntimeError) as cm:
                tasks.run_air(p, lambda *a: None)
        self.assertIn("unavailable", str(cm.exception))


class ValidationSection(unittest.TestCase):
    P = {"tool": "validate", "lat": 34.0, "lon": 72.7, "radius": 5, "y1": 2020, "y2": 2020, "season": "Full Year", "source": "Auto", "analysis": "water"}

    def test_unavailable_shows_reason_and_no_numbers(self):
        s = tasks.validation_section(self.P, validation.unavailable("water", "no reference for 2024"))
        self.assertIn("No validation could be made", s["findings"][0])
        self.assertEqual(s["kpis"], [])

    def test_available_classification_shows_real_metrics_with_ci(self):
        res = validation._result("water", {"name": "JRC GSW", "dataset": "x", "year": 2020}, [[80, 20], [10, 90]], ["Not water", "Water"], 30, ["n"])
        s = tasks.validation_section(self.P, res)
        labels = [k["label"] for k in s["kpis"]]
        self.assertIn("Overall accuracy", labels)
        self.assertIn("85.0%", s["kpis"][0]["value"])
        self.assertIn("±", s["kpis"][0]["value"])
        self.assertTrue(any("Confusion matrix" in t["title"] for t in s["tables"]))

    def test_continuous_only_result(self):
        res = validation._result("air", {"name": "OpenAQ"}, None, None, None, [],
                                 {"continuous": dict(validation.continuous_metrics([(10, 12), (12, 15), (9, 9)]), reference="OpenAQ", unit="ug/m3")})
        s = tasks.validation_section(dict(self.P, analysis="air"), res)
        self.assertTrue(any(k["label"] == "MAE" for k in s["kpis"]))

    def test_run_validate_wraps_the_section(self):
        with mock.patch.object(tasks.validation, "run", return_value=validation.unavailable("water", "x")):
            out = tasks.run_validate(self.P, lambda *a: None)
        self.assertEqual(out["sections"][0]["id"], "validation_water")
        self.assertIn("validate", tasks.RUNNERS)


if __name__ == "__main__":
    unittest.main()
