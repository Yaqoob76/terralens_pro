import unittest
from datetime import date, timedelta
from unittest import mock

from tests import helpers  # noqa: F401
import air_quality as aq


def synthetic(start, days, pm25=40.0, missing_after=None, all_missing=False):
    times, h = [], {v: [] for v in aq.VARS}
    for d in range(days):
        day = start + timedelta(days=d)
        for hr in range(24):
            times.append(f"{day.isoformat()}T{hr:02d}:00")
            gone = all_missing or (missing_after is not None and d >= missing_after)
            for v in aq.VARS:
                h[v].append(None if gone else (pm25 if v == "pm2_5" else 50.0))
    return {"hourly": {"time": times, **h}, "utc_offset_seconds": 0}


class DailyAqi(unittest.TestCase):
    def test_epa_breakpoints_2024(self):
        self.assertEqual(aq.sub_index("pm2_5", 9.0), 50)
        self.assertEqual(aq.sub_index("pm2_5", 35.4), 100)
        self.assertEqual(aq.sub_index("pm2_5", 55.4), 150)
        self.assertEqual(aq.sub_index("pm10", 154), 100)
        self.assertEqual(aq.sub_index("pm2_5", 12.0), 56)
        self.assertEqual(aq.sub_index("pm2_5", 9999), 500)

    def test_negative_or_missing_concentration(self):
        self.assertIsNone(aq.sub_index("pm2_5", None))
        self.assertIsNone(aq.sub_index("pm2_5", -3))

    def test_daily_aqi_is_the_highest_sub_index(self):
        aqi, dom, subs = aq.daily_aqi({"pm2_5": [40.0] * 24, "pm10": [60.0] * 24, "ozone": [80.0] * 24})
        self.assertEqual(dom, "pm2_5")
        self.assertEqual(aqi, max(subs.values()))

    def test_daily_aqi_is_not_the_mean_of_hourly_values(self):
        pm = [5.0] * 23 + [300.0]
        aqi, dom, _ = aq.daily_aqi({"pm2_5": pm})
        self.assertEqual(aqi, aq.sub_index("pm2_5", sum(pm) / 24))

    def test_missing_hours_below_75_percent_exclude_the_pollutant(self):
        pm = [40.0] * 10 + [None] * 14
        self.assertEqual(aq.daily_aqi({"pm2_5": pm}), (None, None, {}))
        pm = [40.0] * 18 + [None] * 6
        self.assertIsNotNone(aq.daily_aqi({"pm2_5": pm})[0])

    def test_all_missing_day(self):
        self.assertEqual(aq.daily_aqi({"pm2_5": [None] * 24, "ozone": [None] * 24}), (None, None, {}))

    def test_levels(self):
        self.assertEqual(aq.level(30)[0], "Good")
        self.assertEqual(aq.level(120)[0], "Unhealthy for sensitive groups")
        self.assertEqual(aq.level(9999)[0], "Hazardous")


class YearSummary(unittest.TestCase):
    def _call(self, payload, year):
        import cache
        with mock.patch.object(aq, "_get", return_value=payload), mock.patch.dict(cache._mem, clear=True), \
                mock.patch.object(cache, "DATA", __import__("pathlib").Path(__import__("tempfile").mkdtemp())):
            return aq.year_summary(34.01, 72.01, year)

    def test_normal_year(self):
        payload = synthetic(date(2023, 1, 1), 365)
        s = self._call(payload, 2023)
        self.assertEqual(s["days"], 365)
        self.assertEqual(s["coverage"]["days_pct"], 100.0)
        self.assertEqual(s["meta"]["kind"], "modelled (not a ground measurement)")
        self.assertIn("CAMS", s["meta"]["model"])
        self.assertEqual(s["mean"]["us_aqi"], aq.sub_index("pm2_5", 40.0))
        self.assertEqual(len([m for m in s["months"] if m]), 12)

    def test_missing_period_is_counted_not_filled(self):
        s = self._call(synthetic(date(2023, 1, 1), 365, missing_after=100), 2023)
        self.assertEqual(s["days"], 100)
        self.assertLess(s["coverage"]["days_pct"], 30)
        self.assertGreater(s["coverage"]["missing_pct"], 60)
        self.assertIsNone(s["months"][11])

    def test_no_observations_at_all_returns_none(self):
        self.assertIsNone(self._call(synthetic(date(2023, 1, 1), 30, all_missing=True), 2023))

    def test_year_before_the_model_exists(self):
        self.assertIsNone(self._call(synthetic(date(2021, 1, 1), 2), 2021))

    def test_failed_request_raises_and_is_not_cached(self):
        import cache
        with mock.patch.object(aq, "_get", side_effect=OSError("offline")), mock.patch.dict(cache._mem, clear=True), \
                mock.patch.object(cache, "DATA", __import__("pathlib").Path(__import__("tempfile").mkdtemp())):
            with self.assertRaises(OSError):
                aq.year_summary(35.0, 73.0, 2023)
            with mock.patch.object(aq, "_get", return_value=synthetic(date(2023, 1, 1), 5)):
                self.assertIsNotNone(aq.year_summary(35.0, 73.0, 2023))

    def test_seven_days_labels_recent_and_forecast(self):
        import cache
        today = date.today()
        payload = synthetic(today - timedelta(days=3), 5)
        payload["hourly"] = {"time": payload["hourly"]["time"], "us_aqi": payload["hourly"]["us_aqi"]}
        with mock.patch.object(aq, "_get", return_value=payload), mock.patch.dict(cache._mem, clear=True), \
                mock.patch.object(cache, "DATA", __import__("pathlib").Path(__import__("tempfile").mkdtemp())):
            w = aq.seven_days(36.0, 74.0)
        self.assertIn("recent", w["kind"])
        self.assertIn("forecast", w["kind"])
        self.assertEqual(w["kind"][0], "recent")
        self.assertEqual(w["kind"][-1], "forecast")


if __name__ == "__main__":
    unittest.main()
