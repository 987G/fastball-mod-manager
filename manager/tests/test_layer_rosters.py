"""Roster files in the game-file layer: a mod's rosters/*.json run on the game's six roster databases at Play, in
library order and then file-name order, on top of whole files and the byte merge; switching the mod off puts the
originals back; every check is made before anything in the game changes. What a roster file asks for that the game
can't take is cut, clamped or skipped with a note in the Play log and in SHOW CHANGES; only base roster files that
can't be read stop Play.

The roster databases are a made-up league (tests/le90_fixtures.py); no game data.
"""
import json
from pathlib import Path

from app import launcher, layer, le90, mods, rosters, server
from tests.fixtures import PackFixture
from tests.le90_fixtures import league_bytes
from tests.test_rosters import base_players

import unittest


def recipe(*teams):
    return json.dumps({"format": rosters.FORMAT, "teams": list(teams)}).encode("utf-8")


def number(data: bytes, index: int) -> int:
    db = le90.Database(data)
    return (db.int(db.tables["PLR_PROFS"][index], "UNSIGNED_PACK") >> 128) & 0x7F


def short_name(data: bytes, team: int) -> str:
    db = le90.Database(data)
    return db.text(db.tables["D_TEAM_PROF"][team], "SHORT_NAME")


class RosterLayer(PackFixture):
    def setUp(self):
        super().setUp()
        self.players = base_players()
        self.rdata, self.pdata = league_bytes(self.players)
        self.originals = {}
        lines = []
        for rel in rosters.ROSTER_FILES:
            data = self.rdata if "ROSTERS" in rel else self.pdata
            (self.romfs / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.romfs / rel).write_bytes(data)
            self.originals[rel] = data
            lines.append(f"{len(data)}\t999\t/{rel}")
        with self.tsv.open("ab") as f:
            f.write(("\r\n".join(lines) + "\r\n").encode())

    def roster_mod(self, folder, files, manifest=None):
        """A mod whose rosters/ folder holds {file name: bytes}."""
        return self.pack(folder, files, manifest, sub="rosters")

    def wanted(self, *ids):
        by_id = {m.id: m for m in self.all_mods()}
        return [by_id[i] for i in ids]

    def backups(self) -> Path:
        return self.game / "mod-backups" / "_layer"

    def run_sync(self, *ids) -> list[str]:
        lines = []
        layer.sync(self.settings, self.wanted(*ids), lines.append)
        return lines

    def held(self, rel):
        return (self.romfs / rel).read_bytes()

    def refuses(self, ids, text):
        before = self.snapshot()
        self.assertEqual(launcher.files_block(set(ids), self.all_mods(), self.settings), text)
        with self.assertRaises(layer.LayerError) as ctx:
            self.run_sync(*ids)
        self.assertEqual(str(ctx.exception), text)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.backups().exists())

    # tests ---------------------------------------------------------------------------------------------------------
    def test_roster_parts_one_per_file_on_six_targets(self):
        self.roster_mod("a", {"b.json": recipe(), "A.json": recipe(), "notes.txt": b"x"})
        parts = layer.roster_parts(self.mod("a"))
        self.assertEqual([(rel, p.kind, p.detail) for rel, p in parts][:6],
                         [(rel, "roster", "A.json") for rel in rosters.ROSTER_FILES])
        self.assertEqual(len(parts), 12)
        plan = layer.targets(self.wanted("a"))
        self.assertEqual(sorted(plan), sorted(rosters.ROSTER_FILES))

    def test_roster_mod_on_off(self):
        self.roster_mod("a", {"one.json": recipe({"team": "SPI", "rename": {"short": "GTH"},
                                                  "players": [{"first": "HA1", "last": "BatA1", "number": 42}]})})
        self.run_sync("a")
        for rel in rosters.ROSTER_FILES:
            data = self.held(rel)
            if "ROSTERS" in rel:
                self.assertEqual(short_name(data, 0), "GTH", rel)
            else:
                self.assertEqual(number(data, 7), 42, rel)
            self.assertEqual((self.backups() / "romfs" / rel).read_bytes(), self.originals[rel])
        self.assertEqual(layer.mod_state(self.settings, self.mod("a"), self.wanted("a")), "on")
        self.assertFalse(layer.needs_sync(self.settings, self.wanted("a")))

        self.run_sync()
        for rel in rosters.ROSTER_FILES:
            self.assertEqual(self.held(rel), self.originals[rel])
        self.assertFalse(self.backups().exists())

    def test_only_touched_fields_change(self):
        self.roster_mod("a", {"one.json": recipe({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1",
                                                                                "number": 42}]})})
        self.run_sync("a")
        db = le90.Database(self.pdata)
        a, b = db.span(db.tables["PLR_PROFS"][7], "UNSIGNED_PACK")
        for rel in rosters.ROSTER_FILES:
            data, old = self.held(rel), self.originals[rel]
            if "ROSTERS" in rel:
                self.assertEqual(data, old)
            else:
                self.assertEqual(data[:a] + data[b:], old[:a] + old[b:])

    def test_two_roster_mods_combine_in_order(self):
        self.roster_mod("a", {"x.json": recipe({"team": "SPI", "rename": {"short": "AAA"}, "players": [
            {"first": "HA1", "last": "BatA1", "number": 10}]})})
        self.roster_mod("b", {"x.json": recipe({"team": "Isotopes", "players": [
            {"first": "HA1", "last": "BatA1", "number": 20}, {"first": "HA2", "last": "BatA2", "number": 30}]})})
        self.run_sync("a", "b")
        live = self.held("FRONTEND/STATS/PLAYERS_LIVE.BIN")
        self.assertEqual((number(live, 7), number(live, 8)), (20, 30))
        self.assertEqual(short_name(self.held("FRONTEND/STATS/ROSTERS_INJ.BIN"), 0), "AAA")
        self.run_sync("b", "a")
        self.assertEqual(number(self.held(rosters.PLAYERS), 7), 10)

    def test_file_name_order_inside_mod(self):
        self.roster_mod("a", {"2.json": recipe({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1",
                                                                              "number": 2}]}),
                              "10.json": recipe({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1",
                                                                               "number": 10}]})})
        self.run_sync("a")
        self.assertEqual(number(self.held(rosters.PLAYERS), 7), 2)   # "10.json" sorts before "2.json"

    def test_whole_file_then_recipe_on_top(self):
        renamed = [dict(p) for p in self.players]
        renamed[7]["first"] = "Whole"
        _r, whole = league_bytes(renamed)
        self.roster_mod("r", {"x.json": recipe({"team": "SPI", "players": [{"id": 1007, "number": 33}]})})
        self.pack("w", {rosters.PLAYERS: whole})            # later in the library, still under the recipe
        self.run_sync("r", "w")
        db = le90.Database(self.held(rosters.PLAYERS))
        self.assertEqual(db.text(db.tables["PLR_PROFS"][7], "FIRST_NAME"), "Whole")
        self.assertEqual(number(self.held(rosters.PLAYERS), 7), 33)
        live = le90.Database(self.held("FRONTEND/STATS/PLAYERS_LIVE.BIN"))
        self.assertEqual(live.text(live.tables["PLR_PROFS"][7], "FIRST_NAME"), "HA1")
        self.assertEqual(number(self.held("FRONTEND/STATS/PLAYERS_LIVE.BIN"), 7), 33)
        self.assertEqual(layer.wins(layer.targets(self.wanted("r", "w"))), {})

    def test_wins_per_team(self):
        self.roster_mod("a", {"x.json": recipe({"team": "SPI"}, {"team": "SHE"})})
        self.roster_mod("b", {"x.json": recipe({"team": "Isotopes"}), "y.json": recipe({"team": "Springfield Isotopes"})})
        plan = layer.targets(self.wanted("a", "b"))
        self.assertEqual(layer.wins(plan, self.rdata), {"b": {"a": 1}})
        self.assertEqual(layer.wins(plan), {})              # without the game's teams: names as written
        self.assertEqual(layer.wins(layer.targets(self.wanted("b", "a")), self.rdata), {"a": {"b": 1}})

    def test_unknown_team_is_skipped_with_a_note(self):
        self.roster_mod("a", {"bad.json": recipe({"team": "Gotham"})}, {"name": "Kits"})
        self.assertIsNone(launcher.files_block({"a"}, self.all_mods(), self.settings))
        note = 'Kits: bad.json: the game has no team called "Gotham", so that team was skipped.'
        self.assertEqual(layer.check_roster_plan(self.settings, self.wanted("a")), [note])
        lines = self.run_sync("a")
        self.assertEqual([line for line in lines if "Gotham" in line], [note])
        for rel in rosters.ROSTER_FILES:
            self.assertEqual(self.held(rel), self.originals[rel], rel)

    def test_unreadable_json_is_skipped_with_a_note(self):
        self.roster_mod("a", {"bad.json": b'{"teams": [}', "ok.json": recipe({"team": "SPI", "players": [
            {"first": "HA1", "last": "BatA1", "number": 42}]})}, {"name": "Kits"})
        self.assertIsNone(launcher.files_block({"a"}, self.all_mods(), self.settings))
        lines = self.run_sync("a")
        self.assertIn("Kits: bad.json is not readable JSON (line 1, column 12), so it was skipped.", lines)
        self.assertEqual(number(self.held(rosters.PLAYERS), 7), 42)       # the other file still ran

    def test_second_mod_note_names_it(self):
        self.roster_mod("a", {"ok.json": recipe({"team": "SPI"})}, {"name": "Good"})
        self.roster_mod("b", {"x.json": recipe({"team": "SPI", "players": [{"last": "X" * 16}]})}, {"name": "Long"})
        self.assertIsNone(launcher.files_block({"a", "b"}, self.all_mods(), self.settings))
        lines = self.run_sync("a", "b")
        self.assertIn('Long: x.json: in team "SPI", ' + "X" * 16 + "'s last name was cut to 15 letters.", lines)
        for rel in ("FRONTEND/STATS/PLAYERS.BIN", "FRONTEND/STATS/PLAYERS_INJ.BIN"):
            db = le90.Database(self.held(rel))
            self.assertEqual(db.text(db.tables["PLR_PROFS"][35], "LAST_NAME"), "X" * 15, rel)   # a spare took it

    def test_unreadable_base_file_refuses(self):
        (self.romfs / rosters.PLAYERS).write_bytes(b"MZ" + bytes(200))
        self.roster_mod("a", {"x.json": recipe({"team": "SPI"})}, {"name": "Kits"})
        self.refuses({"a"}, "Kits can't go on: the game's roster files can't be read (PLAYERS.BIN: the file does "
                            "not start the way a stats database does).")

    def test_missing_copy_is_left_out_with_a_note(self):
        inj = "FRONTEND/STATS/PLAYERS_INJ.BIN"
        (self.romfs / inj).unlink()
        self.roster_mod("a", {"x.json": recipe({"team": "SPI", "rename": {"short": "GTH"}, "players": [
            {"first": "HA1", "last": "BatA1", "number": 42}]})}, {"name": "Kits"})
        self.assertEqual(layer.missing_files(self.settings, self.mod("a")), [])
        self.assertIsNone(launcher.files_block({"a"}, self.all_mods(), self.settings))
        note = f"Kits: the game has no {inj}, so the roster changes were not copied into it."
        self.assertEqual(layer.check_roster_plan(self.settings, self.wanted("a")), [note])
        lines = self.run_sync("a")
        self.assertIn(note, lines)
        self.assertFalse((self.romfs / inj).exists())
        for rel in rosters.ROSTER_FILES:
            if rel == inj:
                continue
            if "ROSTERS" in rel:
                self.assertEqual(short_name(self.held(rel), 0), "GTH", rel)
            else:
                self.assertEqual(number(self.held(rel), 7), 42, rel)
        self.assertFalse(layer.needs_sync(self.settings, self.wanted("a")))
        self.assertEqual(layer.mod_state(self.settings, self.mod("a"), self.wanted("a")), "on")

    def test_changed_recipe_rebuilds(self):
        folder = self.roster_mod("a", {"x.json": recipe({"team": "SPI", "players": [{"first": "HA1", "last": "BatA1",
                                                                                       "number": 5}]})})
        self.run_sync("a")
        (folder / "rosters" / "x.json").write_bytes(recipe({"team": "SPI", "players": [
            {"first": "HA1", "last": "BatA1", "number": 6}]}))
        self.assertTrue(layer.needs_sync(self.settings, self.wanted("a")))
        self.assertEqual(layer.mod_state(self.settings, self.mod("a"), self.wanted("a")), "older")
        self.run_sync("a")
        self.assertEqual(number(self.held(rosters.PLAYERS), 7), 6)

    def test_rosters_no_longer_blocked(self):
        self.roster_mod("a", {"x.json": recipe()})
        self.assertIsNone(mods.blocked_reason(self.mod("a")))
        self.assertIsNone(launcher.files_block({"a"}, self.all_mods(), self.settings))

    def test_changes_list_roster_files(self):
        self.roster_mod("a", {"x.json": recipe({"team": "SPI", "replace": True, "players": [{"last": "A"}] * 2})},
                        {"name": "First"})
        self.roster_mod("b", {"y.json": recipe({"team": "Isotopes", "players": [{"last": "B"}]}, {"team": "SHE"})},
                        {"name": "Second"})
        web = Path(self._tmp.name) / "web"
        web.mkdir()
        app = server.App(self.settings, self.settings.state / "settings.json", web=web)
        app.select({"id": "a", "on": True})
        app.select({"id": "b", "on": True})
        changes = app.mod_changes({"id": ["b"]})
        self.assertEqual(changes["files"], [{
            "path": "rosters/y.json", "kind": "roster", "merged": False, "wins_over": ["First"], "loses_to": [],
            "teams": [{"team": "Isotopes", "players": 1, "replace": False},
                      {"team": "SHE", "players": 0, "replace": False}],
            # the first mod left the Isotopes two players, so no lineup can be made after this file either
            "notes": ["y.json: the Springfield Isotopes could not get a full lineup (it needs a starting pitcher "
                      "and a hitter for every position), so their lineups were left as they were."]}])
        self.assertEqual(changes["lines"][0]["text"], "Rosters (y.json): 2 teams")
        older = app.mod_changes({"id": ["a"]})
        self.assertEqual(older["files"][0]["loses_to"], ["Second"])
        self.assertEqual(older["files"][0]["teams"], [{"team": "SPI", "players": 2, "replace": True}])

    def app(self):
        web = Path(self._tmp.name) / "web"
        web.mkdir(exist_ok=True)
        return server.App(self.settings, self.settings.state / "settings.json", web=web)

    def test_changes_show_notes(self):
        self.roster_mod("a", {"x.json": recipe({"team": "SPI", "players": [{"last": "Ruth", "number": 100}]},
                                               {"team": "Gotham"}),
                              "y.json": b"not json"}, {"name": "First"})
        app = self.app()
        app.select({"id": "a", "on": True})
        files = {f["path"]: f for f in app.mod_changes({"id": ["a"]})["files"]}
        self.assertEqual(files["rosters/x.json"]["notes"], [
            'x.json: in team "SPI", Ruth\'s number 100 was set to 99 (numbers go from 0 to 99).',
            'x.json: the game has no team called "Gotham", so that team was skipped.'])
        self.assertEqual(files["rosters/y.json"]["teams"], [])
        self.assertEqual(files["rosters/y.json"]["notes"],
                         ["y.json is not readable JSON (line 1, column 1), so it was skipped."])

    def test_changes_show_file_notes_without_the_game(self):
        """The game's PLAYERS.BIN can't be read: SHOW CHANGES still lists the notes the file gets on its own."""
        (self.romfs / rosters.PLAYERS).write_bytes(b"broken")
        self.roster_mod("a", {"x.json": recipe({"team": "Gotham", "players": [{"last": "Ruth", "number": 100}]})},
                        {"name": "First"})
        app = self.app()
        app.select({"id": "a", "on": True})
        files = app.mod_changes({"id": ["a"]})["files"]
        self.assertEqual(files[0]["notes"], [
            'x.json: in team "Gotham", Ruth\'s number 100 was set to 99 (numbers go from 0 to 99).'])


if __name__ == "__main__":
    unittest.main()
