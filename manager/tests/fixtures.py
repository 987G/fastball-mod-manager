"""Shared test fixtures: a fake game folder plus a mods folder."""
import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import applier, config, mods, packs

ODD = "Clubhouse Real Rosters + 2026 Draft (Nov 23 2026)"
PLAYERS, TEAMS, OTHER = "FRONTEND/STATS/PLAYERS.BIN", "FRONTEND/STATS/TEAMS.BIN", "CROSS/OTHER.BIN"
GAME_FILES = {PLAYERS: b"original players", TEAMS: b"original teams!", OTHER: b"left alone"}
ROSTER = {PLAYERS: b"real rosters, a longer file", TEAMS: b"real teams"}
MANIFEST = {"name": ODD, "author": "Clubhouse", "version": "2.1", "description": "Real rosters."}


class PackFixture(unittest.TestCase):
    """A fake game folder (romfs + romfs_list.tsv) and a mods folder, both in a temp folder."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name) / "with space"
        self.game = root / "MLB The Show 26"
        self.romfs = self.game / "game" / "romfs"
        (self.game / "mlb.exe").parent.mkdir(parents=True, exist_ok=True)
        (self.game / "mlb.exe").write_bytes(b"MZ")  # a game folder: mlb.exe beside game/romfs
        offset = 0
        lines = ["106\t0\t/CHANGELIST.TXT"]
        for rel, data in GAME_FILES.items():
            (self.romfs / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.romfs / rel).write_bytes(data)
            lines.append(f"{len(data)}\t{offset}\t/{rel}")
            offset += len(data)
        self.tsv = self.game / "game" / "romfs_list.tsv"
        self.tsv.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
        self.settings = dataclasses.replace(config.Settings(), game=self.game, mods=root / "mods",
                                            state=root / "state")
        self.settings.mods.mkdir(parents=True)
        no_game = mock.patch("app.procs.running_games", return_value=[])
        no_game.start()
        self.addCleanup(no_game.stop)
        packs.forget_hashes()

    def pack(self, folder: str, files: dict, manifest: dict | None = None, sub: str = "romfs") -> Path:
        path = self.settings.mods / folder
        path.mkdir(parents=True)
        (path / "mod.json").write_text(json.dumps(manifest if manifest is not None else
                                                  dict(MANIFEST, name=folder)), encoding="utf-8")
        for rel, data in files.items():
            (path / sub / rel).parent.mkdir(parents=True, exist_ok=True)
            (path / sub / rel).write_bytes(data)
        return path

    def all_mods(self) -> list:
        return mods.load_all(self.settings)

    def mod(self, mod_id: str):
        return next(m for m in self.all_mods() if m.id == mod_id)

    def snapshot(self) -> dict:
        return {p.relative_to(self.game / "game").as_posix(): p.read_bytes()
                for p in (self.game / "game").rglob("*") if p.is_file()}

    def tsv_sizes(self) -> dict:
        out = {}
        for line in self.tsv.read_text(encoding="utf-8").splitlines():
            size, _offset, path = line.split("\t")
            out[path] = int(size)
        return out

    def apply(self, steps, selected=None):
        applier.apply(steps, self.all_mods(), self.settings, lambda line: None, selected=selected)

    def go(self, selected) -> list:
        """What Play does for the game files: plan and apply; returns the steps."""
        selected = set(selected)
        steps = applier.plan(selected, self.all_mods(), self.settings)
        self.apply(steps, selected)
        return steps

    def journal(self) -> list:
        return json.loads((self.settings.state / "journal.json").read_text(encoding="utf-8"))

    def backups(self) -> Path:
        """The layer's backup folder: romfs/<path> originals and layer.json."""
        return self.game / "mod-backups" / "_layer"
