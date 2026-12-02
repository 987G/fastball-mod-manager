"""The progress a Music+ job reports: how far, how much is left, never backwards, never past the total."""
import tempfile
import unittest
from pathlib import Path

from app import config
from app.music import jobs, state, walkupdb


def page(n, last=False):
    return {"data": [{"id": n, "name": f"P {n}", "team": None, "number": n, "songs": []}],
            "links": {"next": None if last else f"https://walkupdb.com/api/players?page={n + 1}"}}


def run_sync(settings, n_pages):
    job, seen = jobs.Job(), []
    real = job.update

    def update(**kw):
        real(**kw)
        if "message" in kw and kw["message"].startswith("Reading"):
            seen.append(job.snapshot())
    job.update = update
    jobs.sync_work(settings, fetch=lambda url: page(int(url.rsplit("=", 1)[1]), int(url.rsplit("=", 1)[1]) == n_pages),
                   sleep=lambda s: None)(job)
    return job, seen


class LeftTextTests(unittest.TestCase):
    def test_plain_rounding(self):
        self.assertEqual(jobs.left_text(None), "")
        self.assertEqual(jobs.left_text(30), "less than a minute left")
        self.assertEqual(jobs.left_text(63), "about 1 minute left")
        self.assertEqual(jobs.left_text(180), "about 3 minutes left")


class SyncProgressTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = config.Settings(state=Path(self.tmp.name) / "state")

    def test_first_sync_estimates_225_pages_and_says_about(self):
        job, seen = run_sync(self.settings, 3)
        self.assertEqual((seen[0]["total"], seen[0]["estimated"], seen[0]["over"]), (225, True, False))
        self.assertEqual(seen[0]["message"], "Reading walkupdb: page 1 of about 225, 1 players so far, about 6 minutes left.")
        self.assertEqual(seen[0]["eta"], 224 * walkupdb.GAP)
        self.assertEqual(job.snapshot()["message"], "Done: 3 players from walkupdb.")
        self.assertIsNone(job.snapshot()["eta"])

    def test_the_finished_sync_is_remembered_and_sizes_the_next(self):
        run_sync(self.settings, 3)
        self.assertEqual(state.load(self.settings, "walkupdb-sync", {})["pages"], 3)
        job, seen = run_sync(self.settings, 3)
        self.assertEqual((seen[0]["total"], seen[0]["estimated"]), (3, False))
        self.assertEqual(seen[0]["message"], "Reading walkupdb: page 1 of about 3, 1 players so far, less than a minute left.")
        self.assertEqual(seen[2]["eta"], 0.0)
        self.assertEqual([s["done"] for s in seen], [1, 2, 3])

    def test_more_pages_than_expected_says_nearly_done_and_never_passes_100(self):
        state.save(self.settings, "walkupdb-sync", {"pages": 2})
        job, seen = run_sync(self.settings, 4)
        over = seen[2]
        self.assertTrue(over["over"])
        self.assertEqual(over["message"], "Reading walkupdb: page 3, 3 players so far, nearly done.")
        self.assertEqual((over["done"], over["total"]), (3, 3))
        self.assertTrue(all(s["done"] <= s["total"] for s in seen))

    def test_bad_remembered_page_count_falls_back_to_the_estimate(self):
        for bad in ({"pages": 0}, {"pages": "x"}, [], {"pages": True}):
            state.save(self.settings, "walkupdb-sync", bad)
            self.assertIsNone(jobs.previous_pages(self.settings))

    def test_a_failed_sync_does_not_overwrite_the_remembered_count(self):
        state.save(self.settings, "walkupdb-sync", {"pages": 221})
        with self.assertRaises(OSError):
            walkupdb.sync(self.settings, fetch=lambda u: (_ for _ in ()).throw(OSError("down")), sleep=lambda s: None)
        self.assertEqual(jobs.previous_pages(self.settings), 221)


class FindProgressTests(unittest.TestCase):
    def test_song_of_total_with_time_left_never_backwards(self):
        clock = iter([100.0, 110.0, 120.0, 130.0, 140.0, 150.0])
        real = jobs.time.monotonic
        jobs.time.monotonic = lambda: next(clock)
        self.addCleanup(setattr, jobs.time, "monotonic", real)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = config.Settings(state=Path(tmp.name) / "state")
        job, seen = jobs.Job(), []

        def finder(files, progress):
            for d in (0, 1, 3, 2, 4):            # 2 after 3 must not show
                progress(d, 4)
                seen.append(job.snapshot())
            return {}
        jobs.find_work(settings, Path(tmp.name), [Path("a"), Path("b"), Path("c"), Path("d")], finder)(job)
        self.assertEqual(seen[0]["message"], "Finding start points: starting on 4 songs.")
        self.assertEqual(seen[1]["message"], "Finding start points: song 1 of 4, less than a minute left.")
        self.assertEqual([s["done"] for s in seen], [0, 1, 3, 3, 4])
        self.assertEqual(seen[4]["message"], "Finding start points: song 4 of 4.")
        self.assertTrue(all(s["done"] <= s["total"] for s in seen))
        self.assertIsNone(job.snapshot()["eta"])


if __name__ == "__main__":
    unittest.main()
