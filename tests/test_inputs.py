import unittest
from datetime import date

from tests import helpers  # noqa: F401
import inputs


def req(**kw):
    d = {"lat": 34.0, "lon": 72.7, "y1": 2000, "y2": 2020, "modules": ["ndvi"]}
    d.update(kw)
    return d


class InputValidation(unittest.TestCase):
    def test_valid_request(self):
        p = inputs.normalize("change", req())
        self.assertEqual((p["y1"], p["y2"], p["radius"]), (2000, 2020, 5.0))

    def test_invalid_coordinates_rejected(self):
        for bad in ({"lat": 95}, {"lat": -81}, {"lon": 181}, {"lat": "abc"}, {"lon": None}, {"lat": float("nan")}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                inputs.normalize("change", req(**bad))

    def test_missing_coordinates_fall_back_to_the_default_place(self):
        p = inputs.normalize("change", {"modules": ["ndvi"], "y1": 2000, "y2": 2010})
        self.assertAlmostEqual(p["lat"], 34.0886)

    def test_years_are_clamped_and_reported(self):
        p = inputs.normalize("change", req(y1=1900, y2=2999))
        self.assertEqual(p["y1"], 1984)
        self.assertEqual(p["y2"], date.today().year)
        self.assertEqual(len(p["adjusted"]), 2)

    def test_years_are_swapped(self):
        p = inputs.normalize("change", req(y1=2020, y2=2000))
        self.assertEqual((p["y1"], p["y2"]), (2000, 2020))

    def test_same_year_rejected_for_comparisons_but_not_timelapse(self):
        with self.assertRaises(ValueError):
            inputs.normalize("change", req(y1=2010, y2=2010))
        self.assertEqual(inputs.normalize("timelapse", req(y1=2010, y2=2010))["y1"], 2010)

    def test_non_numeric_year_rejected(self):
        with self.assertRaises(ValueError):
            inputs.normalize("change", req(y1="abc"))

    def test_sentinel_mode_limits_first_year(self):
        p = inputs.normalize("change", req(source="S2", y1=2000))
        self.assertEqual(p["y1"], 2017)

    def test_air_starts_in_2018(self):
        p = inputs.normalize("air", {"lat": 33, "lon": 73, "y1": 2005, "y2": 2024})
        self.assertEqual(p["y1"], 2018)

    def test_radius_is_limited(self):
        self.assertEqual(inputs.normalize("change", req(radius=500))["radius"], 25.0)
        self.assertEqual(inputs.normalize("change", req(radius=0))["radius"], 1.0)

    def test_change_needs_a_module(self):
        with self.assertRaises(ValueError):
            inputs.normalize("change", req(modules=[]))
        with self.assertRaises(ValueError):
            inputs.normalize("change", req(modules=["bogus"]))

    def test_places_need_a_category(self):
        with self.assertRaises(ValueError):
            inputs.normalize("places", req(cats=["Nonsense"]))
        self.assertEqual(inputs.normalize("places", req(cats=["Health", "x"]))["cats"], ["Health"])

    def test_unknown_tool_and_bad_body(self):
        with self.assertRaises(ValueError):
            inputs.normalize("nope", {})
        self.assertIn("lat", inputs.normalize("timelapse", None))

    def test_season_both_only_where_supported(self):
        self.assertEqual(inputs.normalize("change", req(season="Both"))["season"], "Both")
        self.assertEqual(inputs.normalize("air", {"lat": 1, "lon": 1, "season": "Both", "y1": 2022, "y2": 2024})["season"], "Full Year")

    def test_validate_requires_known_analysis(self):
        with self.assertRaises(ValueError):
            inputs.normalize("validate", req(analysis="magic"))
        p = inputs.normalize("validate", req(analysis="water"))
        self.assertEqual(p["y1"], p["y2"])

    def test_rise_is_limited(self):
        self.assertEqual(inputs.normalize("hazard", req(rise=999))["rise"], 30.0)

    def test_export_request(self):
        p = inputs.normalize_export(req(layer="ndvi", y1=2010, y2=2010))
        self.assertEqual(p["layer"], "ndvi")


if __name__ == "__main__":
    unittest.main()
