"""app/rostereditor.py: the ROSTERS screen's league (the game as the switched-on mods make it) and its edits, saved
as a roster file in a roster mod. A made-up league in a fake game folder (tests/le90_fixtures.py); no game data."""
import json
import random
import unittest
from unittest import mock

from app import layer, le90, mods, rostereditor as ed, rosters
from tests.fixtures import PackFixture
from tests.le90_fixtures import APP_SIZES, league_bytes
from tests.test_rosters import base_players

RUTH = {"first": "Babe", "last": "Ruth"}   # "match": who an entry is about (ours)


def recipe(*teams, **extra):
    return json.dumps({"format": rosters.FORMAT, "teams": list(teams), **extra}).encode("utf-8")


class Fixture(PackFixture):
    def setUp(self):
        super().setUp()
        self.players = base_players()
        self.rdata, self.pdata = league_bytes(self.players, app=APP_SIZES)
        lines = []
        for rel in rosters.ROSTER_FILES:
            data = self.rdata if "ROSTERS" in rel else self.pdata
            (self.romfs / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.romfs / rel).write_bytes(data)
            lines.append(f"{len(data)}\t999\t/{rel}")
        stats = self.romfs / "FRONTEND" / "STATS"
        (stats / "FIRSTNAMESWHITE.TXT").write_bytes(b"Abe\t1\t1\r\nZed\t2\t1\r\n")
        (stats / "LASTNAMESWHITE.TXT").write_bytes(b"Quill\t1\t1\r\nRook\t2\t1\r\n")
        for kind, rel in ed.BUILDER_FILES.items():
            body = b"Aces\t2001\r\nBats\t2002\r\n" if kind == "names" else b"Akron\t1001\r\nAlaska\t1002\r\n"
            (self.romfs / rel).write_bytes(body)
            lines.append(f"{len(body)}\t999\t/{rel}")
        with self.tsv.open("ab") as f:
            f.write(("\r\n".join(lines) + "\r\n").encode())

    def roster_mod(self, folder, files):
        return self.pack(folder, files, sub="rosters")

    def chosen(self, *ids):
        by_id = {m.id: m for m in self.all_mods()}
        return [by_id[i] for i in ids]

    def view(self, *ids):
        return ed.build_view(self.settings, self.chosen(*ids))

    def mine(self):
        """My Rosters, made."""
        ed.my_rosters(self.settings)
        return self.mod(ed.MY_ROSTERS)

    def target(self):
        return ed.target_of(self.settings, self.all_mods(), ed.MY_ROSTERS)

    def edit(self, op, *args, ids=(), **kw):
        """One edit through the same steps the API takes: read the files, change them, save; the new view."""
        t = self.target()
        chosen = self.chosen(*ids) + [t.mod]
        view = ed.build_view(self.settings, chosen)
        edits = ed.load_edits(t.mod.folder) if t.exists else ed.empty_edits()
        op(edits, view, *args, **kw)
        return ed.save(self.settings, chosen, t, edits, view)

    def written(self, name=ed.EDITS):
        path = ed.edits_path(self.settings.mods / ed.MY_ROSTERS, name)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def manager(self):
        return self.written(ed.MANAGER_ONLY)

    def description(self):
        return json.loads((self.settings.mods / ed.MY_ROSTERS / "mod.json").read_text(encoding="utf-8"))["description"]

    def find(self, view, first, last):
        return next(p for p in view.league.players if (p.first, p.last) == (first, last))


class Levels(Fixture):
    def test_levels(self):
        self.assertEqual([ed.level_of(t) for t in (0, 29, 30, 35, 64, 65, 95, 124, 125, 153, 255)],
                         ["mlb", "mlb", "classic", "aaa", "aaa", "aa", "higha", "higha", "other", "other", "free"])


class Viewing(Fixture):
    def test_view_without_roster_mods_is_the_original(self):
        view = self.view()
        self.assertEqual(view.league.teams[0].full, "Springfield Isotopes")
        self.assertEqual((view.team_from, view.player_from, view.notes, view.whole_from), ({}, {}, [], []))

    def test_view_matches_play(self):
        self.roster_mod("A", {"a.json": recipe({"team": "SPI", "rename": {"name": "Knights"},
                                                "players": [{"first": "Babe", "last": "Ruth", "number": 3}]})})
        self.roster_mod("B", {"b.json": recipe({"team": "Knights", "players": [{"first": "Lou", "last": "Gehrig"}]})})
        chosen = self.chosen("A", "B")
        view = ed.build_view(self.settings, chosen)
        plan, sources, names, _notes = layer._roster_plan(self.settings, chosen)
        built, _ = layer.build_rosters(plan, sources, names)
        for k, rel in zip(layer.ROSTER_BASES, (rosters.ROSTERS, rosters.PLAYERS)):
            base = self.rdata if "ROSTERS" in rel else self.pdata
            self.assertEqual(view.league.write_into(rel, base), built[k])

    def test_view_origins(self):
        self.roster_mod("A", {"a.json": recipe({"team": "SPI", "rename": {"name": "Knights"}})})
        self.roster_mod("B", {"b.json": recipe({"team": "SHE", "players": [{"first": "Babe", "last": "Ruth"}]})})
        view = self.view("A", "B")
        ruth = self.find(view, "Babe", "Ruth")
        self.assertEqual(view.team_from[0], ["A"])
        self.assertEqual(view.team_from[1], ["B"])
        self.assertEqual(view.player_from[ruth.i], ["B"])
        self.assertEqual(ed.team_detail(view, 1)["from"], ["B"])
        self.assertIn("Babe", [r["first"] for r in ed.team_detail(view, 1)["pitchers"]])

    def test_two_roster_mods_view_in_order(self):
        self.roster_mod("A", {"a.json": recipe({"team": "SPI", "rename": {"city": "Alpha"}})})
        self.roster_mod("B", {"b.json": recipe({"team": "SPI", "rename": {"city": "Beta"}})})
        self.assertEqual(self.view("A", "B").league.teams[0].city, "Beta")
        self.assertEqual(self.view("B", "A").league.teams[0].city, "Alpha")
        self.assertEqual(self.view("B", "A").team_from[0], ["B", "A"])

    def test_whole_file_mods_named(self):
        rdata, _ = league_bytes(self.players[:5], app=APP_SIZES)
        self.pack("W", {rosters.ROSTERS: rdata})
        self.assertEqual(self.view("W").whole_from, ["W"])

    def test_search_teams_and_players(self):
        view = self.view()
        found = ed.search(view, "babe")
        self.assertEqual([p["last"] for p in found["players"]], ["Ruth"])
        self.assertEqual([t["t"] for t in ed.search(view, "isotopes")["teams"]], [0])
        self.assertEqual(ed.search(view, "  "), {"teams": [], "players": []})

    def test_rows_and_detail(self):
        view = self.view()
        rows = ed.team_rows(view)
        self.assertEqual((rows[0]["full"], rows[0]["players"], rows[0]["level"]), ("Springfield Isotopes", 16, "mlb"))
        d = ed.team_detail(view, 0)
        self.assertEqual([r["role"] for r in d["pitchers"]], ["SP"] * 5 + ["CP"])
        p = ed.player_detail(view, 32)
        self.assertEqual((p["first"], p["team_name"], p["own_id"], p["ratings"]["contact_vs_l"]),
                         ("Babe", "Free agent", True, 60))
        self.assertIn("bat", p["gear"])
        self.assertIn("Ruth", [r["last"] for r in ed.free_agents(view)])
        with self.assertRaises(ed.EditError):
            ed.team_detail(view, 999)


class Edits(Fixture):
    def test_edit_player_entry_shape(self):
        view = self.edit(ed.edit_player, 0, {"number": 42, "overall": 99, "ratings": {"speed": 77, "contact_vs_l": 60},
                                             "first": "PA0", "gear": {"bat": 22}})
        pid = view.league.players[0].id
        self.assertEqual(self.written(), {"format": rosters.FORMAT, "teams": [
            {"team": "0", "players": [{"id": pid, "match": {"first": "PA0", "last": "ArmA0"}, "number": 42, "overall": 99, "ratings": {"speed": 77},
                                       "gear": {"bat": 22}}]}]})
        p = view.league.players[0]
        self.assertEqual((p.bits("jersey"), p.rating("RANK"), p.rating("SPEED"), p.gear("BAT")), (42, 99, 77, 22))
        self.assertEqual(view.player_from[0], [ed.MY_ROSTERS])
        # a later edit keeps what the entry has, even a value set back to what it was before
        self.edit(ed.edit_player, 0, {"number": 42, "overall": 50})
        self.assertEqual(self.written()["teams"][0]["players"][0]["overall"], 50)

    def test_edit_writes_only_the_edits_file(self):
        before = self.snapshot()
        self.edit(ed.edit_team, 0, {"city": "Gotham"})
        self.assertEqual(self.snapshot(), before)                       # the game is untouched
        folder = self.mod(ed.MY_ROSTERS).folder
        self.assertEqual(sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()),
                         ["mod.json", "rosters/" + ed.EDITS])

    def test_refused_edit_changes_nothing(self):
        self.edit(ed.edit_team, 0, {"city": "Gotham"})
        before = self.written()
        for args in ((ed.edit_team, 0, {"city": "x" * 40}), (ed.edit_player, 0, {"number": 100}),
                     (ed.edit_player, 0, {"pos": "SS"}), (ed.edit_player, 0, {"ratings": {"magic": 3}}),
                     (ed.move_player, 33, 999)):
            with self.assertRaises(ed.EditError):
                self.edit(*args)
            self.assertEqual(self.written(), before)

    def test_rename_team_by_index(self):
        self.roster_mod("A", {"a.json": recipe({"team": "SPI", "rename": {"city": "Alpha", "name": "Ants"}})})
        view = self.edit(ed.edit_team, 0, {"city": "Gotham", "name": "Ants", "short": "GTH"}, ids=("A",))
        self.assertEqual(self.written()["teams"], [{"team": "0", "rename": {"city": "Gotham", "short": "GTH"}}])
        self.assertEqual(view.league.teams[0].full, "Gotham Ants")
        self.assertEqual(view.team_from[0], ["A", ed.MY_ROSTERS])

    def test_college_keeps_short_name(self):
        view, edits = self.view(), ed.empty_edits()
        with mock.patch.object(ed, "COLLEGES", range(60, 70)):
            with self.assertRaises(ed.EditError):
                ed.edit_team(edits, view, 65, {"short": "NEW"})
            ed.edit_team(edits, view, 65, {"short": "C65", "city": "Old Main"})
        self.assertEqual(edits.doc["teams"], [{"team": "65", "rename": {"city": "Old Main"}}])

    def test_move_between_clubs(self):
        view = self.edit(ed.move_player, 32, 1)
        ruth = view.league.players[32]
        self.assertEqual(ruth.team, 1)
        self.assertEqual(self.written()["teams"], [{"team": "1", "players": [{"id": 3008, "match": RUTH}]}])
        # his other changes move with him
        self.edit(ed.edit_player, 32, {"number": 3})
        view = self.edit(ed.move_player, 32, 0)
        self.assertEqual(self.written()["teams"], [{"team": "0", "players": [{"id": 3008, "match": RUTH, "number": 3}]}])
        self.assertEqual(view.league.players[32].team, 0)

    def test_move_to_free_agency_uses_our_key(self):
        view = self.edit(ed.move_player, 2, ed.FREE)
        self.assertEqual(view.league.players[2].team, rosters.FREE_AGENT)
        self.assertIsNone(self.written())                       # nothing for the other manager's file
        self.assertEqual(self.manager(), {"format": rosters.FORMAT, "teams": [],
                                          "free_agents": [{"id": view.league.players[2].id, "match": {"first": "PA2", "last": "ArmA2"}}]})
        self.assertFalse(view.league.roster_of(0).holes())
        self.assertIn(ed.MANAGER_ONLY_TEXT, self.description())
        self.edit(ed.forget_player, 2)                          # nothing manager-only left: file and sentence go
        self.assertIsNone(self.manager())
        self.assertEqual(self.description(), ed.MY_ROSTERS_TEXT)

    def test_manager_only_file_runs_after_the_edits_file(self):
        self.assertLess(ed.EDITS, ed.MANAGER_ONLY)

    def test_free_agent_value_edits_go_to_the_manager_only_file(self):
        view = self.edit(ed.edit_player, 32, {"number": 3})
        self.assertIsNone(self.written())
        self.assertEqual(self.manager()["free_agents"], [{"id": 3008, "match": RUTH, "number": 3}])
        self.assertEqual(view.league.players[32].bits("jersey"), 3)
        self.assertEqual(rosters.check_doc(self.manager(), "x.json"), [])

    def test_auto_lineup_is_a_list_in_the_manager_only_file(self):
        self.edit(ed.edit_team, 0, {"city": "Gotham"})
        self.edit(ed.auto_lineup, 0)
        self.assertEqual(self.written()["teams"], [{"team": "0", "rename": {"city": "Gotham"}}])
        self.assertEqual(self.manager(), {"format": rosters.FORMAT, "teams": [], "auto_lineup": ["0"]})

    def test_move_to_full_team_refused(self):
        view, edits = self.view(), ed.empty_edits()
        view.league.roster_of(1).slots[:30] = [1] * 30            # as if every pitcher's place were taken
        with self.assertRaises(ed.EditError) as ctx:
            ed.move_player(edits, view, 0, 1)
        self.assertEqual(str(ctx.exception), "The Shelbyville Shelbyvillians already have 30 pitchers.")

    def test_mtsm_keys_only_for_plain_edits(self):
        self.edit(ed.edit_player, 25, {"bats": "S", "throws": "L", "height": 75, "pos": "SS"})
        self.edit(ed.edit_team, 1, {"name": "Shellies"})
        doc = self.written()
        self.assertEqual(set(doc), {"format", "teams"})                  # nothing of ours for these
        self.assertIsNone(self.manager())
        self.assertEqual(rosters.check_doc(doc, "x.json"), [])
        entry = doc["teams"][0]["players"][0]
        self.assertEqual({k: entry[k] for k in ("bats", "throws", "height", "pos")},
                         {"bats": "S", "throws": "L", "height": 75, "pos": "SS"})

    def test_duplicate_id_matched_by_name(self):
        self.players[33]["pid"] = ed.NO_OWN_ID
        self.players[34]["pid"] = ed.NO_OWN_ID
        self.rdata, self.pdata = league_bytes(self.players, app=APP_SIZES)
        for rel in rosters.ROSTER_FILES:
            (self.romfs / rel).write_bytes(self.rdata if "ROSTERS" in rel else self.pdata)
        view = self.edit(ed.edit_player, 33, {"number": 4})
        self.assertEqual(self.manager()["free_agents"], [{"first": "Lou", "last": "Gehrig", "match": {"first": "Lou", "last": "Gehrig"}, "number": 4}])
        self.assertEqual(view.league.players[33].bits("jersey"), 4)
        with self.assertRaises(ed.EditError) as ctx:
            self.edit(ed.edit_player, 33, {"first": "Henry"})
        self.assertEqual(str(ctx.exception), "This player has no id of his own, so his name can't be changed here.")

    def test_random_player_is_new_spare(self):
        view = self.edit(lambda doc, v: ed.add_random(doc, v, self.settings, 0, False, random.Random(3)))
        entry = self.written()["teams"][0]["players"][0]
        self.assertTrue(entry["new"])
        p = self.find(view, entry["first"], entry["last"])
        self.assertTrue(p.built_face)
        self.assertEqual(p.team, 0)
        self.assertIn(entry["first"], ("Abe", "Zed"))
        # a made-up player may be renamed (he stays new); a name someone has is refused
        view = self.edit(ed.edit_player, p.i, {"first": "Newman"})
        self.assertEqual(view.league.players[p.i].first, "Newman")
        with self.assertRaises(ed.EditError):
            self.edit(ed.edit_player, p.i, {"first": "Babe", "last": "Ruth"})

    def test_forget_puts_back(self):
        self.edit(ed.edit_player, 0, {"number": 42})
        self.edit(ed.auto_lineup, 0)
        self.edit(ed.forget_player, 0)
        self.assertIsNone(self.written())
        self.assertEqual(self.manager()["auto_lineup"], ["0"])
        view = self.edit(ed.forget_team, 0)
        self.assertIsNone(self.manager())                                       # nothing left: no file
        self.assertEqual(view.league.players[0].bits("jersey"), 7)
        with self.assertRaises(ed.EditError):
            self.edit(ed.forget_player, 0)

    def test_arcade_saved(self):
        view = self.edit(ed.arcade, {"teams": "mlb", "ratings": {"hitting": 110}, "bat": 22, "head": 200,
                                     "body": {"arms": 180}})
        self.assertIsNone(self.manager())
        self.assertEqual(self.written(ed.ARCADE)["arcade"], {"teams": "mlb", "ratings": {"hitting": 110}, "bat": 22,
                                                    "head": 200, "body": {"arms": 180}})
        self.assertEqual(view.league.players[0].gear("BAT"), 22)
        with self.assertRaises(ed.EditError):
            self.edit(ed.arcade, {"bat": 5})
        self.edit(ed.arcade, None)
        self.assertIsNone(self.written(ed.ARCADE))

    def test_a_players_own_edit_wins_over_arcade(self):
        self.edit(ed.arcade, {"bat": 22})
        self.edit(ed.edit_player, 6, {"gear": {"bat": 5}})
        view = self.edit(ed.arcade, {"bat": 22, "head": 200})
        self.assertEqual(view.league.players[6].gear("BAT"), 5)
        self.assertEqual(view.league.players[7].gear("BAT"), 22)
        self.assertLess(ed.ARCADE, ed.EDITS)

    def test_arcade_in_the_old_manager_only_file_moves_to_its_own(self):
        folder = self.mine().folder
        ed.write_json(ed.edits_path(folder, ed.MANAGER_ONLY),
                      {"format": rosters.FORMAT, "teams": [], "arcade": {"teams": "all", "bat": 22}})
        self.edit(ed.edit_player, 6, {"gear": {"bat": 5}})
        self.assertIsNone(self.manager())
        self.assertEqual(self.written(ed.ARCADE)["arcade"], {"teams": "all", "bat": 22})

    def test_unreadable_edits_file_refuses(self):
        mod = self.mine()
        ed.edits_path(mod.folder).write_text("{nope", encoding="utf-8")
        with self.assertRaises(ed.EditError):
            ed.load_edits(mod.folder)


class Files(Fixture):
    def test_export_import_round_trip(self):
        self.edit(ed.edit_player, 0, {"number": 42})
        view = self.view(ed.MY_ROSTERS)
        out = ed.export_doc(view, [0])
        team = out["teams"][0]
        self.assertEqual((team["team"], team["replace"], len(team["players"])), ("Springfield Isotopes", True, 16))
        self.assertEqual(team["players"][0]["pos"], "SP")
        self.assertEqual(team["players"][0]["number"], 42)
        self.assertEqual(rosters.check_doc(out, "x.json"), [])
        # imported into the mod: its own file, and the edits to that team make way for it
        out["teams"][0]["players"][0]["number"] = 11
        mod = self.mod(ed.MY_ROSTERS)
        chosen = self.chosen(ed.MY_ROSTERS)
        name, notes, after = ed.import_file(self.settings, chosen, self.target(), "Isotopes 1999.json", out)
        self.assertEqual(name, "Isotopes 1999.json")
        self.assertTrue((mod.folder / "rosters" / name).is_file())
        self.assertEqual(after.league.players[0].bits("jersey"), 11)
        self.assertEqual(notes, ["Your earlier changes to 1 of these teams were replaced by this file."])
        self.assertFalse(ed.edits_path(mod.folder).exists())
        again, _notes, _view = ed.import_file(self.settings, chosen, self.target(), "Isotopes 1999.json", out)
        self.assertEqual(again, "Isotopes 1999 (2).json")

    def test_import_drops_edits_to_a_team_it_brings_even_renamed(self):
        self.edit(ed.edit_team, 0, {"city": "Gotham", "name": "Knights"})
        chosen = self.chosen(ed.MY_ROSTERS)
        doc = {"format": rosters.FORMAT, "teams": [{"team": "Springfield Isotopes", "players": []}]}
        _name, notes, after = ed.import_file(self.settings, chosen, self.target(), "x.json", doc)
        self.assertIsNone(self.written())
        self.assertEqual(after.league.teams[0].full, "Springfield Isotopes")
        self.assertEqual(notes, ["Your earlier changes to 1 of these teams were replaced by this file."])

    def test_import_names_are_safe(self):
        self.assertEqual(ed.safe_stem("CON.json"), "roster CON")
        self.assertEqual(ed.safe_stem("nul"), "roster nul")
        self.assertEqual(ed.safe_stem("a<b>:c.json"), "abc")
        self.assertEqual(len(ed.safe_stem("x" * 300 + ".json")), ed.STEM_MAX)
        self.assertEqual(ed.safe_stem(" . .json"), "roster")

    def test_import_refuses_what_is_not_a_roster_file(self):
        t = self.target()
        for doc in ([], {"teams": 3}, {"format": "other", "teams": []}):
            with self.assertRaises(ed.EditError):
                ed.import_file(self.settings, [t.mod], t, "x.json", doc)
        self.assertFalse((self.settings.mods / ed.MY_ROSTERS).exists())

    def test_sample_doc_is_valid(self):
        self.assertEqual(rosters.check_doc(ed.sample_doc(), "x.json"), [])


class BuilderNames(Fixture):
    def test_builder_names_read_and_saved(self):
        names = ed.builder_names(self.settings, [])
        self.assertEqual(names["names"], {"rows": [["Aces", "2001"], ["Bats", "2002"]], "from": None})
        t = self.target()
        ed.save_builder_names(self.settings, [t.mod], t, "names", ["Aces", "Bees", ""])   # a last empty line
        path = self.settings.mods / ed.MY_ROSTERS / "romfs" / ed.BUILDER_FILES["names"]
        self.assertEqual(path.read_bytes(), b"Aces\t2001\r\nBees\t2002\r\n")
        mod = self.mod(ed.MY_ROSTERS)
        self.assertEqual(ed.builder_names(self.settings, [mod])["names"]["from"], ed.MY_ROSTERS)
        ed.save_builder_names(self.settings, [mod], self.target(), "names", ["Aces", "Bats", "Cats"])   # a row more
        self.assertEqual(path.read_bytes(), b"Aces\t2001\r\nBats\t2002\r\nCats\t2003\r\n")
        ed.save_builder_names(self.settings, [mod], self.target(), "names", ["Aces"])                   # a row less
        self.assertEqual(path.read_bytes(), b"Aces\t2001\r\n")
        ed.save_builder_names(self.settings, [mod], self.target(), "names", ["Aces", "Bats"])   # the game's own
        self.assertFalse(path.exists())
        self.assertEqual([p.name for p in path.parent.iterdir()], [])           # no temporary file left

    def test_builder_names_refusals(self):
        t = self.target()
        for kind, texts in (("names", [""]), ("names", ["Aces", "", "Bats"]), ("names", ["Aces", "x" * 21]),
                            ("names", ["Aces", "Bé"]), ("teams", ["a", "b"]), ("names", "Aces")):
            with self.assertRaises(ed.EditError):
                ed.save_builder_names(self.settings, [t.mod], t, kind, texts)
        self.assertFalse((self.settings.mods / ed.MY_ROSTERS).exists())     # a refusal makes no mod


class Refusals(Fixture):
    def test_refused_edits_make_no_mod_and_leave_the_library(self):
        library_file = self.settings.state / "library.json"
        for args in ((ed.edit_team, 0, {"city": ""}), (ed.edit_player, 0, {"number": -1}),
                     (ed.move_player, 0, 999), (ed.forget_player, 0), (ed.forget_team, 0),
                     (ed.arcade, {"bat": 1})):
            with self.assertRaises(ed.EditError):
                self.edit(*args)
        self.assertFalse((self.settings.mods / ed.MY_ROSTERS).exists())
        self.assertFalse(library_file.exists())

    def test_first_save_makes_my_rosters_last_in_the_library(self):
        self.roster_mod("Zeta", {"a.json": recipe()})
        self.edit(ed.edit_team, 0, {"city": "Gotham"})
        from app import library
        self.assertEqual([m.id for m in library.ordered(self.all_mods(), self.settings)][-1], ed.MY_ROSTERS)


class GearNames(Fixture):
    def test_gear_names_from_the_equipment_list(self):
        eq = {"eqlist": [{"type": 0, "style": 22, "name": "Generic Metal"}, {"type": 3, "style": 1, "name": "HoH"},
                         {"type": 99, "style": 1, "name": "x"}, {"type": 0, "style": 0, "name": "Basic"}]}
        path = self.romfs / ed.EQUIPMENT
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(eq), encoding="utf-8")
        names = ed.gear_names(self.settings, [])
        self.assertEqual(names["bat"], [[0, "Basic"], [22, "Generic Metal"]])
        self.assertEqual(names["glove"], [[1, "HoH"]])
        path.write_text("nope", encoding="utf-8")
        self.assertEqual(ed.gear_names(self.settings, []), {})


if __name__ == "__main__":
    unittest.main()
