"""Code mods: every code patch set of every mod, whether it can go in the build, its own switch, and the
game's Start-up Switches (the Developer box of the CODE MODS screen).

A set comes from a mod's "patches" file or from a *.patch file in its code folder (Mod the Show Manager's layout;
patchsets.files_of). Our own sets are the sets of the "patches" file of a mod that is not someone else's; every other
set (a code folder's, or any set of a mod brought in from a zip or from Mod the Show Manager) is a guest set. The rule
above all: our own sets are never stopped or changed by a guest set.

Before a build every set is checked (plan). Our own sets claim their names and switches first (two of ours clashing
still stop the build, patchsets.collect, as before); then each guest set is checked, and left out with a reason:
  "unreadable" its file can't be read as text;
  "lines"      its file has lines the generator would act on without a switch (spin, data, page, unknown kinds), or
               its own lines are not what the generator reads (a set line of 4 fields with a 0/1 default, defined
               once, before its sites; sites of 6+ fields with hex words; one address patched once per set), or a
               #dial line the generator would stop at (patchsets.bad_dial_lines);
  "module"     a site in a module the build doesn't translate (any set: main and sdk only);
  "mtsm"       it uses words only Mod the Show Manager's own code understands (a dial word $name:sN without its
               #dial line in the file, @page:xN, a site starting with mov x16, xN, or #global); our own "patches"
               files may use @page (our generator has it); a declared dial word is ours (mod/code-menu);
  "taken"      its name, switch or a dial it needs is used already (the built-in file, our own sets and #dial lines,
               then guest sets in mod order);
  "failed"     the generator stopped at it once (builder.build left it out and built again); recorded against the
               file's sha256, so a changed file is tried again;
  "version"    a site's original word is not the word the game's main / sdk has there (any set).
When the game's module can't be read the words are not checked (gen.py checks them again when it builds).

Another game version (relocate.py): one of our own sets whose words don't fit is looked for by the code around each
site that doesn't fit. Its signature comes from the mod's "<patch file>.near.json" (tools/sign_code.py) or from
state\\code-near.json, where record_near keeps one for every site of our own that fitted a build. A set whose every
such site is found at exactly one place (and none of whose words depends on where it sits) is built at the new places
(CodeSet.moved; combine writes them, moves); otherwise it stays left out. Guest sets never move. A patch file with
`hook` lines (calls of the runtime's C code, which reads the game at fixed addresses) is all or nothing: none of its
sets moves, and when one does not fit, all of them are left out.

What is built (build_filter): our own sets but the left-out ones, and a guest set only while its mod is on and it is
switched on, so a guest set's switch changes the build (Play rebuilds) and a guest set that is off can never stop a
build. A guest file keeps only its comments (#dial lines only for the dials its built sets need) and the set / site
lines of the sets that are built.

Dials (state "dials": {"<mod id>/<dial>": number}) and codemods.cfg: the runtime branch mod/code-menu loads a dial's
number where a site says $<dial>:s<n> and shows the sets in a list in the game (F4). Before a game the manager writes
codemods.cfg beside mlb.exe (cfg_text: each set of a switched-on mod in the build, on or off, and each of their dials;
not a set sharing a word with a switched-on set of another of our mods, which could only do nothing there);
the list saves its changes there; after the game read_back takes them into the state. codemods-runs.txt beside it says
how often each set's code ran (app/lastgame.py reads it).

Switches (state\\code-mods.json {"sets": {"<mod id>/<set>": bool}}): a set is on only while its mod is on and it is not
left out; then the stored switch decides, and without one our own sets are on (what Play did before there were
per-set switches; with mod.json "set_defaults": true, as their `set` line's 0/1 says) and guest sets are off. Mods brought in from a zip or from Mod the Show Manager are recorded as
someone else's ("imported"), and so are .patch files added to "My Code Mods" ("imported_files"): their sets say who
made them.

Start-up Switches: when BOOT/CONFIG_MAIN_USER.TXT exists, the game uses it in place of BOOT/CONFIG_MAIN.TXT, one switch
name a line. The ticked ones ("startup") are written to state\\startup\\CONFIG_MAIN_USER.TXT, which the layer puts in
the game at Play as a file the manager owns (layer.own_parts)."""
import hashlib
import json
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import config, nso, patchsets, relocate
from .config import Settings, write_json_atomic

STATE_FILE = "code-mods.json"
NEAR_FILE = "code-near.json"       # signatures of our own sites that fitted a build: {mod id: {site key: sig}}
NEAR_SUFFIX = ".near.json"         # a mod's own signatures beside its patch file (tools/sign_code.py)
MY_CODE_MODS = "My Code Mods"
MODULES = ("main", "sdk")   # the modules the build translates (builder.GEN_MODULES)
MAX_PATCH_BYTES = 1 << 20
FAILED_TEXT = 300           # characters of a generator error kept as a set's reason

REASONS = {
    "unreadable": "This code mod's file can't be read, so it is left out.",
    "lines": "This code mod has lines the game's builder can't read, so it is left out.",
    "module": "This code mod changes a part of the game the manager doesn't build, so it is left out.",
    "mtsm": "This code mod needs Mod the Show Manager's own code, so it can't run here.",
    "taken": "Another mod already uses this code mod's name, so it is left out.",
    "failed": "It did not build.",
    "untraced": "The game couldn't be built with this code mod switched on, so it was left out this time.",
    "version": "Made for another game version, so it is left out.",
    "runtime": "This code mod needs a newer mods runtime, so it is left out.",
}
UNTRACED = "*"              # a "failed" reason: the build failed with it in, at no set the error named
FITS = "Fits your game version."
NOT_CHECKED = "The game's code could not be read, so this was not checked against your game version."
NO_CODE = "Has no code lines yet."
DATA_ONLY = "Changes numbers the game reads, not its code."
RUNTIME_ONLY = "Its mod's own part of the game does this while it is on; it needs no code lines."
MOVED = "Found at a new place in your game version."
LOST = ("Made for another game version and its place in your game's code could not be found, so it is left "
        "out.")


class CodeModError(Exception):
    """A plain message the player can read; nothing was changed."""


@dataclass
class CodeSet:
    mod_id: str
    mod_name: str
    file: Path
    name: str
    env: str
    default: int | str
    group: str | None
    description: str
    tags: list
    dials: list
    origin: str                   # "patches" (the mod's patches file) or "code" (its code folder)
    foreign: str | None = None    # "Made by ..." when someone else made it
    problem: str | None = None    # a key of REASONS: left out of the build
    checked: bool = False         # its words were compared with the game's
    sites: list = field(default_factory=list)
    file_hash: str = ""           # sha256 of its file's text ("" when unreadable)
    detail: str = ""              # "failed": what the generator said
    use_default: bool = False     # one of ours whose mod says its `set` defaults count ("set_defaults")
    moved: dict = field(default_factory=dict)   # {(module, offset in its file): offset found in this game}
    searched: bool = False        # one of ours that did not fit and was looked for by the code around it
    data: bool = False            # it has data or page lines (numbers the game reads)
    runtime: bool = False         # its switch is one its mod's runtime part reads ("runtime" env_on)
    mod_note: str = ""            # "Part of <its mod>." (patchsets.mod_note)
    hooks: list = field(default_factory=list)   # (module, offset, original) of its calls of the runtime's C code
    kept_off: bool = False        # one of ours that its mod's own "env_on" has at "0": off whatever its switch says

    @property
    def guest(self) -> bool:
        """A code folder's set, or one of a mod someone else made."""
        return self.origin == "code" or bool(self.foreign)

    @property
    def key(self) -> str:
        return f"{self.mod_id}/{self.name}"


# ---- state ----------------------------------------------------------------------------------------------------
def _state_path(settings: Settings) -> Path:
    return Path(settings.state) / STATE_FILE


def _stored_state(settings: Settings) -> dict:
    """{"sets": {"<mod id>/<set>": bool}, "imported": [mod ids], "imported_files": [file names in My Code Mods],
    "startup": [switch names], "failed": {file sha256: {set: what the generator said}}}; a missing or damaged
    file reads as empty."""
    out = {"sets": {}, "dials": {}, "game_off": [], "imported": [], "imported_files": [], "startup": [], "failed": {}}
    try:
        data = json.loads(_state_path(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    if not isinstance(data, dict):
        return out
    if isinstance(data.get("sets"), dict):
        out["sets"] = {k: bool(v) for k, v in data["sets"].items() if isinstance(k, str)}
    if isinstance(data.get("dials"), dict):
        out["dials"] = {k: float(v) for k, v in data["dials"].items()
                        if isinstance(k, str) and type(v) in (int, float) and math.isfinite(v)}
    for key in ("game_off", "imported", "imported_files", "startup"):
        if isinstance(data.get(key), list):
            out[key] = [v for v in data[key] if isinstance(v, str)]
    if isinstance(data.get("failed"), dict):
        out["failed"] = {h: {n: str(r) for n, r in sets.items() if isinstance(n, str)}
                         for h, sets in data["failed"].items() if isinstance(h, str) and isinstance(sets, dict)}
    return out


def load_state(settings: Settings) -> dict:
    """The stored state (_stored_state) plus "preset": the switches and dials switched-on preset mods set (mod.json
    "code_settings": {"sets": {"<mod id>/<set>": bool}, "dials": {"<mod id>/<dial>": number}}; a later mod in the
    library wins). While a preset is on, its values win over the stored ones; nothing of it is ever saved."""
    out = _stored_state(settings)
    out["preset"] = presets(settings)
    return out


_MANIFESTS: dict = {}   # mod.json path -> ((mtime_ns, size), its "code_settings" and name, or None)


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _code_settings(manifest: Path) -> tuple | None:
    """(mod name, "code_settings") of a mod.json, or None; read again only when its time or size changed."""
    try:
        st = manifest.stat()
    except OSError:
        return None
    stamp = (st.st_mtime_ns, st.st_size)
    cached = _MANIFESTS.get(manifest)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    try:
        data = _read_json(manifest)
    except (OSError, ValueError):
        data = None
    cs = data.get("code_settings") if isinstance(data, dict) else None
    found = (str(data.get("name") or manifest.parent.name), cs) if isinstance(cs, dict) else None
    _MANIFESTS[manifest] = (stamp, found)
    return found


def presets(settings: Settings) -> dict:
    """{"sets": {...}, "dials": {...}, "by": {key: the preset mod's name}} of the switched-on mods with
    "code_settings" (SAMPLE MODS' Moonshot League). mod.json files are read again only when they change."""
    found = {"sets": {}, "dials": {}, "by": {}}
    root = Path(settings.mods)
    try:
        folders = sorted(p for p in root.iterdir() if p.is_dir())
    except OSError:
        return found
    wanting = []
    for folder in folders:
        got = _code_settings(folder / "mod.json")
        if got is not None:
            wanting.append((folder.name, got[0], got[1]))
    if not wanting:
        return found
    from types import SimpleNamespace
    on = selected_ids(settings, [SimpleNamespace(id=f.name) for f in folders if (f / "mod.json").is_file()])
    order = [f.name for f in folders]
    if sum(1 for w in wanting if w[0] in on) > 1:   # only then does the library order matter (later wins)
        try:
            from . import library, mods
            order = [m.id for m in library.ordered(mods.load_all(settings), settings)]
        except Exception:   # an unreadable mod elsewhere: name order
            pass
    for mod_id, name, cs in sorted(wanting, key=lambda w: order.index(w[0]) if w[0] in order else len(order)):
        if mod_id not in on:
            continue
        for key, v in (cs.get("sets") or {}).items() if isinstance(cs.get("sets"), dict) else ():
            if isinstance(key, str) and isinstance(v, bool):
                found["sets"][key] = v
                found["by"][key] = name
        for key, v in (cs.get("dials") or {}).items() if isinstance(cs.get("dials"), dict) else ():
            if isinstance(key, str) and type(v) in (int, float) and math.isfinite(v):
                found["dials"][key] = float(v)
                found["by"][key] = name
    return found


def preset_refusal(state: dict, key: str) -> str | None:
    """The sentence a switch or dial a preset holds answers a change with, or None."""
    by = state.get("preset", {}).get("by", {}).get(key)
    return f"{by} sets this while it is on; switch {by} off to change it." if by else None


def kept_off_text(cs: CodeSet) -> str | None:
    """Why the switch of a set its own mod keeps off can't be used, or None."""
    return f"{cs.mod_name} keeps this off for now." if cs.kept_off else None


def _save(settings: Settings, state: dict) -> None:
    write_json_atomic(_state_path(settings), {k: v for k, v in state.items() if k != "preset"})


def set_switch(settings: Settings, mod_id: str, name: str, on: bool) -> None:
    """The player's switch on CODE MODS (a set switched off in the game stays built only until this)."""
    state = load_state(settings)
    state["sets"][f"{mod_id}/{name}"] = bool(on)
    state["game_off"] = [k for k in state["game_off"] if k != f"{mod_id}/{name}"]
    _save(settings, state)


def mark_imported(settings: Settings, mod_id: str) -> None:
    """Record a mod as someone else's: its code sets say so and start switched off."""
    state = load_state(settings)
    if mod_id not in state["imported"]:
        state["imported"].append(mod_id)
        _save(settings, state)


def forget_imported(settings: Settings, mod_id: str) -> None:
    """A mod is gone: drop its label and its switches, so a later mod of the same id starts clean."""
    state = load_state(settings)
    sets = {k: v for k, v in state["sets"].items() if not k.startswith(mod_id + "/")}
    if mod_id in state["imported"] or sets != state["sets"]:
        state["imported"] = [i for i in state["imported"] if i != mod_id]
        state["sets"] = sets
        _save(settings, state)


def record_failure(settings: Settings, cs: "CodeSet", reason: str) -> None:
    """The generator stopped at a guest set: leave it out of every build of this same file."""
    state = load_state(settings)
    state["failed"].setdefault(cs.file_hash, {})[cs.name] = " ".join(reason.split())[:FAILED_TEXT]
    _save(settings, state)


def selected_ids(settings: Settings, all_mods) -> set[str]:
    """The switched-on mods as state\\selection.json says (server.App.selected): no file means every mod,
    a file that can't be read means none."""
    try:
        ids = json.loads((Path(settings.state) / "selection.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {m.id for m in all_mods}
    except (OSError, ValueError):
        return set()
    return {i for i in ids if isinstance(i, str)} if isinstance(ids, list) else set()


# ---- the plan -------------------------------------------------------------------------------------------------
def _label(mod, path: Path, state: dict) -> str | None:
    if mod.id in state["imported"]:
        return f"Made by {mod.author.strip() or 'someone else'}. This changes the game's code."
    if mod.id == MY_CODE_MODS and path.name in state["imported_files"]:
        return "Added from a file. This changes the game's code."
    return None


def _exefs(settings: Settings) -> Path:
    return Path(settings.game) / "game" / "exefs"


def _word(word: str) -> bool:
    return patchsets._hex(word) is not None or word.startswith("$") or word.startswith("@page:")


def check_lines(text: str) -> tuple[bool, set[str]]:
    """(whether the file is fit to build from, the sets whose own lines are not what the generator reads).
    A guest file is unfit when it has any line kind but set and site (spin, data, page or unknown ones act
    without a switch). A set is bad when its set line is not `set <name> <SWITCH> 0|1`, is there twice, comes after
    one of its sites, or one of its sites has under 6 fields, a word that is not hex, or an address it patched
    already."""
    defined, bad, sites, ok = set(), set(), set(), True
    for raw in text.splitlines():
        f = patchsets._fields(raw)
        if not f:
            continue
        if f[0] == "set":
            if len(f) < 2:
                ok = False
                continue
            if len(f) != 4 or f[3] not in ("0", "1") or f[1] in defined:
                bad.add(f[1])
            defined.add(f[1])
        elif f[0] == "site":
            if len(f) < 6:
                if len(f) >= 2:
                    bad.add(f[1])
                else:
                    ok = False
                continue
            name, address = f[1], (f[2], patchsets._hex(f[3]))
            if name not in defined or address[1] is None or patchsets._hex(f[4]) is None \
                    or not all(_word(w) for w in f[5:]) or (name, address) in sites:
                bad.add(name)
            sites.add((name, address))
        else:
            ok = False
    return ok, bad


def _check_versions(settings: Settings, sets: list[CodeSet], builtin_sites=()) -> None:
    """Mark every set with a site or hook in a module the build doesn't translate "module", and one whose sites or hooks
    don't fit the game's main / sdk "version"; `checked` when its words were read."""
    for cs in sets:
        if cs.problem is None and any(module not in MODULES for module, *_ in cs.sites + cs.hooks):
            cs.problem = "module"
    wanted: dict[str, set[int]] = {}
    for cs in sets:
        if cs.problem is None:
            for module, offset, *_ in cs.sites + cs.hooks:
                wanted.setdefault(module, set()).add(offset)
    found: dict[str, dict | None] = {}
    for module, offsets in wanted.items():
        try:
            found[module] = nso.words(_exefs(settings) / module, offsets)
        except nso.NsoError:
            found[module] = None
    for cs in sets:
        if cs.problem is not None:
            continue
        readable = True
        for module, offset, original, *_ in cs.sites + cs.hooks:
            table = found.get(module)
            if table is None:
                readable = False
                continue
            if table.get(offset) != original:
                cs.problem = "version"
                break
        cs.checked = cs.problem == "version" or (readable and bool(cs.sites or cs.hooks))
    whole = {patchsets.path_key(cs.file) for cs in sets if cs.hooks}   # all or nothing
    unfit = {patchsets.path_key(cs.file) for cs in sets if cs.problem == "version"} & whole
    for cs in sets:
        if cs.problem is None and patchsets.path_key(cs.file) in unfit:
            cs.problem, cs.checked = "version", True
    stored = None
    # places a moved site may not land on: the built-in file's and every set's that stays at its own place
    # {(module, offset): who may share it}: None for nobody; a moved site's (file, offset in it, original word), so
    # the sets of one file that share a site by design (the first switched on runs) can move there together
    taken = {(m, o): None for m, o in builtin_sites}
    taken.update({(m, o): None for cs in sets if cs.problem is None for m, o, *_ in cs.sites})
    for cs in sets:
        if cs.problem == "version" and not cs.guest and patchsets.path_key(cs.file) not in whole:
            stored = _load_near(settings) if stored is None else stored
            _relocate(settings, cs, stored, taken)
            if cs.moved:
                key = patchsets.path_key(cs.file)
                old = {new: o for (m, o), new in cs.moved.items()}
                for m, o, original, _w in cs.sites:
                    taken.setdefault((m, o), (key, old[o], original) if o in old else None)


def _load_near(settings: Settings) -> dict:
    try:
        data = json.loads((Path(settings.state) / NEAR_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _sidecar(path: Path) -> dict:
    """The signatures a mod ships beside its patch file ({} when there are none or they can't be read)."""
    try:
        data = json.loads(Path(str(path) + NEAR_SUFFIX).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    sites = data.get("sites") if isinstance(data, dict) and data.get("format") == relocate.FORMAT else None
    return sites if isinstance(sites, dict) else {}


def _place_free(word: str) -> bool:
    """A replacement word that means the same wherever it sits (a dial word does; @page and branches don't)."""
    value = patchsets._hex(word)
    if value is not None:
        return not relocate.pc_relative(value)
    return patchsets.dial_word(word) is not None


def _relocate(settings: Settings, cs: CodeSet, stored: dict, taken: dict) -> None:
    """One of our own sets marked "version": every site must have a signature, and is kept only where the code around
    it matches. A site whose word is still at its own place stays there only when the code around it matches there
    too; any other is looked for and must be found at exactly one place no other set uses. Anything short of that
    leaves the set out (refused, never guessed)."""
    shipped, mine = _sidecar(cs.file), stored.get(cs.mod_id, {})
    sites, moved = [], {}
    for site in cs.sites:
        module, offset, original, words = site
        key = relocate.site_key(cs.name, module, offset, original)
        sig = shipped.get(key) or mine.get(key)
        if not isinstance(sig, dict):
            return
        cs.searched = True
        try:
            memory, text = nso.text(_exefs(settings) / module)
        except nso.NsoError:
            return
        at = offset - memory
        if 0 <= at <= len(text) - 4 and text[at:at + 4] == original.to_bytes(4, "little") \
                and relocate.signature(text, at) == {"before": sig.get("before"), "after": sig.get("after")}:
            sites.append(site)
            continue
        if relocate.pc_relative(original) or not all(_place_free(w) for w in words):
            return
        hits = relocate.find(text, original, sig)
        if len(hits) != 1:
            return
        place = (module, hits[0] + memory)
        if place in taken and taken[place] != (patchsets.path_key(cs.file), offset, original):
            return
        moved[(module, offset)] = hits[0] + memory
        sites.append((module, hits[0] + memory, original, words))
    if moved:
        cs.sites, cs.moved, cs.problem, cs.checked = sites, moved, None, True


def _signed(segment: bytes, at: int, original: int) -> dict | None:
    """The signature of the site at byte `at` when it is unique in this very module (find gives back only `at`),
    else None: a signature that already matches two places could later match only the wrong one."""
    sig = relocate.signature(segment, at)
    if sig is None or relocate.find(segment, original, sig) != [at]:
        return None
    return sig


def near_signatures(text: str, module_paths: dict) -> dict:
    """{site key: signature} of every site of a patch file's sets that fits its module ({module: path of the
    game's module file}), for a mod's "<patch file>.near.json" (tools/sign_code.py)."""
    out = {}
    for info in patchsets.parse(text):
        for module, offset, original, _words in info.sites:
            if module not in module_paths:
                continue
            try:
                memory, segment = nso.text(module_paths[module])
            except nso.NsoError:
                continue
            at = offset - memory
            if 0 <= at <= len(segment) - 4 and segment[at:at + 4] == original.to_bytes(4, "little"):
                sig = _signed(segment, at, original)
                if sig:
                    out[relocate.site_key(info.name, module, offset, original)] = sig
    return out


def record_near(settings: Settings, sets) -> int:
    """Keep the signature of every site of our own sets that fits this game (checked, not moved), for when the game
    changes version. Returns how many were added; a module that can't be read is skipped."""
    stored, added = _load_near(settings), 0
    for cs in sets:
        if cs.guest or cs.problem is not None or not cs.checked or cs.moved:
            continue
        mine = stored.setdefault(cs.mod_id, {})
        for module, offset, original, _words in cs.sites:
            key = relocate.site_key(cs.name, module, offset, original)
            if key in mine:
                continue
            try:
                memory, segment = nso.text(_exefs(settings) / module)
            except nso.NsoError:
                continue
            sig = _signed(segment, offset - memory, original)
            if sig:
                mine[key] = sig
                added += 1
    if added:
        write_json_atomic(Path(settings.state) / NEAR_FILE, {k: v for k, v in stored.items() if v})
    return added


def moves(sets) -> dict:
    """{patchsets.path_key of a file: {(set, module, offset in the file): offset to build at}} for combine."""
    out: dict = {}
    for cs in sets:
        for (module, old), new in cs.moved.items():
            out.setdefault(patchsets.path_key(cs.file), {})[(cs.name, module, old)] = new
    return out


def _files(mod, state: dict):
    """(path, origin, label, guest) of each patch file of the mod."""
    for path in patchsets.files_of(mod):
        origin = "patches" if mod.patches and Path(path) == Path(mod.patches) else "code"
        label = _label(mod, Path(path), state)
        yield Path(path), origin, label, origin == "code" or bool(label)


def plan(settings: Settings, all_mods, builtin: patchsets.Builtin | None = None) -> list[CodeSet]:
    """Every set of every mod (mod order, then file order), each with why it is left out, if it is. Our own
    sets claim their names first, then the guest sets are checked. PatchSetError only when one of our own
    "patches" files can't be read (as before)."""
    state = load_state(settings)
    code = Path(settings.mods) / MY_CODE_MODS / "code"
    kept = [n for n in state["imported_files"] if (code / n).is_file()]
    if kept != state["imported_files"]:   # a file gone from My Code Mods: a later one of that name is not labelled
        state["imported_files"] = kept
        _save(settings, state)
    names, envs, dial_names = {}, {}, {}
    if builtin is not None:
        for info in patchsets.parse(builtin.read()):
            names.setdefault(info.name, patchsets.BUILTIN)
            envs.setdefault(info.env, patchsets.BUILTIN)
    rows = []   # (order, CodeSet)
    guests = []
    for mod in all_mods:
        for path, origin, label, guest in _files(mod, state):
            try:
                text = patchsets._read(mod, path)
            except patchsets.PatchSetError:
                if not guest:
                    raise
                rows.append(CodeSet(mod.id, mod.name, path, path.stem, "", 0, None, "", [], [], origin, label,
                                    problem="unreadable"))
                continue
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            runtime_env = (getattr(mod, "runtime", None) or {}).get("env_on") or {}
            sets = [CodeSet(mod.id, mod.name, path, info.name, info.env, info.default, info.group,
                            info.description, info.tags, info.dials, origin, label, sites=info.sites,
                            file_hash=digest, use_default=getattr(mod, "set_defaults", False) and not guest,
                            data=info.data > 0, runtime=isinstance(runtime_env, dict) and info.env in runtime_env,
                            mod_note=patchsets.mod_note(mod), hooks=info.hooks,
                            kept_off=not guest and isinstance(runtime_env, dict) and str(runtime_env.get(info.env)) == "0")
                    for info in patchsets.parse(text)]
            if guest:
                ok, bad = check_lines(text)
                ok = ok and not patchsets.bad_dial_lines(text)   # the generator would stop at the file's #dial lines
                infos = {info.name: info for info in patchsets.parse(text)}
                guests.append((ok, bad, infos, sets, patchsets.declared_dials(text), patchsets.path_key(path)))
            else:
                for cs in sets:   # ours claim first; two of ours clashing is for patchsets.collect to say
                    names.setdefault(cs.name, mod.id)
                    envs.setdefault(cs.env, mod.id)
                for dial in patchsets.declared_dials(text):   # every #dial line of ours reaches the generator
                    dial_names.setdefault(dial, patchsets.path_key(path))
            rows += sets
    supported = None
    for cs in rows:   # a site loading a dial needs a runtime whose generator reads dial words (mod/code-menu)
        if cs.problem is None and any(patchsets.dial_word(w) for *_, words in cs.sites for w in words):
            supported = dials_supported(settings) if supported is None else supported
            if not supported:
                cs.problem = "runtime"
    failed = state["failed"]
    for ok, bad, infos, sets, declared, file_key in guests:
        for cs in sets:
            needs = [d["name"] for d in cs.dials if d.get("name") in declared]
            if cs.problem is not None:
                pass
            elif not ok or cs.name in bad:
                cs.problem = "lines"
            elif any(module not in MODULES for module, *_ in cs.sites):
                cs.problem = "module"
            elif infos[cs.name].mtsm_words:
                cs.problem = "mtsm"
            elif cs.name in names or cs.env in envs \
                    or any(dial_names.get(d, file_key) != file_key for d in needs):
                cs.problem = "taken"
            elif cs.name in failed.get(cs.file_hash, {}):
                cs.problem, cs.detail = "failed", failed[cs.file_hash][cs.name]
            if cs.problem is None:
                names[cs.name] = cs.mod_id
                envs[cs.env] = cs.mod_id
                for d in needs:
                    dial_names[d] = file_key
    _check_versions(settings, rows, [] if builtin is None else
                    [(m, o) for info in patchsets.parse(builtin.read()) for m, o, *_ in info.sites])
    return rows


def guest_files(settings: Settings, all_mods) -> set[str]:
    """patchsets.path_key of every guest file (a code folder's, or any of someone else's mod)."""
    state = load_state(settings)
    return {patchsets.path_key(path) for mod in all_mods for path, _o, _l, guest in _files(mod, state) if guest}


def build_filter(settings: Settings, all_mods, sets, selected) -> tuple[dict, dict]:
    """(drop, only) for patchsets.collect / combine: our own files lose their left-out sets; a guest file keeps
    only its sets that are in the build (no problem, mod on, switched on), and none at all when none is."""
    state = load_state(settings)
    drop: dict[str, set] = {}
    only: dict[str, set] = {k: set() for k in guest_files(settings, all_mods)}
    for cs in sets:
        key = patchsets.path_key(cs.file)
        if key in only:
            if is_on(cs, cs.mod_id in selected, state) or _kept_built(cs, selected, state):
                only[key].add(cs.name)
        elif cs.problem is not None:
            drop.setdefault(key, set()).add(cs.name)
    return drop, only


def _kept_built(cs: CodeSet, selected, state: dict) -> bool:
    """A guest set the game's list switched off: built (off) until the player switches it on CODE MODS."""
    return cs.problem is None and cs.mod_id in selected and cs.key in state.get("game_off", ())


def in_build(cs: CodeSet, selected, state: dict) -> bool:
    return cs.problem is None and (not cs.guest or is_on(cs, cs.mod_id in selected, state)
                                   or _kept_built(cs, selected, state))


def built_mods(settings: Settings, all_mods, selected, sets=None) -> set[str]:
    """Ids of the switched-on mods with a set in the build."""
    sets = plan(settings, all_mods) if sets is None else sets
    state = load_state(settings)
    return {cs.mod_id for cs in sets if cs.mod_id in selected and in_build(cs, selected, state)}


def culprit(sets, candidates, selected, state: dict) -> "CodeSet | None":
    """The guest set in the build (in_build: a switched-off one sharing an address is never blamed) a generator
    error points at (patchsets.blame), or None (then it is not a guest set's fault, or it can't be told)."""
    for path, name, module, offset in candidates:
        for cs in sets:
            if not cs.guest or not in_build(cs, selected, state):
                continue
            if name is not None and cs.name == name and Path(path) == cs.file:
                return cs
            if module is not None and any(m == module and o == offset for m, o, *_ in cs.sites):
                return cs
    return None


def row_text(cs: CodeSet) -> str:
    """The version-check line of a set's row."""
    if cs.problem == "failed":
        if cs.detail == UNTRACED:
            return REASONS["untraced"]
        return f"It did not build: {cs.detail}" if cs.detail else REASONS["failed"]
    if cs.problem == "version" and cs.searched:
        return LOST
    if cs.problem is not None:
        return REASONS[cs.problem]
    if not cs.sites:
        if cs.data:
            return DATA_ONLY
        return RUNTIME_ONLY if cs.runtime else NO_CODE
    if cs.moved:
        return MOVED
    return FITS if cs.checked else NOT_CHECKED


QUIET = (FITS, DATA_ONLY, RUNTIME_ONLY)   # nothing is wrong: CODE MODS shows no line for these


def row_note(cs: CodeSet) -> str | None:
    """The version-check line CODE MODS shows under a set: row_text, or None when nothing is wrong (it fits, or it
    needs no code lines of its own)."""
    text = row_text(cs)
    return None if text in QUIET else text


ACRONYMS = {"ai", "bb", "cpu", "dh", "era", "ev", "fps", "hr", "hrs", "id", "mlb", "mph", "ovr", "pci", "rbi", "rtts",
            "ui", "xp"}
_WORD_SPLIT = re.compile(r"[_\-\s]+|(?<=[a-z0-9])(?=[A-Z])")


def readable_name(name: str) -> str:
    """A set's name as CODE MODS shows it: PITCH_JITTER -> "Pitch jitter", auto_pci -> "Auto PCI" (the format has no
    label of its own for a set, so its name is made readable)."""
    words = [w for w in _WORD_SPLIT.split(str(name)) if w]
    if not words:
        return str(name)
    words = [w.upper() if w.lower() in ACRONYMS else w.lower() for w in words]
    words[0] = words[0][:1].upper() + words[0][1:]
    return " ".join(words)


FIXABLE = ("taken", "runtime")   # left out only until the other mod goes or the mods runtime is updated


def cant_run_mods(sets, all_mods) -> set[str]:
    """Ids of the mods that are only code mods, every one of them left out of the build for good (CodeSet.problem:
    words only Mod the Show Manager's own code understands, made for another game version and not found in this one,
    lines the builder can't read, ...; not FIXABLE). Switching such a mod on would change nothing, so MODS and HOME
    offer no switch, and Play, ALL ON and REMOVE SWITCHED-OFF MODS treat it as having none. A mod that also has
    game files, a runtime branch, a server, its own profile or code_settings (a preset) keeps its switch."""
    by_mod: dict[str, list] = {}
    for cs in sets:
        by_mod.setdefault(cs.mod_id, []).append(cs)
    out = set()
    for mod in all_mods:
        mine = by_mod.get(mod.id)
        if not mine or any(cs.problem is None or cs.problem in FIXABLE for cs in mine):
            continue
        if mod.has_files or getattr(mod, "runtime", None) or getattr(mod, "server", None) \
                or getattr(mod, "profile", None) == "own":
            continue
        folder = getattr(mod, "folder", None)
        if folder is not None and _code_settings(Path(folder) / "mod.json") is not None:
            continue
        out.add(mod.id)
    return out


def cant_run_ids(settings: Settings, all_mods, builtin: "patchsets.Builtin | None" = None) -> set[str]:
    """cant_run_mods of a fresh plan; none when one of our own patch files can't be read (Play says so itself)."""
    try:
        return cant_run_mods(plan(settings, all_mods, builtin), all_mods)
    except (patchsets.PatchSetError, OSError):
        return set()


def description(cs: CodeSet) -> str:
    """The line under a set's name: its own `#:` description, else the first sentence of its mod's."""
    return cs.description or cs.mod_note


NOTES_FILE = Path(__file__).with_name("codenotes.json")
_notes_cache: dict | None = None


def code_notes() -> dict:
    """app/codenotes.json: {"<mod id>/<set>": one or two plain sentences} for our published mods' sets that have no
    `#:` line of their own (their folders stay as published). {} when it can't be read."""
    global _notes_cache
    if _notes_cache is None:
        try:
            data = json.loads(NOTES_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        _notes_cache = {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)} \
            if isinstance(data, dict) else {}
    return _notes_cache


def screen_description(cs: CodeSet, notes: dict | None = None) -> str:
    """What CODE MODS shows under a set's name: its own `#:` line, else the manager's note for it (our own sets
    only, code_notes), else nothing."""
    if cs.description:
        return cs.description
    if cs.guest:
        return ""
    return (code_notes() if notes is None else notes).get(cs.key, "")


def default_on(cs: CodeSet) -> bool:
    """Without a stored switch: guest sets start off; our own start on, or as their `set` line says when their mod
    asks for that (mod.json "set_defaults": the Arcade mod, whose sets a player picks one by one)."""
    if cs.guest or cs.kept_off:
        return False
    return cs.default == 1 if cs.use_default else True


def is_on(cs: CodeSet, mod_on: bool, state: dict) -> bool:
    """Whether the set runs: its mod is on, it is not left out, and its switch (or its default) is on."""
    if not mod_on or cs.problem is not None or cs.kept_off:
        return False
    preset = state.get("preset", {}).get("sets", {}).get(cs.key)
    if preset is not None:
        return preset
    stored = state["sets"].get(cs.key)
    return default_on(cs) if stored is None else bool(stored)


def site_clash(settings: Settings, all_mods, selected, sets=None) -> str | None:
    """Why Play must stop when two of our own mods, both switched on, have switched-on sets that change the same
    instruction (module and offset): the build runs only the first set of a patched word, so one mod would
    silently lose. None when there is no such pair. Two sets of one mod may share a word (the mod orders them)."""
    sets = plan(settings, all_mods) if sets is None else sets
    state, names = load_state(settings), {m.id: m.name for m in all_mods}
    owner: dict[tuple[str, int], CodeSet] = {}
    for cs in sets:
        if cs.guest or cs.mod_id == patchsets.BUILTIN or not is_on(cs, cs.mod_id in selected, state):
            continue
        for module, offset, *_ in cs.sites:
            first = owner.setdefault((module, offset), cs)
            if first.mod_id != cs.mod_id:
                return (f"{names.get(first.mod_id, first.mod_id)} and {names.get(cs.mod_id, cs.mod_id)} both "
                        f"change the same part of the game's code ({_shown(first)}; {_shown(cs)}); switch one of "
                        f"them off.")
    return None


def _shown(cs: CodeSet) -> str:
    """A set as a player knows it from CODE MODS: its line in quotes, else its name."""
    return f'"{cs.description}"' if cs.description else cs.name


def env_values(settings: Settings, all_mods, selected, sets=None) -> dict[str, str]:
    """{switch: "1" or "0"} for every set of every mod (is_on: the sets in the build that run). A left-out set
    never sets a switch a set in the build owns."""
    sets = plan(settings, all_mods) if sets is None else sets
    state, out = load_state(settings), {}
    for cs in sets:
        if not cs.env:
            continue
        if cs.problem is not None:
            out.setdefault(cs.env, "0")
        else:
            out[cs.env] = "1" if is_on(cs, cs.mod_id in selected, state) else "0"
    return out


def switched_off(cs_sets, selected, state: dict) -> set[str]:
    """The switches of the sets that the player (or a preset) turned off while their mod is on. They win over the mod's
    own "env_on", which names every switch of the mod: without this, turning off one set of it changed nothing."""
    preset = state.get("preset", {}).get("sets", {})
    return {cs.env for cs in cs_sets if cs.env and cs.mod_id in selected and cs.problem is None
            and preset.get(cs.key, state["sets"].get(cs.key)) is False}


# ---- Start-up Switches ----------------------------------------------------------------------------------------
STARTUP_REL = "BOOT/CONFIG_MAIN_USER.TXT"
_MAY_DO_NOTHING = "Developer switch; it may do nothing."
STARTUP_SWITCHES = [
    ("NoTips", "Meant to hide the tips on loading screens."),
    ("FastLoad", "Meant to make loading quicker."),
    ("NoWarmup", "Meant to skip the warm-up before a game."),
    ("NoCrowd", "Meant to leave the crowd out of the stands."),
    ("NoDOF", "Meant to stop the game blurring things far away."),
    ("CatcherView", "Meant to start games in the view from behind the catcher."),
    ("DisableJumboBink", "Meant to stop the videos on the stadium's big screen."),
    ("UnlockedEquipment", "Meant to unlock all equipment."),
    ("AIvAI", "Meant to let the computer play both teams."),
    ("Tutorial", "Meant to start the tutorial."),
    ("FastPlay", _MAY_DO_NOTHING),
    ("NoIdle", _MAY_DO_NOTHING),
    ("DisableUIElem", _MAY_DO_NOTHING),
    ("Pregame", _MAY_DO_NOTHING),
    ("TestStorylines", _MAY_DO_NOTHING),
    ("GetStadiumData", _MAY_DO_NOTHING),
    ("OpenBetaDemo", _MAY_DO_NOTHING),
    ("No_Trophy", _MAY_DO_NOTHING),
    ("NewDevice", _MAY_DO_NOTHING),
    ("ForcePlayGo", _MAY_DO_NOTHING),
    ("Mobile", "Meant for the phone version; the game may not work with it."),
    ("GameOnly", "Starts straight into a game from a file this game doesn't have, so the game may not start."),
    ("HRDerbyOnly", "Starts straight into a Home Run Derby from a file this game doesn't have, so the game may "
                    "not start."),
    ("TrainOnly", "Starts straight into practice from a file this game doesn't have, so the game may not start."),
    ("Disable_Compression", "Developer switch; leave it off, as it may change how your saves are stored."),
    ("Savedata_Compression_Test", "Developer switch; leave it off, as it may change how your saves are stored."),
]
KNOWN_STARTUP = {name for name, _ in STARTUP_SWITCHES}
STARTUP_HEAD = ("# Start-up switches from Show Mod Manager (CODE MODS, Developer box).\n"
                "# Untick them there; the manager takes this file out when none is ticked.\n")


def set_startup(settings: Settings, name: str, on: bool) -> None:
    if name not in KNOWN_STARTUP:
        raise CodeModError(f"There is no start-up switch called {name!r}.")
    state = load_state(settings)
    ticked = [n for n in state["startup"] if n != name] + ([name] if on else [])
    state["startup"] = [n for n, _ in STARTUP_SWITCHES if n in ticked]
    _save(settings, state)


def startup_names(settings: Settings) -> list[str]:
    return [n for n in load_state(settings)["startup"] if n in KNOWN_STARTUP]


def startup_text(names) -> str:
    return STARTUP_HEAD + "".join(f"{n}\n" for n in names)


def startup_file(settings: Settings) -> Path | None:
    """The file the game gets as BOOT/CONFIG_MAIN_USER.TXT (state\\startup\\, rewritten when the ticks
    changed), or None when no switch is ticked or SETTINGS' Developer tools is off (the ticks are kept for later)."""
    if not getattr(settings, "developer_tools", False):
        return None
    names = startup_names(settings)
    if not names:
        return None
    path = Path(settings.state) / "startup" / "CONFIG_MAIN_USER.TXT"
    data = startup_text(names).encode("utf-8")
    try:
        same = path.read_bytes() == data
    except OSError:
        same = False
    if not same:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
    return path


# ---- My Code Mods ---------------------------------------------------------------------------------------------
ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def my_code_mods(settings: Settings) -> Path:
    """The "My Code Mods" mod folder with its code folder, made when missing; returns the code folder."""
    folder = Path(settings.mods) / MY_CODE_MODS
    code = folder / "code"
    code.mkdir(parents=True, exist_ok=True)
    manifest = folder / "mod.json"
    if not manifest.is_file():
        write_json_atomic(manifest, {"name": MY_CODE_MODS, "author": "", "version": "1", "code": "code",
                                     "description": "Code mods you added from a file or started yourself."})
    return code


def _free(code: Path, name: str) -> Path:
    stem, suffix = name[:-len(patchsets.PATCH_SUFFIX)], patchsets.PATCH_SUFFIX
    path, n = code / name, 1
    while path.exists():
        n += 1
        path = code / f"{stem} ({n}){suffix}"
    return path


def add_patch(settings: Settings, file_name: str, text: str) -> Path:
    """Save a .patch file someone sent into My Code Mods' code folder (renamed when the name is taken) and
    record it as added from a file. CodeModError when it is not a patch file with at least one set."""
    name = ILLEGAL.sub("", str(file_name).replace("\\", "/").rsplit("/", 1)[-1]).strip(" .")
    if not name.lower().endswith(patchsets.PATCH_SUFFIX) or len(name) <= len(patchsets.PATCH_SUFFIX):
        raise CodeModError("Only a .patch file can be added as a code mod.")
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_PATCH_BYTES or "\x00" in text:
        raise CodeModError(f"{name} is not a code mod file (it is not text, or it is over 1 MB).")
    if not patchsets.parse(text):
        raise CodeModError(f"{name} has no code mod in it (no set line), so it was not added.")
    name = name[:-len(patchsets.PATCH_SUFFIX)] + patchsets.PATCH_SUFFIX
    path = _free(my_code_mods(settings), name)
    path.write_text(text, encoding="utf-8", newline="")
    state = load_state(settings)
    if path.name not in state["imported_files"]:
        state["imported_files"].append(path.name)
        _save(settings, state)
    return path


STARTER = """\
# A code mod of your own. Show Mod Manager reads every .patch file in this folder.
#
# A code mod changes instructions in the game's code (game/exefs/main or sdk) when the manager builds the game.
# Nothing in this file runs until you take the "# " off the example lines below and switch the code mod on
# under CODE MODS (the build then takes a few minutes, once).
#
# The lines:
#   set  <name> <SWITCH> <default>
#       One code mod with its own switch on the CODE MODS screen. <SWITCH> is the name of the setting the game
#       reads at start (letters, digits and _); <default> is 0 or 1 and only counts when the game starts
#       without the manager.
#   site <name> <module> <offset> <original> <new word> [<new word> ...]
#       Puts one or more instructions in place of one. <module> names main or sdk, <offset> gives the
#       place of the instruction in that module (hex), <original> is the instruction word there now (hex; the manager
#       leaves the code mod out when your game has a different word there), and the new words are ARM64
#       instructions (hex). Only the last new word may branch, and the new words must leave the CPU's flags as
#       the original did.
#   #group <Heading>     the code mods below it are listed under that heading
#   #: <name>: <text>    the sentence shown under the code mod's switch
#   #tag <name>: <Tag>   a short mark beside its name, like Experimental
#
# An example that changes nothing: it puts the instruction back in its own place, so you can check that your
# offset and word are right. Replace 0 and d503201f with an offset and the word your game has there.
#
# #group My Mods
# #: my_first: Checks that my first code mod builds.
# set  my_first  MLB_MY_FIRST  0
# site my_first  main  0  d503201f  d503201f
"""


def start_own(settings: Settings) -> Path:
    """A new commented starter file in My Code Mods' code folder (never over an existing file)."""
    path = _free(my_code_mods(settings), "my-code-mod.patch")
    path.write_text(STARTER, encoding="utf-8")
    return path


# ---- dials and codemods.cfg (the runtime's in-game list, mod/code-menu) --------------------------------------------
CFG = "codemods.cfg"            # beside mlb.exe: the switches and dials the game starts with and its list saves
RUNS = "codemods-runs.txt"      # beside mlb.exe: how often each set's code ran (runtime/mlb/codemods.c)
CFG_HEAD = "# Code mods: the switches and dials. Written by Show Mod Manager and by the game's code mod list (F4).\n"


def _range(dial: dict) -> tuple[float, float, float, float] | None:
    """(start, lowest, highest, step) of a declared dial, None for one without its #dial line."""
    try:
        values = tuple(float(dial[k]) for k in ("start", "low", "high", "step"))
    except (KeyError, TypeError, ValueError):
        return None
    return values if all(math.isfinite(v) for v in values) and values[1] <= values[2] else None


def _clamp(value: float, r) -> float:
    return min(max(value, r[1]), r[2])


def dial_value(dial: dict, mod_id: str, state: dict) -> float:
    """The dial's number: the stored one (kept in its range), else its start."""
    r = _range(dial)
    if r is None:
        return 0.0
    key = f"{mod_id}/{dial['name']}"
    stored = state.get("preset", {}).get("dials", {}).get(key, state.get("dials", {}).get(key))
    return _clamp(stored if stored is not None else r[0], r)


def _dials_of(sets, mod_id: str | None = None) -> dict:
    """{dial name: (mod id, dial)} of the declared dials of these sets (the first set wins)."""
    out = {}
    for cs in sets:
        if mod_id is not None and cs.mod_id != mod_id:
            continue
        for d in cs.dials:
            if _range(d) is not None:
                out.setdefault(d["name"], (cs.mod_id, d))
    return out


def set_dial(settings: Settings, all_mods, mod_id: str, name: str, value) -> float:
    """Store a dial's number (kept between its lowest and highest); the number stored. CodeModError for a dial the
    mod doesn't have or a value that is not a number."""
    found = _dials_of(plan(settings, all_mods), mod_id).get(name)
    if found is None:
        raise CodeModError(f"There is no dial called {name!r}.")
    if type(value) not in (int, float) or not math.isfinite(value):
        raise CodeModError("A dial takes a number.")
    v = _clamp(float(value), _range(found[1]))
    state = load_state(settings)
    state["dials"][f"{mod_id}/{name}"] = v
    _save(settings, state)
    return v


def _ours(cs: CodeSet) -> bool:
    return not cs.guest and cs.mod_id != patchsets.BUILTIN


def _built(settings: Settings, all_mods, selected, sets):
    """(the sets the in-game list gets: in the build, of a switched-on mod; the state). A set of our own that changes
    a word a switched-on set of another of our mods changes is left out: Play refuses both on (site_clash), and
    switched on in the game it would do nothing, since the build runs only the first set of a patched word."""
    state = load_state(settings)
    sets = plan(settings, all_mods) if sets is None else sets
    built = [cs for cs in sets if cs.mod_id in selected and in_build(cs, selected, state)]
    taken: dict[tuple[str, int], set[str]] = {}   # word: the ids of our mods with a switched-on set there
    for cs in built:
        if _ours(cs) and is_on(cs, True, state):
            for module, offset, *_ in cs.sites:
                taken.setdefault((module, offset), set()).add(cs.mod_id)

    def clashes(cs: CodeSet) -> bool:
        return _ours(cs) and any(taken.get((m, o), set()) - {cs.mod_id} for m, o, *_ in cs.sites)
    return [cs for cs in built if not clashes(cs)], state


def cfg_text(settings: Settings, all_mods, selected, sets=None, env=None) -> str:
    """codemods.cfg for a game: `<set>=0|1` for each set the in-game list shows, then `dial.<dial>=<number>`. With
    `env` (the game's launch environment) a set's row is what its switch there says, so the file and the game agree."""
    built, state = _built(settings, all_mods, set(selected), sets)

    def on(cs):
        if env is not None and cs.env in env:
            return env[cs.env] != "0"
        return is_on(cs, True, state)
    lines = [f"{cs.name}={1 if on(cs) else 0}\n" for cs in built]
    lines += [f"dial.{name}={dial_value(d, mod_id, state)!r}\n" for name, (mod_id, d) in _dials_of(built).items()]
    return CFG_HEAD + "".join(lines)


def write_cfg(folder, text: str) -> Path:
    """codemods.cfg into the exe's folder (a temp file, then os.replace)."""
    path = Path(folder) / CFG
    tmp = path.with_name(path.name + ".manager.tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    return path


def _cfg_lines(folder=None, text=None) -> list[tuple[str, str]]:
    if text is None:
        try:
            text = (Path(folder) / CFG).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;" or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out.append((key.strip(), value.strip()))
    return out


def read_back(settings: Settings, all_mods, selected, folder, sets=None, written: str | None = None) -> list[str]:
    """Take what the game's code mod list saved in codemods.cfg into the switches and dials; the changes, in plain
    words. Names the game could not have shown (a set not in the build, a mod that is off) are ignored, and so is a
    row still as the manager wrote it (`written`, the file's text at launch: a switch a mod's env set is not the
    player's choice). A guest set the list switched off stays built, off, until it is switched on CODE MODS."""
    built, state = _built(settings, all_mods, set(selected), sets)
    by_name = {cs.name: cs for cs in built}
    dials = _dials_of(built)
    as_written = dict(_cfg_lines(text=written)) if written is not None else {}
    changes = []
    for key, value in _cfg_lines(folder):
        if as_written.get(key) == value:
            continue
        if key.startswith("dial."):
            found = dials.get(key[5:])
            try:
                v = float(value)
            except ValueError:
                continue
            if found is None or not math.isfinite(v):
                continue
            mod_id, d = found
            v = _clamp(v, _range(d))
            if abs(v - dial_value(d, mod_id, state)) > 1e-6 * max(1.0, abs(v)):
                state["dials"][f"{mod_id}/{d['name']}"] = v
                changes.append(f"{d['name']}'s dial {v:g}")
        elif key in by_name and value in ("0", "1"):
            cs, want = by_name[key], value == "1"
            if is_on(cs, True, state) != want:
                state["sets"][cs.key] = want
                changes.append(f"{cs.name} {'on' if want else 'off'}")
            kept = [k for k in state["game_off"] if k != cs.key] + ([cs.key] if cs.guest and not want else [])
            if kept != state["game_off"]:
                state["game_off"] = kept
                if not changes or not changes[-1].startswith(cs.name + " "):
                    changes.append(f"{cs.name} {'on' if want else 'off'}")
    if changes:
        _save(settings, state)
    return changes


def _dials_supported(settings: Settings) -> bool:
    """Whether the runtime the build uses has dial words (Fastball branch mod/code-menu): in player mode the
    runtime's recomp/patches.py (laid over the setup's) defines dial_word; in dev mode the source clone has the
    branch, or the build worktree's recomp/patches.py has it already."""
    marker = "def dial_word("

    def has(path) -> bool:
        try:
            return marker in Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
    if config.mode(settings) == "player":
        return has(Path(settings.runtime_dir) / "recomp" / "patches.py")
    git = Path(settings.recomp) / ".git"
    ref = "refs/heads/mod/code-menu"
    if (git / ref).is_file():
        return True
    try:
        if any(line.split()[-1:] == [ref] for line in (git / "packed-refs").read_text(errors="replace").splitlines()):
            return True
    except OSError:
        pass
    return settings.build_wt is not None and has(Path(settings.build_wt) / "recomp" / "patches.py")


dials_supported = _dials_supported   # replaced in tests
