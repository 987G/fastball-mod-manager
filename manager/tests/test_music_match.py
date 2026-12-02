import unittest
from types import SimpleNamespace as NS

from app import rosters
from app.music import match as music_match

TEAMS = [NS(full="Los Angeles Dodgers"), NS(full="New York Yankees"), NS(full="Boston Red Sox")]


class _Player:
    def __init__(self, i, first, last, team, number):
        self.i, self.id, self.first, self.last, self.team, self._n = i, i + 1, first, last, team, number
        self.pos = 0

    def bits(self, name):
        return self._n if name == "jersey" else 0

    def rating(self, name):
        return 50


def make_view(*rows):
    """rows: (first, last, team index or None for a free agent, jersey)."""
    players = [_Player(i, f, l, rosters.FREE_AGENT if t is None else t, n) for i, (f, l, t, n) in enumerate(rows)]
    return NS(league=NS(players=players, teams=TEAMS), player_from={})


def w(id, name, team=None, number=None):
    return {"id": id, "name": name, "mlb_id": id, "number": number, "team": team, "songs": []}


class MatchTests(unittest.TestCase):
    def test_first_and_last_match(self):
        view = make_view(("Mookie", "Betts", 0, 50), ("Aaron", "Judge", 1, 99), ("Nobody", "Known", 2, 1))
        db = [w(10, "Mookie Betts"), w(11, "Aaron Judge")]
        self.assertEqual(music_match.match(view, db), {0: 10, 1: 11, 2: None})

    def test_namesakes_split_by_team_and_jersey(self):
        view = make_view(("Will", "Smith", 0, 16), ("Will", "Smith", 2, 13))
        db = [w(1, "Will Smith", "Los Angeles Dodgers", "16"), w(2, "Will Smith", "Boston Red Sox", "13")]
        self.assertEqual(music_match.match(view, db), {0: 1, 1: 2})
        # jersey alone splits them when the team is unknown to walkupdb
        db = [w(1, "Will Smith", None, "16"), w(2, "Will Smith", None, 13)]
        self.assertEqual(music_match.match(view, db), {0: 1, 1: 2})
        # nothing breaks the tie: no guess
        db = [w(1, "Will Smith", None, None), w(2, "Will Smith", None, None)]
        self.assertEqual(music_match.match(view, db), {0: None, 1: None})

    def test_one_walkupdb_player_one_game_player(self):
        view = make_view(("Luis", "Garcia", 0, 5), ("Luis", "Garcia", 1, 77))
        db = [w(1, "Luis Garcia", "Los Angeles Dodgers", 5)]
        self.assertEqual(music_match.match(view, db), {0: 1, 1: None})
        # equally good claims: neither gets him
        db = [w(1, "Luis Garcia", None, None)]
        self.assertEqual(music_match.match(view, db), {0: None, 1: None})

    def test_accents_and_suffixes(self):
        view = make_view(("Vladimir", "Guerrero Jr.", 1, 27), ("José", "Ramírez", 0, 11))
        db = [w(1, "Vladimir Guerrero"), w(2, "Jose Ramirez Jr.")]
        self.assertEqual(music_match.match(view, db), {0: 1, 1: 2})

    def test_cut_names_not_needed_with_full_roster_names(self):
        view = make_view(("Javier", "Encarnacion-Strand", 0, 8), ("Javier", "Encarnacion", 1, 8))
        db = [w(1, "Christian Encarnacion-Strand"), w(2, "Javier Encarnacion-Strand")]
        # full last names, so a prefix never matches
        self.assertEqual(music_match.match(view, db), {0: 2, 1: None})

    def test_free_agents_and_bad_team_index(self):
        view = make_view(("A", "B", None, 1), ("C", "D", 99, 2))
        db = [w(1, "A B", "Boston Red Sox"), w(2, "C D")]
        self.assertEqual(music_match.match(view, db), {0: 1, 1: 2})

    def test_created_player_never_matched(self):
        view = make_view(("Mookie", "Betts", 0, 50), ("Aaron", "Judge", 1, 99))
        view.league.players[1].id = 65535
        db = [w(10, "Mookie Betts"), w(11, "Aaron Judge")]
        self.assertEqual(music_match.match(view, db), {0: 10, 1: None})

    def test_unique_name_vetoed_when_team_and_jersey_both_differ(self):
        view = make_view(("Aaron", "Judge", 2, 5))
        db = [w(1, "Aaron Judge", "New York Yankees", "99")]
        self.assertEqual(music_match.match(view, db), {0: None})

    def test_unique_name_kept_when_one_agrees(self):
        db = [w(1, "Aaron Judge", "New York Yankees", "99")]
        for row in [("Aaron", "Judge", 1, 5), ("Aaron", "Judge", 2, 99), ("Aaron", "Judge", None, 5)]:
            self.assertEqual(music_match.match(make_view(row), db), {0: 1}, row)
        for r in [w(1, "Aaron Judge", None, "99"), w(1, "Aaron Judge", "New York Yankees", None)]:
            self.assertEqual(music_match.match(make_view(("Aaron", "Judge", 2, 5)), [r]), {0: 1})


if __name__ == "__main__":
    unittest.main()
