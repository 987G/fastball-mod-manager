"""The manager's tests. No test may scan the real drives: fixed_drives answers no drives for the whole run."""
from pathlib import Path

from app import config

REAL_FIXED_DRIVES = config.fixed_drives  # for the test that tests it
config.fixed_drives = lambda: []


def make_game(path) -> Path:
    """A game folder in a temp folder: mlb.exe beside game/romfs."""
    path = Path(path)
    (path / "game" / "romfs").mkdir(parents=True, exist_ok=True)
    (path / "mlb.exe").write_bytes(b"MZ")
    return path
