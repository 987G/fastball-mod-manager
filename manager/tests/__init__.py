"""The manager's tests. No test may scan the real drives or the real home folders: fixed_drives answers no
drives, home_folders no folders, and setup_bases (where the Fastball setup is looked for) nothing, for the
whole run."""
from pathlib import Path

from app import config

REAL_FIXED_DRIVES = config.fixed_drives  # for the test that tests it
config.fixed_drives = lambda: []
REAL_SETUP_BASES = config.setup_bases  # for the test that tests it
config.setup_bases = lambda settings: []
config.home_folders = lambda: []


def make_game(path) -> Path:
    """A game folder in a temp folder: mlb.exe beside game/romfs."""
    path = Path(path)
    (path / "game" / "romfs").mkdir(parents=True, exist_ok=True)
    (path / "mlb.exe").write_bytes(b"MZ")
    return path
