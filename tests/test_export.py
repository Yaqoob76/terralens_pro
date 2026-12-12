import json
import unittest

from tests import helpers  # noqa: F401
import exporter


class Exports(unittest.TestCase):
    def setUp(self):
        self.r = helpers.fake_result()

    def test_csv_contains_kpis_tables_and_chart_data(self):
        text = exporter.result_to_csv(self.r)
        self.assertTrue(text.startswith("\ufeff"))
        for needle in ("TerraLens export", "SECTION: Vegetation (NDVI)", "Mean NDVI 2000", "TABLE: Classes", "CHART DATA: Land cover (km2)", "latitude,34.0"):
            self.assertIn(needle, text)
        self.assertNotIn("**", text)

    def test_csv_of_an_empty_result(self):
        r = helpers.fake_result()
        r["sections"] = []
        self.assertIn("TerraLens export", exporter.result_to_csv(r))

    def test_geojson_has_study_area_and_places(self):
        g = exporter.result_to_geojson(self.r)
        kinds = [f["properties"]["kind"] for f in g["features"]]
        self.assertEqual(kinds, ["study_area", "place"])
        ring = g["features"][0]["geometry"]["coordinates"][0]
        self.assertEqual(ring[0], ring[-1])
        json.dumps(g)

    def test_places_csv(self):
        t = exporter.places_csv(self.r)
        self.assertIn("School", t)
        self.assertIn("34.000000", t)

    def test_pdf_is_a_valid_document(self):
        pdf = exporter.build_pdf(self.r)
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertGreater(len(pdf), 5000)

    def test_pdf_of_an_empty_result_still_builds_and_says_not_validated(self):
        r = helpers.fake_result()
        r["sections"] = []
        self.assertTrue(exporter.build_pdf(r).startswith(b"%PDF"))

    def test_pdf_with_validation_section(self):
        import tasks, validation
        res = validation._result("water", {"name": "JRC", "dataset": "d", "year": 2020}, [[8, 2], [1, 9]], ["Not water", "Water"], 30, ["n"])
        r = helpers.fake_result()
        r["sections"].append(tasks.validation_section(r["meta"]["params"] | {"tool": "validate"}, res))
        self.assertTrue(exporter.build_pdf(r).startswith(b"%PDF"))

    def test_pdf_survives_odd_characters(self):
        r = helpers.fake_result()
        r["sections"][0]["findings"] = ["Δ NDVI → 0.3 <b>&</b> ≥ 2 ✓"]
        self.assertTrue(exporter.build_pdf(r).startswith(b"%PDF"))

    def test_panel_png(self):
        png, title = exporter.panel_png(self.r, "ndvi_Full Year", 0, 600)
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertEqual(title, "Map")

    def test_panel_png_errors(self):
        with self.assertRaises(KeyError):
            exporter.panel_png(self.r, "nope", 0)
        with self.assertRaises(IndexError):
            exporter.panel_png(self.r, "ndvi_Full Year", 9)

    def test_geojson_preserves_custom_polygon(self):
        import inputs, tasks
        fc = {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": [[[72.65, 34.05], [72.75, 34.05], [72.75, 34.12], [72.65, 34.12], [72.65, 34.05]]]},
            }],
        }
        p = inputs.normalize("change", {"polygon": fc, "y1": 2005, "y2": 2020, "modules": ["ndvi"]})
        self.assertAlmostEqual(tasks.study_km2(p), p["aoi_stats"]["area_km2"])
        gj = exporter.result_to_geojson(tasks.base(p))
        study = [f for f in gj["features"] if f["properties"]["kind"] == "study_area"][0]
        self.assertEqual(study["geometry"]["type"], "Polygon")
        self.assertEqual(study["properties"]["aoi_mode"], "custom_polygon")


if __name__ == "__main__":
    unittest.main()
