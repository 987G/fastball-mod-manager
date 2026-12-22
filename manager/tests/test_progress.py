"""app/progress.py: the state of a long job's bar (/api/state "session"."progress"), with a clock the test sets."""
import unittest

from app import launcher, progress


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.bar = progress.Progress(4, clock=lambda: self.now)
        self.bar.step(2, "Updating Fastball")

    def at(self, seconds, text="Compiling", done=None, total=None):
        self.now = 1000.0 + seconds
        self.bar.tell(text, done, total)
        return self.bar.snapshot()["left"]

    def test_the_snapshot(self):
        self.assertEqual(self.bar.snapshot(), {"title": "Updating Fastball", "step": 2, "steps": 4, "text": "",
                                               "done": None, "total": None, "left": None})
        self.bar.tell("Compiling", 3, 9)
        self.assertEqual(self.bar.snapshot(), {"title": "Updating Fastball", "step": 2, "steps": 4,
                                               "text": "Compiling", "done": 3, "total": 9, "left": None})
        self.bar.tell("Copying the game")
        snap = self.bar.snapshot()
        self.assertEqual((snap["text"], snap["done"], snap["total"]), ("Copying the game", None, None))

    def test_no_total_is_no_count(self):
        for done, total in ((None, 9), (3, None), (3, 0)):
            with self.subTest(done=done, total=total):
                self.bar.tell("x", done, total)
                self.assertEqual([self.bar.snapshot()[k] for k in ("done", "total", "left")], [None, None, None])

    def test_time_left_after_20_seconds_of_a_stage(self):
        self.assertIsNone(self.at(0, done=0, total=100))
        self.assertIsNone(self.at(19, done=19, total=100))
        self.assertEqual(self.at(20, done=20, total=100), 80)

    def test_time_left_is_from_the_last_60_seconds(self):
        for second in range(0, 101):
            self.at(second, done=second * 10, total=10000)       # 10 a second
        for second in range(101, 162):
            left = self.at(second, done=1000 + (second - 100), total=10000)   # then 1 a second
        self.assertEqual(left, 10000 - 1061)

    def test_a_stalled_stage_has_no_time_left(self):
        for second in range(0, 31):
            self.at(second, done=second, total=100)
        self.now += 30       # nothing came since: the speed goes down by itself
        self.assertEqual(self.bar.snapshot()["left"], 140)
        self.now += 60
        self.assertIsNone(self.bar.snapshot()["left"])

    def test_the_end_of_a_stage_is_zero_left(self):
        self.at(0, done=0, total=10)
        self.assertEqual(self.at(30, done=10, total=10), 0)

    def test_a_text_that_carries_the_count_is_one_stage(self):
        for second in range(0, 31):
            left = self.at(second, f"{second} of 100 pictures", second, 100)
        self.assertEqual(left, 70)

    def test_a_total_that_grows_is_one_stage(self):
        for second in range(0, 31):
            left = self.at(second, "pages", second, 100 + second)
        self.assertEqual(left, 100)

    def test_a_new_stage_starts_its_own_clock(self):
        stages = {"counts from the start again": ("Compiling", 1, 100), "other text and total": ("Pictures", 40, 500)}
        for label, (text, done, total) in stages.items():
            with self.subTest(label):
                self.setUp()
                self.at(0, done=0, total=100)
                self.assertIsNotNone(self.at(30, done=30, total=100))
                self.assertIsNone(self.at(31, text, done, total))
                self.assertIsNotNone(self.at(51, text, done + 20, total))

    def test_a_new_step_starts_its_own_clock(self):
        self.at(0, done=0, total=100)
        self.at(30, done=30, total=100)
        self.bar.step(3, "Updating your mods")
        self.assertIsNone(self.at(31, done=31, total=100))
        self.assertEqual((self.bar.snapshot()["step"], self.bar.snapshot()["title"]), (3, "Updating your mods"))

    def test_many_reports_keep_little(self):
        for i in range(100000):
            self.now += 0.001
            self.bar.tell("x", i, 100000)
        self.assertLess(len(self.bar._samples), 130)

    def test_bytes_are_shown_as_megabytes(self):
        self.assertEqual(progress.megabytes("Downloading x", 12_345_678, 133_104_954),
                         ("Downloading x (MB)", 12.3, 133.1))
        self.assertEqual(progress.megabytes("Unpacking x", None, None), ("Unpacking x", None, None))


class SessionProgressTests(unittest.TestCase):
    def test_the_session_carries_it_until_the_job_ends(self):
        for end in ("idle", "error"):
            with self.subTest(end):
                session = launcher.Session()
                self.assertIsNone(session.snapshot()["progress"])
                session.set("downloading", "x")
                session.progress = progress.Progress(1, clock=lambda: 0.0)
                session.set("building", "y")
                self.assertEqual(session.snapshot()["progress"]["steps"], 1)
                session.set(end, "z")
                self.assertIsNone(session.snapshot()["progress"])


if __name__ == "__main__":
    unittest.main()
