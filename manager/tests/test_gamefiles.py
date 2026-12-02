"""GAME FILES (app/gamefiles.py): the romfs tree from romfs_list.tsv, search, originals (the layer's backup when the
layer changed a file), text previews, export, and whole-file copies in a mod's romfs folder. No game data."""
import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import config, gamefiles, layer, packs

FILES = {
    "NSW/UI/GAME/THEME1.TEX": b"TX12NSW\0theme",
    "NSW/UI/GAME/README.TXT": "hello \u00e9t\u00e9\n".encode("utf-8"),
    "NSW/UNIFORMS/AL/NYY/HOME/UNIFORM.TEX": b"TX12NSW\0jersey",
    "CROSS/LIVE/ART_A.WEBP": b"RIFF....WEBP",
    "FRONTEND/UNIFORMS/MLBUNIS.JSON": b'{"uniforms": []}',
    "CHANGELIST.TXT": b"x" * 10,
}


def make_game(root: Path, files=FILES) -> Path:
    game = root / "MLB The Show 26"
    romfs = game / "game" / "romfs"
    lines = []
    for rel, data in files.items():
        (romfs / rel).parent.mkdir(parents=True, exist_ok=True)
        (romfs / rel).write_bytes(data)
        lines.append(f"{len(data)}\t0\t/{rel}")
    (game / "mlb.exe").write_bytes(b"MZ")
    (game / "game" / "romfs_list.tsv").write_bytes(("\r\n".join(lines) + "\r\n").encode())
    return game


class GameFilesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.game = make_game(self.root)
        self.settings = dataclasses.replace(config.Settings(), game=self.game, mods=self.root / "mods",
                                            state=self.root / "state")
        gamefiles.forget()

    def test_listing_folders_and_files(self):
        top = gamefiles.listing(self.settings, "")
        self.assertEqual([d["name"] for d in top["dirs"]], ["CROSS", "FRONTEND", "NSW"])
        self.assertEqual(next(d for d in top["dirs"] if d["name"] == "NSW")["count"], 3)
        self.assertEqual([f["name"] for f in top["files"]], ["CHANGELIST.TXT"])
        ui = gamefiles.listing(self.settings, "nsw/ui/game")
        self.assertEqual(ui["folder"], "NSW/UI/GAME")
        self.assertEqual({f["name"]: f["kind"] for f in ui["files"]},
                         {"README.TXT": "text", "THEME1.TEX": "texture"})
        self.assertEqual(ui["files"][0]["path"], "NSW/UI/GAME/README.TXT")
        with self.assertRaises(gamefiles.GameFileError):
            gamefiles.listing(self.settings, "NSW/NOPE")

    def test_search_any_part_of_path(self):
        found = gamefiles.search(self.settings, "nyy uniform")
        self.assertEqual([r["path"] for r in found["results"]], ["NSW/UNIFORMS/AL/NYY/HOME/UNIFORM.TEX"])
        self.assertFalse(found["more"])
        many = gamefiles.search(self.settings, ".", limit=2)
        self.assertEqual(len(many["results"]), 2)
        self.assertTrue(many["more"])
        self.assertEqual(gamefiles.search(self.settings, "  ")["results"], [])

    def test_index_is_cached_and_follows_the_file(self):
        first = gamefiles.index(self.settings)
        self.assertIs(gamefiles.index(self.settings), first)
        tsv = self.game / "game" / "romfs_list.tsv"
        tsv.write_bytes(tsv.read_bytes() + b"5\t0\t/NEW/FILE.TXT\r\n")
        self.assertIn("NEW/FILE.TXT", dict(gamefiles.index(self.settings)))

    def test_original_comes_from_layer_backup(self):
        rel = "NSW/UI/GAME/THEME1.TEX"
        self.assertEqual(gamefiles.original(self.settings, rel), self.game / "game" / "romfs" / rel)
        backup = layer._layer_folder(self.settings) / "romfs" / rel
        backup.parent.mkdir(parents=True)
        backup.write_bytes(b"the original")
        layer._write_layer(self.settings, {packs.key(rel): {"path": rel, "original": "x", "built": "y",
                                                             "from": ["m"]}})
        self.assertEqual(gamefiles.original(self.settings, rel.lower()), backup)
        self.assertTrue(gamefiles.changed_by_mods(self.settings, rel))
        self.assertFalse(gamefiles.changed_by_mods(self.settings, "CHANGELIST.TXT"))

    def test_unknown_game_file_refused(self):
        for bad in ("NSW/NOPE.TEX", "../secret.txt", "C:/Windows/x", ""):
            with self.assertRaises(gamefiles.GameFileError):
                gamefiles.original(self.settings, bad)

    def test_text_preview_cut_and_encoding(self):
        out = gamefiles.text_preview(self.settings, "NSW/UI/GAME/README.TXT")
        self.assertEqual(out["text"], "hello \u00e9t\u00e9\n")
        self.assertFalse(out["cut"])
        with mock.patch.object(gamefiles, "TEXT_MAX", 4):
            self.assertEqual(gamefiles.text_preview(self.settings, "CHANGELIST.TXT"),
                             {"text": "xxxx", "cut": True, "size": 10})
        with self.assertRaises(gamefiles.GameFileError):
            gamefiles.text_preview(self.settings, "NSW/UI/GAME/THEME1.TEX")

    def test_export_copies_original(self):
        dest = self.root / "out"
        first = gamefiles.export(self.settings, "NSW/UI/GAME/THEME1.TEX", dest)
        second = gamefiles.export(self.settings, "NSW/UI/GAME/THEME1.TEX", dest)
        self.assertEqual(first, dest / "THEME1.TEX")
        self.assertEqual(second, dest / "THEME1 (2).TEX")
        self.assertEqual(first.read_bytes(), FILES["NSW/UI/GAME/THEME1.TEX"])

    def test_put_in_mod_writes_romfs_part(self):
        romfs = self.root / "mods" / "My Game Files" / "romfs"
        src = self.root / "new.json"
        src.write_bytes(b"{}")
        path = gamefiles.put_in_mod(self.settings, romfs, "frontend/uniforms/mlbunis.json", src)
        self.assertEqual(path, romfs / "FRONTEND/UNIFORMS/MLBUNIS.JSON")
        self.assertEqual(path.read_bytes(), b"{}")
        self.assertTrue(gamefiles.in_mod(romfs, "FRONTEND/UNIFORMS/MLBUNIS.JSON"))
        copy = gamefiles.copy_to_mod(self.settings, romfs, "NSW/UI/GAME/README.TXT")
        self.assertEqual(copy.read_bytes(), FILES["NSW/UI/GAME/README.TXT"])
        copy.write_bytes(b"edited")
        self.assertEqual(gamefiles.copy_to_mod(self.settings, romfs, "NSW/UI/GAME/README.TXT").read_bytes(),
                         b"edited")                     # an edited copy is kept, never overwritten
        gamefiles.remove_from_mod(romfs, "NSW/UI/GAME/README.TXT")
        self.assertFalse((romfs / "NSW").exists())     # empty folders go too
        self.assertTrue(romfs.is_dir())

    def test_replace_in_mod_refuses_bad_paths(self):
        romfs = self.root / "mods" / "m" / "romfs"
        src = self.root / "x"
        src.write_bytes(b"x")
        for bad in ("../../x.txt", "NSW/NOT_IN_GAME.TXT", "C:/x"):
            with self.assertRaises(gamefiles.GameFileError):
                gamefiles.put_in_mod(self.settings, romfs, bad, src)
        self.assertFalse(romfs.exists())

    def test_kind_of(self):
        self.assertEqual(gamefiles.kind_of("A/B.WEBP"), "image")
        self.assertEqual(gamefiles.kind_of("A/B.JSON"), "text")
        self.assertEqual(gamefiles.kind_of("A/B.TEX"), "texture")
        self.assertEqual(gamefiles.kind_of("A/B.0.MOD"), "other")


if __name__ == "__main__":
    unittest.main()
