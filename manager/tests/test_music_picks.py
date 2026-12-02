import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app import config
from app.music import picks
from app.rostereditor import View


def P(i, pid, first, last):
    return SimpleNamespace(i=i, id=pid, first=first, last=last, name=f"{first} {last}")


def view(*players, snaps=(), order=()):
    return View(league=SimpleNamespace(players=list(players)), snaps=list(snaps), order=list(order))


def make(tmp):
    return config.Settings(state=Path(tmp) / "state")


class PicksTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.s = make(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.v = view(P(0, 10, "Mookie", "Betts"), P(1, 11, "Aaron", "Judge"), P(2, 65535, "Joe", "Nobody"))

    def test_pick_follows_player_across_roster_mods(self):
        picks.set_pick(self.s, self.v, 0, "walkup", {"songs": ["a.mp3"]})
        # a roster mod moved him to another record index and renamed him Mookie -> Mike (same last name, same initial)
        v2 = view(P(0, 11, "Aaron", "Judge"), P(1, 99, "Zed", "Zee"), P(2, 10, "Mike", "Betts"))
        self.assertEqual(picks.resolve(self.s, v2), [(2, "walkup", ["a.mp3"])])

    def test_pick_skipped_when_id_holds_another_man(self):
        picks.set_pick(self.s, self.v, 0, "walkup", {"songs": ["a.mp3"]})
        v2 = view(P(0, 10, "Jose", "Ramirez"), P(1, 11, "Aaron", "Judge"))
        self.assertEqual(picks.resolve(self.s, v2), [])
        skipped = picks.skipped(self.s, v2)
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0][1],
                         "This pick was for Mookie Betts, but that spot now holds someone else.")

    def test_player_without_own_id_matches_by_name(self):
        picks.set_pick(self.s, self.v, 2, "walkup", {"songs": ["n.mp3"]})
        v2 = view(P(0, 65535, "Joe", "Nobody"))
        self.assertEqual(picks.resolve(self.s, v2), [(0, "walkup", ["n.mp3"])])

    def test_playlist_shared_by_two_players(self):
        picks.set_playlist(self.s, "Rock", ["r1.mp3", "r2.mp3"])
        picks.set_pick(self.s, self.v, 0, "walkup", {"playlist": "Rock"})
        picks.set_pick(self.s, self.v, 1, "walkup", {"playlist": "Rock"})
        self.assertEqual(picks.resolve(self.s, self.v),
                         [(0, "walkup", ["r1.mp3", "r2.mp3"]), (1, "walkup", ["r1.mp3", "r2.mp3"])])
        picks.set_playlist(self.s, "Rock", [])
        self.assertEqual(picks.resolve(self.s, self.v), [])
        self.assertEqual(len(picks.skipped(self.s, self.v)), 2)
        self.assertIn("playlist", picks.skipped(self.s, self.v)[0][1])

    def test_entrance_falls_back_to_walkup(self):
        # resolve returns only what is set; the runtime falls back from entrance to walkup lines
        picks.set_pick(self.s, self.v, 0, "walkup", {"songs": ["a.mp3"]})
        self.assertEqual(picks.resolve(self.s, self.v), [(0, "walkup", ["a.mp3"])])
        picks.set_pick(self.s, self.v, 0, "entrance", {"songs": ["e.mp3"]})
        self.assertEqual(picks.resolve(self.s, self.v),
                         [(0, "walkup", ["a.mp3"]), (0, "entrance", ["e.mp3"])])

    def test_clear_removes_entry(self):
        picks.set_pick(self.s, self.v, 0, "walkup", {"songs": ["a.mp3"]})
        picks.set_pick(self.s, self.v, 0, "walkup", None)
        self.assertEqual(picks.resolve(self.s, self.v), [])
        from app.music import state
        self.assertEqual(state.load(self.s, "picks", {})["players"], [])

    def test_made_players(self):
        picks.set_made_pick(self.s, "Smith", 7, "R", True, "walkup", {"songs": ["m.mp3"]})
        picks.set_made_pick(self.s, "Jones", 12, "L", False, "entrance", {"songs": ["j.mp3"]})
        self.assertEqual(picks.resolve_made(self.s),
                         [("rtts", "walkup", ["m.mp3"]), ("made:Jones|12|L", "entrance", ["j.mp3"])])
        picks.set_made_pick(self.s, "Smith", 7, "R", True, "walkup", None)
        self.assertEqual(picks.resolve_made(self.s), [("made:Jones|12|L", "entrance", ["j.mp3"])])

    def test_pick_skipped_when_mod_changes_initial(self):
        picks.set_pick(self.s, self.v, 0, "walkup", {"songs": ["a.mp3"]})
        before = [(p.first, p.last) for p in self.v.league.players]
        v2 = view(P(0, 10, "Zack", "Betts"), P(1, 11, "Aaron", "Judge"), P(2, 65535, "Joe", "Nobody"),
                  snaps=[("m1", before)], order=["m1"])
        self.assertEqual(picks.resolve(self.s, v2), [])
        self.assertEqual(picks.skipped(self.s, v2)[0][1],
                         "This pick was for Mookie Betts, but that spot now holds someone else.")

    def test_pick_kept_when_unrelated_mod_toggled(self):
        picks.set_pick(self.s, self.v, 0, "walkup", {"songs": ["a.mp3"]})
        before = [(p.first, p.last) for p in self.v.league.players]
        v2 = view(P(0, 10, "Mookie", "Betts"), P(1, 11, "Aaron", "Judge"), P(2, 65535, "Joe", "Nobody"),
                  snaps=[("m1", before[:1] + [("Old", "Guy")] + before[2:])], order=["m1"])
        self.assertEqual(picks.resolve(self.s, v2), [(0, "walkup", ["a.mp3"])])

    def test_resolve_many_made_style_entries_fast(self):
        import time
        players = [P(i, 65535, f"F{i}", f"L{i}") for i in range(1500)]
        v = view(*players)
        for i in range(50):
            picks.set_pick(self.s, v, i * 25, "walkup", {"songs": [f"{i}.mp3"]})
        t = time.time()
        out = picks.resolve(self.s, v)
        self.assertEqual(len(out), 50)
        self.assertLess(time.time() - t, 1.0)

    def test_rename_playlist_keeps_links(self):
        picks.set_playlist(self.s, "Rock", ["r.mp3"])
        picks.set_playlist(self.s, "Pop", ["p.mp3"])
        picks.set_pick(self.s, self.v, 0, "walkup", {"playlist": "Rock"})
        picks.set_made_pick(self.s, "Smith", 7, "R", True, "entrance", {"playlist": "Rock"})
        picks.rename_playlist(self.s, "Rock", "Hard")
        self.assertEqual(picks.resolve(self.s, self.v), [(0, "walkup", ["r.mp3"])])
        self.assertEqual(picks.resolve_made(self.s), [("rtts", "entrance", ["r.mp3"])])
        self.assertEqual(sorted(picks.playlists(self.s)), ["Hard", "Pop"])
        with self.assertRaises(ValueError):
            picks.rename_playlist(self.s, "Hard", "Pop")
        with self.assertRaises(ValueError):
            picks.rename_playlist(self.s, "Hard", "")

    def test_corrupt_picks_file_kept_aside(self):
        from app.music import state
        f = state.folder(self.s) / "picks.json"
        f.write_text("{not json", encoding="utf-8")
        picks.set_playlist(self.s, "Rock", ["r.mp3"])
        self.assertEqual((state.folder(self.s) / "picks.json.bad").read_text(encoding="utf-8"), "{not json")
        self.assertEqual(picks.playlists(self.s), {"Rock": ["r.mp3"]})

    def test_unreadable_picks_file_not_replaced(self):
        from unittest import mock
        from app.music import state
        picks.set_playlist(self.s, "Rock", ["r.mp3"])
        f = state.folder(self.s) / "picks.json"
        before = f.read_text(encoding="utf-8")
        real = Path.read_text

        def locked(self_, *a, **k):
            if self_.name == "picks.json":
                raise PermissionError("locked")
            return real(self_, *a, **k)
        with mock.patch.object(Path, "read_text", locked):
            with self.assertRaises(OSError):
                picks.set_playlist(self.s, "Pop", ["p.mp3"])
        self.assertEqual(f.read_text(encoding="utf-8"), before)
        self.assertFalse((state.folder(self.s) / "picks.json.bad").exists())

    def test_picks_file_that_is_not_an_object_kept_aside(self):
        from app.music import state
        f = state.folder(self.s) / "picks.json"
        f.write_text("[1, 2]", encoding="utf-8")
        picks.set_pick(self.s, self.v, 0, "walkup", {"songs": ["a.mp3"]})
        self.assertEqual((state.folder(self.s) / "picks.json.bad").read_text(encoding="utf-8"), "[1, 2]")
        self.assertEqual(picks.resolve(self.s, self.v), [(0, "walkup", ["a.mp3"])])

    def test_every_writer_refuses_an_unreadable_file(self):
        from unittest import mock
        from app.music import state
        picks.set_playlist(self.s, "Rock", ["r.mp3"])
        f = state.folder(self.s) / "picks.json"
        before = f.read_text(encoding="utf-8")
        real = Path.read_text

        def locked(self_, *a, **k):
            if self_.name == "picks.json":
                raise PermissionError("locked")
            return real(self_, *a, **k)
        with mock.patch.object(Path, "read_text", locked):
            for call in (lambda: picks.set_pick(self.s, self.v, 0, "walkup", {"songs": ["a.mp3"]}),
                         lambda: picks.set_made_pick(self.s, "", 0, "R", True, "walkup", {"songs": ["a.mp3"]}),
                         lambda: picks.rename_playlist(self.s, "Rock", "Hard"),
                         lambda: picks.set_playlist(self.s, "Pop", ["p.mp3"], new=True)):
                with self.assertRaises(state.Unreadable):
                    call()
        self.assertEqual(f.read_text(encoding="utf-8"), before)

    def test_new_playlist_never_replaces_one_with_its_name(self):
        picks.set_playlist(self.s, "Rock", ["r.mp3"])
        with self.assertRaises(picks.Taken) as got:
            picks.set_playlist(self.s, "Rock", ["x.mp3"], new=True)
        self.assertEqual(str(got.exception), "There is already a playlist called Rock.")
        self.assertEqual(picks.playlists(self.s), {"Rock": ["r.mp3"]})
        picks.set_playlist(self.s, "Rock", ["x.mp3"])                        # editing it is still fine
        self.assertEqual(picks.playlists(self.s), {"Rock": ["x.mp3"]})
        picks.set_playlist(self.s, "Pop", ["p.mp3"], new=True)
        self.assertEqual(sorted(picks.playlists(self.s)), ["Pop", "Rock"])

    def test_one_result_per_index_and_role(self):
        from app.music import state
        picks.set_pick(self.s, self.v, 0, "walkup", {"songs": ["a.mp3"]})
        d = state.load(self.s, "picks", {})
        dup = dict(d["players"][0]); dup["walkup"] = {"songs": ["b.mp3"]}
        d["players"].append(dup)
        state.save(self.s, "picks", d)
        self.assertEqual(picks.resolve(self.s, self.v), [(0, "walkup", ["a.mp3"])])

    def test_empty_playlist_names_refused(self):
        with self.assertRaises(ValueError):
            picks.set_pick(self.s, self.v, 0, "walkup", {"playlist": ""})
        with self.assertRaises(ValueError):
            picks.set_playlist(self.s, "", ["a.mp3"])
        with self.assertRaises(ValueError):
            picks.set_playlist(self.s, 5, ["a.mp3"])


if __name__ == "__main__":
    unittest.main()


class PicksLockTests(unittest.TestCase):
    def test_parallel_writes_lose_nothing(self):
        import threading
        with tempfile.TemporaryDirectory() as t:
            s = make(t)
            names = [f"L{n}" for n in range(30)]
            threads = [threading.Thread(target=picks.set_playlist, args=(s, n, ["a.mp3"])) for n in names]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            self.assertEqual(sorted(picks.playlists(s)), sorted(names))

    def test_rename_with_a_non_string_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(ValueError):
                picks.rename_playlist(make(t), ["x"], "y")
