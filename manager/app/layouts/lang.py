"""The words beside a screen layout (`<name>.LANG_EN`): fixed words and live text.

Header: u64 offset of the fixed table, u64 offset of the live table, u32 fixed count, u32 live count. A fixed row is
(id u32, 0, string offset u64); a live row (id u64, string offset u64, bindings offset u64), a binding (token list
offset u64, u64 holding the token count in its low 16 bits and how many bindings follow above that). Strings are
UTF-8, NUL-ended; live strings carry `^d0^ ^d1^` slots, one per binding in order, and marks: `^n^` a new line,
`^sNN^` size, `^fNN^` font, `^cN^` colour, `^bN^` a button picture. A text box's +0x4C names its row.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field

_MARK = re.compile(r"\^([a-z])(\d*)\^")
_MAX_ROWS = 100_000


@dataclass
class Text:
    fixed: dict = field(default_factory=dict)    # id -> string
    live: dict = field(default_factory=dict)     # id -> (string, [token list per ^dN^])


def _cstr(data: bytes, at: int) -> str | None:
    if not 0 <= at < len(data):
        return None
    end = data.find(b"\0", at, at + 4096)
    if end < 0:
        return None
    return data[at:end].decode("utf-8", errors="replace")


def read(data: bytes) -> Text:
    """The file's words; an unreadable file reads as no words (the sandbox then draws empty text boxes)."""
    out = Text()
    n = len(data)
    if n < 0x18:
        return out
    t1, t2, c1, c2 = struct.unpack_from("<QQII", data, 0)
    if c1 > _MAX_ROWS or c2 > _MAX_ROWS or t1 + 16 * c1 > n or t2 + 24 * c2 > n:
        return out
    for i in range(c1):
        id_, _z, at = struct.unpack_from("<IIQ", data, t1 + 16 * i)
        s = _cstr(data, at)
        if s is not None:
            out.fixed[id_] = s
    for i in range(c2):
        id_, at, binds = struct.unpack_from("<QQQ", data, t2 + 24 * i)
        s = _cstr(data, at)
        if s is None:
            continue
        lists = []
        if binds and binds + 16 <= n:
            total = 1 + min(struct.unpack_from("<Q", data, binds + 8)[0] >> 16 & 0xFFFF, 31)
            for k in range(total):
                at2 = binds + 16 * k
                if at2 + 16 > n:
                    break
                toks_at, word = struct.unpack_from("<QQ", data, at2)
                count = word & 0xFFFF
                if count > 256 or toks_at + 4 * count > n:
                    lists.append([])
                    continue
                lists.append(list(struct.unpack_from(f"<{count}I", data, toks_at)))
        out.live[id_ & 0xFFFFFFFF] = (s, lists)
    return out


def fill(text: str, values: list) -> str:
    """A live string with its ^dN^ slots filled (missing values left empty), marks taken out, ^n^ a new line."""
    def sub(m):
        kind, num = m.group(1), m.group(2)
        if kind == "d" and num:
            i = int(num)
            v = values[i] if i < len(values) else None
            return "" if v is None else str(v)
        if kind == "n":
            return "\n"
        return ""
    return _MARK.sub(sub, text)


def plain(text: str) -> str:
    """A fixed string as it reads: marks taken out, ^n^ a new line."""
    return fill(text, [])


# ---- adding words (designs) ------------------------------------------------------------------------------------------

class LangError(ValueError):
    """A .LANG_EN that can't take new words: a plain sentence."""


def _rows(data: bytes):
    """(fixed rows [(id u32, extra u32, string)], live rows [(id u64, string, [(tokens, word)])]) of a whole file;
    LangError when any part of it doesn't read."""
    bad = LangError("The words file beside this screen layout can't be read, so nothing was changed.")
    n = len(data)
    if n < 0x20:
        raise bad
    t1, t2, c1, c2 = struct.unpack_from("<QQII", data, 0)
    if c1 > _MAX_ROWS or c2 > _MAX_ROWS or t1 + 16 * c1 > n or t2 + 24 * c2 > n:
        raise bad
    fixed, live = [], []
    for i in range(c1):
        id_, extra, at = struct.unpack_from("<IIQ", data, t1 + 16 * i)
        s = _raw(data, at)
        if s is None:
            raise bad
        fixed.append((id_, extra, s))
    for i in range(c2):
        id_, at, binds = struct.unpack_from("<QQQ", data, t2 + 24 * i)
        s = _raw(data, at)
        if s is None:
            raise bad
        lists = []
        if binds:
            if binds + 16 > n:
                raise bad
            total = 1 + (struct.unpack_from("<Q", data, binds + 8)[0] >> 16 & 0xFFFF)
            if total > 64:
                raise bad
            for k in range(total):
                at2 = binds + 16 * k
                if at2 + 16 > n:
                    raise bad
                toks_at, word = struct.unpack_from("<QQ", data, at2)
                count = word & 0xFFFF
                if count > 256 or toks_at + 4 * count > n:
                    raise bad
                lists.append((list(struct.unpack_from(f"<{count}I", data, toks_at)), word))
        live.append((id_, s, lists))
    return fixed, live


def _raw(data: bytes, at: int) -> bytes | None:
    if not 0 <= at < len(data):
        return None
    end = data.find(b"\0", at, at + 65536)
    return None if end < 0 else data[at:end]


def ids(data: bytes) -> set[int]:
    """Every row id (fixed and live, low 32 bits) of a whole file; empty when it doesn't read."""
    try:
        fixed, live = _rows(data)
    except LangError:
        return set()
    return {r[0] for r in fixed} | {r[0] & 0xFFFFFFFF for r in live}


def add_rows(data: bytes, fixed: dict[int, str], live: dict[int, tuple[str, list[list[int]]]]) -> bytes:
    """The file with new fixed rows {id: text} and live rows {id: (text with ^dN^, [token list per slot])} added,
    every table kept sorted by id; laid out the game's way (header, fixed rows, live rows, bindings, token lists,
    strings; each token list starting 8-aligned), so with nothing to add the game's own files come back byte for byte. LangError when an id is taken."""
    old_fixed, old_live = _rows(data)
    taken = {r[0] for r in old_fixed} | {r[0] & 0xFFFFFFFF for r in old_live}
    for i in list(fixed) + list(live):
        if i in taken or not 0 < i <= 0xFFFFFFFF:
            raise LangError("A design's words clash with words the game already has, so nothing was changed.")
    rows1 = sorted(old_fixed + [(i, 0, t.encode("utf-8")) for i, t in fixed.items()], key=lambda r: r[0])
    rows2 = sorted(old_live + [(i, t.encode("utf-8"),
                                [(toks, len(toks) | ((len(lists) - 1 - k) << 16)) for k, toks in enumerate(lists)])
                               for i, (t, lists) in live.items()], key=lambda r: r[0] & 0xFFFFFFFF)
    head = 0x20
    t1 = head
    t2 = t1 + 16 * len(rows1)
    binds_at = t2 + 24 * len(rows2)
    nbinds = sum(len(r[2]) for r in rows2)
    toks_at = binds_at + 16 * nbinds
    starts, t = [], toks_at          # each token list starts 8-aligned; the strings follow the last one at once
    for r in rows2:
        for toks, _w in r[2]:
            t = (t + 7) // 8 * 8
            starts.append(t)
            t += 4 * len(toks)
    strings_at = t
    strings = bytearray()
    where: dict[bytes, int] = {}

    def string(s: bytes) -> int:
        if s not in where:
            where[s] = strings_at + len(strings)
            strings.extend(s + b"\0")
        return where[s]
    out = bytearray(strings_at)
    for k, (i, extra, s) in enumerate(rows1):
        struct.pack_into("<IIQ", out, t1 + 16 * k, i, extra, string(s))
    b, n = binds_at, 0
    for k, (i, s, lists) in enumerate(rows2):
        struct.pack_into("<QQQ", out, t2 + 24 * k, i, 0, b if lists else 0)
        for toks, word in lists:
            struct.pack_into("<QQ", out, b, starts[n], word)
            struct.pack_into(f"<{len(toks)}I", out, starts[n], *toks)
            b += 16
            n += 1
    for k, (i, s, lists) in enumerate(rows2):   # live strings after every fixed one, as the game lays them out
        struct.pack_into("<Q", out, t2 + 24 * k + 8, string(s))
    out += strings
    struct.pack_into("<QQIIII", out, 0, t1, t2, len(rows1), len(rows2), len(out), 2)
    return bytes(out)
