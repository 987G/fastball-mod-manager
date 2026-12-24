"""Small UI actions: back up the profile Play would use, open a known folder in Explorer."""
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from . import savebackups
from .config import Settings


class ActionError(Exception):
    """An action the UI cannot have: answered with `code` and this message."""

    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def backup_profile(profile: Path) -> Path:
    """Copy `profile` (without profile.lock) to <profile>-backup-YYYYMMDD-HHMMSS[-n]."""
    profile = Path(profile)
    if not profile.is_dir():
        raise ActionError(f"The profile {profile} does not exist yet; nothing to back up.", 404)
    base = Path(f"{profile}-backup-{_stamp()}")
    target, n = base, 1
    while target.exists():
        n += 1
        target = Path(f"{base}-{n}")
    partial = Path(str(target) + ".partial")
    if partial.exists():
        shutil.rmtree(partial)
    shutil.copytree(profile, partial, ignore=shutil.ignore_patterns("profile.lock"))
    partial.rename(target)
    return target


def folder_for(what, settings: Settings, mod_folders: dict[str, Path], profile: Path,
               named: dict[str, Path] | None = None) -> Path:
    """The folder a UI "open" request names; ActionError(400) for anything not whitelisted.
    `named` maps "<mod id>:<name>" to a folder a mod's manifest lists under "folders"."""
    if not isinstance(what, str):
        raise ActionError('expected {"what": "profile" | "mods" | "mod:<id>" | "mod:<id>:<name>"'
                          ' | "logs" | "build" | "backups"}')
    if what == "profile":
        return Path(profile)
    if what == "mods":
        return Path(settings.mods)
    if what == "logs":
        logs = Path(settings.state) / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        return logs
    if what == "build":
        return Path(settings.build_out)
    if what == "backups":   # the game's originals the manager keeps while mods change them
        return Path(settings.game) / "mod-backups"
    if what == "save-backups":
        path = savebackups.folder(settings)
        if Path(settings.game).is_dir():
            path.mkdir(exist_ok=True)
        return path
    if what.startswith("mod:") and what[4:] in mod_folders:
        return Path(mod_folders[what[4:]])
    if what.startswith("mod:") and what[4:] in (named or {}):
        path = Path(named[what[4:]]).resolve()
        mod_id = what[4:].split(":", 1)[0]
        root = Path(mod_folders[mod_id]).resolve() if mod_id in mod_folders else None
        if root is not None and path != root and path.is_relative_to(root):
            path.mkdir(parents=True, exist_ok=True)   # declared folders only, inside the mod folder
        return path
    raise ActionError(f"cannot open {what!r}")


def open_folder(path: Path) -> None:
    """Show `path` in Explorer; ActionError(404) if it does not exist."""
    if not Path(path).is_dir():
        raise ActionError(f"{path} does not exist yet.", 404)
    os.startfile(str(path))


def show_file(path: Path) -> None:
    """Open Explorer at the folder holding `path`, with the file picked (best effort: nothing on failure)."""
    try:
        subprocess.Popen(f'explorer /select,"{Path(path)}"', creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        pass


def open_file(path: Path) -> None:
    """Open a file in the program Windows has for it (the manager's log in a text editor)."""
    if not Path(path).is_file():
        raise ActionError(f"{path} does not exist yet.", 404)
    os.startfile(str(path))


def note(settings: Settings, text: str) -> None:
    """A line in the manager's log (best effort)."""
    try:
        logs = Path(settings.state) / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        with open(logs / "manager.log", "a", encoding="utf-8") as f:
            f.write(f"[manager {datetime.now():%Y-%m-%d %H:%M:%S}] {text}\n")
    except OSError:
        pass


def open_page(url: str) -> None:
    """Show a GitHub page in the default browser; ActionError(400) for any other address."""
    if not (isinstance(url, str) and url.startswith("https://github.com/")):
        raise ActionError(f"cannot open {url!r}")
    os.startfile(url)
