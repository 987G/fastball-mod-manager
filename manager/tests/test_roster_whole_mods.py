"""The ROSTERS editor over a mod that brings whole roster files (like a "real rosters" mod): the editor reads the
league as that mod leaves it, edits name each player by who he is (the "match" key, ours), and when that mod is
switched off later, edits for players only it has are skipped with one sentence instead of landing on whoever has
the same record or id in the game's own rosters. Made-up leagues (tests/le90_fixtures.py); no game data."""
import json

from app import layer, mods, rostereditor as ed, rosters
from tests.le90_fixtures import APP_SIZES, league_bytes, player
from tests.test_rostereditor import Fixture, recipe


def club_players(base, extra=0):
    """The base league with record 'HB3 BatB3' (team 1) turned into a draft pick (same record, same id, as a real rosters
    mod does it) and `extra` more players at the end (bigger files than the game's own)."""
    out = [dict(p) for p in base]
    k = next(n for n, p in enumerate(out) if (p["first"], p["last"]) == ("HB3", "BatB3"))
    out[k].update(first="Draft", last="Pick", rank=33)
    out += [player(f"Extra{n}", f"Prospect{n}", 1, 3, head=1, rank=15) for n in range(extra)]
    return out


class WholeMods(Fixture):
    def whole_mod(self, name, players):
        rdata, pdata = league_bytes(players, app=APP_SIZES)
        self.pack(name, {rel: (rdata if "ROSTERS" in rel else pdata) for rel in rosters.ROSTER_FILES})
        return rdata, pdata

    def edit_on(self, op, *args, ids=(), **kw):
        return self.edit(op, *args, ids=ids, **kw)

    def view_of(self, *ids):
        return ed.build_view(self.settings, self.chosen(*ids))

    def play_notes(self, *ids):
        return layer.check_roster_plan(self.settings, self.chosen(*ids))

    def built(self, *ids):
        plan, sources, names, _notes = layer._roster_plan(self.settings, self.chosen(*ids))
        return layer.build_rosters(plan, sources, names)

    def entry(self):
        doc = self.written()
        return [p for t in doc["teams"] for p in t.get("players", [])]


class EditorReadsTheMod(WholeMods):
    def test_view_is_the_mods_league(self):
        self.whole_mod("Club", club_players(self.players))
        view = self.view_of("Club")
        self.assertEqual(view.whole_from, ["Club"])
        self.find(view, "Draft", "Pick")
        self.assertEqual(ed.search(view, "hb3 batb3")["players"], [])

    def test_bigger_files_than_the_game(self):
        rdata, pdata = self.whole_mod("Club", club_players(self.players, extra=5))
        self.assertGreater(len(pdata), len(self.pdata))
        view = self.view_of("Club")
        p = self.find(view, "Extra4", "Prospect4")
        after = self.edit_on(ed.edit_player, p.i, {"overall": 88}, ids=("Club",))
        self.assertEqual(after.league.players[p.i].rating("RANK"), 88)
        self.assertEqual(self.play_notes("Club", ed.MY_ROSTERS), [])
        built, notes = self.built("Club", ed.MY_ROSTERS)
        self.assertEqual(notes, [])
        self.assertEqual(len(built[layer.ROSTER_BASES[1]]), len(pdata))   # the mod's files, changed in place
        league = rosters.League(built[layer.ROSTER_BASES[0]], built[layer.ROSTER_BASES[1]])
        self.assertEqual(league.players[p.i].rating("RANK"), 88)

    def test_two_whole_mods_merged_then_edits(self):
        self.whole_mod("Club", club_players(self.players))
        other = [dict(p) for p in self.players]
        k = next(n for n, p in enumerate(other) if (p["first"], p["last"]) == ("Triple", "A"))
        other[k].update(rank=77)
        self.whole_mod("Other", other)
        view = self.view_of("Club", "Other")
        self.find(view, "Draft", "Pick")                                  # both mods' changes are in
        self.assertEqual(self.find(view, "Triple", "A").rating("RANK"), 77)
        self.assertEqual(view.whole_from, ["Club", "Other"])


class EditsNameThePlayer(WholeMods):
    def test_entry_names_who_he_is(self):
        self.whole_mod("Club", club_players(self.players))
        p = self.find(self.view_of("Club"), "Draft", "Pick")
        self.edit_on(ed.edit_player, p.i, {"overall": 90, "first": "Drafty"}, ids=("Club",))
        self.assertEqual(self.entry(), [{"id": p.id, "match": {"first": "Draft", "last": "Pick", "from": "Club"},
                                         "first": "Drafty", "overall": 90}])

    def test_mod_off_later_skips_with_one_sentence(self):
        self.whole_mod("Club", club_players(self.players))
        pick = self.find(self.view_of("Club"), "Draft", "Pick")
        self.edit_on(ed.edit_player, pick.i, {"overall": 90, "first": "Drafty"}, ids=("Club",))
        ruth = self.find(self.view_of("Club"), "Babe", "Ruth")
        self.edit_on(ed.edit_player, ruth.i, {"overall": 70}, ids=("Club",))
        self.mod(ed.MY_ROSTERS)
        notes = self.play_notes(ed.MY_ROSTERS)
        self.assertEqual(len(notes), 1, notes)
        self.assertEqual(notes[0], "My Rosters: zz-my-edits.json: Draft Pick is not in the rosters now (he comes from "
                                   "Club, which may be switched off), so his changes were skipped.")
        view = self.view_of(ed.MY_ROSTERS)
        low = view.league.players[pick.i]
        self.assertEqual((low.first, low.last, low.rating("RANK")), ("HB3", "BatB3", 57))   # the game's own man
        self.assertEqual(self.find(view, "Babe", "Ruth").rating("RANK"), 70)               # the rest still goes in
        self.assertFalse([p for p in view.league.players if p.first == "Drafty"])          # no spare taken

    def test_only_skipped_edits_give_the_games_own_files(self):
        self.whole_mod("Club", club_players(self.players, extra=3))
        p = self.find(self.view_of("Club"), "Extra1", "Prospect1")
        self.edit_on(ed.edit_player, p.i, {"overall": 99}, ids=("Club",))
        built, notes = self.built(ed.MY_ROSTERS)
        self.assertEqual(len(notes), 1)
        self.assertEqual(built[layer.ROSTER_BASES[0]], self.rdata)
        self.assertEqual(built[layer.ROSTER_BASES[1]], self.pdata)

    def test_several_skipped_in_one_sentence(self):
        self.whole_mod("Club", club_players(self.players, extra=3))
        view = self.view_of("Club")
        for n in range(3):
            p = self.find(view, f"Extra{n}", f"Prospect{n}")
            view = self.edit_on(ed.edit_player, p.i, {"overall": 90 + n}, ids=("Club",))
        notes = self.play_notes(ed.MY_ROSTERS)
        self.assertEqual(len(notes), 1, notes)
        self.assertIn("3 players it changes are not in the rosters now", notes[0])

    def test_games_own_player_edited_without_the_mod_skipped_with_it(self):
        self.whole_mod("Club", club_players(self.players))
        low = self.find(self.view_of(), "HB3", "BatB3")
        self.edit_on(ed.edit_player, low.i, {"overall": 60})
        notes = self.play_notes("Club", ed.MY_ROSTERS)
        self.assertEqual(len(notes), 1, notes)
        pick = self.view_of("Club", ed.MY_ROSTERS).league.players[low.i]
        self.assertEqual((pick.first, pick.rating("RANK")), ("Draft", 33))

    def test_editing_the_games_man_does_not_take_the_draft_picks_entry(self):
        self.whole_mod("Club", club_players(self.players))
        pick = self.find(self.view_of("Club"), "Draft", "Pick")
        self.edit_on(ed.edit_player, pick.i, {"overall": 90}, ids=("Club",))
        self.edit_on(ed.edit_player, pick.i, {"overall": 61})          # Club off: record pick.i is HB3 BatB3
        entries = self.entry()
        self.assertEqual(len(entries), 2)
        self.assertEqual({e["match"]["last"]: e["overall"] for e in entries}, {"Pick": 90, "BatB3": 61})
        self.assertEqual(self.view_of("Club", ed.MY_ROSTERS).league.players[pick.i].rating("RANK"), 90)
        self.assertEqual(self.view_of(ed.MY_ROSTERS).league.players[pick.i].rating("RANK"), 61)

    def test_move_with_the_mod_off_skipped(self):
        self.whole_mod("Club", club_players(self.players))
        pick = self.find(self.view_of("Club"), "Draft", "Pick")
        self.edit_on(ed.move_player, pick.i, ed.FREE, ids=("Club",))
        self.assertEqual(self.manager()["free_agents"][0]["match"], {"first": "Draft", "last": "Pick", "from": "Club"})
        self.assertEqual(len(self.play_notes(ed.MY_ROSTERS)), 1)
        self.assertEqual(self.view_of(ed.MY_ROSTERS).league.players[pick.i].team, 1)

    def test_old_entry_gets_its_name_at_the_next_edit(self):
        self.whole_mod("Club", club_players(self.players))
        pick = self.find(self.view_of("Club"), "Draft", "Pick")
        folder = ed.my_rosters(self.settings)
        ed.write_json(ed.edits_path(folder, ed.EDITS), json.loads(recipe(
            {"team": "1", "players": [{"id": pick.id, "overall": 80}]})))
        self.edit_on(ed.edit_player, pick.i, {"overall": 81}, ids=("Club",))
        self.assertEqual(self.entry(), [{"id": pick.id, "overall": 81, "match": {"first": "Draft", "last": "Pick", "from": "Club"}}])

    def test_later_edit_while_the_mod_is_off_keeps_the_note_quiet(self):
        """A saved edit for a player the switched-off mod has is not a reason to refuse other edits."""
        self.whole_mod("Club", club_players(self.players))
        pick = self.find(self.view_of("Club"), "Draft", "Pick")
        self.edit_on(ed.edit_player, pick.i, {"overall": 90}, ids=("Club",))
        ruth = self.find(self.view_of(), "Babe", "Ruth")
        after = self.edit_on(ed.edit_player, ruth.i, {"overall": 71})
        self.assertEqual(self.find(after, "Babe", "Ruth").rating("RANK"), 71)

    def test_several_skipped_do_not_refuse_the_next_edit(self):
        self.whole_mod("Club", club_players(self.players, extra=2))
        view = self.view_of("Club")
        for n in range(2):
            p = self.find(view, f"Extra{n}", f"Prospect{n}")
            view = self.edit_on(ed.edit_player, p.i, {"overall": 90 + n}, ids=("Club",))
        ruth = self.find(self.view_of(), "Babe", "Ruth")
        after = self.edit_on(ed.edit_player, ruth.i, {"overall": 72})          # the club is off now
        self.assertEqual(self.find(after, "Babe", "Ruth").rating("RANK"), 72)

    def edit_before(self, later, op, *args, **kw):
        """One edit into My Rosters while `later` (a roster mod) comes after it in the library."""
        mine = self.mine()
        t = ed.target_of(self.settings, self.all_mods(), ed.MY_ROSTERS)
        chosen = [mine, self.mod(later)]
        view = ed.build_view(self.settings, chosen)
        edits = ed.load_edits(mine.folder)
        op(edits, view, *args, **kw)
        return ed.save(self.settings, chosen, t, edits, view)

    def test_a_later_mods_rename_does_not_change_who_the_edit_names(self):
        arm = self.find(self.view_of(), "PA0", "ArmA0")
        self.roster_mod("Renamer", {"r.json": recipe({"team": "0", "players": [{"id": arm.id, "first": "Ace", "last": "Zed"}]})})
        after = self.edit_before("Renamer", ed.edit_player, arm.i, {"overall": 77})
        self.assertEqual(self.entry(), [{"id": arm.id, "match": {"first": "PA0", "last": "ArmA0"}, "overall": 77}])
        p = after.league.players[arm.i]
        self.assertEqual((p.first, p.last, p.rating("RANK")), ("Ace", "Zed", 77))
        self.assertFalse([n for _m, _f, n in after.notes if rosters.MISSING_NOTE in n])
        after = self.edit_before("Renamer", ed.edit_player, arm.i, {"overall": 78})   # the same entry, not a second
        self.assertEqual(self.entry(), [{"id": arm.id, "match": {"first": "PA0", "last": "ArmA0"}, "overall": 78}])
        self.assertEqual(after.league.players[arm.i].rating("RANK"), 78)

class Engine(WholeMods):
    def league(self):
        return rosters.League(self.rdata, self.pdata)

    def test_match_by_id_and_name(self):
        lg = self.league()
        low = next(p for p in lg.players if p.last == "Low")
        lg.apply_doc({"format": rosters.FORMAT, "teams": [{"team": "68", "players": [
            {"id": low.id, "match": {"first": "Minor", "last": "Low"}, "overall": 44}]}]}, "a.json")
        self.assertEqual(lg.players[low.i].rating("RANK"), 44)
        self.assertFalse([n for n in lg.notes if rosters.MISSING_NOTE in n])

    def test_id_of_someone_else_never_falls_back_to_the_name(self):
        lg = self.league()
        low = next(p for p in lg.players if p.last == "Low")
        ruth = next(p for p in lg.players if p.last == "Ruth")
        lg.apply_doc({"format": rosters.FORMAT, "teams": [{"team": "68", "players": [
            {"id": low.id, "match": {"first": "Babe", "last": "Ruth"}, "overall": 45}]}]}, "a.json")
        self.assertEqual(lg.players[ruth.i].rating("RANK"), 99)
        self.assertEqual(lg.players[low.i].rating("RANK"), 20)
        self.assertEqual([n for n in lg.notes if rosters.MISSING_NOTE in n],
                         ["a.json: Babe Ruth is not in the rosters now (a roster mod was switched on or off since he "
                          "was changed), so his changes were skipped."])

    # The real rosters mod's draftees who share a name with someone else in the game's own rosters, each with the id
    # of a third man there (Clubhouse 2.1 against 1.0.20): id -> (the game's man with that id, the namesake's id).
    NAMESAKES = {22177: ("Luke", "Williams", "Ahbram", "Liendo", 17961),
                 21592: ("Kyle", "Jones", "Other", "Jonesman", 21647),
                 23297: ("Christian", "Encarnacion", "Third", "Manny", 21093),
                 19873: ("Tyler", "Davis", "Fourth", "Fellow", 24194)}

    def namesake_league(self, real_rosters: bool):
        """The game's own: the namesake under his own id and a third man under the draftee's id. The real rosters
        mod's: the draftee in that third man's record, same id, and the namesake still there."""
        out = []
        for pid, (first, last, other_first, other_last, namesake) in self.NAMESAKES.items():
            out.append(player(first, last, 0, 3, pid=namesake, rank=40))
            out.append(player(first, last, 1, 3, pid=pid, rank=30) if real_rosters
                       else player(other_first, other_last, 1, 3, pid=pid, rank=30))
        return rosters.League(*league_bytes(self.players + out, app=APP_SIZES))

    def namesake_doc(self):
        return {"format": rosters.FORMAT, "teams": [{"team": "1", "players": [
            {"id": pid, "match": {"first": f, "last": l, "from": "Club"}, "overall": 99}
            for pid, (f, l, *_rest) in self.NAMESAKES.items()]}]}

    def test_namesakes_never_get_the_draftees_edits(self):
        lg = self.namesake_league(real_rosters=False)
        before = [(p.first, p.last, p.rating("RANK"), p.team) for p in lg.players]
        lg.apply_doc(self.namesake_doc(), "a.json")
        self.assertEqual([(p.first, p.last, p.rating("RANK"), p.team) for p in lg.players], before)
        self.assertEqual([n for n in lg.notes if rosters.MISSING_NOTE in n],
                         ["a.json: 4 players it changes are not in the rosters now (they come from Club, which may "
                          "be switched off), so their changes were skipped."])

    def test_namesakes_with_the_real_rosters_on(self):
        lg = self.namesake_league(real_rosters=True)
        lg.apply_doc(self.namesake_doc(), "a.json")
        for pid, (first, last, _f, _l, namesake) in self.NAMESAKES.items():
            got = {p.id: p.rating("RANK") for p in lg.players if (p.first, p.last) == (first, last)}
            self.assertEqual(got, {pid: 99, namesake: 40})
        self.assertFalse([n for n in lg.notes if rosters.MISSING_NOTE in n])

    def test_same_man_renamed_by_an_update_keeps_his_edit(self):
        """An id whose record keeps the first initial and the last name is still the same man ("Mike" ->
        "Michael")."""
        lg = self.league()
        ruth = next(p for p in lg.players if p.last == "Ruth")
        lg.apply_doc({"format": rosters.FORMAT, "teams": [{"team": "SPI", "players": [
            {"id": ruth.id, "match": {"first": "Bambino", "last": "Ruth"}, "overall": 51}]}]}, "a.json")
        self.assertEqual(lg.players[ruth.i].rating("RANK"), 51)

    def test_same_last_name_other_man_is_skipped(self):
        """Two Smiths: the real rosters mod's George Ruth in the record of the game's own Babe Ruth is someone else."""
        lg = self.league()
        ruth = next(p for p in lg.players if p.last == "Ruth")
        lg.apply_doc({"format": rosters.FORMAT, "teams": [{"team": "SPI", "players": [
            {"id": ruth.id, "match": {"first": "George", "last": "Ruth", "from": "Club"}, "overall": 51}]}]}, "a.json")
        self.assertEqual(lg.players[ruth.i].rating("RANK"), 99)
        self.assertEqual([n for n in lg.notes if rosters.MISSING_NOTE in n],
                         ["a.json: George Ruth is not in the rosters now (he comes from Club, which may be switched "
                          "off), so his changes were skipped."])

    def test_unknown_named_player_never_takes_a_spare(self):
        lg = self.league()
        before = [(p.first, p.last, p.team) for p in lg.players]
        lg.apply_doc({"format": rosters.FORMAT, "teams": [{"team": "SPI", "players": [
            {"first": "Nobody", "last": "Here", "match": {"first": "Nobody", "last": "Here"}}]}],
            "free_agents": [{"id": 1, "match": {"first": "Gone", "last": "Away"}}]}, "a.json")
        self.assertEqual([(p.first, p.last, p.team) for p in lg.players], before)
        self.assertEqual(lg.notes, ["a.json: 2 players it changes are not in the rosters now (a roster mod was "
                                    "switched on or off since they were changed), so their changes were skipped."])

    def test_bad_match_value_noted_and_matched_as_before(self):
        lg = self.league()
        ruth = next(p for p in lg.players if p.last == "Ruth")
        lg.apply_doc({"format": rosters.FORMAT, "teams": [{"team": "SPI", "players": [
            {"id": ruth.id, "match": "Babe Ruth", "overall": 50}]}]}, "a.json")
        self.assertEqual(lg.players[ruth.i].rating("RANK"), 50)
        self.assertEqual(len(lg.notes), 1)
        self.assertIn("not in the form the manager reads", lg.notes[0])


class Screens(WholeMods):
    def test_roster_bases_sentence(self):
        self.whole_mod("Club", club_players(self.players))
        self.assertEqual(ed.base_text([]), "You are changing the game's own rosters.")
        self.assertEqual(ed.base_text(["Club"]),
                         "You are changing the rosters from Club; your changes go on top of them.")
        self.assertEqual(ed.base_text(["Club", "Other"]),
                         "You are changing the rosters from Club and Other; your changes go on top of them.")

    def test_roster_base_mods(self):
        self.whole_mod("Club", club_players(self.players))
        self.roster_mod("R", {"r.json": recipe({"team": "SPI", "rename": {"city": "X"}})})
        self.pack("Tex", {"FRONTEND/OTHER.BIN": b"x"})
        self.assertEqual([m.id for m in self.all_mods() if ed.brings_rosters(m)], ["Club"])
