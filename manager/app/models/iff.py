r"""IFF0 chunk lists: the two files of a model, NAME.MOD (the description) and NAME.0.MOD (the geometry).

Little-endian. A chunk is an 8-byte tag, a u32 (a count, or the version for IFF0VERS) and a u32 data size, then the
data; the next chunk starts right after it. The first chunk, IFF0MODL, holds the ones after it: its size is theirs
added up. A description file has one chunk after those (STRGCMDL, the export command line), a geometry file none.

Some chunks start their data on a boundary: the buffer records and buffers (CLAS_VBO, CLAS_EBO, VOID_VBO, VOID_EBO)
on 256 bytes, the mesh records (VOIDDRBL) on 128, everything else on 16 (every size is a multiple of 16). The chunk
before one that needs a boundary grows by 0xAD bytes up to it; other chunks keep their data as stored, padding and
all (the export command line, STRGCMDL, carries some 0xAD rows of its own). A vertex buffer is followed by 1 to 16 zero bytes
(up to the next multiple of 16, a whole 16 when it ends on one), an index buffer by 0 to 15. Settled on 952 files of
the game (all of NSW/CHARACTERS except heads, NSW/OBJECTS, 250 random stadium models): read() then write() gives
every file of the current layout (with VOID_PAD) back byte for byte; 12 cloth and jacket files of an older layout
(no VOID_PAD) do not, and the manager never writes those (`same()` says so).
"""
import struct
from dataclasses import dataclass

HEAD = 0x10
ALIGN = {b"CLAS_VBO": 256, b"CLAS_EBO": 256, b"VOID_VBO": 256, b"VOID_EBO": 256, b"VOIDDRBL": 128}
PAD = 0xAD
CONTAINER = b"IFF0MODL"


class IffError(Exception):
    """A plain sentence: why this file can't be read as a model."""


@dataclass
class Chunk:
    tag: bytes          # 8 bytes
    count: int          # the u32 after the tag
    data: bytes         # as stored, with any padding after the content
    inside: bool = True  # inside IFF0MODL (False: STRGCMDL after it)

    @property
    def name(self) -> str:
        return self.tag.decode("latin-1")

    def core(self) -> bytes:
        """The data without whole 16-byte rows of padding at its end."""
        end = len(self.data)
        row = bytes([PAD]) * 16
        while end >= 16 and self.data[end - 16:end] == row:
            end -= 16
        return self.data[:end]


def read(data: bytes) -> list:
    """The chunks after IFF0MODL, in file order."""
    if len(data) < HEAD or data[:8] != CONTAINER:
        raise IffError("This is not one of the game's model files.")
    inner = struct.unpack_from("<I", data, 12)[0]
    end_inside = HEAD + inner
    if end_inside > len(data):
        raise IffError("This model file is cut short.")
    out, pos = [], HEAD
    while pos < len(data):
        if pos + HEAD > len(data):
            raise IffError("This model file ends in the middle of a chunk.")
        tag = bytes(data[pos:pos + 8])
        count, size = struct.unpack_from("<II", data, pos + 8)
        if pos + HEAD + size > len(data):
            raise IffError("A chunk of this model file runs past its end.")
        out.append(Chunk(tag, count, bytes(data[pos + HEAD:pos + HEAD + size]), pos < end_inside))
        pos += HEAD + size
    return out


def buffer_tail(tag: bytes, length: int) -> int:
    """Zero bytes after a buffer of `length` bytes: 1..16 after vertices, 0..15 after indices."""
    if tag == b"VOID_VBO":
        return 16 - length % 16
    return -length % 16


def write(chunks: list, contents: dict | None = None) -> bytes:
    """The file of these chunks, laid out by the rules in the docstring. `contents` {chunk index: bytes} gives a
    chunk new content (a buffer's own bytes, without its zero tail); other chunks keep theirs (core())."""
    contents = contents or {}
    bodies = []
    for i, c in enumerate(chunks):
        if i in contents:
            body = bytes(contents[i])
            if c.tag in (b"VOID_VBO", b"VOID_EBO"):
                body += bytes(buffer_tail(c.tag, len(body)))
            else:
                body += bytes(-len(body) % 16)
        elif i + 1 < len(chunks) and ALIGN.get(chunks[i + 1].tag, 16) > 16:
            body = c.core()       # its padding is worked out again below
        else:
            body = c.data
        bodies.append(body)
    out = bytearray(HEAD)
    starts = []
    for i, (c, body) in enumerate(zip(chunks, bodies)):
        start = len(out)
        starts.append(start)
        out += c.tag + struct.pack("<II", c.count, 0) + body
        nxt = chunks[i + 1] if i + 1 < len(chunks) else None
        if nxt is not None:
            align = ALIGN.get(nxt.tag, 16)
            gap = -(len(out) + HEAD) % align
            out += bytes([PAD]) * gap
        size = len(out) - start - HEAD
        struct.pack_into("<I", out, start + 12, size)
    inside_end = max((s + HEAD + struct.unpack_from("<I", out, s + 12)[0]
                      for s, c in zip(starts, chunks) if c.inside), default=HEAD)
    out[:HEAD] = CONTAINER + struct.pack("<II", 0, inside_end - HEAD)
    return bytes(out)


def same(data: bytes) -> bool:
    """True when write(read(data)) gives `data` back: the manager knows this file's layout well enough to write it."""
    try:
        return write(read(data)) == data
    except (IffError, struct.error):
        return False
