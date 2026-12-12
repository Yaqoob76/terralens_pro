import unittest

from tests import helpers  # noqa: F401
from rate_limit import RateLimiter


class RateLimiting(unittest.TestCase):
    def test_general_and_compute_limits(self):
        lim = RateLimiter(general_rpm=3, compute_rpm=2, ee_daily=5)
        for _ in range(3):
            ok, wait = lim.check("u1:1.2.3.4", compute=False)
            self.assertTrue(ok)
            self.assertEqual(wait, 0)
        ok, wait = lim.check("u1:1.2.3.4", compute=False)
        self.assertFalse(ok)
        self.assertGreaterEqual(wait, 1)

        self.assertTrue(lim.check("u1:1.2.3.4", compute=True)[0])
        self.assertTrue(lim.check("u1:1.2.3.4", compute=True)[0])
        self.assertFalse(lim.check("u1:1.2.3.4", compute=True)[0])

    def test_daily_ee_quota_blocks_across_users(self):
        lim = RateLimiter(general_rpm=50, compute_rpm=50, ee_daily=2)
        lim.record("compute_jobs", "change")
        lim.record("compute_jobs", "hazard")
        ok, wait = lim.check("other_user:9.9.9.9", compute=True)
        self.assertFalse(ok)
        self.assertEqual(wait, 3600)
        snap = lim.snapshot()
        self.assertEqual(snap["remaining_ee_daily"], 0)
        self.assertEqual(snap["by_tool"]["change"], 1)


if __name__ == "__main__":
    unittest.main()
