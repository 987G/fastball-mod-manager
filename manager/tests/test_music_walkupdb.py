import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from app import config
from app.music import state, walkupdb

FIX = Path(__file__).parent / "fixtures"


def doc(n):
    return json.loads((FIX / f"walkupdb_page{n}.json").read_text(encoding="utf-8"))


def make(tmp):
    return config.Settings(state=Path(tmp) / "state")


class Fake:
    def __init__(self, fail_on=None):
        self.urls = []
        self.fail_on = fail_on

    def __call__(self, url):
        self.urls.append(url)
        if self.fail_on == len(self.urls):
            raise OSError("down")
        return doc(1) if url.endswith("page=1") else doc(2)


@unittest.skipUnless((FIX / "walkupdb_page1.json").is_file() and (FIX / "walkupdb_page2.json").is_file(),
                     "the walkupdb fixtures are not here (release trees do not ship them)")
class WalkupdbTests(unittest.TestCase):
    def test_parse_page(self):
        players, nxt = walkupdb.parse_page(doc(1))
        self.assertEqual(nxt, "https://walkupdb.com/api/players?page=2")
        self.assertEqual(len(players), 3)
        self.assertEqual(players[0]["songs"], [])
        p = players[1]
        self.assertEqual(set(p), {"id", "name", "mlb_id", "number", "team", "songs"})
        s = p["songs"][0]
        self.assertEqual(set(s), {"title", "artists", "spotify"})
        self.assertTrue(all(isinstance(a, str) for a in s["artists"]))
        self.assertTrue(s["spotify"])
        self.assertIsNone(walkupdb.parse_page(doc(2))[1])

    def test_sync_follows_next_and_waits(self):
        with tempfile.TemporaryDirectory() as tmp:
            st, fake, naps = make(tmp), Fake(), []
            out = walkupdb.sync(st, fetch=fake, sleep=naps.append)
            self.assertEqual(out, {"players": 6, "pages": 2, "requests": 2})
            self.assertEqual(fake.urls, ["https://walkupdb.com/api/players?page=1",
                                         "https://walkupdb.com/api/players?page=2"])
            self.assertEqual(naps, [1.5])
            self.assertEqual(len(state.load(st, "walkupdb", [])), 6)
            self.assertTrue((state.folder(st) / "walkupdb-cache" / "page-2.json").exists())

    def test_interrupted_sync_keeps_old_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make(tmp)
            state.save(st, "walkupdb", [{"id": 1}])
            with self.assertRaises(OSError):
                walkupdb.sync(st, fetch=Fake(fail_on=2), sleep=lambda s: None)
            self.assertEqual(state.load(st, "walkupdb", None), [{"id": 1}])
            cache = state.folder(st) / "walkupdb-cache"
            self.assertTrue((cache / "page-1.json").exists())
            fake = Fake()
            out = walkupdb.sync(st, fetch=fake, sleep=lambda s: None)
            self.assertEqual(fake.urls, ["https://walkupdb.com/api/players?page=2"])
            self.assertEqual(out, {"players": 6, "pages": 2, "requests": 1})

    def test_cached_pages_not_refetched_within_a_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make(tmp)
            walkupdb.sync(st, fetch=Fake(), sleep=lambda s: None)
            fake, naps = Fake(), []
            out = walkupdb.sync(st, fetch=fake, sleep=naps.append)
            self.assertEqual((fake.urls, naps, out["requests"]), ([], [], 0))
            old = time.time() - 25 * 3600
            os.utime(state.folder(st) / "walkupdb-cache" / "page-1.json", (old, old))
            fake = Fake()
            out = walkupdb.sync(st, fetch=fake, sleep=lambda s: None)
            self.assertEqual(fake.urls, ["https://walkupdb.com/api/players?page=1"])
            self.assertEqual(out["players"], 6)

    def test_next_url_off_site_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make(tmp)
            bad = doc(1)
            bad["links"]["next"] = "https://evil.example/api/players?page=2"
            calls = []

            def fetch(url):
                calls.append(url)
                return bad
            with self.assertRaises(ValueError):
                walkupdb.sync(st, fetch=fetch, sleep=lambda s: None)
            self.assertEqual(len(calls), 1)
            self.assertIsNone(state.load(st, "walkupdb", None))
            # a tampered cache file is refused too
            cache = state.folder(st) / "walkupdb-cache"
            cache.mkdir(exist_ok=True)
            (cache / "page-1.json").write_text(json.dumps(bad), encoding="utf-8")
            calls.clear()
            with self.assertRaises(ValueError):
                walkupdb.sync(st, fetch=fetch, sleep=lambda s: None)
            self.assertEqual(calls, [])

    def test_bad_cache_page_refetched(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make(tmp)
            cache = state.folder(st) / "walkupdb-cache"
            cache.mkdir()
            for bad in ("[]", "null"):
                (cache / "page-1.json").write_text(bad, encoding="utf-8")
                fake = Fake()
                out = walkupdb.sync(st, fetch=fake, sleep=lambda s: None)
                self.assertEqual(out["players"], 6)
                self.assertIn("https://walkupdb.com/api/players?page=1", fake.urls)

    def test_bad_fetched_page_not_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make(tmp)
            with self.assertRaises(ValueError):
                walkupdb.sync(st, fetch=lambda u: [1], sleep=lambda s: None)
            self.assertFalse((state.folder(st) / "walkupdb-cache" / "page-1.json").exists())

    def test_empty_result_keeps_old_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make(tmp)
            state.save(st, "walkupdb", [{"id": 1}])
            out = walkupdb.sync(st, fetch=lambda u: {"data": [], "links": {"next": None}},
                                sleep=lambda s: None)
            self.assertEqual(out["players"], 0)
            self.assertEqual(state.load(st, "walkupdb", None), [{"id": 1}])


if __name__ == "__main__":
    unittest.main()
