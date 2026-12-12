import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import helpers  # noqa: F401
import cache


class CacheBehaviour(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.patches = [mock.patch.object(cache, "DATA", self.tmp), mock.patch.dict(cache._mem, clear=True)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_second_call_is_served_from_the_cache(self):
        calls = []

        @cache.memo(ttl=60)
        def f(x):
            calls.append(x)
            return {"v": x}

        self.assertEqual(f(1), f(1))
        self.assertEqual(calls, [1])

    def test_entries_expire(self):
        calls = []

        @cache.memo(ttl=0.05)
        def f(x):
            calls.append(x)
            return x

        f(1)
        time.sleep(0.12)
        f(1)
        self.assertEqual(len(calls), 2)

    def test_failures_are_never_cached(self):
        state = {"n": 0}

        @cache.memo(ttl=60)
        def f():
            state["n"] += 1
            if state["n"] == 1:
                raise RuntimeError("service down")
            return "ok"

        with self.assertRaises(RuntimeError):
            f()
        self.assertEqual(f(), "ok")

    def test_disk_copy_is_used_after_memory_is_lost(self):
        calls = []

        @cache.memo(ttl=60)
        def f(x):
            calls.append(x)
            return [x]

        f(5)
        cache._mem.clear()
        self.assertEqual(f(5), [5])
        self.assertEqual(len(calls), 1)

    def test_corrupt_file_is_ignored_and_recomputed(self):
        @cache.memo(ttl=60)
        def f(x):
            return x * 2

        f(2)
        cache._mem.clear()
        for fl in self.tmp.glob("*.json"):
            fl.write_text("{ not json")
        self.assertEqual(f(2), 4)

    def test_keys_differ_by_function_and_arguments(self):
        def a(x): return x
        def b(x): return x
        self.assertNotEqual(cache.make_key(a, (1,), {}), cache.make_key(b, (1,), {}))
        self.assertNotEqual(cache.make_key(a, (1,), {}), cache.make_key(a, (2,), {}))
        self.assertEqual(cache.make_key(a, (1.000001,), {}), cache.make_key(a, (1.000002,), {}))

    def test_key_contains_the_cache_version(self):
        def a(x): return x
        k1 = cache.make_key(a, (1,), {})
        with mock.patch.object(cache, "VERSION", "other-version"):
            self.assertNotEqual(k1, cache.make_key(a, (1,), {}))

    def test_atomic_write_leaves_no_temporary_files(self):
        @cache.memo(ttl=60)
        def f(x):
            return {"x": x}

        f(1)
        self.assertEqual(list(self.tmp.glob("*.tmp")), [])
        self.assertEqual(len(list(self.tmp.glob("*.json"))), 1)

    def test_failed_write_keeps_the_old_file(self):
        target = self.tmp / "keep.json"
        target.write_text(json.dumps({"v": 1}))
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                cache._atomic_write(target, b"new")
        self.assertEqual(json.loads(target.read_text()), {"v": 1})
        self.assertEqual(list(self.tmp.glob("*.tmp")), [])

    def test_ttl_historical_vs_current_year(self):
        from datetime import date
        self.assertEqual(cache.ttl_for((34.0, 72.0, 2001), {}), cache.HISTORICAL)
        self.assertEqual(cache.ttl_for((34.0, 72.0, date.today().year), {}), cache.CURRENT_YEAR)

    def test_stats_count_hits_and_misses(self):
        @cache.memo(ttl=60)
        def f(x):
            return x

        before = cache.stats()
        f(9); f(9)
        after = cache.stats()
        self.assertEqual(after["misses"] - before["misses"], 1)
        self.assertEqual(after["mem_hits"] - before["mem_hits"], 1)
        self.assertIn("mb", after["disk"])

    def test_mem_cache_is_bounded_lru(self):
        @cache.memo(ttl=60)
        def f(x):
            return x

        with mock.patch.object(cache.config, "MEM_CACHE_MAX", 3):
            for i in range(6):
                f(i)
            self.assertLessEqual(len(cache._mem), 3)

    def test_prune_removes_old_files_and_enforces_size(self):
        old = cache.OUT / "old_test_file.bin"
        old.write_bytes(b"x" * 10)
        past = time.time() - 40 * 86400
        os.utime(old, (past, past))
        cache.prune(days=30, max_mb=1024)
        self.assertFalse(old.exists())
        big = [cache.OUT / f"big{i}.bin" for i in range(3)]
        for i, f in enumerate(big):
            f.write_bytes(b"x" * 600_000)
            os.utime(f, (time.time() - 100 + i, time.time() - 100 + i))
        cache.prune(days=30, max_mb=1)
        self.assertFalse(big[0].exists())
        self.assertTrue(big[2].exists())
        for f in big:
            f.unlink(missing_ok=True)

    def test_save_png_is_content_addressed(self):
        u1, u2 = cache.save_png(b"\x89PNGdata"), cache.save_png(b"\x89PNGdata")
        self.assertEqual(u1, u2)
        self.assertTrue(cache.img_path(u1).exists())


if __name__ == "__main__":
    unittest.main()
