"""Saving to: which mod an edit made on the GAME FILES and TEXTURES screens goes into.

Two ways, kept in state/saving.json: "auto" (the default) puts each kind of edit in its own mod, "My Uniforms",
"My Bats", "My Stadiums", "My Menus" or "My Game Files" (Mod the Show Manager's idea: such a mod's mod.json says
"workspace": <kind>, and a mod made there with that key is found too); "one" puts every edit in one mod the
player picked. Only mods the player made can take edits: not a mod that came with a release, not one built from
the Fastball source, and not one that runs its own install steps.
"""
import json
from dataclasses import dataclass
from pathlib import Path

from . import config, releases

KINDS = {"uniforms": "My Uniforms", "bats": "My Bats", "stadiums": "My Stadiums", "menus": "My Menus",
         "files": "My Game Files"}
KINDS["sounds"] = "My Sounds"      # SOUNDS screen: replaced streams
# the "workspace" Mod the Show Manager writes in an automatic mod's mod.json (its tab names), matched in any case
WORKSPACES = {"uniforms": "Uniforms", "stadiums": "Stadiums", "menus": "Menus", "bats": "Bats & Gear",
              "files": "Other"}
WORKSPACES["sounds"] = "Sounds"
KINDS["models"] = "My Models"      # 3D MODELS screen: changed models
WORKSPACES["models"] = "Other"     # Mod the Show Manager's docs name no models workspace: its "Other", as My Game Files
BY_NAME = {"models"}               # kinds that share their workspace with another: found by their name too
FILE = "saving.json"


class SavingError(Exception):
    """A plain sentence: why the edit has no mod to go into."""


@dataclass
class Target:
    mod_id: str
    name: str
    folder: Path
    textures: Path
    romfs: Path
    created: bool


def _path(settings) -> Path:
    return Path(settings.state) / FILE


def choice(settings) -> dict:
    try:
        data = json.loads(_path(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if isinstance(data, dict) and data.get("mode") == "one" and isinstance(data.get("mod"), str):
        return {"mode": "one", "mod": data["mod"]}
    return {"mode": "auto", "mod": None}


def editable(settings, all_mods) -> list:
    """The mods edits may go into, in the given order."""
    try:
        downloaded = set(releases.installed(settings))
    except releases.ReleaseError:
        downloaded = None
    dev = config.mode(settings) == "dev"
    out = []
    for m in all_mods:
        if downloaded is None or m.id in downloaded or (dev and m.runtime) or m.files or m.runtime or m.server:
            continue
        out.append(m)
    return out


def set_choice(settings, body, all_mods) -> dict:
    mode = body.get("mode") if isinstance(body, dict) else None
    if mode == "auto":
        new = {"mode": "auto", "mod": None}
    elif mode == "one":
        mod_id = body.get("mod")
        if not any(m.id == mod_id for m in editable(settings, all_mods)):
            raise SavingError("That mod can't take your edits; pick one you made (a mod that came with a "
                              "release or runs its own install steps can't).")
        new = {"mode": "one", "mod": mod_id}
    else:
        raise SavingError('Saving to must be "auto" or "one".')
    config.write_json_atomic(_path(settings), new)
    return new


def _target(mod, created=False) -> Target:
    folder = Path(mod.folder)
    return Target(mod.id, mod.name, folder, Path(mod.textures) if mod.textures else folder / "textures",
                  Path(mod.romfs) if mod.romfs else folder / "romfs", created)


def _named_for(kind, mod) -> bool:
    """A kind in BY_NAME takes only its own "My ..." mod; the kind it shares a workspace with takes any other."""
    if kind in BY_NAME:
        return mod.name == KINDS[kind]
    return not any(mod.name == KINDS[k] and WORKSPACES[k].lower() == WORKSPACES[kind].lower() for k in BY_NAME)


def peek(settings, kind: str, all_mods) -> Target | None:
    """The mod an edit of this kind would go into now, None when "auto" would make a new one (nothing is made)."""
    return target(settings, kind, all_mods, create=False)


def target(settings, kind: str, all_mods, create: bool = True) -> Target | None:
    """The mod an edit of this kind goes into; in "auto" a new "My ..." mod folder is made when there is none
    (created=True: the caller switches it on)."""
    if kind not in KINDS:
        raise SavingError("That is not a kind of edit the manager knows.")
    pick = choice(settings)
    mods_ok = editable(settings, all_mods)
    if pick["mode"] == "one":
        mod = next((m for m in mods_ok if m.id == pick["mod"]), None)
        if mod is None:
            raise SavingError("The mod you picked under Saving to is gone or can't take edits any more; pick "
                              "another one.")
        return _target(mod)
    for m in mods_ok:
        if (m.workspace or "").strip().lower() == WORKSPACES[kind].lower() and _named_for(kind, m):
            return _target(m)
    if not create:
        return None
    root = Path(settings.mods)
    root.mkdir(parents=True, exist_ok=True)
    base, n = KINDS[kind], 1
    while True:
        folder = root / (base if n == 1 else f"{base} ({n})")
        try:
            folder.mkdir()
            break
        except FileExistsError:
            n += 1
    config.write_json_atomic(folder / "mod.json", {"name": base, "author": "", "version": "1",
                                                 "workspace": WORKSPACES[kind]})
    return Target(folder.name, base, folder, folder / "textures", folder / "romfs", True)
