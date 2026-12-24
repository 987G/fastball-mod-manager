"""Manager settings: defaults plus overrides from state/settings.json."""
import hashlib
import json
import os
import tempfile
import time
from dataclasses import dataclass, fields, replace
from datetime import datetime
from pathlib import Path

MANAGER = Path(__file__).resolve().parent.parent
GAME = Path(r"C:\Games\MLB The Show 26")
PROJECT_REPO = "987G/fastball-mod-manager"   # the public repo: releases, shared mods, issues
UPDATE_ALL = "update-all.json"   # in state while UPDATE EVERYTHING is not finished (app/updateall.py)


@dataclass
class Settings:
    """Neutral defaults: folders the manager owns sit beside it; the developer's own
    folders (Fastball source clone, build worktree) come only from settings.json."""
    game: Path = GAME
    theshow: Path | None = None
    mods: Path = MANAGER / "mods"
    recomp: Path | None = None  # a Fastball source clone: dev mode
    setup: Path | None = None  # the Fastball setup folder
    build_wt: Path | None = None
    build_out: Path = MANAGER / "builds" / "current"
    state: Path = MANAGER / "state"
    runtime_dir: Path = MANAGER / "runtime"
    release_source: str = ""  # "" = the release's GitHub download URL; else a URL or a local folder
    port: int = 8645
    packages_port: int = 10010
    profile_override: Path | None = None
    always_combined_exe: bool = False
    text_size: str = "normal"  # the page's text size: small, normal, large or xlarge
    animations: bool = True    # off: the page's animations and the moving smoke stop
    plain_background: bool = False  # on: a plain dark background, no smoke, dots, pattern or streaks
    developer_tools: bool = False   # on: the Developer mod and CODE MODS' start-up switches are shown and used
    keep_equipment_unlocked: bool = False   # PLAY unlocks it again (app/extras.py put_back)
    auto_save_backups: bool = True   # the saves are backed up before what they meet changes (app/savebackups.py)
    vgmstream: Path | None = None  # vgmstream-cli.exe or its folder (SOUNDS: ATRAC9 and banks); default tools/vgmstream


_INT_KEYS = {"port", "packages_port"}
_BOOL_KEYS = {"always_combined_exe", "animations", "plain_background", "developer_tools", "keep_equipment_unlocked",
              "auto_save_backups"}
_TEXT_KEYS = {"release_source"}
_CHOICE_KEYS = {"text_size": ("small", "normal", "large", "xlarge")}
_OPTIONAL_PATH_KEYS = {"theshow", "recomp", "setup", "build_wt", "profile_override"}
_OPTIONAL_PATH_KEYS |= {"vgmstream"}


def mode(settings: Settings) -> str:
    """"dev" when recomp names a Fastball source clone (it has .git), else "player"."""
    if settings.recomp is not None and (Path(settings.recomp) / ".git").exists():
        return "dev"
    return "player"


GAME_PROBLEM = ("There is no game in the Game folder ({path}). In SETTINGS, set Game folder to the folder "
                "Fastball installed the game into (the one with mlb.exe).")
# The same, short enough for the line under Play (HOME shows the whole sentence above the mod list)
NO_GAME_PLAY = "There is no game in the Game folder: set it in SETTINGS."


def is_game_folder(path) -> bool:
    """Whether `path` holds an installed game: mlb.exe beside game/romfs. Never raises."""
    try:
        path = Path(path)
        return (path / "mlb.exe").is_file() and (path / "game" / "romfs").is_dir()
    except (OSError, ValueError, TypeError):
        return False


# The game versions Fastball runs, by the sha256 of game/exefs/main (its tools/data/expected-<version>.json). The mods'
# code is made for GAME_VERSION only.
GAME_VERSION = "1.0.20"
GAME_MAINS = {"0553e7661b20ff1d3628ee044f8e87001d22a16a3bd9367d91ecc83cbc16879d": "1.0.20",
              "9bbdacf90d2c5a27ee7dc21467476f3448676a738290f94e8aa9d81e14f1270b": "1.0.15"}
_versions: dict[str, tuple[tuple[int, int], str | None]] = {}  # exefs main -> (its size and time, its version)


def game_version(settings: Settings) -> str | None:
    """The game version of the Game folder's code ("1.0.20", "1.0.15"), or None for code Fastball doesn't know or no
    code at all. Read again only when the file changes: cheap enough for every state poll. Never raises."""
    try:
        path = Path(settings.game) / "game" / "exefs" / "main"
        st = path.stat()
        seen = _versions.get(str(path))
        if seen is None or seen[0] != (st.st_size, st.st_mtime_ns):
            with open(path, "rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            seen = _versions[str(path)] = ((st.st_size, st.st_mtime_ns), GAME_MAINS.get(digest))
        return seen[1]
    except (OSError, ValueError, TypeError):
        return None


def unknown_game(settings: Settings) -> bool:
    """Whether the Game folder has the code of a game version that Fastball did not run when this manager was made."""
    return (Path(settings.game) / "game" / "exefs" / "main").is_file() and game_version(settings) is None


def _built_without_avx2(settings: Settings) -> bool:
    """Whether Fastball's setup (0.2.2 on) built this game for a processor without AVX2 (fastball-install.json)."""
    try:
        doc = json.loads((Path(settings.game) / "fastball-install.json").read_text(encoding="utf-8-sig"))
        return doc["steps"]["build"].get("cpu") == "v2"
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False


def code_problem(settings: Settings) -> tuple[str, str] | None:
    """Why mods that change the game's code can't be built for this game: (the sentence for HOME, a short one for the
    line under Play), or None. Play without such mods starts the game's own exe and is not affected."""
    have = game_version(settings)
    if have is not None and have != GAME_VERSION:
        return (f"Your game is on update {have}; to use mods that change its code, run Fastball's setup again with "
                f"the {GAME_VERSION} update.",
                f"Your game is on update {have}; the mods need {GAME_VERSION}.")
    if _built_without_avx2(settings):
        return ("Fastball built this game for a processor without AVX2, so mods that change the game's code can't be "
                "used with it.",
                "This game was built without AVX2; switch off mods that change its code.")
    return None


def game_problem(settings: Settings) -> str | None:
    """The plain sentence for a Game folder with no game in it; None when it holds one."""
    if is_game_folder(settings.game):
        return None
    return GAME_PROBLEM.format(path=settings.game)


def fixed_drives() -> list[str]:
    """Letters of the fixed drives, C..Z (Windows GetDriveTypeW == 3, as Fastball's setup
    looks); only C when that cannot be asked."""
    try:
        import ctypes
        get_type = ctypes.windll.kernel32.GetDriveTypeW
        return [c for c in "CDEFGHIJKLMNOPQRSTUVWXYZ" if get_type(f"{c}:\\") == 3]
    except Exception:  # any trouble asking: only C, so finds already made are kept
        return ["C"]


def drive_candidates() -> list[Path]:
    """Games/MLB The Show 26 on each fixed drive: where Fastball's setup installs."""
    return [Path(rf"{c}:\Games\MLB The Show 26") for c in fixed_drives()]


def find_game(settings: Settings) -> Path | None:
    """The first game folder among: the install folder Fastball's setup remembers
    (launcher.json in the Setup folder), the setup's portable MLBTS folder, then
    Games/MLB The Show 26 on each fixed drive. Never raises."""
    try:
        candidates = []
        if settings.setup is not None:
            setup = Path(settings.setup)
            try:
                data = json.loads((setup / "launcher.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = None
            if isinstance(data, dict) and isinstance(data.get("dest"), str) and data["dest"].strip():
                candidates.append(Path(data["dest"]))
            candidates.append(setup / "MLBTS")
        candidates += drive_candidates()
        return next((c for c in candidates if is_game_folder(c)), None)
    except Exception:
        return None


def game_to_adopt(settings: Settings) -> Path | None:
    """The game folder to switch Game folder to, or None to leave it: the folder it names
    holds a game (never changed), or its drive is missing (an unplugged USB drive: the
    setting stays and the problem is shown), or no game is found, or UPDATE EVERYTHING is not
    finished (it may have been stopped while mlb.exe was made again; it goes on in that folder)."""
    if is_game_folder(settings.game) or (Path(settings.state) / UPDATE_ALL).exists():
        return None
    try:
        anchor = Path(settings.game).anchor
        if anchor and not Path(anchor).exists():
            return None
    except (OSError, ValueError, TypeError):
        return None
    return find_game(settings)


LOOK = object()  # with_found_game's `found` when nobody has looked yet (None: looked, nothing found)


def with_found_game(settings: Settings, path: Path, found=LOOK) -> Settings:
    """`settings`, with Game folder switched to the game Fastball installed (`found`, or
    what game_to_adopt finds when `found` is LOOK) and saved to `path`, with one line in
    manager.log. A Game folder that holds a game is never changed."""
    if found is LOOK:
        found = game_to_adopt(settings)
    if found is None or is_game_folder(settings.game):
        return settings
    settings = replace(settings, game=found)
    try:
        save(settings, path)
    except OSError as err:
        _warn(path, f"Game folder: found the game at {found} but could not save it ({err})")
        return settings
    _warn(path, f"Game folder: found the game Fastball installed at {found}")
    return settings


def home_folders() -> list[Path]:
    """Where a player usually unzips a download (tests answer none)."""
    home = Path.home()
    return [home / "Downloads", home / "Desktop", home / "Documents", home]


def setup_bases(settings: Settings) -> list[Path]:
    """Folders that may hold the Fastball setup folder, as itself or one level down: beside the manager, beside
    the game, the usual download places, and each fixed drive's top and Games folder."""
    bases = [MANAGER.parent, Path(settings.game).parent, *home_folders()]
    for letter in fixed_drives():
        bases += [Path(f"{letter}:\\"), Path(f"{letter}:\\Games")]
    return bases


def is_setup_folder(path) -> bool:
    """Whether `path` is a Fastball setup folder (it has recomp/gen.py, tools/build.py and python/python.exe)."""
    try:
        path = Path(path)
        return all((path / rel).is_file() for rel in ("recomp/gen.py", "tools/build.py", "python/python.exe"))
    except (OSError, ValueError, TypeError):
        return False


def is_fastball_folder(path) -> bool:
    """Whether `path` is a Fastball of any version: a setup folder as is_setup_folder knows it, or one with Fastball.exe
    and VERSION whose other files a later version has moved."""
    try:
        return is_setup_folder(path) or all((Path(path) / name).is_file() for name in ("Fastball.exe", "VERSION"))
    except (OSError, ValueError, TypeError):
        return False


def _setup_rank(path: Path, game: Path) -> tuple:
    """Sort key: the setup that installed this game first, then the newest version."""
    try:
        dest = json.loads((path / "launcher.json").read_text(encoding="utf-8")).get("dest")
        installed_here = isinstance(dest, str) and os.path.normcase(os.path.abspath(dest)) == \
            os.path.normcase(os.path.abspath(game))
    except (OSError, ValueError, AttributeError):
        installed_here = False
    try:
        version = (path / "VERSION").read_text(encoding="utf-8").strip().split("+")[0]
        numbers = tuple(int(p) for p in version.split("."))
    except (OSError, ValueError):
        numbers = ()
    return (installed_here, numbers)


def find_setup(settings: Settings) -> Path | None:
    """The Fastball setup folder in the usual places (setup_bases: a folder there, or one whose name has "mlbts"
    or "fastball" in it one level down): the one that installed this game, else the newest. Never raises."""
    found = []
    try:
        for base in setup_bases(settings):
            try:
                if not base.is_dir():
                    continue
                if is_setup_folder(base):
                    found.append(base)
                for child in base.iterdir():
                    name = child.name.casefold()
                    if ("mlbts" in name or "fastball" in name) and child.is_dir() and is_setup_folder(child):
                        found.append(child)
            except OSError:
                continue
        if not found:
            return None
        return max(dict.fromkeys(found), key=lambda p: _setup_rank(p, Path(settings.game)))
    except Exception:
        return None


def update_was_cut_short(setup) -> bool:
    """Whether a Setup folder holds the replaced files of an update (.update/old-<time>, installer/update.py): one that
    lacks its Python or its VERSION then is that setup, half updated, and not a wrong folder. Never raises."""
    try:
        return any(p.name.startswith("old-") and p.is_dir() for p in (Path(setup) / ".update").iterdir())
    except (OSError, ValueError, TypeError):
        return False


def with_found_setup(settings: Settings, path: Path) -> Settings:
    """`settings` with Setup folder set to the one find_setup finds (saved to `path`, one log line) when it is
    unset or names no setup folder on a drive that is there. A working Setup folder is never changed, nor one whose
    update was cut short: UPDATE EVERYTHING goes on with that one."""
    if settings.setup is not None:
        if (is_fastball_folder(settings.setup) or update_was_cut_short(settings.setup)
                or (Path(settings.state) / UPDATE_ALL).exists()):
            return settings
        anchor = Path(settings.setup).anchor
        if anchor and not Path(anchor).exists():
            return settings
    found = find_setup(settings)
    if found is None:
        return settings
    settings = replace(settings, setup=found)
    try:
        save(settings, path)
    except OSError as err:
        _warn(path, f"Setup folder: found Fastball's setup at {found} but could not save it ({err})")
        return settings
    _warn(path, f"Setup folder: found Fastball's setup at {found}")
    return settings


def check_value(key: str, value):
    """`value` as setting `key` holds it (a path string becomes a Path); ValueError
    with a message naming the key if it is unknown or not a valid value."""
    if key not in {f.name for f in fields(Settings)}:
        raise ValueError(f"unknown setting {key!r}")
    if key in _INT_KEYS:
        if type(value) is not int or not 1 <= value <= 65535:
            raise ValueError(f"{key} must be a port number (1-65535)")
        return value
    if key in _BOOL_KEYS:
        if type(value) is not bool:
            raise ValueError(f"{key} must be true or false")
        return value
    if key in _TEXT_KEYS:
        if not isinstance(value, str):
            raise ValueError(f"{key} must be text")
        return value.strip()
    if key in _CHOICE_KEYS:
        if value not in _CHOICE_KEYS[key]:
            raise ValueError(f"{key} must be one of {', '.join(_CHOICE_KEYS[key])}")
        return value
    if key in _OPTIONAL_PATH_KEYS and value is None:
        return None
    if isinstance(value, str) and value.strip():
        return Path(value)
    raise ValueError(f"{key} must be a path")


REPLACE_TRIES = 5  # os.replace fails on Windows while another handle has the target open
REPLACE_WAIT = 0.02  # seconds between tries


def remove_file(path) -> None:
    """Deletes a file (none there is fine); while another reader briefly has it open (Windows), it tries again a
    few times before the error is raised, as write_json_atomic does."""
    import time
    for attempt in range(20):
        try:
            Path(path).unlink(missing_ok=True)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def write_json_atomic(path: Path, data) -> None:
    """Write `data` as JSON to `path` via a temp file and os.replace: a crash leaves
    the old file or the new one, never half of one. A target that is briefly locked
    (PermissionError) is retried a few times before the error is raised."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        for attempt in range(REPLACE_TRIES):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:  # target briefly open elsewhere (Windows): retry
                if attempt == REPLACE_TRIES - 1:
                    raise
                time.sleep(REPLACE_WAIT)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _warn(path: Path, text: str) -> None:
    """A line in manager.log beside the settings file (pythonw has no console)."""
    try:
        logs = Path(path).parent / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        with open(logs / "manager.log", "a", encoding="utf-8") as f:
            f.write(f"[settings {datetime.now():%Y-%m-%d %H:%M:%S}] {text}\n")
    except OSError:
        pass


def load(path: Path) -> Settings:
    """Defaults, overridden by the valid keys present in the JSON file at `path`.
    Never raises: an unreadable file, or a bad value, gives the default (logged)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Settings()
    except (OSError, ValueError) as err:
        _warn(path, f"cannot read {path} ({err}); using the defaults")
        return Settings()
    if not isinstance(data, dict):
        _warn(path, f"{path} does not hold a JSON object; using the defaults")
        return Settings()
    known = {f.name for f in fields(Settings)}
    values = {}
    for key, value in data.items():
        if key not in known:
            continue
        try:
            values[key] = check_value(key, value)
        except ValueError as err:
            _warn(path, f"{path}: {err} (got {value!r}); using the default for {key}")
    return Settings(**values)


def save(settings: Settings, path: Path) -> None:
    data = {}
    for f in fields(Settings):
        value = getattr(settings, f.name)
        data[f.name] = str(value) if isinstance(value, Path) else value
    write_json_atomic(path, data)
