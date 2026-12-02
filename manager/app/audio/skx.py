r"""The game's sound archives: <NAME>.SKX (the sounds) with <NAME>.TBL (one record per sample) and <NAME>.KEY (their
names and spoken lines); and .BNK banks' names.

.TBL ("STBL", little-endian): u32 record count at +8, u16 sector size at +0x18, then from 0x64 one 6-byte record per
sample: u32 value, u8 0, u8 type. Type 1 is a pause of `value` milliseconds, 0 a sample with no sound in this build,
0x0E / 0x4E a crowd-reaction script (not audio), anything else a clip. The values are not reliable offsets in the big
archives, so the clips are found in the .SKX itself: the first sector holds its "SKEX" header; from there each clip is
an XVAG whose own header says how long it is, and the next one starts at the following sector boundary. The n-th clip
record is the n-th XVAG.

.KEY (XML, windows-1252): <SAMPLEFILE value="<record>" [script="<spoken line>"]><name></SAMPLEFILE>; names are
Windows paths like "Players\Players\JUNIOR_01.wav" or "[TIMER DELAY] 250 milliseconds.TIMER_DELAY".
"""
import html
import re
import struct
from dataclasses import dataclass

from . import xvag

TABLE = 0x64
PAUSE, EMPTY = 1, 0
SCAN = 1 << 16
MISMATCH = ("This archive's list doesn't match its sounds, so some names may belong to other sounds; the sounds "
            "still play in their own order.")


class SkxError(Exception):
    """A plain sentence: why an archive can't be read."""


@dataclass
class Table:
    count: int
    sector: int
    records: list          # [(value, type)]


@dataclass
class Clip:
    offset: int
    length: int
    codec: int
    channels: int
    rate: int
    samples: int

    def as_dict(self) -> dict:
        return {"offset": self.offset, "length": self.length, "codec": xvag.CODECS.get(self.codec, "other"),
                "channels": self.channels, "rate": self.rate, "seconds": round(self.samples / self.rate, 3)
                if self.rate else 0}


def kind_of(kind: int) -> str:
    if kind == PAUSE:
        return "pause"
    if kind == EMPTY:
        return "empty"
    if kind & 0x0F == 0x0E:
        return "script"
    return "clip"


def read_tbl(data: bytes) -> Table:
    if data[:4] != b"STBL" or len(data) < TABLE:
        raise SkxError("This archive's .TBL list can't be read.")
    count = struct.unpack_from("<I", data, 8)[0]
    sector = struct.unpack_from("<H", data, 0x18)[0]
    if len(data) < TABLE + 6 * count or sector == 0:
        raise SkxError("This archive's .TBL list is cut short.")
    records = [(v, t) for v, _, t in struct.iter_unpack("<IBB", data[TABLE:TABLE + 6 * count])]
    return Table(count, sector, records)


_ELEMENT = re.compile(r"<(?P<tag>\w+)(?P<attrs>[^<>]*)>(?P<text>[^<]*)</(?P=tag)>")
_ATTR = re.compile(r'(\w+)="([^"]*)"')


def _elements(text: str, tag: str):
    """(attributes dict, text) of each simple <tag ...>text</tag> element, attributes and text unescaped."""
    for m in _ELEMENT.finditer(text):
        if m.group("tag").upper() != tag:
            continue
        attrs = {k.lower(): html.unescape(v) for k, v in _ATTR.findall(m.group("attrs"))}
        yield attrs, html.unescape(m.group("text")).strip()


def read_key(data) -> dict:
    """{record: (name, spoken line or None)} of a .KEY (bytes in windows-1252, or text)."""
    text = data.decode("cp1252", errors="replace") if isinstance(data, (bytes, bytearray)) else data
    out = {}
    for attrs, name in _elements(text, "SAMPLEFILE"):
        record = attrs.get("value", "")
        if record.isdigit():
            out[int(record)] = (name, attrs.get("script"))
    return out


def _next_xvag(f, pos, sector, size):
    """The first sector boundary at or after pos where an XVAG starts, or None."""
    while pos < size:
        f.seek(pos)
        block = f.read(SCAN + 4)
        at = 0
        while True:
            at = block.find(b"XVAG", at)
            if at < 0:
                break
            if (pos + at) % sector == 0:
                return pos + at
            at += 1
        pos += SCAN
        pos += -pos % sector
    return None


def walk_clips(path, sector: int) -> list:
    """Every XVAG clip of an .SKX in file order (the first sector is its header)."""
    clips = []
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        pos = sector if sector >= 16 else 16
        pos += -pos % sector
        while pos + xvag.HEAD <= size:
            f.seek(pos)
            if f.read(4) != b"XVAG":
                found = _next_xvag(f, pos, sector, size)
                if found is None:
                    break
                pos = found
            try:
                x = xvag.read_from(f, pos)
            except xvag.XvagError:
                pos += sector
                continue
            clips.append(Clip(pos, x.length, x.codec, x.channels, x.rate, x.samples))
            pos += x.length
            pos += -pos % sector
    return clips


def _label(name: str) -> tuple[str, str]:
    """(folder with "/", short name) of a .KEY name; pauses go in "Pauses"."""
    m = re.match(r"\[TIMER DELAY\]\s*(\d+)\s*milliseconds", name, re.I)
    if m:
        return "Pauses", f"Pause of {m.group(1)} ms"
    parts = [p for p in name.replace("/", "\\").split("\\") if p]
    short = parts[-1] if parts else name
    if short.lower().endswith(".wav"):
        short = short[:-4]
    return "/".join(parts[:-1]), short


def archive_samples(table: Table, names: dict, clips: list) -> tuple[list, str | None]:
    """[{"index", "name", "folder", "script", "kind", "clip": {...} for clips found, "pause_ms"}], and a sentence
    when the clip records and the clips found differ in number (names then follow the order as far as it goes)."""
    wanted = sum(1 for _, k in table.records if kind_of(k) == "clip")
    problem = MISMATCH if wanted != len(clips) else None
    out, n = [], 0
    for i, (value, k) in enumerate(table.records):
        kind = kind_of(k)
        name, script = names.get(i, (None, None))
        if name:
            folder, short = _label(name)
        elif kind == "pause":
            folder, short = "Pauses", f"Pause of {value} ms"
        else:
            folder, short = "", f"Sound {i}"
        entry = {"index": i, "name": short, "folder": folder, "script": script, "kind": kind}
        if kind == "pause":
            entry["pause_ms"] = value
        elif kind == "clip":
            if n < len(clips):
                entry["clip"] = clips[n].as_dict()
            n += 1
        out.append(entry)
    return out, problem


def bank_name(path) -> str | None:
    """The name inside a .BNK ("SBlk" at 0x20, the name at 0x40), or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(0x80)
    except OSError:
        return None
    if head[0x20:0x24] != b"SBlk":
        return None
    name = head[0x40:0x80].split(b"\0", 1)[0]
    return name.decode("ascii", errors="replace") or None
