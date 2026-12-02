"""app/rosters.py: MTSM roster files ("format": "modtheshow-roster") carried out on a made-up league."""
import unittest

from app import le90, rosters
from tests.le90_fixtures import ATT, full_team, league_bytes, player, within

YANKS = 0   # "Springfield Isotopes" SPI in the made-up league


def doc(*teams, **extra):
    return {"format": rosters.FORMAT, "teams": list(teams), **extra}


def base_players():
    """Team 0 and team 1 full; legends as free agents (scanned); spares with built faces: free agents and low
    minors (team 66 and 68); a scanned free agent with the lowest overall (must never be used as a spare)."""
    out = full_team(0, "A") + full_team(1, "B")
    out += [player("Babe", "Ruth", 255, 0, head=0, rank=99, pid=3008),
            player("Lou", "Gehrig", 255, 2, head=0, rank=99, pid=3009),
            player("Scanned", "Freeagent", 255, 3, head=0, rank=1),
            player("Spare", "Hitter", 255, 4, head=3, rank=40),
            player("Spare", "Arm", 255, 0, head=2, rank=30),
            player("Minor", "Low", 68, 5, head=1, rank=20),
            player("Minor", "Lower", 66, 6, head=1, rank=10),
            player("Minor", "Arm", 68, 0, head=1, rank=25),
            player("Triple", "A", 40, 7, head=1, rank=5)]
    return out


class Fixture(unittest.TestCase):
    def setUp(self):
        self.players = base_players()
        self.rdata, self.pdata = league_bytes(self.players)

    def league(self):
        return rosters.League(self.rdata, self.pdata)

    def find(self, lg, first, last):
        return next(p for p in lg.players if (p.first, p.last) == (first, last))

    def slots(self, lg, team):
        return lg.roster_of(team).slots

    def on_team(self, lg, team):
        """Names in roster slot order."""
        return [(lg.players[n - 1].first, lg.players[n - 1].last) for n in self.slots(lg, team) if n]


class Teams(Fixture):
    def test_find_team_by_full_nickname_short(self):
        lg = self.league()
        for name in ("Springfield Isotopes", "isotopes", "SPI", " spi ", "0"):
            self.assertEqual(lg.find_team(name).index, 0, name)
        self.assertEqual(lg.find_team("Stars").index, 30)   # city == name: the full name is the name
        self.assertIsNone(lg.find_team("Gotham"))

    def test_rename_and_later_file_sees_new_name(self):
        lg = self.league()
        lg.apply_doc(doc({"team": "SPI", "rename": {"city": "Gotham", "name": "Knights", "short": "GTH"}}))
        team = lg.teams[0]
        self.assertEqual((team.city, team.name, team.short, team.full), ("Gotham", "Knights", "GTH", "Gotham Knights"))
        self.assertEqual(lg.find_team("Gotham Knights").index, 0)
        self.assertEqual(lg.apply_doc(doc({"team": "Isotopes", "players": []}), "x.json"), [])
        self.assertEqual(lg.notes, ['x.json: the game has no team called "Isotopes", so that team was skipped.'])
        out = le90.Database(lg.write_into(rosters.ROSTERS, self.rdata))
        self.assertEqual(out.text(out.tables["D_TEAM_PROF"][0], "SHORT_NAME"), "GTH")


class Players(Fixture):
    def test_match_by_id_then_name(self):
        lg = self.league()
        lg.apply_doc(doc({"team": "SPI", "players": [
            {"id": 3008, "first": "George", "last": "Ruth"},            # by id: renamed
            {"first": "lou", "last": "GEHRIG", "number": 4}]}))          # by name, any case
        ruth, gehrig = lg.players[32], lg.players[33]
        self.assertEqual((ruth.first, ruth.last, ruth.team), ("George", "Ruth", 0))
        self.assertEqual((gehrig.first, gehrig.team, gehrig.bits("jersey")), ("lou", 0, 4))   # the file's spelling

    def test_new_player_takes_built_face_spare(self):
        lg = self.league()
        lg.apply_doc(doc({"team": "SPI", "players": [{"first": "Earle", "last": "Combs", "pos": "CF"}]}))
        new = self.find(lg, "Earle", "Combs")
        self.assertTrue(new.built_face)
        self.assertEqual(new.i, 35)            # "Spare Hitter": the built-face free agent, not the scanned one
        self.assertEqual((new.team, new.pos), (0, 7))
        self.assertIn(("Earle", "Combs"), self.on_team(lg, 0))

    def test_spare_order_free_agents_then_low_minors(self):
        lg = self.league()
        names = [{"first": f"New{k}", "last": f"Guy{k}", "pos": "SS"} for k in range(5)]
        lg.apply_doc(doc({"team": "SHE", "players": names}))
        used = [self.find(lg, f"New{k}", f"Guy{k}").i for k in range(5)]
        # hitters first in spare order: the free agent, then the highest team index down (68), then 66; with no
        # hitter left, the pitchers in the same order; never team 40 (Triple-A) nor a scanned head
        self.assertEqual(used, [35, 37, 38, 36, 39])

    def test_pitcher_prefers_pitcher_spare(self):
        lg = self.league()
        lg.apply_doc(doc({"team": "SHE", "players": [{"last": "Moore", "pos": "RP"}]}))
        self.assertEqual(self.find(lg, "Spare", "Moore").i, 36)     # first name kept: only "last" given

    def test_replace_sends_unlisted_to_free_agency(self):
        lg = self.league()
        hitters = [{"first": f"HA{k}", "last": f"BatA{k}"} for k in range(10)]
        report = lg.apply_doc(doc({"team": "SPI", "replace": True, "players": [
            {"first": "PA0", "last": "ArmA0"}, {"first": "Babe", "last": "Ruth"}] + hitters}))
        on = {(p.first, p.last) for p in lg.players if p.team == 0}
        self.assertEqual(on, {("PA0", "ArmA0"), ("Babe", "Ruth")} | {(f"HA{k}", f"BatA{k}") for k in range(10)})
        self.assertEqual([lg.players[k].team for k in range(1, 6)], [255] * 5)
        self.assertEqual(report[0], {"team": "Springfield Isotopes", "players": 12, "new": 0, "released": 5})

    def test_pitchers_fill_rotation_then_closer_then_bullpen(self):
        lg = self.league()
        arms = [{"first": f"Arm{k}", "last": f"New{k}", "pos": "SP" if k < 5 else "RP"} for k in range(7)]
        self.players += [player(f"Arm{k}", f"New{k}", 255, 0, head=1) for k in range(7)]
        self.rdata, self.pdata = league_bytes(self.players)
        lg = self.league()
        lg.apply_doc(doc({"team": "SHE", "replace": True, "players": arms + [
            {"first": f"HB{k}", "last": f"BatB{k}"} for k in range(10)]}))
        names = [lg.players[n - 1].first for n in self.slots(lg, 1)[:7]]
        self.assertEqual(names, [f"Arm{k}" for k in range(7)])   # 0-4 rotation, 5 closer, 6 on the bullpen

    def test_caps_30_pitchers_65_hitters(self):
        self.players += [player(f"Extra{k}", f"Arm{k}", 255, 0, head=1) for k in range(25)]
        self.rdata, self.pdata = league_bytes(self.players)
        lg = self.league()
        arms = [{"first": f"Extra{k}", "last": f"Arm{k}"} for k in range(25)]
        lg.apply_doc(doc({"team": "SPI", "players": arms}), "x.json")   # 6 + 25 pitchers: the last one stays out
        self.assertEqual(sum(1 for p in lg.players if p.team == 0 and p.pitcher), 30)
        self.assertTrue(all(self.slots(lg, 0)[:30]))
        self.assertEqual(self.find(lg, "Extra23", "Arm23").team, 0)
        self.assertEqual(self.find(lg, "Extra24", "Arm24").team, 255)
        self.assertNotIn(self.find(lg, "Extra24", "Arm24").i + 1, self.slots(lg, 0))
        self.assertEqual(lg.notes, ["x.json: the Springfield Isotopes already have 30 pitchers, so Extra24 Arm24 "
                                    "stayed where he was."])

    def test_lineup_holes_filled(self):
        lg = self.league()
        # the catcher (slot 30) and the spare bat (slot 39) leave, Gehrig joins: the catcher's spot has nobody
        lg.apply_doc(doc({"team": "SPI", "replace": True, "players": [
            {"first": "PA0", "last": "ArmA0"}, {"first": "Lou", "last": "Gehrig"}]
            + [{"first": f"HA{k}", "last": f"BatA{k}"} for k in range(1, 9)]}))
        ros = lg.roster_of(0)
        self.assertFalse(ros.holes())
        (dh_roster, dh_order), (np_roster, np_order) = ros.lineups[0], ros.lineups[1]
        playing = {pos: lg.players[ros.slots[dh_roster[pos]] - 1] for pos in range(1, 10)}
        self.assertEqual(len({p.i for p in playing.values()}), 9)
        self.assertEqual(playing[5].last, "BatA4")              # the only shortstop plays short
        self.assertEqual(sorted(dh_order), list(range(1, 10)))
        bats = [playing[pos].rating("CONTACT_LEFT") for pos in dh_order]
        self.assertEqual(bats, sorted(bats, reverse=True))     # best hitter first
        self.assertEqual(np_roster[9], 255)
        self.assertEqual((np_order[-1], sorted(np_order[:8])), (0, list(range(1, 9))))   # the pitcher bats ninth
        self.assertEqual(ros.lineups[2][0], bytearray([255] * 10))   # an unused lineup stays unused

    def test_like_copies_look(self):
        lg = self.league()
        lg.apply_doc(doc({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1", "like": "Lou Gehrig"}]}))
        db = lg.pdb
        app = db.tables["D_PLAYER_APP"]
        self.assertEqual(db.record_bytes(app[7]), db.record_bytes(app[33]))
        look = db.record_bytes(app[7])
        lg.apply_doc(doc({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1", "like": "Nobody Atall",
                                                      "number": 8}]}), "x.json")
        self.assertEqual(db.record_bytes(app[7]), look)
        self.assertEqual(lg.players[7].bits("jersey"), 8)          # the rest of the entry still counts
        self.assertEqual(lg.notes, ['x.json: the game has no player called "Nobody Atall" for HA1 BatA1 to look '
                                    'like, so his look was left as it was.'])

    def test_gear_and_bits(self):
        lg = self.league()
        lg.apply_doc(doc({"team": "SPI", "players": [
            {"first": "HA1", "last": "BatA1", "number": 42, "bats": "S", "throws": "L", "height": "6'5",
             "overall": 110, "ratings": {"Contact vs R": 125, "power_left": 3, "speed": 0},
             "gear": {"bat": 1200, "Cleats": 9, "leg_guards": 2}}]}))
        p = lg.players[7]
        self.assertEqual([p.bits(k) for k in ("jersey", "jersey2", "bats", "throws", "height")], [42, 42, 2, 1, 77])
        self.assertEqual([p.rating(f) for f in ("RANK", "CONTACT_RIGHT", "POWER_LEFT", "SPEED")], [110, 125, 3, 0])
        self.assertEqual([p.gear(f) for f in ("BAT", "SHOES", "CATCHER_SHN_GRD")], [1200, 9, 2])
        self.assertEqual(p.team, 0)                           # throws bit and team byte share SIGNED_PACK

    def test_height_forms(self):
        for text, inches in ((74, 74), ("74", 74), ("6'2", 74), ("6-2", 74), ("6 ft 2", 74), ('6\'2"', 74), ("6", 72)):
            self.assertEqual(rosters.height(text), inches, text)

    def test_adjustments_give_notes(self):
        """A value the game can't use is cut, clamped or skipped, and a note says so; the file still runs."""
        spare = 35   # "Spare Hitter": the first built-face spare who is not a pitcher
        T = 'x.json: in team "SPI", '
        cases = [
            ({"teams": "x"}, lambda lg, out: self.assertEqual(out, []),
             ['x.json: this is not a roster file the manager can use (it needs a "teams" list), so it was skipped.']),
            (doc({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1", "number": 5}]}, format="other"),
             lambda lg, out: self.assertEqual(lg.players[7].bits("jersey"), 5), []),
            (doc({"players": []}, {"team": "SPI", "players": [{"first": "HA1", "last": "BatA1", "number": 6}]}),
             lambda lg, out: self.assertEqual((len(out), lg.players[7].bits("jersey")), (1, 6)),
             ["x.json: team entry 1 does not say which team it is for, so it was skipped."]),
            (doc({"team": "SPI", "players": [{"first": "A" * 16, "last": "B"}]}),
             lambda lg, out: self.assertEqual((lg.players[spare].first, lg.players[spare].last), ("A" * 15, "B")),
             [T + "A" * 16 + " B's first name was cut to 15 letters."]),
            (doc({"team": "SPI", "players": [{"last": "Ruth", "number": 100}]}),
             lambda lg, out: self.assertEqual((lg.players[spare].last, lg.players[spare].bits("jersey")),
                                              ("Ruth", 99)),
             [T + "Ruth's number 100 was set to 99 (numbers go from 0 to 99)."]),
            (doc({"team": "SPI", "players": [{"last": "Ruth", "ratings": {"power_vs_r": 126}}]}),
             lambda lg, out: self.assertEqual(lg.players[spare].rating("POWER_RIGHT"), 125),
             [T + "Ruth's power_vs_r 126 was set to 125 (ratings go from 0 to 125)."]),
            (doc({"team": "SPI", "players": [{"last": "Ruth", "overall": -1}]}),
             lambda lg, out: self.assertEqual(lg.players[spare].rating("RANK"), 0),
             [T + "Ruth's overall -1 was set to 0 (it goes from 0 to 255)."]),
            (doc({"team": "SPI", "players": [{"last": "Ruth", "overall": 200}]}),
             lambda lg, out: self.assertEqual(lg.players[spare].rating("RANK"), 200), []),
            (doc({"team": "SPI", "players": [{"last": "Ruth", "overall": 300}]}),
             lambda lg, out: self.assertEqual(lg.players[spare].rating("RANK"), 255),
             [T + "Ruth's overall 300 was set to 255 (it goes from 0 to 255)."]),
            (doc({"team": "SPI", "players": [{"last": "Ruth", "number": 12, "ratings": {"luck": 5, "speed": 70}}]}),
             lambda lg, out: self.assertEqual((lg.players[spare].bits("jersey"), lg.players[spare].rating("SPEED")),
                                              (12, 70)),
             [T + 'Ruth has a rating called "luck", which the game does not have, so it was left out.']),
            (doc({"team": "SPI", "players": [{"last": "Ruth", "gear": {"cape": 5, "glove": 9}}]}),
             lambda lg, out: self.assertEqual(lg.players[spare].gear("GLOVE"), 9),
             [T + 'Ruth has a gear slot called "cape", which the game does not have, so it was left out.']),
            (doc({"team": "SPI", "players": [{"last": "Ruth", "gear": {"glove": 256}}]}),
             lambda lg, out: self.assertEqual(lg.players[spare].gear("GLOVE"), 255),
             [T + "Ruth's glove 256 was set to 255 (item numbers in that slot go from 0 to 255)."]),
            (doc({"team": "SPI", "players": [{"last": "Ruth", "pos": "QB"}]}),
             lambda lg, out: self.assertEqual((lg.players[spare].last, out[0]["new"]), ("Hitter", 0)),
             [T + "Ruth's position QB is not one the game has, so he was skipped."]),
            (doc({"team": "SPI", "players": [{"last": "Ruth", "height": "tall"}]}),
             lambda lg, out: self.assertEqual(lg.players[spare].last, "Hitter"),
             [T + "Ruth's height tall can't be read, so he was skipped."]),
            (doc({"team": "SPI", "players": [{"last": "Ruth", "height": 100}]}),
             lambda lg, out: self.assertEqual(lg.players[spare].bits("height"), 90),
             [T + "Ruth's height of 100 inches was set to 90 (heights go from 60 to 90 inches)."]),
            (doc({"team": "SPI", "players": [{"last": "Ruth", "bats": "X"}]}),
             lambda lg, out: self.assertEqual(lg.players[spare].last, "Hitter"),
             [T + "Ruth bats X, which is not R, L or S, so he was skipped."]),
            (doc({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1", "throws": "S"}]}),
             lambda lg, out: self.assertEqual(lg.players[7].bits("throws"), 0), []),
            (doc({"team": "SPI", "rename": {"city": "C" * 20}}),
             lambda lg, out: self.assertEqual(lg.teams[0].city, "C" * 19),
             ['x.json: the new city name of team "SPI" was cut to 19 letters.']),
            (doc({"team": "SPI", "players": [{"first": "Zed"}]}),
             lambda lg, out: self.assertEqual(out[0]["new"], 0),
             [T + "Zed is a new player without a last name, so he was skipped."]),
            (doc({"team": "SPI", "players": [{"last": "Ruth一"}]}),
             lambda lg, out: self.assertEqual(lg.players[spare].last, "Ruth?"),
             [T + "Ruth一's last name had letters the game can't show, which became \"?\"."]),
        ]
        for recipe, check, notes in cases:
            with self.subTest(notes=notes or recipe):
                lg = self.league()
                out = lg.apply_doc(recipe, "x.json")
                check(lg, out)
                self.assertEqual(lg.notes, notes)

    def test_more_adjustments(self):
        T = 'x.json: in team "SPI", '
        cases = [
            # an id that is not a number: matched by name instead
            (doc({"team": "SPI", "players": [{"id": "abc", "first": "HA1", "last": "BatA1", "number": 3}]}),
             lambda lg, out: self.assertEqual(lg.players[7].bits("jersey"), 3),
             [T + "HA1 BatA1's id abc is not a whole number, so he was matched by name."]),
            # a whole number written as text or as 3.0 is fine
            (doc({"team": "SPI", "players": [{"id": " 1007 ", "number": 3.0}]}),
             lambda lg, out: self.assertEqual(lg.players[7].bits("jersey"), 3), []),
            (doc({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1", "number": "abc"}]}),
             lambda lg, out: self.assertEqual(lg.players[7].bits("jersey"), 7),
             [T + "HA1 BatA1's number abc is not a whole number, so he was skipped."]),
            (doc({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1", "like": 5, "number": 4}]}),
             lambda lg, out: self.assertEqual(lg.players[7].bits("jersey"), 4),
             [T + "HA1 BatA1's look-alike 5 is not a name, so his look was left as it was."]),
            (doc({"team": "SPI", "replace": True, "players": {"first": "HA1"}}),
             lambda lg, out: self.assertEqual((out, lg.players[1].team), ([], 0)),
             ['x.json: the players of team "SPI" are not given as a list, so that team entry was skipped.']),
            (doc({"team": "SPI", "rename": {"city": "  ", "name": 5, "short": "GTH"}}),
             lambda lg, out: self.assertEqual((lg.teams[0].city, lg.teams[0].name, lg.teams[0].short),
                                              ("Springfield", "Isotopes", "GTH")),
             ['x.json: the new city name of team "SPI" is empty, so it was left as it was.',
              'x.json: the new team name of team "SPI" is not text, so it was left as it was.']),
            (doc({"team": "SPI", "rename": ["Gotham"]}),
             lambda lg, out: self.assertEqual(lg.teams[0].city, "Springfield"),
             ['x.json: the rename of team "SPI" is not in the form the manager reads, so the team kept its names.']),
            (doc({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1", "gear": {"bat": 1200, "glove": 300},
                                              "ratings": [1, 2]}]}),
             lambda lg, out: self.assertEqual((lg.players[7].gear("BAT"), lg.players[7].gear("GLOVE")), (1200, 255)),
             [T + "HA1 BatA1's ratings are not in the form the manager reads, so they were left as they were.",
              T + "HA1 BatA1's glove 300 was set to 255 (item numbers in that slot go from 0 to 255)."]),
            (doc({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1", "gear": {"bat": 70000}}]}),
             lambda lg, out: self.assertEqual(lg.players[7].gear("BAT"), 65535),
             [T + "HA1 BatA1's bat 70000 was set to 65535 (item numbers in that slot go from 0 to 65535)."]),
            (doc({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1", "ratings": {"speed": "fast"}}]}),
             lambda lg, out: self.assertEqual(lg.players[7].rating("SPEED"), 0),
             [T + "HA1 BatA1's speed fast is not a whole number, so it was left out."]),
            (doc({"team": "SPI", "players": ["HA1", {"first": 5, "last": "BatA1"}]}),
             lambda lg, out: self.assertEqual(out[0]["players"], 2),
             ['x.json: player entry 1 of team "SPI" is not in the form the manager reads, so it was skipped.',
              'x.json: player entry 2 of team "SPI" has a first name that is not text, so it was skipped.']),
            (doc("SPI"),
             lambda lg, out: self.assertEqual(out, []),
             ["x.json: team entry 1 is not in the form the manager reads, so it was skipped."]),
            (doc({"team": True}),
             lambda lg, out: self.assertEqual(out, []),
             ["x.json: team entry 1 does not say which team it is for, so it was skipped."]),
        ]
        for recipe, check, notes in cases:
            with self.subTest(notes=notes or recipe):
                lg = self.league()
                out = lg.apply_doc(recipe, "x.json")
                check(lg, out)
                self.assertEqual(lg.notes, notes)

    def test_check_doc_gives_the_same_notes_without_the_game(self):
        recipe = doc({"team": "SPI", "players": [{"last": "Ruth", "number": 100, "gear": {"bat": 70000}}]},
                     {"team": "Gotham", "rename": {"short": "GOTHAM"}})
        self.assertEqual(rosters.check_doc(recipe, "x.json"), [
            "x.json: in team \"SPI\", Ruth's number 100 was set to 99 (numbers go from 0 to 99).",
            "x.json: in team \"SPI\", Ruth's bat 70000 was set to 65535 (item numbers in that slot go from 0 to "
            "65535).",
            'x.json: the new short name of team "Gotham" was cut to 4 letters.'])
        self.assertEqual(rosters.check_doc(doc({"team": "SPI"})), [])
        self.assertEqual(rosters.check_doc([]), ['This is not a roster file the manager can use (it needs a "teams" '
                                                 'list), so it was skipped.'])

    def test_skipped_entry_does_not_protect_from_replace(self):
        lg = self.league()
        hitters = [{"first": f"HA{k}", "last": f"BatA{k}"} for k in range(10)]
        lg.apply_doc(doc({"team": "SPI", "replace": True, "players": [
            {"first": "PA0", "last": "ArmA0"}, {"first": "PA1", "last": "ArmA1", "bats": "X"}] + hitters}), "x.json")
        self.assertEqual(lg.players[1].team, 255)           # PA1's entry was skipped, so he was released
        self.assertEqual(lg.players[0].team, 0)
        self.assertEqual(len(lg.notes), 1)

    def test_no_spare_left(self):
        lg = self.league()
        names = [{"first": f"New{k}", "last": f"Guy{k}"} for k in range(6)]
        out = lg.apply_doc(doc({"team": "SHE", "players": names}), "x.json")
        self.assertEqual(out[0]["new"], 5)
        self.assertEqual(sorted(self.find(lg, f"New{k}", f"Guy{k}").i for k in range(5)), [35, 36, 37, 38, 39])
        self.assertFalse(any((p.first, p.last) == ("New5", "Guy5") for p in lg.players))
        self.assertEqual(lg.notes, ['x.json: in team "SHE", no spare player was left to turn into New5 Guy5, so he '
                                    'was skipped.'])

    def test_lineup_that_cannot_be_filled_carries_on(self):
        lg = self.league()
        out = lg.apply_doc(doc({"team": "SPI", "replace": True, "players": [{"first": "HA1", "last": "BatA1"}]}),
                           "x.json")
        self.assertEqual(out, [{"team": "Springfield Isotopes", "players": 1, "new": 0, "released": 15}])
        ros = lg.roster_of(0)
        self.assertTrue(ros.holes())
        self.assertEqual(ros.slots[31], 8)                  # HA1 kept his slot
        spots, _order = ros.lineups[0]
        self.assertEqual(spots[0], 255)                     # what leaving left: the pitcher's spot is empty
        self.assertEqual(lg.notes, ["x.json: the Springfield Isotopes could not get a full lineup (it needs a "
                                    "starting pitcher and a hitter for every position), so their lineups were "
                                    "left as they were."])

    def test_format_may_be_missing(self):
        lg = self.league()
        lg.apply_doc({"teams": [{"team": "SPI", "players": [{"first": "HA1", "last": "BatA1", "number": 1}]}]})
        self.assertEqual(lg.players[7].bits("jersey"), 1)


class Writing(Fixture):
    def test_write_into_touches_only_changed_fields(self):
        lg = self.league()
        lg.apply_doc(doc({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1", "number": 42}]}))
        out = lg.write_into(rosters.PLAYERS, self.pdata)
        db = le90.Database(self.pdata)
        a, b = db.span(db.tables["PLR_PROFS"][7], "UNSIGNED_PACK")
        self.assertNotEqual(out[a:b], self.pdata[a:b])
        self.assertEqual(out[:a] + out[b:], self.pdata[:a] + self.pdata[b:])
        self.assertEqual(lg.write_into(rosters.ROSTERS, self.rdata), self.rdata)   # no team changed

    def test_write_into_copy_by_id(self):
        """A copy whose players sit in another order: each change goes to the player with the same id."""
        lg = self.league()
        lg.apply_doc(doc({"team": "SPI", "players": [{"first": "Lou", "last": "Gehrig", "number": 4}]}))
        moved = self.players[:]
        moved.insert(0, moved.pop(33))       # Gehrig first in the copy
        _r, copy = league_bytes(moved)
        out = le90.Database(lg.write_into(rosters.PLAYERS + "_LIVE", copy))
        first = out.tables["PLR_PROFS"][0]
        self.assertEqual(out.text(first, "LAST_NAME"), "Gehrig")
        self.assertEqual((out.int(first, "UNSIGNED_PACK") >> 128) & 0x7F, 4)
        self.assertEqual(out.get(first, "SIGNED_PACK")[0], 0)

    def test_summary_and_team_keys(self):
        recipe = doc({"team": "SPI", "replace": True, "rename": {"name": "Knights"}, "players": [{"last": "A"}] * 3},
                     {"team": "Springfield Knights", "players": []}, {"team": "Gotham"})
        self.assertEqual(rosters.summary(recipe), [{"team": "SPI", "players": 3, "replace": True},
                                                   {"team": "Springfield Knights", "players": 0, "replace": False},
                                                   {"team": "Gotham", "players": 0, "replace": False}])
        self.assertEqual(rosters.team_keys(self.rdata, [recipe]), [["#0", "#0", "gotham"]])
        self.assertEqual(rosters.team_keys(None, [recipe]), [["spi", "springfield knights", "gotham"]])
        self.assertEqual(rosters.summary({"teams": 5}), [])


class Copies(Fixture):
    def test_write_into_unreadable_copy_comes_back_unchanged(self):
        lg = self.league()
        lg.apply_doc(doc({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1", "number": 42}]}))
        broken = self.pdata[:-5]
        self.assertEqual(lg.write_into(rosters.PLAYERS + "_INJ", broken), broken)
        self.assertEqual(len(lg.notes), 1)
        self.assertIn("PLAYERS.BIN_INJ can't be read", lg.notes[0])
        self.assertIn("were not copied into it", lg.notes[0])

    def test_write_into_copy_lacking_a_field(self):
        """A copy whose ratings table has no SPEED: everything else is copied, one note for the copy."""
        lg = self.league()
        lg.apply_doc(doc({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1", "number": 42,
                                                      "ratings": {"speed": 90, "contact_left": 11},
                                                      "gear": {"glove": 3}}]}))
        _r, copy = league_bytes(self.players, att=[f for f in ATT if f[0] != "SPEED"])
        out = le90.Database(lg.write_into("FRONTEND/STATS/PLAYERS_LIVE.BIN", copy))
        self.assertEqual((out.int(out.tables["PLR_PROFS"][7], "UNSIGNED_PACK") >> 128) & 0x7F, 42)
        self.assertEqual(out.int(out.tables["PLR_ATT"][7], "CONTACT_LEFT"), 11)
        self.assertEqual(out.int(out.tables["D_PLAYER_ACC"][7], "GLOVE"), 3)
        self.assertEqual(lg.notes, ["PLAYERS_LIVE.BIN lacks some fields the roster changes use, so those changes "
                                    "were not copied into it."])

    def test_write_into_team_move_keeps_the_copys_other_bits(self):
        """Only the team byte of SIGNED_PACK moved: a copy's throws bit stays its own."""
        lg = self.league()
        lg.apply_doc(doc({"team": "SPI", "players": [{"first": "Lou", "last": "Gehrig"}]}))
        changed = [dict(p) for p in self.players]
        changed[33]["throws"] = 1
        _r, copy = league_bytes(changed)
        out = le90.Database(lg.write_into(rosters.PLAYERS + "_LIVE", copy))
        signed = out.int(out.tables["PLR_PROFS"][33], "SIGNED_PACK")
        self.assertEqual((signed & 0xFF, (signed >> 30) & 1), (0, 1))


class SideTables(Fixture):
    def test_ratings_that_do_not_line_up_are_skipped_once(self):
        self.rdata, self.pdata = league_bytes(self.players, trim={"PLR_ATT": 10})
        lg = self.league()
        lg.apply_doc(doc({"team": "SPI", "players": [
            {"first": "HA1", "last": "BatA1", "number": 9, "overall": 80, "ratings": {"speed": 3}},
            {"first": "HA2", "last": "BatA2", "ratings": {"speed": 4}}]}), "x.json")
        self.assertEqual(lg.players[7].bits("jersey"), 9)
        self.assertEqual(lg.players[7].rating("SPEED"), 0)
        self.assertEqual(lg.notes, ["x.json: PLAYERS.BIN's ratings do not line up with its players, so ratings were "
                                    "left as they were."])

    def test_looks_that_do_not_line_up_give_no_spares(self):
        self.rdata, self.pdata = league_bytes(self.players, trim={"D_PLAYER_APP": 3})
        lg = self.league()
        out = lg.apply_doc(doc({"team": "SPI", "players": [{"first": "Earle", "last": "Combs"},
                                                            {"first": "HA1", "last": "BatA1", "like": "Lou Gehrig"}]}),
                           "x.json")
        self.assertEqual(out[0]["new"], 0)
        self.assertEqual(lg.notes, [
            "x.json: PLAYERS.BIN's looks do not line up with its players, so looks were left as they were.",
            'x.json: in team "SPI", no spare player was left to turn into Earle Combs, so he was skipped.'])

    def test_a_rating_the_game_lacks(self):
        self.rdata, self.pdata = league_bytes(self.players, att=[f for f in ATT if f[0] != "SPEED"])
        lg = self.league()
        lg.apply_doc(doc({"team": "SPI", "players": [
            {"first": "HA1", "last": "BatA1", "ratings": {"speed": 3, "contact_left": 9}},
            {"first": "HA2", "last": "BatA2", "ratings": {"speed": 4}}]}), "x.json")
        self.assertEqual(lg.players[7].rating("CONTACT_LEFT"), 9)
        self.assertEqual(lg.notes, ["x.json: the game's ratings have no Speed, so Speed values were left out."])


class BaseFiles(Fixture):
    """Only base files the manager can't read stop it; each refusal is one sentence and comes back quickly."""

    def refused(self, rdata, pdata) -> str:
        return str(within(10, lambda: rosters.League(rdata, pdata), le90.Le90Error))

    def test_not_a_database(self):
        self.assertEqual(self.refused(self.rdata, b"MZ" + bytes(100)),
                         "PLAYERS.BIN: the file does not start the way a stats database does")
        self.assertIn("ROSTERS.BIN: ", self.refused(b"", self.pdata))

    def test_mismatched_base_files(self):
        """ROSTERS.BIN from a league with more players than PLAYERS.BIN holds."""
        _r, fewer = league_bytes(self.players[:20])
        self.assertEqual(self.refused(self.rdata, fewer),
                         "a roster in ROSTERS.BIN names a player PLAYERS.BIN does not have")

    def test_slot_past_the_players_and_bad_lineup(self):
        db = le90.Database(self.rdata)
        helper = db.tables["D_ROSTER_HLPR"][0]
        a, _b = db.span(helper, "PLAYER_NUMS")
        data = bytearray(self.rdata)
        data[a:a + 4] = (10 ** 6).to_bytes(4, "little")
        self.assertIn("names a player PLAYERS.BIN does not have", self.refused(bytes(data), self.pdata))
        lineup = helper.children["D_LINEUP"].records[0]
        a, _b = db.span(lineup, "ROSTER")
        data = bytearray(self.rdata)
        data[a + 3] = 120
        self.assertEqual(self.refused(bytes(data), self.pdata),
                         "a lineup in ROSTERS.BIN points at a roster slot that does not exist")
        unused = helper.children["D_LINEUP"].records[4]
        a, _b = db.span(unused, "BATTING_ORDER")
        data = bytearray(self.rdata)
        data[a] = 200                                        # an unused lineup may hold anything
        rosters.League(bytes(data), self.pdata)

    def test_missing_table_and_field(self):
        no_helpers = self.rdata.replace(b"D_ROSTER_HLPR", b"D_ROSTER_HLPQ")
        self.assertEqual(self.refused(no_helpers, self.pdata), "ROSTERS.BIN has no D_ROSTER_HLPR table")
        no_names = self.pdata.replace(b"LAST_NAME\0", b"LAST_NAMX\0")
        self.assertEqual(self.refused(self.rdata, no_names),
                         "the PLR_PROFS table of PLAYERS.BIN has no LAST_NAME field")

    def test_hostile_counts_refuse_quickly(self):
        data = bytearray(self.pdata)
        at = data.index(b"PLR_ATT\0", data.index(b"[DATA]"))
        data[at + 16:at + 20] = (0xFFFFFFFF).to_bytes(4, "little")
        self.assertIn("claims more records than the file holds", self.refused(self.rdata, bytes(data)))


if __name__ == "__main__":
    unittest.main()
