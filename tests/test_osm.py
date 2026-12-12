import socket
import unittest
from unittest import mock
from urllib.error import HTTPError, URLError

from tests import helpers  # noqa: F401
import cache
import osm_layer as osm

BBOX = (33.9, 72.6, 34.1, 72.8)


def isolated():
    import pathlib
    import tempfile
    return mock.patch.object(cache, "DATA", pathlib.Path(tempfile.mkdtemp())), mock.patch.dict(cache._mem, clear=True)


ANSWER = {"elements": [
    {"type": "node", "id": 1, "lat": 34.0, "lon": 72.7, "tags": {"amenity": "school", "name": "Model School"}},
    {"type": "way", "id": 2, "center": {"lat": 34.01, "lon": 72.71}, "tags": {"amenity": "hospital"}},
    {"type": "node", "id": 3, "lat": 34.02, "lon": 72.72, "tags": {"amenity": "bench"}},
]}


class Places(unittest.TestCase):
    def call(self, post, cats=("Education", "Health"), year=None):
        a, b = isolated()
        with a, b, mock.patch.object(osm, "_post", post), mock.patch.object(osm, "ENDPOINTS", ["https://one.test/api", "https://two.test/api"]), \
                mock.patch("time.sleep"):
            return osm.get_places(BBOX, list(cats), year)

    def test_success(self):
        r = self.call(lambda url, q: ANSWER)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(len(r["items"]), 2)
        self.assertIsNotNone(r["retrieved_at"])
        self.assertIsNone(r["error"])

    def test_no_places_is_not_a_failure(self):
        r = self.call(lambda url, q: {"elements": []})
        self.assertEqual((r["status"], r["error"], r["items"]), ("empty", None, []))
        self.assertIsNotNone(r["retrieved_at"])

    def test_server_failure_reports_the_real_reason(self):
        def boom(url, q):
            raise HTTPError(url, 504, "Gateway Timeout", {}, None)
        r = self.call(boom)
        self.assertEqual(r["status"], "failed")
        self.assertIn("HTTP 504", r["error"])
        self.assertIn("timed out", r["error"])
        self.assertEqual(r["items"], [])

    def test_falls_back_to_the_second_server(self):
        seen = []

        def post(url, q):
            seen.append(url)
            if "one" in url:
                raise URLError("connection refused")
            return ANSWER
        r = self.call(post)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(len(seen), 2)

    def test_timeout_message(self):
        def slow(url, q):
            raise socket.timeout()
        self.assertIn("timeout", self.call(slow)["error"])

    def test_remark_from_server_becomes_error(self):
        r = self.call(lambda url, q: {"remark": "runtime error: Query timed out"})
        self.assertEqual(r["status"], "failed")
        self.assertIn("Query timed out", r["error"])

    def test_failures_are_not_cached(self):
        a, b = isolated()
        with a, b, mock.patch.object(osm, "ENDPOINTS", ["https://one.test/api"]), mock.patch("time.sleep"):
            with mock.patch.object(osm, "_post", side_effect=URLError("down")):
                self.assertEqual(osm.get_places(BBOX, ["Health"])["status"], "failed")
            with mock.patch.object(osm, "_post", return_value=ANSWER):
                self.assertEqual(osm.get_places(BBOX, ["Health"])["status"], "ok")

    def test_no_categories(self):
        self.assertEqual(osm.get_places(BBOX, [])["status"], "empty")

    def test_rate_limit_retries_once_with_retry_after(self):
        calls = []

        def post(url, q):
            calls.append(1)
            if len(calls) == 1:
                raise HTTPError(url, 429, "Too Many", {"Retry-After": "3"}, None)
            return ANSWER
        r = self.call(post)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(len(calls), 2)

    def test_current_year_means_live_data(self):
        from datetime import date
        q = []
        self.call(lambda url, query: (q.append(query), ANSWER)[1], year=date.today().year)
        self.assertNotIn("[date:", q[0])
        q.clear()
        self.call(lambda url, query: (q.append(query), ANSWER)[1], cats=("Worship",), year=2010)
        self.assertIn('[date:"2010-12-31', q[0])

    def test_csv_export(self):
        r = self.call(lambda url, q: ANSWER)
        text = osm.places_to_csv(r["items"])
        lines = text.strip().splitlines()
        self.assertEqual(lines[0], "osm_id,name,category,latitude,longitude")
        self.assertEqual(len(lines), 3)
        self.assertIn("Model School", text)

    def test_csv_of_nothing_has_only_a_header(self):
        self.assertEqual(len(osm.places_to_csv([]).strip().splitlines()), 1)

    def test_user_agent_uses_configured_contact(self):
        self.assertIn("tests@example.com", osm.HEADERS["User-Agent"])


if __name__ == "__main__":
    unittest.main()
