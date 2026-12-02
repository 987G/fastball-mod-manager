"""Music+ songs folder: read the MP3s the player put there and match them to walkupdb songs.

A file matches a song when its title (version notes like "(Clean)" or "- Radio Edit" ignored) and one of its
credited artists both equal the song's. Title and artist come from the file's tags (ID3v2.2-2.4, else ID3v1), else
from a filename of the form "Artist - Title.mp3" (either order; a leading track number is skipped). A file with
neither is listed as unmatched and never guessed. Everything is read with the standard library only.
"""
import re
import struct
from pathlib import Path

from .names import artist_match, core_title

EXTENSIONS = {".mp3"}  # what the runtime can decode

_BR1 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320]   # MPEG-1 layer III, kbps
_BR2 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160]       # MPEG-2 / 2.5 layer III
_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}   # by version bits


def _syncsafe(b):
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def _values(raw, enc):
    """The non-empty text values of a frame body (after the encoding byte)."""
    codec = {0: "latin-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}.get(enc, "latin-1")
    if enc in (1, 2):   # values end at an aligned double null
        parts, i, cur = [], 0, 0
        while i + 1 < len(raw):
            if raw[i:i + 2] == b"\x00\x00":
                parts.append(raw[cur:i])
                cur = i + 2
            i += 2
        parts.append(raw[cur:])
    else:
        parts = raw.split(b"\x00")
    out = []
    for v in parts:
        try:
            s = v.decode(codec)
        except UnicodeError:
            s = v.decode("latin-1", "replace")
        s = s.strip("\x00﻿ \t\r\n")
        if s:
            out.append(s)
    return out


def _id3v2(data):
    """(tags, audio start offset) from an ID3v2 tag at the start of `data` ({}, 0 when there is none)."""
    if data[:3] != b"ID3" or len(data) < 10 or data[3] not in (2, 3, 4) or any(b & 0x80 for b in data[6:10]):
        return {}, 0
    ver, flags = data[3], data[5]
    size = _syncsafe(data[6:10])
    start = 10 + size + (10 if ver == 4 and flags & 0x10 else 0)
    body = data[10:10 + size]
    if flags & 0x80:                         # unsynchronisation: FF 00 -> FF
        body = body.replace(b"\xff\x00", b"\xff")
    pos = 0
    if flags & 0x40 and ver >= 3 and len(body) >= 4:   # extended header: skip it
        n = _syncsafe(body[:4]) if ver == 4 else struct.unpack(">I", body[:4])[0] + 4
        pos = n if 4 <= n <= len(body) else len(body)
    want = {"TT2": "title", "TP1": "artist", "TIT2": "title", "TPE1": "artist"}
    tags = {}
    hdr = 6 if ver == 2 else 10
    while pos + hdr <= len(body):
        fid = body[pos:pos + (3 if ver == 2 else 4)]
        if not fid.strip(b"\x00"):
            break                            # padding
        if ver == 2:
            n, fl = int.from_bytes(body[pos + 3:pos + 6], "big"), 0
        else:
            n = _syncsafe(body[pos + 4:pos + 8]) if ver == 4 else struct.unpack(">I", body[pos + 4:pos + 8])[0]
            fl = struct.unpack(">H", body[pos + 8:pos + 10])[0]
        pos += hdr
        if pos + n > len(body):
            break
        raw, pos = body[pos:pos + n], pos + n
        key = want.get(fid.decode("latin-1"))
        if not key or key in tags or not raw:
            continue
        if ver == 3 and fl & 0x00C0:         # compressed or encrypted: skip
            continue
        if ver == 4:
            if fl & 0x000C:                  # compressed or encrypted: skip
                continue
            if fl & 0x0001:                  # data length indicator
                raw = raw[4:]
            if fl & 0x0002:                  # per-frame unsynchronisation
                raw = raw.replace(b"\xff\x00", b"\xff")
        vals = _values(raw[1:], raw[0]) if raw else []
        if vals:
            tags[key] = "; ".join(vals) if key == "artist" else vals[0]
    return tags, start


def _id3v1(data):
    tail = data[-128:]
    if len(data) < 128 or tail[:3] != b"TAG":
        return {}
    out = {}
    for key, a, b in (("title", 3, 33), ("artist", 33, 63)):
        s = tail[a:b].split(b"\x00")[0].decode("latin-1").strip()
        if s:
            out[key] = s
    return out


def _frame_at(data, i):
    """(frame length, samples per frame, sample rate, bitrate bps, mono, mpeg1) for a layer III header at i."""
    if i + 4 > len(data) or data[i] != 0xFF or data[i + 1] & 0xE0 != 0xE0:
        return None
    ver, layer = (data[i + 1] >> 3) & 3, (data[i + 1] >> 1) & 3
    bi, si, pad = data[i + 2] >> 4, (data[i + 2] >> 2) & 3, (data[i + 2] >> 1) & 1
    if ver == 1 or layer != 1 or bi in (0, 15) or si == 3:
        return None
    mpeg1 = ver == 3
    rate = _RATES[ver][si]
    br = (_BR1 if mpeg1 else _BR2)[bi] * 1000
    spf = 1152 if mpeg1 else 576
    return spf // 8 * br // rate + pad, spf, rate, br, (data[i + 3] >> 6) == 3, mpeg1


def _duration(head, start, size, v1):
    """Seconds: a Xing/Info (or VBRI) frame count when present, else the first frame's bitrate and the audio size.
    `head` is the start of the file (offsets from 0), `size` the whole file, `v1` whether an ID3v1 tag ends it."""
    end = size - 128 if v1 and size - start >= 128 else size
    for i in range(start, min(end, len(head), start + 65536)):
        f = _frame_at(head, i)
        if not f:
            continue
        # a second header right after it makes it a real frame, not noise (when that part was read)
        if i + f[0] + 4 <= len(head) and i + f[0] + 4 <= end and not _frame_at(head, i + f[0]):
            continue
        length, spf, rate, br, mono, mpeg1 = f
        off = i + 4 + ((17 if mono else 32) if mpeg1 else (9 if mono else 17))
        frames = 0
        if head[off:off + 4] in (b"Xing", b"Info") and len(head) >= off + 12 and head[off + 7] & 1:
            frames = struct.unpack(">I", head[off + 8:off + 12])[0]
        elif head[i + 36:i + 40] == b"VBRI" and len(head) >= i + 54:
            frames = struct.unpack(">I", head[i + 50:i + 54])[0]
        if frames:
            return frames * spf / rate
        return (end - i) * 8 / br
    return None


def read_tags(path):
    """{title, artist, duration_s} from the file (None for what is missing); never raises. Only the start of the
    file (the ID3v2 tag plus 64 KB) and its last 128 bytes are read."""
    out = {"title": None, "artist": None, "duration_s": None}
    try:
        with open(path, "rb") as fh:
            top = fh.read(10)
            n = 0
            if top[:3] == b"ID3" and len(top) == 10 and not any(b & 0x80 for b in top[6:10]):
                n = _syncsafe(top[6:10]) + 20
            head = top + fh.read(n + 65536)
            fh.seek(0, 2)
            size = fh.tell()
            tail = b""
            if size >= 128:
                fh.seek(size - 128)
                tail = fh.read(128)
        tags, start = _id3v2(head)
        v1 = _id3v1(tail)
        for src in (tags, v1):
            for k in ("title", "artist"):
                if not out[k] and src.get(k):
                    out[k] = src[k]
        out["duration_s"] = _duration(head, start, size, tail[:3] == b"TAG")
    except Exception:  # noqa: BLE001 - a bad file is just an untagged one
        pass
    return out


def _split(stem):
    parts = re.split(r"\s+[-–—]\s+", stem, maxsplit=1)
    return (parts[0].strip(), parts[1].strip()) if len(parts) == 2 else None


def _from_filename(stem):
    """"Artist - Title" pairs read from a filename: as is, and without a leading track number ("01 ",
    "01. ", "01 - "), since "50 Cent - ..." starts with a number too."""
    pairs = []
    for s in (stem, re.sub(r"^\s*\d{1,3}\s*[.\-_)]?\s+", "", stem)):
        pair = _split(s)
        if pair and pair[0] and pair[1] and pair not in pairs:
            pairs.append(pair)
    return pairs


def scan(folder, reader=read_tags):
    """Every MP3 under `folder` -> {path, title, artist, duration_s, source: "tags"|"filename"|None}."""
    out = []
    for p in sorted(Path(folder).rglob("*")):
        if not p.is_file() or p.suffix.lower() not in EXTENSIONS:
            continue
        tags = reader(p) or {}
        item = {"path": str(p), "title": tags.get("title"), "artist": tags.get("artist"),
                "duration_s": tags.get("duration_s"), "source": None}
        if item["title"] and item["artist"]:
            item["source"] = "tags"
        else:
            pairs = _from_filename(p.stem)
            if pairs:
                item["artist"], item["title"] = pairs[-1]
                item["source"] = "filename"
                item["pairs"] = pairs
        out.append(item)
    return out


def _candidates(f):
    """(artist, title) readings of a file; a filename is also tried as "Title - Artist"."""
    if f.get("source") == "tags":
        return [(f["artist"], f["title"])]
    if f.get("source") == "filename":
        pairs = f.get("pairs") or [(f["artist"], f["title"])]
        return [p for a, t in pairs for p in ((a, t), (t, a))]
    return []


def match_songs(files, db):
    """{spotify id: file path} for every walkupdb song that has a matching file."""
    ranked = sorted(files, key=lambda f: (f.get("source") != "tags", f["path"]))
    keyed = [(core_title(t), a, f) for f in ranked for a, t in _candidates(f)]
    out = {}
    for row in db:
        for s in row.get("songs") or []:
            sid = s.get("spotify")
            if not sid or sid in out:
                continue
            want = core_title(s.get("title"))
            if not want:
                continue
            artists = s.get("artists") or [s.get("artist") or ""]
            for title, artist, f in keyed:
                if title == want and artist_match(artist, artists):
                    out[sid] = f["path"]
                    break
    return out


def unmatched(files, mapping):
    """Paths of the scanned files no song matched."""
    used = set(mapping.values())
    return [f["path"] for f in files if f["path"] not in used]
