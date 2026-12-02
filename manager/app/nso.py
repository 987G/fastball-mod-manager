"""The game's code modules (game\\exefs\\main, sdk) as far as the code mods' version check needs them: the
instruction words at given offsets of the text segment.

A module is an NSO file: "NSO0", u32 flags at 0x0C (bits 0, 1, 2: the text, ro and data segments are
LZ4-compressed), three segment headers at 0x10, 0x20, 0x30 (u32 file offset, memory offset, size), and the three
stored sizes at 0x60, 0x64, 0x68. A compressed segment is one LZ4 block (decoded by the pure-Python decoder of
app/tex/tx12.py: about a second for 1.0.20's main). A code patch's offset is an offset in the module's memory image;
its sites lie in the text segment. Answers are cached per file (size and mtime), so the decode runs again only for
offsets not asked before or after the file changed."""
import struct
import threading
from pathlib import Path

from .tex import tx12

MAGIC = b"NSO0"
HEADER = 0x100
TEXT = 0   # segment index


class NsoError(ValueError):
    """A module file that cannot be read as an NSO."""


def _segment(data: bytes, index: int) -> tuple[int, int, int, int, bool]:
    """(file offset, memory offset, size, stored size, compressed) of segment `index`."""
    if len(data) < HEADER or data[:4] != MAGIC:
        raise NsoError("not an NSO module")
    flags = struct.unpack_from("<I", data, 0x0C)[0]
    offset, memory, size = struct.unpack_from("<III", data, 0x10 + index * 0x10)
    stored = struct.unpack_from("<I", data, 0x60 + index * 4)[0]
    compressed = bool(flags & (1 << index))
    if offset + (stored if compressed else size) > len(data):
        raise NsoError("a segment runs past the end of the file")
    return offset, memory, size, stored, compressed


def text_segment(data: bytes) -> bytes:
    """The decoded text segment of an NSO module; NsoError when it can't be read."""
    offset, _memory, size, stored, compressed = _segment(data, TEXT)
    if not compressed:
        return data[offset:offset + size]
    try:
        return tx12.lz4_decompress(data[offset:offset + stored], size)
    except tx12.TexError:
        raise NsoError("the text segment's packed data is damaged") from None


_lock = threading.Lock()
_cache: dict[str, tuple[tuple[int, int], dict[int, int | None]]] = {}


def forget() -> None:
    """Drop every cached answer (tests)."""
    with _lock:
        _cache.clear()
        _text_cache.clear()


_text_cache: dict[str, tuple[tuple[int, int], int, bytes]] = {}


def text(path) -> tuple[int, bytes]:
    """(memory offset, decoded bytes) of the module's text segment, for finding a code patch site again
    (app/relocate.py); the last module asked is kept until its stamp changes. NsoError as words."""
    path = Path(path)
    try:
        st = path.stat()
        stamp, key = (st.st_size, st.st_mtime_ns), str(path).lower()
        with _lock:
            cached = _text_cache.get(key)
            if cached and cached[0] == stamp:
                return cached[1], cached[2]
        data = path.read_bytes()
    except OSError as err:
        raise NsoError(f"cannot read {path} ({err.strerror or err})") from None
    memory = _segment(data, TEXT)[1]
    segment = text_segment(data)
    with _lock:
        _text_cache.clear()
        _text_cache[key] = (stamp, memory, segment)
    return memory, segment


def words(path, offsets) -> dict[int, int | None]:
    """{offset: the little-endian word at that memory offset of the module's text segment, None when the
    offset is outside it or not word-aligned}. NsoError when the file is missing or not an NSO."""
    path = Path(path)
    try:
        st = path.stat()
    except OSError as err:
        raise NsoError(f"cannot read {path} ({err.strerror or err})") from None
    stamp, key = (st.st_size, st.st_mtime_ns), str(path).lower()
    wanted = sorted(set(offsets))
    with _lock:
        cached = _cache.get(key)
        known = cached[1] if cached and cached[0] == stamp else {}
        if all(o in known for o in wanted):
            return {o: known[o] for o in wanted}
    try:
        data = path.read_bytes()
    except OSError as err:
        raise NsoError(f"cannot read {path} ({err.strerror or err})") from None
    _offset, memory, _size, _stored, _compressed = _segment(data, TEXT)
    text = text_segment(data)
    found = dict(known)
    for o in wanted:
        at = o - memory
        found[o] = (struct.unpack_from("<I", text, at)[0]
                    if o % 4 == 0 and 0 <= at and at + 4 <= len(text) else None)
    with _lock:
        _cache[key] = (stamp, found)
    return {o: found[o] for o in wanted}
