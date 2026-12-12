import unittest

from tests import helpers  # noqa: F401
import gee_core as gc


class SatelliteSelection(unittest.TestCase):
    def test_auto_uses_landsat_before_2019_and_sentinel_after(self):
        self.assertEqual(gc.plan_for_year(2015, "Auto"), ["L8"])
        self.assertEqual(gc.plan_for_year(2019, "Auto"), ["S2"])
        self.assertEqual(gc.plan_for_year(2024, "Auto"), ["S2"])

    def test_landsat_plan_per_era(self):
        self.assertEqual(gc.plan_for_year(1990, "Landsat"), ["L4", "L5"])
        self.assertEqual(gc.plan_for_year(1996, "Landsat"), ["L5"])
        self.assertEqual(gc.plan_for_year(2000, "Landsat"), ["L5", "L7"])
        self.assertEqual(gc.plan_for_year(2012, "Landsat"), ["L7"])
        self.assertEqual(gc.plan_for_year(2023, "Landsat"), ["L8", "L9"])

    def test_sentinel_only_mode_has_no_satellite_before_2017(self):
        self.assertEqual(gc.plan_for_year(2016, "S2"), [])
        self.assertEqual(gc.plan_for_year(2017, "S2"), ["S2"])
        self.assertEqual(gc.sensor_label(2010, "S2"), "no satellite")

    def test_no_landsat_before_1982(self):
        self.assertEqual(gc.plan_for_year(1970, "Landsat"), [])

    def test_first_year(self):
        self.assertEqual(gc.first_year("S2"), 2017)
        self.assertEqual(gc.first_year("Landsat"), 1984)

    def test_label_contains_resolution(self):
        self.assertIn("10 m", gc.sensor_label(2022, "Auto"))
        self.assertIn("30 m", gc.sensor_label(2005, "Auto"))
        self.assertEqual(gc.sensor_label(2022, "Auto", short=True), "S2")

    def test_region_bounds_are_a_square_around_the_centre(self):
        s, w, n, e = gc.region_bounds(34.0, 72.0, 10)
        self.assertAlmostEqual((s + n) / 2, 34.0, places=6)
        self.assertAlmostEqual((w + e) / 2, 72.0, places=6)
        self.assertGreater(n, s)
        self.assertGreater(e, w)

    def test_mask_profiles_keep_snow_only_for_glaciers(self):
        self.assertTrue(gc.MASK_PROFILES["veg"]["snow"])
        self.assertTrue(gc.MASK_PROFILES["water"]["snow"])
        self.assertFalse(gc.MASK_PROFILES["ice"]["snow"])
        for k in ("S2", "L8", "L5"):
            for prof in gc.MASK_PROFILES:
                gc._prep(k, prof)

    def test_consistency_levels(self):
        self.assertEqual(gc.comparison_consistency(2005, 2024, "Auto")["level"], "major")
        self.assertEqual(gc.comparison_consistency(2005, 2024, "Landsat")["level"], "minor")
        self.assertEqual(gc.comparison_consistency(2018, 2023, "Landsat")["level"], "none")
        self.assertEqual(gc.comparison_consistency(2019, 2024, "Auto")["level"], "none")
        self.assertTrue(gc.comparison_consistency(2005, 2024, "Auto")["warnings"])

    def test_landsat7_gap_warning(self):
        w = gc.comparison_consistency(2005, 2012, "Landsat")["warnings"]
        self.assertTrue(any("scan-line" in x for x in w))

    def test_flood_thresholds_follow_the_rise(self):
        t = dict(gc.flood_thresholds(8))
        self.assertEqual(t["Very high"], 2.0)
        self.assertEqual(t["Moderate"], 8.0)
        self.assertEqual(t["Low"], 16.0)

    def test_unknown_export_layer_rejected(self):
        with self.assertRaises(ValueError):
            gc.layer_image("nonsense", 34, 72, 5, 2000, 2020)
        with self.assertRaises(ValueError):
            gc.export_vectors("nonsense", 34, 72, 5, 2000, 2020)


if __name__ == "__main__":
    unittest.main()
