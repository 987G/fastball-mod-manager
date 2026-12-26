"""Code patch files (recomp/patches.py format), read only as far as the manager needs.

A mod's patch files are its "patches" file, then every *.patch file of its code folder (Mod the Show Manager's
layout) in name order. The manager reads `set <name> <env> <default>` lines (the run-time switches), the `site`
lines (for the version check) and the comment directives Mod the Show Manager's files carry (#group, #:, #tag, #dial,
#turns, #global); every other line kind (`spin`, `data`, `page`, kinds added later) is left to the merged worktree's
recomp/gen.py, which is the real validator. A file is never rejected here for a kind this module does not know.
"""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path


class PatchSetError(Exception):
    """A patch file that cannot be read, or two mods claiming one set name or switch;
    the message names the mod(s)."""


def _fields(raw: str) -> list[str]:
    return raw.split("#", 1)[0].split()


def read_sets(text: str) -> list[tuple[str, str, int | str]]:
    """[(name, env, default)] of the `set` lines, in file order. A default that is not
    a number is kept as text (gen.py reports it); a `set` line with the wrong number of
    fields is skipped (gen.py reports that too)."""
    sets = []
    for raw in text.splitlines():
        f = _fields(raw)
        if len(f) == 4 and f[0] == "set":
            try:
                default = int(f[3])
            except ValueError:
                default = f[3]
            sets.append((f[1], f[2], default))
    return sets


def read_text(mod) -> str:
    """The mod's patch file as text; PatchSetError naming the mod if unreadable."""
    return _read(mod, Path(mod.patches))


def _read(mod, path: Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise PatchSetError(f"mod {mod.id!r}: cannot read its patch file {path}: {err}") from err


PATCH_SUFFIX = ".patch"


def files_of(mod) -> list[Path]:
    """The mod's patch files: its "patches" file, then the *.patch files of its code folder by name."""
    out = [Path(mod.patches)] if mod.patches else []
    code = getattr(mod, "code", None)
    if code is not None and Path(code).is_dir():
        out += sorted((p for p in Path(code).iterdir()
                       if p.suffix.lower() == PATCH_SUFFIX and p.is_file()), key=lambda p: p.name)
    return out


def read_all(mod) -> list[tuple[Path, str]]:
    """[(path, text)] of every patch file of the mod; PatchSetError naming the mod and file."""
    return [(path, _read(mod, path)) for path in files_of(mod)]


HANDOFF_MASK, HANDOFF = 0xFFE0FFFF, 0xAA0003F0   # mov x16, x<n>: Mod the Show Manager's register hand-off


@dataclass
class SetInfo:
    """One `set` of a patch file with what its comment directives say about it."""
    name: str
    env: str
    default: int | str
    group: str | None = None
    description: str = ""
    tags: list = field(default_factory=list)
    dials: list = field(default_factory=list)       # {"name", "start", "low", "high", "step", "label"}, "turns"
    sites: list = field(default_factory=list)       # (module, offset, original, [replacement words])
    mtsm_words: list = field(default_factory=list)  # what only Mod the Show Manager's own C understands
    data: int = 0                                   # its data and page lines (numbers, not code)
    hooks: list = field(default_factory=list)       # (module, offset, original): calls of the runtime's C code


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"])")


def first_sentence(text: str) -> str:
    """The first sentence of a mod's description: what a set without its own `#:` line is shown with."""
    return _SENTENCE_END.split(" ".join(str(text or "").split()), 1)[0]


def mod_note(mod) -> str:
    """The line a set of this mod without its own description is shown with (CODE MODS and the in-game list): which
    mod it belongs to, kept short, since one mod may have a dozen such sets."""
    name = " ".join(str(getattr(mod, "name", "") or "").split())
    return f"Part of {name}." if name else ""


def _named(rest: str) -> tuple[str, str] | None:
    """"name: text" -> (name, text)."""
    name, sep, text = rest.partition(":")
    if not sep or len(name.split()) != 1:
        return None
    return name.strip(), text.strip()


def _hex(word: str) -> int | None:
    try:
        return int(word, 16)
    except ValueError:
        return None


_DIAL_WORD = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*):s([0-9]+)")
_DIAL_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DIAL_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")   # ASCII, as the generator


def dial_word(word: str) -> str | None:
    """The dial a `$<dial>:s<0-31>` word loads (the form the runtime's generator reads), else None."""
    m = _DIAL_WORD.fullmatch(word)
    return m.group(1) if m and int(m.group(2)) <= 31 else None


def _dial_fields(line: str) -> list[str] | None:
    """The fields after `#dial` of a stripped line (split as the generator splits them), None for another line."""
    word, _, rest = line.partition(" ")
    return rest.split(None, 5) if word == "#dial" else None


def _dial_ok(f: list[str]) -> bool:
    """Whether the runtime's generator takes these #dial fields (name start lowest highest step [label])."""
    if len(f) < 5 or not _DIAL_NAME.fullmatch(f[0]) or not all(_DIAL_NUMBER.fullmatch(v) for v in f[1:5]):
        return False
    start, low, high, step = (float(v) for v in f[1:5])
    if any(v != v or v in (float("inf"), float("-inf")) for v in (start, low, high, step)):
        return False
    return low <= start <= high and step > 0


def declared_dials(text: str) -> dict[str, list[str]]:
    """{dial: its #dial fields} of the file's well-formed #dial lines (the first of a name)."""
    out = {}
    for raw in text.splitlines():
        f = _dial_fields(raw.strip())
        if f is not None and _dial_ok(f):
            out.setdefault(f[0], f)
    return out


def bad_dial_lines(text: str) -> list[str]:
    """The #dial lines the runtime's generator would stop at: too few fields, a name that is not letters, digits and
    _, a number that is not one, not lowest <= start <= highest, a step not above 0, or a name declared again."""
    bad, seen = [], set()
    for raw in text.splitlines():
        line = raw.strip()
        f = _dial_fields(line)
        if f is None:
            continue
        if not _dial_ok(f) or (f and f[0] in seen):
            bad.append(line)
        if f:
            seen.add(f[0])
    return bad


def _mtsm_word(word: str, first: bool, dials=()) -> bool:
    """A word only Mod the Show Manager's own C understands: a dial word without its #dial line in the file (one with
    it is read by our runtime's generator, mod/code-menu), @page:xN, or a first word mov x16, xN."""
    if word.startswith("$"):
        return dial_word(word) not in dials
    if word.startswith("@page:"):
        return True
    value = _hex(word)
    return first and value is not None and value & HANDOFF_MASK == HANDOFF


def parse(text: str) -> list[SetInfo]:
    """Every set of a patch file in file order, with its group (the last #group above it), description
    (#: name: text), tags (#tag name: Tag), dials (#dial name start low high step label for a dial of
    its name; #turns set dial), sites, and the words that need Mod the Show Manager's own code
    ($dial:sN, @page:xN, a site starting with mov x16, xN, or #global: a #global line naming a set of
    the file marks that set, any other marks every set of the file)."""
    sets, by_name, group = [], {}, None
    notes, tags, dials, turns, sites, globals_, data_of, hooks = {}, {}, {}, [], [], [], [], []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#"):
            word, _, rest = line.partition(" ")
            rest = rest.strip()
            if line.startswith("#:"):
                found = _named(line[2:])
                if found:
                    notes[found[0]] = found[1]
            elif word == "#group":
                group = rest or None
            elif word == "#tag":
                found = _named(rest)
                if found and found[1]:
                    tags.setdefault(found[0], []).append(found[1])
            elif word == "#dial":
                f = rest.split(None, 5)
                if len(f) >= 5:
                    dials[f[0]] = {"name": f[0], "start": f[1], "low": f[2], "high": f[3], "step": f[4],
                                   "label": f[5] if len(f) > 5 else ""}
            elif word == "#turns":
                f = rest.split()
                if len(f) == 2:
                    turns.append((f[0], f[1]))
            elif word == "#global":
                globals_.append(rest.split()[0] if rest else None)
            continue
        f = _fields(raw)
        if len(f) == 4 and f[0] == "set":
            try:
                default = int(f[3])
            except ValueError:
                default = f[3]
            info = SetInfo(f[1], f[2], default, group)
            sets.append(info)
            by_name.setdefault(f[1], info)
        elif len(f) >= 6 and f[0] == "site":
            offset, original = _hex(f[3]), _hex(f[4])
            if offset is not None and original is not None:
                sites.append((f[1], (f[2], offset, original, f[5:])))
        elif len(f) >= 6 and f[0] == "hook":
            offset, original = _hex(f[3]), _hex(f[4])
            if offset is not None and original is not None:
                hooks.append((f[1], (f[2], offset, original)))
        elif len(f) >= 3 and f[0] in ("data", "page"):
            data_of.append(f[1])
    declared = declared_dials(text)
    loads: dict[str, list[str]] = {}
    for name, site in sites:
        info = by_name.get(name)
        if info is not None:
            info.sites.append(site)
            info.mtsm_words += [w for i, w in enumerate(site[3]) if _mtsm_word(w, i == 0, declared)]
            for w in site[3]:
                d = dial_word(w)
                if d in declared and d not in loads.setdefault(name, []):
                    loads[name].append(d)
    for info in sets:
        info.description = notes.get(info.name, "")
        info.data = data_of.count(info.name)
        info.hooks = [hook for name, hook in hooks if name == info.name]
        info.tags = list(tags.get(info.name, []))
        if info.name in dials:
            info.dials.append(dict(dials[info.name]))
    for set_name, dial in turns:
        info = by_name.get(set_name)
        if info is not None:
            info.dials.append(dict(dials.get(dial, {"name": dial}), turns=True))
    for set_name, used in loads.items():   # the dials a set's sites load, when not its own or turned already
        info = by_name[set_name]
        for dial in used:
            if dial in dials and all(d["name"] != dial for d in info.dials):
                info.dials.append(dict(dials[dial], loads=True))
    for target in globals_:
        for info in sets if target is None or target not in by_name else [by_name[target]]:
            if "#global" not in info.mtsm_words:
                info.mtsm_words.append("#global")
    return sets


BUILTIN = "built-in"  # the "mod" of the release's own patch sets (tools/data/patches-<version>.txt)


class Builtin:
    """The release's own patch file in the merged worktree: `path` on disk, `label` its
    path in the recomp tree (tools/data/patches-1.0.20.txt). It goes first in the combined
    file; the manager sets no switch for its sets, so their defaults stand."""

    def __init__(self, path: Path, label: str):
        self.path, self.label = Path(path), label

    def read(self) -> str:
        try:
            return self.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as err:
            raise PatchSetError(f"cannot read the built-in patch file {self.path}: {err}") from err


def path_key(path) -> str:
    """The key of a patch file in `drop` / `only` (collect, combine)."""
    return os.path.normcase(os.path.abspath(str(path)))


def _selected(all_mods, drop, only, moves=None):
    """(mod id, path, text) of every patch file of every mod as the build takes it: a file in `only`
    keeps only the set and site lines of the sets named there (and is skipped, never read, when none
    is named); a file in `drop` loses the set and site lines of the sets named there; any other file
    is taken as it is. A file in `moves` has those sites at their new offsets (_move)."""
    drop, only, moves = drop or {}, only or {}, moves or {}
    for mod in all_mods:
        for path in files_of(mod):
            key = path_key(path)
            if key in only:
                if not only[key]:
                    continue
                text = _keep(_read(mod, path), only[key])
            else:
                text = _drop(_read(mod, path), drop.get(key, ()))
            yield mod.id, path, _move(text, moves.get(key))


def _move(text: str, moved) -> str:
    """The text with each `site <set> <module> <offset>` named in `moved` ({(set, module, offset): new offset},
    codemods.moves) at its new offset; every other line as it is."""
    if not moved:
        return text
    out = []
    for line in text.splitlines(keepends=True):
        f = _fields(line)
        new = None
        if len(f) >= 4 and f[0] == "site" and _hex(f[3]) is not None:
            new = moved.get((f[1], f[2], _hex(f[3])))
        if new is None:
            out.append(line)
            continue
        code, hash_, comment = line.partition("#")
        end = "\n" if line.endswith("\n") else ""
        f[3] = f"{new:x}"
        out.append(" ".join(f) + (f"  #{comment.rstrip(chr(13) + chr(10))}" if hash_ else "") + end)
    return "".join(out)


def collect(all_mods, check: bool = True, builtin: Builtin | None = None, drop=None, only=None) -> list[dict]:
    """[{"mod", "name", "env", "default"}] for every set of the built-in file (mod
    "built-in", first) and every patch file of every mod (files_of), in mod order, as the
    build takes them (drop / only: _selected). With check, a set name or switch used by two
    mods, or by a mod and the built-in file, or a dial two mods declare (the generator takes one #dial line of a
    name), is a PatchSetError naming both."""
    out, names, envs, dials = [], {}, {}, {}
    sources = [(BUILTIN, builtin.read())] if builtin is not None else []
    sources += [(owner, text) for owner, _, text in _selected(all_mods, drop, only)]
    for owner, text in sources:
        for dial in declared_dials(text) if check else ():
            other = dials.setdefault(dial, owner)
            if other != owner:
                raise PatchSetError(f"mods {other!r} and {owner!r} both declare the code mod dial {dial!r}; one of "
                                    f"them must rename it")
        for name, env, default in read_sets(text):
            if check:
                for seen, key, what in ((names, name, "set name"), (envs, env, "switch")):
                    other = seen.get(key)
                    if other == BUILTIN and owner != BUILTIN:
                        raise PatchSetError(f"mod {owner!r} uses the code patch {what} {key!r}, which "
                                            f"the built-in patches ({builtin.label}) use already; "
                                            f"the mod must rename it")
                    if other is not None and other != owner:
                        raise PatchSetError(f"mods {other!r} and {owner!r} both use the code patch "
                                            f"{what} {key!r}; one of them must rename it")
                    seen.setdefault(key, owner)
            out.append({"mod": owner, "name": name, "env": env, "default": default})
    return out


def _drop(text: str, names) -> str:
    """The text without any line of the sets in `names` (the generator stops at a line of a set it does not know)."""
    if not names:
        return text
    return "".join(line for line in text.splitlines(keepends=True)
                   if not ((f := _fields(line)) and f[0] in ("set", "site", "hook", "data", "page") and len(f) > 1
                           and f[1] in names))


def _keep(text: str, names) -> str:
    """Only the comments and the `set` / `site` lines of the sets in `names`; a #dial line only when one of
    those sets needs the dial (named like it, #turns or a site loading it)."""
    needed = {d["name"] for info in parse(text) if info.name in names for d in info.dials}
    kept = []
    for line in text.splitlines(keepends=True):
        f = _fields(line)
        if f and not (f[0] in ("set", "site") and len(f) > 1 and f[1] in names):
            continue
        dial = _dial_fields(line.strip())
        if dial is not None and (not dial or dial[0] not in needed):
            continue
        kept.append(line)
    return "".join(kept)


def combine(all_mods, builtin: Builtin | None = None, drop=None,
            only=None, moves=None) -> tuple[str, list[tuple[str, Path, int, int]]]:
    """(text, spans): the built-in file first (after a `# --- built-in (<label>)` line),
    then every patch file of every mod (files_of) in mod order as the build takes it (drop /
    only: _selected; moves: sites built at a new offset), each after a `# --- <mod id>: <path>` line.
    spans are (mod id or "built-in", path, first line, last line) of each part in the combined text
    (1-based, header included). A set of a mod file without its own `#: <set>: <text>` line gets one after the
    file's own lines naming its mod ("Part of <mod>.", mod_note), so the in-game list (F4)
    describes it too; the file's own lines keep their numbers."""
    parts, spans, line = [], [], 1
    notes = {m.id: mod_note(m) for m in all_mods}
    sources = [(BUILTIN, builtin.path, f"# --- {BUILTIN} ({builtin.label})\n", builtin.read())
               ] if builtin is not None else []
    for owner, path, text in _selected(all_mods, drop, only, moves):
        sources.append((owner, path, f"# --- {owner}: {path}\n", text))
    for owner, path, header, text in sources:
        if text and not text.endswith("\n"):
            text += "\n"
        note = notes.get(owner) if owner != BUILTIN else None
        if note:
            text += "".join(f"#: {info.name}: {note}\n" for info in parse(text) if not info.description)
        part = header + text
        count = part.count("\n")
        parts.append(part)
        spans.append((owner, path, line, line + count - 1))
        line += count
    return "".join(parts), spans


_MOD_OFFSET = re.compile(r"\b([A-Za-z_]\w*)\+0x([0-9a-fA-F]+)")
_ABSOLUTE = re.compile(r"(?<![+\w])0x([0-9a-fA-F]+)")
_FILE_LINE = re.compile(r"patches\.txt:(\d+):")


def _has_address(text: str, module: str, offset: int) -> bool:
    """Whether a line of the patch file names `module` followed by `offset` (hex)."""
    for raw in text.splitlines():
        f = _fields(raw)
        if module not in f:
            continue
        for word in f[f.index(module) + 1:]:
            try:
                if int(word, 16) == offset:
                    return True
            except ValueError:
                continue
    return False


def locate(error: str, all_mods, spans, layout) -> str | None:
    """Best effort: which mod's patch file a generator error is about, from a line of the
    combined file, a `module+0xoffset` or an absolute address (mapped through layout.json
    entries {"name", "base", "size"}). None when nothing matches."""
    found = []

    def add(mod_id, path, where):
        text = (f"{where} is in the {BUILTIN} patch file {path}" if mod_id == BUILTIN else
                f"{where} is in mod {mod_id!r}'s patch file {path}")
        if text not in found:
            found.append(text)

    for m in _FILE_LINE.finditer(error):
        no = int(m.group(1))
        for mod_id, path, first, last in spans:
            if first <= no <= last:
                add(mod_id, path, f"line {no - first} of its part")
    wanted = [(m.group(1), int(m.group(2), 16)) for m in _MOD_OFFSET.finditer(error)]
    for m in _ABSOLUTE.finditer(error):
        address = int(m.group(1), 16)
        for entry in layout or []:
            try:
                base, size = int(entry["base"], 16), int(entry["size"], 16)
            except (KeyError, TypeError, ValueError):
                continue
            if base <= address < base + size:
                wanted.append((entry["name"], address - base))
    files = [(owner, path) for owner, path, _, _ in spans if owner == BUILTIN]
    files += [(mod.id, path) for mod in all_mods for path in files_of(mod)]
    for module, offset in wanted:
        for owner, path in files:
            try:
                text = Path(path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if _has_address(text, module, offset):
                add(owner, path, f"{module}+{offset:#x}")
    return "; ".join(found) or None


def _addresses(error: str, layout) -> list[tuple[str, int]]:
    """(module, offset) pairs an error names: `module+0xoffset`, or an absolute address inside a
    layout.json entry {"name", "base", "size"}."""
    out = [(m.group(1), int(m.group(2), 16)) for m in _MOD_OFFSET.finditer(error)]
    for m in _ABSOLUTE.finditer(error):
        address = int(m.group(1), 16)
        for entry in layout or []:
            try:
                base, size = int(entry["base"], 16), int(entry["size"], 16)
            except (KeyError, TypeError, ValueError):
                continue
            if base <= address < base + size:
                out.append((entry["name"], address - base))
    return out


def blame(error: str, text: str, spans, layout) -> list[tuple[Path | None, str | None, str | None, int | None]]:
    """What a generator error points at: (patch file, set name, None, None) for each line of the
    combined file it names that is a set or site line, then (None, None, module, offset) for each
    address it names."""
    out, lines = [], text.splitlines()
    for m in _FILE_LINE.finditer(error):
        no = int(m.group(1))
        f = _fields(lines[no - 1]) if 0 < no <= len(lines) else []
        if len(f) > 1 and f[0] in ("set", "site"):
            for owner, path, first, last in spans:
                if first <= no <= last and owner != BUILTIN:
                    out.append((path, f[1], None, None))
    out += [(None, None, module, offset) for module, offset in _addresses(error, layout)]
    return list(dict.fromkeys(out))
