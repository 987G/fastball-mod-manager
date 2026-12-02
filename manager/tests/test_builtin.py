import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import builtin, config
from app.music import state


def make(tmp, version="0.1"):
    src = Path(tmp) / "manager" / "builtin"
    mod = src / "walkup-music"
    (mod / "release").mkdir(parents=True, exist_ok=True)
    (mod / "mod.json").write_text(json.dumps({"name": "Music+", "version": version}), encoding="utf-8")
    (mod / "release" / "card.json").write_text("{}", encoding="utf-8")
    (mod / "release" / "features.md").write_text("f " + version, encoding="utf-8")
    settings = config.Settings(mods=Path(tmp) / "mods", state=Path(tmp) / "state")
    return settings, src


class BuiltinTests(unittest.TestCase):
    def test_builtin_music_mod_installed_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, src = make(tmp)
            s.state.mkdir()
            (s.state / "selection.json").write_text('["other"]', encoding="utf-8")
            self.assertEqual(builtin.ensure(s, src), ["walkup-music"])
            mod = s.mods / "walkup-music"
            self.assertEqual(sorted(p.name for p in mod.rglob("*") if p.is_file()),
                             ["card.json", "features.md", "mod.json"])
            self.assertEqual(json.loads((s.state / "selection.json").read_text()), ["other"])   # off
            self.assertEqual(builtin.ensure(s, src), [])
            self.assertEqual(state.load(s, "builtin", None), {"walkup-music": "0.1"})

    def test_off_by_default_without_a_selection_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, src = make(tmp)
            (s.mods / "other").mkdir(parents=True)
            (s.mods / "other" / "mod.json").write_text("{}", encoding="utf-8")
            builtin.ensure(s, src)
            self.assertEqual(json.loads((s.state / "selection.json").read_text()), ["other"])

    def test_failed_copy_leaves_no_half_mod(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, src = make(tmp)
            real, calls = shutil.copy2, []

            def flaky(a, b, *x, **k):
                calls.append(a)
                if len(calls) == 2:
                    raise OSError("disk")
                return real(a, b, *x, **k)
            with mock.patch.object(builtin.shutil, "copy2", flaky):
                self.assertEqual(builtin.ensure(s, src), [])
            self.assertFalse((s.mods / "walkup-music").exists())
            self.assertFalse((s.mods / ".builtin-partial").exists())
            self.assertEqual(state.load(s, "builtin", {}), {})          # not marked, so tried again
            self.assertEqual(builtin.ensure(s, src), ["walkup-music"])
            self.assertTrue((s.mods / "walkup-music" / "release" / "card.json").is_file())

    def test_failed_refresh_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, src = make(tmp)
            builtin.ensure(s, src)
            make(tmp, "0.2")
            mod, real, calls = s.mods / "walkup-music", shutil.copy2, []

            def flaky(a, b, *x, **k):
                calls.append(a)
                if len(calls) == 2:
                    raise OSError("locked")
                return real(a, b, *x, **k)
            with mock.patch.object(builtin.shutil, "copy2", flaky):
                self.assertEqual(builtin.ensure(s, src), [])
            self.assertEqual(json.loads((mod / "mod.json").read_text())["version"], "0.1")   # still the old, loadable
            self.assertEqual(state.load(s, "builtin", None), {"walkup-music": "0.1"})
            self.assertEqual(builtin.ensure(s, src), ["walkup-music"])
            self.assertEqual(json.loads((mod / "mod.json").read_text())["version"], "0.2")

    def test_unreadable_marker_installs_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, src = make(tmp)
            (s.state / "music").mkdir(parents=True)
            (s.state / "music" / "builtin.json").write_text("{oops", encoding="utf-8")
            self.assertEqual(builtin.ensure(s, src), [])
            self.assertFalse((s.mods / "walkup-music").exists())

    def test_restore_puts_it_back_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, src = make(tmp)
            builtin.ensure(s, src)
            shutil.rmtree(s.mods / "walkup-music")
            self.assertEqual(builtin.ensure(s, src), [])
            self.assertTrue(builtin.restore(s, "walkup-music", src))
            self.assertTrue((s.mods / "walkup-music" / "mod.json").is_file())
            self.assertEqual(json.loads((s.state / "selection.json").read_text()), [])
            self.assertFalse(builtin.restore(s, "walkup-music", src))      # already there

    def test_restore_never_overwrites_an_unreadable_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, src = make(tmp)
            builtin.ensure(s, src)
            shutil.rmtree(s.mods / "walkup-music")
            marker = s.state / "music" / "builtin.json"
            before = marker.read_text(encoding="utf-8")
            real = Path.read_text

            def locked(self_, *a, **k):
                if self_.name == "builtin.json":
                    raise PermissionError("locked")
                return real(self_, *a, **k)
            with mock.patch.object(Path, "read_text", locked):
                with self.assertRaises(state.Unreadable):
                    builtin.restore(s, "walkup-music", src)
            self.assertEqual(marker.read_text(encoding="utf-8"), before)
            self.assertFalse((s.mods / "walkup-music").exists())

    def test_removed_builtin_not_reinstalled(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, src = make(tmp)
            builtin.ensure(s, src)
            shutil.rmtree(s.mods / "walkup-music")
            self.assertEqual(builtin.ensure(s, src), [])
            self.assertFalse((s.mods / "walkup-music").exists())

    def test_update_refreshes_builtin_files_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, src = make(tmp)
            builtin.ensure(s, src)
            mod = s.mods / "walkup-music"
            (mod / "mine.txt").write_text("keep", encoding="utf-8")
            self.assertEqual(builtin.ensure(s, src), [])          # same version: nothing replaced
            (mod / "release" / "features.md").write_text("edited", encoding="utf-8")
            self.assertEqual(builtin.ensure(s, src), [])
            self.assertEqual((mod / "release" / "features.md").read_text(), "edited")
            make(tmp, "0.2")                                       # a newer manager's files
            self.assertEqual(builtin.ensure(s, src), ["walkup-music"])
            self.assertEqual((mod / "release" / "features.md").read_text(), "f 0.2")
            self.assertEqual(json.loads((mod / "mod.json").read_text())["version"], "0.2")
            self.assertEqual((mod / "mine.txt").read_text(), "keep")

    def test_existing_folder_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, src = make(tmp, "0.2")
            (s.mods / "walkup-music").mkdir(parents=True)
            (s.mods / "walkup-music" / "mod.json").write_text('{"version": "0.1"}', encoding="utf-8")
            self.assertEqual(builtin.ensure(s, src), [])
            self.assertEqual(json.loads((s.mods / "walkup-music" / "mod.json").read_text())["version"], "0.1")


if __name__ == "__main__":
    unittest.main()
