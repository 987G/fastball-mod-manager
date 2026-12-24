"""app/extras.py: what OFFLINE EXTRAS shows of the game folder, and its changes through Fastball's setup.

The game is a small fake in a temp folder. The setup is test_fastball's fake with a real little Python, whose installer
does what Fastball 0.2.2's does with these options (installer/steps.py Equipment, Packages, DiamondDynasty), its
habit of skipping a step with an unchanged key too, and an equipment tool that marks the files as the real one does.
Nothing is downloaded and no real game or setup is read."""
import dataclasses
import errno
import io
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from app import (applier, builder, config, extras, fastball, launcher, layer, mods, packs, procs, progress, releases,
                 updateall)
from tests import test_fastball
from tests.test_layer_dynasty import server_start

VERSION = "0.2.2+4bb5a02"
INVENTORY, OWNED = "FRONTEND/RTTS/INVENTORYDATA.XML", "FRONTEND/RTTS/INVQUANTITYDATA.XML"
LIST, BANK, OTHER = "FRONTEND/EQUIPMENT/MLBEQUIPMENT.JSON", "NSW/LIVECONTENT/LIVE.TEX", "CROSS/OTHER.BIN"
STOCK = '<response>\r\n\t<items>\r\n\t\t<item id="46900"/>\r\n\t</items>\r\n</response>\r\n'

# tools/equipment/equipment.py in small: 3 items, always from the .orig files, the owned list last
TOOL = '''
import json, sys
from pathlib import Path
ROOT, args = Path(__file__).resolve().parents[2], sys.argv[1:]
romfs = Path(args[args.index("--game") + 1]) / "game" / "romfs"
with open(ROOT / "tool-runs.txt", "a") as f:
    f.write(json.dumps(args) + "\\\\n")
if (ROOT / "tool-fails").exists():
    print("equipment: reading the list", flush=True)
    sys.exit("LIVE.TEX is in use")
names = ["FRONTEND/EQUIPMENT/MLBEQUIPMENT.JSON", "NSW/LIVECONTENT/LIVE.TEX", "FRONTEND/RTTS/INVENTORYDATA.XML",
         "FRONTEND/RTTS/INVQUANTITYDATA.XML"]
for name in names:
    path = romfs / name
    orig = path.with_name(path.name + ".orig")
    if args[0] == "uninstall":
        if orig.exists():
            orig.replace(path)
        continue
    if not orig.exists():
        orig.write_bytes(path.read_bytes())
    data = orig.read_bytes()
    if name.endswith(".XML"):
        count = 3 if "INVENTORY" in name or "--no-own" not in args else 0
        block = ("<!-- rtts-equipment start -->" + "<item id='8'/>" * count + "<!-- rtts-equipment end -->").encode()
        path.write_bytes(data.replace(b"\\\\t</items>", block + b"\\\\t</items>"))
    else:
        path.write_bytes(data + b" with equipment")
print("pictures: 2 of 3, about 9 s left", flush=True)
print("equipment: 3 items added", flush=True)
'''.replace("\\\\", "\\")

# installer/steps.py's three steps in small. fake-dd.py runs in place of Diamond Dynasty's downloads.
INSTALLER = '''
args, game = sys.argv[1:], dest / "game" / "romfs"
with open(ROOT / "runs.txt", "a") as f:
    f.write(json.dumps(args[args.index("--dest") + 2:]) + "\\n")
record = json.loads((dest / "fastball-install.json").read_text())
steps, cfg = record["steps"], dest / "mlb.cfg"
on = lambda name: "--" + name in args
kept = lambda name: steps.get(name, {}).get("installed", False)
dd = not (on("no-diamond-dynasty") or on("no-packages") or on("no-equipment")) and (
    on("diamond-dynasty") or kept("diamond_dynasty"))
packages = not (on("no-packages") or on("no-equipment")) and (on("packages") or kept("packages") or dd)
equipment = not on("no-equipment") and (on("equipment") or kept("equipment") or packages)
lines = lambda: cfg.read_text().splitlines()
def set_cfg(name, value):
    left = [line for line in lines() if not line.startswith(name + "=")]
    cfg.write_text("\\n".join(left + ([name + "=" + value] if value else [])) + "\\n")
def step(name, title, wanted, key, there, work):
    if (wanted or there) and not (steps.get(name, {}).get("key") == key and there == wanted):
        say("step", step=name, state="started")
        work()
        steps[name] = {"key": key, "installed": wanted}
        (dest / "fastball-install.json").write_text(json.dumps(record))
log = ROOT / "logs" / "setup-1.log"
log.parent.mkdir(exist_ok=True)
log.write_text("")
say("start", release="x", log=str(log), steps=[])
def put_equipment():
    tool = [sys.executable, "-I", str(ROOT / "tools" / "equipment" / "equipment.py")]
    subprocess.run([*tool, *(["install", "--game", str(dest)] + ["--no-own"] * packages if equipment
                             else ["uninstall", "--game", str(dest)])], check=True, stdout=subprocess.DEVNULL)
def put_packages():
    (dest / "packages").mkdir(exist_ok=True)
    for name in ("server.py", "ddbridge.py"):
        (dest / "packages" / name).write_text("") if packages else (dest / "packages" / name).unlink()
    set_cfg("MLB_OFFLINE_PACKAGES", "1" if packages else None)
def put_dd():
    if dd and (ROOT / "fake-dd.py").exists():
        exec((ROOT / "fake-dd.py").read_text(), globals())
    set_cfg("MLB_DIAMOND_DYNASTY", "1" if dd else None)
marked = "rtts-equipment" in (game / "FRONTEND/RTTS/INVENTORYDATA.XML").read_text()
release = (ROOT / "VERSION").read_text().strip()   # in the real step's key too: each update runs the tool again
step("equipment", "Equipment", equipment, str((equipment, packages, release)), marked, put_equipment)
step("packages", "Packages", packages, str(packages), "MLB_OFFLINE_PACKAGES=1" in lines(), put_packages)
step("diamond_dynasty", "Diamond Dynasty", dd, str(dd), any("DIAMOND_DYNASTY=" in x for x in lines()), put_dd)
record["release"] = (ROOT / "VERSION").read_text().strip()
(dest / "fastball-install.json").write_text(json.dumps(record))
say("end", result="ok", seconds=1)
'''
FIVE = (("game", False), ("owned", False), ("packs", False), ("owned", True), ("packs", True))


class ExtrasFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shared = tempfile.TemporaryDirectory()
        cls.addClassCleanup(shared.cleanup)
        cls.python = Path(shared.name) / "python"
        test_fastball.little_python(cls.python)

    def setUp(self):
        top = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(fastball._remove, top)
        self.tmp = top / "with space"
        self.setup_dir, self.game = self.tmp / "Fastball", self.tmp / "MLB The Show 26"
        self.romfs = self.game / "game" / "romfs"
        for rel, text in {"Fastball.exe": "MZ", "VERSION": VERSION + "\n", "recomp/gen.py": "#", "tools/build.py": "#",
                          "runtime/core/x.h": "//", "runtime/deps/y.h": "//", "llvm/bin/clang.exe": "MZ",
                          "llvm/bin/llvm-ar.exe": "MZ", "bin/ninja.exe": "MZ", "installer/__init__.py": "",
                          "installer/__main__.py": test_fastball.MAIN, "installer/update.py": "", "fake.py": INSTALLER,
                          "tools/equipment/equipment.py": TOOL, "tools/packages/ddbridge.py": ""}.items():
            self.put(self.setup_dir / rel, text)
        shutil.copytree(self.python, self.setup_dir / "python")
        for rel, text in {INVENTORY: STOCK, OWNED: STOCK, LIST: "[]", BANK: "bank", OTHER: "other"}.items():
            self.put(self.romfs / rel, text)
        self.put(self.game / "game" / "romfs_list.tsv",
                 "".join(f"{(self.romfs / rel).stat().st_size}\t0\t/{rel}\r\n" for rel in (*extras.SHARED, OTHER)))
        self.put(self.game / "mlb.exe", "MZ")
        self.put(self.game / "mlb.cfg", "# settings\nMLB_SAMPLER=off\n")
        self.record(release=VERSION, steps={})
        self.settings = dataclasses.replace(config.Settings(), game=self.game, setup=self.setup_dir,
                                            build_out=self.tmp / "build", state=self.tmp / "state",
                                            mods=self.tmp / "mods")
        self.settings.mods.mkdir()
        self.lines, self.bar = [], progress.Progress(1)
        self.games, self.programs = [], []
        for name, answer in (("running_games", lambda: self.games),
                             ("running_programs", lambda names: [p for p in self.programs if p["name"] in names])):
            patch = mock.patch.object(procs, name, answer)
            patch.start()
            self.addCleanup(patch.stop)
        room = mock.patch.object(fastball, "_drive", lambda path: ("C:", self.free))
        room.start()
        self.addCleanup(room.stop)
        self.free = 100 << 30
        fastball.begin()
        self.addCleanup(fastball.begin)
        packs.forget_hashes()

    # -- the fake game and setup ---------------------------------------------------------------------------------------
    @staticmethod
    def put(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def record(self, **doc) -> None:
        self.put(self.game / "fastball-install.json", json.dumps(doc))

    def cfg(self, *lines) -> None:
        self.put(self.game / "mlb.cfg", "\n".join(["# settings", *lines]) + "\n")

    def items(self, listed: int, owned: int) -> None:
        for rel, count in ((INVENTORY, listed), (OWNED, owned)):
            block = "<!-- rtts-equipment start -->" + "<item id='8'/>" * count + "<!-- rtts-equipment end -->"
            self.put(self.romfs / rel, STOCK.replace("\t</items>", block + "\t</items>") if listed else STOCK)

    def originals(self) -> None:
        """The game's own files, which the equipment tool keeps beside those it changed."""
        for rel in extras.SHARED:
            self.put(self.romfs / (rel + ".orig"), {LIST: "[]", BANK: "bank"}.get(rel, STOCK))

    def server(self) -> None:
        for name in ("server.py", "ddbridge.py"):
            self.put(self.game / "packages" / name, "")

    def runs(self, name: str = "runs.txt") -> list:
        """The arguments of each run of the installer after --dest, or of the equipment tool ("tool-runs.txt")."""
        path = self.setup_dir / name
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def forget_runs(self) -> None:
        for name in ("runs.txt", "tool-runs.txt"):
            (self.setup_dir / name).unlink(missing_ok=True)

    def snapshot(self) -> dict:
        return {p.relative_to(self.tmp).as_posix(): p.read_bytes() for p in self.tmp.rglob("*")
                if p.is_file() and "__pycache__" not in p.parts}

    # -- what is tested ------------------------------------------------------------------------------------------------
    def state(self) -> tuple:
        found = extras.state(self.settings)
        return found["equipment"], found["diamond_dynasty"]

    def change(self, equipment: str, dd: bool) -> list:
        return extras.change(self.settings, equipment, dd, self.lines.append, self.bar)

    def refused(self, call, *text, kind=extras.ExtrasError) -> str:
        with self.assertRaises(kind) as caught:
            call()
        for part in text:
            self.assertIn(part, str(caught.exception))
        return str(caught.exception)

    def saved(self) -> bool:
        return config.load(self.settings.state / "settings.json").keep_equipment_unlocked


class StateTests(ExtrasFixture):
    def test_each_combination(self):
        on = ("MLB_OFFLINE_PACKAGES=1", "MLB_DIAMOND_DYNASTY=1")
        self.server()
        for listed, owned, cfg, want in ((0, 0, (), ("game", False)), (3, 3, (), ("owned", False)),
                                         (3, 0, on[:1], ("packs", False)), (3, 3, on, ("owned", True)),
                                         (3, 0, on, ("packs", True)), (3, 3, on[:1], ("owned", False))):
            with self.subTest(want=want, cfg=cfg):
                self.items(listed, owned)
                self.cfg(*cfg)
                self.assertEqual(extras.state(self.settings),
                                 {"equipment": want[0], "diamond_dynasty": want[1], "cannot": None,
                                  "unlocks_at_play": False, "unfinished": False})

    def test_items_that_the_next_play_unlocks(self):
        # the equipment is still what the files say; that it will not stay so is said beside it
        self.settings.keep_equipment_unlocked = True
        self.server()
        for listed, owned, cfg, want in ((0, 0, (), ("game", True)), (3, 0, (), ("game", True)),
                                         (3, 0, ("MLB_OFFLINE_PACKAGES=1",), ("packs", True)), (3, 3, (), ("owned", False))):
            with self.subTest(want=want, listed=listed):
                self.items(listed, owned)
                self.cfg(*cfg)
                found = extras.state(self.settings)
                self.assertEqual((found["equipment"], found["unlocks_at_play"]), want)

    def test_listed_items_that_nothing_hands_out(self):
        # locked without the packages: for the player that is as the game has it, and "packs" stays to be chosen
        self.items(3, 0)
        self.assertEqual(self.state(), ("game", False))
        self.assertTrue(extras.state(self.settings)["unfinished"])

    def test_what_a_stopped_change_leaves(self):
        """"As the game has it" is only true without the items and without the packages."""
        self.server()
        self.cfg("MLB_OFFLINE_PACKAGES=1", "MLB_DIAMOND_DYNASTY=1")   # stopped after the equipment was taken out
        found = extras.state(self.settings)
        self.assertEqual((found["equipment"], found["diamond_dynasty"], found["unfinished"]), ("game", True, True))
        self.cfg("MLB_OFFLINE_PACKAGES=0")
        self.assertTrue(extras.state(self.settings)["unfinished"])   # the setup still has them on
        self.cfg()
        self.assertFalse(extras.state(self.settings)["unfinished"])
        self.items(3, 3)
        self.assertFalse(extras.state(self.settings)["unfinished"])

    def test_a_changed_mlb_cfg(self):
        self.server()
        self.items(3, 0)
        for line, dd in (("MLB_DIAMOND_DYNASTY=1", True), ("MLB_DIAMOND_DYNASTY=0", False),   # 0: from the F1 menu
                         ("  totk_diamond_dynasty = 1  # mine", True), ("DIAMOND_DYNASTY=1", True),
                         ("#MLB_DIAMOND_DYNASTY=1", False), ("MLB_DIAMOND_DYNASTY=", False),
                         ("MLB_DIAMOND_DYNASTY=0\nMLB_DIAMOND_DYNASTY=1", True), ("MLB_DD_MAX_STUBS=1", False)):
            with self.subTest(line=line):
                self.cfg("MLB_OFFLINE_PACKAGES=1", line)
                self.assertEqual(self.state(), ("packs", dd))
        self.cfg("MLB_OFFLINE_PACKAGES=0", "MLB_DIAMOND_DYNASTY=1")   # Diamond Dynasty runs on the packages
        self.assertEqual(self.state(), ("game", False))
        (self.game / "mlb.cfg").unlink()
        self.assertEqual(self.state(), ("game", False))

    def test_the_servers_files_are_gone(self):
        self.items(3, 0)
        self.cfg("MLB_OFFLINE_PACKAGES=1", "MLB_DIAMOND_DYNASTY=1")
        self.assertEqual(self.state(), ("game", False))

    def test_diamond_dynastys_own_items_do_not_count(self):
        # its server adds a block of its own to the item catalog at each start of the game
        self.items(3, 3)
        text = (self.romfs / INVENTORY).read_text()
        self.put(self.romfs / INVENTORY, text.replace("\t</items>", "<!-- diamond-dynasty-equipment start --><item/>"
                                                      "<item/><!-- diamond-dynasty-equipment end -->\t</items>"))
        self.assertEqual(self.state(), ("owned", False))

    def test_a_missing_record(self):
        self.items(3, 3)
        (self.game / "fastball-install.json").unlink()
        found = extras.state(self.settings)
        self.assertEqual(found["equipment"], "owned")
        self.assertIn("did not install the game", found["cannot"])
        self.put(self.game / "mlbts-install.json", json.dumps({"release": VERSION, "steps": {}}))   # its older name
        self.assertIsNone(extras.state(self.settings)["cannot"])

    def test_what_makes_a_change_impossible(self):
        def cannot(**changes) -> str:
            found = extras.state(dataclasses.replace(self.settings, **changes))
            self.assertEqual((found["equipment"], found["diamond_dynasty"]), ("game", False))
            return found["cannot"] or ""
        self.assertIn("SETTINGS", cannot(setup=None))
        self.assertIn("nowhere", cannot(setup=self.tmp / "nowhere"))
        self.assertIn("no game", cannot(game=self.tmp / "nowhere"))
        self.record(release="0.2.1+1234567", steps={})
        self.assertIn("0.2.1+1234567", cannot())
        self.record(release=None, steps={})   # a first install that did not end
        self.assertIn("not finished", cannot())
        self.put(self.game / "fastball-install.json", "[")
        self.assertIn("not finished", cannot())
        self.record(release=VERSION, steps={})
        self.assertEqual(cannot(), "")
        (self.setup_dir / "tools" / "packages" / "ddbridge.py").unlink()   # Fastball before 0.2.2
        self.assertIn("0.2.2", cannot())
        (self.setup_dir / "bin" / "ninja.exe").unlink()
        self.assertIn("not a complete", cannot())
        (self.setup_dir / ".git").mkdir()
        self.assertIn("source code", cannot())

    def test_it_reads_a_file_again_only_when_it_changed(self):
        self.items(3, 0)
        self.settings.setup = None   # its VERSION, a few bytes, is read each time
        for path in filter(Path.is_file, list(self.game.rglob("*"))):   # as files are that nobody has just written
            os.utime(path, ns=(path.stat().st_mtime_ns - 5 * extras.NEW,) * 2)
        self.state()
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("read again")):
            self.assertEqual(self.state(), ("game", False))
        self.items(3, 3)
        self.assertEqual(self.state(), ("owned", False))

    def test_it_starts_no_program(self):
        with mock.patch("subprocess.Popen", side_effect=AssertionError("started a program")):
            self.state()

    def test_a_file_that_is_held_keeps_its_last_answer(self):
        self.items(3, 3)
        self.assertEqual(self.state(), ("owned", False))
        self.items(3, 0)
        with mock.patch.object(Path, "read_text", side_effect=PermissionError("held")):
            self.assertEqual(self.state(), ("owned", False))
        self.assertEqual(self.state(), ("game", False))


class OptionsTests(unittest.TestCase):
    def test_the_five_rows(self):
        for choice, want in (("game", False), ["--no-equipment"]), \
                (("owned", False), ["--no-diamond-dynasty", "--no-packages", "--equipment"]), \
                (("packs", False), ["--no-diamond-dynasty", "--packages"]), \
                (("owned", True), ["--diamond-dynasty"]), (("packs", True), ["--diamond-dynasty"]):
            with self.subTest(choice=choice):
                self.assertEqual(extras.options(*choice), want)
                self.assertTrue(set(want) <= set(fastball.OPTIONS))

    def test_what_is_not_possible(self):
        with self.assertRaises(extras.ExtrasError) as caught:
            extras.options("game", True)
        self.assertIn("Diamond Dynasty", str(caught.exception))
        for bad in ("", "all", None, True):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                extras.options(bad, False)


class ChangeTests(ExtrasFixture):
    def test_every_change_from_every_state(self):
        for start in FIVE:
            for goal in FIVE:
                if goal == start:
                    continue
                with self.subTest(start=start, goal=goal):
                    if self.state() != start:
                        self.change(*start)
                    self.assertEqual(self.state(), start)
                    self.forget_runs()
                    self.assertEqual(self.change(*goal), [])
                    self.assertEqual(self.state(), goal)
                    self.assertEqual(self.runs(), [extras.options(*goal)])
                    self.assertIs(self.saved(), goal == ("owned", True))
                    self.assertIs(self.settings.keep_equipment_unlocked, goal == ("owned", True))

    def test_the_equipment_tool_after_diamond_dynasty(self):
        self.change("owned", True)
        game = str(self.game)
        self.assertEqual(self.runs("tool-runs.txt"), [["install", "--game", game, "--no-own"],   # the setup's own step
                                                      ["install", "--game", game]])
        self.forget_runs()
        self.change("packs", True)   # the setup has nothing to do: it does not know the items were unlocked
        self.assertEqual(self.runs("tool-runs.txt"), [["install", "--no-own", "--game", game]])

    def test_an_unlocked_equipment_is_locked_when_the_packages_stay(self):
        # the setup's equipment step has the same key as before Diamond Dynasty went off, so it skips it
        self.change("owned", True)
        self.change("packs", False)
        self.assertEqual(self.state(), ("packs", False))

    def test_an_unchanged_choice_starts_nothing(self):
        self.change("packs", False)
        self.forget_runs()
        before = self.snapshot()
        self.games = [{"pid": 8, "exe": str(self.game / "mlb.exe")}]
        self.assertEqual(self.change("packs", False), [])
        self.assertEqual((self.runs(), self.snapshot()), ([], before))

    def test_an_unchanged_choice_is_still_remembered(self):
        # Diamond Dynasty is on and the All Equipment mod unlocked the items: only the setting is missing
        self.change("owned", True)
        self.settings.keep_equipment_unlocked = False
        self.forget_runs()
        self.change("owned", True)
        self.assertTrue(self.saved())
        self.assertEqual(self.runs(), [])

    def test_the_present_state_chosen_while_the_next_play_would_unlock_it(self):
        """The player does not want the items unlocked after all: nothing in the game has to change for that."""
        for start in (("game", False), ("packs", False), ("packs", True)):
            with self.subTest(start):
                if self.state() != start:
                    self.change(*start)
                self.settings.keep_equipment_unlocked = True
                self.forget_runs()
                self.assertEqual(self.change(*start), [])
                self.assertFalse(self.saved())
                self.assertFalse(extras.state(self.settings)["unlocks_at_play"])
                self.assertEqual((self.state(), self.runs(), self.runs("tool-runs.txt")), (start, [], []))

    def test_everything_unlocked_is_kept_when_nothing_has_to_change(self):
        # the All Equipment mod's player, with Fastball's own options off
        self.items(3, 3)
        self.settings.keep_equipment_unlocked = True
        self.change("owned", False)
        self.assertTrue(self.settings.keep_equipment_unlocked)
        self.assertEqual(self.runs(), [])

    def test_unlocked_at_once_instead_of_at_play(self):
        self.settings.keep_equipment_unlocked = True
        self.assertEqual(self.change("owned", False), [])
        self.assertEqual(self.state(), ("owned", False))
        self.assertFalse(self.saved())   # Fastball's own option has it now

    def test_the_games_own_equipment_with_diamond_dynasty_is_refused(self):
        self.refused(lambda: self.change("game", True), "Diamond Dynasty")
        self.assertEqual(self.runs(), [])

    def test_turned_off_in_the_games_menu_and_on_again_here(self):
        self.change("packs", True)
        path = self.game / "mlb.cfg"
        path.write_bytes(path.read_bytes().replace(b"MLB_DIAMOND_DYNASTY=1", b"MLB_DIAMOND_DYNASTY=0")
                         + "MLB_NICKNAME=Jos\u00e9\r\n".encode("utf-8"))
        self.assertEqual(self.state(), ("packs", False))
        self.change("packs", True)   # the setup skips it: for the setup it was on all the time
        self.assertEqual(self.state(), ("packs", True))
        text = path.read_bytes().decode("utf-8")
        self.assertIn("MLB_NICKNAME=Jos\u00e9\r\n", text)
        self.assertEqual(text.count("DIAMOND_DYNASTY"), 1)

    def test_nothing_starts_while_something_is_in_the_way(self):
        before = self.snapshot()
        self.games = [{"pid": 8, "exe": str(self.game / "mlb.exe")}]
        self.refused(lambda: self.change("owned", False), "close the game")
        self.games = []
        self.programs = [{"pid": 9, "name": "pythonw.exe", "exe": str(self.setup_dir / "python" / "pythonw.exe")}]
        self.refused(lambda: self.change("owned", False), "Fastball's window")
        self.programs = []
        self.settings.setup = None
        self.refused(lambda: self.change("owned", False), "SETTINGS")
        self.assertEqual(self.snapshot(), before)

    def test_the_setups_warnings_come_back(self):
        self.put(self.setup_dir / "fake-dd.py", 'say("warning", text="some downloads failed (card pictures).")')
        self.assertEqual(self.change("packs", True), ["some downloads failed (card pictures)."])

    def test_a_choice_that_cannot_be_saved_is_a_warning(self):
        with mock.patch.object(config, "save", side_effect=PermissionError("held")):
            said = self.change("owned", True)
        self.assertEqual(len(said), 1)
        self.assertIn("held", said[0])
        self.assertEqual(self.state(), ("owned", True))

    def test_the_settings_file_can_be_named(self):
        path = self.tmp / "elsewhere" / "settings.json"
        extras.change(self.settings, "owned", True, self.lines.append, self.bar, settings_path=path)
        self.assertTrue(config.load(path).keep_equipment_unlocked)

    # -- failures ------------------------------------------------------------------------------------------------------
    def test_a_failed_rebuild(self):
        self.put(self.setup_dir / "fake-dd.py", 'say("error", text="The card list could not be downloaded.");'
                                                'say("end", result="failed"); sys.exit(1)')
        for keep in (False, True):
            with self.subTest(keep=keep):
                self.settings.keep_equipment_unlocked = keep
                self.change("owned", False)
                self.settings.keep_equipment_unlocked = keep
                said = self.refused(lambda: self.change("owned", True), "The card list could not be downloaded.")
                # the setup had locked the items before it failed: they are unlocked again, and stay so
                self.assertEqual(self.state(), ("owned", False))
                self.assertTrue(self.settings.keep_equipment_unlocked)
                self.assertTrue(self.saved())
                self.assertNotIn("For now", said)
        (self.setup_dir / "fake-dd.py").unlink()
        self.change("owned", True)   # the next try goes on
        self.assertEqual(self.state(), ("owned", True))

    def test_a_failure_that_leaves_the_items_locked(self):
        """The items were unlocked, and the tool that would unlock them again fails too: the next PLAY does it."""
        self.change("owned", False)
        self.put(self.setup_dir / "fake-dd.py", 'say("error", text="No connection."); (ROOT / "tool-fails").write_text("");'
                                                'say("end", result="failed"); sys.exit(1)')
        self.refused(lambda: self.change("owned", True), "No connection.",
                     "For now the equipment is earned from packs, until the next PLAY unlocks it.")
        self.assertTrue(self.saved())
        self.assertTrue(extras.state(self.settings)["unlocks_at_play"])

    def test_a_failure_on_the_way_to_earned_items_unlocks_nothing(self):
        self.change("owned", False)
        self.put(self.setup_dir / "fake-dd.py", 'say("error", text="No connection."); say("end", result="failed"); sys.exit(1)')
        self.refused(lambda: self.change("packs", True), "No connection.", "For now the equipment is earned from packs.")
        self.assertFalse(self.settings.keep_equipment_unlocked)

    def test_stop_during_the_download(self):
        self.change("owned", False)
        self.put(self.setup_dir / "fake-dd.py", '''
content = dest / "packages" / "content"
content.mkdir(exist_ok=True)
(content / "one.webp").write_text("picture")
say("progress", text="Downloading the card pictures (about half an hour the first time)")
time.sleep(60)''')
        told = threading.Event()
        tell = self.bar.tell

        def stopper():
            told.wait(30)
            fastball.stop()
        thread = threading.Thread(target=stopper)
        thread.start()
        with mock.patch.object(self.bar, "tell", lambda text, done=None, total=None: (
                tell(text, done, total), "card pictures" in text and told.set())):
            self.refused(lambda: self.change("owned", True), "stopped", "kept", kind=extras.Stopped)
        thread.join()
        self.assertTrue((self.game / "packages" / "content" / "one.webp").exists())
        self.assertEqual(self.state(), ("owned", False))   # as before the change
        self.assertTrue(self.saved())

    def test_stop_between_the_setup_and_the_equipment_tool(self):
        real = fastball.rebuild

        def rebuild(*args, **kwargs):
            said = real(*args, **kwargs)
            fastball.stop()
            return said
        with mock.patch.object(fastball, "rebuild", rebuild):
            self.refused(lambda: self.change("owned", True), "stopped", kind=extras.Stopped)
        self.assertEqual(self.state(), ("packs", True))
        self.assertFalse(self.settings.keep_equipment_unlocked)
        self.change("owned", True)   # an earlier stop does not count for the next change
        self.assertEqual(self.state(), ("owned", True))

    def test_a_stop_from_before_the_change_began_counts(self):
        # begin() forgets every earlier fastball.stop(), so the caller's own answer is asked after it
        fastball.stop()
        before = self.snapshot()
        self.refused(lambda: extras.change(self.settings, "owned", True, self.lines.append, self.bar,
                                           stopping=lambda: True), "stopped", kind=extras.Stopped)
        self.assertEqual(self.snapshot(), before)

    def test_a_failed_equipment_tool_is_tried_again_at_play(self):
        self.change("packs", True)
        self.put(self.setup_dir / "tool-fails", "")
        self.refused(lambda: self.change("owned", True), "LIVE.TEX is in use",
                     "For now the equipment is earned from packs, until the next PLAY unlocks it.")
        self.assertEqual(self.state(), ("packs", True))
        self.assertTrue(self.saved())
        (self.setup_dir / "tool-fails").unlink()
        self.assertTrue(extras.put_back(self.settings, self.lines.append))
        self.assertEqual(self.state(), ("owned", True))

    def test_the_game_was_started_during_the_download(self):
        real = fastball.rebuild

        def rebuild(*args, **kwargs):
            said = real(*args, **kwargs)
            self.games = [{"pid": 8, "exe": str(self.game / "mlb.exe")}]
            return said
        with mock.patch.object(fastball, "rebuild", rebuild):
            self.refused(lambda: self.change("owned", True), "close the game")
        self.assertEqual(len(self.runs("tool-runs.txt")), 1)   # the setup's own, not ours beside the game

    def test_a_setup_that_ends_well_without_the_change(self):
        self.put(self.setup_dir / "fake.py", 'installed(); say("end", result="ok")')
        self.refused(lambda: self.change("packs", False), "Fastball's setup")

    # -- what a stop between two steps leaves --------------------------------------------------------------------------
    def test_a_half_taken_out_equipment_can_be_finished(self):
        self.change("packs", True)
        self.originals()
        self.items(0, 0)   # stopped after the equipment step: the packages and Diamond Dynasty are still on
        self.assertEqual(self.state(), ("game", True))
        self.forget_runs()
        self.assertEqual(self.change("game", False), [])
        self.assertEqual(self.runs(), [["--no-equipment"]])
        self.assertEqual((self.state(), extras.state(self.settings)["unfinished"]), (("game", False), False))

    def test_items_that_nothing_hands_out_can_be_taken_out(self):
        self.originals()
        self.items(3, 0)
        self.change("game", False)
        self.assertEqual((self.romfs / INVENTORY).read_bytes().decode(), STOCK)
        self.assertFalse(extras.state(self.settings)["unfinished"])

    def test_packages_that_are_off_in_mlb_cfg_are_taken_out_too(self):
        # the setup takes a 0 for "not installed", would leave the folder and bring the packages back at an update
        self.change("packs", False)
        self.cfg("MLB_OFFLINE_PACKAGES=0")
        self.change("game", False)
        self.assertFalse((self.game / "packages" / "server.py").exists())
        self.assertFalse(extras.state(self.settings)["unfinished"])

    # -- the progress bar ----------------------------------------------------------------------------------------------
    def test_the_steps_and_the_counts_of_the_log(self):
        self.put(self.setup_dir / "fake-dd.py", '''
def stage(text, line, wait=1.5):
    say("progress", text=text)
    with open(log, "a") as f:
        f.write("[     1.0] " + text + "\\n[     1.0] run: python.exe\\n[     1.1]   " + line + "\\n")
    time.sleep(wait)
stage("Downloading the Diamond Dynasty card list (mlb26.theshow.com)", "import: page 2/5")
stage("Downloading the card pictures (about half an hour the first time)", "import: pictures 7/9 77 bytes")
stage("Adding the picture library (Pillow, from PyPI)", "Pillow already present (13.0.0)", 0)
stage("Packing the card pictures for the game", "packed 250/300")
stage("Downloading the equipment and unlockables lists", "stadium: page 1 of 2, 25 items")
''')
        seen, bar = [], self.bar
        real = bar.tell

        def tell(text, done=None, total=None):
            real(text, done, total)
            snap = bar.snapshot()
            seen.append((snap["step"], snap["steps"], snap["title"], text, done, total))
        with mock.patch.object(bar, "tell", tell):
            self.change("owned", True)
        for want in ((2, 6, "Downloading the card list", "Reading the card list", 2, 5),
                     (3, 6, "Downloading the card pictures", "Downloading card pictures", 7, 9),
                     (4, 6, "Packing the card pictures", "Packing the card pictures", 250, 300),
                     (5, 6, "Getting the equipment and unlockables", "Reading the list of stadiums", 1, 2),
                     (6, 6, "Unlocking the equipment", "Making the item pictures", 2, 3)):
            self.assertIn(want, seen)
        self.assertEqual(seen[0][:3], (1, 6, "Changing the game's files"))
        self.assertEqual([row[0] for row in seen], sorted(row[0] for row in seen))
        self.assertFalse([t for t in threading.enumerate() if "Follower" in str(getattr(t, "_target", ""))])

    def test_the_steps_without_a_download(self):
        self.change("owned", False)
        snap = self.bar.snapshot()
        self.assertEqual((snap["step"], snap["steps"], snap["title"]), (1, 1, "Changing the game's files"))


class BuildTests(ExtrasFixture):
    """PLAY with a code mod on starts the exe in the build folder, which reads the mlb.cfg and packages beside it."""

    def setUp(self):
        super().setUp()
        self.settings.always_combined_exe = True
        self.put(self.settings.build_out / "mlb.exe", "MZ")
        self.stage()

    def stage(self) -> None:
        """What PLAY does before it starts that exe."""
        builder.stage_runtime(self.settings, self.lines.append)

    def build_cfg(self, *lines) -> None:
        self.put(self.settings.build_out / "mlb.cfg", "\n".join(["# my build", *lines]) + "\n")

    def runs_with(self) -> tuple:
        """(whether that exe starts the packages, whether it starts Diamond Dynasty)."""
        found = extras._settings((self.settings.build_out / "mlb.cfg").read_text(encoding="utf-8"))
        server = (self.settings.build_out / "packages" / "server.py").is_file()
        return tuple(server and found.get(key, "") not in ("", "0") for key in (extras.PACKAGES, extras.DYNASTY))

    def test_every_change_reaches_the_game_that_play_starts(self):
        for start in FIVE:
            for goal in FIVE:
                if goal == start:
                    continue
                with self.subTest(start=start, goal=goal):
                    if self.state() != start:
                        self.change(*start)
                    self.stage()
                    self.assertEqual(self.state(), start)
                    self.change(*goal)
                    self.assertEqual(self.state(), goal)
                    self.stage()
                    self.assertEqual(self.state(), goal)
                    self.assertEqual(self.runs_with(), (goal[0] == "packs" or goal[1], goal[1]))

    def test_the_other_lines_stay(self):
        self.build_cfg("MLB_NICKNAME=Jos\u00e9", "MLB_OFFLINE_PACKAGES=1  # mine")
        self.change("owned", False)
        text = (self.settings.build_out / "mlb.cfg").read_text(encoding="utf-8")
        self.assertEqual(text, "# my build\nMLB_NICKNAME=Jos\u00e9\n")

    def test_the_games_menu_writes_the_builds_file(self):
        self.change("packs", True)
        self.stage()
        self.build_cfg("MLB_OFFLINE_PACKAGES=1", "MLB_DIAMOND_DYNASTY=0")
        self.assertEqual(self.state(), ("packs", False))
        self.settings.always_combined_exe = False   # the game's own exe reads the game's file
        self.assertEqual(self.state(), ("packs", True))
        self.settings.always_combined_exe = True
        self.change("packs", True)
        self.assertEqual(self.state(), ("packs", True))
        self.assertEqual(self.runs_with(), (True, True))

    def test_off_in_both_files_and_on_again(self):
        self.change("packs", True)
        self.stage()
        for path in (self.game / "mlb.cfg", self.settings.build_out / "mlb.cfg"):
            path.write_bytes(path.read_bytes().replace(b"DIAMOND_DYNASTY=1", b"DIAMOND_DYNASTY=0"))
        self.assertEqual(self.state(), ("packs", False))
        self.change("packs", True)
        self.assertEqual((self.state(), self.runs_with()), (("packs", True), (True, True)))

    def test_a_setting_only_the_games_file_has_comes_over_at_play(self):
        self.change("packs", False)
        self.build_cfg()
        self.assertEqual(self.state(), ("packs", False))
        self.stage()
        self.assertEqual(self.runs_with(), (True, False))

    def test_turned_off_in_fastballs_window(self):
        """That changes the game folder only: the build keeps its packages, and the page says what PLAY starts."""
        self.change("packs", True)
        self.stage()
        shutil.rmtree(self.game / "packages")
        self.cfg()
        self.assertEqual((self.state(), self.runs_with()), (("packs", True), (True, True)))
        self.change("packs", False)
        self.stage()
        self.assertEqual((self.state(), self.runs_with()), (("packs", False), (True, False)))

    def test_a_failed_change(self):
        self.put(self.setup_dir / "fake-dd.py", 'say("error", text="No connection."); say("end", result="failed"); sys.exit(1)')
        self.build_cfg("MLB_OFFLINE_PACKAGES=0", "MLB_DIAMOND_DYNASTY=0")
        self.refused(lambda: self.change("packs", True), "No connection.", "For now the equipment is earned from packs.")
        self.stage()
        self.assertEqual((self.state(), self.runs_with()), (("packs", False), (True, False)))

    def test_without_a_build_no_file_is_made(self):
        (self.settings.build_out / "mlb.cfg").unlink()
        self.change("packs", False)
        self.assertFalse((self.settings.build_out / "mlb.cfg").exists())
        self.assertEqual(self.state(), ("packs", False))

    def test_mods_that_cannot_be_read(self):
        self.settings.always_combined_exe = False
        self.put(self.settings.mods / "broken" / "mod.json", "{")
        self.assertEqual(self.state(), ("game", False))   # the game's own file, and no error


    def test_off_leaves_no_line_that_outlives_a_later_choice_in_fastballs_window(self):
        for start, goal in ((("packs", True), ("game", False)), (("owned", True), ("owned", False)),
                            (("packs", True), ("packs", False))):
            with self.subTest(start=start, goal=goal):
                self.build_cfg("MLB_NICKNAME=Jo")
                if self.state() != start:
                    self.change(*start)
                self.stage()
                self.change(*goal)
                text = (self.settings.build_out / "mlb.cfg").read_text(encoding="utf-8")
                self.assertNotIn("DIAMOND_DYNASTY", text)
                self.assertEqual("OFFLINE_PACKAGES" in text, goal[0] == "packs")
                self.stage()
                self.window("--diamond-dynasty")
                self.stage()
                self.assertEqual((self.state(), self.runs_with()), (("packs", True), (True, True)))

    def window(self, *options) -> None:
        """A run of the setup from Fastball's own window."""
        fastball.rebuild(self.settings, self.lines.append, lambda *_told: None, options)

    def test_the_lines_go_with_their_comments_and_nothing_else(self):
        note = "# Road to the Show's Packages without a connection (the setup's option; see packages/README.md)"
        self.change("packs", True)
        self.build_cfg("MLB_NICKNAME=Jo", "# my own words", note, "MLB_OFFLINE_PACKAGES=1", "", note,
                       "TOTK_DIAMOND_DYNASTY=1", "MLB_SAMPLER=off", "", extras.CFG_NOTE.decode(), "DIAMOND_DYNASTY=0")
        self.change("game", False)
        self.assertEqual((self.settings.build_out / "mlb.cfg").read_text(encoding="utf-8"),
                         "# my build\nMLB_NICKNAME=Jo\n# my own words\n\nMLB_SAMPLER=off\n")

    def test_a_file_without_the_lines_is_not_written(self):
        path = self.settings.build_out / "mlb.cfg"
        self.build_cfg("MLB_NICKNAME=Jo")
        before = path.stat().st_mtime_ns
        self.change("owned", False)
        self.assertEqual(path.stat().st_mtime_ns, before)
        self.assertEqual([p.name for p in path.parent.glob("mlb.cfg*")], ["mlb.cfg"])

    def test_a_failed_change_leaves_what_the_game_menu_paused_paused(self):
        """The setup needs a 1 to take the packages out. When it fails the player's 0 is back, and it is not copied to the
        build, where it would outlive a later choice in Fastball's window."""
        for build in (True, False):
            with self.subTest(build=build):
                self.settings.always_combined_exe = build
                self.change("packs", False)
                self.build_cfg()
                self.cfg("MLB_OFFLINE_PACKAGES=0")
                with mock.patch.object(fastball, "rebuild", side_effect=fastball.FastballError("Disk full.")):
                    self.refused(lambda: self.change("owned", False), "Disk full.")
                self.assertIn("MLB_OFFLINE_PACKAGES=0", (self.game / "mlb.cfg").read_text())
                self.stage()
                self.assertFalse(extras._have(self.settings).packages)
                self.assertNotIn("OFFLINE_PACKAGES", (self.settings.build_out / "mlb.cfg").read_text())
                self.window("--no-packages")
                self.window("--packages")
                self.stage()
                self.assertEqual((self.state(), self.runs_with()), (("packs", False), (True, False)))

    def test_a_failed_change_leaves_the_builds_own_pause(self):
        self.change("packs", False)
        self.build_cfg("MLB_OFFLINE_PACKAGES=0  # mine")
        with mock.patch.object(fastball, "rebuild", side_effect=fastball.FastballError("Disk full.")):
            self.refused(lambda: self.change("owned", False), "Disk full.")
        self.assertIn("MLB_OFFLINE_PACKAGES=0  # mine\n", (self.settings.build_out / "mlb.cfg").read_text())
        self.stage()
        self.assertFalse(extras._have(self.settings).packages)


class ReadAgainTests(ExtrasFixture):
    def test_a_file_changed_twice_within_one_clock_step_is_read_again(self):
        """Windows can give two quick writes the same time, and 1 and 0 are the same size (seen on GitHub's PCs)."""
        path = self.game / "mlb.cfg"
        self.cfg("MLB_OFFLINE_PACKAGES=1")
        then = path.stat().st_mtime_ns
        self.assertEqual(extras._read(path, extras._settings), {"OFFLINE_PACKAGES": "1"})
        self.cfg("MLB_OFFLINE_PACKAGES=0")
        os.utime(path, ns=(then, then))
        self.assertEqual(extras._read(path, extras._settings), {"OFFLINE_PACKAGES": "0"})

    def test_a_file_that_is_no_longer_new_is_read_once(self):
        path, reads = self.game / "mlb.cfg", []
        then = path.stat().st_mtime_ns - 5 * extras.NEW
        os.utime(path, ns=(then, then))
        for _ in range(3):
            extras._read(path, reads.append)
        self.assertEqual(len(reads), 1)


class CardServerTests(ExtrasFixture):
    """Fastball's card server reads the mlb.cfg beside the folder of the saves, whichever exe PLAY starts."""

    def tell(self, profile: Path, exe: Path | None = None) -> str:
        return extras.tell_server(self.settings, exe or self.settings.build_out / "mlb.exe", profile, self.lines.append)

    def read(self, path: Path) -> dict:
        return extras._settings(path.read_text(encoding="utf-8"))

    def test_saves_kept_elsewhere(self):
        self.cfg("MLB_DIAMOND_DYNASTY=1", "MLB_DD_MAX_STUBS=1")
        target = self.tmp / "saves" / "mlb.cfg"
        target.parent.mkdir()
        self.assertEqual(self.tell(self.tmp / "saves" / "mine", self.game / "mlb.exe"), "")
        self.assertEqual(self.read(target), {"DIAMOND_DYNASTY": "1", "DD_MAX_STUBS": "1"})
        self.cfg()   # off now: nothing old stays on there
        self.assertEqual(self.tell(self.tmp / "saves" / "mine", self.game / "mlb.exe"), "")
        self.assertEqual(self.read(target), {})

    def test_the_menu_of_the_game_with_mods(self):
        self.cfg("MLB_DIAMOND_DYNASTY=1", "MLB_DD_MAX_STUBS=0")
        self.put(self.settings.build_out / "mlb.cfg", "MLB_DIAMOND_DYNASTY=1\nMLB_DD_MAX_STUBS=1\nMLB_VSYNC=0\n")
        self.assertEqual(self.tell(self.game / "profile"), "")
        self.assertEqual(self.read(self.game / "mlb.cfg"), {"DIAMOND_DYNASTY": "1", "DD_MAX_STUBS": "1"})
        self.put(self.settings.build_out / "mlb.cfg", "MLB_DIAMOND_DYNASTY=0\n")   # off in that menu
        self.assertEqual(self.tell(self.game / "profile"), "")
        self.assertEqual(self.read(self.game / "mlb.cfg")["DIAMOND_DYNASTY"], "0")

    def test_nothing_to_tell(self):
        self.cfg("MLB_DIAMOND_DYNASTY=1")
        self.put(self.settings.build_out / "mlb.cfg", "MLB_DIAMOND_DYNASTY=1\n")
        (self.tmp / "saves").mkdir()
        before = self.snapshot()
        self.assertEqual(self.tell(self.game / "profile", self.game / "mlb.exe"), "")   # the same file
        self.assertEqual(self.tell(self.game / "profile"), "")   # says so already
        self.put(self.settings.build_out / "mlb.cfg", "MLB_VSYNC=0\n")
        self.assertEqual(self.tell(self.tmp / "saves" / "mine"), "")   # off everywhere: no file made
        self.put(self.settings.build_out / "mlb.cfg", "MLB_DIAMOND_DYNASTY=1\n")
        self.assertEqual(self.snapshot(), before)

    def test_it_cannot_be_written(self):
        self.put(self.settings.build_out / "mlb.cfg", "MLB_DIAMOND_DYNASTY=1\n")
        before = self.snapshot()
        self.games = [{"pid": 7, "exe": str(self.game / "mlb.exe"), "name": "mlb.exe"}]
        self.assertIn("did not reach its card server", self.tell(self.game / "profile"))
        self.games = []
        self.assertIn("did not reach its card server", self.tell(self.tmp / "gone" / "mine"))   # no such folder
        self.assertEqual(self.snapshot(), before)


class CutShortTests(ExtrasFixture):
    """The PC is shut down, or the manager killed, while Diamond Dynasty downloads: the setup has locked the items in its
    first seconds, and nothing after it runs."""

    def test_the_next_manager_still_knows_that_the_items_were_unlocked(self):
        self.change("owned", False)
        self.put(self.setup_dir / "fake-dd.py", "pass")
        real = fastball.rebuild

        def killed(*args, **kwargs):
            real(*args, **kwargs)
            raise KeyboardInterrupt
        with mock.patch.object(fastball, "rebuild", killed), self.assertRaises(KeyboardInterrupt):
            self.change("owned", True)
        self.settings = config.load(self.settings.state / "settings.json")
        self.assertEqual(self.state()[0], "packs")
        self.assertTrue(extras.state(self.settings)["unlocks_at_play"])
        self.assertTrue(extras.put_back(self.settings, self.lines.append))
        self.assertEqual(self.state()[0], "owned")

    def test_not_for_items_that_were_not_unlocked(self):
        self.change("packs", False)
        with mock.patch.object(fastball, "rebuild", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.change("owned", True)
        self.assertFalse(self.settings.keep_equipment_unlocked)

    def test_a_setup_that_fails_at_once_leaves_the_setting_as_it_was(self):
        self.change("owned", False)
        with mock.patch.object(fastball, "rebuild", side_effect=fastball.FastballError("Disk full.")):
            self.refused(lambda: self.change("owned", True), "Disk full.")
        self.assertFalse(self.settings.keep_equipment_unlocked)
        self.assertFalse(self.saved())


class OriginalsTests(ExtrasFixture):
    """The equipment tool copies each game file it changes to .orig once, and trusts one that is there. A copy that was
    cut short would later go into the game, so the manager makes them itself, whole or not at all."""

    def kept(self) -> dict:
        return {rel: path.read_bytes().decode() for rel in extras.SHARED
                if (path := self.romfs / (rel + ".orig")).exists()}

    def test_they_are_made_before_the_setup_runs(self):
        real, seen = fastball.rebuild, []

        def rebuild(*args, **kwargs):
            seen.append(self.kept())
            return real(*args, **kwargs)
        told = []
        with mock.patch.object(fastball, "rebuild", rebuild), \
                mock.patch.object(self.bar, "tell", lambda *args: told.append(args)):
            self.change("packs", False)
        self.assertEqual(seen, [{INVENTORY: STOCK, OWNED: STOCK, LIST: "[]", BANK: "bank"}])
        self.assertIn("Keeping a copy of the game's own files (MB)", [args[0] for args in told])
        self.assertEqual([p for p in self.romfs.rglob("*") if "manager" in p.name], [])

    def test_not_for_the_games_own_equipment(self):
        self.originals()
        self.items(3, 0)
        (self.romfs / (BANK + ".orig")).unlink()
        self.change("game", False)
        self.assertEqual(self.kept(), {})

    def test_one_that_is_there_stays(self):
        self.put(self.romfs / (BANK + ".orig"), "the first copy")
        self.change("packs", False)
        self.assertEqual(self.kept()[BANK], "the first copy")

    def test_a_stop_during_the_copy(self):
        before = self.snapshot()

        def tell(text, *_count):
            if "Keeping" in text:
                fastball.stop()
        with mock.patch.object(self.bar, "tell", tell):
            self.refused(lambda: self.change("owned", False), "stopped", kind=extras.Stopped)
        self.assertEqual({k: v for k, v in self.snapshot().items() if not k.endswith(".orig")}, before)
        self.assertNotIn(BANK, self.kept())
        self.assertEqual(self.runs(), [])

    def test_a_copy_that_fails(self):
        with mock.patch.object(os, "fsync", side_effect=OSError(28, "No space left on device")):
            self.refused(lambda: self.change("owned", False), "No space left")
        self.assertEqual((self.kept(), self.runs()), ({}, []))
        self.assertEqual([p for p in self.romfs.rglob("*") if "manager" in p.name], [])

    def test_never_from_a_changed_file(self):
        self.items(3, 0)
        self.refused(lambda: self.change("owned", False), "INVENTORYDATA.XML", "original")
        self.assertEqual((self.kept(), self.runs()), ({}, []))
        self.items(0, 0)
        bank = bytearray(0x30 + 2 * 0x140)
        bank[:7], bank[0x14] = b"TX12NSW", 2
        bank[0x30 + 0x140:0x30 + 0x140 + 14] = b"RTTSMOD_EQ_123"
        (self.romfs / BANK).write_bytes(bank)
        self.refused(lambda: self.change("owned", False), "LIVE.TEX", "original")
        self.assertEqual((self.kept(), self.runs()), ({}, []))

    def test_the_equipment_list_beside_changed_items(self):
        # it has no mark of its own; the tool changes it before the item list and puts it back after that
        self.originals()
        self.items(3, 0)
        (self.romfs / (LIST + ".orig")).unlink()
        self.refused(lambda: self.change("owned", False), "MLBEQUIPMENT.JSON", "original")

    def test_no_room(self):
        self.free = 2 << 30
        said = self.refused(lambda: self.change("owned", False), "GB free on drive C:")
        self.assertIn("2.0 GB", said)
        self.assertEqual((self.kept(), self.runs()), ({}, []))
        self.originals()
        self.change("owned", False)   # nothing to copy: the setup looks at the room itself

    def test_play_makes_them_too(self):
        self.settings.keep_equipment_unlocked = True
        self.put(self.setup_dir / "tool-fails", "")
        self.refused(lambda: extras.put_back(self.settings, self.lines.append), "LIVE.TEX is in use")
        self.assertEqual(self.kept()[BANK], "bank")

    def test_what_an_update_has_to_copy(self):
        size = sum((self.romfs / rel).stat().st_size for rel in extras.SHARED)
        self.assertEqual(extras.copies_ahead(self.settings), 0)   # the setup has no equipment to add
        for step in ("equipment", "packages", "diamond_dynasty"):
            with self.subTest(step):
                self.record(release=VERSION, steps={step: {"installed": True}})
                self.assertEqual(extras.copies_ahead(self.settings), size)
        self.originals()
        self.assertEqual(extras.copies_ahead(self.settings), 0)
        for text in ("[", '{"steps": 3}', '{"steps": {"equipment": 1}}'):
            self.put(self.game / "fastball-install.json", text)
            self.assertEqual(extras.copies_ahead(self.settings), 0)


class PutBackTests(ExtrasFixture):
    def locked_again(self) -> None:
        """What an update of Fastball leaves: its equipment step ran and knows nothing of the choice."""
        self.change("owned", True)
        self.items(3, 0)
        self.forget_runs()

    def put_back(self) -> bool:
        return extras.put_back(self.settings, self.lines.append)

    def test_it_unlocks_the_items_again(self):
        self.locked_again()
        self.assertTrue(self.put_back())
        self.assertEqual(self.state(), ("owned", True))
        self.assertEqual(self.runs(), [])   # the setup's installer is not needed
        self.assertEqual(self.runs("tool-runs.txt"), [["install", "--game", str(self.game)]])
        self.assertFalse(self.put_back())   # nothing to do now
        self.assertEqual(len(self.runs("tool-runs.txt")), 1)

    def test_only_when_the_player_chose_it(self):
        self.locked_again()
        self.settings.keep_equipment_unlocked = False
        self.assertFalse(self.put_back())

    def test_with_the_packages_alone(self):
        # Diamond Dynasty taken out in Fastball's window: the packages lock the items just the same
        self.locked_again()
        self.cfg("MLB_OFFLINE_PACKAGES=1")
        self.assertTrue(self.put_back())
        self.assertEqual(self.state(), ("owned", False))

    def test_without_the_packages(self):
        self.locked_again()
        self.cfg()
        self.assertTrue(self.put_back())
        self.assertEqual(self.state(), ("owned", False))

    def test_the_all_equipment_mods_player_through_an_update(self):
        """All unlocked beside the packages, without Diamond Dynasty: what that mod left, and this page can't choose."""
        self.change("packs", False)
        extras._run_tool(self.settings, True, self.lines.append)
        self.settings.keep_equipment_unlocked = True
        self.assertEqual(self.state(), ("owned", False))
        self.change("owned", False)   # nothing to change, and the choice stays remembered
        self.assertTrue(self.settings.keep_equipment_unlocked)
        self.items(3, 0)   # an update of Fastball locked them
        self.assertTrue(self.put_back())
        self.assertEqual(self.state(), ("owned", False))
        self.change("packs", False)   # now the player wants to earn them
        self.assertFalse(self.saved())
        self.assertFalse(self.put_back())

    def test_also_while_the_games_menu_has_it_off(self):
        # the option is still on in Fastball's setup, which is what locks the items
        for lines in (("MLB_OFFLINE_PACKAGES=1", "MLB_DIAMOND_DYNASTY=0"), ("MLB_OFFLINE_PACKAGES=0",)):
            with self.subTest(lines):
                self.locked_again()
                self.cfg(*lines)
                self.assertTrue(self.put_back())

    def test_items_that_are_not_in_the_game(self):
        self.settings.keep_equipment_unlocked = True   # Fastball's options are off, so its setup never added them
        self.assertTrue(self.put_back())
        self.assertEqual(self.state(), ("owned", False))
        self.assertEqual((self.romfs / (INVENTORY + ".orig")).read_bytes().decode(), STOCK)
        self.assertFalse(self.put_back())

    def test_an_update_with_fastballs_options_off_takes_them_out(self):
        self.items(3, 3)   # what the All Equipment mod had added, which Fastball's setup knows nothing of
        self.originals()
        self.settings.keep_equipment_unlocked = True
        fastball.begin()
        fastball.rebuild(self.settings, self.lines.append, lambda *_args: None)
        self.assertEqual(self.state(), ("game", False))
        self.assertTrue(extras.state(self.settings)["unlocks_at_play"])
        self.assertTrue(self.put_back())
        self.assertEqual(self.state(), ("owned", False))

    def test_an_old_stop_does_not_count(self):
        self.locked_again()
        fastball.stop()
        self.assertTrue(self.put_back())

    def play(self) -> tuple:
        """PLAY with a game that ends at once: (the session's state, the equipment while the game ran, its line then)."""
        session, seen, said = launcher.Session(), [], []
        real = session.set
        session.set = lambda status, message, *args: (said.append((status, message)), real(status, message, *args))

        def run_game(_exe, _env, _settings, session):
            self.said = list(said)
            session.set("running", launcher.with_warning("The game is running (PID 5).", session))
            seen.append((self.state()[0], session.snapshot()["message"]))
            return 0
        with mock.patch.object(launcher, "_run_game", run_game):
            launcher.play(set(), self.settings, session)
        return session.snapshot(), *(seen[0] if seen else (None, None))

    def test_play_puts_the_unlocked_items_back(self):
        self.locked_again()
        after, equipment, line = self.play()
        self.assertEqual((equipment, line), ("owned", "The game is running (PID 5)."))
        unlocking = ("applying", "Unlocking the Road to the Show equipment ...")
        self.assertIn(unlocking, self.said)
        self.assertEqual((after["status"], after["message"]), ("idle", "The game has exited."))
        self.forget_runs()
        self.play()
        self.assertEqual(self.runs("tool-runs.txt"), [])
        self.assertNotIn(unlocking, self.said)

    def test_play_starts_with_a_warning_when_that_is_not_possible(self):
        self.locked_again()
        self.settings.setup = None
        after, equipment, line = self.play()
        warning = ("The Road to the Show equipment is still locked: Choose the Fastball setup folder in SETTINGS (Setup "
                   "folder) first; it makes these changes.")
        self.assertEqual((equipment, line), ("packs", f"The game is running (PID 5). {warning}"))
        self.assertEqual((after["status"], after["message"]), ("idle", f"The game has exited. {warning}"))
        self.settings.setup = self.setup_dir
        self.assertEqual(self.play()[0]["message"], "The game has exited.")   # the warning was for that PLAY

    def test_refusals(self):
        self.locked_again()
        self.games = [{"pid": 8, "exe": str(self.game / "mlb.exe")}]
        self.refused(self.put_back, "close the game")
        self.games = []
        self.settings.setup = None
        self.refused(self.put_back, "SETTINGS")
        self.assertEqual(self.runs("tool-runs.txt"), [])


class GameFileModsTests(ExtrasFixture):
    """Game-file mods that replace a file the equipment tool rewrites. Play runs the All Equipment mod's script first
    and then the layer, which goes on top; a mod already in the game has to come out before (layer.sync refuses a file that
    something else changed), and the next Play puts it back."""

    def setUp(self):
        super().setUp()
        for name, files in (("bank-mod", {BANK: "a mod's bank", LIST: "a mod's list"}),
                            ("other-mod", {OTHER: "a mod's other"})):
            self.put(self.settings.mods / name / "mod.json", json.dumps({"name": name}))
            for rel, text in files.items():
                self.put(self.settings.mods / name / "romfs" / rel, text)
        self.play()

    def play(self) -> None:
        """What launcher._apply_files does with the game files at PLAY."""
        all_mods, both = mods.load_all(self.settings), {"bank-mod", "other-mod"}
        applier.apply(applier.plan(both, all_mods, self.settings), all_mods, self.settings, self.lines.append,
                      selected=both)

    def game_text(self, rel: str) -> str:
        return (self.romfs / rel).read_bytes().decode("utf-8")

    def test_they_come_out_before_and_go_back_at_play(self):
        self.assertEqual(self.game_text(BANK), "a mod's bank")
        self.change("owned", True)
        self.assertEqual(self.state(), ("owned", True))
        self.assertEqual(self.game_text(BANK), "bank with equipment")
        self.assertEqual((self.romfs / (BANK + ".orig")).read_text(), "bank")   # never a mod's file as the original
        self.assertEqual(self.game_text(OTHER), "a mod's other")                # shares nothing: it stays
        self.assertIn("bank-mod", "\n".join(self.lines))
        self.play()
        self.assertEqual(self.game_text(BANK), "a mod's bank")
        self.assertEqual(self.state(), ("owned", True))
        self.change("game", False)
        self.assertEqual(self.game_text(BANK), "bank")
        self.play()
        self.assertEqual(self.game_text(BANK), "a mod's bank")

    def test_put_back_does_the_same(self):
        self.change("owned", True)
        self.items(3, 0)
        self.play()
        self.assertTrue(extras.put_back(self.settings, self.lines.append))
        self.assertEqual(self.game_text(BANK), "bank with equipment")
        self.play()
        self.assertEqual(self.game_text(BANK), "a mod's bank")

    def test_a_mod_that_replaces_the_list_of_owned_items(self):
        """The mod's list on top says nothing of ours: what counts is the file it lies on."""
        self.put(self.settings.mods / "bank-mod" / "romfs" / OWNED, STOCK)
        self.change("owned", True)
        self.play()
        self.assertEqual(self.game_text(OWNED), STOCK)
        self.assertEqual(self.state(), ("owned", True))
        self.forget_runs()
        self.assertFalse(extras.put_back(self.settings, self.lines.append))   # not at every PLAY again
        self.assertEqual(self.runs("tool-runs.txt"), [])
        self.put(self.settings.state.parent / "MLB The Show 26" / "mod-backups" / "_layer" / "layer.json", "{")
        self.assertEqual(self.state(), ("packs", True))   # a damaged record: the game's file itself

    def test_a_mod_that_replaces_the_item_list_with_diamond_dynasty_on(self):
        """The server adds its own items to that file at each start of the game (tests/test_layer_dynasty.py)."""
        self.put(self.settings.mods / "bank-mod" / "romfs" / INVENTORY, STOCK.replace("46900", "1"))
        self.change("owned", True)
        self.play()
        server_start(self.romfs, "7")
        self.play()   # not refused as "changed by something else"
        self.assertEqual(self.state(), ("owned", True))
        self.change("packs", True)
        self.play()
        server_start(self.romfs, "7", "8")
        self.change("game", False)
        self.assertEqual(self.game_text(INVENTORY), STOCK)

    # -- UPDATE EVERYTHING ---------------------------------------------------------------------------------------------
    def update_everything(self, version: str = "0.3.0+1234567") -> str:
        """UPDATE EVERYTHING with only the Fastball step left: the setup is already the new one, the game is not."""
        manager, sha = self.tmp / "manager", "0" * 64
        tag, file = "2026.12.12", {"file": "x.zip", "sha256": "0" * 64, "size": 1}
        self.put(manager / "release.json", json.dumps({"repo": "owner/name", "tag": tag, "fastball": version}))
        self.put(self.setup_dir / "VERSION", version + "\n")
        number = version.split("+")[0]
        zip_name = f"Fastball-{number}-windows.zip"
        index = {"release": tag, "fastball": version, "runtime": file, "mods": [], "fastball_setup": {
            "version": number, "file": zip_name, "size": 1, "sha256": sha,
            "url": f"https://github.com/sam110411/fastball/releases/download/v{number}/{zip_name}"}}
        self.session = launcher.Session()
        with mock.patch.object(config, "MANAGER", manager), \
                mock.patch.object(releases, "_open", lambda *_args: io.BytesIO(json.dumps(index).encode())), \
                mock.patch.object(fastball, "_drive", lambda path: ("C:", 100 << 30)):
            job = updateall.Run(self.settings, self.session, None, lambda *_args: None, lambda: None)
            self.assertEqual(job.plan, ["fastball"])
            return job()

    def test_play_after_update_everything(self):
        # the setup runs its equipment tool again for each new Fastball. One that writes the same as before leaves what
        # the layer has as the original; one that writes something else (more items, say) does not
        self.change("owned", False)
        self.play()
        more = TOOL.replace(" with equipment", " with more equipment")
        for version, tool in (("0.3.0+1234567", TOOL), ("0.4.0+1234567", more)):
            with self.subTest(version):
                self.assertEqual(self.game_text(BANK), "a mod's bank")
                self.put(self.setup_dir / extras.TOOL, tool)
                self.assertIn("Everything is up to date", self.update_everything(version))
                self.play()   # not refused as "changed by something else"
                self.assertEqual(self.game_text(BANK), "a mod's bank")
                self.assertEqual((self.romfs / (BANK + ".orig")).read_text(), "bank")
                self.assertEqual(self.game_text(OTHER), "a mod's other")
                self.assertEqual(self.state(), ("owned", False))

    def test_update_everything_puts_the_unlocked_items_back(self):
        self.change("owned", True)
        self.play()
        said = self.update_everything()
        self.assertEqual(self.state(), ("owned", True))
        self.assertNotIn("locked", said)
        self.assertEqual(len(self.runs("tool-runs.txt")), 4)   # the setup's and ours, for the change and for the update
        self.play()
        self.assertEqual(self.game_text(BANK), "a mod's bank")

    def test_update_everything_keeps_the_originals_first(self):
        real, seen = fastball.rebuild, []

        def rebuild(*args, **kwargs):
            seen.append((self.romfs / (BANK + ".orig")).exists())
            return real(*args, **kwargs)
        with mock.patch.object(fastball, "rebuild", rebuild):
            self.update_everything()
            self.assertEqual(seen, [False])   # no equipment to add
            self.record(release=VERSION, steps={"equipment": {"key": "old", "installed": True}})
            self.update_everything("0.4.0+1234567")
        self.assertEqual(seen, [False, True])
        self.assertEqual((self.romfs / (BANK + ".orig")).read_text(), "bank")   # not the mod's, which came out first

    def test_a_look_ahead_says_what_would_be_refused_and_changes_nothing(self):
        self.record(release=VERSION, steps={"equipment": {"key": "old", "installed": True}})
        self.play()   # a mod's file is on top of the game's own
        before = self.snapshot()
        extras.check_ahead(self.settings)
        with mock.patch.object(extras, "_changed", lambda path, _listed: path.name == Path(BANK).name):
            with self.assertRaises(extras.ExtrasError) as caught:
                extras.check_ahead(self.settings)
        self.assertIn("is gone", str(caught.exception))
        self.record(release=VERSION, steps={})   # no equipment to add: no originals are needed
        with mock.patch.object(extras, "_changed", lambda _path, _listed: True):
            extras.check_ahead(self.settings)
        self.assertEqual({k: v for k, v in self.snapshot().items() if "install.json" not in k},
                         {k: v for k, v in before.items() if "install.json" not in k})
        self.put(self.romfs / BANK, "someone else's")
        with self.assertRaises(extras.ExtrasError) as caught:
            extras.check_ahead(self.settings)
        self.assertIn("changed by something else", str(caught.exception))
        self.put(self.romfs / BANK, "a mod's bank")
        extras.check_ahead(self.settings)
        (extras.layer._layer_folder(self.settings) / "romfs" / BANK).write_text("damaged")
        with self.assertRaises(extras.ExtrasError) as caught:
            extras.check_ahead(self.settings)
        self.assertIn("missing or damaged", str(caught.exception))

    def test_update_everything_counts_the_copies(self):
        self.record(release=VERSION, steps={"equipment": {"key": "old", "installed": True}})
        with mock.patch.object(fastball, "room", return_value="No room.") as room:
            with self.assertRaises(updateall.UpdateFailed):
                self.update_everything()
        self.assertEqual({call.kwargs["copies"] for call in room.call_args_list}, {extras.copies_ahead(self.settings)})
        self.assertGreater(extras.copies_ahead(self.settings), 0)

    def test_update_everything_ends_well_when_the_items_stay_locked(self):
        self.change("owned", True)
        real = fastball.rebuild

        def rebuild(*args, **kwargs):
            said = real(*args, **kwargs)
            self.put(self.setup_dir / "tool-fails", "")
            return said
        with mock.patch.object(fastball, "rebuild", rebuild):
            said = self.update_everything()
        self.assertIn("Everything is up to date", said)
        self.assertIn("The Road to the Show equipment is still locked: Fastball's equipment tool could not unlock", said)
        self.assertFalse((self.settings.state / config.UPDATE_ALL).exists())

    def test_update_everything_says_what_is_in_the_way_of_the_mods(self):
        self.change("owned", False)
        self.play()
        self.put(self.romfs / BANK, "someone else's")
        self.forget_runs()
        with self.assertRaises(updateall.UpdateFailed) as caught:
            self.update_everything()
        self.assertIn("Updating Fastball stopped: ", str(caught.exception))
        self.assertIn("changed by something else", str(caught.exception))
        self.assertNotIn("ExtrasError", str(caught.exception))
        self.assertEqual(self.runs(), [])

    def test_mods_that_share_nothing_are_left_alone(self):
        all_mods = mods.load_all(self.settings)
        applier.apply([applier.SYNC], all_mods, self.settings, self.lines.append, selected={"other-mod"})
        with mock.patch.object(applier, "apply", side_effect=AssertionError("changed the mods")):
            self.change("owned", False)
        self.assertEqual(self.game_text(OTHER), "a mod's other")

    def test_a_file_something_else_changed_stops_it_before_the_setup_runs(self):
        self.put(self.romfs / BANK, "someone else's")
        self.refused(lambda: self.change("owned", False), "changed by something else")
        self.assertEqual(self.runs(), [])
        self.assertEqual(self.game_text(BANK), "someone else's")

    def test_a_test_copy_that_runs_stops_it_too(self):
        self.games = [{"pid": 8, "exe": str(self.tmp / "test copy" / "mlb.exe")}]   # as Play when files must change
        self.refused(lambda: self.change("owned", False), "close it first")
        self.assertEqual(self.runs(), [])

    def test_the_shared_files_are_the_equipment_tools(self):
        self.assertEqual({packs.key(rel) for rel in extras.SHARED},
                         {packs.key(rel) for rel in (INVENTORY, OWNED, LIST, BANK)})
        self.assertTrue(layer.recorded_mods(self.settings))


class TakeOverTests(ExtrasFixture):
    """The All Equipment mod, which OFFLINE EXTRAS replaces, on a manager that has it."""
    MOD = extras.OLD_MOD

    def setUp(self):
        super().setUp()
        for rel, text in {"mod.json": json.dumps({"name": "All Equipment", "files": {
                "cwd": "{mod}", "install": ["python", "x.py"], "uninstall": ["python", "x.py"],
                "status": ["python", "x.py"], "installed_when": "owned"}}), "tools/all_equipment.py": "#"}.items():
            self.put(self.settings.mods / self.MOD / rel, text)
        self.put(self.settings.mods / "other" / "mod.json", '{"name": "Other"}')
        self.write("installed.json", {self.MOD: "2026.12.11", "other": "2026.12.11"})
        self.write("library.json", {"order": ["other", self.MOD]})
        self.write("all-equipment-before.json", {"before": "listed"})
        self.select("other", self.MOD)
        self.put(self.game / "profile" / "save.dat", "a career")
        self.put(self.game / "packages" / "content" / "one.webp", "picture")
        self.server()
        self.items(3, 3)
        self.cfg("MLB_OFFLINE_PACKAGES=1")
        self.backups = self.settings.state / "backups"
        self.programs_started = mock.patch("subprocess.Popen", side_effect=AssertionError("started a program"))
        self.programs_started.start()
        self.addCleanup(self.programs_started.stop)

    def write(self, name: str, data) -> None:
        self.put(self.settings.state / name, json.dumps(data))

    def read(self, name: str):
        return json.loads((self.settings.state / name).read_text(encoding="utf-8"))

    def select(self, *ids) -> None:
        self.write("selection.json", list(ids))

    def files(self, folder: Path) -> dict:
        return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}

    def take_over(self) -> bool:
        return extras.take_over(self.settings, self.lines.append)

    def moved(self, keep: bool, where: str = "all-equipment") -> None:
        """take_over() moves the mod away and changes nothing in the game."""
        folder, game = self.settings.mods / self.MOD, self.files(self.game) if self.game.exists() else None
        mod = self.files(folder)
        self.assertTrue(self.take_over())
        self.assertFalse(folder.exists())
        self.assertEqual(self.files(self.backups / where), mod)
        self.assertIs(self.settings.keep_equipment_unlocked, keep)
        if game is not None:
            self.assertEqual(self.files(self.game), game)
        self.assertEqual([m.id for m in mods.load_all(self.settings)], ["other"])
        self.assertEqual(self.read("installed.json"), {"other": "2026.12.11"})
        self.assertEqual(self.read("library.json"), {"order": ["other"]})
        self.assertFalse((self.settings.state / "all-equipment-before.json").exists())

    def adopted(self) -> None:
        """take_over() has the player's choice already, and only the folder waits for the next start."""
        self.assertFalse(self.take_over())
        self.assertTrue((self.settings.mods / self.MOD / "mod.json").is_file())
        self.assertTrue(self.saved())
        self.assertEqual(self.read("selection.json"), ["other"])

    def waits(self) -> None:
        """take_over() leaves the mod as it is for the next start."""
        before = self.snapshot()
        self.assertFalse(self.take_over())
        self.assertEqual(self.snapshot(), before)

    def test_on_beside_the_packages(self):
        for lines in (("MLB_OFFLINE_PACKAGES=1",), ("MLB_OFFLINE_PACKAGES=1", "MLB_DIAMOND_DYNASTY=1")):
            with self.subTest(lines):
                self.cfg(*lines)
                if not (self.settings.mods / self.MOD).exists():   # the second time round, as a mod put back by hand
                    shutil.copytree(self.backups / self.MOD, self.settings.mods / self.MOD)
                    self.select("other", self.MOD)
                    self.write("installed.json", {self.MOD: "2026.12.11", "other": "2026.12.11"})
                    self.settings.keep_equipment_unlocked = False
                    self.assertTrue(self.take_over())
                    self.assertTrue(self.settings.keep_equipment_unlocked)
                    self.assertTrue((self.backups / "all-equipment (2)" / "mod.json").is_file())
                else:
                    self.moved(keep=True)
                    self.assertEqual(json.loads((self.backups / "all-equipment-before.json").read_text()),
                                     {"before": "listed"})
                self.assertTrue(self.saved())
                self.assertEqual(self.read("selection.json"), ["other"])
                self.assertEqual(self.state()[0], "owned")

    def test_on_without_the_packages(self):
        self.cfg()   # with the setup's equipment option off too, its next run would take the items out
        self.moved(keep=True)
        self.assertTrue(self.saved())
        self.assertEqual(self.state(), ("owned", False))

    def test_on_and_never_played_without_fastballs_options(self):
        self.cfg()
        self.items(0, 0)
        self.moved(keep=True)
        found = extras.state(self.settings)
        self.assertEqual((found["equipment"], found["unlocks_at_play"]), ("game", True))
        self.programs_started.stop()
        self.assertTrue(extras.put_back(self.settings, self.lines.append))   # the next PLAY
        self.programs_started.start()
        self.assertEqual(self.state(), ("owned", False))

    def test_off(self):
        self.select("other")
        self.items(3, 0)
        self.moved(keep=False)
        self.assertEqual(self.state(), ("packs", False))

    def test_on_and_not_played_yet(self):
        self.items(3, 0)
        self.originals()   # which the setup's tool kept
        self.moved(keep=True)
        self.programs_started.stop()
        self.assertTrue(extras.put_back(self.settings, self.lines.append))   # the next PLAY
        self.assertEqual(self.state(), ("owned", False))
        self.programs_started.start()

    def test_no_selection_file_means_on(self):
        (self.settings.state / "selection.json").unlink()
        self.moved(keep=True)
        self.assertEqual(self.read("selection.json"), ["other"])   # the other mods stay on as they were

    def test_not_there(self):
        shutil.rmtree(self.settings.mods / self.MOD)
        for name in ("installed.json", "library.json", "selection.json", "all-equipment-before.json"):
            (self.settings.state / name).unlink()
        self.waits()

    def test_twice(self):
        self.assertTrue(self.take_over())
        self.waits()

    def test_a_running_game_waits_for_the_next_start(self):
        self.games = [{"pid": 8, "exe": str(self.tmp / "test copy" / "mlb.exe")}]
        self.adopted()
        self.games = []
        self.moved(keep=True)

    def test_a_choice_made_while_the_folder_waits_is_not_undone(self):
        self.games = [{"pid": 8, "exe": str(self.tmp / "test copy" / "mlb.exe")}]
        self.adopted()
        self.items(3, 0)
        self.change("packs", False)   # the player wants to earn the items after all
        self.assertFalse(self.saved())
        self.games = []
        self.moved(keep=False)

    def test_a_mod_the_manager_never_downloaded_stays_where_it_is(self):
        """A developer copy: the folder is the mod's source. It runs no more and is in no list."""
        self.write("installed.json", {"other": "2026.12.11"})
        folder = self.settings.mods / self.MOD
        before = self.files(folder)
        self.assertTrue(self.take_over())
        self.assertEqual(self.files(folder), before)
        self.assertFalse(self.backups.exists())
        self.assertTrue(self.saved())
        self.assertEqual(self.read("selection.json"), ["other"])
        self.settings.keep_equipment_unlocked = False   # another choice since
        self.waits()
        self.assertFalse(self.settings.keep_equipment_unlocked)

    def test_a_list_of_downloaded_mods_that_cannot_be_read_waits(self):
        self.put(self.settings.state / "installed.json", "{")
        self.waits()

    def test_without_the_game_or_the_setup(self):
        self.settings.setup = None
        shutil.rmtree(self.setup_dir)
        shutil.rmtree(self.game)   # its drive is not plugged in, say
        self.moved(keep=True)

    def test_a_selection_that_cannot_be_read_waits(self):
        self.put(self.settings.state / "selection.json", "{")
        self.waits()

    def test_an_unfinished_download_waits(self):
        self.write("release-swap.json", {})
        self.waits()

    def test_settings_that_cannot_be_saved_wait(self):
        with mock.patch.object(config, "save", side_effect=PermissionError("held")):
            self.waits()

    def test_a_folder_that_is_held_waits(self):
        with mock.patch.object(releases, "_move", side_effect=PermissionError("held")):
            self.assertFalse(self.take_over())
            self.adopted()
        self.moved(keep=True)

    def test_the_state_folder_on_another_drive(self):
        real = os.replace

        def replace(src, dst):
            if Path(src).parent == self.settings.mods:
                raise OSError(errno.EXDEV, "another drive")
            return real(src, dst)
        with mock.patch.object(os, "replace", replace):
            self.moved(keep=True)
        self.assertEqual(sorted(p.name for p in self.backups.iterdir()), ["all-equipment", "all-equipment-before.json"])

    def test_cut_short_after_the_move(self):
        shutil.move(self.settings.mods / self.MOD, self.tmp / "gone")
        self.assertFalse(self.take_over())
        self.assertEqual(self.read("installed.json"), {"other": "2026.12.11"})
        self.assertEqual(self.read("selection.json"), ["other"])

    def test_a_list_that_cannot_be_written_does_not_stop_it(self):
        real = config.write_json_atomic

        def write(path, data):
            if Path(path).name == "library.json":
                raise PermissionError("held")
            real(path, data)
        with mock.patch.object(config, "write_json_atomic", write):
            self.assertTrue(self.take_over())
        self.assertEqual(self.read("installed.json"), {"other": "2026.12.11"})
        self.assertFalse(self.take_over())   # the next start does the rest
        self.assertEqual(self.read("library.json"), {"order": ["other"]})


class SettingTests(unittest.TestCase):
    def test_keep_equipment_unlocked(self):
        self.assertIs(config.Settings().keep_equipment_unlocked, False)
        self.assertIs(config.check_value("keep_equipment_unlocked", True), True)
        for bad in (1, "yes", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                config.check_value("keep_equipment_unlocked", bad)


if __name__ == "__main__":
    unittest.main()
