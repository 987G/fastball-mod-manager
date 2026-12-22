"""SETTINGS > GAME DISPLAY: four of the game's own display settings, written into mlb.cfg.

The runtime reads mlb.cfg beside the exe it runs from (Fastball runtime/mlb/cfg.c): MLB_X, TOTK_X and X are
one setting, and its F1 menu writes MLB_X=value lines. Play runs either the game's mlb.exe or the combined exe
in the build folder, each with its own mlb.cfg, and the manager's sync (builder.merge_cfg) only adds settings
the build's copy lacks; so a change here is written into both files. A line that sets the key already is
changed where it is (its key spelt as it was); a key without a line is added at the end under one comment
line, and a comment after a changed value stays. Bytes, BOM and each line's own ending stay as they were (new
lines take the file's ending), each file is replaced through a temp file, and before the manager's first change
a copy of it is kept as mlb.cfg.manager-backup. While a game runs from either folder nothing is written (the game writes mlb.cfg itself)."""
import codecs
import os
import shutil
from pathlib import Path

from . import builder
from .config import Settings

CFG = "mlb.cfg"
# page key -> (runtime setting, default, allowed values or (low, high))
ROWS = {
    "fullscreen": ("FULLSCREEN", "0", ("0", "1")),
    "fps": ("PERF_OVERLAY", "off", ("off", "fps", "full")),
    "render_scale": ("RENDER_SCALE", "game", ("game", "100", "125", "150")),
    "sharpness": ("SHARPNESS", "80", (0, 100)),
}
HEADING = b"# --- Set in Show Mod Manager (SETTINGS > GAME DISPLAY) ---"
BACKUP = "mlb.cfg.manager-backup"   # beside each mlb.cfg: the file as it was before the manager's first change


class DisplayError(Exception):
    """A plain sentence; nothing was written."""


def _clean(key: str, value) -> str:
    """The value as mlb.cfg holds it; DisplayError for anything the game does not take."""
    if key not in ROWS:
        raise DisplayError(f"There is no display setting {key!r}.")
    allowed = ROWS[key][2]
    if key == "fullscreen":
        if type(value) is not bool:
            raise DisplayError("Full screen must be on or off.")
        return "1" if value else "0"
    if key == "sharpness":
        if type(value) is not int or not allowed[0] <= value <= allowed[1]:
            raise DisplayError("Sharpness must be a whole number from 0 to 100.")
        return str(value)
    if not isinstance(value, str) or value.lower() not in allowed:
        raise DisplayError(f"That value is not one the game takes for {key.replace('_', ' ')}.")
    return value.lower()


def _page(key: str, raw: str | None):
    """A value read from mlb.cfg as the page shows it; the default when it is missing or odd."""
    setting, default, allowed = ROWS[key]
    raw = (raw if raw is not None else default).strip().lower()
    if key == "fullscreen":
        return raw in ("1", "true", "on", "yes")
    if key == "sharpness":
        try:
            return max(0, min(100, int(float(raw))))
        except ValueError:
            return int(default)
    return raw if raw in allowed else default


def _settings_in(path: Path) -> dict[str, str]:
    """{setting name: value} as the runtime reads the file (the last line of a key wins)."""
    try:
        data = path.read_bytes()
    except OSError:
        return {}
    out = {}
    for line in builder._cfg_lines(data):
        setting = builder._cfg_setting(line)
        if setting:
            out[builder._cfg_name(setting[0])] = setting[1]
    return out


def files(settings: Settings) -> list[Path]:
    """The mlb.cfg files a change goes into: the game's, and the build's when there is one."""
    out = [Path(settings.game) / CFG]
    build = Path(settings.build_out) / CFG
    if build.is_file():
        out.append(build)
    return out


def read(settings: Settings, exe_dir: Path) -> dict:
    """The four settings as the exe Play starts would read them: its folder's mlb.cfg, and for a key that file
    lacks, the game's (the sync, builder.merge_cfg, carries it over), each as the page shows it, plus "file": the
    file read first."""
    game = Path(settings.game) / CFG
    path = Path(exe_dir) / CFG
    if not path.is_file():
        path = game
    found = _settings_in(game) if path != game else {}
    found.update(_settings_in(path))
    out = {key: _page(key, found.get(row[0])) for key, row in ROWS.items()}
    out["file"] = str(path)
    return out


def _take_out(lines: list, names: set, notes: tuple) -> list:
    """`lines` ([text, ending] each) without those that set `names`, the comment lines right above such a line that begin
    with one of `notes`, and the empty line above all that when another one, or the end of the file, follows."""
    out = []
    for i, entry in enumerate(lines):
        setting = builder._cfg_setting(entry[0])
        if not setting or builder._cfg_name(setting[0]) not in names:
            out.append(entry)
            continue
        while notes and out and out[-1][0].strip().startswith(notes):
            out.pop()
        if out and not out[-1][0].strip() and (i + 1 == len(lines) or not lines[i + 1][0].strip()):
            out.pop()
    return out


def set_values(data: bytes, values: dict[str, str | None], heading: bytes = HEADING, notes: tuple = ()) -> bytes:
    """mlb.cfg bytes with each setting in `values` ({runtime name: value}) set; new lines go under `heading`. A setting
    whose value is None is taken out, with the comments above it that begin with one of `notes`."""
    bom = codecs.BOM_UTF8 if data.startswith(codecs.BOM_UTF8) else b""
    body = data[len(bom):]
    nl = b"\r\n" if b"\r\n" in body else b"\n"
    lines = []   # [text, ending]
    for raw in body.splitlines(keepends=True):
        text = raw.rstrip(b"\r\n")
        lines.append([text, raw[len(text):]])
    gone = {name for name, value in values.items() if value is None}
    if gone:
        lines = _take_out(lines, gone, notes)
        values = {name: value for name, value in values.items() if value is not None}
    left = dict(values)
    for entry in lines:
        line = entry[0]
        setting = builder._cfg_setting(line)
        if not setting:
            continue
        name = builder._cfg_name(setting[0])
        if name in values:
            indent = line[:len(line) - len(line.lstrip(b" \t"))]
            marks = [i for i in (line.find(b"#"), line.find(b";")) if i >= 0]
            comment = b""
            if marks:   # a comment after the value stays, with the space before it
                at = min(marks)
                comment = line[len(line[:at].rstrip(b" \t")):]
            entry[0] = indent + setting[0].encode("utf-8") + b"=" + values[name].encode("utf-8") + comment
            left.pop(name, None)
    if left:
        if lines and not lines[-1][1]:
            lines[-1][1] = nl
        if lines and lines[-1][0].strip():
            lines.append([b"", nl])
        lines.append([heading, nl])
        lines += [[f"MLB_{name}={value}".encode("utf-8"), nl] for name, value in left.items()]
    return bom + b"".join(text + ending for text, ending in lines)


def write(settings: Settings, changes, log=None) -> list[str]:
    """Write `changes` ({page key: value}) into every mlb.cfg (files()); the files written. DisplayError,
    nothing written, for a bad value, a running game, a link, or a file that cannot be read."""
    if not isinstance(changes, dict) or not changes:
        raise DisplayError("Nothing to change.")
    values = {}
    for key, value in changes.items():
        clean = _clean(key, value)   # refuses an unknown key first
        values[ROWS[key][0]] = clean
    targets = files(settings)
    for folder in {p.parent for p in targets}:
        games = builder._games_in(folder, unknown=True)
        if games:
            raise DisplayError("Close the game first: it keeps its own display settings while it runs.")
    written = write_values(targets, values)
    if log:
        for path in written:
            log("Game display: " + ", ".join(f"{k}={v}" for k, v in values.items()) + f" in {path}")
    return written


def write_values(targets: list[Path], values: dict[str, str | None], heading: bytes = HEADING,
                 notes: tuple = ()) -> list[str]:
    """Set `values` in each file (as set_values); the files written. DisplayError for a link or a file that cannot be
    read (nothing written) or written. The caller has made sure that no game runs from their folders."""
    planned = []
    for path in targets:
        if builder._is_link(path):
            raise DisplayError(f"{path} is a link, so it was left as it is.")
        try:
            data = path.read_bytes() if path.exists() else b""
        except OSError as err:
            raise DisplayError(f"Cannot read {path} ({err}).") from None
        planned.append((path, set_values(data, values, heading, notes)))
    written = []
    for path, data in planned:
        tmp = path.with_name(path.name + ".manager.tmp")
        try:
            backup = path.with_name(BACKUP)
            if path.exists() and not backup.exists():
                shutil.copy2(path, backup)
            tmp.write_bytes(data)
            os.replace(tmp, path)
        except OSError as err:
            tmp.unlink(missing_ok=True)
            raise DisplayError(f"Cannot write {path} ({err})" + ("; the files before it were changed." if written
                                                                  else ".")) from None
        written.append(str(path))
    return written
