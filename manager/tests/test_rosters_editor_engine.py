"""app/rosters.py: the roster file keys the ROSTERS screen adds (ours; Mod the Show Manager ignores them):
"lineup": "auto" on a team, "free_agents" and "arcade" at the top. A made-up league (tests/le90_fixtures.py)."""
import unittest

from app import rosters
from tests.le90_fixtures import APP_SIZES, league_bytes
from tests.test_rosters import base_players, doc


class Engine(unittest.TestCase):
    def setUp(self):
        self.players = base_players()
        self.rdata, self.pdata = league_bytes(self.players, app=APP_SIZES)

    def league(self):
        return rosters.League(self.rdata, self.pdata)

    def find(self, lg, first, last):
        return next(p for p in lg.players if (p.first, p.last) == (first, last))

    def look(self, lg, i, field):
        return lg.pdb.int(lg.pdb.tables["D_PLAYER_APP"][i], field)

    def test_lineup_auto_refills_without_holes(self):
        lg = self.league()
        before = [bytes(s) + bytes(o) for s, o in lg.roster_of(0).lineups]
        self.assertFalse(lg.roster_of(0).holes())
        lg.apply_doc(doc({"team": "SPI", "players": [{"first": "HA8", "last": "BatA8", "ratings": {
            "contact_vs_l": 120, "contact_vs_r": 120, "power_vs_l": 120, "power_vs_r": 120}}]}))
        self.assertEqual([bytes(s) + bytes(o) for s, o in lg.roster_of(0).lineups], before)   # no key: untouched
        lg.apply_doc(doc({"team": "SPI", "lineup": "auto"}))
        spots, order = lg.roster_of(0).lineups[0]
        bats = [lg.players[lg.roster_of(0).slots[spots[pos]] - 1].rating("CONTACT_LEFT") for pos in order]
        self.assertEqual(bats, sorted(bats, reverse=True))   # made again: best hitter first
        self.assertNotEqual([bytes(s) + bytes(o) for s, o in lg.roster_of(0).lineups], before)

    def test_lineup_other_value_is_a_note(self):
        lg = self.league()
        lg.apply_doc(doc({"team": "SPI", "lineup": "best"}), "x.json")
        self.assertEqual(lg.notes, ['x.json: the lineup of team "SPI" is not "auto", so the lineups were left as '
                                    'they were.'])

    def test_free_agents_released_and_edited(self):
        lg = self.league()
        lg.apply_doc(doc(free_agents=[{"first": "HA2", "last": "BatA2", "number": 42}]))
        p = self.find(lg, "HA2", "BatA2")
        self.assertEqual((p.team, p.bits("jersey")), (255, 42))
        self.assertNotIn(p.i + 1, lg.roster_of(0).slots)
        self.assertFalse(lg.roster_of(0).holes())          # his lineup spot went to someone else
        # a free agent stays one and only his values change
        lg.apply_doc(doc(free_agents=[{"id": 3008, "overall": 80}]))
        self.assertEqual((lg.players[32].team, lg.players[32].rating("RANK")), (255, 80))

    def test_free_agents_new_name_takes_spare(self):
        lg = self.league()
        lg.apply_doc(doc(free_agents=[{"first": "New", "last": "Guy", "pos": "2B"}, {"first": "No", "pos": "C"}]),
                     "x.json")
        p = self.find(lg, "New", "Guy")
        self.assertEqual((p.i, p.team, p.pos), (35, 255, 3))
        self.assertEqual(lg.notes, ["x.json: among the free agents, No is a new player without a last name, so he "
                                    "was skipped."])

    def test_arcade_mlb_only(self):
        lg = self.league()
        lg.apply_doc(doc(arcade={"teams": "mlb", "ratings": {"hitting": 110, "running": 99}, "overall": 105,
                                 "bat": 22, "head": 200, "body": {"shoulders": 180, "arms": 170}}))
        mlb, minor, free = lg.players[6], self.find(lg, "Minor", "Low"), lg.players[32]
        self.assertEqual([mlb.rating(f) for f in ("CONTACT_LEFT", "POWER_RIGHT", "SPEED", "RANK")], [110, 110, 99, 105])
        self.assertEqual(mlb.gear("BAT"), 22)
        self.assertEqual([self.look(lg, 6, f) for f in ("HEAD_SCALE", "SHOULDERS_SCALE", "ARMS_SCALE", "HIPS_SCALE")],
                         [200, 180, 170, 127])
        arm = lg.players[0]                           # a pitcher: no hitting group, but running, overall and looks
        self.assertEqual([arm.rating(f) for f in ("CONTACT_LEFT", "SPEED", "RANK")], [60, 99, 105])
        for other in (minor, free):
            self.assertEqual((other.rating("SPEED"), self.look(lg, other.i, "HEAD_SCALE")), (0, 127))
            self.assertNotEqual(other.gear("BAT"), 22)

    def test_arcade_all_and_clamps(self):
        lg = self.league()
        lg.apply_doc(doc(arcade={"ratings": {"pitching": 200, "magic": 5}, "head": 300, "teams": "some"}), "x.json")
        self.assertEqual([p.rating("STAMINA") for p in (lg.players[0], lg.players[32])], [125, 125])
        self.assertEqual(self.look(lg, 32, "HEAD_SCALE"), 255)
        self.assertEqual(lg.notes, [
            'x.json: the arcade teams "some" are not "mlb" or "all", so every team was used.',
            "x.json: the arcade pitching 200 was set to 125 (ratings go from 0 to 125).",
            'x.json: the arcade settings have a rating group called "magic", which the manager does not know, so '
            "it was left out.",
            "x.json: the arcade head 300 was set to 255 (sizes go from 0 to 255)."])
        self.assertEqual(rosters.check_doc(doc(arcade={"ratings": {"pitching": 200, "magic": 5}, "head": 300,
                                                       "teams": "some"}), "x.json"), lg.notes)

    def test_arcade_pitching_group_only_for_pitchers(self):
        lg = self.league()
        lg.apply_doc(doc(arcade={"ratings": {"pitching": 99, "hitting": 90}}))
        self.assertEqual([lg.players[0].rating(f) for f in ("STAMINA", "CONTACT_LEFT")], [99, 60])
        self.assertEqual([lg.players[6].rating(f) for f in ("STAMINA", "CONTACT_LEFT")], [40, 90])

    def test_top_level_auto_lineup(self):
        lg = self.league()
        lg.apply_doc(doc({"team": "SPI", "players": [{"first": "HA8", "last": "BatA8", "ratings": {
            "contact_vs_l": 120, "contact_vs_r": 120, "power_vs_l": 120, "power_vs_r": 120}}]}))
        before = [bytes(s) + bytes(o) for s, o in lg.roster_of(0).lineups]
        lg.apply_doc(doc(auto_lineup=["0", "Nowhere"]), "x.json")
        self.assertNotEqual([bytes(s) + bytes(o) for s, o in lg.roster_of(0).lineups], before)
        spots, order = lg.roster_of(0).lineups[0]
        self.assertEqual(lg.players[lg.roster_of(0).slots[spots[order[0]]] - 1].last, "BatA8")
        self.assertEqual(lg.notes, ['x.json: the game has no team called "Nowhere" to make lineups for, so it was '
                                    'skipped.'])
        self.assertEqual(rosters.check_doc(doc(auto_lineup="0"), "x.json"),
                         ["x.json: the teams for new lineups are not given as a list, so they were skipped."])

    def test_arcade_then_team_entry_wins(self):
        lg = self.league()
        lg.apply_doc(doc({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1", "ratings": {"speed": 3}}]},
                         arcade={"ratings": {"running": 99}}))
        self.assertEqual(self.find(lg, "HA1", "BatA1").rating("SPEED"), 3)
        self.assertEqual(self.find(lg, "HA2", "BatA2").rating("SPEED"), 99)

    def test_arcade_without_sizes_in_the_game_is_a_note(self):
        rdata, pdata = league_bytes(self.players)       # looks without the size fields
        lg = rosters.League(rdata, pdata)
        lg.apply_doc(doc(arcade={"head": 200}), "x.json")
        self.assertEqual(lg.notes, ["x.json: the game's looks have no Head size, so Head size values were left out."])

    def test_last_touched(self):
        lg = self.league()
        lg.apply_doc(doc({"team": "SHE", "rename": {"city": "Ogdenville"},
                          "players": [{"first": "HA1", "last": "BatA1"}]}))
        teams, players = lg.last_touched()
        self.assertEqual(teams, {0, 1})                    # he left team 0's slots and joined team 1's
        self.assertIn(self.find(lg, "HA1", "BatA1").i, players)
        lg.apply_doc(doc({"team": "SHE", "players": [{"first": "HA1", "last": "BatA1", "number": 9}]}))
        self.assertEqual(lg.last_touched(), (set(), {self.find(lg, "HA1", "BatA1").i}))

    def test_old_files_unchanged_by_new_keys(self):
        plain = doc({"team": "SPI", "players": [{"first": "Babe", "last": "Ruth", "number": 3}]})
        a, b = self.league(), self.league()
        a.apply_doc(plain)
        b.apply_doc(dict(plain, free_agents=[], arcade={}))
        for rel in rosters.ROSTER_FILES[:1] + rosters.ROSTER_FILES[3:4]:
            data = self.rdata if "ROSTERS" in rel else self.pdata
            self.assertEqual(a.write_into(rel, data), b.write_into(rel, data))
        self.assertEqual(b.notes, [])

    def test_free_agents_and_arcade_shapes_are_notes(self):
        notes = rosters.check_doc(doc(free_agents="x", arcade=[1]), "x.json")
        self.assertEqual(notes, ["x.json: the arcade settings are not in the form the manager reads, so they were "
                                 "left out.",
                                 "x.json: the free agents are not given as a list, so they were skipped."])


if __name__ == "__main__":
    unittest.main()
