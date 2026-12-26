"""Texture mods in the game-file layer: a mod's textures/<path>/<PACK>.TEX/<name>.png pictures go into that pack
when Play runs (built by app/texworker.py under the setup's Python), come out again when the mod is switched off,
and every check is made before anything in the game changes.

Packs are made by tests/test_tex_tx12.py's make_pack; no game data. Tests that run the worker for real need numpy
(the PATH Python's); the rest run anywhere.
"""
import dataclasses
import importlib.util
import io
import json
import shutil
import sys
import tempfile
import time
import zlib
from pathlib import Path
from unittest import mock

from app import applier, launcher, layer, library, mods, packs, server
from app.tex import png, tx12
from tests.fixtures import PackFixture
from tests.test_tex_tx12 import chain, make_pack, rand, spec, stored

HAVE_NUMPY = importlib.util.find_spec("numpy") is not None
if HAVE_NUMPY:
    import numpy as np
    from app.tex import pixels

import unittest

PACK = "NSW/UNIFORMS/TEAM.TEX"
PACK2 = "NSW/UNIFORMS/OTHER.TEX"
BC1, RGBA8, ASTC = 0x0D, 0x02, 0x59
RED, GREEN, BLUE = (255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255)
needs_numpy = unittest.skipUnless(HAVE_NUMPY, "the texture worker needs numpy")


def _entry(name, fmt, w, h, mips, seed):
    data = rand(seed, sum(chain(fmt, w, h, mips)))
    return spec(name, fmt, w, h, mips, [(0, mips, stored(data))], data=data)


def team_pack(path, logo_seed=4):
    """Two entries called jersey-color (names repeat in the game's packs, in any case), a logo, an ASTC mask."""
    path.parent.mkdir(parents=True, exist_ok=True)
    return make_pack(path, [_entry("Jersey-Color", BC1, 16, 16, 3, 1), _entry("jersey-color", BC1, 16, 16, 3, 2),
                            _entry("logo", RGBA8, 8, 8, 1, logo_seed), _entry("face-mask", ASTC, 12, 12, 1, 3)])


def png_bytes(w, h, colour):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "x.png"
        png.write(path, w, h, bytes(colour) * (w * h))
        return path.read_bytes()


def picture_bytes(rgba):
    """A PNG of an (h, w, 4) uint8 picture."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "x.png"
        png.write(path, rgba.shape[1], rgba.shape[0], rgba.tobytes())
        return path.read_bytes()


class TextureLayer(PackFixture):
    def setUp(self):
        super().setUp()
        self.original = team_pack(self.romfs / PACK)
        with self.tsv.open("ab") as f:
            f.write(f"{len(self.original)}\t999\t/{PACK}\r\n".encode())

    # helpers -------------------------------------------------------------------------------------------------------
    def tex_mod(self, folder, pictures, manifest=None):
        """A mod whose textures/ folder holds {path under textures: png bytes}."""
        return self.pack(folder, pictures, manifest, sub="textures")

    def wanted(self, *ids):
        by_id = {m.id: m for m in self.all_mods()}
        return [by_id[i] for i in ids]

    def run_sync(self, *ids, log=None):
        layer.sync(self.settings, self.wanted(*ids), log or (lambda line: None))

    def game_pack(self):
        return tx12.Pack.read(self.romfs / PACK)

    def colour(self, pack, entry):
        """Level 0's mean colour of an entry's opaque texels (an opaque picture keeps the original's alpha: the
        random originals here have see-through BC1 texels, which BC1 keeps black)."""
        pic = pixels.decode(entry.fmt, entry.width, entry.height, pack.unpacked(entry))
        texels = pic[pic[..., 3] == 255] if entry.fmt == BC1 else pic.reshape(-1, 4)   # RGBA8 keeps colour anyway
        self.assertGreater(len(texels), 0)
        return tuple(int(round(v)) for v in texels[:, :3].mean(0))

    def assert_colour(self, pack, entry, rgba):
        got = self.colour(pack, entry)
        self.assertTrue(all(abs(a - b) <= 8 for a, b in zip(got, rgba[:3])), (entry.name, got, rgba))

    def untouched(self, pack, name, index):
        """Entry `index` (named `name`) holds the original pack's data."""
        old = tx12.Pack(PACK, self.original)
        self.assertEqual(pack.unpacked(pack.entries[index]), old.unpacked(old.entries[index]), name)

    # tests ---------------------------------------------------------------------------------------------------------
    @needs_numpy
    def test_texture_mod_builds_pack_and_restores_on_off(self):
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED)})
        lines = []
        self.run_sync("a", log=lines.append)
        self.assertIn(f"Building textures for {PACK} (1 picture) ...", lines)
        self.assertIn("Building textures: pack 1 of 1", lines)
        pack = self.game_pack()
        self.assert_colour(pack, pack.entries[0], RED)
        self.untouched(pack, "logo", 2)
        self.untouched(pack, "face-mask", 3)
        self.assertEqual((self.backups() / "romfs" / PACK).read_bytes(), self.original)
        self.assertEqual(self.tsv_sizes()["/" + PACK], (self.romfs / PACK).stat().st_size)
        self.assertEqual(layer.mod_state(self.settings, self.mod("a"), self.wanted("a")), "on")
        self.assertFalse(layer.needs_sync(self.settings, self.wanted("a")))

        self.run_sync()
        self.assertEqual((self.romfs / PACK).read_bytes(), self.original)
        self.assertFalse(self.backups().exists())

    @needs_numpy
    def test_later_mod_wins_per_texture(self):
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED),
                           f"{PACK}/logo.png": png_bytes(8, 8, BLUE)})
        self.tex_mod("b", {f"{PACK}/jersey-color.png": png_bytes(16, 16, GREEN)})
        plan = layer.targets(self.wanted("a", "b"))
        self.assertEqual(layer.wins(plan), {"b": {"a": 1}})
        self.run_sync("a", "b")
        pack = self.game_pack()
        self.assert_colour(pack, pack.entries[0], GREEN)
        self.assert_colour(pack, pack.entries[2], BLUE)
        # different names: combined, nobody wins
        self.tex_mod("c", {f"{PACK}/logo.png": png_bytes(8, 8, RED)})
        self.tex_mod("d", {f"{PACK}/jersey-color.png": png_bytes(16, 16, BLUE)})
        self.assertEqual(layer.wins(layer.targets(self.wanted("c", "d"))), {})

    @needs_numpy
    def test_whole_file_then_textures_on_top(self):
        other = team_pack(Path(self._tmp.name) / "other" / "TEAM.TEX", logo_seed=99)
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED)})   # first in library order
        self.pack("w", {PACK: other})                                              # a whole file, later
        plan = layer.targets(self.wanted("a", "w"))
        self.assertEqual(layer.wins(plan), {})
        self.run_sync("a", "w")
        pack, whole = self.game_pack(), tx12.Pack(PACK, other)
        self.assert_colour(pack, pack.entries[0], RED)
        self.assertEqual(pack.unpacked(pack.entries[2]), whole.unpacked(whole.entries[2]))   # w's logo
        self.assertNotEqual(pack.unpacked(pack.entries[2]),
                            tx12.Pack(PACK, self.original).unpacked(tx12.Pack(PACK, self.original).entries[2]))

    @needs_numpy
    def test_suffix_and_case_match_all_entries(self):
        self.tex_mod("a", {f"{PACK.lower()}/JERSEY-COLOR__home.png": png_bytes(32, 32, GREEN)})
        part = layer.texture_parts(self.mod("a"))
        self.assertEqual([(rel, p.kind, p.detail) for rel, p in part], [(PACK, "texture", "jersey-color")])
        self.run_sync("a")
        pack = self.game_pack()
        for entry in pack.entries[:2]:
            self.assertEqual((entry.width, entry.height), (32, 32))   # 2x larger goes in at its own size
            self.assert_colour(pack, entry, GREEN)

    def refuses(self, ids, text):
        """Play's checks and the sync itself refuse with `text`, and nothing in the game changes."""
        before = self.snapshot()
        self.assertEqual(launcher.files_block(set(ids), self.all_mods(), self.settings), text)
        with self.assertRaises(layer.LayerError) as ctx:
            self.run_sync(*ids)
        self.assertEqual(str(ctx.exception), text)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.backups().exists())

    def test_unknown_texture_name_refuses(self):
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED),
                           f"{PACK}/jersey-colour.png": png_bytes(16, 16, RED)}, {"name": "Kits"})
        with mock.patch("app.layer._run_worker") as worker:
            self.refuses({"a"}, f"Kits replaces jersey-colour, which {PACK} does not have.")
        worker.assert_not_called()

    def test_astc_texture_refuses_play(self):
        self.tex_mod("a", {f"{PACK}/face-mask.png": png_bytes(12, 12, RED)}, {"name": "Faces"})
        with mock.patch("app.layer._run_worker") as worker:
            self.refuses({"a"}, f"Faces replaces face-mask in {PACK}, which uses a texture format the manager "
                                "can't change yet.")
        worker.assert_not_called()

    def test_png_outside_pack_folder_refuses(self):
        self.tex_mod("a", {"NSW/UNIFORMS/jersey-color.png": png_bytes(16, 16, RED)}, {"name": "Loose"})
        text = "Loose has a picture NSW/UNIFORMS/jersey-color.png that is not inside a texture pack folder."
        with self.assertRaises(layer.LayerError) as ctx:
            layer.texture_parts(self.mod("a"))
        self.assertEqual(str(ctx.exception), text)
        self.refuses({"a"}, text)

    def test_png_too_big_refuses(self):
        big = bytearray(png_bytes(1, 1, RED))
        big[16:24] = (20000).to_bytes(4, "big") + (4).to_bytes(4, "big")   # only the header is read
        self.tex_mod("a", {f"{PACK}/logo.png": bytes(big)}, {"name": "Huge"})
        before = self.snapshot()
        why = launcher.files_block({"a"}, self.all_mods(), self.settings)
        self.assertTrue(why.startswith(f"Huge has a picture {PACK}/logo.png the manager can't use:"), why)
        with self.assertRaises(layer.LayerError):
            self.run_sync("a")
        self.assertEqual(self.snapshot(), before)

    def test_worker_failure_changes_nothing(self):
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED)})
        scripts = Path(self._tmp.name) / "scripts"
        scripts.mkdir()
        (scripts / "fail.py").write_text("import sys\nprint('boom')\nsys.exit(1)\n", encoding="utf-8")
        (scripts / "garbled.py").write_text("print('hello there')\n", encoding="utf-8")
        (scripts / "refuse.py").write_text(
            "import json\nprint(json.dumps({'ok': False, 'error': 'The picture is odd.'}))\n", encoding="utf-8")
        cases = [("fail", {"app.layer.TEXWORKER": scripts / "fail.py"}),
                 ("garbled", {"app.layer.TEXWORKER": scripts / "garbled.py"}),
                 ("refuse", {"app.layer.TEXWORKER": scripts / "refuse.py"}),
                 ("no python", {"app.layer._worker_python": lambda settings: str(scripts / "no" / "python.exe")})]
        before = self.snapshot()
        for label, patches in cases:
            with self.subTest(label):
                stack = [mock.patch(k, v) for k, v in patches.items()]
                for p in stack:
                    p.start()
                try:
                    with self.assertRaises(applier.StepFailed) as ctx:
                        self.go({"a"})
                finally:
                    for p in stack:
                        p.stop()
                self.assertIn(f"The textures for {PACK} (1 picture) could not be built, so nothing was "
                              "changed.", str(ctx.exception))
                if label == "refuse":
                    self.assertIn("The picture is odd.", str(ctx.exception))
                self.assertEqual(self.snapshot(), before)
                self.assertFalse((self.backups() / "romfs").exists())
                self.assertEqual(list((self.settings.state / "cache" / "tex").glob("*.TEX")), [])

    def fake_worker(self, body):
        """A worker script; returns the mock.patch that makes the layer run it."""
        folder = Path(self._tmp.name) / "workers"
        folder.mkdir(exist_ok=True)
        path = folder / f"w{len(list(folder.iterdir()))}.py"
        path.write_text(body, encoding="utf-8")
        return mock.patch("app.layer.TEXWORKER", path)

    def test_silent_worker_is_stopped_and_changes_nothing(self):
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED)})
        before = self.snapshot()
        silent = self.fake_worker("import time\nprint('progress 0 1', flush=True)\ntime.sleep(60)\n")
        started = time.monotonic()
        with silent, mock.patch("app.layer.TEX_IDLE", 1), self.assertRaises(layer.LayerError) as ctx:
            self.run_sync("a")
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual(str(ctx.exception), f"The textures for {PACK} (1 picture) could not be built, so nothing "
                                             "was changed. It said nothing for 1 seconds, so it was stopped.")
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.backups().exists())
        # the overall cap stops a worker that keeps talking
        chatty = self.fake_worker("import time\nwhile True:\n    print('reading', flush=True)\n"
                                  "    time.sleep(0.2)\n")
        with chatty, mock.patch("app.layer.TEX_TIMEOUT", 2), self.assertRaises(layer.LayerError) as ctx:
            self.run_sync("a")
        self.assertIn("in all, so it was stopped.", str(ctx.exception))
        self.assertEqual(self.snapshot(), before)

    def test_worker_is_stopped_when_the_manager_leaves_early(self):
        """Anything that ends the read loop before the worker's end (here the log failing) stops the worker."""
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED)})
        hung = self.fake_worker("import time\nprint('progress 1 1', flush=True)\ntime.sleep(60)\n")
        procs_ = []
        real = layer.subprocess.Popen

        def popen(*args, **kw):
            procs_.append(real(*args, **kw))
            return procs_[-1]

        def log(line):
            if line.endswith("1 of 1 picture"):
                raise RuntimeError("log gone")
        started = time.monotonic()
        with hung, mock.patch("app.layer.subprocess.Popen", side_effect=popen), \
                self.assertRaises(RuntimeError):
            self.run_sync("a", log=log)
        self.assertLess(time.monotonic() - started, 30)
        self.assertIsNotNone(procs_[0].poll())
        self.assertTrue(procs_[0].stdout.closed)

    def test_slow_worker_that_keeps_talking_is_not_stopped(self):
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED)})
        slow = self.fake_worker(
            "import json, shutil, sys, time\n"
            "job = json.load(open(sys.argv[1], encoding='utf-8'))\n"
            "for i in range(6):\n"
            "    print('reading x', flush=True)\n"
            "    time.sleep(0.4)\n"
            "print('progress 1 1', flush=True)\n"
            "shutil.copyfile(job['pack'], job['out'])\n"
            "with open(job['out'], 'ab') as f:\n"
            "    f.write(b'slow')\n"
            "print(json.dumps({'ok': True, 'notes': []}))\n")
        lines = []
        with slow, mock.patch("app.layer.TEX_IDLE", 1):
            self.run_sync("a", log=lines.append)
        self.assertEqual((self.romfs / PACK).read_bytes(), self.original + b"slow")
        self.assertIn(f"{PACK}: 1 of 1 picture", lines)

    @needs_numpy
    def test_non_ascii_picture_name_goes_in(self):
        """A picture whose file name is outside the Windows code page: the worker's lines are UTF-8 both ends."""
        self.tex_mod("a", {f"{PACK}/jersey-color__日本.png": png_bytes(16, 16, RED)})
        self.run_sync("a")
        pack = self.game_pack()
        self.assert_colour(pack, pack.entries[0], RED)

    @needs_numpy
    def test_worker_talks_while_it_reads_a_big_picture(self):
        """Decoding a big PNG and encoding each entry print lines, so the idle timeout only stops a hung worker."""
        big = Path(self._tmp.name) / "big.png"
        png.write(big, 64, 700, bytes(RED) * (64 * 700))
        job = Path(self._tmp.name) / "job.json"
        out = Path(self._tmp.name) / "out.TEX"
        job.write_text(json.dumps({"pack": str(self.romfs / PACK), "out": str(out),
                                   "replace": [{"name": "jersey-color", "png": str(big)}]}), encoding="utf-8")
        argv = [sys.executable, "-c", layer.procs.BOOT, str(layer.TEXWORKER), str(job)]
        env = {k: v for k, v in layer.os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
        done = layer.subprocess.run(argv, capture_output=True, env=env, timeout=300)
        lines = done.stdout.decode("utf-8").splitlines()
        self.assertEqual(done.returncode, 0, lines)
        rows = [line for line in lines if line.startswith("reading big.png: row ")]
        self.assertGreaterEqual(len(rows), 2, lines)
        self.assertIn("encoded jersey-color 1 of 2", lines)
        self.assertIn("encoded jersey-color 2 of 2", lines)
        self.assertLess(lines.index(rows[0]), lines.index("progress 1 1"))
        self.assertTrue(out.is_file())

    def test_worker_answers_plainly_without_numpy_or_a_job(self):
        from app import texworker
        job = Path(self._tmp.name) / "job.json"
        job.write_text(json.dumps({"pack": str(self.romfs / PACK), "out": str(Path(self._tmp.name) / "out.TEX"),
                                   "replace": []}), encoding="utf-8")
        for argv, error in (([None, str(job)], "has no numpy, which it needs."),
                            ([None, str(job) + ".missing"], "The texture builder was given no job it could read.")):
            with mock.patch.dict(sys.modules, {"numpy": None}), \
                    mock.patch("builtins.print") as said:
                self.assertEqual(texworker.main(argv), 1)
            answer = json.loads(said.call_args.args[0])
            self.assertFalse(answer["ok"])
            self.assertIn(error, answer["error"])
        self.assertFalse((Path(self._tmp.name) / "out.TEX").exists())

    def test_worker_command(self):
        """The setup's Python, isolated, through procs.BOOT, below normal priority, no window, no input."""
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED)})
        setup = Path(self._tmp.name) / "setup"
        (setup / "python").mkdir(parents=True)
        (setup / "python" / "python.exe").write_bytes(b"")
        settings = dataclasses.replace(self.settings, setup=setup)
        proc = mock.Mock(returncode=0, stdout=io.StringIO('noise\n{"ok": true, "notes": []}\n'))
        with mock.patch("app.layer.subprocess.Popen", return_value=proc) as run:
            with self.assertRaises(layer.LayerError):   # no file came out
                layer.sync(settings, self.wanted("a"), lambda line: None)
        argv = run.call_args.args[0]
        # -I: no PYTHONPATH, user site or current folder can leak in (BOOT puts app/ first); -X utf8 as gen_command
        self.assertEqual(argv[:7], [str(setup / "python" / "python.exe"), "-I", "-X", "utf8", "-c",
                                    layer.procs.BOOT, str(layer.TEXWORKER)])
        job = json.loads(Path(argv[7]).read_text(encoding="utf-8")) if Path(argv[7]).exists() else None
        kw = run.call_args.kwargs
        flags = layer.subprocess.CREATE_NO_WINDOW | layer.subprocess.BELOW_NORMAL_PRIORITY_CLASS
        self.assertEqual((kw["stdin"], kw["creationflags"] & flags), (layer.subprocess.DEVNULL, flags))
        self.assertIsNone(job)   # the job file is cleaned up

    @needs_numpy
    def test_same_picture_in_two_packs_keeps_each_pack_its_own(self):
        """One picture into two packs with different other textures: two builds, each from its own pack (the
        cache keys on the pack and its base, not only on the pictures)."""
        orig2 = team_pack(self.romfs / PACK2, logo_seed=77)
        with self.tsv.open("ab") as f:
            f.write(f"{len(orig2)}\t998\t/{PACK2}\r\n".encode())
        pic = png_bytes(16, 16, RED)
        self.tex_mod("a", {f"{PACK}/jersey-color.png": pic, f"{PACK2}/jersey-color.png": pic})
        plan = layer.targets(self.wanted("a"))
        self.assertNotEqual(layer.input_hash(plan[PACK]), layer.input_hash(plan[PACK2]))
        self.run_sync("a")
        for rel, original in ((PACK, self.original), (PACK2, orig2)):
            pack, old = tx12.Pack.read(self.romfs / rel), tx12.Pack(rel, original)
            self.assert_colour(pack, pack.entries[0], RED)
            self.assertEqual(pack.unpacked(pack.entries[2]), old.unpacked(old.entries[2]), rel)
        self.assertNotEqual((self.romfs / PACK).read_bytes(), (self.romfs / PACK2).read_bytes())
        self.assertFalse(layer.needs_sync(self.settings, self.wanted("a")))
        self.assertEqual(len(list((self.settings.state / "cache" / "tex").glob("*.TEX"))), 2)

    def test_write_that_does_not_land_is_not_recorded(self):
        """A copy that does not give the game the built pack's bytes stops the sync, and the record does not
        claim it: the next Play writes again."""
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED)})
        built = Path(self._tmp.name) / "built.TEX"
        built.write_bytes(self.original + b"built")
        real_put = packs._put

        def put(src, dest, durable=False):
            real_put(src, dest, durable)
            if not durable and Path(dest).name == "TEAM.TEX":
                Path(dest).write_bytes(self.original + b"other")   # what really landed differs
        with mock.patch("app.layer.build", return_value=built), \
                mock.patch("app.packs._put", side_effect=put), self.assertRaises(layer.LayerError) as ctx:
            self.run_sync("a")
        self.assertIn(PACK, str(ctx.exception))
        packs.forget_hashes()
        self.assertTrue(layer.needs_sync(self.settings, self.wanted("a")))
        record = json.loads((self.backups() / "layer.json").read_text(encoding="utf-8"))["files"][PACK]
        self.assertNotEqual(record["built"], packs.sha256_bytes(self.original + b"other"))

    def test_changed_cache_file_is_not_copied(self):
        """The built pack is checked again just before it is copied into the game."""
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED)})
        built = Path(self._tmp.name) / "built.TEX"
        built.write_bytes(self.original + b"built")
        real_put = packs._put

        def put(src, dest, durable=False):
            if durable:   # the backup goes first: change the built pack after its hash was taken
                built.write_bytes(self.original + b"swapped")
            real_put(src, dest, durable)
        with mock.patch("app.layer.build", return_value=built), \
                mock.patch("app.packs._put", side_effect=put), self.assertRaises(layer.LayerError):
            self.run_sync("a")
        self.assertEqual((self.romfs / PACK).read_bytes(), self.original)

    @needs_numpy
    def test_cache_reused_when_inputs_same(self):
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED)})
        real = layer._run_worker
        with mock.patch("app.layer._run_worker", side_effect=real) as worker:
            self.run_sync("a")
            built = (self.romfs / PACK).read_bytes()
            self.run_sync()
            self.run_sync("a")
        self.assertEqual(worker.call_count, 1)
        self.assertEqual((self.romfs / PACK).read_bytes(), built)
        cache = self.settings.state / "cache" / "tex"
        self.assertEqual(len(list(cache.glob("*.TEX"))), 1)
        # a damaged cached pack is not used: built again
        cached = next(cache.glob("*.TEX"))
        cached.write_bytes(b"x" + cached.read_bytes()[1:])
        self.run_sync()
        with mock.patch("app.layer._run_worker", side_effect=real) as worker:
            self.run_sync("a")
        self.assertEqual(worker.call_count, 1)
        self.assertEqual((self.romfs / PACK).read_bytes(), built)

    def test_cache_keeps_the_last_20(self):
        cache = self.settings.state / "cache" / "tex"
        cache.mkdir(parents=True)
        for i in range(25):
            (cache / f"{i:02d}.TEX").write_bytes(b"x")
            (cache / f"{i:02d}.json").write_text("{}", encoding="utf-8")
            layer.os.utime(cache / f"{i:02d}.TEX", (1000 + i, 1000 + i))
        layer.prune_texture_cache(self.settings)
        self.assertEqual(sorted(p.stem for p in cache.glob("*.TEX")), [f"{i:02d}" for i in range(5, 25)])
        self.assertEqual(sorted(p.stem for p in cache.glob("*.json")), [f"{i:02d}" for i in range(5, 25)])

    def test_input_hash_counts_the_texture_build(self):
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED)})
        target = layer.targets(self.wanted("a"))[PACK]
        first = layer.input_hash(target)
        with mock.patch("app.layer.tex_build", return_value="another builder"):
            self.assertNotEqual(layer.input_hash(target), first)

    def test_builder_version_follows_its_code(self):
        source = Path(self._tmp.name) / "encoder.py"
        code = '"""Encoder."""\nA = 1\n\n\ndef f():\n    """Says hi."""\n    return A  # one\n'
        source.write_text(code, encoding="utf-8")
        with mock.patch("app.layer.TEX_SOURCES", (source,)):
            first = layer.tex_build()
            self.assertEqual(layer.tex_build(), first)
            # a manager update that only rewords docstrings and comments (lines moved too) rebuilds nothing
            source.write_text('"""The encoder, reworded."""\n# a new comment\nA = 1\n\n\ndef f():\n'
                              '    """Says hello."""\n    return A  # two\n', encoding="utf-8")
            layer._source_hash.cache_clear()
            self.assertEqual(layer.tex_build(), first)
            for changed in (code.replace("A = 1", "A = 2"), code.replace("return A", "return -A")):
                source.write_text(changed, encoding="utf-8")
                layer._source_hash.cache_clear()   # read once per run: a new run sees the change
                self.assertNotEqual(layer.tex_build(), first)
        layer._source_hash.cache_clear()
        self.assertEqual(len(layer.TEX_SOURCES), 9)
        self.assertTrue(all(p.is_file() for p in layer.TEX_SOURCES))

    def test_leftovers_are_swept(self):
        cache = self.settings.state / "cache" / "tex"
        cache.mkdir(parents=True)
        names = ["k.building", "k.building.part", "k.job.json", "k.base"]
        old = time.time() - 2 * 3600
        for name in names:
            (cache / name).write_bytes(b"x")
            (cache / ("new-" + name)).write_bytes(b"x")
            layer.os.utime(cache / name, (old, old))
        layer.prune_texture_cache(self.settings)
        self.assertEqual(sorted(p.name for p in cache.iterdir()), sorted("new-" + n for n in names))

    def test_failed_build_leaves_nothing_in_the_cache(self):
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED)})
        half = self.fake_worker(
            "import json, sys\njob = json.load(open(sys.argv[1], encoding='utf-8'))\n"
            "open(job['out'] + '.part', 'wb').write(b'half')\nopen(job['out'], 'wb').write(b'half')\n"
            "sys.exit(3)\n")
        with half, self.assertRaises(layer.LayerError):
            self.run_sync("a")
        self.assertEqual(list((self.settings.state / "cache" / "tex").iterdir()), [])

    def test_textures_no_longer_blocked(self):
        self.assertIn("textures", mods.SUPPORTED_LAYER_PARTS)
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED)})
        self.pack("b", {"x.patch": b""}, sub="code")   # code mods go in since 2a
        self.assertIsNone(mods.blocked_reason(self.mod("a")))
        self.assertIsNone(mods.blocked_reason(self.mod("b")))

    def test_changes_whole_files_under_pictures(self):
        """A pack two mods replace whole and a third adds pictures to: the whole files still say who wins."""
        other = team_pack(Path(self._tmp.name) / "other" / "TEAM.TEX", logo_seed=99)
        self.pack("w1", {PACK: other}, {"name": "W1"})
        self.pack("w2", {PACK: other + b"2"}, {"name": "W2"})
        self.tex_mod("x", {f"{PACK}/logo.png": png_bytes(8, 8, BLUE)}, {"name": "X"})
        web = Path(self._tmp.name) / "web"
        web.mkdir()
        app = server.App(self.settings, self.settings.state / "settings.json", web=web)
        row = app.mod_changes({"id": ["w1"]})["files"][0]
        self.assertEqual((row["merged"], row["wins_over"], row["loses_to"]), (False, [], ["W2"]))
        row = app.mod_changes({"id": ["w2"]})["files"][0]
        self.assertEqual((row["merged"], row["wins_over"], row["loses_to"]), (False, ["W1"], []))
        app.select({"id": "w1", "on": False})
        row = app.mod_changes({"id": ["w2"]})["files"][0]
        self.assertEqual((row["merged"], row["wins_over"], row["loses_to"]), (True, [], []))

    def test_changes_list_textures(self):
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(32, 32, RED),
                           f"{PACK}/logo__v2.png": png_bytes(5, 5, RED)}, {"name": "A"})
        self.tex_mod("b", {f"{PACK}/logo.png": png_bytes(8, 8, BLUE)}, {"name": "B"})
        web = Path(self._tmp.name) / "web"
        web.mkdir()
        app = server.App(self.settings, self.settings.state / "settings.json", web=web)
        files = app.mod_changes({"id": ["a"]})["files"]
        self.assertEqual(files, [{"path": PACK, "kind": "texture", "merged": True, "wins_over": [],
                                  "loses_to": ["B"],
                                  "textures": [{"name": "jersey-color", "note": "2x larger"},
                                               {"name": "logo", "note": "fitted to 8x8"}]}])
        files = app.mod_changes({"id": ["b"]})["files"]
        self.assertEqual(files[0]["wins_over"], ["A"])
        self.assertEqual(files[0]["textures"], [{"name": "logo", "note": "same size"}])

    def test_changes_say_when_the_pack_cant_be_read(self):
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED),
                           f"{PACK}/logo.png": png_bytes(8, 8, BLUE)}, {"name": "A"})
        (self.romfs / PACK).write_bytes(b"not a texture pack at all")
        target = layer.targets(self.wanted("a"))[PACK]
        self.assertEqual(layer.texture_changes(self.settings, target, "a"),
                         [{"name": "jersey-color", "note": "the pack can't be read"},
                          {"name": "logo", "note": "the pack can't be read"}])

    def test_interlaced_picture_refuses_play_before_any_build(self):
        """Play's checks read only the PNG header, which says interlaced: refused there, naming the mod and picture,
        before the first pack is built (the worker would refuse it only after the packs before it were built)."""
        orig2 = team_pack(self.romfs / PACK2, logo_seed=77)
        with self.tsv.open("ab") as f:
            f.write(f"{len(orig2)}\t998\t/{PACK2}\r\n".encode())
        laced = bytearray(png_bytes(8, 8, BLUE))
        laced[28] = 1                                                     # IHDR interlace method: Adam7
        laced[29:33] = (zlib.crc32(bytes(laced[12:29])) & 0xFFFFFFFF).to_bytes(4, "big")
        self.tex_mod("a", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED)}, {"name": "Kits"})
        self.tex_mod("b", {f"{PACK2}/logo.png": bytes(laced)}, {"name": "Logos"})
        self.assertEqual(list(layer.targets(self.wanted("a", "b"))), [PACK, PACK2])   # the 2nd of two packs
        with mock.patch("app.layer._run_worker") as worker:
            self.refuses({"a", "b"}, f"Logos has a picture {PACK2}/logo.png the manager can't use: this picture is "
                                     "interlaced; save it again without interlacing.")
        worker.assert_not_called()
        self.assertEqual(list((self.settings.state / "cache" / "tex").glob("*")), [])

    @needs_numpy
    def test_jersey_colour_without_its_normal_takes_the_old_logo_out(self):
        """A UNIFORM.TEX jersey colour picture with the old logo painted out: the logo's shine goes from the jersey's
        normal map too, unless a mod brings that normal itself. SHOW CHANGES says so; nobody "wins" it."""
        from tests.test_tex_replace import original, other, ramp
        uni = "NSW/UNIFORMS/MLB/NYY/HOME/UNIFORM.TEX"
        logo = (slice(8, 16), slice(16, 32))
        colour = ramp(64, 32, alpha=False, seed=5)
        colour[logo] = (250, 220, 10, 255)
        normal = np.zeros((32, 64, 4), np.uint8)
        normal[...] = (140, 120, 240, 190)                      # plain fabric, the logo's stitching bumpy
        normal[logo] = other(64, 32, seed=6)[logo]
        normal[logo + (3,)] = 30
        (self.romfs / uni).parent.mkdir(parents=True, exist_ok=True)
        made = make_pack(self.romfs / uni, [original("jersey-color", 0x07, colour, 7),
                                            original("jersey-normal", 0x07, normal, 6)])
        with self.tsv.open("ab") as f:
            f.write(f"{len(made)}\t997\t/{uni}\r\n".encode())
        first = tx12.Pack(uni, made)
        was = pixels.decode(0x07, 64, 32, first.unpacked(first.entries[1]))
        painted = pixels.decode(0x07, 64, 32, first.unpacked(first.entries[0]))
        painted[logo] = ramp(64, 32, alpha=False, seed=5)[logo]
        self.tex_mod("a", {f"{uni}/jersey-color.png": picture_bytes(painted)}, {"name": "Kits"})

        web = Path(self._tmp.name) / "web"
        web.mkdir()
        app = server.App(self.settings, self.settings.state / "settings.json", web=web)
        self.assertEqual(app.mod_changes({"id": ["a"]})["files"][0]["textures"],
                         [{"name": "jersey-color", "note": "same size"},
                          {"name": "jersey-normal", "note": "old logo taken out of the shine"}])
        self.assertEqual(layer.wins(layer.targets(self.wanted("a"))), {})
        # the rule and its threshold live in replace.py, whose code is in every texture pack's input hash
        from app.tex import replace
        self.assertIn(Path(replace.__file__).resolve(), [Path(p).resolve() for p in layer.TEX_SOURCES])
        self.run_sync("a")
        pack = tx12.Pack.read(self.romfs / uni)
        got = pixels.decode(0x07, 64, 32, pack.unpacked(pack.entries[1]))
        rest = np.ones((32, 64), bool)
        rest[logo] = False
        fabric = [int(np.floor(np.median(was[rest][:, k]) + 0.5)) for k in range(3)]   # the plain fabric's value
        self.assertTrue((np.abs(got[logo][..., :3].astype(int) - fabric) <= 4).all())
        self.assertTrue((np.abs(got[logo][..., 3].astype(int) - 190) <= 4).all())   # the jersey's shine
        self.assertLess(np.abs(got[rest].astype(int) - was[rest]).mean(), 3)       # elsewhere as it was

        # a mod that brings the normal itself: its normal goes in, nothing taken out
        own = np.full((32, 64, 4), (100, 150, 200, 77), np.uint8)
        self.tex_mod("b", {f"{uni}/jersey-normal.png": picture_bytes(own)}, {"name": "Normals"})
        self.assertEqual(app.mod_changes({"id": ["a"]})["files"][0]["textures"],
                         [{"name": "jersey-color", "note": "same size"}])
        self.run_sync("b", "a")
        pack = tx12.Pack.read(self.romfs / uni)
        got = pixels.decode(0x07, 64, 32, pack.unpacked(pack.entries[1]))
        self.assertTrue((np.abs(got.astype(int) - (100, 150, 200, 77)) <= 2).all())


    def uniform_mod(self, folder, manifest, uni="NSW/UNIFORMS/MLB/NYY/HOME/UNIFORM.TEX"):
        """A UNIFORM.TEX in the game (jersey colour and normal) and a mod with a jersey colour picture for it."""
        from tests.test_tex_replace import original, other, ramp
        if not (self.romfs / uni).exists():
            (self.romfs / uni).parent.mkdir(parents=True, exist_ok=True)
            made = make_pack(self.romfs / uni, [original("jersey-color", 0x07, ramp(64, 32, alpha=False, seed=5), 7),
                                                original("jersey-normal", 0x07, other(64, 32, seed=6), 6)])
            with self.tsv.open("ab") as f:
                f.write(f"{len(made)}\t997\t/{uni}\r\n".encode())
        self.tex_mod(folder, {f"{uni}/jersey-color.png": png_bytes(64, 32, RED)}, manifest)
        return uni

    @needs_numpy
    def test_keep_normals_leaves_normals(self):
        """A mod whose mod.json says "keep_normals": its jersey pictures leave the normal maps as they are (no worker
        "normal", no SHOW CHANGES row); another mod's picture in the same pack still gets the fix."""
        uni = self.uniform_mod("a", {"name": "Kits", "keep_normals": True})
        target = layer.targets(self.wanted("a"))[uni]
        self.assertEqual(layer._normals(target), {})
        self.assertEqual(layer.texture_changes(self.settings, target, "a"),
                         [{"name": "jersey-color", "note": "same size"}])
        self.uniform_mod("b", {"name": "Kits 2"})
        target = layer.targets(self.wanted("a", "b"))[uni]
        self.assertEqual(layer._normals(target), {"jersey-color": "jersey-normal"})    # b's picture is the one in
        target = layer.targets(self.wanted("b", "a"))[uni]
        self.assertEqual(layer._normals(target), {})

    def test_keep_normals_changes_input_hash(self):
        uni = self.uniform_mod("a", {"name": "Kits"}) if HAVE_NUMPY else None
        if uni is None:
            self.skipTest("the uniform pack needs numpy")
        first = layer.input_hash(layer.targets(self.wanted("a"))[uni])
        (self.settings.mods / "a" / "mod.json").write_text(json.dumps({"name": "Kits", "keep_normals": True}),
                                                          encoding="utf-8")
        self.assertNotEqual(layer.input_hash(layer.targets(self.wanted("a"))[uni]), first)


# A script mod that changes the logo of the pack: it puts its own version of the pack in place, keeps the game's beside
# its script, and looks for its logo to say whether it is there (with a picture of another mod in the pack too).
SCRIPT = """import sys, pathlib
what, game, rel = sys.argv[1:4]
here = pathlib.Path(__file__).parent
f, kept = pathlib.Path(game) / "game" / "romfs" / rel, here / "original"
if what == "install":
    if not kept.exists(): kept.write_bytes(f.read_bytes())
    f.write_bytes((here / "new.tex").read_bytes())
elif what == "uninstall" and kept.exists():
    f.write_bytes(kept.read_bytes()); kept.unlink()
now = f.read_bytes()
logo = {name: (here / name).read_bytes() in now for name in ("logo", "old-logo") if (here / name).exists()}
print("pack:", "installed" if logo["logo"] else "older" if logo.get("old-logo") else "original")
"""


class PictureOnAScriptsFile(PackFixture):
    """A mod that replaces a picture in a file which a script mod changes too: its picture goes on top of the script's
    file, whatever was switched on first. Only a mod that brings the whole file cannot be on beside it."""

    def setUp(self):
        super().setUp()
        self.file = self.romfs / PACK
        self.vanilla = team_pack(self.file)
        with self.tsv.open("ab") as f:
            f.write(f"{len(self.vanilla)}\t999\t/{PACK}\r\n".encode())
        self.versions = {}
        for seed in (5, 6):
            self.versions[seed] = team_pack(self.settings.state / f"{seed}.tex", logo_seed=seed)
        self.script_mod(5)
        self.pack("Picture", {f"{PACK}/jersey-color.png": png_bytes(16, 16, RED)}, sub="textures")

    def script_mod(self, seed: int, touches: bool = True) -> None:
        """The script mod in the version with this logo; an older version of it is replaced, as an update does."""
        folder = self.settings.mods / "scripted"
        folder.mkdir(exist_ok=True)
        if (folder / "logo").exists():
            (folder / "old-logo").write_bytes((folder / "logo").read_bytes())
        (folder / "logo").write_bytes(rand(seed, sum(chain(RGBA8, 8, 8, 1))))
        (folder / "new.tex").write_bytes(self.versions[seed])
        (folder / "run.py").write_text(SCRIPT, encoding="utf-8")
        files = {what: ["python", "run.py", what, "{game}", PACK] for what in ("install", "uninstall", "status")}
        doc = {"name": "Scripted", "description": "x", "files": dict(files, cwd="{mod}", installed_when="pack: installed",
                                                                     present_when="pack: (installed|older)")}
        if touches:
            doc["touches"] = [PACK]
        (folder / "mod.json").write_text(json.dumps(doc), encoding="utf-8")

    def worker(self, _settings, job, _rel, _count, _log) -> None:
        """Stands in for the texture worker: the pack it was given, and the colour of the picture behind it."""
        work = json.loads(Path(job).read_text(encoding="utf-8"))
        Path(work["out"]).write_bytes(Path(work["pack"]).read_bytes() + b"|RED")

    def play(self, *on) -> list:
        packs.forget_hashes()
        all_mods = library.ordered(self.all_mods(), self.settings)
        self.assertIsNone(launcher.layer_block(set(on), all_mods, self.settings))
        steps = applier.plan(set(on), all_mods, self.settings)
        with mock.patch.object(layer, "_run_worker", self.worker):
            applier.apply(steps, all_mods, self.settings, lambda _line: None, selected=set(on))
        packs.forget_hashes()
        return steps

    def right(self, *on, seed: int = 5) -> None:
        """The game has what these mods make of it, and PLAY has nothing more to do."""
        base = self.versions[seed] if "scripted" in on else self.vanilla
        self.assertEqual(self.file.read_bytes(), base + (b"|RED" if "Picture" in on else b""), on)
        self.assertEqual(self.play(*on), [], on)
        kept = self.settings.mods / "scripted" / "original"
        self.assertEqual(kept.read_bytes() if kept.exists() else None, self.vanilla if "scripted" in on else None)

    def test_only_a_whole_file_clashes(self):
        self.pack("Whole", {PACK: self.vanilla})
        self.pack("Both", {"CROSS/OTHER.BIN": b"x"})   # whole files, but another one, and a picture in this one
        shutil.copytree(self.settings.mods / "Picture" / "textures", self.settings.mods / "Both" / "textures")
        self.pack("Rows", {"x.json": b"{}"}, sub="rosters")
        self.pack("Tones", {f"{PACK}/x.wav": b"x"}, sub="sounds")

        def block(*on):
            return launcher.layer_block({"scripted", *on}, self.all_mods(), self.settings)
        for on in (["Picture"], ["Both"], ["Rows"], ["Tones"], ["Picture", "Both", "Rows", "Tones"]):
            self.assertIsNone(block(*on), on)
        for on in (["Whole"], ["Whole", "Picture"], ["Picture", "Whole", "Both"]):
            self.assertEqual(block(*on), f"Scripted and Whole both change {PACK}; switch one of them off.", on)

    def test_every_order_of_switching(self):
        states = [(), ("scripted",), ("Picture",), ("scripted", "Picture")]
        for first in states:
            for second in states:
                with self.subTest(first=first, second=second):
                    self.play(*first)
                    self.right(*first)
                    self.play(*second)
                    self.right(*second)
        self.play()
        self.right()
        self.assertFalse(self.backups().exists())

    def test_the_picture_comes_out_before_the_script_and_goes_back_on_its_new_file(self):
        self.play("Picture")
        seen, real = [], applier._run

        def look(mod, key, *args, **kwargs):
            if key != "status":
                seen.append((key, self.file.read_bytes()))
            return real(mod, key, *args, **kwargs)
        with mock.patch.object(applier, "_run", look):
            steps = self.play("scripted", "Picture")
            self.play("Picture")
        self.assertEqual(steps, [("install", "scripted"), applier.SYNC])
        self.assertEqual(seen, [("install", self.vanilla), ("uninstall", self.versions[5])])

    def test_the_script_mod_is_updated(self):
        app = server.App(self.settings, self.settings.state / "settings.json")
        for by_the_manager in (True, False):   # an update of a download; a developer who changes the folder
            for on in (("scripted", "Picture"), ("scripted",)):
                with self.subTest(by_the_manager=by_the_manager, on=on):
                    self.script_mod(5)
                    (self.settings.mods / "scripted" / "old-logo").unlink(missing_ok=True)
                    self.play(*on)
                    self.right(*on)
                    if by_the_manager:
                        with mock.patch("app.releases.installed", return_value={"scripted": "2026.12.1"}):
                            app._take_out_before_update({"release": "2026.12.9", "mods": []}, self.settings, lambda _line: None)
                        self.assertEqual(self.file.read_bytes(), self.vanilla)
                    self.script_mod(6)
                    self.play(*on)
                    self.right(*on, seed=6)   # not the pack that was built on the older file
                    self.play("Picture")
                    self.right("Picture")
                    self.play(*on)
                    self.right(*on, seed=6)
                    self.play()
                    self.right()

    def test_both_from_before_the_script_mod_named_its_file(self):
        for then in (("scripted", "Picture"), ("scripted",), ("Picture",), ()):
            with self.subTest(then=then):
                self.script_mod(5, touches=False)
                (self.settings.mods / "scripted" / "old-logo").unlink(missing_ok=True)
                self.play("scripted", "Picture")
                self.right("scripted", "Picture")
                self.script_mod(6)
                self.play(*then)
                self.right(*then, seed=6)
                self.play()
                self.right()

    @needs_numpy
    def test_with_the_real_worker_both_are_in_the_pack(self):
        with mock.patch.object(PictureOnAScriptsFile, "worker", staticmethod(layer._run_worker)):
            self.play("Picture")
            self.play("scripted", "Picture")
            both = self.file.read_bytes()
            self.assertIn((self.settings.mods / "scripted" / "logo").read_bytes(), both)
            self.assertNotEqual(both, self.versions[5])
            self.assertEqual(self.play("scripted", "Picture"), [])
            self.play("scripted")
            self.assertEqual(self.file.read_bytes(), self.versions[5])
            self.play()
        self.assertEqual(self.file.read_bytes(), self.vanilla)


if __name__ == "__main__":
    unittest.main()
