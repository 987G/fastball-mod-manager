r"""OpenEXR pictures, the part the lighting textures need: red, green and blue as 16-bit half floats, so the light
keeps its whole range (a PNG stops at white).

Written: one scan-line picture, channels B, G, R as half floats, ZIP packed (16 rows at a time). Read: scan-line
pictures with half, float or whole-number channels, not packed, or packed with RLE, ZIPS or ZIP, which are what the
standard library can unpack; anything else is refused with one plain sentence that says how to save it. After the
public description of the file ("OpenEXR File Layout", openexr.com): a magic number and version, attributes (name,
type, size, value) up to an empty name, a table of chunk offsets, then the chunks (first row, size, data), each row's
channels one after another in alphabetical order.

A picture may store only a part of itself (the format's data window): stored() says which. Put in a texture, such a
picture changes that part and leaves the rest the game's, so a mod that mends one corner of a big lighting texture
holds that corner only.

read_size() needs the standard library only (the manager checks a mod's pictures with it); read() and write() need
numpy and run in the texture worker. Pixels are (h, w, 3) uint16, the half floats' own bits (app/tex/bc6h.py).
"""
import os
import struct
import zlib
from pathlib import Path

MAGIC = 20000630
MAX_SIDE = 8192
MAX_CHANNELS = 32
HEAD_LIMIT = 1 << 20           # a header longer than this is no picture of ours to read
HALF_MAX = 0x7BFF              # 65504, the largest half float
LINES = {0: 1, 1: 1, 2: 1, 3: 16}      # rows per chunk: not packed, RLE, ZIPS, ZIP
TYPES = {0: ("<u4", 4), 1: ("<f2", 2), 2: ("<f4", 4)}


class ExrError(ValueError):
    """The picture can't be used; the message is one plain sentence."""


NOT_EXR = "This is not an EXR picture."
CUT = "This EXR picture is cut short or damaged; save it again."
PACKED = "This EXR picture is packed in a way the manager can't read; save it with ZIP compression."


def _text(data, at):
    end = data.find(b"\0", at, at + 256)
    if end < 0:
        raise ExrError(CUT)
    return data[at:end].decode("latin-1"), end + 1


def _header(data):
    """{"window": the picture's (x0, y0, x1, y1), "data": the stored part's, "packing", "channels": [(name, type)],
    "end": where the chunk table starts}; refuses every kind read() can't take."""
    if len(data) < 8 or struct.unpack_from("<I", data)[0] != MAGIC:
        raise ExrError(NOT_EXR)
    version = struct.unpack_from("<I", data, 4)[0]
    if version & 0xFF != 2 or version & (0x200 | 0x800 | 0x1000):
        raise ExrError("This EXR picture is tiled or has several parts; save it as one plain scan-line picture.")
    at, found = 8, {}
    while True:
        name, at = _text(data, at)
        if not name:
            break
        _kind, at = _text(data, at)
        if at + 4 > len(data):
            raise ExrError(CUT)
        size = struct.unpack_from("<i", data, at)[0]
        at += 4
        if size < 0 or at + size > len(data):
            raise ExrError(CUT)
        found[name] = data[at:at + size]
        at += size
    try:
        stored = struct.unpack("<4i", found["dataWindow"])
        window = struct.unpack("<4i", found["displayWindow"])
        packing = found["compression"][0]
        raw = found["channels"]
    except (KeyError, IndexError, struct.error):
        raise ExrError(CUT) from None
    for x0, y0, x1, y1 in (stored, window):
        if not (0 <= x1 - x0 < MAX_SIDE and 0 <= y1 - y0 < MAX_SIDE):
            raise ExrError(f"An EXR picture must be 1 to {MAX_SIDE} pixels on each side.")
    if packing not in LINES:
        raise ExrError(PACKED)
    channels, pos = [], 0
    while pos < len(raw) and raw[pos]:
        name, pos = _text(raw, pos)
        if pos + 16 > len(raw):
            raise ExrError(CUT)
        kind, _linear, sx, sy = struct.unpack_from("<iB3xii", raw, pos)
        pos += 16
        if kind not in TYPES or (sx, sy) != (1, 1):
            raise ExrError("This EXR picture has a channel the manager can't read; save it with plain red, green and "
                           "blue.")
        channels.append((name, kind))
        if len(channels) > MAX_CHANNELS:   # each one takes memory for the whole picture
            raise ExrError("This EXR picture has too many channels; save it with plain red, green and blue.")
    return {"window": window, "data": stored, "packing": packing, "channels": channels, "rgb": _rgb(channels),
            "end": at}


def _rgb(channels):
    """The names of the red, green and blue channels: R, G and B, or those of the only layer that has them."""
    names = [n for n, _ in channels]
    if all(c in names for c in "RGB"):
        return ["R", "G", "B"]
    layers = [n[:-1] for n in names if n.endswith(".R") and n[:-1] + "G" in names and n[:-1] + "B" in names]
    if len(layers) != 1:
        raise ExrError("This EXR picture has no single set of red, green and blue; save it with just those.")
    return [layers[0] + c for c in "RGB"]


def read_size(path):
    """(width, height) from the header; refuses the kinds of file read() would."""
    try:
        with open(path, "rb") as f:
            head = _header(f.read(HEAD_LIMIT))
    except OSError:
        raise ExrError("This picture can't be opened.") from None
    x0, y0, x1, y1 = head["window"]
    return x1 - x0 + 1, y1 - y0 + 1


def stored(path):
    """(left, top, right, bottom) of the part the picture stores, in its own pixels and without the right and bottom
    edge, or None when it stores all of itself."""
    try:
        with open(path, "rb") as f:
            head = _header(f.read(HEAD_LIMIT))
    except OSError:
        raise ExrError("This picture can't be opened.") from None
    x0, y0, x1, y1 = head["data"]
    dx0, dy0, dx1, dy1 = head["window"]
    if x0 <= dx0 and y0 <= dy0 and x1 >= dx1 and y1 >= dy1:
        return None
    w, h = dx1 - dx0 + 1, dy1 - dy0 + 1
    left, top = min(max(x0 - dx0, 0), w), min(max(y0 - dy0, 0), h)
    return left, top, max(left, min(x1 - dx0 + 1, w)), max(top, min(y1 - dy0 + 1, h))


def _un_rle(src, size):
    out, i = bytearray(), 0
    while i < len(src) and len(out) <= size:
        n = src[i] - 256 if src[i] > 127 else src[i]
        i += 1
        if n < 0:                                        # -n bytes as they are
            out += src[i:i - n]
            i -= n
        else:                                            # one byte, n + 1 times
            out += src[i:i + 1] * (n + 1)
            i += 1
    return bytes(out)


def _unpacked(packing, src, size):
    """A chunk's `size` bytes: unpacked, the steps between bytes added up, the two halves woven together again."""
    import numpy as np

    if packing == 0 or len(src) == size:                 # a chunk that packing would not have made smaller
        if len(src) != size:
            raise ExrError(CUT)
        return src
    try:
        flat = _un_rle(src, size) if packing == 1 else zlib.decompressobj().decompress(src, size + 1)
    except zlib.error:
        raise ExrError(CUT) from None
    if len(flat) != size:
        raise ExrError(CUT)
    steps = np.frombuffer(flat, np.uint8).astype(np.int64)
    steps[1:] -= 128
    flat = np.cumsum(steps).astype(np.uint8)
    out = np.empty(size, np.uint8)
    half = (size + 1) // 2
    out[0::2], out[1::2] = flat[:half], flat[half:]
    return out.tobytes()


def _halves(values):
    """Numbers as half float bits the lighting textures can hold: nothing below 0, no more than 65504, 0 for what is
    not a number."""
    import numpy as np

    v = np.nan_to_num(values.astype(np.float32), nan=0.0, posinf=65504.0, neginf=0.0)
    return np.minimum(np.clip(v, 0.0, 65504.0).astype(np.float16).view(np.uint16), HALF_MAX)


def read(path):
    """(width, height, (h, w, 3) uint16 half float bits). Pixels outside the stored part are black; alpha and any
    other channel are left out."""
    import numpy as np

    try:
        data = Path(path).read_bytes()
    except OSError:
        raise ExrError("This picture can't be opened.") from None
    head = _header(data)
    x0, y0, x1, y1 = head["data"]
    w, h = x1 - x0 + 1, y1 - y0 + 1
    places, row = {}, 0
    for name, kind in head["channels"]:
        dtype, size = TYPES[kind]
        places[name] = (row, dtype, size)
        row += size * w
    lines = LINES[head["packing"]]
    count = -(-h // lines)
    if head["end"] + 8 * count > len(data):
        raise ExrError(CUT)
    pic = np.zeros((h, w, 3), np.uint16)
    seen = set()
    for at in struct.unpack_from(f"<{count}Q", data, head["end"]):
        if at + 8 > len(data):
            raise ExrError(CUT)
        y, size = struct.unpack_from("<ii", data, at)
        top = y - y0
        if size < 0 or at + 8 + size > len(data) or not 0 <= top < h or top % lines or top in seen:
            raise ExrError(CUT)
        seen.add(top)
        n = min(lines, h - top)
        flat = np.frombuffer(_unpacked(head["packing"], data[at + 8:at + 8 + size], n * row), np.uint8)
        flat = flat.reshape(n, row)
        for c, name in enumerate(head["rgb"]):
            start, dtype, size = places[name]
            pic[top:top + n, :, c] = _halves(np.ascontiguousarray(flat[:, start:start + size * w]).view(dtype))
    dx0, dy0, dx1, dy1 = head["window"]
    if head["data"] == head["window"]:
        return w, h, pic
    full = np.zeros((dy1 - dy0 + 1, dx1 - dx0 + 1, 3), np.uint16)
    left, right, up, down = max(x0, dx0), min(x1, dx1) + 1, max(y0, dy0), min(y1, dy1) + 1
    if left < right and up < down:
        full[up - dy0:down - dy0, left - dx0:right - dx0] = pic[up - y0:down - y0, left - x0:right - x0]
    return full.shape[1], full.shape[0], full


def _attribute(name, kind, value):
    return name + b"\0" + kind + b"\0" + struct.pack("<i", len(value)) + value


def write(path, halves, run=None, box=None):
    """An (h, w, 3) uint16 array of half float bits as an EXR file, put in place whole. run(jobs), when given, calls
    the jobs (one per 16 rows), a few at once. box: only this part is stored (stored()'s left, top, right, bottom)."""
    import numpy as np

    h, w = halves.shape[:2]
    if halves.dtype != np.uint16 or halves.shape[2:] != (3,) or not (0 < w <= MAX_SIDE and 0 < h <= MAX_SIDE):
        raise ExrError(f"An EXR picture must be 1 to {MAX_SIDE} pixels on each side.")
    left, top, right, bottom = box or (0, 0, w, h)
    if not (0 <= left < right <= w and 0 <= top < bottom <= h):
        raise ExrError("The part of the picture to store lies outside the picture.")
    full, halves, h = struct.pack("<4i", 0, 0, w - 1, h - 1), halves[top:bottom, left:right], bottom - top
    channels = b"".join(c + b"\0" + struct.pack("<iB3xii", 1, 0, 1, 1) for c in (b"B", b"G", b"R")) + b"\0"
    data = struct.pack("<4i", left, top, right - 1, bottom - 1)
    head = struct.pack("<II", MAGIC, 2) + b"".join(_attribute(*a) for a in (
        (b"channels", b"chlist", channels), (b"compression", b"compression", b"\3"), (b"dataWindow", b"box2i", data),
        (b"displayWindow", b"box2i", full), (b"lineOrder", b"lineOrder", b"\0"),
        (b"pixelAspectRatio", b"float", struct.pack("<f", 1)), (b"screenWindowCenter", b"v2f", bytes(8)),
        (b"screenWindowWidth", b"float", struct.pack("<f", 1)))) + b"\0"
    count = -(-h // 16)
    chunks = [b""] * count

    def job(k):
        raw = np.ascontiguousarray(halves[k * 16:k * 16 + 16, :, ::-1].transpose(0, 2, 1).astype("<u2"))
        flat = raw.view(np.uint8).reshape(-1)
        flat = np.concatenate([flat[0::2], flat[1::2]])
        steps = flat.copy()
        steps[1:] = flat[1:] - flat[:-1] + np.uint8(128)
        packed = zlib.compress(steps.tobytes(), 4)
        body = packed if len(packed) < raw.nbytes else raw.tobytes()
        chunks[k] = struct.pack("<ii", top + k * 16, len(body)) + body
    jobs = [lambda k=k: job(k) for k in range(count)]
    if run is None:
        for j in jobs:
            j()
    else:
        run(jobs)
    at, table = len(head) + 8 * count, []
    for c in chunks:
        table.append(at)
        at += len(c)
    path = Path(path)
    part = path.with_name(path.name + ".part")
    try:
        with open(part, "wb") as f:
            f.write(head + struct.pack(f"<{count}Q", *table))
            for c in chunks:
                f.write(c)
        os.replace(part, path)
    except OSError:
        part.unlink(missing_ok=True)
        raise
