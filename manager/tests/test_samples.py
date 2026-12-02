"""SAMPLE MODS (app/samples.py): ready-made mods built from a synthetic game, each a mod the layer reads as it is;
refusals leave nothing behind."""
import dataclasses
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import codemods, config, gamefiles, layer, mods, patchsets, rosters, samples
from app.layouts import assh, recipe
from app.tex import png, tx12
from tests.layout_fixture import make_lang
from tests.le90_fixtures import APP_GAME, full_team, league_bytes
from tests.test_gamefiles import make_game
from tests.test_layouts_compile import WORDS, theme
from tests.test_tex_tx12 import chain, make_pack, rand, spec, stored

REPO = Path(__file__).resolve().parent.parent
ARCADE = REPO / "mods-src" / "arcade"   # the developer copy only
BC1, ASTC = 0x0D, 0x59
CLUB = "AL/SPI"                       # the made-up league's team 0 is "Springfield Isotopes", SPI
UNIS = {"uniforms": [
    {"uniform_path": CLUB, "assetname": "home", "dpy_name": "Home", "teamname": "Springfield Isotopes"},
    {"uniform_path": CLUB, "assetname": "away", "dpy_name": "Road", "teamname": "Springfield Isotopes"},
    {"uniform_path": CLUB, "assetname": "tb0h", "dpy_name": "Home 1931", "teamname": "Springfield Isotopes"},
    {"uniform_path": CLUB, "assetname": "tb1h", "dpy_name": "Home 1905", "teamname": "Springfield Isotopes"},
    {"uniform_path": CLUB, "assetname": "tb2a", "dpy_name": "Road 1940", "teamname": "Springfield Isotopes"},
    {"uniform_path": "AL/SHE", "assetname": "home", "dpy_name": "Home", "teamname": "Shelbyville Shelbyvillians"},
    {"uniform_path": "AL/SHE", "assetname": "tb3h", "dpy_name": "Home 1950", "teamname": "Shelbyville Shelbyvillians"},
    {"uniform_path": "AL/CAP", "assetname": "home", "dpy_name": "Home", "teamname": "Capital City Goofballs"}]}
# the equipment list: style 0 of each gear type, with a model or without one (only those may be cleared)
EQUIPMENT = {"eqlist": [{"type": t, "style": 0, "name": n, "modelname": m} for t, n, m in (
    (1, "Style1", "BatGlove1"), (7, "Style1", "Eyeglasses_1"), (9, "OFF", " "), (13, "basic", " "),
    (14, "basic", "wristGuard_generic"))]}


def entry(name, fmt, w, h, seed):
    data = rand(seed, sum(chain(fmt, w, h, 1)))
    return spec(name, fmt, w, h, 1, [(0, 1, stored(data))], data=data)


def pack_bytes(specs):
    with tempfile.TemporaryDirectory() as tmp:
        return make_pack(Path(tmp) / "x.TEX", specs)


def game_files(skip=()):
    rdata, pdata = league_bytes(full_team(0, "A") + full_team(1, "B", head=3), app=APP_GAME)
    files = {rosters.ROSTERS: rdata, rosters.PLAYERS: pdata, samples.EQUIPMENT: json.dumps(EQUIPMENT).encode(),
             samples.UNIFORM_LIST: json.dumps(UNIS).encode(),
             "NSW/UI/GAME/THEME1.NSW": theme(), "NSW/UI/GAME/THEME1.LANG_EN": make_lang({}, {}),
             "NSW/UI/GAME/THEME3.NSW": theme(), "NSW/UI/GAME/THEME3.LANG_EN": make_lang({}, {}),
             samples.BALLS: pack_bytes([entry("ball-color", BC1, 16, 16, 1), entry("ballhrd-color", BC1, 8, 8, 2),
                                        entry("ball-normal", BC1, 8, 8, 3), entry("ball_hs-color", ASTC, 12, 12, 4)])}
    for slot, tag in (("HOME", b"home"), ("AWAY", b"away"), ("TB0H", b"tb0h"), ("TB1H", b"tb1h"),
                      ("TB2A", b"tb2a")):
        for pack in ("UNIFORM.TEX", "PANTS.TEX", "CAPHELMET.TEX"):
            files[f"NSW/UNIFORMS/{CLUB}/{slot}/{pack}"] = tag + b"-" + pack.encode()
    files[f"NSW/UNIFORMS/{CLUB}/TB1H/DECALS.TEX"] = b"tb1h-decals"     # HOME has no DECALS: not copied
    for slot in ("HOME", "TB3H"):
        files[f"NSW/UNIFORMS/AL/SHE/{slot}/UNIFORM.TEX"] = slot.encode()
    return {k: v for k, v in files.items() if k not in skip}


SEAM = 5   # the made-up ball picture's stitching: a dark red column


class FakePictures:
    """textures.Pictures as samples uses it: one() starts a run, status() says it ended, picture() is the PNG (a white
    ball with one dark red seam column) or None when the worker can't draw it."""
    def __init__(self, folder):
        self.folder, self.can_draw = Path(folder), True

    def one(self, settings, rel, kind, index):
        table = {e.index: e for e in tx12.read_table(gamefiles.original(settings, rel))}
        e = table[index]
        if self.can_draw:
            self.folder.mkdir(parents=True, exist_ok=True)
            px = bytearray()
            for _y in range(e.height):
                for x in range(e.width):
                    px += bytes((150, 20, 20, 255) if x == SEAM else (235, 235, 230, 255))
            png.write(self.folder / f"{kind}-{index}.png", e.width, e.height, bytes(px))
        return {"job": f"{kind}:{index}", "running": False, "error": None if self.can_draw else "no worker"}

    def status(self, job):
        return {"job": job, "running": False, "error": None}

    def picture(self, settings, rel, kind, index):
        path = self.folder / f"{kind}-{index}.png"
        return path if self.can_draw and path.is_file() else None


class SamplesTest(unittest.TestCase):
    def setUp(self, skip=()):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.game = make_game(self.root, game_files(skip))
        (self.root / "mods").mkdir()
        self.settings = dataclasses.replace(config.Settings(), game=self.game, mods=self.root / "mods",
                                            state=self.root / "state")
        gamefiles.forget()
        self.pictures = FakePictures(self.root / "pictures")
        for p in (mock.patch("app.scoreboards._words", return_value=WORDS),
                  mock.patch("app.scoredesigns._words", return_value=None)):
            p.start()
            self.addCleanup(p.stop)

    def all_mods(self):
        return mods.load_all(self.settings)

    def make(self, sid, **opts):
        return samples.make(self.settings, self.all_mods(), sid, opts, pictures=self.pictures, unchecked=True)

    def folders(self):
        return sorted(p.name for p in (self.root / "mods").iterdir())

    def mod(self, name):
        return next(m for m in self.all_mods() if m.id == samples.folder_of(name))

    def add_arcade(self):
        if not ARCADE.is_dir():   # held back from releases, so the public repository has no copy of it
            self.skipTest("the Arcade mod is not in this copy")
        shutil.copytree(ARCADE, self.root / "mods" / "arcade")

    # ---- the frame ---------------------------------------------------------------------------------------------
    def test_listing_says_what_can_be_made(self):
        got = {s["id"]: s for s in samples.listing(self.settings, self.all_mods())["samples"]}
        self.assertEqual(set(got), set(samples.SAMPLES) - set(samples.PRESETS))   # no Arcade mod: its presets aren't listed
        self.assertIsNone(got["aluminum-bats"]["why"])
        self.assertEqual(got["big-heads"]["why"],
                         "Not ready yet: the game keeps head sizes the same, so this sample isn't offered.")
        self.assertEqual(got["old-time"]["clubs"], [{"id": "AL/SHE", "name": "Shelbyville Shelbyvillians"},
                                                    {"id": CLUB, "name": "Springfield Isotopes"}])
        self.assertFalse(got["fireball"]["made"])

    def test_existing_folder_refused(self):
        self.make("big-heads")
        with self.assertRaisesRegex(samples.SampleError, "You have Big Heads already"):
            self.make("big-heads")
        self.assertEqual(self.folders(), ["Big Heads"])

    def test_failure_midway_removes_part_folder(self):
        def broken(settings, all_mods, folder, opts):
            (folder / "rosters").mkdir()
            (folder / "rosters" / "half.json").write_text("{}")
            raise samples.SampleError("stopped")
        with mock.patch.dict(samples.BUILDERS, {"big-heads": broken}):
            with self.assertRaisesRegex(samples.SampleError, "stopped"):
                self.make("big-heads")
        self.assertEqual(self.folders(), [])

    def test_crashed_make_leaves_no_work_folder(self):
        stale = self.root / "mods" / samples.WORK / "Big Heads"
        stale.mkdir(parents=True)
        (stale / "half.json").write_text("{}")               # a make the manager was closed in the middle of
        self.make("aluminum-bats")
        self.assertEqual(self.folders(), ["Aluminum Bats"])

    def test_big_heads_not_offered_yet(self):
        with self.assertRaisesRegex(samples.SampleError, "Not ready yet: the game keeps head sizes the same"):
            samples.make(self.settings, self.all_mods(), "big-heads", {})
        self.assertEqual(self.folders(), [])

    def test_unknown_sample_refused(self):
        with self.assertRaisesRegex(samples.SampleError, "no sample mod"):
            self.make("nope")

    # ---- rosters -------------------------------------------------------------------------------------------------
    def roster_doc(self, name, file_name):
        return json.loads((self.root / "mods" / name / "rosters" / file_name).read_text(encoding="utf-8"))

    def test_aluminum_bats_doc(self):
        self.assertEqual(self.make("aluminum-bats"), "Aluminum Bats")
        doc = self.roster_doc("Aluminum Bats", "aluminum-bats.json")
        self.assertEqual(doc["arcade"], {"teams": "all", "bat": samples.ALUMINUM_BAT})
        meta = json.loads((self.root / "mods" / "Aluminum Bats" / "mod.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["author"], samples.AUTHOR)
        self.assertIn(samples.MANAGER_ONLY, meta["description"])
        lg = rosters.League(*[gamefiles.original(self.settings, r).read_bytes()
                              for r in (rosters.ROSTERS, rosters.PLAYERS)])
        lg.apply_doc(doc)
        self.assertEqual(lg.notes, [])
        self.assertEqual({p.gear("BAT") for p in lg.players}, {samples.ALUMINUM_BAT})

    def test_big_heads_doc(self):
        self.make("big-heads")
        doc = self.roster_doc("Big Heads", "big-heads.json")
        lg = rosters.League(*[gamefiles.original(self.settings, r).read_bytes()
                              for r in (rosters.ROSTERS, rosters.PLAYERS)])
        before = {p.i: lg.pdb.int(lg._looks[p.i], "HEAD_SCALE") for p in lg.players}
        lg.apply_doc(doc)
        self.assertEqual(lg.notes, [])
        sliders = {p.i: lg.pdb.get(lg._looks[p.i], "APPEAR_VALUES")[0x22:0x25] for p in lg.players}
        built = {p.i for p in lg.players if lg.pdb.int(lg._looks[p.i], "HEAD_SHAPE") > 0}
        self.assertEqual(len(built), 16)
        self.assertEqual({sliders[i] for i in built}, {bytes([samples.BIG_HEAD_SLIDER] * 3)})   # size, width, height
        self.assertEqual({v for i, v in sliders.items() if i not in built}, {bytes([255] * 3)})  # scanned: left alone
        self.assertEqual({p.i: lg.pdb.int(lg._looks[p.i], "HEAD_SCALE") for p in lg.players}, before)
        meta = json.loads((self.root / "mods" / "Big Heads" / "mod.json").read_text(encoding="utf-8"))
        self.assertIn("scanned", meta["description"])

    # ---- Old-Time Look -------------------------------------------------------------------------------------------
    def test_old_time_gear_and_uniforms(self):
        self.make("old-time", club=CLUB)
        folder = self.root / "mods" / "Old-Time Look - Springfield Isotopes"
        meta = json.loads((folder / "mod.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["name"], "Old-Time Look: Springfield Isotopes")
        self.assertNotIn("gloves", meta["description"])          # gloves keep a model at 0: left alone
        self.assertIn("elbow guards and sleeves", meta["description"])
        home = folder / "romfs" / "NSW" / "UNIFORMS" / "AL" / "SPI" / "HOME"
        self.assertEqual((home / "UNIFORM.TEX").read_bytes(), b"tb1h-UNIFORM.TEX")   # 1905 is older than 1931
        self.assertFalse((home / "DECALS.TEX").exists())                            # HOME has none to replace
        self.assertEqual((home.parent / "AWAY" / "PANTS.TEX").read_bytes(), b"tb2a-PANTS.TEX")
        doc = json.loads((folder / "rosters" / "old-time.json").read_text(encoding="utf-8"))
        self.assertEqual({k for p in doc["teams"][0]["players"] for k in p["gear"]}, {"elbow_guard", "sleeve"})
        lg = rosters.League(*[gamefiles.original(self.settings, r).read_bytes()
                              for r in (rosters.ROSTERS, rosters.PLAYERS)])
        gloves = {p.i: p.gear("BATTING_GLOVES") for p in lg.players}
        lg.apply_doc(doc)
        self.assertEqual(lg.notes, [])
        team = [lg.players[n - 1] for n in lg.roster_of(0).slots if n]
        self.assertEqual(len(team), 16)
        self.assertTrue(all(p.gear(g) == 0 for p in team for g in ("ELBOW_GUARD", "COMP_SLEEVES")))
        self.assertEqual({p.i: p.gear("BATTING_GLOVES") for p in lg.players}, gloves)
        mod = self.mod("Old-Time Look - Springfield Isotopes")
        self.assertIsNone(mods.blocked_reason(mod))
        self.assertTrue(any(t.rel.endswith("HOME/UNIFORM.TEX") for t in layer.targets([mod]).values()))

    def test_old_time_more_than_one_club(self):
        self.make("old-time", club=CLUB)
        self.make("old-time", club="AL/SHE")
        self.assertEqual(self.folders(), ["Old-Time Look - Shelbyville Shelbyvillians",
                                          "Old-Time Look - Springfield Isotopes"])
        with self.assertRaisesRegex(samples.SampleError, "already"):
            self.make("old-time", club="AL/SHE")

    def test_old_time_needs_a_club_from_the_list(self):
        with self.assertRaisesRegex(samples.SampleError, "Pick one of the clubs"):
            self.make("old-time", club="AL/CAP")          # no throwbacks
        self.assertEqual(self.folders(), [])

    # ---- Moonshot League -----------------------------------------------------------------------------------------
    def test_moonshot_listed_only_with_arcade(self):
        listed = lambda: [s["id"] for s in samples.listing(self.settings, self.all_mods())["samples"]]
        self.assertNotIn("moonshot", listed())          # Arcade isn't in the release: never point a player at it
        self.assertFalse(any("Arcade" in (s["text"] + (s["note"] or "") + (s["why"] or ""))
                             for s in samples.listing(self.settings, self.all_mods())["samples"]))
        self.add_arcade()
        self.assertIn("moonshot", listed())             # a copy that has the Arcade mod keeps it

    def test_moonshot_needs_arcade(self):
        with self.assertRaisesRegex(samples.SampleError, "needs the Arcade mod"):
            self.make("moonshot")
        self.assertEqual(self.folders(), [])

    def test_moonshot_is_a_preset_over_arcade(self):
        self.add_arcade()
        arcade_text = (self.root / "mods" / "arcade" / "patches.txt").read_bytes()
        self.make("moonshot")
        mod = self.mod("Moonshot League")
        self.assertIsNone(mod.patches)
        self.assertIsNone(mod.code)
        self.assertEqual(mod.needs, ["arcade"])
        self.assertEqual((self.root / "mods" / "arcade" / "patches.txt").read_bytes(), arcade_text)
        all_mods = self.all_mods()
        with mock.patch("app.codemods.dials_supported", return_value=True):
            plan = codemods.plan(self.settings, all_mods)
            self.assertFalse(any(cs.mod_id == mod.id for cs in plan))       # no sets of its own: no rebuild
            arcade = {cs.name: cs for cs in plan if cs.mod_id == "arcade"}
            for selected, want in (({"arcade"}, False), ({"arcade", mod.id}, True)):
                with mock.patch("app.codemods.selected_ids", return_value=selected):
                    state = codemods.load_state(self.settings)
                    env = codemods.env_values(self.settings, all_mods, selected, plan)
                    self.assertEqual(env["MLB_ARCADE_BAT_SPEED"], "1" if want else "0")
                    self.assertEqual(env["MLB_ARCADE_SOLID_BATS"], "1" if want else "0")
                    self.assertEqual(env["MLB_ARCADE_PCI_LOCK"], "0")
                    d = arcade["bat_speed"].dials[0]
                    self.assertEqual(codemods.dial_value(d, "arcade", state), 1.3 if want else 1.25)
                    self.assertIsNone(codemods.site_clash(self.settings, all_mods, selected, plan))
                    cfg = codemods.cfg_text(self.settings, all_mods, selected, plan)
                    self.assertIn("dial.ball_air=0.6" if want else "dial.ball_air=0.5", cfg)
        codemods.set_switch(self.settings, "arcade", "pci_lock", True)   # saving the state keeps no preset in it
        saved = json.loads((Path(self.settings.state) / codemods.STATE_FILE).read_text(encoding="utf-8"))
        self.assertNotIn("preset", saved)

    def test_juiced_ball_is_a_preset_over_arcade(self):
        with self.assertRaisesRegex(samples.SampleError, "Juiced Ball needs the Arcade mod"):
            self.make("juiced")
        self.add_arcade()
        self.make("juiced")
        mod = self.mod("Juiced Ball")
        self.assertIsNone(mod.patches)
        self.assertEqual(mod.needs, ["arcade"])
        all_mods = self.all_mods()
        with mock.patch("app.codemods.dials_supported", return_value=True):
            plan = codemods.plan(self.settings, all_mods)
            with mock.patch("app.codemods.selected_ids", return_value={"arcade", mod.id}):
                env = codemods.env_values(self.settings, all_mods, {"arcade", mod.id}, plan)
                for name in samples.JUICED:
                    self.assertEqual(env["MLB_ARCADE_" + name.upper()], "1", name)
                self.assertEqual(env["MLB_ARCADE_BALL_GRAVITY"], "0")      # Moonshot's, not Juiced Ball's
                cfg = codemods.cfg_text(self.settings, all_mods, {"arcade", mod.id}, plan)
                for name, value in samples.JUICED.items():
                    self.assertIn(f"dial.{name}={value:g}", cfg)

    def test_preset_reads_are_cached_on_the_folders_stamps(self):
        self.add_arcade()
        self.make("moonshot")
        (Path(self.settings.state) / "selection.json").write_text('["arcade", "Moonshot League"]', encoding="utf-8")
        self.assertEqual(codemods.presets(self.settings)["dials"]["arcade/bat_speed"], 1.3)
        with mock.patch("app.codemods._read_json", wraps=codemods._read_json) as reads:
            codemods.load_state(self.settings)
            codemods.load_state(self.settings)
            self.assertEqual(reads.call_count, 0)             # nothing changed: no mod.json read again
            manifest = self.root / "mods" / "Moonshot League" / "mod.json"
            data = json.loads(manifest.read_text(encoding="utf-8"))
            data["code_settings"]["dials"]["arcade/bat_speed"] = 1.5
            manifest.write_text(json.dumps(data), encoding="utf-8")
            os.utime(manifest, ns=(manifest.stat().st_atime_ns, manifest.stat().st_mtime_ns + 10**9))
            self.assertEqual(codemods.presets(self.settings)["dials"]["arcade/bat_speed"], 1.5)
            self.assertEqual(reads.call_count, 1)             # only the changed one

    # ---- scorebug ------------------------------------------------------------------------------------------------
    def built(self, name, rel="NSW/UI/GAME/THEME1.NSW"):
        mod = self.mod(name)
        self.assertIsNone(mods.blocked_reason(mod))
        target = layer.targets([mod])[layer.packs.key(rel)]
        original = gamefiles.original(self.settings, rel).read_bytes()
        b = recipe.Build(original, original, rel)
        for path in recipe.files(mod.layouts):
            for e in recipe.read(path):
                if recipe.target(e) == rel.upper():
                    b.apply(e, name)
        self.assertTrue(target.parts)
        return assh.Layout(original), assh.Layout(b.bytes())

    def test_bottom_left_moves_every_theme(self):
        self.make("bottom-left")
        items = json.loads((self.root / "mods" / "Scorebug Bottom Left" / "layouts" / "bottom-left.json")
                           .read_text(encoding="utf-8"))
        self.assertEqual([e["file"] for e in items], ["NSW/UI/GAME/THEME1.NSW", "NSW/UI/GAME/THEME3.NSW"])
        before, after = self.built("Scorebug Bottom Left")
        f = after.frame(after.find("Scorebar"))
        self.assertEqual((round(f.x), round(f.y + f.h)), (samples.MARGIN, samples.SCREEN_H - samples.MARGIN))

    def test_styles_recolour(self):
        for sid in ("style-midnight", "style-ballpark"):
            name = samples.SAMPLES[sid][0]
            self.make(sid)
            before, after = self.built(name)
            from app.layouts import palette
            new = palette.counts(after, [after.find("Scorebar")])
            pal = samples.STYLES[sid][1]
            self.assertTrue(set(new) <= {pal["dark"], pal["light"], *pal["accents"]}, new)
            self.assertNotEqual(palette.counts(before, [before.find("Scorebar")]), new)

    def test_design_every_theme(self):
        self.make("design-slate")
        folder = self.root / "mods" / "Scorebug Design - Slate Bar"
        names = sorted(p.name for p in (folder / "layouts").iterdir())
        self.assertEqual(names, ["design-theme1.json", "design-theme3.json"])
        self.assertTrue((folder / "designs").is_dir())
        self.assertIsNone(mods.blocked_reason(self.mod("Scorebug Design: Slate Bar")))
        e = recipe.read(folder / "layouts" / "design-theme1.json")[0]
        self.assertEqual(recipe.kind(e), "design")

    # ---- Fireball Ball -------------------------------------------------------------------------------------------
    def test_fireball_pictures(self):
        self.make("fireball")
        pack = self.root / "mods" / "Fireball Ball" / "textures" / "NSW" / "OBJECTS" / "BALLTEXTURES.TEX"
        self.assertEqual(sorted(p.name for p in pack.iterdir()), ["ball-color.png", "ballhrd-color.png"])
        w, h, rgba = png.read(pack / "ball-color.png")
        self.assertEqual((w, h), (16, 16))
        reds = [rgba[i] for i in range(0, len(rgba), 4)]
        self.assertGreater(min(reds), 30)         # every pixel is fire: red is never low
        self.assertEqual(png.read(pack / "ballhrd-color.png")[:2], (8, 8))
        mod = self.mod("Fireball Ball")
        self.assertIsNone(mods.blocked_reason(mod))
        self.assertIn(layer.packs.key(samples.BALLS), layer.targets([mod]))

    def test_fireball_keeps_the_seams(self):
        self.make("fireball")
        w, h, rgba = png.read(self.root / "mods" / "Fireball Ball" / "textures" / "NSW" / "OBJECTS" /
                              "BALLTEXTURES.TEX" / "ball-color.png")
        luma = lambda x, y: sum(rgba[(y * w + x) * 4:(y * w + x) * 4 + 3])   # noqa: E731
        seam = sum(luma(SEAM, y) for y in range(h)) / h
        leather = sum(luma(x, y) for y in range(h) for x in range(w) if x != SEAM) / (h * (w - 1))
        self.assertLess(seam, leather * 0.75)     # the stitching still reads, darker than the leather around it

    def test_fireball_refused_when_the_ball_cant_be_drawn(self):
        self.pictures.can_draw = False
        with self.assertRaisesRegex(samples.SampleError, "can't draw the game's ball picture"):
            self.make("fireball")
        self.assertEqual(self.folders(), [])

    def test_fire_is_our_own(self):
        self.assertNotEqual(samples.FIRE_SEED, 7)

    def test_each_sample_loads_unblocked(self):
        self.add_arcade()
        for sid in samples.SAMPLES:
            self.make(sid, club=CLUB)
        made = {m.id: m for m in self.all_mods()}
        self.assertEqual(len(made), len(samples.SAMPLES) + 1)          # and arcade
        for m in made.values():
            self.assertIsNone(mods.unavailable_reason(m), m.id)
        self.assertNotIn(samples.WORK, self.folders())
        listed = {s["id"]: s["made"] for s in samples.listing(self.settings, self.all_mods())["samples"]}
        self.assertEqual([k for k, v in listed.items() if not v], ["old-time"])   # one per club: never "made"


class MissingFilesTest(SamplesTest):
    def setUp(self):
        super().setUp(skip=(rosters.ROSTERS, samples.BALLS, "NSW/UI/GAME/THEME1.NSW", "NSW/UI/GAME/THEME3.NSW"))

    def test_missing_files_refused_nothing_made(self):
        for sid, words in (("big-heads", "roster files"), ("aluminum-bats", "roster files"),
                           ("old-time", "roster files"), ("fireball", "ball pictures"),
                           ("bottom-left", "scorebug files"), ("design-slate", "scorebug files")):
            with self.assertRaisesRegex(samples.SampleError, words):
                self.make(sid, club=CLUB)
        self.assertEqual(self.folders(), [])
        got = {s["id"]: s["why"] for s in samples.listing(self.settings, self.all_mods())["samples"]}
        self.assertIn("roster files", got["aluminum-bats"])

    # the frame's tests need the files this game lacks
    test_aluminum_bats_doc = test_big_heads_doc = test_old_time_gear_and_uniforms = None
    test_old_time_needs_a_club_from_the_list = test_bottom_left_moves_every_theme = test_styles_recolour = None
    test_design_every_theme = test_fireball_pictures = test_each_sample_loads_unblocked = None
    test_existing_folder_refused = test_failure_midway_removes_part_folder = test_listing_says_what_can_be_made = None
    test_moonshot_is_a_preset_over_arcade = test_old_time_more_than_one_club = None
    test_fireball_keeps_the_seams = test_fireball_refused_when_the_ball_cant_be_drawn = None
    test_crashed_make_leaves_no_work_folder = test_preset_reads_are_cached_on_the_folders_stamps = None


class SamplesApiTest(unittest.TestCase):
    """GET /api/samples and POST /api/samples/make through a running manager."""
    BUILD_STATE = {"exe": None, "built_from": None, "needed": {}, "up_to_date": False, "last_error": None}

    def setUp(self):
        import threading
        from app import server
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        game = make_game(root, game_files())
        (root / "mods").mkdir()
        (root / "mods" / "Mine").mkdir()
        (root / "mods" / "Mine" / "mod.json").write_text('{"name": "Mine"}', encoding="utf-8")
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("<p>hi</p>", encoding="utf-8")
        self.root = root
        self.settings = dataclasses.replace(config.Settings(), game=game, mods=root / "mods", state=root / "state",
                                            build_out=root / "build", setup=None, build_wt=root / "build-wt",
                                            profile_override=None, always_combined_exe=False)
        gamefiles.forget()
        for p in (mock.patch("app.builder.state", return_value=self.BUILD_STATE),
                  mock.patch("app.procs.running_games", return_value=[]),
                  mock.patch("app.config.drive_candidates", return_value=[])):
            p.start()
            self.addCleanup(p.stop)
        self.app = server.App(self.settings, root / "state" / "settings.json", web=web)
        self.httpd = server.make_server(self.app, 0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def call(self, path, body=None):
        import urllib.error
        import urllib.request
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data,
                                     headers={"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    def test_samples_api(self):
        code, got = self.call("/api/samples/make", {"id": "moonshot"})   # refused: no Arcade
        self.assertEqual(code, 409)
        self.assertFalse((self.root / "state" / "selection.json").exists())   # a refusal writes nothing
        code, got = self.call("/api/samples")
        self.assertEqual(code, 200)
        self.assertEqual(len(got["samples"]), len(samples.SAMPLES) - len(samples.PRESETS))   # presets: only with Arcade
        code, got = self.call("/api/samples/make", {"id": "aluminum-bats"})
        self.assertEqual((code, got), (200, {"id": "Aluminum Bats"}))
        selection = json.loads((self.root / "state" / "selection.json").read_text(encoding="utf-8"))
        self.assertEqual(selection, ["Mine"])                           # the new mod starts switched off
        from app import library
        self.assertEqual([m.id for m in library.ordered(mods.load_all(self.settings), self.settings)][-1],
                         "Aluminum Bats")                                   # and comes last
        code, got = self.call("/api/samples/make", {"id": "aluminum-bats"})
        self.assertEqual(code, 409)
        self.assertIn("already", got["error"])
        code, got = self.call("/api/samples/make", {"id": "old-time", "club": "AL/XXX"})
        self.assertEqual(code, 409)
        self.assertEqual(self.call("/api/samples/make", {})[0], 400)
        with mock.patch("app.server.App._busy", return_value=(409, {"error": "Cannot make a sample mod while "
                                                                             "building; wait for it to finish."})):
            code, got = self.call("/api/samples/make", {"id": "fireball"})
        self.assertEqual(code, 409)
        self.assertFalse((self.root / "mods" / "Fireball Ball").exists())

    def test_code_mods_show_the_preset_locked(self):
        if not ARCADE.is_dir():
            self.skipTest("the Arcade mod is not in this copy")
        shutil.copytree(ARCADE, self.root / "mods" / "arcade")
        with mock.patch("app.codemods.dials_supported", return_value=True), \
                mock.patch("app.builder.builtin_patches", return_value=None):
            self.assertEqual(self.call("/api/samples/make", {"id": "moonshot"})[0], 200)
            on = ["Mine", "arcade", "Moonshot League"]
            (self.root / "state" / "selection.json").write_text(json.dumps(on), encoding="utf-8")
            code, got = self.call("/api/code")
            self.assertEqual(code, 200)
            rows = {r["name"]: r for r in got["sets"] if r["mod"] == "arcade"}
            for name in samples.MOONSHOT:
                self.assertEqual(rows[name]["set_by"], "Moonshot League", name)
                self.assertTrue(rows[name]["switch"] and rows[name]["on"], name)
            self.assertIsNone(rows["pci_lock"]["set_by"])
            dial = next(d for d in rows["bat_speed"]["dials"] if d["name"] == "bat_speed")
            self.assertEqual((dial["value"], dial["set_by"]), (1.3, "Moonshot League"))
            for path, body in (("/api/code/switch", {"mod": "arcade", "name": "bat_speed", "on": False}),
                               ("/api/code/dial", {"mod": "arcade", "name": "bat_speed", "value": 1.0})):
                code, got = self.call(path, body)
                self.assertEqual(code, 409, path)
                self.assertEqual(got["error"], "Moonshot League sets this while it is on; switch Moonshot League "
                                               "off to change it.")
            self.assertEqual(self.call("/api/code/switch", {"mod": "arcade", "name": "pci_lock", "on": True})[0], 200)
            (self.root / "state" / "selection.json").write_text(json.dumps(["Mine", "arcade"]), encoding="utf-8")
            rows = {r["name"]: r for r in self.call("/api/code")[1]["sets"] if r["mod"] == "arcade"}
            self.assertIsNone(rows["bat_speed"]["set_by"])           # Moonshot off: Arcade's own switches again
            self.assertFalse(rows["bat_speed"]["on"])

    def test_fireball_draws_outside_the_request_lock(self):
        seen = []

        class Watching(FakePictures):
            def one(inner, settings, rel, kind, index):
                seen.append(self.app._lock.locked())
                return FakePictures.one(inner, settings, rel, kind, index)
        self.app._create_pictures = Watching(self.root / "pictures")
        self.assertEqual(self.call("/api/samples/make", {"id": "fireball"})[0], 200)
        self.assertTrue(seen)
        self.assertFalse(any(seen))      # the manager's other requests never wait on the texture worker


if __name__ == "__main__":
    unittest.main()
