import time
import unittest
from unittest import mock

from tests import helpers  # noqa: F401
import config
import server
import tasks


def wait(client, jid, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        j = client.get(f"/api/job/{jid}").json
        if j["status"] != "running":
            return j
        time.sleep(0.02)
    raise AssertionError("job did not finish")


class Api(unittest.TestCase):
    def setUp(self):
        self.c = server.app.test_client()
        self.p = mock.patch.object(server, "ensure_ee", lambda: None)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_health_usage_and_methodology(self):
        h = self.c.get("/api/health").json
        self.assertEqual(h["status"], "ok")
        self.assertEqual(h["version"], tasks.VERSION)
        u = self.c.get("/api/usage").json
        self.assertIn("rate_limits", u)
        self.assertIn("jobs", u)
        self.assertIn("datasets", self.c.get("/api/methodology").json)
        self.assertEqual(self.c.get("/about").status_code, 200)
        self.assertIn("References", self.c.get("/about").get_data(as_text=True))

    def test_website_files_are_served(self):
        self.assertEqual(self.c.get("/").status_code, 200)
        self.assertEqual(self.c.get("/assets/css/style.css").status_code, 200)
        js = self.c.get("/assets/js/app.js")
        self.assertEqual(js.status_code, 200)
        for needle in (b"/api/export/", b"validate", b"Export results", b"/api/auth/login"):
            self.assertIn(needle, js.data + self.c.get("/").data)
        js.close()

    def test_cache_monitor(self):
        j = self.c.get("/api/cache").json
        for k in ("mem_hits", "misses", "disk", "version"):
            self.assertIn(k, j)

    def test_bad_input_gets_a_clear_400(self):
        r = self.c.post("/api/run/change", json={"lat": 123, "modules": ["ndvi"]})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Latitude", r.json["error"])

    def test_unknown_tool_404(self):
        self.assertEqual(self.c.post("/api/run/nothing", json={}).status_code, 404)

    def test_unknown_job_404_json(self):
        r = self.c.get("/api/job/zzz")
        self.assertEqual(r.status_code, 404)

    def test_auth_register_login_and_strict_mode(self):
        r = self.c.post("/api/auth/register", json={"username": "analyst_1", "password": "password123", "display_name": "Analyst"})
        self.assertEqual(r.status_code, 201)
        self.assertIn("token", r.json)
        st = self.c.get("/api/auth/status").json
        self.assertTrue(st["authenticated"])
        self.c.post("/api/auth/logout")
        with mock.patch.object(config, "AUTH_MODE", "required"):
            unauth = self.c.post("/api/run/change", json={"lat": 34, "lon": 72.7, "y1": 2000, "y2": 2020, "modules": ["ndvi"]})
            self.assertEqual(unauth.status_code, 401)
            login = self.c.post("/api/auth/login", json={"username": "analyst_1", "password": "password123"})
            self.assertEqual(login.status_code, 200)

    def test_job_lifecycle_and_exports(self):
        fake = helpers.fake_result()
        with mock.patch.dict(tasks.RUNNERS, {"change": lambda p, prog: (prog(0.5, "half"), fake)[1]}):
            jid = self.c.post("/api/run/change", json={"lat": 34, "lon": 72.7, "y1": 2000, "y2": 2020, "modules": ["ndvi"]}).json["job"]
            j = wait(self.c, jid)
        self.assertEqual(j["status"], "done")
        self.assertEqual(j["result"]["tool"], "change")
        pdf = self.c.get(f"/api/export/pdf/{jid}")
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.data.startswith(b"%PDF"))
        self.assertIn("attachment", pdf.headers["Content-Disposition"])
        csv = self.c.get(f"/api/export/csv/{jid}")
        self.assertIn(b"TerraLens export", csv.data)
        self.assertEqual(self.c.get(f"/api/export/geojson/{jid}").json["type"], "FeatureCollection")
        png = self.c.get(f"/api/export/png/{jid}?section=ndvi_Full%20Year&panel=0")
        self.assertTrue(png.data.startswith(b"\x89PNG"))
        z = self.c.get(f"/api/export/png/{jid}?all=1")
        self.assertTrue(z.data.startswith(b"PK"))
        self.assertEqual(self.c.get(f"/api/export/png/{jid}?section=nope&panel=0").status_code, 400)
        self.assertEqual(self.c.get(f"/api/export/word/{jid}").status_code, 404)

    def test_failed_job_reports_error_and_cannot_be_exported(self):
        def boom(p, prog):
            raise RuntimeError("Earth Engine exploded")

        with mock.patch.dict(tasks.RUNNERS, {"change": boom}):
            jid = self.c.post("/api/run/change", json={"lat": 34, "lon": 72.7, "y1": 2000, "y2": 2020, "modules": ["ndvi"]}).json["job"]
            j = wait(self.c, jid)
        self.assertEqual((j["status"], j["kind"]), ("error", "failed"))
        self.assertIn("exploded", j["error"])
        self.assertEqual(self.c.get(f"/api/export/pdf/{jid}").status_code, 409)

    def test_missing_imagery_is_reported_as_nodata(self):
        def none(p, prog):
            raise LookupError("No cloud-free satellite imagery was found")

        with mock.patch.dict(tasks.RUNNERS, {"change": none}):
            jid = self.c.post("/api/run/change", json={"lat": 34, "lon": 72.7, "y1": 2000, "y2": 2020, "modules": ["ndvi"]}).json["job"]
            j = wait(self.c, jid)
        self.assertEqual(j["kind"], "nodata")

    def test_validation_sections_can_be_added_to_the_pdf_and_csv(self):
        import validation
        base = helpers.fake_result()
        with mock.patch.dict(tasks.RUNNERS, {"change": lambda p, prog: base}), \
                mock.patch.object(tasks.validation, "run", return_value=validation.unavailable("water", "none")):
            a = self.c.post("/api/run/change", json={"lat": 34, "lon": 72.7, "y1": 2000, "y2": 2020, "modules": ["ndvi"]}).json["job"]
            b = self.c.post("/api/run/validate", json={"lat": 34, "lon": 72.7, "y2": 2020, "analysis": "water"}).json["job"]
            wait(self.c, a); wait(self.c, b)
        csv_resp = self.c.get(f"/api/export/csv/{a}?include={b}")
        self.assertIn(b"Scientific validation", csv_resp.data)
        pdf_resp = self.c.get(f"/api/export/pdf/{a}?include={b}")
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.data.startswith(b"%PDF"))

    def test_raster_export_validates_layer(self):
        r = self.c.post("/api/export/raster", json={"lat": 34, "lon": 72, "layer": "bogus"})
        self.assertEqual(r.status_code, 400)
        r = self.c.post("/api/export/raster", json={"lat": 999, "layer": "ndvi"})
        self.assertEqual(r.status_code, 400)

    def test_raster_export_job(self):
        with mock.patch.object(server.gc, "export_geotiff", return_value={"url": "/media/x.tif"}):
            jid = self.c.post("/api/export/raster", json={"lat": 34, "lon": 72, "y1": 2010, "y2": 2020, "layer": "ndvi"}).json["job"]
            j = wait(self.c, jid)
        self.assertEqual(j["result"]["file"]["url"], "/media/x.tif")


if __name__ == "__main__":
    unittest.main()
