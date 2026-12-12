import unittest

from tests import helpers  # noqa: F401
import gee_core as gc
import inputs


SAMPLE_FC = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"name": "Test Valley"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[72.65, 34.05], [72.75, 34.05], [72.75, 34.12], [72.65, 34.12], [72.65, 34.05]]],
            },
        }
    ],
}


class CustomPolygonAOI(unittest.TestCase):
    def test_feature_collection_normalizes_to_polygon_with_stats(self):
        p = inputs.normalize("change", {"polygon": SAMPLE_FC, "y1": 2005, "y2": 2020, "modules": ["ndvi"]})
        self.assertIsNotNone(p["polygon"])
        self.assertEqual(p["polygon"]["type"], "Polygon")
        self.assertAlmostEqual(p["lat"], 34.085, places=3)
        self.assertAlmostEqual(p["lon"], 72.70, places=3)
        stats = p["aoi_stats"]
        self.assertGreater(stats["area_km2"], 50)
        self.assertLess(stats["area_km2"], 100)
        self.assertEqual(stats["vertices"], 4)

    def test_region_bounds_uses_polygon_envelope(self):
        poly = inputs.normalize_polygon(SAMPLE_FC)["geometry"]
        s, w, n, e = gc.region_bounds(0, 0, 1, polygon=poly)
        self.assertAlmostEqual((s, w, n, e), (34.05, 72.65, 34.12, 72.75))
        self.assertIsNotNone(gc.poly_key(poly))

    def test_multipolygon_normalizes_and_computes_area(self):
        mp = {
            "type": "MultiPolygon",
            "coordinates": [
                [[[72.65, 34.05], [72.70, 34.05], [72.70, 34.10], [72.65, 34.10], [72.65, 34.05]]],
                [[[72.72, 34.05], [72.76, 34.05], [72.76, 34.10], [72.72, 34.10], [72.72, 34.05]]],
            ],
        }
        p = inputs.normalize("change", {"polygon": mp, "y1": 2005, "y2": 2020, "modules": ["ndvi"]})
        self.assertEqual(p["polygon"]["type"], "MultiPolygon")
        self.assertGreater(p["aoi_stats"]["area_km2"], 40)
        self.assertIsNotNone(gc.poly_key(p["polygon"]))

    def test_rejects_oversized_or_degenerate_polygons(self):
        tiny = {"type": "Polygon", "coordinates": [[[0, 0], [0.00001, 0], [0.00001, 0.00001], [0, 0]]]}
        with self.assertRaises(ValueError):
            inputs.normalize_polygon(tiny)
        huge = {"type": "Polygon", "coordinates": [[[0, 0], [5, 0], [5, 5], [0, 5], [0, 0]]]}
        with self.assertRaises(ValueError):
            inputs.normalize_polygon(huge)
        with self.assertRaises(ValueError):
            inputs.normalize_polygon({"type": "Point", "coordinates": [72.7, 34.0]})


if __name__ == "__main__":
    unittest.main()
