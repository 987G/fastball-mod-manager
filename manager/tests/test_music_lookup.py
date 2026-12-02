import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from app import config
from app.music import lookup, picks, state
from app.rostereditor import View


class P:
    def __init__(self, i, pid, first, last, jersey=7, bats=0):
        self.i, self.id, self.first, self.last = i, pid, first, last
        self._bits = {"jersey": jersey, "bats": bats, "throws": 0}
        self.pos, self.team = 0, 0

    def bits(self, name):
        return self._bits[name]

    def rating(self, name):
        return 50


def view(*players):
    return View(league=SimpleNamespace(players=list(players), teams=[SimpleNamespace(full="T")]))


class LookupTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        root = Path(self._t.name)
        self.s = config.Settings(state=root / "state")
        self.songs = root / "songs"
        self.songs.mkdir()
        self.rng = random.Random(1)

    def mp3(self, name):
        p = self.songs / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
        return name

    def build(self, v, db_match=None, scanned=(), mapping=None, played=None):
        if played is not None:
            (state.folder(self.s) / "played.tsv").write_text(played, encoding="utf-8")
        with mock.patch.object(lookup.match, "match", return_value=db_match or {}), \
                mock.patch.object(lookup.songs, "scan", return_value=list(scanned)), \
                mock.patch.object(lookup.songs, "match_songs", return_value=mapping or {}):
            return lookup.build(self.s, v, {"walkup-music"}, self.songs, rng=self.rng)

    def path(self, name):
        return str(self.songs / name)

    def test_hand_pick_beats_walkupdb(self):
        v = view(P(0, 20802, "Brent", "Rushing"))
        self.mp3("mine.mp3")
        self.mp3("db.mp3")
        state.save(self.s, "walkupdb", [{"id": "w1", "name": "Brent Rushing", "songs": [{"spotify": "sp1"}]}])
        picks.set_pick(self.s, v, 0, "walkup", {"songs": ["mine.mp3"]})
        state.save(self.s, "starts", {"mine.mp3": {"seconds": 30.0, "method": "user", "confidence": 1}})
        lines = self.build(v, {0: "w1"}, mapping={"sp1": self.path("db.mp3")})
        self.assertEqual(lines, [f"id:20802|Rushing\twalkup\t{self.path('mine.mp3')}\t30.0"])

    def test_walkupdb_song_with_found_start_else_zero(self):
        v = view(P(0, 5, "A", "Bee"))
        self.mp3("db.mp3")
        state.save(self.s, "walkupdb", [{"id": "w1", "name": "A Bee", "songs": [{"spotify": "sp1"}]}])
        state.save(self.s, "starts", {"db.mp3": {"seconds": 12.5, "method": "preview", "confidence": 0.8}})
        lines = self.build(v, {0: "w1"}, mapping={"sp1": self.path("db.mp3")})
        self.assertEqual(lines, [f"id:5|Bee\twalkup\t{self.path('db.mp3')}\t12.5"])
        state.save(self.s, "starts", {})
        self.assertEqual(self.build(v, {0: "w1"}, mapping={"sp1": self.path("db.mp3")}),
                         [f"id:5|Bee\twalkup\t{self.path('db.mp3')}\t0.0"])

    def test_playlist_no_repeat_across_plays(self):
        v = view(P(0, 5, "A", "Bee"))
        names = [self.mp3(f"s{n}.mp3") for n in range(4)]
        picks.set_playlist(self.s, "Mix", names)
        picks.set_pick(self.s, v, 0, "walkup", {"playlist": "Mix"})
        played, seen = "", []
        for _ in range(2):          # each Play plays the first two of the order
            lines = self.build(v, played=played)
            order = [l.split("\t")[2] for l in lines]
            self.assertEqual(sorted(order), sorted(self.path(n) for n in names))
            if seen[-2:]:
                self.assertEqual(set(order[:2]), set(self.path(n) for n in names) - set(seen[-2:]))
            for f in order[:2]:
                played += f"id:5|Bee\twalkup\t{f}\n"
                seen.append(f)
        self.assertEqual(sorted(seen), sorted(self.path(n) for n in names))
        # all four played: a new cycle starts, every song available again
        order = [l.split("\t")[2] for l in self.build(v, played=played)]
        self.assertEqual(sorted(order), sorted(self.path(n) for n in names))

    def test_played_file_trimmed(self):
        v = view(P(0, 5, "A", "Bee"))
        names = [self.mp3(f"s{n}.mp3") for n in range(2)]
        picks.set_playlist(self.s, "Mix", names)
        picks.set_pick(self.s, v, 0, "walkup", {"playlist": "Mix"})
        a, b = self.path(names[0]), self.path(names[1])
        played = f"id:5|Bee\twalkup\t{a}\nid:5|Bee\twalkup\t{b}\nid:5|Bee\twalkup\t{a}\nid:9|Gone\twalkup\tzz\n"
        self.build(v, played=played)
        left = (self.s.state / "music" / "played.tsv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(left, ["id:9|Gone	walkup	zz", f"id:5|Bee\twalkup\t{a}"])

    def test_missing_file_dropped(self):
        v = view(P(0, 5, "A", "Bee"))
        self.mp3("there.mp3")
        picks.set_pick(self.s, v, 0, "walkup", {"songs": ["gone.mp3", "there.mp3"]})
        self.assertEqual(self.build(v), [f"id:5|Bee\twalkup\t{self.path('there.mp3')}\t0.0"])
        (self.songs / "there.mp3").unlink()
        self.assertEqual(self.build(v), [])

    def test_start_lookup_is_the_shared_one(self):
        v = view(P(0, 5, "A", "Bee"))
        self.mp3("sub/a.mp3")
        picks.set_pick(self.s, v, 0, "walkup", {"songs": ["sub/a.mp3"]})
        state.save(self.s, "starts", {"sub/a.mp3": {"seconds": 4.0, "method": "preview"},
                                      "a.mp3": {"seconds": 9.0, "method": "user"}})
        self.assertEqual(self.build(v), [f"id:5|Bee\twalkup\t{self.path('sub/a.mp3')}\t9.0"])   # yours wins

    def test_a_name_that_cannot_be_utf8_is_dropped_alone(self):
        v = view(P(0, 5, "A", "Bee"))
        self.mp3("good.mp3")
        with self.assertLogs("music", "WARNING") as logs:
            got = lookup._playable(self.songs, ["good.mp3", "bad\udc80.mp3"])
        self.assertEqual(got, [self.songs / "good.mp3"])
        self.assertEqual(len(logs.output), 1)
        picks.set_pick(self.s, v, 0, "walkup", {"songs": ["good.mp3"]})
        self.assertEqual(len(self.build(v)), 1)

    def test_entrance_line(self):
        v = view(P(0, 5, "A", "Bee"))
        self.mp3("e.mp3")
        picks.set_pick(self.s, v, 0, "entrance", {"songs": ["e.mp3"]})
        self.assertEqual(self.build(v), [f"id:5|Bee\tentrance\t{self.path('e.mp3')}\t0.0"])

    def test_made_and_rtts_keys(self):
        v = view()
        self.mp3("r.mp3")
        self.mp3("m.mp3")
        picks.set_made_pick(self.s, "Me", 1, "R", True, "walkup", {"songs": ["r.mp3"]})
        picks.set_made_pick(self.s, "Hernández", 12, "L", False, "walkup", {"songs": ["m.mp3"]})
        self.assertEqual(sorted(self.build(v)),
                         sorted([f"made:Hernández|12|1\twalkup\t{self.path('m.mp3')}\t0.0",
                                 f"rtts\twalkup\t{self.path('r.mp3')}\t0.0"]))

    def test_idless_roster_player_uses_made_key(self):
        v = view(P(0, 65535, "Joe", "Nobody", jersey=9, bats=1))
        self.mp3("n.mp3")
        picks.set_pick(self.s, v, 0, "walkup", {"songs": ["n.mp3"]})
        self.assertEqual(self.build(v), [f"made:Nobody|9|1\twalkup\t{self.path('n.mp3')}\t0.0"])

    def test_made_pick_with_letter_or_digit_writes_digit(self):
        self.mp3("m.mp3")
        for bats in ("S", 2, "2"):
            picks.set_made_pick(self.s, "Lee", 3, bats, False, "walkup", {"songs": ["m.mp3"]})
            self.assertEqual(self.build(view()), [f"made:Lee|3|2	walkup	{self.path('m.mp3')}	0.0"])
            state.save(self.s, "picks", {})

    def test_unchanged_files_not_reread(self):
        v = view(P(0, 5, "A", "Bee"))
        self.mp3("a - b.mp3")
        state.save(self.s, "walkupdb", [{"id": "w1", "name": "A Bee", "songs": [{"spotify": "sp1"}]}])
        calls = []

        def reader(p):
            calls.append(str(p))
            return {"title": "b", "artist": "a", "duration_s": 1}
        def run():
            with mock.patch.object(lookup.match, "match", return_value={0: "w1"}):
                return lookup.build(self.s, v, {"walkup-music"}, self.songs, rng=self.rng, reader=reader)
        run()
        self.assertEqual(len(calls), 1)
        run()
        self.assertEqual(len(calls), 1)
        (self.songs / "a - b.mp3").write_bytes(b"xyz")
        run()
        self.assertEqual(len(calls), 2)
        (self.songs / "a - b.mp3").unlink()
        run()
        self.assertEqual(state.load(self.s, "songs", None), {})

    def test_no_scan_when_hand_pick_covers_everyone(self):
        v = view(P(0, 5, "A", "Bee"))
        self.mp3("m.mp3")
        state.save(self.s, "walkupdb", [{"id": "w1", "name": "A Bee", "songs": [{"spotify": "sp1"}]}])
        picks.set_pick(self.s, v, 0, "walkup", {"songs": ["m.mp3"]})
        with mock.patch.object(lookup.match, "match", return_value={0: "w1"}),                 mock.patch.object(lookup.songs, "scan", side_effect=AssertionError):
            lookup.build(self.s, v, {"walkup-music"}, self.songs, rng=self.rng)

    def test_played_history_kept_for_absent_player(self):
        v = view(P(0, 5, "A", "Bee"))
        self.mp3("a.mp3")
        picks.set_pick(self.s, v, 0, "walkup", {"songs": ["a.mp3"]})
        other = "id:9|Gone\twalkup\tD:/away/x.mp3\n"
        self.build(v, played=other)
        left = (self.s.state / "music" / "played.tsv").read_text(encoding="utf-8")
        self.assertEqual(left, other)

    def test_played_untouched_when_lookup_write_fails(self):
        v = view(P(0, 5, "A", "Bee"))
        self.mp3("a.mp3")
        picks.set_pick(self.s, v, 0, "walkup", {"songs": ["a.mp3"]})
        played = f"id:5|Bee\twalkup\t{self.path('a.mp3')}\nid:9|Gone\twalkup\tz\n"
        (state.folder(self.s) / "played.tsv").write_text(played, encoding="utf-8")
        mod = SimpleNamespace(id="walkup-music", folder=self.songs.parent / "mod")
        real = lookup._write

        def fail(path, text):
            if path.name == "lookup.tsv":
                raise OSError("disk")
            real(path, text)
        with mock.patch.object(lookup.ed, "build_view", return_value=v),                 mock.patch.object(lookup.ed, "in_order", return_value=[]),                 mock.patch.object(lookup.match, "match", return_value={}),                 mock.patch.object(lookup, "_write", side_effect=fail):
            with self.assertRaises(OSError):
                lookup.write(self.s, {"walkup-music"}, [mod])
        self.assertEqual((self.s.state / "music" / "played.tsv").read_text(encoding="utf-8"), played)

    def test_last_name_cut_like_the_runtime(self):
        self.assertEqual(lookup.key_last("Hernández"), "Hernández")
        self.assertEqual(lookup.key_last("Montgomery-Featherstonehaugh"), "Montgomery-Feath")
        self.assertEqual(lookup.key_last("Ñandú" + "x" * 20), "Ñandú" + "x" * 11)
        self.assertEqual(lookup.key_last("Łukasz"), "?ukasz")
        self.assertEqual(lookup.key_last("é" * 20), "é" * 16)   # Latin-1: one byte per letter

    def test_long_last_in_id_key(self):
        v = view(P(0, 5, "A", "Montgomery-Featherstonehaugh"))
        self.mp3("a.mp3")
        picks.set_pick(self.s, v, 0, "walkup", {"songs": ["a.mp3"]})
        self.assertTrue(self.build(v)[0].startswith("id:5|Montgomery-Feath\twalkup\t"))

    def test_nothing_gives_empty_list(self):
        self.assertEqual(self.build(view(P(0, 5, "A", "Bee"))), [])


class WriteTests(unittest.TestCase):
    def test_write_only_when_selected(self):
        with tempfile.TemporaryDirectory() as t:
            s = config.Settings(state=Path(t) / "state")
            mod = SimpleNamespace(id="walkup-music", folder=Path(t) / "mod")
            with mock.patch.object(lookup.ed, "build_view", side_effect=AssertionError):
                lookup.write(s, set(), [mod])
            with mock.patch.object(lookup.ed, "build_view", return_value=view()), \
                    mock.patch.object(lookup.ed, "in_order", return_value=[]):
                lookup.write(s, {"walkup-music"}, [mod])
            self.assertEqual((Path(t) / "state" / "music" / "lookup.tsv").read_text(encoding="utf-8"), "")


if __name__ == "__main__":
    unittest.main()
