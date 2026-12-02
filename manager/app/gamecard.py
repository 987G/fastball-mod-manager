"""HOME's game card: what state the game is in, in a few facts the page shows as text.

- game files: stock (the game's own) or modded (which mods' files are in it): the layer's record of the files it
  wrote (layer.recorded_mods) plus every script mod whose status check says it is installed;
- Fastball: the release and the date its game build finished, from <game>/fastball-install.json, which Fastball's
  setup writes ({"release": "0.2.1+74d3f93", "steps": {"build": {"finished": "<UTC ISO time>"}}});
- play time: <profile>/playtime.txt ("total_seconds N", written by the game) of the profile Play uses;
- which exe Play starts (the game's own mlb.exe, or the combined exe the manager builds)."""
import json
import re
from pathlib import Path

from . import config, launcher, layer, profiles
from .config import Settings

INSTALL_RECORD = "fastball-install.json"
PLAYTIME = "playtime.txt"
_SECONDS = re.compile(r"^\s*total_seconds\s+(\d{1,12})\s*$", re.M)
_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})T")


def fastball(game: Path) -> tuple[str | None, str | None]:
    """(release, build date YYYY-MM-DD) from the install record; None for what it does not say."""
    try:
        data = json.loads((Path(game) / INSTALL_RECORD).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None, None
    if not isinstance(data, dict):
        return None, None
    release = data.get("release") if isinstance(data.get("release"), str) else None
    steps = data.get("steps") if isinstance(data.get("steps"), dict) else {}
    build = steps.get("build") if isinstance(steps.get("build"), dict) else {}
    match = _DATE.match(build.get("finished") or "") if isinstance(build.get("finished"), str) else None
    return (release[:40] if release else None), (match.group(1) if match else None)


def play_seconds(profile: Path) -> int | None:
    try:
        text = (Path(profile) / PLAYTIME).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = _SECONDS.search(text)
    return int(match.group(1)) if match else None


def card(settings: Settings, selected: set[str], all_mods: list, installed: dict) -> dict:
    """{"files": "stock" | "modded" | "none" (no game), "modded": [mod names], "fastball", "built",
    "play_seconds", "profile", "exe", "combined"}. Never raises for a missing or odd file."""
    out = {"files": "none", "modded": [], "fastball": None, "built": None, "play_seconds": None,
           "profile": None, "exe": None, "combined": False}
    if config.game_problem(settings):
        return out
    try:
        ids = set(layer.recorded_mods(settings))
    except (layer.LayerError, OSError):
        ids = set()
    ids |= {mod_id for mod_id, yes in installed.items() if yes}
    names = {m.id: m.name for m in all_mods}
    out["modded"] = sorted(names.get(i, i) for i in ids)
    out["files"] = "modded" if ids else "stock"
    out["fastball"], out["built"] = fastball(settings.game)
    profile = profiles.for_selection(set(selected), all_mods, settings)
    out["profile"] = str(profile)
    out["play_seconds"] = play_seconds(profile)
    exe = launcher.exe_for(set(selected), all_mods, settings)
    out["exe"] = str(exe)
    out["combined"] = Path(exe) != Path(settings.game) / "mlb.exe"
    return out
