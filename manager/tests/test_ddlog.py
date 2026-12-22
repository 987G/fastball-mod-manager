"""app/ddlog.py: the counts of Diamond Dynasty's downloads, read from the log of Fastball's setup.

The lines are invented, in the form Fastball 0.2.2's tools print them (tools/packages/card_import26.py, card_art26.py,
fetch_cosmetics.py, pack_card_art.py, match_cosmetics.py, get_pillow.py; tools/equipment/pictures.py)."""
import tempfile
import threading
import time
import unittest
from pathlib import Path

from app import ddlog, progress


class CountTests(unittest.TestCase):
    def check(self, line, *want):
        for shown in (line, "[    12.3]   " + line, "[  2009.0]     " + line, line + "\r\n"):
            with self.subTest(line=shown):
                self.assertEqual(ddlog.count(shown), want)

    def test_the_card_list(self):   # card_import26.py
        self.check("import: page 12/146", "Reading the card list", 12, 146)

    def test_the_card_pictures(self):   # card_art26.py
        self.check("import: pictures 2651/3646", "Downloading card pictures", 2651, 3646)
        self.check("import: pictures 0/3646 0 bytes", "Downloading card pictures", 0, 3646)
        self.check("import: pictures 3646/3646 409033396 bytes", "Downloading card pictures", 3646, 3646)

    def test_packing_them(self):   # pack_card_art.py
        self.check("packed 300/3582", "Packing the card pictures", 300, 3582)

    def test_the_item_lists(self):   # fetch_cosmetics.py
        self.check("bat skins: page 3 of 9", "Reading the bat skins", 3, 9)
        self.check("equipment: page 1 of 28, 25 items", "Reading the equipment list", 1, 28)
        self.check("unlockable: page 77 of 77, 1922 items", "Reading the list of unlockables", 77, 77)
        self.check("sponsorship: page 2 of 5, 50 items", "Reading the list of sponsorships", 2, 5)
        self.check("stadium: page 2 of 2, 28 items", "Reading the list of stadiums", 2, 2)

    def test_the_equipment_tools_pictures(self):   # pictures.py
        self.check("pictures: 40 of 491, about 4 min left", "Making the item pictures", 40, 491)
        self.check("pictures: 480 of 491, about 9 s left", "Making the item pictures", 480, 491)
        self.check("pictures: 491 of 491 in 212 s", "Making the item pictures", 491, 491)

    def test_other_lines(self):
        for line in (
                "", "   ", "[     0.3]", "Downloading the card pictures (about half an hour the first time)",
                "[   148.1] Making the item pictures from your game files: 3 of 9 3/9 items",
                "[     1.2] cpu: x86-64-v3 (CPUID)", "[     1.2] run: C:\\Setup\\python.exe -X utf8 packed 3/9",
                '[     1.2] {"type": "progress", "text": "import: page 3/9", "done": 3, "total": 9}',
                "import: reused 1200 pictures", "import: skipped a card on page 3: 4/9", "Validated 3646 cards from 146 pages.",
                "import: duplicate card 00000000-0000-0000-0000-000000000000 on page 3, first kept",
                "art: no picture for 00000000-0000-0000-0000-000000000000 (page 3)",
                "00000000-0000-0000-0000-000000000000.webp: HTTP Error 404: Not Found",
                '{"bytes": 409033396, "failed": 0, "pending": 0}', "Pillow already present (13.0.0)",
                "repacking every card at 512 x 512 (was 256)", "picture shapes: 363x512 3369",
                "card art: 3369 packed, 0 already packed, 0 failed, 3369 cards, 512 x 512",
                "=== equipment ===", "equipment: 687 items", "pictures: 216",
                "pictures: 216 downloaded, 0 already there, 0 unused removed",
                "pictures: making 491 equipment pictures from your game files on 6 processor cores (only the first time)",
                "matched: bat sure 114, socks sure 8", "Done (0 pictures failed)."):
            with self.subTest(line=line):
                self.assertIsNone(ddlog.count(line))

    def test_a_count_that_makes_no_sense(self):
        for line in ("import: pictures 0/0 0 bytes", "import: page 9/8", "packed 0/0", "equipment: page 3 of 2, 1 items",
                     "import: page -1/8", "import: page 1/"):
            with self.subTest(line=line):
                self.assertIsNone(ddlog.count(line))


class Told:
    """In place of a progress.Progress: what it was told, and a way to wait for it."""

    def __init__(self):
        self.all, self.news = [], threading.Condition()

    def tell(self, text, done=None, total=None):
        with self.news:
            self.all.append((text, done, total))
            self.news.notify_all()

    def wait(self, *want) -> bool:
        with self.news:
            return self.news.wait_for(lambda: self.all and self.all[-1] == want, 10)


class FollowerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path, self.told = Path(folder.name) / "setup-1.log", Told()
        self.follower = ddlog.Follower(self.path, self.told)
        self.addCleanup(self.follower.stop)

    def write(self, data: str | bytes) -> None:
        with open(self.path, "ab") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)

    def looked_again(self) -> None:
        time.sleep(3 * ddlog.EVERY)

    def test_a_log_that_comes_later(self):
        self.follower.start()
        self.looked_again()
        self.write("[     1.8]   import: page 1/146\n")
        self.assertTrue(self.told.wait("Reading the card list", 1, 146), self.told.all)
        self.write("[     2.8]   import: page 2/146\n")
        self.assertTrue(self.told.wait("Reading the card list", 2, 146), self.told.all)
        self.assertEqual(len(self.told.all), 2)   # each line once

    def test_half_a_line_waits_for_its_rest(self):
        self.write("[     1.8]   import: page 1")
        self.follower.start()
        self.looked_again()
        self.assertEqual(self.told.all, [])
        self.write("4/146\r\n")
        self.assertTrue(self.told.wait("Reading the card list", 14, 146), self.told.all)

    def test_bad_utf8(self):
        self.write(b"[     1.8]   caf\xe9 \xff\xfe\n[     1.9]   packed 250/3369\n")
        self.follower.start()
        self.assertTrue(self.told.wait("Packing the card pictures", 250, 3369), self.told.all)

    def test_a_character_cut_in_two(self):
        whole = "[     1.8]   Los \u00c1ngeles\n[     1.9]   packed 250/3369\n".encode("utf-8")
        cut = whole.index(b"\xc3") + 1
        self.write(whole[:cut])
        self.follower.start()
        self.looked_again()
        self.write(whole[cut:])
        self.assertTrue(self.told.wait("Packing the card pictures", 250, 3369), self.told.all)

    def test_a_count_of_a_stage_that_is_over_is_not_told(self):
        # the setup has said "Adding the picture library" already: a late count would put the full bar back
        self.write("[     1.0]   import: pictures 9/9 77 bytes\n[     1.1] Adding the picture library (Pillow, from PyPI)\n"
                   "[     1.1] run: python.exe get_pillow.py\n")
        self.follower.start()
        self.looked_again()
        self.assertEqual(self.told.all, [])

    def test_a_count_after_the_stages_first_lines_is_told(self):
        self.write("[     1.1] Packing the card pictures for the game\n[     1.1] run: python.exe pack_card_art.py\n"
                   "[     9.1]   packed 250/3369\n")
        self.follower.start()
        self.assertTrue(self.told.wait("Packing the card pictures", 250, 3369), self.told.all)

    def test_the_equipment_pictures_have_no_count(self):
        # fetch_cosmetics.py says nothing for over a minute after the last page of the equipment
        self.write("[     1.1]     equipment: page 28 of 28, 687 items\n")
        self.follower.start()
        self.assertTrue(self.told.wait("Downloading the equipment pictures", None, None), self.told.all)

    def test_it_feeds_the_progress_bar(self):
        bar = progress.Progress(1)
        self.write("[     1.0]   import: pictures 5/9 77 bytes\n")
        follower = ddlog.Follower(self.path, bar)
        follower.start()
        self.looked_again()
        follower.stop()
        snap = bar.snapshot()
        self.assertEqual((snap["text"], snap["done"], snap["total"]), ("Downloading card pictures", 5, 9))

    def test_stop_ends_the_thread(self):
        before = set(threading.enumerate())
        self.follower.start()
        mine = set(threading.enumerate()) - before
        self.assertEqual(len(mine), 1)
        started = time.monotonic()
        self.follower.stop()
        self.assertLess(time.monotonic() - started, 1)
        self.assertFalse(mine.pop().is_alive())
        self.write("[     1.0]   import: page 1/9\n")
        self.looked_again()
        self.assertEqual(self.told.all, [])
        self.follower.stop()   # again is fine

    def test_stop_without_start(self):
        self.follower.stop()


if __name__ == "__main__":
    unittest.main()
