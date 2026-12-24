"""app/fastball.py: getting the pinned Fastball setup, putting it in place and running its installer.

The setups here are small fakes in a temp folder, with a real little Python in python/ (this one's exe and DLLs, and a
._pth as the setup's has), so the commands the manager runs are the real ones; their `installer` package is a stand-in
that prints the events a test gives it. Nothing is downloaded and no real game or setup is read."""
import dataclasses
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
import urllib.error
import zipfile
from collections import namedtuple
from pathlib import Path
from unittest import mock

from app import config, fastball, procs, updater

OLD, NEW = "0.2.0+74a6525", "0.2.2+4bb5a02"
GB = 1 << 30
Usage = namedtuple("Usage", "total used free")

# The real installer.update.apply in small: old items to .update/old-<time>, new ones in (python copied), all put back on
# a failure. A file tools/fail in the new release makes it fail after some items; tools/bad-undo leaves them out too.
UPDATE = '''
import shutil, time
from pathlib import Path
NAMES = ("Fastball.exe", "python", "llvm", "runtime", "bin", "recomp", "tools", "installer", "VERSION")

def apply(new, root, log=print):
    new, root = Path(new), Path(root)
    bad = (new / "tools" / "bad-undo").exists()
    trash = root / ".update" / time.strftime("old-%Y%m%d-%H%M%S")
    trash.mkdir(parents=True, exist_ok=True)
    done = []
    try:
        for name in NAMES:
            if name == "VERSION" and (root / "tools" / "fail").exists():
                raise PermissionError("VERSION is in use")
            had = (root / name).exists()
            if had:
                (root / name).replace(trash / name)
            done.append((name, had))
            if name == "python":
                shutil.copytree(new / name, root / name)
            else:
                (new / name).replace(root / name)
            log("update: " + name + " replaced")
    except BaseException:
        if bad:
            raise
        for name, had in reversed(done):
            dst = root / name
            shutil.rmtree(dst) if dst.is_dir() else dst.unlink()
            if had:
                (trash / name).replace(dst)
        raise

def main():
    raise SystemExit("main must never run: it opens Fastball's window")

if __name__ == "__main__":
    main()
'''

# What a release folder holds, as the real installer/layout.py lists it; `{more}` is what a newer Fastball added.
LAYOUT = '''"""Where the setup finds what it runs."""
RELEASE_ENTRIES = ('Fastball.exe', 'python', 'llvm', 'runtime', 'bin', 'recomp', 'tools', 'installer',
                   'VERSION'{more})
from pathlib import Path
from types import SimpleNamespace
def release_layout(root):
    return SimpleNamespace(root=Path(root))
'''
# The real installer/steps.py in small: the two steps that read the player's game dump, and when they run again.
STEPS = '''
import json
class Context:
    def __init__(self, layout, dest, reporter, options):
        assert (options.base, options.update) == (None, None)
        reporter.log("looking")
        self.dest = dest
        self.state = json.loads((dest / "fastball-install.json").read_text(encoding="utf-8"))
class ExeFS:
    id = "exefs"
    def key(self, ctx):
        return "code of 1.0.20"
    def current(self, ctx, record):
        return (ctx.dest / "game" / "exefs" / "main").is_file()
class RomFS(ExeFS):
    id = "romfs"
    def key(self, ctx):
        return "data of 1.0.20"
'''

# Runs the setup folder's fake.py with `say(type, **fields)`, as installer/events.py prints events.
MAIN = '''
import json, os, subprocess, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
dest = Path(sys.argv[sys.argv.index("--dest") + 1])
def say(type, **fields):
    print(json.dumps({"type": type, "t": 0.1, **fields}, ensure_ascii=False), flush=True)
def installed():
    (dest / "fastball-install.json").write_text(json.dumps(
        {"release": (ROOT / "VERSION").read_text().strip(), "steps": {}}))
exec((ROOT / "fake.py").read_text(encoding="utf-8"))
'''

GOOD = '''
(ROOT / "seen.json").write_text(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "isolated": sys.flags.isolated,
                                            "utf8": sys.flags.utf8_mode}))
say("start", release="x", steps=[{"id": "check", "title": "Check the PC"}, {"id": "build", "title": "Build the game"}])
say("step", step="check", state="started")
say("step", step="check", state="done", seconds=0.1)
say("step", step="build", state="started")
say("progress", step="build", text="Translating the code to C")
say("progress", step="build", text="Compiling", done=3, total=9, unit="files")
say("warning", text="DLSS\\u2122 could not be downloaded.")
installed()
say("end", result="ok", seconds=1)
'''


def little_python(folder: Path) -> None:
    """A Python that runs from `folder` with the setup's search path: this one's exe and DLLs, `..` in its ._pth."""
    folder.mkdir(parents=True)
    base = Path(sys.base_prefix)
    stem = f"python{sys.version_info.major}{sys.version_info.minor}"
    for name in ("python.exe", f"{stem}.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        if (base / name).is_file():
            shutil.copyfile(base / name, folder / name)
    library = [p for p in (base / f"{stem}.zip", base / "Lib", base / "DLLs", base) if p.exists()]
    (folder / f"{stem}._pth").write_text("\n".join([*map(str, library), ".."]) + "\n", encoding="utf-8")


class FastballTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._shared = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._shared.cleanup)
        cls.python = Path(cls._shared.name) / "python"
        little_python(cls.python)

    def setUp(self):
        top = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(fastball._remove, top)   # tries again while Windows still holds a python.exe that just ended
        self.tmp = top / "with space"
        self.setup_dir, self.game = self.tmp / "Fastball", self.tmp / "MLB The Show 26"
        self.make_setup(self.setup_dir, OLD)
        (self.setup_dir / "launcher.json").write_text('{"dest": "x"}')   # the player's: no release has it
        self.game.mkdir()
        (self.game / "fastball-install.json").write_text(json.dumps({"release": OLD, "steps": {}}))
        self.settings = dataclasses.replace(config.Settings(), game=self.game, setup=self.setup_dir,
                                            build_out=self.tmp / "build", state=self.tmp / "state")
        self.lines, self.progress = [], []
        fastball.begin()
        self.addCleanup(fastball.begin)
        self.games, self.programs = [], []
        for name, answer in (("running_games", lambda: self.games),
                             ("running_programs", lambda names: [p for p in self.programs if p["name"] in names])):
            patch = mock.patch.object(procs, name, answer)
            patch.start()
            self.addCleanup(patch.stop)

    # -- fakes -------------------------------------------------------------------------------------------------
    def make_setup(self, folder: Path, version: str, fake: str = GOOD, python: bool = True) -> None:
        files = {"Fastball.exe": "MZ " + version, "VERSION": version + "\n", "recomp/gen.py": "# " + version,
                 "tools/build.py": "# build " + version, "runtime/core/x.h": "//", "runtime/deps/y.h": "//",
                 "llvm/bin/clang.exe": "MZ", "llvm/bin/llvm-ar.exe": "MZ", "bin/ninja.exe": "MZ",
                 "installer/__init__.py": "", "installer/__main__.py": MAIN, "installer/update.py": UPDATE,
                 "installer/layout.py": LAYOUT.replace("{more}", ""), "installer/steps.py": STEPS,
                 "fake.py": fake}
        for rel, text in files.items():
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            (folder / rel).write_text(text, encoding="utf-8")
        if python:
            shutil.copytree(self.python, folder / "python")

    def fake(self, code: str) -> None:
        (self.setup_dir / "fake.py").write_text(textwrap.dedent(code), encoding="utf-8")

    def entry(self, extra: dict | None = None, version: str = NEW, python: bool = True) -> dict:
        """A release zip of `version` in <tmp>/release, and its index entry (a folder in place of the web address)."""
        plain = version.split("+")[0]
        source, name = self.tmp / "source", f"Fastball-{plain}-windows.zip"
        shutil.rmtree(source, ignore_errors=True)
        self.make_setup(source, version, python=python)
        (source / "fake.py").unlink()   # the test's own, not in RELEASE_ENTRIES
        if not python:
            (source / "python").mkdir()
            (source / "python" / "python.exe").write_bytes(b"MZ")
        (self.tmp / "release").mkdir(exist_ok=True)
        path = self.tmp / "release" / name
        with zipfile.ZipFile(path, "w") as zf:
            for file in sorted(p for p in source.rglob("*") if p.is_file()):
                zf.write(file, f"Fastball-{plain}/{file.relative_to(source).as_posix()}")
            for member, data in (extra or {}).items():
                zf.writestr(member, data)
        data = path.read_bytes()
        return {"version": plain, "file": name, "url": f"{path.parent}/{name}", "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest()}

    def snapshot(self, folder: Path | None = None) -> dict:
        """Every file of the setup but its logs and bytecode: {relative path: bytes}."""
        folder = folder or self.setup_dir
        return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*")
                if p.is_file() and "__pycache__" not in p.parts and p.relative_to(folder).parts[0] != "logs"}

    def updates(self) -> list:
        folder = self.setup_dir / ".update"
        return sorted(p.name for p in folder.iterdir()) if folder.exists() else []

    def rebuild(self, **changes) -> list:
        return fastball.rebuild(self.settings, self.lines.append, lambda *args: self.progress.append(args), **changes)

    def refused(self, call, *text) -> str:
        with self.assertRaises(fastball.FastballError) as caught:
            call()
        for part in text:
            self.assertIn(part, str(caught.exception))
        return str(caught.exception)

    # -- running ---------------------------------------------------------------------------------------------------
    def test_nothing_running(self):
        self.programs = [{"pid": 5, "name": "pythonw.exe", "exe": r"C:\Elsewhere\python\pythonw.exe"},
                         {"pid": 6, "name": "python.exe", "exe": ""},   # any Python of this PC: not known as Fastball's
                         {"pid": 7, "name": "python.exe", "exe": str(self.tmp / "Fastball 2" / "python" / "python.exe")}]
        self.games = [{"pid": 8, "exe": str(self.tmp / "test copy" / "mlb.exe")}]
        self.assertIsNone(fastball.running(self.settings))

    def test_the_game_is_running(self):
        for exe in (self.game / "mlb.exe", self.tmp / "build" / "mlb.exe", ""):
            with self.subTest(exe=exe):
                self.games = [{"pid": 8, "exe": str(exe)}]
                self.assertIn("close the game", fastball.running(self.settings).lower())

    def test_fastball_is_running(self):
        # Fastball.exe only starts <setup>/python/pythonw.exe and ends: that is the program behind the open window
        for name, exe in (("fastball.exe", self.setup_dir / "Fastball.exe"), ("fastball.exe", ""),
                          ("pythonw.exe", self.setup_dir / "python" / "pythonw.exe"),
                          ("pythonw.exe", str(self.setup_dir / "python" / "pythonw.exe").upper())):
            with self.subTest(name=name, exe=exe):
                self.programs = [{"pid": 9, "name": name, "exe": str(exe)}]
                self.assertIn("Fastball's window", fastball.running(self.settings))
        self.programs = [{"pid": 9, "name": "python.exe", "exe": str(self.setup_dir / "python" / "python.exe")}]
        self.assertIn("still working", fastball.running(self.settings))

    def test_a_manager_inside_the_setup_folder_does_not_block_itself(self):
        # config.setup_bases looks one level down, so either may sit in the other
        for exe in ("Manager/python/pythonw.exe", "Manager/python/python.exe", "Manager/state/updater/python/python.exe"):
            with self.subTest(exe):
                self.programs = [{"pid": 9, "name": Path(exe).name, "exe": str(self.setup_dir / exe)}]
                self.assertIsNone(fastball.running(self.settings))
        for exe in ("python/python.exe", ".update/Fastball-0.2.2/python/python.exe"):
            with self.subTest(exe):
                self.programs = [{"pid": 9, "name": "python.exe", "exe": str(self.setup_dir / exe)}]
                self.assertIn("still working", fastball.running(self.settings))

    def test_nothing_is_changed_while_something_runs(self):
        new = fastball.get(self.settings, self.entry(python=False), self.lines.append)
        before = self.snapshot()
        self.games = [{"pid": 8, "exe": str(self.game / "mlb.exe")}]
        self.refused(lambda: fastball.swap(self.settings, new, self.lines.append), "lose the game")
        self.refused(self.rebuild, "lose the game")
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.setup_dir / "seen.json").exists())

    # -- room ------------------------------------------------------------------------------------------------------
    def check_room(self, setup_free: float, game_free: float, one_drive: bool) -> str | None:
        def drive(path):
            on_game = Path(path) == self.game and not one_drive
            return ("G:", game_free * GB) if on_game else ("S:", setup_free * GB)
        with mock.patch.object(fastball, "_drive", drive):
            return fastball.room(self.settings, {"version": "0.2.2", "size": GB // 2, "sha256": "0" * 64})

    def test_room_on_two_drives(self):
        self.assertIsNone(self.check_room(4, 3, one_drive=False))
        said = self.check_room(3.9, 3, one_drive=False)      # 1 + twice 0.5, and 2 for what the build writes there
        self.assertIn("S:", said)
        self.assertIn("4.0 GB", said)
        self.assertIn("3.9 GB", said)
        said = self.check_room(4, 2.99, one_drive=False)
        self.assertIn("G:", said)
        self.assertIn("3.0 GB", said)
        self.assertIn("2.9 GB", said)                        # never "needs 3.0 GB, has 3.0 GB"

    def test_room_on_one_drive_is_added_up(self):
        self.assertIsNone(self.check_room(5, 5, one_drive=True))
        said = self.check_room(4.9, 4.9, one_drive=True)
        self.assertIn("S:", said)
        self.assertIn("5.0 GB", said)

    def test_room_for_the_games_own_files(self):
        # what extras.keep_originals() copies on the game's drive comes on top
        entry = {"version": "0.2.2", "size": GB // 2, "sha256": "0" * 64}
        with mock.patch.object(fastball, "_drive", lambda path: ("G:" if Path(path) == self.game else "S:", 4 * GB)):
            self.assertIsNone(fastball.room(self.settings, entry, copies=GB))
            self.assertIn("5.0 GB free on drive G:", fastball.room(self.settings, entry, copies=2 * GB))

    def test_room_leaves_out_what_is_already_done(self):
        entry = self.entry()
        new = fastball.get(self.settings, entry, self.lines.append)
        python = sum(p.stat().st_size for p in (new / "python").rglob("*") if p.is_file())

        def needs(setup_free: int, game_free: int, one_drive: bool = False) -> str | None:
            def drive(path):
                on_game = Path(path) == self.game and not one_drive
                return ("G:", game_free) if on_game else ("S:", setup_free)
            with mock.patch.object(fastball, "_drive", drive):
                return fastball.room(self.settings, entry)
        # downloaded and unpacked: only its Python is copied, the rest is moved
        self.assertIsNone(needs(2 * GB + python, 3 * GB))
        self.assertIn("S:", needs(2 * GB + python - 1, 3 * GB))
        fastball.swap(self.settings, new, self.lines.append)
        # in place: only the installer is left
        self.assertIsNone(needs(2 * GB, 3 * GB))
        self.assertIn("S:", needs(2 * GB - 1, 3 * GB))
        self.assertIsNone(needs(3 * GB, 3 * GB, one_drive=True))

    def test_the_drive_of_a_folder_not_made_yet(self):
        name, free = fastball._drive(self.tmp / "not" / "there")
        self.assertEqual(name, self.tmp.drive)
        self.assertGreater(free, 0)

    # -- get ---------------------------------------------------------------------------------------------------------
    def test_get_unpacks_the_checked_setup_and_uses_it_again(self):
        entry = self.entry(python=False)
        before = self.snapshot()
        new = fastball.get(self.settings, entry, self.lines.append)
        self.assertEqual(new, self.setup_dir / ".update" / "Fastball-0.2.2")
        self.assertEqual((new / "VERSION").read_text().strip(), NEW)
        self.assertEqual(self.updates(), ["Fastball-0.2.2"])   # no zip and no half-unpacked folder stay
        after = self.snapshot()
        self.assertEqual({k: v for k, v in after.items() if not k.startswith(".update/")}, before)
        with mock.patch.object(fastball.releases, "_fetch") as fetch:
            self.assertEqual(fastball.get(self.settings, entry, self.lines.append), new)
        fetch.assert_not_called()

    def test_get_reports_its_progress(self):
        entry, seen = self.entry(python=False), []
        fastball.get(self.settings, entry, self.lines.append, lambda *args: seen.append(args))
        self.assertEqual(seen[0], ("Downloading Fastball 0.2.2", 0, entry["size"]))
        self.assertEqual(seen[-2:], [("Downloading Fastball 0.2.2", entry["size"], entry["size"]),
                                     ("Unpacking Fastball 0.2.2", None, None)])

    def test_an_error_in_the_progress_callback_leaves_nothing_behind(self):
        before = self.snapshot()
        with self.assertRaises(ZeroDivisionError):
            fastball.get(self.settings, self.entry(python=False), self.lines.append, lambda *_args: 1 / 0)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.setup_dir / ".update").exists())

    def test_get_replaces_one_that_is_not_complete(self):
        entry = self.entry(python=False)
        new = fastball.get(self.settings, entry, self.lines.append)
        (new / "tools" / "build.py").unlink()          # as a swap that was cut short leaves it
        fastball.get(self.settings, entry, self.lines.append)
        self.assertTrue((new / "tools" / "build.py").is_file())
        (new / fastball.MARK).unlink()                 # as Fastball's own updater leaves one
        fastball.get(self.settings, entry, self.lines.append)
        self.assertTrue((new / fastball.MARK).is_file())

    def test_an_incomplete_one_stays_until_the_new_download_is_checked(self):
        entry = self.entry(python=False)
        new = fastball.get(self.settings, entry, self.lines.append)
        (new / "VERSION").unlink()
        self.refused(lambda: fastball.get(self.settings, {**entry, "sha256": "0" * 64}, self.lines.append))
        self.assertTrue((new / "tools" / "build.py").is_file())

    def test_a_wrong_checksum_leaves_nothing_behind(self):
        entry = {**self.entry(python=False), "sha256": "0" * 64}
        before = self.snapshot()
        self.refused(lambda: fastball.get(self.settings, entry, self.lines.append), entry["file"], "sha256")
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.setup_dir / ".update").exists())

    def test_a_member_outside_the_folder_is_refused(self):
        for number, name in enumerate(("../evil.txt", "Fastball-0.2.2/../../../evil.txt", "C:/evil.txt", "/evil.txt")):
            with self.subTest(name):
                entry = self.entry({name: b"x"}, python=False)
                before = self.snapshot()
                self.refused(lambda: fastball.get(self.settings, entry, self.lines.append), "unsafe")
                self.assertEqual(self.snapshot(), before)
                self.assertFalse((self.setup_dir / ".update").exists())
                self.assertFalse([p for p in self.tmp.rglob("evil.txt")])

    def test_a_zip_that_is_not_that_fastball_is_refused(self):
        entry = self.entry(version="0.2.1+abcdef0", python=False)
        self.refused(lambda: fastball.get(self.settings, {**entry, "version": "0.2.2"}, self.lines.append), "0.2.2")
        self.assertFalse((self.setup_dir / ".update").exists())

    def test_other_files_in_the_update_folder_stay(self):
        other = self.setup_dir / ".update" / "Fastball-0.3.0" / "VERSION"
        other.parent.mkdir(parents=True)
        other.write_text("0.3.0+1")
        self.refused(lambda: fastball.get(self.settings, {**self.entry(python=False), "sha256": "0" * 64},
                                          self.lines.append))
        self.assertTrue(other.is_file())

    def test_no_setup_folder_and_a_source_clone_are_refused(self):
        entry = self.entry(python=False)
        (self.setup_dir / ".git").mkdir()
        self.refused(lambda: fastball.get(self.settings, entry, self.lines.append), str(self.setup_dir))
        self.settings.setup = None
        self.refused(lambda: fastball.get(self.settings, entry, self.lines.append), "Setup folder")
        self.refused(self.rebuild, "Setup folder")
        self.assertIn("Setup folder", fastball.room(self.settings, entry))
        self.assertIsNone(fastball.running(self.settings))

    # -- swap ----------------------------------------------------------------------------------------------------
    def test_swap_puts_the_new_setup_in_place(self):
        new = fastball.get(self.settings, self.entry(), self.lines.append)
        fastball.swap(self.settings, new, self.lines.append)
        self.assertEqual((self.setup_dir / "VERSION").read_text().strip(), NEW)
        self.assertEqual((self.setup_dir / "recomp" / "gen.py").read_text(), "# " + NEW)
        self.assertTrue((self.setup_dir / "python" / "python.exe").is_file())
        self.assertEqual((self.setup_dir / "launcher.json").read_text(), '{"dest": "x"}')
        old, = [p for p in (self.setup_dir / ".update").iterdir() if p.name.startswith("old-")]
        self.assertEqual((old / "VERSION").read_text().strip(), OLD)   # kept until the game is rebuilt
        self.assertIn("update: VERSION replaced", "\n".join(self.lines))

    def test_a_failed_swap_leaves_the_old_setup(self):
        new = fastball.get(self.settings, self.entry({"Fastball-0.2.2/tools/fail": b"x"}), self.lines.append)
        before = {k: v for k, v in self.snapshot().items() if not k.startswith(".update/")}
        self.refused(lambda: fastball.swap(self.settings, new, self.lines.append), "VERSION is in use",
                     "still in place")
        after = {k: v for k, v in self.snapshot().items() if not k.startswith(".update/")}
        self.assertEqual(after, before)
        self.assertEqual(self.updates(), ["Fastball-0.2.2"])   # its empty old-<time> folder is gone
        # what is left of the new one is not complete: it is never put in place
        self.refused(lambda: fastball.swap(self.settings, new, self.lines.append), "not complete")

    def test_a_swap_that_could_not_be_undone_says_where_the_old_files_are(self):
        new = fastball.get(self.settings, self.entry({"Fastball-0.2.2/tools/fail": b"x",
                                                      "Fastball-0.2.2/tools/bad-undo": b"x"}), self.lines.append)
        message = self.refused(lambda: fastball.swap(self.settings, new, self.lines.append), ".update")
        self.assertNotIn("still in place", message)
        old, = [p for p in (self.setup_dir / ".update").iterdir() if p.name.startswith("old-")]
        self.assertTrue((old / "python").is_dir())
        old.rename(old.with_name("old-20260101-000000"))   # not made in the same second as the next one
        # pressing the button again gets it whole again and finishes
        entry = self.entry()
        fastball.swap(self.settings, fastball.get(self.settings, entry, self.lines.append), self.lines.append)
        self.assertEqual((self.setup_dir / "VERSION").read_text().strip(), NEW)

    def failing(self, *extra: str) -> Path:
        return fastball.get(self.settings, self.entry({f"Fastball-0.2.2/tools/{name}": b"x" for name in extra}),
                            self.lines.append)

    def test_a_second_failure_still_names_the_folder_with_the_only_copy(self):
        first = self.setup_dir / ".update" / "old-20260101-000000"   # of an earlier swap that was not undone
        first.mkdir(parents=True)
        (self.setup_dir / "bin").rename(first / "bin")
        new = self.failing("fail")                     # this one puts back everything it moved
        message = self.refused(lambda: fastball.swap(self.settings, new, self.lines.append), str(first), "only in")
        self.assertNotIn("still in place", message)

    def test_a_setup_that_may_be_a_mix_is_not_called_the_old_one(self):
        self.refused(lambda: fastball.swap(self.settings, self.failing("fail", "bad-undo"), self.lines.append))
        old, = [p for p in (self.setup_dir / ".update").iterdir() if p.name.startswith("old-")]
        old = old.rename(old.with_name("old-20260101-000000"))
        (self.setup_dir / "VERSION").write_text(OLD)   # every name is in the setup, the first ones are new files
        message = self.refused(lambda: fastball.swap(self.settings, self.failing("fail"), self.lines.append),
                               "mix of old and new files", str(old), "try again")
        self.assertNotIn("still in place", message)
        self.assertNotIn("only in", message)

    def test_a_swap_that_cannot_start_says_what_is_in_place(self):
        new = fastball.get(self.settings, self.entry(), self.lines.append)

        def said() -> str:
            with mock.patch.object(fastball.subprocess, "run", side_effect=OSError("blocked")):
                return self.refused(lambda: fastball.swap(self.settings, new, self.lines.append), "blocked")
        self.assertIn("the one you had is still in place", said())
        first = self.setup_dir / ".update" / "old-20260101-000000"   # of an earlier swap that was not undone
        first.mkdir()
        self.assertIn("the one you had is still in place", said())   # nothing is in it
        first.mkdir(exist_ok=True)
        (self.setup_dir / "VERSION").rename(first / "VERSION")
        message = said()
        self.assertIn(str(first), message)
        self.assertNotIn("still in place", message)
        shutil.rmtree(first)
        message = said()   # half a setup, and nothing says where the rest is
        self.assertIn("not complete", message)
        self.assertNotIn("still in place", message)

    def test_a_rollback_to_a_setup_without_what_newer_ones_have(self):
        (self.setup_dir / "Fastball.exe").rename(self.setup_dir / "MLBTS-Setup.exe")   # up to Fastball 0.1.5
        message = self.refused(lambda: fastball.swap(self.settings, self.failing("fail"), self.lines.append),
                               "VERSION is in use")
        self.assertIn("the one you had is still in place", message)
        new, real = self.failing("fail"), subprocess.run

        def run(*args, **kwargs):
            done = real(*args, **kwargs)
            (self.setup_dir / "bin" / "ninja.exe").unlink()   # this one did go missing
            return done
        with mock.patch.object(fastball.subprocess, "run", run):
            message = self.refused(lambda: fastball.swap(self.settings, new, self.lines.append), "not complete")
        self.assertNotIn("still in place", message)

    def test_a_strange_file_name_in_the_log_does_not_stop_the_undo(self):
        log = self.tmp / "log.txt"
        fake = self.tmp / "fake" / "installer"
        fake.mkdir(parents=True)
        (fake / "__init__.py").write_text("")
        (fake / "update.py").write_text("def apply(new, root, log):\n    log('bad \\udc81 name')\n"
                                        "    open(root, 'w').close()\n")
        here = f"import sys; sys.path.insert(0, {str(fake.parent)!r})\n"   # what the ._pth of Fastball's Python does
        run = subprocess.run([sys.executable, "-c", here + fastball.APPLY, "new", str(self.tmp / "went on"), str(log)],
                             cwd=str(fake.parent), capture_output=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertTrue((self.tmp / "went on").exists())
        self.assertIn("bad ? name", log.read_text(encoding="utf-8"))

    # -- whole -----------------------------------------------------------------------------------------------------
    def test_a_setup_is_whole_when_every_file_of_the_release_is_there(self):
        self.assertFalse(fastball.whole(self.settings, NEW))        # another version
        self.assertTrue(fastball.whole(self.settings, OLD))
        new = fastball.get(self.settings, self.entry(), self.lines.append)
        self.assertFalse(fastball.whole(self.settings, NEW))
        fastball.swap(self.settings, new, self.lines.append)
        self.assertTrue(fastball.whole(self.settings, NEW))
        (self.setup_dir / "installer" / "__init__.py").rename(self.tmp / "kept")   # not in NEEDED: the list has it
        self.assertFalse(fastball.whole(self.settings, NEW))
        (self.tmp / "kept").rename(self.setup_dir / "installer" / "__init__.py")
        shutil.rmtree(self.setup_dir / "python")
        self.assertFalse(fastball.whole(self.settings, NEW))
        self.settings.setup = None
        self.assertFalse(fastball.whole(self.settings, NEW))

    def test_without_a_file_list_the_needed_files_decide(self):
        self.assertTrue(fastball.whole(self.settings, OLD))
        (self.setup_dir / "bin" / "ninja.exe").unlink()
        self.assertFalse(fastball.whole(self.settings, OLD))

    def test_bytecode_is_not_part_of_what_is_checked(self):
        # the real release has 545 .pyc files, and Python writes them again on the first import, with another size
        cache = f"installer/__pycache__/update.{sys.implementation.cache_tag}.pyc"
        new = fastball.get(self.settings, self.entry({f"Fastball-0.2.2/{cache}": b"stale",
                                                      "Fastball-0.2.2/tools/__pycache__/build.pyc": b"x",
                                                      "Fastball-0.2.2/tools/old.pyc": b"x"}), self.lines.append)
        self.assertFalse([rel for rel in json.loads((new / fastball.MARK).read_text())["files"] if "pyc" in rel])
        fastball.swap(self.settings, new, self.lines.append)   # imports installer.update
        self.assertGreater((self.setup_dir / cache).stat().st_size, 5)   # so it did change during the swap
        self.assertTrue(fastball.whole(self.settings, NEW))
        (self.setup_dir / "tools" / "__pycache__" / "build.pyc").write_bytes(b"longer")
        (self.setup_dir / "tools" / "old.pyc").unlink()
        self.assertTrue(fastball.whole(self.settings, NEW))
        self.fake('say("start", steps=[]); say("error", text="no room"); say("end", result="failed"); sys.exit(1)')
        self.refused(self.rebuild, "no room")
        self.assertTrue(fastball.whole(self.settings, NEW))
        mark = json.loads((new / fastball.MARK).read_text())
        mark["files"][cache] = 5   # a list that has them
        (new / fastball.MARK).write_text(json.dumps(mark))
        self.assertTrue(fastball.whole(self.settings, NEW))

    def test_quick_answers_with_the_last_full_look(self):
        entry = self.entry()
        new = fastball.get(self.settings, entry, self.lines.append)
        with mock.patch.object(fastball, "_missing", wraps=fastball._missing) as looked:
            for _ in range(3):
                fastball.room(self.settings, entry, quick=True)
                self.assertFalse(fastball.whole(self.settings, NEW, quick=True))
            self.assertEqual(looked.call_count, 1)
            fastball.swap(self.settings, new, self.lines.append)
            looked.reset_mock()
            for _ in range(3):
                fastball.room(self.settings, entry, quick=True)
                self.assertTrue(fastball.whole(self.settings, NEW, quick=True))
            self.assertEqual(looked.call_count, 2)   # the setup, and what is left of the download
        (self.setup_dir / "installer" / "__init__.py").unlink()
        self.assertTrue(fastball.whole(self.settings, NEW, quick=True))
        self.assertFalse(fastball.whole(self.settings, NEW))
        self.assertFalse(fastball.whole(self.settings, NEW, quick=True))   # the full look counts for it too
        (self.setup_dir / "installer" / "__init__.py").write_text("")
        os.utime(self.setup_dir / "VERSION", ns=(1, 1))   # another swap
        self.assertTrue(fastball.whole(self.settings, NEW, quick=True))

    def test_a_failed_swap_is_not_answered_from_before_it(self):
        entry = self.entry({"Fastball-0.2.2/tools/fail": b"x"})
        new = fastball.get(self.settings, entry, self.lines.append)
        self.refused(lambda: fastball.swap(self.settings, new, self.lines.append))
        self.assertTrue((new / "VERSION").is_file())
        self.assertIsNone(fastball._mark(new, quick=True))

    def test_never_an_older_fastball(self):
        (self.setup_dir / "VERSION").write_text("0.3.0+1234567\n")
        new = fastball.get(self.settings, self.entry(), self.lines.append)
        self.refused(lambda: fastball.swap(self.settings, new, self.lines.append), "0.3.0", "newer")
        self.assertEqual((self.setup_dir / "VERSION").read_text(), "0.3.0+1234567\n")

    # -- going back to an older one ------------------------------------------------------------------------------
    def newer_setup(self, *more: str) -> None:
        """The Setup folder on Fastball 0.3.0, which has the entries `more` that no other Fastball has."""
        (self.setup_dir / "VERSION").write_text("0.3.0+1234567\n")
        (self.setup_dir / "tools" / "only-new.py").write_text("new")
        (self.setup_dir / "installer" / "layout.py").write_text(
            LAYOUT.replace("{more}", "".join(f", {name!r}" for name in more)))
        for name in more:
            if not (self.setup_dir / name).exists():
                (self.setup_dir / name).mkdir()
                (self.setup_dir / name / "big.bin").write_text("of the newer one")
        for name in ("logs", "temp", "MLBTS", "my notes"):
            (self.setup_dir / name).mkdir(exist_ok=True)
            (self.setup_dir / name / "mine.txt").write_text("mine")

    def go_back(self, **changes) -> None:
        new = fastball.get(self.settings, self.entry(**changes), self.lines.append)
        fastball.swap(self.settings, new, self.lines.append, back=True)

    def mine_is_there(self) -> None:
        for name in ("logs", "temp", "MLBTS", "my notes"):
            self.assertEqual((self.setup_dir / name / "mine.txt").read_text(), "mine", name)
        self.assertEqual((self.setup_dir / "launcher.json").read_text(), '{"dest": "x"}')

    def test_going_back_takes_out_what_only_the_newer_one_has(self):
        self.newer_setup("models", "README-3.txt")
        self.go_back()
        self.assertEqual((self.setup_dir / "VERSION").read_text().strip(), NEW)
        for gone in ("models", "README-3.txt", "tools/only-new.py"):
            self.assertFalse((self.setup_dir / gone).exists(), gone)
        self.mine_is_there()
        self.rebuild()
        self.assertFalse((self.setup_dir / ".update").exists())   # and it is no "only copy" of the player's
        self.mine_is_there()

    def test_a_swap_back_is_marked_until_the_game_is_built(self):
        self.newer_setup()
        self.assertFalse(fastball.going_back(self.settings))
        self.refused(lambda: self.go_back(extra={"Fastball-0.2.2/tools/fail": b"x"}), "still in place")
        self.assertFalse(fastball.going_back(self.settings))   # all of it was undone
        time.sleep(1.1)   # another old-<time>
        self.go_back()
        self.assertTrue(fastball.going_back(self.settings))
        for old in fastball._old_folders(self.setup_dir / ".update"):
            (old / "my notes 2").mkdir()   # it stays for that, but going back is done
        self.rebuild()
        self.assertTrue(self.updates())
        self.assertFalse(fastball.going_back(self.settings))

    def test_an_ordinary_swap_never_replaces_a_version_it_cannot_read(self):
        new = fastball.get(self.settings, self.entry(python=False), self.lines.append)
        for have in ("nightly", "v0.3.0-beta1+abc"):
            (self.setup_dir / "VERSION").write_text(have)
            self.refused(lambda: fastball.swap(self.settings, new, self.lines.append), have, "not changed")

    def test_a_look_at_the_game_ends_with_stop_and_after_a_while(self):
        new = fastball.get(self.settings, self.entry(), self.lines.append)
        self.record(exefs="code of 1.0.20", romfs="data of 1.0.20")
        (new / "installer" / "steps.py").write_text("import time\ntime.sleep(60)\n")
        began = time.monotonic()
        with mock.patch.object(fastball, "LOOK_TIME", 1):
            self.refused(lambda: fastball.check_game(self.settings, new, self.lines.append), "could not look",
                         "nothing was changed")
        timer = threading.Timer(1, fastball.stop)
        timer.start()
        self.addCleanup(timer.cancel)
        with self.assertRaises(fastball.Stopped):
            fastball.check_game(self.settings, new, self.lines.append)
        with self.assertRaises(fastball.Stopped):   # a stop() before it starts counts too
            fastball.check_game(self.settings, new, self.lines.append)
        self.assertLess(time.monotonic() - began, 30)

    def test_going_back_that_fails_puts_everything_back(self):
        self.newer_setup("models")
        before = {k: v for k, v in self.snapshot().items()}
        message = self.refused(lambda: self.go_back(extra={"Fastball-0.2.2/tools/fail": b"x"}), "VERSION is in use")
        self.assertIn("the one you had is still in place", message)
        self.assertEqual({k: v for k, v in self.snapshot().items() if not k.startswith(".update/")}, before)
        self.assertEqual(self.updates(), ["Fastball-0.2.2"])

    def test_going_back_never_starts_when_a_file_of_the_newer_one_is_held(self):
        self.newer_setup("models", "zoo")
        before, real = self.snapshot(), updater._move

        def held(src, dst):
            if Path(src).name == "zoo":
                raise PermissionError("zoo is in use")
            real(src, dst)
        new = fastball.get(self.settings, self.entry(), self.lines.append)
        with mock.patch.object(updater, "_move", held):
            message = self.refused(lambda: fastball.swap(self.settings, new, self.lines.append, back=True), "zoo is in use")
        self.assertIn("still in place", message)
        self.assertEqual({k: v for k, v in self.snapshot().items() if not k.startswith(".update/")}, before)

    def test_what_is_the_players_is_never_taken_for_the_newer_ones(self):
        # whatever a later Fastball may list: its own folders for the player, and what the manager works with
        self.settings.game = self.setup_dir / "Games" / "MLB"
        self.settings.game.mkdir(parents=True)
        self.newer_setup("Logs", "temp", "MLBTS", "launcher.json", ".update", "Games", "..", "tools/x", "models")
        self.go_back()
        self.mine_is_there()
        self.assertTrue(self.settings.game.is_dir())
        self.assertFalse((self.setup_dir / "models").exists())

    def test_a_newer_one_that_does_not_say_what_it_has_loses_nothing_more(self):
        for text in ("RELEASE_ENTRIES = tuple(find())", "def (", None):
            with self.subTest(text):
                shutil.rmtree(self.setup_dir / ".update", ignore_errors=True)   # the next one is in the same second
                self.newer_setup("models")
                path = self.setup_dir / "installer" / "layout.py"
                path.unlink() if text is None else path.write_text(text)
                self.go_back()
                self.assertTrue((self.setup_dir / "models" / "big.bin").is_file())
                self.assertEqual((self.setup_dir / "VERSION").read_text().strip(), NEW)

    def test_a_swap_back_that_was_cut_short_is_finished_by_the_next(self):
        self.newer_setup("models")
        # the PC went off after the newer one's own files were out and half of the rest was moved
        old = self.setup_dir / ".update" / "old-20261223-100000"
        old.mkdir(parents=True)
        for name in ("models", "Fastball.exe", "python", "installer", "VERSION"):
            (self.setup_dir / name).rename(old / name)
        self.go_back()
        self.assertTrue(fastball.whole(self.settings, NEW))
        self.rebuild()
        self.assertFalse((self.setup_dir / ".update").exists())
        self.mine_is_there()

    def record(self, **keys) -> None:
        (self.game / "game" / "exefs").mkdir(parents=True, exist_ok=True)
        (self.game / "game" / "exefs" / "main").write_text("x")
        (self.game / "fastball-install.json").write_text(json.dumps(
            {"release": "0.3.0+1234567", "steps": {name: {"key": key} for name, key in keys.items()}}))

    def test_an_older_one_that_can_use_the_games_files(self):
        self.record(exefs="code of 1.0.20", romfs="data of 1.0.20", build="x", something_new="y")
        new = fastball.get(self.settings, self.entry(), self.lines.append)
        before = self.snapshot()
        fastball.check_game(self.settings, new, self.lines.append)
        self.assertEqual(self.snapshot(), before)

    def test_an_older_one_that_would_ask_for_the_game_dump_is_refused(self):
        entry, before = self.entry(), self.snapshot()
        for keys in ({"exefs": "code of 1.0.25", "romfs": "data of 1.0.20"},
                     {"exefs": "code of 1.0.20", "romfs": "data of 1.0.25"}, {}):
            with self.subTest(keys):
                new = fastball.get(self.settings, entry, self.lines.append)
                self.record(**keys)
                self.refused(lambda: fastball.check_game(self.settings, new, self.lines.append),
                             "Fastball 0.2.2 cannot use the game files", "nothing was changed")
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(self.updates(), [])   # its download is of no use
        self.refused(lambda: fastball.check_game(self.settings, self.setup_dir, self.lines.append), "cannot use")
        self.assertEqual(self.snapshot(), before)   # the setup itself, when it is that version already: it stays

    def test_a_look_at_the_game_that_does_not_work_refuses_too(self):
        new = fastball.get(self.settings, self.entry(), self.lines.append)
        (self.game / "fastball-install.json").write_text("{")
        self.refused(lambda: fastball.check_game(self.settings, new, self.lines.append), "nothing was changed")
        (new / "python" / "python.exe").unlink()
        self.refused(lambda: fastball.check_game(self.settings, new, self.lines.append), "nothing was changed")

    def test_a_download_that_is_gone_from_github(self):
        entry, before = self.entry(python=False), self.snapshot()
        for code, text in ((404, "can no longer be downloaded"), (410, "can no longer be downloaded"),
                           (503, "check your internet connection")):
            error = urllib.error.HTTPError("https://x/y.zip", code, "Not Found", {}, io.BytesIO())
            with self.subTest(code), mock.patch.object(fastball.releases, "_open", side_effect=error):
                said = self.refused(lambda: fastball.get(self.settings, entry, self.lines.append), text, "0.2.2")
                self.assertEqual(said.count(". "), 0)   # one sentence
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.setup_dir / ".update").exists())

    # -- rebuild ---------------------------------------------------------------------------------------------------
    def test_a_good_rebuild(self):
        self.rebuild()
        seen = json.loads((self.setup_dir / "seen.json").read_text())
        self.assertEqual(seen["argv"], ["--dest", str(self.game)])   # nothing else: the player's options stay
        self.assertEqual(Path(seen["cwd"]), self.setup_dir)
        self.assertEqual((seen["isolated"], seen["utf8"]), (1, 1))
        self.assertEqual(self.progress, [("Check the PC", None, None), ("Build the game", None, None),
                                         ("Translating the code to C", None, None), ("Compiling", 3, 9)])
        self.assertIn("DLSS\u2122 could not be downloaded.", "\n".join(self.lines))

    def test_amounts_in_bytes_are_reported_in_megabytes(self):
        self.fake('''
            say("progress", text="Downloading DLSS", done=5242880, total=60000000, unit="bytes")
            installed(); say("end", result="ok")
        ''')
        self.rebuild()
        self.assertEqual(self.progress, [("Downloading DLSS (MB)", 5.2, 60.0)])

    def test_options_reach_the_installer_in_order(self):
        flags = ["--no-diamond-dynasty", "--packages", "--equipment"]
        self.rebuild(options=flags)
        seen = json.loads((self.setup_dir / "seen.json").read_text())
        self.assertEqual(seen["argv"], ["--dest", str(self.game), *flags])
        for flag in ("--no-equipment", "--no-packages", "--diamond-dynasty"):
            with self.subTest(flag):
                self.rebuild(options=(flag,))
                seen = json.loads((self.setup_dir / "seen.json").read_text())
                self.assertEqual(seen["argv"], ["--dest", str(self.game), flag])

    def test_an_unknown_option_is_refused_before_anything_starts(self):
        for options in (["--packages", "--shortcut"], ["--dest"], ["--packages=1"], ["--pack"], [""], [None],
                        "--packages"):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.rebuild(options=options)
        self.assertFalse((self.setup_dir / "seen.json").exists())

    def test_a_warning_with_result_ok_is_a_success_that_reports_it(self):
        warning = "Diamond Dynasty is on, but some downloads failed (card pictures)."
        self.fake(f'''
            say("warning", text={warning!r})
            say("warning", text="a second one")
            installed(); say("end", result="ok")
        ''')
        self.assertEqual(self.rebuild(options=["--diamond-dynasty"]), [warning, "a second one"])
        self.assertIn(warning, "\n".join(self.lines))
        self.fake('installed(); say("end", result="ok")')
        self.assertEqual(self.rebuild(), [])

    def test_the_installer_runs_hidden_and_below_normal(self):
        with mock.patch.object(procs.subprocess, "Popen", wraps=subprocess.Popen) as popen:
            self.rebuild()
        argv, flags = popen.call_args.args[0], popen.call_args.kwargs["creationflags"]
        self.assertEqual(argv, [str(self.setup_dir / "python" / "python.exe"), "-I", "-X", "utf8", "-m", "installer",
                                "--dest", str(self.game)])
        self.assertEqual(flags, subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)

    def test_a_failed_rebuild_raises_the_last_error(self):
        self.fake('''
            say("error", text="the first")
            say("error", text="mlb.exe is in use: close the game and run the setup again.", step="build")
            say("end", result="failed", seconds=1)
            sys.exit(1)
        ''')
        self.assertEqual(self.refused(self.rebuild), "mlb.exe is in use: close the game and run the setup again.")

    def test_a_failed_tool_is_one_sentence_and_where_the_log_is(self):
        log = str(self.setup_dir / "logs" / "setup-1.log")
        self.fake(f'''
            say("start", release="x", log={log!r}, steps=[])
            say("error", text="build.py failed (exit code 1):\\nline 1\\nline 2\\nld.lld: error: x")
            say("end", result="failed"); sys.exit(1)
        ''')
        self.assertEqual(self.refused(self.rebuild), f"build.py failed (exit code 1); the details are in {log}.")
        self.assertIn("ld.lld: error: x", "\n".join(self.lines))

    def test_the_installers_log_is_given_to_the_caller(self):
        log, seen = str(self.setup_dir / "logs" / "setup-1.log"), []
        self.fake(f'say("start", release="x", log={log!r}, steps=[]); installed(); say("end", result="ok")')
        self.rebuild(on_log=seen.append)
        self.assertEqual(seen, [Path(log)])
        self.fake('say("start", release="x", log=None, steps=[]); installed(); say("end", result="ok")')
        self.rebuild(on_log=seen.append)
        self.assertEqual(len(seen), 1)

    def test_only_end_ok_with_exit_code_0_is_success(self):
        cases = {"no end": 'installed()', "ok but exit 1": 'installed(); say("end", result="ok"); sys.exit(1)',
                 "cancelled": 'installed(); say("end", result="cancelled"); sys.exit(3)',
                 "cancelled, exit 0": 'installed(); say("end", result="cancelled")',
                 "failed, exit 0": 'installed(); say("end", result="failed")'}
        for label, code in cases.items():
            with self.subTest(label):
                self.fake(code)
                self.refused(self.rebuild, "did not finish", str(self.setup_dir / "logs"))

    def test_output_that_is_not_events(self):
        self.fake('''
            print("Traceback (most recent call last):"); print("[1, 2]"); print('{"no": "type"}'); print('"text"')
            print(json.dumps({"type": "progress", "text": 5, "done": "x", "total": []}), flush=True)
            print("ImportError: no module named x", file=sys.stderr)
            sys.exit(1)
        ''')
        self.refused(self.rebuild, "ImportError: no module named x")
        self.assertIn("Traceback (most recent call last):", "\n".join(self.lines))
        self.fake('print("a stray line")\n' + GOOD)
        self.rebuild()   # stray lines do not stop a good run

    def test_a_rebuild_that_left_another_release_in_the_game_folder(self):
        self.fake('say("end", result="ok")')
        (self.game / "fastball-install.json").write_text(json.dumps({"release": "0.1.9+0", "steps": {}}))
        self.refused(self.rebuild, "0.1.9+0")

    def test_a_game_folder_fastball_did_not_install_is_refused(self):
        (self.game / "fastball-install.json").unlink()
        self.refused(self.rebuild, str(self.game))
        self.assertFalse((self.setup_dir / "seen.json").exists())
        (self.game / "mlbts-install.json").write_text("{}")   # its name up to Fastball 0.1.5
        self.rebuild()

    def test_a_setup_without_its_python(self):
        shutil.rmtree(self.setup_dir / "python")
        self.refused(self.rebuild, "python.exe")
        self.assertIsNone(fastball._current)

    def test_an_error_in_the_callback_ends_the_installer(self):
        self.fake('say("progress", text="x"); time.sleep(60)')
        started = time.monotonic()
        with self.assertRaises(ZeroDivisionError):
            fastball.rebuild(self.settings, self.lines.append, lambda *_args: 1 / 0)
        self.assertLess(time.monotonic() - started, 20)
        self.assertIsNone(fastball._current)

    # -- what is left over -------------------------------------------------------------------------------------------
    def swapped(self) -> Path:
        """The setup after a swap; its old-<time> folder."""
        new = fastball.get(self.settings, self.entry(), self.lines.append)
        fastball.swap(self.settings, new, self.lines.append)
        return next(p for p in (self.setup_dir / ".update").iterdir() if p.name.startswith("old-"))

    def test_a_good_rebuild_tidies_the_update_folder(self):
        self.swapped()
        self.rebuild()
        self.assertFalse((self.setup_dir / ".update").exists())
        self.assertTrue((self.setup_dir / "python" / "python.exe").is_file())

    def test_a_failed_rebuild_keeps_the_old_files(self):
        old = self.swapped()
        self.fake('say("error", text="no room"); say("end", result="failed"); sys.exit(1)')
        self.refused(self.rebuild, "no room")
        self.assertEqual((old / "VERSION").read_text().strip(), OLD)

    BROKEN = 'raise ImportError("no module named x")'

    def test_a_setup_whose_installer_does_not_start_is_downloaded_again(self):
        # no list of its files is left (it is in use for a while, or Fastball's own updater put it there)
        for code in ('say("start", steps=[]); sys.exit(1)', 'sys.exit(2)'):   # it did start; a flag it does not know
            with self.subTest(code):
                self.fake(code)
                self.refused(self.rebuild)
                self.assertTrue(fastball.whole(self.settings, OLD))
        self.fake(self.BROKEN)
        self.refused(self.rebuild, "no module named x")
        self.assertFalse(fastball.whole(self.settings, OLD))
        self.assertIn("downloads it again", self.lines[-1])
        self.fake(GOOD)   # it starts after all
        self.rebuild()
        self.assertTrue(fastball.whole(self.settings, OLD))
        self.assertFalse((self.setup_dir / ".update").exists())

    def test_an_installer_that_never_starts_is_downloaded_only_once(self):
        # an antivirus that blocks Python, say: a setup like its verified download is not downloaded again
        (self.setup_dir / "VERSION").write_text(NEW)
        entry = self.entry()
        self.fake(self.BROKEN)
        with mock.patch.object(fastball.releases, "_fetch", wraps=fastball.releases._fetch) as fetch:
            for press in range(4):
                if not fastball.whole(self.settings, NEW):
                    fastball.swap(self.settings, fastball.get(self.settings, entry, self.lines.append),
                                  self.lines.append)
                if press == 2:   # not even Python starts
                    with mock.patch.object(procs.Job, "popen", side_effect=OSError("access denied")):
                        self.refused(self.rebuild, "access denied", "antivirus")
                else:
                    self.refused(self.rebuild, "no module named x")
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(len([name for name in self.updates() if name.startswith("old-")]), 1)
        self.assertTrue(fastball.whole(self.settings, NEW))

    def test_a_stopped_installer_does_not_make_the_setup_broken(self):
        self.fake('time.sleep(60)')
        timer = threading.Timer(1, fastball.stop)
        timer.start()
        self.addCleanup(timer.cancel)
        with self.assertRaises(fastball.Stopped):
            self.rebuild()
        self.assertTrue(fastball.whole(self.settings, OLD))

    def test_the_only_copy_of_something_is_never_deleted(self):
        old = self.swapped()
        (old / "my notes").mkdir()                              # nothing of that name is in the setup folder
        (old / "my notes" / "a.txt").write_text("mine")
        whole = self.setup_dir / ".update" / "old-20260101-000000"
        whole.mkdir()
        (whole / "VERSION").write_text("0.1.9+0")               # an earlier one: the setup folder has its VERSION
        (whole / "MLBTS-Setup.exe").write_text("MZ")            # and the launcher Fastball no longer has
        others = [self.setup_dir / ".update" / "old photos", self.setup_dir / ".update" / "Fastball-0.3.0"]
        for other in others:
            other.mkdir()
        self.rebuild()
        self.assertEqual((old / "my notes" / "a.txt").read_text(), "mine")
        self.assertTrue((old / "VERSION").is_file())            # all of that folder stays
        self.assertFalse(whole.exists())
        self.assertTrue(all(other.is_dir() for other in others))
        self.assertIn("my notes", "\n".join(self.lines))

    def test_leftovers_that_cannot_be_deleted_do_not_fail_the_rebuild(self):
        old = self.swapped()
        with mock.patch.object(fastball.releases, "_rmtree", side_effect=PermissionError("in use")), \
                mock.patch.object(fastball, "REMOVE_WAIT", 0):
            self.rebuild()
        self.assertTrue(old.exists())
        self.assertIn(str(old), "\n".join(self.lines))

    def test_a_file_held_for_a_moment_is_deleted_a_little_later(self):
        folder, real, tries = self.tmp / "held", fastball.releases._rmtree, []
        folder.mkdir()

        def rmtree(path):
            tries.append(path)
            if len(tries) < 3:
                raise PermissionError("in use")
            real(path)
        with mock.patch.object(fastball.releases, "_rmtree", rmtree), mock.patch.object(fastball, "REMOVE_WAIT", 0):
            fastball._remove(folder)
        self.assertEqual(len(tries), 3)
        self.assertFalse(folder.exists())

    # -- stop ----------------------------------------------------------------------------------------------------------
    def test_stop_ends_the_installer_and_its_tools_and_nothing_else(self):
        self.fake('''
            tool = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(60)"])
            say("progress", text="ready", done=os.getpid(), total=tool.pid)
            time.sleep(60)
        ''')
        other = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(60)"],
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        ready, pids = threading.Event(), []

        def progress(_text, done, total):
            pids.extend((done, total))
            ready.set()

        def stop():
            ready.wait(30)
            fastball.stop()
        stopper = threading.Thread(target=stop)
        stopper.start()
        started = time.monotonic()
        with self.assertRaises(fastball.Stopped):
            fastball.rebuild(self.settings, self.lines.append, progress)
        stopper.join()
        self.assertLess(time.monotonic() - started, 40)
        self.assertEqual(len(pids), 2)
        for pid in pids:
            self.assertTrue(updater.wait_for_exit(pid, 10), pid)
        self.assertIsNone(other.poll())

    def test_stop_before_the_installer_starts_counts(self):
        fastball.stop()
        with self.assertRaises(fastball.Stopped):
            self.rebuild()
        self.assertFalse((self.setup_dir / "seen.json").exists())   # it never started
        fastball.begin()   # the next job
        self.rebuild()

    def test_a_tool_left_running_ends_with_the_installer(self):
        self.fake('''
            tool = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(60)"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            say("progress", text="ready", done=1, total=tool.pid)
            installed(); say("end", result="ok")
        ''')
        self.rebuild()
        self.assertTrue(updater.wait_for_exit(self.progress[0][2], 10))


class ProgramsTests(unittest.TestCase):
    """procs.running_programs: tasklist's rows of the names asked for, each with its program's full path."""

    def test_running_programs(self):
        rows = ('"System","4","Services","0","144 K"\r\n"Fastball.exe","12","Console","1","9 K"\r\n'
                '"pythonw.exe","34","Console","1","9 K"\r\n"python.exe","56","Console","1","9 K"\r\n')
        paths = {12: r"D:\F\Fastball.exe", 34: None}
        with mock.patch.object(procs, "_run", return_value=rows), \
                mock.patch.object(procs.updater, "image", side_effect=paths.get):
            self.assertEqual(procs.running_programs({"fastball.exe", "pythonw.exe"}),
                             [{"pid": 12, "name": "fastball.exe", "exe": r"D:\F\Fastball.exe"},
                              {"pid": 34, "name": "pythonw.exe", "exe": ""}])

    def test_this_program_is_found(self):
        exe = Path(updater.image(os.getpid()))
        found = [p for p in procs.running_programs({exe.name.lower()}) if p["pid"] == os.getpid()]
        self.assertEqual([Path(p["exe"]) for p in found], [exe])


if __name__ == "__main__":
    unittest.main()
