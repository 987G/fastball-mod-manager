"""PNG in and out with the standard library only.

read() takes any non-interlaced PNG an image editor writes (grayscale, RGB, palette, grayscale+alpha, RGBA; 1, 2, 4,
8 and 16 bits; tRNS; all five row filters) and returns (width, height, RGBA8 rows top-down). 16-bit samples keep their
high byte. Interlaced (Adam7) pictures are refused with a plain message. write() saves RGBA8.
"""
import struct
import zlib
from pathlib import Path

MAX_SIDE = 16384
PROGRESS_ROWS = 256   # read()'s progress callback is called about this often
MAX_PIXELS = 8192 * 8192

SIGNATURE = b"\x89PNG\r\n\x1a\n"
_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}


class PngError(ValueError):
    """The picture can't be read; the message is one plain sentence."""


def _bad(msg="This picture can't be read; save it again as a normal PNG."):
    return PngError(msg)


def _header(data):
    if data[:8] != SIGNATURE:
        raise _bad("This file is not a PNG picture.")
    if len(data) < 33 or data[12:16] != b"IHDR" or struct.unpack(">I", data[8:12])[0] != 13:
        raise _bad()
    w, h, depth, ctype, comp, filt, inter = struct.unpack(">IIBBBBB", data[16:29])
    if w < 1 or h < 1 or w > MAX_SIDE or h > MAX_SIDE:
        raise _bad(f"This picture is larger than {MAX_SIDE} pixels on a side.")
    if w * h > MAX_PIXELS:
        raise _bad("This picture is too big; the largest texture is 8192 by 8192.")
    if ctype not in _CHANNELS or depth not in _DEPTHS[ctype] or comp != 0 or filt != 0 or inter not in (0, 1):
        raise _bad()
    return w, h, depth, ctype, inter


def _load(path, limit=None):
    try:
        with open(path, "rb") as f:
            return f.read(limit) if limit else f.read()
    except OSError:
        raise _bad("This picture can't be opened.") from None


INTERLACED = "This picture is interlaced; save it again without interlacing."


def read_size(path):
    """(width, height) from the header alone; refuses what read() would (Play's checks use this)."""
    w, h, _d, _c, inter = _header(_load(path, 33))
    if inter:
        raise _bad(INTERLACED)
    return w, h


def _chunks(data):
    pos = 8
    while pos + 12 <= len(data):
        n = struct.unpack(">I", data[pos:pos + 4])[0]
        end = pos + 8 + n
        if end + 4 > len(data):
            raise _bad("This picture is cut short; save it again.")
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:end]
        if zlib.crc32(data[pos + 4:end]) & 0xFFFFFFFF != struct.unpack(">I", data[end:end + 4])[0]:
            raise _bad("This picture is damaged; save it again.")
        yield kind, body
        pos = end + 4
        if kind == b"IEND":
            return
    raise _bad("This picture is cut short; save it again.")


def _unfilter(raw, h, rowlen, bpp, tick=None):
    """Undo the row filters; returns a list of h bytes rows. tick(row) before each row."""
    rows = []
    prev = bytearray(rowlen)
    pos = 0
    for y in range(h):
        if tick:
            tick(y)
        ft = raw[pos]
        cur = bytearray(raw[pos + 1:pos + 1 + rowlen])
        pos += 1 + rowlen
        if ft == 0:
            pass
        elif ft == 1:
            for i in range(bpp, rowlen):
                cur[i] = (cur[i] + cur[i - bpp]) & 255
        elif ft == 2:
            cur = bytearray((c + p) & 255 for c, p in zip(cur, prev))
        elif ft == 3:
            for i in range(rowlen):
                a = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + ((a + prev[i]) >> 1)) & 255
        elif ft == 4:
            for i in range(rowlen):
                if i >= bpp:
                    a, c = cur[i - bpp], prev[i - bpp]
                else:
                    a = c = 0
                b = prev[i]
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[i] = (cur[i] + pr) & 255
        else:
            raise _bad()
        rows.append(cur)
        prev = cur
    return rows


def _samples(row, w, count, depth):
    """Raw sample values of one row as a list of w*count ints (native depth)."""
    n = w * count
    if depth == 8:
        return row[:n]
    if depth == 16:
        return [(row[i] << 8) | row[i + 1] for i in range(0, 2 * n, 2)]
    per = 8 // depth
    mask = (1 << depth) - 1
    out = []
    for byte in row[:(n + per - 1) // per]:
        for k in range(per):
            out.append((byte >> (8 - depth * (k + 1))) & mask)
    return out[:n]


def read(path, progress=None):
    """(width, height, RGBA8 rows top-down). progress(done, total), when given, is called about every
    PROGRESS_ROWS rows of the two passes (row filters, then colours; total = 2 * height), and at the end:
    a big picture takes a while in pure Python."""
    data = _load(path)
    w, h, depth, ctype, inter = _header(data)
    if inter:
        raise _bad(INTERLACED)
    plte = trns = None
    idat = []
    seen_end = False
    for kind, body in _chunks(data):
        if kind == b"PLTE":
            plte = body
        elif kind == b"tRNS":
            trns = body
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            seen_end = True
    if not seen_end or not idat:
        raise _bad("This picture is cut short; save it again.")
    count = _CHANNELS[ctype]
    bits = count * depth
    rowlen = (w * bits + 7) // 8
    bpp = max(1, bits // 8)
    want = h * (1 + rowlen)
    try:
        d = zlib.decompressobj()
        raw = d.decompress(b"".join(idat), want + 1)
    except zlib.error:
        raise _bad("This picture is damaged; save it again.") from None
    if len(raw) != want:
        raise _bad("This picture is cut short; save it again.")
    total = 2 * h

    def tick(done):
        if progress is not None and done and done % PROGRESS_ROWS == 0:
            progress(done, total)
    rows = _unfilter(raw, h, rowlen, bpp, tick)

    pal = None
    if ctype == 3:
        if not plte or len(plte) % 3:
            raise _bad()
        pal = [bytes(plte[i:i + 3]) + b"\xff" for i in range(0, len(plte), 3)]
        for i, a in enumerate(trns or b""):
            if i < len(pal):
                pal[i] = pal[i][:3] + bytes((a,))
    key = None
    if trns and ctype == 0 and len(trns) >= 2:
        key = (struct.unpack(">H", trns[:2])[0],)
    elif trns and ctype == 2 and len(trns) >= 6:
        key = struct.unpack(">HHH", trns[:6])

    out = bytearray()
    full = (1 << depth) - 1
    for y, row in enumerate(rows):
        tick(h + y)
        if ctype == 6 and depth == 8:
            out += row
            continue
        s = _samples(row, w, count, depth)
        if ctype == 3:
            blank = b"\0\0\0\xff"
            for v in s:
                if v >= len(pal):
                    raise _bad("This picture is damaged: a colour points past its palette.")
                out += pal[v]
        elif ctype == 0:
            for v in s:
                g = (v >> 8) if depth == 16 else (v * 255 // full if depth < 8 else v)
                out += bytes((g, g, g, 0 if key and v == key[0] else 255))
        elif ctype == 2:
            sh = 8 if depth == 16 else 0
            for i in range(0, len(s), 3):
                t = tuple(s[i:i + 3])
                a = 0 if key and t == key else 255
                out += bytes((t[0] >> sh, t[1] >> sh, t[2] >> sh, a))
        elif ctype == 4:
            sh = 8 if depth == 16 else 0
            for i in range(0, len(s), 2):
                g = s[i] >> sh
                out += bytes((g, g, g, s[i + 1] >> sh))
        else:  # RGBA 16
            out += bytes(v >> 8 for v in s)
    if progress is not None:
        progress(total, total)
    return w, h, bytes(out)


def _chunk(kind, body):
    b = kind + body
    return struct.pack(">I", len(body)) + b + struct.pack(">I", zlib.crc32(b) & 0xFFFFFFFF)


def write(path, width, height, rgba):
    if not (1 <= width <= MAX_SIDE and 1 <= height <= MAX_SIDE):
        raise _bad(f"A picture must be 1 to {MAX_SIDE} pixels on each side.")
    if len(rgba) != width * height * 4:
        raise _bad("The picture data does not match its size.")
    stride = width * 4
    raw = b"".join(b"\0" + rgba[y * stride:(y + 1) * stride] for y in range(height))
    blob = (SIGNATURE + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(raw, 6)) + _chunk(b"IEND", b""))
    p = Path(path)
    tmp = p.with_name(p.name + ".part")
    try:
        tmp.write_bytes(blob)
        tmp.replace(p)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
