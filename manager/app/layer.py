"""The game-file layer: each game file worked out from the original plus every switched-on mod,
in library order (later wins; roster BINs of equal size are merged byte by byte).

Texture packs (*.TEX): a mod's textures/<path>/<PACK>.TEX/<name>.png pictures (texture_parts) go into
that pack, on top of the original or of the last mod's whole replacement file. Each picture replaces
every texture of its name (any case, the file name cut at "__"); of two mods' pictures of one name
the later one goes in, pictures of different names all go in. In a UNIFORM.TEX, a "<stem>-color"
picture whose "<stem>-normal" no mod brings also takes the old logo out of that normal's shine
(replace.normal_pairs, flattened_normal). The pack is built by app/texworker.py
under the setup's Python (it needs numpy), below normal priority, stopped when it goes quiet for
TEX_IDLE seconds, from the original every time (a built pack keeps the data it replaced), into
state/cache/tex/<sha256 of the input hash and the base pack's hash>.TEX (the input hash names the
pack and the builder's code); the game gets a copy, checked after it lands. Play checks every picture first (check_textures: the pack has a texture of that name in a format the
manager can write, the picture's size can be read), all before any game file changes.

A stadium's lighting textures (FLUX_LIGHTMAPS.TEX) take EXR pictures the same way: <name>.exr, or one per layer,
<name>__layer1.exr and <name>__layer2.exr, each a picture of its own (replace.light_problem has the rules).

Roster files: each rosters/*.json of a mod (roster_parts, file-name order) is a part of all six roster
databases (rosters.ROSTER_FILES). The six are built together (build_rosters): each one's whole files
and byte merge first, then every roster file of every mod, in library order, carried out once on
ROSTERS.BIN + PLAYERS.BIN as they came out, and each field the roster files changed copied into all
six. What a roster file asks for that the game can't take is cut, clamped or skipped with a note
(logged at Play, listed in SHOW CHANGES); only base roster files that can't be read stop Play, before
any game file changes (check_roster_plan, and again in sync). A copy (_LIVE, _INJ) the game does not
have is left out with a note.

Screen layouts (*.NSW): a mod's layouts/*.json recipes (layout_parts, app/layouts/recipe.py: saved styles and moves)
are carried out on top of the last mod's whole replacement file (or the original), in library order, then file-name
order inside a mod, then entry order; a saved style starts over from the original, so it wins over everything before
it. Built in memory (bytes); Play checks them all first (check_layout_plan), before any game file changes.

Imported fonts (font_parts, phase 7c): a mod's layouts recipe entry {"file": FONTS.NSW, "fonts": {"25": "<name>"}}
(or a design's "fonts") and the font file in its layouts/fonts/ folder are a "font" part on FONTS.NSW and on FONTS.TEX.
For each game font the last mod's font wins; the letters' places are worked out from the game's own FONTS.NSW
(layouts/fontsheet.plan), written into the table on top of the last whole file (or the original), and drawn into the
sheet's free rows by the texture worker (with any pictures for that pack). Fonts that can't be read or don't fit stop
Play before any game file changes (check_font_plan).

Sounds in sound banks (sound_parts, phase 10c): a mod's sounds/<path>/<BANK>.BNK/<sound name>.wav (any WAV up to
60 s; the sound worker makes one that isn't 16-bit 48000 Hz with the sound's channel count fit, cached in
state/cache/sounds/bank) replaces every sound of that name in that bank (bnk.plain_name; "#<n>.wav" the n-th
waveform only), as 16-bit PCM (app/audio/bnk.py). Built in memory once per Play on the last mod's whole replacement
file or the original, in library order: of two mods' sounds of one waveform the later one goes in. Play checks every
sound first without building (check_sound_plan: names, loops, lengths from the headers, the bank-size cap), before any
game file changes.

Files the manager owns (own_parts, mod id OWN): the Start-up Switches of the CODE MODS screen, written as
BOOT/CONFIG_MAIN_USER.TXT (codemods.startup_file). They come last, so they win over a mod's copy. Unlike a mod's
file, a file the manager owns may be one the game does not have: its original is recorded as ABSENT (no backup), and
taking it out deletes it."""
import ast
import hashlib
import json
import os
import re
import shutil
import queue
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import codemods, le90, packs, procs, rosters
from .audio import bnk, wav
from .layouts import fontfile, fontsheet
from .layouts import recipe as layout_recipe
from .mods import Mod
from .tex import exr, png, replace, tx12

BLOCK = 4096
STACKABLE = {"FRONTEND/STATS/ROSTERS.BIN", "FRONTEND/STATS/ROSTERS_LIVE.BIN",
             "FRONTEND/STATS/ROSTERS_INJ.BIN", "FRONTEND/STATS/PLAYERS.BIN",
             "FRONTEND/STATS/PLAYERS_LIVE.BIN", "FRONTEND/STATS/PLAYERS_INJ.BIN"}


@dataclass
class Part:
    """One mod's contribution to one game file."""
    mod_id: str
    kind: str          # "file", "texture", "roster", "layout", "font" or "sound"
    source: Path
    detail: str = ""   # a texture: the name it replaces, lower-case; a roster file: its file name;
                       # a layout: its recipe entry as JSON; a font: {"font": game font, "name": its name};
                       # a sound: the sound's name lower-case without ".wav", or "#<n>"
    keep_normal: bool = False   # a texture whose mod says "keep_normals": its normal map is left as it is


@dataclass
class Target:
    """Everything that builds one game file, in library order."""
    rel: str
    parts: list[Part] = field(default_factory=list)
    merged: bool = False   # set by build(): the bytes of several mods were combined
    # a roster database: the whole files of ROSTERS.BIN and PLAYERS.BIN, which its roster files run on
    base_parts: list[tuple[str, Part]] = field(default_factory=list)
    # sound parts: {part detail: offsets of the waveforms it means in the base bank} (resolve_sounds, a build)
    sound_offsets: dict = field(default_factory=dict)


def whole_files(mod: Mod) -> list[tuple[str, Part]]:
    """Replacement files from the mod's romfs folder."""
    if mod.romfs is None:
        return []
    return [(rel, Part(mod.id, "file", src)) for rel, src in packs.pack_files(mod).items()]


def texture_name(file_name: str) -> str:
    """The texture a picture replaces: its file name without ".png" (or ".exr"), cut at the first "__", lower-case."""
    return file_name[:-len(".png")].split("__", 1)[0].lower()


def texture_slot(file_name: str) -> str:
    """The place a picture goes in: texture_name(), with "__layer<k>" for an EXR of one layer (replace.slot)."""
    name = file_name[:-len(".png")].lower()
    if file_name.lower().endswith(".exr") and replace.slot(name)[1]:
        return f"{texture_name(file_name)}__layer{replace.slot(name)[1]}"
    return texture_name(file_name)


def texture_parts(mod: Mod) -> list[tuple[str, Part]]:
    """One part per PNG or EXR under the mod's textures folder, for the pack folder it is in (the path up to
    and including the *.TEX folder, upper-case). LayerError for one in no *.TEX folder."""
    if mod.textures is None:
        return []
    root = Path(mod.textures)
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            if not name.lower().endswith((".png", ".exr")):
                continue
            path = Path(dirpath) / name
            folders = path.relative_to(root).parts[:-1]
            ends = [i for i, f in enumerate(folders) if f.upper().endswith(".TEX")]
            if not ends:
                raise LayerError(f"{mod.name} has a picture {path.relative_to(root).as_posix()} that is "
                                 "not inside a texture pack folder.")
            pack = "/".join(folders[:ends[-1] + 1]).upper()
            out.append((pack, Part(mod.id, "texture", path, texture_slot(name),
                                   keep_normal=getattr(mod, "keep_normals", False))))
    return out


def roster_parts(mod: Mod) -> list[tuple[str, Part]]:
    """For each *.json directly in the mod's rosters folder (in file-name order, as Mod the Show Manager
    sorts them: capitals before small letters), one part on each of the six roster databases."""
    if mod.rosters is None or not Path(mod.rosters).is_dir():
        return []
    files = sorted((p for p in Path(mod.rosters).iterdir() if p.is_file() and p.name.lower().endswith(".json")),
                   key=lambda p: p.name)
    return [(rel, Part(mod.id, "roster", path, path.name)) for path in files for rel in rosters.ROSTER_FILES]


CONTRIBUTORS: list[Callable[[Mod], list[tuple[str, Part]]]] = [whole_files, texture_parts, roster_parts]
OWN = "_manager"     # the "mod" id of the files the manager owns (own_parts)
ABSENT = "absent"    # the recorded original of a file the manager owns that the game did not have


def own_parts(settings) -> list[tuple[str, Part]]:
    """The game files the manager owns: the ticked Start-up Switches as BOOT/CONFIG_MAIN_USER.TXT."""
    path = codemods.startup_file(settings)
    return [(codemods.STARTUP_REL, Part(OWN, "file", path))] if path is not None else []


def _owned(target) -> bool:
    return bool(target.parts) and all(p.mod_id == OWN for p in target.parts)
ROSTER_BASES = (packs.key(rosters.ROSTERS), packs.key(rosters.PLAYERS))


def targets(mods_in_order: list[Mod], game_paths: dict[str, str] | None = None,
            extra=()) -> dict[str, Target]:
    """Game files any switched-on mod touches, keyed by packs.key(rel), then the `extra` parts
    ((rel, Part), the files the manager owns). `game_paths` (key -> the game index's spelling,
    leading "/" allowed) names a file the way the game does; without it, the first spelling seen,
    upper-cased."""
    out: dict[str, Target] = {}
    found = [(rel, part) for mod in mods_in_order for contribute in CONTRIBUTORS for rel, part in contribute(mod)]
    for rel, part in found + list(extra):
        k = packs.key(rel)
        target = out.get(k)
        if target is None:
            spelled = (game_paths or {}).get(k)
            target = out[k] = Target(spelled.lstrip("/") if spelled else k)
        target.parts.append(part)
    for target in out.values():   # a roster database is built from these two as the whole files left them
        if _rosters(target):
            target.base_parts = [(out[k].rel, p) for k in ROSTER_BASES if k in out for p in _files(out[k])]
    return out


def _size(data: bytes | Path) -> int:
    return len(data) if isinstance(data, bytes) else Path(data).stat().st_size


def _textures(target: Target) -> list[Part]:
    return [p for p in target.parts if p.kind == "texture"]


def _files(target: Target) -> list[Part]:
    return [p for p in target.parts if p.kind == "file"]


def _rosters(target: Target) -> list[Part]:
    return [p for p in target.parts if p.kind == "roster"]


def build(target: Target, original: bytes | Path, settings=None,
          log: Callable[[str], None] | None = None, names: dict[str, str] | None = None) -> bytes | Path:
    """The file's new content. A texture pack (`settings` needed): the built pack in the texture
    cache (a Path, copied later), made from the last whole file or the original, merged when
    several mods are in it. A layout with recipes: bytes, the recipes carried out on the last
    whole file or the original. Otherwise its whole files (_build_files). A roster database is
    built with the other five (build_rosters), never here."""
    if _layouts(target):
        target.merged = len(_from(target)) > 1
        return _build_layout(target, original, words=_words_for(target, settings))
    if _sounds(target):
        target.merged = len(_from(target)) > 1
        return _build_bank(target, original, settings, names)
    if _fonts(target) and not _tex_built(target):
        target.merged = len(_from(target)) > 1
        return _build_font_table(target, original)
    if _tex_built(target):
        if settings is None:
            raise ValueError("building a texture pack needs the settings")
        files = _files(target)
        target.merged = len(_from(target)) > 1
        return _build_textures(settings, target, Path(files[-1].source) if files else original, log)
    if _rosters(target):
        raise ValueError("a roster database is built with the other five by build_rosters")
    return _build_files(target, original)


def _build_files(target: Target, original: bytes | Path) -> bytes | Path:
    """The file as its whole-file parts make it: with none, the original; the last part's source (a
    Path, copied later); a STACKABLE file whose parts and original are all one size: bytes, each
    part's changes laid on the original in order (target.merged True). Otherwise the last part wins
    and target.merged is False."""
    target.merged = False
    files = _files(target)
    if not files:
        return original
    last = files[-1].source
    if len(files) < 2 or packs.key(target.rel) not in STACKABLE:
        return last
    size = _size(original)
    if any(_size(p.source) != size for p in files):
        return last
    base = original if isinstance(original, bytes) else Path(original).read_bytes()
    result = bytearray(base)
    for part in files:
        data = Path(part.source).read_bytes()
        for start in range(0, size, BLOCK):
            end = min(start + BLOCK, size)
            if data[start:end] == base[start:end]:
                continue
            for i in range(start, end):
                if data[i] != base[i]:
                    result[i] = data[i]
    target.merged = True
    return bytes(result)


# ---- roster databases ---------------------------------------------------------------------------
def _read(data: bytes | Path) -> bytes:
    return data if isinstance(data, bytes) else Path(data).read_bytes()


def _carry_out(plan: dict[str, Target], sources: dict[str, bytes | Path],
               names: dict[str, str]) -> tuple[dict[str, bytes], list[tuple[Part | None, str, str]]]:
    """The roster databases built (as build_rosters), and every note as (the roster file it is about, or
    None for a note about a database; the mod's name; the note)."""
    keys = [k for k, t in plan.items() if _rosters(t)]
    if not keys:
        return {}, []
    parts = _rosters(plan[keys[0]])
    first = names.get(parts[0].mod_id, parts[0].mod_id)
    missing = [k for k in ROSTER_BASES if k not in keys]
    if missing:   # every roster file is a part of all six, so only a plan made by hand lacks one
        raise LayerError(f"{first} can't go on: {missing[0]} is not among the files it changes.")
    pre = {k: _read(_build_files(plan[k], sources[k])) for k in keys}
    try:
        league = rosters.League(pre[ROSTER_BASES[0]], pre[ROSTER_BASES[1]])
    except le90.Le90Error as err:
        raise LayerError(f"{first} can't go on: the game's roster files can't be read ({err}).") from None
    notes: list[tuple[Part | None, str, str]] = []
    for part in parts:
        who = names.get(part.mod_id, part.mod_id)
        try:
            doc = rosters.load(part.source)
        except rosters.RecipeError as err:
            notes.append((part, who, f"{part.detail} {err}, so it was skipped."))
            continue
        except OSError as err:
            notes.append((part, who, f"{part.detail} can't be opened ({err.strerror or err}), so it was skipped."))
            continue
        seen = len(league.notes)
        league.apply_doc(doc, part.detail)
        notes += [(part, who, note) for note in league.notes[seen:]]
    out = {}
    for k in keys:
        seen = len(league.notes)
        out[k] = league.write_into(plan[k].rel, pre[k])
        notes += [(None, first, note) for note in league.notes[seen:]]
    return out, notes


def build_rosters(plan: dict[str, Target], sources: dict[str, bytes | Path],
                  names: dict[str, str]) -> tuple[dict[str, bytes], list[str]]:
    """({key: built bytes} for every roster database in `plan` (key -> target; `sources`: key -> its
    original), the notes): each one's whole files first (_build_files), then every roster file, in order,
    carried out once on ROSTERS.BIN and PLAYERS.BIN as they came out, then the changed fields copied into
    each. What a roster file asks for that the game can't take is cut, clamped or skipped, and each such
    note comes back as "<mod>: <note>". LayerError only when ROSTERS.BIN or PLAYERS.BIN can't be read;
    nothing is written here."""
    built, notes = _carry_out(plan, sources, names)
    return built, [f"{who}: {note}" for _part, who, note in notes]


def roster_build() -> str:
    """The roster engine's version: a hash of its code (comments and docstrings left out)."""
    return _source_hash(ROSTER_SOURCES)


def _roster_sources(settings, plan: dict[str, Target]) -> dict[str, Path]:
    """Each roster database's original: the layer's backup once recorded, else the game's file."""
    record = _read_layer(settings)
    out = {}
    for k, target in plan.items():
        entry = record.get(k)
        out[k] = (_inside(_layer_folder(settings) / "romfs", entry["path"]) if entry is not None
                  else _inside(packs.romfs_root(settings), target.rel))
    return out


ROSTER_COPIES = frozenset(packs.key(rel) for rel in rosters.ROSTER_FILES) - set(ROSTER_BASES)


def _absent_copies(settings, plan: dict[str, Target]) -> list[str]:
    """Keys of the roster databases' copies (_LIVE, _INJ) that only roster files change and that this
    game does not have (nor the layer's record): they are left out, with a note, rather than refused."""
    record = _read_layer(settings)
    romfs = packs.romfs_root(settings)
    return [k for k, t in plan.items()
            if k in ROSTER_COPIES and not _files(t) and not _textures(t) and k not in record
            and not _inside(romfs, t.rel).is_file()]


def _leave_out_copies(settings, plan: dict[str, Target], names: dict[str, str]) -> list[str]:
    """Takes the absent copies out of `plan`; the notes saying so."""
    notes = []
    for k in _absent_copies(settings, plan):
        who = _rosters(plan[k])[0].mod_id
        notes.append(f"{names.get(who, who)}: the game has no {plan[k].rel}, so the roster changes were "
                     "not copied into it.")
        del plan[k]
    return notes


def _roster_plan(settings, mods_in_order: list[Mod]):
    """(the roster databases' plan without absent copies, their sources, the mods' names, the notes so
    far). LayerError for a base file the game does not have."""
    plan = {k: t for k, t in targets(mods_in_order).items() if _rosters(t)}
    names = {m.id: m.name for m in mods_in_order}
    if not plan:
        return plan, {}, names, []
    notes = _leave_out_copies(settings, plan, names)
    sources = _roster_sources(settings, plan)
    for k, path in sources.items():
        if not Path(path).is_file():
            who = _rosters(plan[k])[0].mod_id
            raise LayerError(f"{names.get(who, who)} replaces {plan[k].rel}, which this game does not "
                             "have, so it was not switched on.")
    return plan, sources, names, notes


def check_roster_plan(settings, mods_in_order: list[Mod]) -> list[str]:
    """Play's check of every roster file, before any write: carried out in memory and thrown away. The
    notes on what was cut, clamped or skipped ("<mod>: <note>"); LayerError only when the game's
    ROSTERS.BIN or PLAYERS.BIN is missing or can't be read."""
    plan, sources, names, notes = _roster_plan(settings, mods_in_order)
    if not plan:
        return []
    return notes + build_rosters(plan, sources, names)[1]


def roster_file_notes(settings, mods_in_order: list[Mod]) -> dict[str, list[str]]:
    """{roster file path (str): its notes} from the same in-memory run as check_roster_plan, for SHOW
    CHANGES. LayerError as check_roster_plan."""
    plan, sources, names, _notes = _roster_plan(settings, mods_in_order)
    if not plan:
        return {}
    out: dict[str, list[str]] = {}
    for part, _who, note in _carry_out(plan, sources, names)[1]:
        if part is not None:
            out.setdefault(str(part.source), []).append(note)
    return out


def has_rosters(all_targets: dict[str, Target]) -> bool:
    return any(_rosters(t) for t in all_targets.values())


def team_table(settings) -> bytes | None:
    """The original ROSTERS.BIN (the layer's backup, else the game's), to tell which teams roster
    files change; None when it can't be read."""
    k = ROSTER_BASES[0]
    try:
        return Path(_roster_sources(settings, {k: Target(rosters.ROSTERS)})[k]).read_bytes()
    except (OSError, LayerError):
        return None


def _roster_docs(target: Target) -> list:
    docs = []
    for p in _rosters(target):
        try:
            docs.append(rosters.load(p.source))
        except (OSError, rosters.RecipeError):
            docs.append(None)
    return docs


def _team_owners(target: Target, table: bytes | None) -> dict[str, list[Part]]:
    """{team: the roster files that change it, in order}."""
    out: dict[str, list[Part]] = {}
    for part, keys in zip(_rosters(target), rosters.team_keys(table, _roster_docs(target))):
        for team in dict.fromkeys(keys):
            out.setdefault(team, []).append(part)
    return out


def roster_contest(target: Target, part: Part, table: bytes | None = None) -> tuple[list[str], list[str]]:
    """(ids of the mods whose changes this roster file goes over, ids of the mods whose roster files go
    over it), by the teams it changes."""
    before, after = [], []
    for owners in _team_owners(target, table).values():
        at = next((n for n, p in enumerate(owners) if p.source == part.source), None)
        if at is None:
            continue
        before += [p.mod_id for p in owners[:at] if p.mod_id != part.mod_id]
        after += [p.mod_id for p in owners[at + 1:] if p.mod_id != part.mod_id]
    return list(dict.fromkeys(before)), list(dict.fromkeys(after))


def input_hash(target: Target) -> str:
    """Changes whenever a part, their order or any source file's content changes."""
    rows = [[p.mod_id, p.kind, p.detail, packs.file_hash(p.source)] + (["keep normal"] if p.keep_normal else [])
            for p in target.parts]
    if _fonts(target):   # the font code's version
        rows.append(["fonts", _source_hash(FONT_SOURCES)])
    if _tex_built(target):
        # the pack itself (one picture in two packs is two builds) and the builder's own code (a
        # changed encoder builds every pack again)
        rows.append(["texture pack", packs.key(target.rel), tex_build()])
    if _rosters(target):
        # which of the six it is, the engine's code, and the whole files its roster files run on
        rows.append(["roster database", packs.key(target.rel), roster_build()])
        rows += [[rel, p.mod_id, packs.file_hash(p.source)] for rel, p in target.base_parts]
    if _layouts(target):   # the layout code's version: a changed rule builds every layout again
        rows.append(["layout", _source_hash(LAYOUT_SOURCES)])
    if _sounds(target):   # the bank writer's version
        rows.append(["sound", _source_hash(SOUND_SOURCES), _source_hash(SOUND_WORKER)])
    return hashlib.sha256(json.dumps(rows).encode("utf-8")).hexdigest()


def wins(all_targets: dict[str, Target], team_table: bytes | None = None) -> dict[str, dict[str, int]]:
    """{winner id: {loser id: count}} for contested files that were not merged (call build() or
    mark_mergeable first: they decide `merged`); pictures count per texture name; roster files count
    per team two mods both change (the later mod's changes go over the earlier's), once for all six
    roster databases. `team_table` (the original ROSTERS.BIN) tells that "NYY" and "Yankees" are one
    team; without it a team goes by the name as written."""
    out: dict[str, dict[str, int]] = {}
    rosters_counted = False

    def win(winner: str, losers) -> None:
        for loser in set(losers) - {winner}:
            row = out.setdefault(winner, {})
            row[loser] = row.get(loser, 0) + 1

    for target in all_targets.values():
        if _rosters(target):   # whole files among themselves; roster files by team, once
            files = _files(target)
            if len(files) > 1 and not target.merged:
                win(files[-1].mod_id, [p.mod_id for p in files[:-1]])
            if not rosters_counted:
                rosters_counted = True
                for owners in _team_owners(target, team_table).values():
                    win(owners[-1].mod_id, [p.mod_id for p in owners[:-1]])
            continue
        if _fonts(target):   # per game font, counted once (on the table, not the sheet)
            if not _tex_built(target):
                for ids in _font_owners(target).values():
                    win(ids[-1], ids[:-1])
                files = _files(target)
                if files:
                    win(files[-1].mod_id, [p.mod_id for p in files[:-1]])
                continue
            if not _textures(target):
                files = _files(target)
                if files:
                    win(files[-1].mod_id, [p.mod_id for p in files[:-1]])
                continue
        if _sounds(target):   # whole files among themselves; sounds by name
            files = _files(target)
            if files:
                win(files[-1].mod_id, [p.mod_id for p in files[:-1]])
            for ids in _sound_owners(target).values():
                win(ids[-1], ids[:-1])
            continue
        if _layouts(target):   # whole files, then recipes: who undoes whose change (_layout_overrides)
            for winner, losers in _layout_overrides(target).items():
                win(winner, losers)
            continue
        if _textures(target):   # whole files among themselves; pictures by texture name
            files = _files(target)
            if files:
                win(files[-1].mod_id, [p.mod_id for p in files[:-1]])
            for ids in _texture_owners(target).values():
                win(ids[-1], ids[:-1])
            continue
        if target.merged or len(target.parts) < 2:
            continue
        win(target.parts[-1].mod_id, [p.mod_id for p in target.parts[:-1]])
    return out


# ---- texture packs ------------------------------------------------------------------------------
TEX_IDLE = 180             # seconds the worker may go without a line of output before it is stopped
TEX_TIMEOUT = 3600         # seconds the worker may take for one pack in all
TEX_LEFTOVER_AGE = 3600    # seconds after which a cut-short build's files in the cache are swept
TEX_SOURCES = tuple(Path(__file__).parent / name for name in
                    ("texworker.py", "tex/replace.py", "tex/pixels.py", "tex/tx12.py", "tex/png.py",
                     "tex/xxh64.py", "tex/sdf.py", "tex/bc6h.py", "tex/exr.py"))
TEX_CACHE_KEEP = 20        # built packs kept in state/cache/tex
ROSTER_SOURCES = tuple(Path(__file__).parent / name for name in ("rosters.py", "le90.py"))
TEXWORKER = Path(__file__).with_name("texworker.py")
_BELOW_NORMAL = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _code(source: bytes) -> bytes:
    """A source file's code without its comments and docstrings (its syntax tree, no line numbers), so
    an edit to those alone keeps the builder's version; the bytes themselves when it doesn't parse."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return source
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if (body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                node.body = body[1:]
    return ast.dump(tree).encode("utf-8")


@lru_cache(maxsize=None)
def _source_hash(paths: tuple) -> str:
    digest = hashlib.sha256()
    for path in paths:
        try:
            digest.update(_code(Path(path).read_bytes()))
        except OSError:
            digest.update(b"missing " + str(path).encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def tex_build() -> str:
    """The texture builder's version: a hash of the worker's and app/tex's code, comments and
    docstrings left out (read once per run)."""
    return _source_hash(TEX_SOURCES)


def _texture_owners(target: Target) -> dict[str, list[str]]:
    """{texture name: ids of the mods with a picture for it, in library order}."""
    out: dict[str, list[str]] = {}
    for p in _textures(target):
        out.setdefault(p.detail, []).append(p.mod_id)
    return out


def _picks(target: Target) -> dict[str, Part]:
    """{texture name: the picture that goes in}: the last one of each name."""
    return {p.detail: p for p in _textures(target)}


def _normals(target: Target) -> dict[str, str]:
    """{colour texture name: its normal's name} for the pictures whose normal map loses the old logo's
    shine (replace.normal_pairs: a UNIFORM.TEX "-color" picture whose "-normal" no mod brings), except
    pictures whose mod says "keep_normals". Decided from the pack's name and the picks, all in the input
    hash; the rule's code is in replace.py, which tex_build() hashes."""
    picks = _picks(target)
    pairs = replace.normal_pairs(target.rel, list(picks))
    return {colour: normal for colour, normal in pairs.items() if not picks[colour].keep_normal}


def texture_contest(target: Target, mod_id: str) -> tuple[list[str], list[str]]:
    """(ids whose pictures `mod_id` replaces, ids that replace its pictures), by texture name."""
    before, after = [], []
    for ids in _texture_owners(target).values():
        if mod_id not in ids:
            continue
        last = len(ids) - 1 - ids[::-1].index(mod_id)
        before += [i for i in ids[:last] if i != mod_id]
        after += [i for i in ids[last + 1:] if i != mod_id]
    return list(dict.fromkeys(before)), list(dict.fromkeys(after))


def _texture_base(settings, target: Target, record: dict) -> Path:
    """The pack the pictures go into: the last whole file, else the original (the layer's backup
    once recorded, else the game's file)."""
    files = _files(target)
    if files:
        return Path(files[-1].source)
    entry = record.get(packs.key(target.rel))
    if entry is not None:
        return _inside(_layer_folder(settings) / "romfs", entry["path"])
    return _inside(packs.romfs_root(settings), target.rel)


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:]


def _is_exr(part: Part) -> bool:
    return Path(part.source).suffix.lower() == ".exr"


def _exr_item(slot: str, part: Part) -> dict:
    """The worker's job for one EXR: the texture, the picture, the layer it is for (None: the only one)."""
    name, which = replace.slot(slot)
    return {"name": name, "exr": str(part.source), "layer": which}


def _picture_size(part: Part) -> tuple[int, int]:
    return (exr if _is_exr(part) else png).read_size(part.source)


def check_textures(settings, target: Target, names: dict[str, str], base: Path) -> None:
    """LayerError (one sentence naming the mod) for the first picture that cannot go into `base`:
    a PNG whose size can't be read or is too big, a texture name the pack does not have, or one in
    a format (ASTC, unknown) or shape (layered) the manager can't write; for a lighting texture an EXR
    that isn't its size or names no layer it has. Reads only the pictures' headers and the pack's table."""
    parts = _textures(target)
    if not parts:
        return
    sizes = {}
    for p in parts:
        try:
            sizes[p.source] = _picture_size(p)
        except (png.PngError, exr.ExrError) as err:
            raise LayerError(f"{names.get(p.mod_id, p.mod_id)} has a picture {target.rel}/"
                             f"{Path(p.source).name} the manager can't use: {_lower_first(str(err))}") from None
    try:
        table = tx12.read_table(base)
    except tx12.TexError as err:
        who = parts[-1].mod_id
        raise LayerError(f"{names.get(who, who)} can't go on: {err}") from None
    by_name: dict[str, list] = {}
    for entry in table:
        by_name.setdefault(entry.name.lower(), []).append(entry)
    for p in parts:
        who = names.get(p.mod_id, p.mod_id)
        name, layer = replace.slot(p.detail)
        entries = by_name.get(name)
        if not entries:
            raise LayerError(f"{who} replaces {name}, which {target.rel} does not have.")
        for entry in entries:
            why = replace.light_problem(entry, _is_exr(p), layer, sizes[p.source])
            if why:
                raise LayerError(f"{who} replaces {name} in {target.rel}, which {why}.")
            if _is_exr(p):
                continue
            if not tx12.writable(entry.fmt):
                raise LayerError(f"{who} replaces {p.detail} in {target.rel}, which uses a texture "
                                 "format the manager can't change yet.")
            if entry.depth > 1 or entry.layers > 1:
                raise LayerError(f"{who} replaces {p.detail} in {target.rel}, which is a layered "
                                 "texture the manager can't change.")


def check_texture_plan(settings, mods_in_order: list[Mod]) -> None:
    """check_textures for every texture pack the mods change (Play's checks, before any write)."""
    names = {m.id: m.name for m in mods_in_order}
    record = None
    for target in targets(mods_in_order).values():
        if _textures(target):
            if record is None:
                record = _read_layer(settings)
            check_textures(settings, target, names, _texture_base(settings, target, record))


def texture_changes(settings, target: Target, mod_id: str) -> list[dict]:
    """[{"name", "note"}] for each texture `mod_id` puts in `target`, by name; the note says how its
    picture goes in ("same size", "2x larger", "fitted to 512x512"), from the sizes alone; and each
    jersey normal map its colour pictures take the old logo out of ("old logo taken out of the
    shine", replace.normal_pairs)."""
    mine = {p.detail: p for p in _textures(target) if p.mod_id == mod_id}
    try:
        table = tx12.read_table(_texture_base(settings, target, _read_layer(settings)))
    except (tx12.TexError, LayerError):
        table = None   # each picture says so, not "not in this pack"
    by_name = {}
    for entry in table or []:
        by_name.setdefault(entry.name.lower(), entry)
    out = []
    for name in sorted(mine):
        entry = by_name.get(replace.slot(name)[0])
        try:
            w, h = _picture_size(mine[name])
        except (png.PngError, exr.ExrError):
            note = "can't be read"
        else:
            note = ("the pack can't be read" if table is None else
                    replace.describe(entry, w, h) if entry is not None else "not in this pack")
        out.append({"name": name, "note": note})
    # the normal maps whose old logo `mod_id`'s colour pictures (the ones that go in) take out of the
    # shine: listed so the player sees them, nobody's win (the worker leaves a normal the picture
    # changes nothing of as it is)
    picks = _picks(target)
    for colour, normal in _normals(target).items():
        both = [by_name.get(colour), by_name.get(normal)]
        if picks[colour].mod_id == mod_id and all(e is not None and tx12.writable(e.fmt) and e.depth <= 1
                                                  and e.layers <= 1 for e in both):
            out.append({"name": normal, "note": replace.NORMAL_NOTE})
    return sorted(out, key=lambda row: row["name"])


def _tex_cache(settings) -> Path:
    return Path(settings.state) / "cache" / "tex"


def _worker_python(settings) -> str:
    """The setup's Python (numpy), the one recomp/gen.py runs under; the manager's without a setup."""
    if getattr(settings, "setup", None) is None:
        return procs.python_exe()
    from . import builder
    return builder.gen_python(settings)


def _result_line(output: str) -> dict | None:
    """The worker's answer: its last line that is a JSON object with "ok"."""
    for line in reversed(output.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                result = json.loads(line)
            except ValueError:
                return None
            return result if isinstance(result, dict) and "ok" in result else None
    return None


def _progress(line: str) -> tuple[int, int] | None:
    """(done, total) from a worker line "progress <done> <total>", else None."""
    bits = line.split()
    if len(bits) == 3 and bits[0] == "progress" and bits[1].isdigit() and bits[2].isdigit():
        return int(bits[1]), int(bits[2])
    return None


def _quiet_text(seconds: float) -> str:
    return f"{int(seconds // 60)} minutes" if seconds >= 120 else f"{int(seconds)} seconds"


def _run_worker(settings, job: Path, rel: str, count: int, log=None) -> dict:
    """Runs the texture worker on one job; its answer, or LayerError naming the pack. The worker says
    a line as it goes (at least one per picture); it is stopped after TEX_IDLE seconds without one,
    or after TEX_TIMEOUT seconds in all."""
    fail = (f"The textures for {rel} ({_plural(count, 'picture')}) could not be built, so nothing "
            "was changed.")
    # -I: no PYTHONPATH, user site or current folder (BOOT puts app/ first itself); -X utf8 as gen_command
    argv = [_worker_python(settings), "-I", "-X", "utf8", "-c", procs.BOOT, str(TEXWORKER), str(job)]
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                creationflags=_NO_WINDOW | _BELOW_NORMAL)
    except OSError as err:
        raise LayerError(f"{fail} The Python that builds them, {argv[0]}, could not be started "
                         f"({err.strerror or err}).") from None
    lines: queue.Queue = queue.Queue()

    def read() -> None:
        for line in proc.stdout:
            lines.put(line.rstrip("\r\n"))
        lines.put(None)
    threading.Thread(target=read, daemon=True).start()
    output, stopped, ended = [], None, False
    deadline = time.monotonic() + TEX_TIMEOUT
    try:
        while True:
            left = deadline - time.monotonic()
            try:
                line = lines.get(timeout=max(0.0, min(TEX_IDLE, left)))
            except queue.Empty:
                stopped = (f"It took longer than {_quiet_text(TEX_TIMEOUT)} in all, so it was stopped."
                           if left <= TEX_IDLE else
                           f"It said nothing for {_quiet_text(TEX_IDLE)}, so it was stopped.")
                break
            if line is None:
                ended = True
                break
            output.append(line)
            done = _progress(line)
            if done and done[0] and log:
                log(f"{rel}: {done[0]} of {_plural(done[1], 'picture')}")
    finally:   # stopped, or anything else that left the loop before the end: the worker goes too
        if not ended:
            proc.kill()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            pass
        proc.stdout.close()
    if stopped:
        raise LayerError(f"{fail} {stopped}")
    result = _result_line("\n".join(output))
    if result is not None and result.get("ok") is not True:
        error = result.get("error")
        raise LayerError(f"{fail} {error if isinstance(error, str) and error else 'The builder gave no reason.'}")
    if result is None or proc.returncode != 0:
        said = [x.strip() for x in output if x.strip() and not _progress(x)]
        last = f" Its last line: {said[-1]}" if said else ""
        raise LayerError(f"{fail} The texture builder stopped without an answer (exit code "
                         f"{proc.returncode}).{last}")
    return result


def _cached(out: Path, record: Path, base_hash: str | None) -> bool:
    """Whether `out` is a pack built before from these inputs and this base, unchanged since."""
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (isinstance(data, dict) and base_hash is not None and data.get("base") == base_hash
            and packs.file_hash(out, fresh=True) == data.get("sha256"))


def _build_textures(settings, target: Target, base: bytes | Path, log) -> Path:
    """The pack with the target's pictures in: from the cache when built before from the same
    inputs and base, else built by the worker into the cache (never from a pack built before:
    a built pack keeps the data it replaced). Cached as <sha256 of input hash and base hash>.TEX."""
    cache = _tex_cache(settings)
    cache.mkdir(parents=True, exist_ok=True)
    inputs = input_hash(target)
    scratch = cache / f"{inputs}.base"
    if isinstance(base, bytes):
        scratch.write_bytes(base)
        base = scratch
    base_hash = packs.file_hash(Path(base), fresh=True)
    fonts = None
    if _fonts(target):   # the letters' places come from the game's FONTS.NSW: part of what this build is
        table = _font_table_original(settings)
        fonts = fontsheet.job(_font_plan(target, table.read_bytes() if table.is_file() else b""))
        base_hash = f"{base_hash}+{packs.file_hash(table, fresh=True)}"
    key = hashlib.sha256(f"{inputs}:{base_hash}".encode("utf-8")).hexdigest()
    out, record = cache / f"{key}.TEX", cache / f"{key}.json"
    job, building = cache / f"{key}.job.json", cache / f"{key}.building"
    try:
        if _cached(out, record, base_hash):
            os.utime(out)   # the most recently used are kept
            if log:
                log(f"Using the built textures for {target.rel}.")
            return out
        picks = _picks(target)
        if log:
            log(f"Building textures for {target.rel} ({_plural(len(picks), 'picture')}) ..." if picks or fonts is None
                else f"Drawing the imported fonts into {target.rel} ...")
        normals = _normals(target)
        work = {"pack": str(base), "out": str(building),
                "replace": [_exr_item(n, p) if _is_exr(p) else
                            {"name": n, "png": str(p.source), **({"normal": normals[n]} if n in normals else {})}
                            for n, p in picks.items()]}
        if fonts is not None:
            work["fonts"] = fonts
        job.write_text(json.dumps(work), encoding="utf-8")
        _run_worker(settings, job, target.rel, len(picks), log)
        digest = packs.file_hash(building, fresh=True)
        if digest is None:
            raise LayerError(f"The textures for {target.rel} could not be built, so nothing was changed. "
                             "The texture builder wrote no pack.")
        record.unlink(missing_ok=True)
        os.replace(building, out)
        from . import config
        config.write_json_atomic(record, {"base": base_hash, "sha256": digest})
        return out
    finally:
        for leftover in (job, building, building.with_name(building.name + ".part"), scratch):
            leftover.unlink(missing_ok=True)


def prune_texture_cache(settings, keep: int = TEX_CACHE_KEEP) -> None:
    """Keep the `keep` most recently used built packs (and their records); delete the rest."""
    cache = _tex_cache(settings)
    if not cache.is_dir():
        return
    built = sorted(cache.glob("*.TEX"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in built[keep:]:
        path.with_suffix(".json").unlink(missing_ok=True)
        path.unlink(missing_ok=True)
    old = time.time() - TEX_LEFTOVER_AGE   # what a build cut short (the manager closed) left behind
    for pattern in ("*.part", "*.building", "*.job.json", "*.base"):
        for path in cache.glob(pattern):
            if path.stat().st_mtime < old:
                path.unlink(missing_ok=True)


# ---- screen layouts (layouts/*.json recipes) ------------------------------------------------------------------
LAYOUT_SOURCES = tuple(Path(__file__).parent / "layouts" / name for name in ("assh.py", "recipe.py", "edits.py",
                                                                             "compile.py", "design.py", "lang.py"))


def layout_parts(mod: Mod) -> list[tuple[str, Part]]:
    """One part per recipe entry in the mod's layouts folder, on the layout file it names (files in name
    order, entries in file order); detail is the entry as JSON. LayerError when a file can't be read or
    has an entry the manager can't carry out (mods.blocked_reason keeps such a mod off)."""
    if mod.layouts is None:
        return []
    out = []
    for path in layout_recipe.files(mod.layouts):
        try:
            entries = layout_recipe.read(path)
        except layout_recipe.RecipeError as err:
            raise LayerError(f"{mod.name}: {err}") from None
        for entry in entries:
            why = layout_recipe.problem(entry)
            if why:
                raise LayerError(f"{mod.name}: {why}")
            if layout_recipe.kind(entry) == "fonts":   # imported fonts: font_parts, not a layout recipe
                continue
            out.append((layout_recipe.target(entry),
                        Part(mod.id, "layout", path, json.dumps(entry, sort_keys=True))))
            if layout_recipe.kind(entry) == "design":   # a design's words go into the .LANG_EN beside the layout
                out.append((layout_recipe.lang_rel(layout_recipe.target(entry)),
                            Part(mod.id, "layout", path, json.dumps(entry, sort_keys=True))))
    return out


CONTRIBUTORS.append(layout_parts)


def _layouts(target: Target) -> list[Part]:
    return [p for p in target.parts if p.kind == "layout"]


def _words_for(target: Target, settings):
    """The game's words when a design builds this file (cached per game: read once)."""
    if settings is None or not any(layout_recipe.kind(json.loads(p.detail)) == "design" for p in _layouts(target)):
        return None
    return _game_words(settings)


def _game_words(settings):
    """The game's own query words (a design's queries are checked against them at Play), or None when the game's
    code can't be read (designs then go in as they were checked when saved)."""
    from .layouts import query
    try:
        words = query.Words.from_module(Path(settings.game) / "game" / "exefs" / "main",
                                        Path(settings.state) / "cache")
    except (OSError, ValueError):
        return None
    return words if len(words.table) > 64 else None


def _build_layout(target: Target, original: bytes | Path, names: dict[str, str] | None = None,
                  notes: list | None = None, skipped: list | None = None, words=None) -> bytes:
    """The layout with every recipe carried out: from the last whole file, else the original; LayerError
    (one sentence naming the mod) when one doesn't fit. notes gets a sentence for each entry whose pieces or
    colours matched nothing (the rest of that entry skipped), skipped those entries' numbers in _layouts order."""
    names = names or {}
    files = _files(target)
    first = _read(original)
    if target.rel.upper().endswith(".LANG_EN"):   # a design's words (layout_recipe.lang_build)
        try:
            return layout_recipe.lang_build(_read(files[-1].source) if files else first,
                                            [(json.loads(p.detail), names.get(p.mod_id, p.mod_id))
                                             for p in _layouts(target)], target.rel, words)
        except layout_recipe.RecipeError as err:
            raise LayerError(str(err)) from None
    try:
        build = layout_recipe.Build(_read(files[-1].source) if files else first, first, target.rel)
        build.words = words
        for part in _layouts(target):
            build.apply(json.loads(part.detail), names.get(part.mod_id, part.mod_id))
    except layout_recipe.RecipeError as err:
        raise LayerError(str(err)) from None
    if notes is not None:
        notes.extend(build.notes)
    if skipped is not None:
        skipped.extend(build.skipped)
    return build.bytes()


def _layout_steps(target: Target) -> list[tuple[str, str, str | None]]:
    """What builds a layout, in the order it is done: (mod id, "file" | "style" | "move", asset name lower-case
    or None) for each whole file, then each recipe entry (a style that also moves is both)."""
    steps = [(p.mod_id, "file", None) for p in _files(target)]
    for p in _layouts(target):
        entry = json.loads(p.detail)
        if entry.get("runs"):
            steps.append((p.mod_id, "style", None))
        if "asset" in entry and any(k in entry for k in ("x", "y", "scale")):
            steps.append((p.mod_id, "move", str(entry["asset"]).lower()))
        if layout_recipe.kind(entry) == "design":   # a design replaces its overlay: a later one on it wins
            d = entry["design"]
            steps.append((p.mod_id, "move", f"design:{str(d.get('replaces') or 'scorebar').lower()}"))
    return steps


def _layout_overrides(target: Target) -> dict[str, set[str]]:
    """{mod id: ids of the mods whose changes to this layout its own undo}: a whole file undoes the whole
    files before it, a style undoes everything before it, a move undoes earlier moves of the same asset."""
    steps = _layout_steps(target)
    out: dict[str, set[str]] = {}
    for i, (who, how, asset) in enumerate(steps):
        for other, was, its in steps[:i]:
            if other != who and (how == "style" or (how == "file" and was == "file")
                                 or (how == "move" and was == "move" and its == asset)):
                out.setdefault(who, set()).add(other)
    return out


def layout_contest(target: Target, mod_id: str) -> tuple[list[str], list[str]]:
    """(ids whose changes `mod_id`'s undo, ids that undo `mod_id`'s), in library order."""
    overrides = _layout_overrides(target)
    order = _from(target)
    before = overrides.get(mod_id, set())
    after = {who for who, losers in overrides.items() if mod_id in losers}
    return [i for i in order if i in before], [i for i in order if i in after]


def _layout_original(settings, target: Target, record: dict) -> Path:
    """The game's own layout: the layer's backup once recorded, else the game's file."""
    entry = record.get(packs.key(target.rel))
    if entry is not None:
        return _inside(_layer_folder(settings) / "romfs", entry["path"])
    return _inside(packs.romfs_root(settings), target.rel)


def check_layout_plan(settings, mods_in_order: list[Mod]) -> None:
    """Every layout recipe the mods have carried out in memory (Play's checks, before any write): LayerError
    naming the mod for a style made for another version or an overlay the layout doesn't have. A layout the
    game doesn't have is left to missing_files."""
    names = {m.id: m.name for m in mods_in_order}
    record = None
    words = None
    for target in targets(mods_in_order, _index_spellings(settings)).values():
        if not _layouts(target):
            continue
        if record is None:
            record = _read_layer(settings)
        original = _layout_original(settings, target, record)
        if original.is_file():
            if words is None and any(layout_recipe.kind(json.loads(p.detail)) == "design" for p in _layouts(target)):
                words = _game_words(settings) or False
            _build_layout(target, original, names, words=words or None)


def _number_text(value) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value)


def layout_changes(settings, target: Target, mod_id: str) -> list[dict]:
    """[{"name", "note"}] for each change `mod_id` makes to `target`, in order: its whole file, each style
    ("starts from the game's own layout", or "made for another version of the game") and each move or scale."""
    out = []
    if any(p.mod_id == mod_id for p in _files(target)):
        out.append({"name": "the whole file", "note": "this mod's own copy"})
    sha = None
    skipped: list = []
    if any(p.mod_id == mod_id and any(k in json.loads(p.detail) for k in layout_recipe.RESTYLES)
           for p in _layouts(target)):
        try:   # which restyles match nothing in this layout (their rest is skipped at Play)
            _build_layout(target, _layout_original(settings, target, _read_layer(settings)), None, None, skipped)
        except (OSError, LayerError):
            pass
    for number, part in enumerate(_layouts(target)):
        if part.mod_id != mod_id:
            continue
        entry = json.loads(part.detail)
        for what in layout_recipe.describe(entry):
            if what == "style":
                if sha is None:
                    try:
                        sha = layout_recipe.sha1(_layout_original(settings, target, _read_layer(settings))
                                                 .read_bytes())
                    except (OSError, LayerError):
                        sha = ""
                note = ("starts from the game's own layout" if sha == entry["of"].lower()
                        else "made for another version of the game")
            elif what.startswith("moved "):
                where = [_number_text(entry[k]) if k in entry else "as it is" for k in ("x", "y")]
                note = f"to {where[0]}, {where[1]}"
            elif what.startswith("design"):
                note = ("its words" if target.rel.upper().endswith(".LANG_EN")
                        else f"in place of {entry['design'].get('replaces') or 'the scorebug'}")
            elif what.startswith("scaled "):
                note = f"to {_number_text(entry['scale'])} times its size"
            elif number in skipped:
                note = "matches nothing in this layout, so the rest of this change is skipped"
            else:
                note = "every matching piece"
            out.append({"name": what, "note": note})
    return out


# ---- sounds in sound banks (sounds/<bank>/<name>.wav) ------------------------------------------------------------
SOUND_SOURCES = tuple(Path(__file__).parent / "audio" / name for name in ("bnk.py", "wav.py"))
SOUND_WORKER = (Path(__file__).with_name("soundworker.py"),)


def sound_name(file_name: str) -> str:
    """The sound a WAV replaces: by the bank's own name rule (bnk.plain_name: lower-case, ".wav" left out, then the
    spaces round it); "#12" stays an index."""
    return bnk.plain_name(file_name)


def sound_parts(mod: Mod) -> list[tuple[str, Part]]:
    """One part per WAV under the mod's sounds folder, on the bank whose folder it is in (the path up to and including
    the *.BNK folder, upper-case). LayerError for a WAV in no *.BNK folder."""
    if mod.sounds is None:
        return []
    root = Path(mod.sounds)
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            if not name.lower().endswith(".wav"):
                continue
            path = Path(dirpath) / name
            folders = path.relative_to(root).parts[:-1]
            ends = [i for i, f in enumerate(folders) if f.upper().endswith(".BNK")]
            if not ends:
                raise LayerError(f"{mod.name} has a sound {path.relative_to(root).as_posix()} that is not inside "
                                 "a sound bank folder.")
            bank = "/".join(folders[:ends[-1] + 1]).upper()
            out.append((bank, Part(mod.id, "sound", path, sound_name(name))))
    return out


CONTRIBUTORS.append(sound_parts)


def _sounds(target: Target) -> list[Part]:
    return [p for p in target.parts if p.kind == "sound"]


def _sound_owners(target: Target) -> dict:
    """{waveform: ids of the mods with a WAV for it, in library order}. A waveform is its offset in the base bank once
    resolve_sounds (or a build) has looked the parts' names up, so "#12" and the name of waveform 12 are one contest;
    before that, the part's own name."""
    out: dict = {}
    for p in _sounds(target):
        for key in target.sound_offsets.get(p.detail, (p.detail,)):
            ids = out.setdefault(key, [])
            if not ids or ids[-1] != p.mod_id:
                ids.append(p.mod_id)
    return out


_bank_indexes: dict = {}     # (path, mtime, size) -> {plain name or "#n": (offsets,)}; a few kept


def _bank_index(path: Path) -> dict:
    """The offsets each sound name ("#n" too) means in the bank at `path` (read once per file version)."""
    st = Path(path).stat()
    stamp = (str(path), st.st_mtime_ns, st.st_size)
    held = _bank_indexes.get(stamp)
    if held is None:
        bank = bnk.read(Path(path).read_bytes())
        held = {}
        for w in bank.waves:
            held.setdefault(bnk.plain_name(w.name), []).append(w.offset)
            held[f"#{w.index}"] = [w.offset]
        held = {k: tuple(v) for k, v in held.items()}
        while len(_bank_indexes) >= 4:
            _bank_indexes.pop(next(iter(_bank_indexes)))
        _bank_indexes[stamp] = held
    return held


def _bank_base(settings, target: Target, record: dict | None = None) -> Path:
    """The bank the sounds go into: the last whole file, else the game's own (the layer's backup once recorded)."""
    files = _files(target)
    if files:
        return Path(files[-1].source)
    return _layout_original(settings, target, record if record is not None else _read_layer(settings))


def resolve_sounds(settings, plan: dict) -> None:
    """Looks every sound part's name up in its bank (target.sound_offsets), so wins and SHOW CHANGES count by
    waveform. A bank that can't be read is left by name."""
    record = None
    for target in plan.values():
        if not _sounds(target):
            continue
        if record is None:
            record = _read_layer(settings)
        try:
            index = _bank_index(_bank_base(settings, target, record))
        except (OSError, bnk.BnkError, LayerError):
            continue
        target.sound_offsets = {p.detail: index[p.detail] for p in _sounds(target) if p.detail in index}


def _base_label(target: Target, names: dict) -> str:
    """How a message names the bank the sounds go into: a whole-file mod's copy, or the game's bank."""
    files = _files(target)
    if files:
        who = files[-1].mod_id
        return f"{names.get(who, who)}'s copy of {target.rel}"
    return f"the sound bank {target.rel}"


SOUND_CONVERTED = "bank"     # state/cache/sounds/bank: WAVs the sound worker made fit a bank


def _sound_header(part: Part, who: str) -> wav.WavInfo:
    """The part's WAV header; LayerError naming the mod when it can't be read or is longer than a bank takes (said
    from the header alone, before any sound is read)."""
    name = Path(part.source).name
    try:
        info = wav.read_header(part.source)
    except wav.WavError as err:
        raise LayerError(f"{who}: {name}: {err}") from None
    if info.frames > info.rate * bnk.MAX_SECONDS:
        raise LayerError(f"{who}: the sound {name} is longer than {bnk.MAX_SECONDS} seconds; a sound in a bank must "
                         "be shorter.")
    return info


def _frames_at_rate(info: wav.WavInfo) -> int:
    """How many frames the WAV has at the bank's rate (as the sound worker resamples it)."""
    return info.frames if info.rate == bnk.RATE else max(1, round(info.frames * bnk.RATE / info.rate))


def _sound_pcm(settings, part: Part, info: wav.WavInfo, channels: int, who: str) -> bytes:
    """The part's sound as 16-bit PCM at the bank's rate with `channels` channels: read as it is when it already is,
    else made so by the sound worker (cached in state/cache/sounds/bank by the WAV's content and the channels)."""
    if info.kind == "int" and info.bits == 16 and info.rate == bnk.RATE and info.channels == channels:
        with open(part.source, "rb") as f:
            f.seek(info.data_offset)
            return f.read(info.frames * channels * 2)
    if settings is None:
        raise ValueError("converting a sound for a bank needs the settings")
    from . import sounds   # the sound worker's runner (sounds imports layer, so not at the top)
    out = _converted_path(settings, part, channels)
    if not out.is_file():
        out.parent.mkdir(parents=True, exist_ok=True)
        part_out = out.with_name(out.name[:-4] + ".part.wav")
        try:
            sounds._run_worker(settings, {"job": "bankpcm", "wav": str(part.source), "channels": channels,
                                          "out": str(part_out)})
            os.replace(part_out, out)
        except sounds.SoundError as err:
            part_out.unlink(missing_ok=True)
            raise LayerError(f"{who}: {Path(part.source).name}: {err}") from None
    made = wav.read_header(out)
    with open(out, "rb") as f:
        f.seek(made.data_offset)
        return f.read(made.frames * channels * 2)


def _converted_path(settings, part: Part, channels: int) -> Path:
    """Where the sound worker's copy of a part's WAV is kept: named by the WAV's content, the channels and the
    worker's code."""
    key = hashlib.sha1(f"{packs.file_hash(part.source)}|{channels}|{_source_hash(SOUND_WORKER)}".encode()).hexdigest()
    return Path(settings.state) / "cache" / "sounds" / SOUND_CONVERTED / f"{key[:24]}.wav"


def prune_sound_cache(settings, plan: dict) -> None:
    """Takes every converted WAV out of the cache that no sound part of `plan` uses now."""
    folder = Path(settings.state) / "cache" / "sounds" / SOUND_CONVERTED
    if not folder.is_dir():
        return
    keep = set()
    record = None
    for target in plan.values():
        if not _sounds(target):
            continue
        if record is None:
            record = _read_layer(settings)
        try:
            channels = _bank_channels(_bank_base(settings, target, record))
        except (OSError, bnk.BnkError, LayerError):
            return   # a bank that can't be read: keep everything rather than guess
        for p in _sounds(target):
            for ch in channels.get(p.detail, ()):
                keep.add(_converted_path(settings, p, ch).name)
    for f in folder.glob("*.wav"):
        if f.name not in keep:
            f.unlink(missing_ok=True)


_bank_channel_maps: dict = {}


def _bank_channels(path: Path) -> dict:
    """{plain name or "#n": the channel counts of the waveforms it means} of the bank at `path` (read once a version)."""
    st = Path(path).stat()
    stamp = (str(path), st.st_mtime_ns, st.st_size)
    held = _bank_channel_maps.get(stamp)
    if held is None:
        bank = bnk.read(Path(path).read_bytes())
        held = {}
        for w in bank.waves:
            held.setdefault(bnk.plain_name(w.name), set()).add(w.channels)
            held[f"#{w.index}"] = {w.channels}
        while len(_bank_channel_maps) >= 4:
            _bank_channel_maps.pop(next(iter(_bank_channel_maps)))
        _bank_channel_maps[stamp] = held
    return held


def _sound_plan(settings, target: Target, base: bytes, names: dict) -> list:
    """[(part, waveforms it means, its header, who)] after every check that needs no sound read (names, loops, the
    format, the 60-second and bank-size limits); LayerError naming the mod (or the whole-file mod's copy)."""
    label = _base_label(target, names)
    try:
        bank = bnk.read(base)
    except bnk.BnkError as err:
        raise LayerError(f"{label}: {err}") from None
    plan, sizes = [], []
    target.sound_offsets = {}
    for part in _sounds(target):
        who = names.get(part.mod_id, part.mod_id)
        info = _sound_header(part, who)
        found = bank.find(part.detail)
        if not found:
            raise LayerError(f"{who}: {label} has no sound called {part.detail}.")
        if len({w.channels for w in found}) > 1:
            raise LayerError(f"{who}: the sounds called {part.detail} in {label} differ in channels; replace them "
                             "one at a time by number.")
        frames = _frames_at_rate(info)
        try:
            for w in found:
                bnk.check_new(w, w.channels, bnk.RATE, frames)
        except bnk.BnkError as err:
            raise LayerError(f"{who}: {err}") from None
        target.sound_offsets[part.detail] = tuple(w.offset for w in found)
        plan.append((part, found, info, who))
        sizes.append((part.detail, frames * 2 * found[0].channels))
    try:
        total = bnk.planned_size(base, sizes)
    except bnk.BnkError as err:
        raise LayerError(f"{_base_label(target, names)}: {err}") from None
    if total > bnk.size_limit(len(base)):
        raise LayerError(_too_big(target, names, len(base), total))
    return plan


def _and(words: list) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _too_big(target: Target, names: dict, base: int, total: int) -> str:
    """The cap's refusal: every mod that adds sound to the bank, how much room is left and how much they add, in
    seconds of mono sound at the bank's rate."""
    per_second = bnk.RATE * 2
    who = list(dict.fromkeys(names.get(p.mod_id, p.mod_id) for p in _sounds(target)))
    room = max(0, bnk.MAX_BANK - base) / per_second
    added = (total - base) / per_second
    return (f"{_base_label(target, names)[0].upper()}{_base_label(target, names)[1:]} can hold about {room:.1f} more "
            f"seconds of sound; {_and(who)} add{'s' if len(who) == 1 else ''} {added:.1f} seconds.")


def _build_bank(target: Target, original: bytes | Path, settings=None, names: dict[str, str] | None = None) -> bytes:
    """The bank with every sound part put in (on the last whole file, else the original), in library order so a later
    mod's sound goes in over an earlier one's; LayerError (one sentence naming the mod) when one can't. Everything
    that can be checked is checked before any sound is read or converted."""
    names = names or {}
    files = _files(target)
    base = _read(files[-1].source) if files else _read(original)
    plan = _sound_plan(settings, target, base, names)
    changes = [(part.detail, _sound_pcm(settings, part, info, found[0].channels, who))
               for part, found, info, who in plan]
    try:
        return bnk.replace(base, changes)
    except bnk.BnkError as err:
        raise LayerError(f"{_base_label(target, names)}: {err}") from None


def sound_contest(target: Target, mod_id: str) -> tuple[list[str], list[str]]:
    """(ids whose sounds `mod_id` replaces, ids that replace its sounds), by waveform."""
    before, after = [], []
    for ids in _sound_owners(target).values():
        if mod_id not in ids:
            continue
        last = len(ids) - 1 - ids[::-1].index(mod_id)
        before += [i for i in ids[:last] if i != mod_id]
        after += [i for i in ids[last + 1:] if i != mod_id]
    return list(dict.fromkeys(before)), list(dict.fromkeys(after))


def sound_changes(settings, target: Target, mod_id: str) -> list[dict]:
    """[{"name", "note"}] for each sound `mod_id` puts in `target` (and its whole file, if it has one: the other
    mods' sounds go on top of it, whatever the order)."""
    out = []
    if any(p.mod_id == mod_id for p in _files(target)):
        others = list(dict.fromkeys(p.mod_id for p in _sounds(target) if p.mod_id != mod_id))
        note = "this mod's own copy" + (f"; the sounds of {', '.join(others)} go on top" if others else "")
        out.append({"name": "the whole file", "note": note})
    owners = _sound_owners(target)
    for detail in sorted({p.detail for p in _sounds(target) if p.mod_id == mod_id}):
        keys = target.sound_offsets.get(detail, (detail,))
        wins_all = all(owners.get(k, [mod_id])[-1] == mod_id for k in keys)
        out.append({"name": detail, "note": "this mod's sound" if wins_all else "replaced by a later mod"})
    return out


def check_sound_plan(settings, mods_in_order: list[Mod]) -> None:
    """Every bank the mods' sounds go into, checked without building it (Play's checks, before any write): LayerError
    naming the mod for a WAV that can't be read or is too long, a sound name the bank doesn't have, a sound the
    manager can't replace, or a bank that would pass bnk.MAX_BANK. A bank the game doesn't have is left to
    missing_files."""
    names = {m.id: m.name for m in mods_in_order}
    record = None
    for target in targets(mods_in_order, _index_spellings(settings)).values():
        if not _sounds(target):
            continue
        if record is None:
            record = _read_layer(settings)
        base = _bank_base(settings, target, record)
        if base.is_file():
            _sound_plan(settings, target, base.read_bytes(), names)


# ---- imported fonts (FONTS.NSW + FONTS.TEX) ---------------------------------------------------------------------
FONT_SOURCES = tuple(Path(__file__).parent / "layouts" / name for name in ("fontfile.py", "fontsheet.py"))


def font_parts(mod: Mod) -> list[tuple[str, Part]]:
    """Two parts (on FONTS.NSW and FONTS.TEX) for each font the mod's layouts recipes import (layout_recipe.
    font_names), in file and entry order; detail {"font", "name"}, source the font file. LayerError when a recipe
    can't be read or a font file isn't there (mods.blocked_reason keeps such a mod off)."""
    if mod.layouts is None:
        return []
    out = []
    for path in layout_recipe.files(mod.layouts):
        try:
            entries = layout_recipe.read(path)
        except layout_recipe.RecipeError as err:
            raise LayerError(f"{mod.name}: {err}") from None
        for entry in entries:
            for number, name in layout_recipe.font_names(entry).items():
                source = layout_recipe.find_font(mod.layouts, name)
                if source is None:
                    raise LayerError(f"{mod.name}: {layout_recipe.missing_font(name)}")
                detail = json.dumps({"font": number, "name": name}, sort_keys=True)
                out += [(fontsheet.FONTS_NSW, Part(mod.id, "font", source, detail)),
                        (fontsheet.FONTS_TEX, Part(mod.id, "font", source, detail))]
    return out


CONTRIBUTORS.append(font_parts)


def _fonts(target: Target) -> list[Part]:
    return [p for p in target.parts if p.kind == "font"]


def _tex_built(target: Target) -> bool:
    """Whether the texture worker builds this file: pictures, or imported letters for a pack."""
    return bool(_textures(target)) or (bool(_fonts(target)) and target.rel.upper().endswith(".TEX"))


def _font_owners(target: Target) -> dict[int, list[str]]:
    """{game font: ids of the mods importing a font for it, in library order}."""
    out: dict[int, list[str]] = {}
    for p in _fonts(target):
        out.setdefault(json.loads(p.detail)["font"], []).append(p.mod_id)
    return out


def _font_picks(target: Target) -> dict[int, Part]:
    """{game font: the part that goes in}: the last one for each."""
    return {json.loads(p.detail)["font"]: p for p in _fonts(target)}


def _check_free_rows(target: Target, names: dict[str, str]) -> None:
    """LayerError when the last whole-file FONTS.NSW of a mod already points a font we don't replace at the sheet's
    free rows (its own letters there, which ours would draw over)."""
    files = _files(target)
    if not files or target.rel.upper().endswith(".TEX"):   # the table says where letters are, not the sheet
        return
    who = names.get(files[-1].mod_id, files[-1].mod_id)
    try:
        sheet = fontsheet.read(_read(files[-1].source))
    except (fontsheet.SheetError, OSError):
        raise LayerError(f"{who} replaces the game's font file with one the manager can't read, so imported fonts "
                         "can't go in beside it.") from None
    ours = set(_font_picks(target))
    english = set(fontsheet.replaceable(sheet))
    for f in sheet.fonts:
        if f.number in english and f.number not in ours and any(
                g.w and g.h and g.y + g.h > fontsheet.FREE_TOP for g in f.glyphs):
            raise LayerError(f"{who} already draws its own letters into the game's font sheet, so imported fonts "
                             "can't go in beside it.")


def _font_plan(target: Target, table: bytes, names: dict[str, str] | None = None) -> fontsheet.Plan:
    """Where the winning fonts' letters go, from the game's own FONTS.NSW; LayerError naming the mod."""
    names = names or {}
    _check_free_rows(target, names)
    imports = []
    for number, part in sorted(_font_picks(target).items()):
        who = names.get(part.mod_id, part.mod_id)
        name = json.loads(part.detail)["name"]
        try:
            font = fontfile.read(Path(part.source).read_bytes())
        except OSError:
            raise LayerError(f"{who}: the font file {Path(part.source).name} can't be opened.") from None
        except fontfile.FontError as err:
            raise LayerError(f"{who}: the font {name} can't be used. {err}") from None
        imports.append((number, font, name))
    try:
        return fontsheet.plan(table, imports)
    except (fontsheet.SheetError, fontfile.FontError) as err:
        who = ", ".join(dict.fromkeys(names.get(p.mod_id, p.mod_id) for p in _font_picks(target).values()))
        raise LayerError(f"{who}: {err}") from None


def _build_font_table(target: Target, original: bytes | Path, names: dict[str, str] | None = None) -> bytes:
    """FONTS.NSW with the winning fonts' letters in its table, on top of the last whole file (or the original)."""
    files = _files(target)
    plan = _font_plan(target, _read(original), names)   # refuses a whole file with letters of its own in the free rows
    try:
        return fontsheet.write(_read(files[-1].source) if files else _read(original), plan)
    except fontsheet.SheetError as err:
        raise LayerError(str(err)) from None


def _font_table_original(settings) -> Path:
    return _layout_original(settings, Target(fontsheet.FONTS_NSW), _read_layer(settings))


def check_font_plan(settings, mods_in_order: list[Mod]) -> None:
    """Every imported font read and placed in memory (Play's checks, before any write): LayerError naming the mod
    for a font that can't be read or fonts that don't fit."""
    names = {m.id: m.name for m in mods_in_order}
    for target in targets(mods_in_order, _index_spellings(settings)).values():
        if _fonts(target) and not _tex_built(target):
            original = _font_table_original(settings)
            if original.is_file():
                _font_plan(target, original.read_bytes(), names)


def font_contest(target: Target, mod_id: str) -> tuple[list[str], list[str]]:
    """(ids whose fonts `mod_id`'s replace, ids that replace its fonts), by game font."""
    before, after = [], []
    for ids in _font_owners(target).values():
        if mod_id not in ids:
            continue
        last = len(ids) - 1 - ids[::-1].index(mod_id)
        before += [i for i in ids[:last] if i != mod_id]
        after += [i for i in ids[last + 1:] if i != mod_id]
    return list(dict.fromkeys(before)), list(dict.fromkeys(after))


def font_changes(settings, target: Target, mod_id: str) -> list[dict]:
    """[{"name": "game font N", "note": the font's name (", replaced by a later mod" when another wins)}]."""
    picks = _font_picks(target)
    out = {}
    for p in _fonts(target):
        if p.mod_id != mod_id:
            continue
        number, name = json.loads(p.detail)["font"], json.loads(p.detail)["name"]
        out[number] = name if picks[number] is p else f"{name}, replaced by a later mod"
    return [{"name": f"game font {n}", "note": note} for n, note in sorted(out.items())]


# ---- syncing the layer into the game ----------------------------------------------------------
LAYER_DIR = "_layer"   # <game>/mod-backups/_layer/: romfs/<rel> originals and layer.json
LAYER_RECORD = "layer.json"


class LayerError(Exception):
    """A plain-language reason nothing was changed."""


def _layer_folder(settings) -> Path:
    return packs.backup_folder(settings, LAYER_DIR)


def _inside(root: Path, rel: str) -> Path:
    try:
        return packs._inside(root, rel)
    except packs.PackError as err:
        raise LayerError(str(err)) from None


def _read_layer(settings) -> dict[str, dict]:
    """The recorded files, {key: entry}; {} without a record."""
    path = _layer_folder(settings) / LAYER_RECORD
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as err:
        raise LayerError(f"Cannot read the backup record {path} ({err}). Nothing was changed.") from None
    files = data.get("files") if isinstance(data, dict) else None
    ok = isinstance(files, dict) and all(
        isinstance(e, dict) and packs._safe_rel(e.get("path")) and isinstance(e.get("original"), str)
        and isinstance(e.get("built"), str) and isinstance(e.get("from", []), list)
        for e in files.values())
    if not ok:
        raise LayerError(f"The backup record {path} is damaged, so the manager will not use it. "
                         "Nothing was changed.")
    return files


def _write_layer(settings, files: dict[str, dict]) -> None:
    from . import config
    config.write_json_atomic(_layer_folder(settings) / LAYER_RECORD, {"files": files})


def _index_spellings(settings) -> dict[str, str]:
    """key -> the game index's spelling of each file."""
    try:
        text = packs.index_path(settings).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return {}
    out = {}
    for line in text.split("\n"):
        parts = line.rstrip("\r").split("\t")
        if len(parts) == 3:
            out[packs.key(parts[2])] = parts[2]
    return out


def _foreign_text(rel: str) -> str:
    return (f"{rel} in the game was changed by something else since the manager last wrote it, so "
            "nothing was changed. If you switched a mod off just before this, switch it on again and press "
            "Play. Otherwise put the game's original file back, then try again.")


def _check_backup(settings, entry: dict) -> Path:
    path = _inside(_layer_folder(settings) / "romfs", entry["path"])
    if packs.file_hash(path, fresh=True) != entry["original"]:
        raise LayerError(f"The backup of {entry['path']} in {_layer_folder(settings)} is missing or "
                         "damaged, so the manager could not be sure of putting the original back. "
                         "Nothing in the game was changed.")
    return path


def _ours(entry: dict) -> set:
    """Hashes a game file may have without anyone else having touched it."""
    return {entry["original"], entry["built"], entry.get("pending")}


# Fastball's Diamond Dynasty server writes one block of items into the game's item list at each start of the game, before
# the line of its last </items>, and takes its old one out first (tools/packages/dd_cosmetics.py install_catalog). Of the
# files in romfs it changes only this one (and the list's size in the index, which sync_index sets too).
SERVER_FILE = packs.key("FRONTEND/RTTS/INVENTORYDATA.XML")
_SERVER_BLOCK = re.compile(rb"^[ \t]*<!-- diamond-dynasty-equipment start -->\r?\n(?:[ \t]*<item [^\r\n]*/>\r?\n)*"
                           rb"[ \t]*<!-- diamond-dynasty-equipment end -->\r?\n", re.M)
_without_block: dict[str, str | None] = {}   # hash of such a file -> its hash without the one block, None: it has none


def _known_hash(path: Path, rel: str, ours: set, fresh: bool = False) -> str | None:
    """packs.file_hash() of a game file, but when it is one of `ours` with the server's block added, that one's. So the
    server's change counts as none: the block may stay, and the server puts it back in at each start. Any other
    difference shows."""
    now = packs.file_hash(path, fresh)
    if now is None or now in ours or packs.key(rel) != SERVER_FILE:
        return now
    rest = _without_block.get(now, "")
    if rest == "":
        data = path.read_bytes()
        if packs.sha256_bytes(data) != now:   # written meanwhile
            return now
        data, blocks = _SERVER_BLOCK.subn(b"", data)
        rest = packs.sha256_bytes(data) if blocks == 1 else None
        if len(_without_block) > 20:
            _without_block.clear()
        _without_block[now] = rest
    return rest if rest is not None and rest in ours else now   # `ours` may hold a None (no "pending")


def _game_hash(settings, entry: dict, fresh: bool = False) -> str | None:
    """The hash of a recorded file in the game (_known_hash)."""
    return _known_hash(_inside(packs.romfs_root(settings), entry["path"]), entry["path"], _ours(entry), fresh)


def _to_restore(entry: dict, now: str | None) -> bool:
    """Whether the game's file (hash `now`, None when missing) must change to be the original again."""
    if entry["original"] == ABSENT:
        return now is not None
    return now != entry["original"]


def check_recorded(settings) -> None:
    """LayerError when sync() would refuse because of a file it wrote before: something else changed it since, or the
    backup it needs is damaged. It only reads."""
    for entry in _read_layer(settings).values():
        now = _game_hash(settings, entry)
        if now is not None and now not in _ours(entry):
            raise LayerError(_foreign_text(entry["path"]))
        if entry["original"] != ABSENT and _to_restore(entry, now):
            _check_backup(settings, entry)


def _put_back(entry: dict, backup: Path, game: Path) -> None:
    """The original back in the game: the backup copied in, or a file the game did not have deleted."""
    if entry["original"] == ABSENT:
        game.unlink(missing_ok=True)
    else:
        packs._put(backup, game)


def own_pending(settings) -> bool:
    """Whether the next Play changes a file the manager owns (cached hashes, nothing built)."""
    romfs = packs.romfs_root(settings)
    wanted = own_parts(settings)
    for rel, part in wanted:
        if packs.file_hash(_inside(romfs, rel)) != packs.file_hash(part.source):
            return True
    keys = {packs.key(rel) for rel, _ in wanted}
    return any(OWN in e.get("from", []) and packs.key(e["path"]) not in keys
               for e in _read_layer(settings).values())


def _built_hash(built: bytes | Path) -> str:
    return packs.sha256_bytes(built) if isinstance(built, bytes) else packs.file_hash(built, fresh=True)


def _from(target: Target) -> list[str]:
    return list(dict.fromkeys(p.mod_id for p in target.parts))


def _remove_layer(folder: Path) -> None:
    """Delete the layer's backup folder. The record goes first: a delete cut short leaves no
    record pointing at backups that are already gone."""
    (folder / LAYER_RECORD).unlink(missing_ok=True)
    shutil.rmtree(folder, ignore_errors=True)


def _remove_layer_like(folder: Path) -> None:
    """Delete an old pack's backup folder, record.json first."""
    (folder / packs.RECORD).unlink(missing_ok=True)
    shutil.rmtree(folder)


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'s' * (count != 1)}"


def mark_mergeable(all_targets: dict[str, Target], original_sizes: dict[str, int]) -> None:
    """Set `merged` from file sizes alone (no reads), the way build() would decide it."""
    for k, target in all_targets.items():
        if _layouts(target):   # as build() decides it: several mods' parts in one layout
            target.merged = len(_from(target)) > 1
            continue
        if _tex_built(target) or _fonts(target):   # as build() decides it: several mods' parts in one file
            target.merged = len(_from(target)) > 1
            continue
        size, files = original_sizes.get(k), _files(target)
        target.merged = (len(files) > 1 and packs.key(target.rel) in STACKABLE
                         and size is not None and all(_size(p.source) == size for p in files))


def _old_backups(settings) -> list[Path]:
    root = Path(settings.game) / packs.BACKUPS
    if not root.is_dir():
        return []
    return [f for f in sorted(root.iterdir())
            if f.is_dir() and f.name != LAYER_DIR and (f / packs.RECORD).is_file()]


def _strays(settings) -> list[Path]:
    """Backup files the layer holds with no record of them (a record lost, or a sync cut short
    before it wrote the record)."""
    root = _layer_folder(settings) / "romfs"
    if not root.is_dir():
        return []
    return [p for p in sorted(root.rglob("*")) if p.is_file() and not p.name.endswith(".modtmp")]


def _check_strays(settings, strays: list[Path]) -> None:
    """Each stray backup must equal the game's file (the game still has its original); one that
    differs may be the only original: LayerError."""
    folder, romfs = _layer_folder(settings), packs.romfs_root(settings)
    for path in strays:
        rel = path.relative_to(folder / "romfs").as_posix()
        if packs.file_hash(path, fresh=True) != packs.file_hash(romfs / rel, fresh=True):
            raise LayerError(f"{path} is a backup of {rel} that differs from the game's file and has "
                             "no record, so the manager cannot tell which is the original. Nothing "
                             "was changed. Put the original in the game yourself, then delete "
                             f"{folder}.")


def _tidy_strays(settings, strays: list[Path]) -> None:
    """With nothing recorded and no mod wanted, the strays are checked (_check_strays) and the layer's
    folder goes; nothing is deleted when one fails the check."""
    _check_strays(settings, strays)
    _remove_layer(_layer_folder(settings))


def missing_files(settings, mod: Mod) -> list[str]:
    """Paths the mod replaces that the game does not have and the layer has not recorded (a mod
    can only replace files the game already has)."""
    record = _read_layer(settings)
    romfs = packs.romfs_root(settings)
    out = []
    bases = [(rel, part) for rel, part in roster_parts(mod) if packs.key(rel) not in ROSTER_COPIES]
    # an absent roster copy is left out, not missing
    for rel, _part in whole_files(mod) + texture_parts(mod) + bases + layout_parts(mod) + sound_parts(mod):
        if not _inside(romfs, rel).is_file() and packs.key(rel) not in record and rel not in out:
            out.append(rel)
    return out


def foreign_files(settings, mod_id: str) -> list[str]:
    """Recorded paths the mod is part of whose game file is neither the original nor what the layer
    wrote (cached hashes): something else changed them."""
    romfs = packs.romfs_root(settings)
    out = []
    for entry in _read_layer(settings).values():
        if mod_id not in entry.get("from", []):
            continue
        now = _game_hash(settings, entry)
        if now is not None and now not in _ours(entry):
            out.append(entry["path"])
    return out


def recorded_mods(settings) -> set[str]:
    """Ids of the mods whose files are in the game now: the ones the record lists, plus old
    one-pack-at-a-time backups (their folder name is the mod id). LayerError when the record
    cannot be read."""
    out = {f.name for f in _old_backups(settings)}
    for entry in _read_layer(settings).values():
        out.update(entry.get("from", []))
    out.discard(OWN)
    return out


def needs_sync(settings, mods_in_order: list[Mod]) -> bool:
    """Whether sync would change anything (cheap: cached hashes, nothing built)."""
    if _old_backups(settings):
        return True
    record = _read_layer(settings)
    plan = targets(mods_in_order, _index_spellings(settings), own_parts(settings))
    for k in _absent_copies(settings, plan):
        del plan[k]
    if not record and not plan and _strays(settings):
        return True
    if set(record) != set(plan):
        return True
    romfs = packs.romfs_root(settings)
    for k, target in plan.items():
        entry = record[k]
        if (entry.get("inputs") != input_hash(target) or entry.get("from") != _from(target)
                or _game_hash(settings, entry) != entry["built"]):
            return True
    return False


def sync(settings, mods_in_order: list[Mod], log: Callable[[str], None],
         all_mods: list[Mod] | None = None) -> None:
    """Make the game's files the original plus every mod in `mods_in_order`. Checks everything
    first (every game file, every backup, every texture picture) and builds every file (texture
    packs by the worker, into the cache), then backs up each new original and records it, then
    writes. Run again after any interruption it finishes the job. `all_mods` (the whole library)
    is what old pack backups are checked against; it defaults to `mods_in_order`."""
    migrate_pack_backups(settings, all_mods if all_mods is not None else mods_in_order, log)
    romfs, folder = packs.romfs_root(settings), _layer_folder(settings)
    names = {m.id: m.name for m in mods_in_order}
    record = _read_layer(settings)
    plan = targets(mods_in_order, _index_spellings(settings), own_parts(settings))
    notes = _leave_out_copies(settings, plan, names)
    strays = [] if record or plan else _strays(settings)
    if strays:   # checked before anything else: nothing is wanted, so only the tidy-up is left
        _tidy_strays(settings, strays)
        return

    rows = []
    for k, target in plan.items():
        if not packs._safe_rel(target.rel):
            raise LayerError(f"{target.rel} leads outside the game's romfs folder, so it was not touched.")
        game = _inside(romfs, target.rel)
        entry = record.get(k)
        if not game.is_file() and entry is None and not _owned(target):
            who = target.parts[-1].mod_id
            raise LayerError(f"{names.get(who, who)} replaces {target.rel}, which this game does not "
                             "have, so it was not switched on.")
        # None: a recorded file that went missing
        now = packs.file_hash(game, fresh=True) if entry is None else _game_hash(settings, entry, fresh=True)
        if entry is not None:
            if now is not None and now not in _ours(entry):
                raise LayerError(_foreign_text(target.rel))
            # a missing file is rebuilt from the original
            source = game if entry["original"] == ABSENT else _check_backup(settings, entry)
        else:   # a backup with no record of it may be the only original: never overwrite it
            stray = _inside(folder / "romfs", target.rel)
            if stray.exists() and packs.file_hash(stray, fresh=True) != now:
                raise LayerError(f"{stray} is a backup of {target.rel} that differs from the game's "
                                 "file and has no record, so the manager cannot tell which is the "
                                 "original. Nothing was changed. If the game's file is the original, "
                                 f"delete that one backup file ({stray}); otherwise put the original "
                                 "in the game first. Then try again.")
            source = game
        rows.append({"k": k, "target": target, "game": game, "entry": entry, "now": now, "source": source})
    dropped = []   # recorded, and no mod wants them any more
    for k, entry in record.items():
        if k in plan:
            continue
        game = _inside(romfs, entry["path"])
        now = _game_hash(settings, entry, fresh=True)
        if now is not None and now not in _ours(entry):
            raise LayerError(_foreign_text(entry["path"]))
        if _to_restore(entry, now) and entry["original"] != ABSENT:   # needed only when the original goes back
            _check_backup(settings, entry)
        dropped.append({"k": k, "entry": entry, "game": game, "now": now,
                        "backup": _inside(folder / "romfs", entry["path"])})
    for row in rows:   # every picture checked before any pack is built
        files = _files(row["target"])
        check_textures(settings, row["target"], names, Path(files[-1].source) if files else row["source"])
    roster_rows = {row["k"]: row for row in rows if _rosters(row["target"])}   # carried out before any pack is built
    built_rosters, roster_notes = build_rosters({k: r["target"] for k, r in roster_rows.items()},
                                                {k: r["source"] for k, r in roster_rows.items()}, names)
    for note in notes + roster_notes:   # what the roster files asked for that the game can't take
        log(note)
    for row in rows:   # every layout recipe carried out once, in memory, before anything is written
        if _layouts(row["target"]):
            layout_notes: list = []
            _build_layout(row["target"], row["source"], names, layout_notes,
                          words=_words_for(row["target"], settings))
            for note in layout_notes:   # restyles that matched nothing (the rest of that entry skipped)
                log(note)
    for row in rows:
        target, entry = row["target"], row["entry"]
        inputs = row["inputs"] = input_hash(target)   # before building: a source changed mid-run reads as older
        row["in_game"] = bool(_tex_built(target) and entry is not None and row["now"] is not None
                              and row["now"] == entry["built"] and entry.get("inputs") == inputs
                              and entry.get("from") == _from(target))   # the pack built from these same inputs
    texture_builds = [row for row in rows if _tex_built(row["target"]) and not row["in_game"]]
    for k, row in enumerate(texture_builds, 1):   # a long first Play shows how far it is
        row["pack_no"] = f"Building textures: pack {k} of {len(texture_builds)}"
    for row in rows:   # built before anything is backed up or written: a failed build changes nothing
        if row["in_game"]:
            row["built"] = row["game"]
        elif row["k"] in built_rosters:
            row["built"] = built_rosters[row["k"]]
        else:
            if "pack_no" in row:
                log(row["pack_no"])
            row["built"] = build(row["target"], row["source"], settings, log, names)
        row["built_hash"] = _built_hash(row["built"])
    prune_sound_cache(settings, plan)   # converted WAVs no switched-on mod uses now

    # the originals first, recorded before any game file changes
    new = [row for row in rows if row["entry"] is None]
    entries = dict(record)
    for row in new:
        if row["now"] is None:   # a file the manager owns that the game does not have: nothing to back up
            entries[row["k"]] = {"path": row["target"].rel, "original": ABSENT, "built": ABSENT,
                                 "inputs": "", "from": []}
            continue
        dest = _inside(folder / "romfs", row["target"].rel)
        packs._put(row["game"], dest, durable=True)
        if packs.file_hash(dest, fresh=True) != row["now"]:
            raise LayerError(f"The backup of {row['target'].rel} in {folder} does not match the "
                             "game's file. Nothing in the game was changed.")
        entries[row["k"]] = {"path": row["target"].rel, "original": row["now"], "built": row["now"],
                             "inputs": "", "from": []}
    writes = [row for row in rows if row["now"] != row["built_hash"]]
    writing = {row["k"] for row in writes}
    restores = [d for d in dropped if _to_restore(d["entry"], d["now"])]
    if new or writes or restores:   # "pending": what the game may hold if a write is cut short
        for row in rows:   # built = what the game holds now (checked above), so an older pending goes
            entry = {k: v for k, v in entries[row["k"]].items() if k != "pending"}
            if row["now"] is not None:
                entry["built"] = row["now"]
            if row["k"] in writing:
                entry["pending"] = row["built_hash"]
            entries[row["k"]] = entry
        for d in dropped:
            if d["now"] is not None:
                entries[d["k"]] = dict(d["entry"], built=d["now"])
        _write_layer(settings, entries)
    backed = [row for row in new if row["now"] is not None]   # a file the game did not have has no backup
    if backed:
        log(f"Backed up {_plural(len(backed), 'original game file')} in {folder}")

    work = folder / "work"
    for row in writes:
        built, rel = row["built"], row["target"].rel
        if isinstance(built, bytes):
            work.mkdir(parents=True, exist_ok=True)
            tmp = work / "built.tmp"
            tmp.write_bytes(built)
            try:
                packs._put(tmp, row["game"])
            finally:
                tmp.unlink(missing_ok=True)
        else:
            if _tex_built(row["target"]) and packs.file_hash(built, fresh=True) != row["built_hash"]:
                raise LayerError(f"The built {rel} changed before it was copied into the game, so it was "
                                 "not written. Press Play again.")
            packs._put(built, row["game"])
        row["held"] = packs.file_hash(row["game"], fresh=True)
        if row["held"] != row["built_hash"]:   # never recorded as built: the next Play writes it again
            if row["held"] is not None:
                entries[row["k"]] = dict(entries[row["k"]], pending=row["held"])
                _write_layer(settings, entries)
            raise LayerError(f"{rel} did not come out as it was built when it was copied into the "
                             "game, so the manager stopped. Press Play again to write it again.")
    for d in restores:
        _put_back(d["entry"], d["backup"], d["game"])
    packs.sync_index(settings, [r["target"].rel for r in rows] + [d["entry"]["path"] for d in dropped])

    final = {}
    for r in rows:   # what the game really holds now is what is recorded as built
        held = r["held"] if "held" in r else _known_hash(r["game"], r["target"].rel, {r["built_hash"]}, fresh=True)
        final[r["k"]] = {"path": entries[r["k"]]["path"], "original": entries[r["k"]]["original"],
                         "built": held if held is not None else r["built_hash"], "inputs": r["inputs"],
                         "from": _from(r["target"])}
    if final:
        if final != record:
            _write_layer(settings, final)
        shutil.rmtree(work, ignore_errors=True)
        for d in dropped:
            d["backup"].unlink(missing_ok=True)
    elif record:
        _remove_layer(folder)
    if new or writes or restores:
        log(f"{_plural(len(writes), 'game file')} written, "
            f"{_plural(len(restores), 'original')} put back.")
    try:
        prune_texture_cache(settings)
    except OSError:
        pass   # an old built pack left over is no harm


def mod_state(settings, mod: Mod, mods_in_order: list[Mod]) -> str:
    """"on", "off", "older" (in the game but built from other inputs, or due to come out) or
    "partly", from the record and cached hashes only (nothing is built)."""
    record = _read_layer(settings)
    if not any(mod.id in e.get("from", []) for e in record.values()):
        return "off"
    if not any(m.id == mod.id for m in mods_in_order):
        return "older"   # recorded but no longer wanted: the next sync takes it out
    mine = {k: t for k, t in targets(mods_in_order).items() if any(p.mod_id == mod.id for p in t.parts)}
    for k in _absent_copies(settings, mine):
        del mine[k]
    listed = [k for k in mine if mod.id in record.get(k, {}).get("from", [])]
    if not listed:
        return "older"   # recorded only on files it no longer contributes to: still in the game
    if len(listed) < len(mine):
        return "partly"
    romfs, current = packs.romfs_root(settings), 0
    for k, target in mine.items():
        entry = record[k]
        if _game_hash(settings, entry) != entry["built"]:
            return "partly"
        current += entry.get("inputs") == input_hash(target) and entry.get("from") == _from(target)
    return "on" if current == len(mine) else "older"


def migrate_pack_backups(settings, all_mods: list[Mod], log: Callable[[str], None]) -> None:
    """Move the originals the old one-pack-at-a-time backups hold into the layer's backup, then
    delete those folders. Checks everything first; run again after a cut-short move it finishes."""
    olds = []
    for f in _old_backups(settings):
        try:
            olds.append((f, packs._read_record_at(f / packs.RECORD)))
        except packs.PackError as err:
            raise LayerError(f"{err} Nothing was changed.") from None
    if not olds:
        return
    romfs, folder = packs.romfs_root(settings), _layer_folder(settings)
    by_id = {m.id: m for m in all_mods}
    entries = dict(_read_layer(settings))
    moves, seen = [], set()
    for f, record in olds:
        mod = by_id.get(f.name)
        pack = {packs.key(r): src for r, src in (packs.pack_files(mod) if mod and mod.romfs else {}).items()}
        for e in record["files"]:
            k = packs.key(e["path"])
            game, backup = _inside(romfs, e["path"]), _inside(f / "romfs", e["path"])
            if packs.file_hash(backup, fresh=True) != e["original"]:
                raise LayerError(f"The backup of {e['path']} in {f} is missing or damaged, so it was "
                                 "not moved. Nothing was changed.")
            allowed = {e["original"], e["pack"]}   # stock, or what that pack put there
            if k in pack:   # the pack as it is now (it may have been updated since)
                allowed.add(packs.file_hash(pack[k], fresh=True))
            now = _known_hash(game, e["path"], allowed, fresh=True)
            if now is None:
                raise LayerError(f"{e['path']} is gone from the game, so the backup in {f} was not "
                                 "moved. Nothing was changed.")
            if now not in allowed:
                raise LayerError(_foreign_text(e["path"]))
            old = entries.get(k)
            if k in seen or (old is not None and old["original"] != e["original"]):
                raise LayerError(f"{e['path']} has two different backups (one in {f}), so the manager "
                                 "cannot tell which is the original. Nothing was changed.")
            seen.add(k)
            moves.append((f, k, e, backup, now))
    for f, k, e, backup, now in moves:   # originals into the layer, recorded before the old ones go
        dest = _inside(folder / "romfs", e["path"])
        packs._put(backup, dest, durable=True)
        if packs.file_hash(dest, fresh=True) != e["original"]:
            raise LayerError(f"The moved backup of {e['path']} in {folder} does not match. "
                             "Nothing in the game was changed.")
        old = entries.get(k) or {}
        entries[k] = {"path": old.get("path", e["path"]), "original": e["original"], "built": now,
                      "inputs": "", "from": list(dict.fromkeys(old.get("from", []) + [f.name]))}
    if moves:
        _write_layer(settings, entries)
    for f, _record in olds:
        _remove_layer_like(f)
    log(f"Moved the backups of {_plural(len(olds), 'old pack')} into {folder}")


def restore_all(settings, log: Callable[[str], None], all_mods: list[Mod] | None = None) -> None:
    """Put back every recorded original (old pack backups are moved in first), fix the index,
    remove the layer's backup."""
    migrate_pack_backups(settings, all_mods or [], log)
    record = _read_layer(settings)
    romfs = packs.romfs_root(settings)
    recorded = {packs.key(e["path"]) for e in record.values()}
    _check_strays(settings, [p for p in _strays(settings)   # backups nothing records go with the folder
                             if packs.key(p.relative_to(_layer_folder(settings) / "romfs").as_posix())
                             not in recorded])
    todo = []
    for entry in record.values():
        game = _inside(romfs, entry["path"])
        now = _game_hash(settings, entry, fresh=True)
        if now is not None and now not in _ours(entry):
            raise LayerError(_foreign_text(entry["path"]))
        backup = (_check_backup(settings, entry) if _to_restore(entry, now) and entry["original"] != ABSENT
                  else _inside(_layer_folder(settings) / "romfs", entry["path"]))
        todo.append((entry, game, now, backup))
    put = [t for t in todo if _to_restore(t[0], t[2])]
    for entry, game, _now, backup in put:
        _put_back(entry, backup, game)
    packs.sync_index(settings, [t[0]["path"] for t in todo])
    _remove_layer(_layer_folder(settings))
    # the file steps of mods with scripts put their own files back before this (launcher.apply_only): "0 put back"
    # after their lines would read as if nothing happened
    log(f"{_plural(len(put), 'original game file')} put back." if put else "No more game files needed putting back.")
