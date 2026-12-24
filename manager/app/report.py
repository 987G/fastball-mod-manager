"""REPORT A PROBLEM: one zip with what is needed to look into a problem, made on this PC and sent by nobody but the player.

gather() reads the end of the logs that matter, the game's settings file and a summary; everything goes through
redact.Cleaner before it is shown or saved. Only the files named here are read: no saves, no browser profile, no Diamond
Dynasty traces, no certificates. A file that is missing or held is named in the summary, and nothing here ever raises
for one."""
import os
import platform
import re
import shutil
import sys
import time
import zipfile
from dataclasses import dataclass, fields
from io import BytesIO
from pathlib import Path
from typing import Callable
from urllib.parse import quote

from . import codemods, config, display, fastball, mods, redact, releases
from .config import Settings

KB = 1024
MAX_ZIP = 5_000_000   # the texts together stay below this, so the zip does too
HEAD = 48 * KB        # the start of a game's log: its version, settings and graphics card
CRASHES = 3
# file in the zip: (what it is, how much of its end)
KINDS = {"summary.txt": ("The manager, the game, your mods and your PC in short", 200 * KB),
         "manager.log": ("What the manager did", 900 * KB),
         "build.log": ("The last build of the game with your mods", 400 * KB),
         "mlb.log": ("What the game did the last time it ran", 1500 * KB),
         "game-output.log": ("What the last game started by the manager printed", 500 * KB),
         "packages-server.log": ("The packages and Diamond Dynasty server", 300 * KB),
         "setup.log": ("The last run of Fastball's setup", 500 * KB),
         "crash.txt": ("A crash report of the game", 100 * KB),
         "mlb.cfg": ("The game's settings file", 60 * KB)}
PC_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"   # display adapters


@dataclass
class Item:
    name: str     # in the zip
    about: str    # one line for the dialog
    data: bytes   # as it is saved: UTF-8, cleaned


def _read(path: Path, cap: int, head: int = 0) -> tuple[bytes, bytes]:
    """(the first `head` bytes, the last `cap`) of a file, the first empty when the end holds them too. A UTF-16 file's
    end begins with its mark again."""
    with open(path, "rb") as f:
        size = f.seek(0, os.SEEK_END)
        f.seek(0)
        if size <= cap + head:
            return b"", f.read(cap + head)
        first = f.read(max(head, 2))
        f.seek(size - cap - (size - cap) % 2)
        end = f.read(cap + 2)
        mark = first[:2] if first[:2] in (b"\xff\xfe", b"\xfe\xff") else b""
        return (first if head else b""), mark + end


def _cut(text: str, cap: int) -> bytes:
    """The end of `text` in at most `cap` bytes, from the start of a line."""
    data = text.replace("\r\n", "\n").encode("utf-8", "replace")
    if len(data) <= cap:
        return data
    data = data[-cap:]
    at = data.find(b"\n")
    return b"[...]\n" + (data[at + 1:] if at >= 0 else b"")


def _file(cleaner: redact.Cleaner, path: Path, cap: int, head: int = 0) -> bytes:
    """A log's end (with its start), cleaned. A little more than that is read: a name cut in two at the edge could not be
    known, so the edge itself is dropped."""
    first, end = _read(path, cap + 4 * KB, head)
    cut = bool(first) or path.stat().st_size > cap + 4 * KB + head
    text = cleaner.data(end)
    if cut:
        text = text.partition("\n")[2] or ""
    out = _cut(text, cap)
    if first:
        begin = cleaner.data(first).rpartition("\n")[0]
        out = _cut(begin, head) + b"\n[...]\n" + out.removeprefix(b"[...]\n")
    return out


def _registry(key: str, *names: str) -> list:
    import winreg
    out = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
        for name in names:
            try:
                out.append(winreg.QueryValueEx(k, name)[0])
            except OSError:
                out.append(None)
    return out


def _windows() -> str:
    build = sys.getwindowsversion()
    text = f"Windows {build.major}.{build.minor} build {build.build}"
    product, shown = _registry(r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "ProductName", "DisplayVersion")
    return f"{text} ({product}{' ' + shown if shown else ''})" if product else text


def _graphics() -> str:
    found = []
    for n in range(8):
        try:
            name, version = _registry(rf"{PC_CLASS}\{n:04d}", "DriverDesc", "DriverVersion")
        except OSError:
            continue
        if name and not any(name in f for f in found):
            found.append(f"{name} (driver {version})")
    return ", ".join(found) or "not known"


def _processor() -> str:
    return " ".join(str(_registry(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString")[0]).split())


def _free(settings: Settings) -> str:
    out = {}
    for path in (settings.game, settings.state, settings.setup, settings.build_out):
        if path is not None:
            drive = Path(os.path.abspath(path)).anchor
            if drive not in out:
                try:
                    out[drive] = f"{drive} {shutil.disk_usage(drive).free / 1e9:.1f} GB free"
                except OSError:
                    out[drive] = f"{drive} not there"
    return ", ".join(out.values())


def manager_version() -> str:
    try:
        info = releases.release_info()
    except releases.ReleaseError:
        return "unknown (release.json is damaged)"
    return info["tag"] if info else "a developer copy"


def fastball_version(settings: Settings) -> str:
    """The Fastball the game was built with, else the setup's."""
    import json
    try:
        doc = json.loads((Path(settings.game) / fastball.RECORDS[0]).read_text(encoding="utf-8-sig"))
        if isinstance(doc.get("release"), str):
            return doc["release"]
    except (OSError, ValueError, AttributeError):
        pass
    try:
        return (Path(settings.setup) / "VERSION").read_text(encoding="utf-8").strip() or "unknown"
    except (OSError, TypeError, ValueError):
        return "unknown"


def _setup_version(settings: Settings) -> str:
    if settings.setup is None:
        return "no Setup folder chosen"
    return (Path(settings.setup) / "VERSION").read_text(encoding="utf-8").strip()


def _last_error(app) -> str:
    snap = app.session.snapshot()
    if snap["status"] == "error":
        return snap["message"]
    try:
        _first, end = _read(Path(app.settings.state) / "logs" / "manager.log", 400 * KB)
    except FileNotFoundError:
        return "none"
    said = [line[8:] for line in end.decode("utf-8", "replace").splitlines() if line.startswith("[error] ")]
    return f"{said[-1]} (an earlier one)" if said else "none"


def _mods(state: dict) -> str:
    on = [f"  {m['name']} {m['version'] or ''}".rstrip() + f" [{m['id']}]" + (" (cannot run here)" if m["code_cant_run"] else "")
          for m in state["mods"] if m["on"]]
    said = "\n".join([f"{len(on)} on, {len(state['mods']) - len(on)} off", *on])
    return said + (f"\n  Problem: {state['error']}" if state.get("error") else "")


def _code_mods(app) -> str:
    settings = app.settings
    all_mods = mods.visible(mods.load_all(settings), settings)
    from . import builder
    stored, out = codemods.load_state(settings), []
    for cs in codemods.plan(settings, all_mods, builder.builtin_patches(settings)):
        switch = stored["sets"].get(cs.key)
        if switch is not None and switch != codemods.default_on(cs):
            out.append(f"  {cs.key}: {'on' if switch else 'off'}")
        for dial in cs.dials:
            if "start" not in dial:
                continue
            value, start = codemods.dial_value(dial, cs.mod_id, stored), codemods.dial_value(dial, cs.mod_id, {})
            if value != start:
                line = f"  {cs.mod_id}/{dial['name']}: {value:g} (starts at {start:g})"
                if line not in out:
                    out.append(line)
    return "\n".join(["as they come"] if not out else ["changed", *out])


def _settings(app) -> str:
    usual = Settings()
    out = [f"  {f.name}: {getattr(app.settings, f.name)}" for f in fields(Settings)
           if getattr(app.settings, f.name) != getattr(usual, f.name)]
    return "\n".join(["as they come"] if not out else ["changed", *out])


def _build(state: dict) -> str:
    b = state.get("build") or {}
    if "error" in b:
        return f"cannot be told: {b['error']}"
    out = ["not built" if not b.get("exe") else "up to date" if b.get("up_to_date") else "has to be built again"]
    for name, why in {**(b.get("left_out") or {}), **(b.get("code_left_out") or {})}.items():
        out.append(f"  left out: {name}: {why}")
    if b.get("last_error"):
        out.append(f"  last build error: {b['last_error']}")
    return "\n".join(out)


def _extras(e: dict) -> str:
    names = {"game": "as the game has it", "owned": "everything unlocked", "packs": "earned from packs"}
    said = [f"equipment {names.get(e['equipment'], e['equipment'])}",
            f"Diamond Dynasty offline {'on' if e['diamond_dynasty'] else 'off'}"]
    said += [text for key, text in (("unfinished", "a change is not finished"), ("unlocks_at_play", "the next PLAY unlocks it"))
             if e.get(key)]
    return ", ".join(said) + (f"; {e['cannot']}" if e.get("cannot") else "")


def _update(state: dict) -> str:
    newer, u = state.get("newer_release"), state.get("update_all")
    out = [f"release {newer['release']} is out" if newer else "no newer release known"]
    if u:
        out.append(f"{'begun, ' if u['resume'] else ''}left to do: {', '.join(u['steps'])}")
        if u["cannot"]:
            out.append(u["cannot"])
    return "; ".join(out)


def _profile(state: dict) -> str:
    saves = state.get("saves") or {}
    last = saves.get("last")
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(last["when"])) if last else "none yet"
    return f"{state.get('profile')}; last automatic save backup: {when}" + ("" if saves.get("auto") else " (switched off)")


def summary(app) -> str:
    """summary.txt before it is cleaned. Each line stands alone: one that cannot be found out says so."""
    settings, state = app.settings, {}

    def ask(find: Callable) -> str:
        try:
            return str(find())
        except Exception as err:  # noqa: BLE001 - a report is wanted most when something is broken
            return f"cannot be told ({type(err).__name__}: {err})"
    trouble = ask(lambda: state.update(app.state(False)) or "")
    now = f"{time.strftime('%Y-%m-%d %H:%M')}"
    rows = [("Manager", manager_version), ("Fastball in the game", lambda: fastball_version(settings)),
            ("Fastball's setup", lambda: _setup_version(settings)),
            ("Game", lambda: config.game_version(settings) or "not a version the manager knows"),
            ("Game problem", lambda: state["game_problem"] or state.get("code_problem") or "none"),
            ("Windows", _windows), ("Python", platform.python_version), ("Processor", _processor),
            ("Graphics", _graphics), ("Disks", lambda: _free(settings)), None,
            ("Status", lambda: f"{app.session.status}: {app.session.message}".rstrip(": ")),
            ("Last error", lambda: _last_error(app)), ("PLAY is blocked", lambda: state["play_block"] or "no"),
            ("PLAY starts", lambda: app._exe_folder() / "mlb.exe"), ("Profile", lambda: _profile(state)), None,
            ("Mods", lambda: _mods(state)), ("Code mods", lambda: _code_mods(app)), ("Settings", lambda: _settings(app)),
            ("Build with the mods", lambda: _build(state)), ("Offline extras", lambda: _extras(state["extras"])),
            ("Updates", lambda: _update(state))]
    out = [f"Show Mod Manager problem report, {now}", ""]
    if trouble:
        out += [f"The manager's state {trouble}", ""]
    out += ["" if row is None else f"{row[0]}: {ask(row[1])}" for row in rows]
    return "\n".join(out) + "\n"


def _newest(folder: Path, patterns: tuple, count: int) -> list[Path]:
    found = {p for pattern in patterns for p in folder.glob(pattern) if p.is_file()}
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)[:count]


def sources(app) -> list[tuple[str, Callable[[], list[Path]]]]:
    """(the file in the zip, where it is read from). Nothing else is ever read into a report."""
    settings = app.settings
    logs = Path(settings.state) / "logs"
    exe = app._exe_folder   # asked for each file: a mod that cannot be read costs that file only
    return [("manager.log", lambda: [logs / "manager.log"]), ("build.log", lambda: [logs / "build.log"]),
            ("mlb.log", lambda: [exe() / "logs" / "mlb.log"]),
            ("game-output.log", lambda: [logs / "game-stdout.log"]),
            ("packages-server.log", lambda: [exe() / "logs" / "packages-server.log"]),
            ("setup.log", lambda: _newest(Path(settings.setup) / "logs", ("*.log",), 1) if settings.setup else []),
            ("crash.txt", lambda: _newest(exe() / "logs", ("crash*.txt", "crash*.log"), CRASHES)),
            ("mlb.cfg", lambda: [exe() / "mlb.cfg"])]


def _typed(paths) -> set[str]:
    """What the player typed on the game's keyboard, from the whole of the logs, however long: also what stands before the
    end that comes into the report."""
    out = set()
    for path in paths:
        try:
            with open(path, "rb") as f:
                for line in f:
                    if b"swkbd: " in line:
                        out |= redact.typed(line.decode("utf-8", "replace"))
        except OSError:   # none there, or held: then it is not in the report either
            pass
    return out


def make_cleaner(app) -> redact.Cleaner:
    settings, ids = app.settings, []
    try:
        ids = [m.id for m in mods.load_all(settings)]
    except (mods.ManifestError, OSError):
        try:
            ids = [p.name for p in Path(settings.mods).iterdir()]
        except OSError:
            pass
    exes = (Path(settings.game), Path(settings.build_out))
    names = _typed([Path(settings.state) / "logs" / "game-stdout.log", *(exe / "logs" / "mlb.log" for exe in exes)])
    for exe in exes:   # the player's name in the game
        name = display._settings_in(exe / display.CFG).get("NICKNAME", "").strip()
        if name and name.lower() != "player":
            names.add(name)
    folders = [(settings.game, "[game]"), (settings.setup, "[setup]"), (settings.state, "[state]"), (settings.mods, "[mods]"),
               (settings.build_out, "[build]"), (settings.runtime_dir, "[runtime]"), (config.MANAGER, "[manager]"),
               (settings.recomp, "[source]"), (settings.build_wt, "[worktree]"), (settings.theshow, "[theshow]")]
    own = [settings.profile_override] if settings.profile_override is not None else []
    return redact.for_this_pc(names, own, ids, [(path, to) for path, to in folders if path is not None])


def gather(app) -> list[Item]:
    """What the zip will hold, the summary first."""
    cleaner, items, missing = make_cleaner(app), [], []
    for name, where in sources(app):
        about, cap = KINDS[name]
        try:
            paths = where()
        except Exception as err:  # noqa: BLE001
            paths = []
            missing.append(f"{name}: {type(err).__name__}: {err}")
        if not paths:
            missing.append(f"{name}: there is none")
        for n, path in enumerate(paths, 1):
            stem, dot, end = name.rpartition(".")
            shown = name if len(paths) == 1 else f"{stem}-{n}{dot}{end}"
            try:
                items.append(Item(shown, about, _file(cleaner, path, cap, HEAD if name == "mlb.log" else 0)))
            except FileNotFoundError:
                missing.append(f"{shown}: there is none")
            except Exception as err:  # noqa: BLE001 - held by another program, or no text at all
                missing.append(f"{shown}: could not be read ({type(err).__name__}: {err})")
    text = summary(app) + "\nIn this report\n" + "".join(f"  {i.name}: {i.about}\n" for i in items)
    text += "Not in it\n" + "".join(f"  {m}\n" for m in missing) if missing else ""
    about, cap = KINDS["summary.txt"]
    return [Item("summary.txt", about, cleaner.text(text).encode("utf-8", "replace")[:cap]), *items]


def pack(items: list[Item]) -> bytes:
    out = BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for item in items:
            z.writestr(item.name, item.data)
    return out.getvalue()


def save(settings: Settings, items: list[Item]) -> Path:
    """The zip in state/reports; its name says when, and nothing about the player."""
    folder = Path(settings.state) / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    data = pack(items)
    base, n = folder / time.strftime("mod-manager-report-%Y%m%d-%H%M%S"), 1
    while True:
        path = Path(f"{base}{'' if n == 1 else f'-{n}'}.zip")
        try:
            with open(path, "xb") as f:
                f.write(data)
            return path
        except FileExistsError:
            n += 1


TEMPLATE = """**What happened?**


**What did you expect?**


**Report file:** drag the .zip here

Manager {manager}, Fastball {fastball}
"""


def page(repo: str, manager: str, fastball_release: str) -> str:
    """The address of GitHub's new-issue page with a short template; the versions are all it says of this PC."""
    def clean(version: str) -> str:
        found = re.match(r"[0-9A-Za-z.+-]{1,40}", version) if any(c.isdigit() for c in version) else None
        return found[0] if found else "unknown"
    body = TEMPLATE.format(manager=clean(manager), fastball=clean(fastball_release).split("+")[0])
    return f"https://github.com/{repo}/issues/new?body={quote(body, safe='')}"
