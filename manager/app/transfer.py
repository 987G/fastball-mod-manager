"""Add a mod from a zip, save a mod as a zip, remove a mod to the Recycle Bin.

A zip from another manager is unpacked only after every entry passed releases.member_problem;
nothing that could run on its own (a program or script) is let in, and an imported mod is never
switched on. Code patches (a "patches" file, a code folder) are let in: the mod is recorded as someone
else's (codemods.mark_imported), so its code says who made it and stays off until switched on. to_recycle_bin lives here (releases imports this module lazily, because this module
imports releases)."""
import ctypes
import json
import os
import shutil
import tempfile
import zipfile
from ctypes import wintypes
from pathlib import Path

from . import applier, codemods, config, mods, releases
from .config import Settings

MAX_BYTES = 4 << 30
MAX_FILES = 20000
JUNK_FILES = {"thumbs.db", "desktop.ini", ".ds_store"}
PROGRAM_SUFFIXES = {".exe", ".dll", ".bat", ".cmd", ".ps1", ".py", ".pyw", ".vbs", ".js", ".msi",
                    ".com", ".scr", ".lnk"}
BLOCK = 1 << 20

FO_DELETE = 0x3
FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 0x4, 0x10, 0x40, 0x400
FOF_WANTNUKEWARNING = 0x4000   # ask before deleting for good (a folder too big for the bin)


class TransferError(Exception):
    """A plain message the player can read."""


def _is_junk(name: str) -> bool:
    parts = name.rstrip("/").split("/")
    return parts[0] == "__MACOSX" or parts[-1].lower() in JUNK_FILES


def _free_name(settings: Settings, base: str) -> str:
    mods_dir = Path(settings.mods)
    name, n = base, 1
    while (mods_dir / name).exists():
        n += 1
        name = f"{base} ({n})"
    return name


def import_zip(zip_path: Path, settings: Settings, set_keys: dict | None = None,
               default_keys: dict | None = None) -> str:
    """Unpack the mod in `zip_path` into the mods folder and return its new id (its folder name).
    TransferError, with nothing left behind, when the zip is not a safe, usable mod. `set_keys` are
    written into its mod.json, `default_keys` only where mod.json lacks them (a shared mod's
    shared_id and author), before the folder joins the mods."""
    zip_path = Path(zip_path)
    mods_dir = Path(settings.mods)
    mods_dir.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            members = [i for i in zf.infolist() if not _is_junk(i.filename)]
            _check_members(members, mods_dir)
            files = [i for i in members if not i.is_dir()]
            top = _top_folder(files)
            base = top if top is not None else zip_path.name.removesuffix(".zip").removesuffix(".ZIP")
            _refuse_programs_in_manifest(zf, top)
            temp = Path(tempfile.mkdtemp(prefix=".import-", dir=mods_dir))
            try:
                name = _free_name(settings, base)
                dest = temp / name
                _extract(zf, members, dest, top)
                if set_keys or default_keys:
                    _add_keys(dest / "mod.json", set_keys or {}, default_keys or {})
                coded = _check_manifest(dest)
                keep_selection(settings)
                if coded:   # labelled before it is in the mods folder: never someone else's code unlabelled
                    codemods.mark_imported(settings, name)
                try:
                    os.rename(dest, mods_dir / name)
                except OSError:
                    if coded:
                        codemods.forget_imported(settings, name)
                    raise
            finally:
                shutil.rmtree(temp, ignore_errors=True)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError, RuntimeError) as err:
        raise TransferError(f"{zip_path.name} is not a usable zip ({err}).") from None
    except OSError as err:
        raise TransferError(f"Adding {zip_path.name} failed ({err}); free some disk space or "
                            "close anything using the mods folder, then try again.") from None
    return name


def _add_keys(path: Path, set_keys: dict, default_keys: dict) -> None:
    """Write keys into an unpacked mod.json (an unreadable one is left for _check_manifest to refuse)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return
    if not isinstance(data, dict):
        return
    data.update(set_keys)
    for key, value in default_keys.items():
        if not data.get(key):
            data[key] = value
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _refuse_programs_in_manifest(zf: zipfile.ZipFile, top: str | None) -> None:
    """A manifest with steps, a server or a runtime part would run programs once switched on."""
    try:
        data = json.loads(zf.read(f"{top}/mod.json" if top else "mod.json").decode("utf-8"))
    except (ValueError, KeyError):
        return  # unreadable: the manifest check after unpacking says so
    why = unsafe_manifest(data)
    if why:
        raise TransferError(why)


def unsafe_manifest(data) -> str | None:
    """Why a mod.json (already parsed) may not come in from outside, as a sentence the player can
    read; None when it only changes game files. Zip import and Mod the Show Manager's mods share it."""
    if isinstance(data, dict) and any(k in data for k in ("files", "server", "runtime")):
        return ("This mod runs programs, so it can't be added from a zip; "
                "mods from a zip may only change game files and the game's code.")
    return None


def _check_members(members: list, mods_dir: Path) -> None:
    root, seen, total, count = mods_dir.resolve(), set(), 0, 0
    for info in members:
        why = releases.member_problem(info, root, seen)
        if why:
            raise TransferError(f"This zip holds an unsafe entry {info.filename!r} ({why}), "
                                "so nothing was added.")
        if info.is_dir():
            continue
        if Path(info.filename).suffix.lower() in PROGRAM_SUFFIXES:
            raise TransferError(f"This zip holds a program ({info.filename!r}); mods may only "
                                "hold data, so nothing was added.")
        total += info.file_size
        count += 1
    if count > MAX_FILES:
        raise TransferError(f"This zip holds {count:,} files; the limit is {MAX_FILES:,}.")
    if total > MAX_BYTES:
        raise TransferError("This zip would unpack to more than 4 GiB, so it was not added.")


def _top_folder(files: list) -> str | None:
    """None when mod.json is at the top; the one top folder's name when it holds mod.json."""
    names = [i.filename for i in files]
    if "mod.json" in names:
        return None
    tops = {n.split("/")[0] for n in names if "/" in n}
    if len(tops) == 1 and len(tops) == len({n.split("/")[0] for n in names}) \
            and f"{next(iter(tops))}/mod.json" in names:
        return next(iter(tops))
    raise TransferError("This zip has no mod.json, so it is not a mod.")


def _extract(zf: zipfile.ZipFile, members: list, dest: Path, top: str | None) -> None:
    dest.mkdir(parents=True)
    written = 0
    for info in members:
        parts = (info.filename[:-1] if info.is_dir() else info.filename).split("/")
        if top is not None:
            parts = parts[1:]
        if not parts:
            continue
        target = dest.joinpath(*parts)
        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info) as src, open(target, "xb") as out:
            while True:
                chunk = src.read(BLOCK)
                if not chunk:
                    break
                written += len(chunk)
                if written > MAX_BYTES:
                    raise TransferError("This zip unpacks to more than 4 GiB, so it was not added.")
                out.write(chunk)


def _check_manifest(folder: Path) -> bool:
    """Whether the unpacked mod has code patches; TransferError when its mod.json can't be used or its
    patch file is outside its folder."""
    try:
        mod = mods._load(folder)
    except mods.ManifestError as err:
        raise TransferError(f"This zip's mod.json cannot be used: {err}") from None
    if mod.patches is not None and not Path(mod.patches).resolve().is_relative_to(folder.resolve()):
        raise TransferError("This zip's mod.json names a code file outside the mod, so nothing was added.")
    return bool(mod.patches or mod.code is not None)


def export_zip(mod: mods.Mod, settings: Settings) -> Path:
    """Save `mod` as state/exports/<id>.zip with its folder inside under its own name. A mod with
    a ship list saves only the files it ships."""
    out_dir = Path(settings.state) / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{mod.id}.zip"
    folder = Path(mod.folder)
    if mod.ship is not None:
        files = mods.shipped_files(mod)
        root = folder.resolve()
    else:
        files = sorted(p for p in folder.rglob("*") if p.is_file())
        root = folder
    temp = out.with_name(out.name + ".part")
    try:
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in files:
                zf.write(path, f"{folder.name}/{path.relative_to(root).as_posix()}")
        os.replace(temp, out)
    except OSError as err:
        temp.unlink(missing_ok=True)
        raise TransferError(f"Saving {mod.name} as a zip failed ({err}).") from None
    return out


class _SHFILEOPSTRUCT(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort),
                ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", wintypes.LPCWSTR)]


def to_recycle_bin(path: Path) -> None:
    """Send a file or folder to the Recycle Bin without the usual "are you sure" box. When Windows
    would delete it for good instead (too big for the bin), it asks first (FOF_WANTNUKEWARNING);
    saying no, or any refusal, is a TransferError and nothing is deleted."""
    op = _SHFILEOPSTRUCT()
    op.wFunc = FO_DELETE
    op.pFrom = str(Path(path)) + "\0"  # the API wants a double-null-terminated list
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_WANTNUKEWARNING
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if result != 0 or op.fAnyOperationsAborted:
        raise TransferError(f"Windows could not move {path} to the Recycle Bin (code {result}); "
                            "close anything using it, then try again.")


def remove_mod(mod_id: str, settings: Settings) -> None:
    """Send an off mod's folder to the Recycle Bin. A mod that is switched on, or whose files are
    still in the game, is refused; a mod the manager downloaded goes through releases.remove."""
    try:
        all_mods = mods.load_all(settings)
    except (mods.ManifestError, OSError) as err:
        raise TransferError(f"Cannot read the mods in {settings.mods} ({err}).") from None
    mod = next((m for m in all_mods if m.id == mod_id), None)
    if mod is None:
        raise TransferError(f"There is no mod {mod_id!r} to remove.")
    if is_source(mod, settings):
        raise TransferError(source_text(mod))
    if _is_on(mod_id, all_mods, settings):
        raise TransferError(f"{mod.name} is switched on; turn it off first, then remove it.")
    try:
        in_game = applier.in_game(mod, settings, all_mods)
    except applier.StepFailed as err:
        raise TransferError(f"Cannot tell whether {mod.name}'s files are still in the game "
                            f"({err}); fix that first, then remove it.") from None
    if in_game:
        raise TransferError(f"{mod.name}'s files are still in the game; press Play once with it "
                            "switched off, then remove it.")
    if mod_id in releases.installed(settings):
        try:
            releases.remove(mod_id, settings, lambda _line: None)
        except releases.ReleaseError as err:
            raise TransferError(str(err)) from None
    else:
        to_recycle_bin(Path(mod.folder))
    codemods.forget_imported(settings, mod_id)   # a later mod of this name is not someone else's


def is_source(mod: mods.Mod, settings: Settings) -> bool:
    """A mod of the player's own source tree in dev mode: not a downloaded release mod, and it has a
    runtime, file steps, a server, code patches or a code part. Never removed here. Pure game-file
    mods are not sources."""
    if config.mode(settings) != "dev":
        return False
    try:
        if mod.id in releases.installed(settings):
            return False
    except releases.ReleaseError:
        return True   # cannot tell whether it came with a release: do not recycle it
    return bool(mod.runtime or mod.files or mod.server or mod.patches or mod.code is not None)


def source_text(mod: mods.Mod) -> str:
    return f"{mod.name} is one of your mod sources, so it is not removed here."


def keep_selection(settings: Settings) -> None:
    """With no selection.json every mod counts as on, so a mod folder that joins the library would
    be played at once. Call before a folder is added: it writes the mods there now as the selection
    (the new one is not among them). Nothing happens when a selection file exists, or when the
    mods cannot be read."""
    path = Path(settings.state) / "selection.json"
    if path.exists():
        return
    try:
        ids = [m.id for m in mods.load_all(settings)]
    except (mods.ManifestError, OSError):
        return
    config.write_json_atomic(path, ids)


def _is_on(mod_id: str, all_mods: list, settings: Settings) -> bool:
    """As server.App.selected reads state/selection.json: no file yet means every mod is on."""
    path = Path(settings.state) / "selection.json"
    try:
        ids = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        ids = None
    if not isinstance(ids, list):
        raise TransferError(f"The mod selection {path} cannot be read; switch a mod on or off "
                            "on Home, then try again.")
    return mod_id in ids
