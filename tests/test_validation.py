import unittest
from unittest import mock

from tests import helpers  # noqa: F401
import config
import validation as v


class Metrics(unittest.TestCase):
    def test_known_confusion_matrix(self):
        m = v.classification_metrics([[80, 20], [10, 90]], ["No", "Yes"])
        self.assertAlmostEqual(m["overall_accuracy"], 0.85)
        self.assertGreater(m["overall_ci95"], 0.04)
        self.assertLess(m["overall_ci95"], 0.06)
        yes = m["classes"][1]
        self.assertAlmostEqual(yes["producers_accuracy"], 90 / 100)
        self.assertAlmostEqual(yes["users_accuracy"], 90 / 110)
        self.assertAlmostEqual(yes["f1"], 2 * 0.9 * (90 / 110) / (0.9 + 90 / 110))
        self.assertAlmostEqual(m["kappa"], 0.7)
        self.assertEqual(m["total"], 200)

    def test_wilson_ci95_shrinks_with_sample_size(self):
        self.assertGreater(v.wilson_ci95(0.85, 50), v.wilson_ci95(0.85, 5000))
        self.assertEqual(v.wilson_ci95(0.5, 0), 0.0)

    def test_perfect_map(self):
        m = v.classification_metrics([[50, 0], [0, 50]], ["a", "b"])
        self.assertEqual(m["overall_accuracy"], 1.0)
        self.assertEqual(m["classes"][0]["f1"], 1.0)

    def test_class_missing_from_the_reference_gives_none_not_zero(self):
        m = v.classification_metrics([[10, 0], [0, 0]], ["a", "b"])
        self.assertIsNone(m["classes"][1]["producers_accuracy"])
        self.assertIsNone(m["classes"][1]["f1"])

    def test_empty_matrix_refused(self):
        with self.assertRaises(ValueError):
            v.classification_metrics([[0, 0], [0, 0]], ["a", "b"])

    def test_shape_mismatch_refused(self):
        with self.assertRaises(ValueError):
            v.classification_metrics([[1, 2, 3], [1, 2, 3]], ["a", "b"])

    def test_continuous_metrics(self):
        k = v.continuous_metrics([(1, 2), (2, 2), (3, 5)])
        self.assertAlmostEqual(k["mae"], 1.0)
        self.assertAlmostEqual(k["rmse"], (5 / 3) ** 0.5)
        self.assertAlmostEqual(k["bias"], 1.0)
        self.assertEqual(k["n"], 3)

    def test_continuous_ignores_missing_pairs_and_refuses_empty(self):
        self.assertEqual(v.continuous_metrics([(1, 1), (None, 3), (2, None)])["n"], 1)
        with self.assertRaises(ValueError):
            v.continuous_metrics([])
        with self.assertRaises(ValueError):
            v.continuous_metrics([(None, None)])

    def test_matrix_from_histogram(self):
        h = {"0": 5, "1": 2.0, "3": 7}
        self.assertEqual(v.matrix_from_histogram(h), [[5, 2], [0, 7]])
        self.assertEqual(v.matrix_from_histogram(None), [[0, 0], [0, 0]])
        self.assertEqual(v.matrix_from_histogram({"9": 4}), [[0, 0], [0, 0]])


class NoInventedNumbers(unittest.TestCase):
    def test_unavailable_has_no_accuracy_fields(self):
        r = v.unavailable("water", "no reference")
        self.assertFalse(r["available"])
        self.assertNotIn("classification", r)
        self.assertNotIn("continuous", r)

    def test_water_after_2021_is_not_validated(self):
        r = v.validate_water(34, 72, 5, 2024)
        self.assertFalse(r["available"])
        self.assertIn("1984-2021", r["reason"])

    def test_air_without_key_makes_no_comparison(self):
        with mock.patch.object(config, "OPENAQ_API_KEY", ""):
            r = v.validate_air(34, 72, 2023)
        self.assertFalse(r["available"])
        self.assertIn("OPENAQ_API_KEY", r["reason"])

    def test_air_before_model_data(self):
        with mock.patch.object(config, "OPENAQ_API_KEY", "k"):
            self.assertFalse(v.validate_air(34, 72, 2020)["available"])

    def test_air_service_failure_is_reported_not_invented(self):
        with mock.patch.object(config, "OPENAQ_API_KEY", "k"), mock.patch.object(v, "_openaq", side_effect=OSError("offline")):
            r = v.validate_air(34, 72, 2023)
        self.assertFalse(r["available"])
        self.assertIn("offline", r["reason"])

    def test_air_with_enough_overlap_uses_real_pairs(self):
        locs = {"results": [{"name": "Station", "coordinates": {"latitude": 34.0, "longitude": 72.0},
                             "sensors": [{"id": 7, "parameter": {"name": "pm25"}}]}]}
        days = {"results": [{"value": 10.0 + i, "period": {"datetimeFrom": {"local": f"2023-03-{i + 1:02d}T00:00:00"}}} for i in range(20)]}
        model = {"days": {f"2023-03-{i + 1:02d}": {"pm2_5": 12.0 + i} for i in range(20)}}
        with mock.patch.object(config, "OPENAQ_API_KEY", "k"), \
                mock.patch.object(v, "_openaq", side_effect=lambda path, params: locs if path == "locations" else days), \
                mock.patch("air_quality.daily", return_value=model):
            r = v.validate_air(34, 72, 2023)
        self.assertTrue(r["available"])
        self.assertAlmostEqual(r["continuous"]["bias"], 2.0)
        self.assertEqual(r["continuous"]["n"], 20)

    def test_unknown_analysis(self):
        with self.assertRaises(ValueError):
            v.run("magic", {"lat": 1, "lon": 1, "radius": 5, "y2": 2020, "season": "Full Year", "source": "Auto"})

    def test_every_analysis_has_a_runner(self):
        p = {"lat": 34, "lon": 72, "radius": 5, "y2": 2024, "season": "Full Year", "source": "Auto", "rise": 5}
        for name in ("water", "air"):
            self.assertIn("available", v.run(name, p))


if __name__ == "__main__":
    unittest.main()
