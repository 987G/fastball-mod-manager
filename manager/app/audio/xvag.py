"""XVAG: the game's sound streams (BANK_STREAMS/**.XVAG) and the clips inside .SKX archives.

Little-endian. "XVAG", u32 offset of the audio from the start of the XVAG, then from 0x20 chunks of tag (4 bytes),
u32 size, data, up to that offset. "fmat": channels, codec, samples, samples, frames per block, rate, audio size,
1, 1 (archive clips carry one more u32). Other chunks seen: "cues" (names), "cpan" (speaker map), "md5 ", "a9in"
(ATRAC9 settings), "smrk" (a spoken line), "0000" (empty, last). The audio follows at the offset, audio size bytes.
"""
import struct
from dataclasses import dataclass, field
from pathlib import Path

SADPCM, ATRAC9 = 0x0E, 0x09
CODECS = {SADPCM: "SADPCM", ATRAC9: "ATRAC9"}
HEAD = 0x20
MAX_HEAD = 1 << 16      # no game header is near this; a bigger one is not an XVAG


class XvagError(Exception):
    """A plain sentence: why this is not an XVAG the manager can read or write."""


@dataclass
class Xvag:
    channels: int
    codec: int
    samples: int
    block: int
    rate: int
    data_offset: int            # from the start of the XVAG
    data_size: int
    chunks: list = field(default_factory=list)   # [(tag bytes, data bytes)] in file order
    head: bytes = b""            # bytes 8..0x20, after the offset (kept as they are)

    @property
    def codec_name(self) -> str:
        return CODECS.get(self.codec, f"codec 0x{self.codec:02X}")

    @property
    def seconds(self) -> float:
        return self.samples / self.rate if self.rate else 0.0

    @property
    def length(self) -> int:
        """Bytes from the "XVAG" to the end of the audio."""
        return self.data_offset + self.data_size


def parse(data: bytes, base: int = 0) -> Xvag:
    """The XVAG starting at data[base]; `data` needs its header (the audio may be left out)."""
    if data[base:base + 4] != b"XVAG" or len(data) < base + HEAD:
        raise XvagError("This is not an XVAG sound file.")
    offset = struct.unpack_from("<I", data, base + 4)[0]
    if not HEAD < offset <= MAX_HEAD or len(data) < base + offset:
        raise XvagError("This XVAG sound file's header is broken.")
    chunks, fmat, pos = [], None, base + HEAD
    end = base + offset
    while pos + 8 <= end:
        tag = bytes(data[pos:pos + 4])
        size = struct.unpack_from("<I", data, pos + 4)[0]
        if pos + 8 + size > end:
            raise XvagError("This XVAG sound file's header is broken.")
        body = bytes(data[pos + 8:pos + 8 + size])
        chunks.append((tag, body))
        if tag == b"fmat":
            fmat = body
        pos += 8 + size
    if fmat is None or len(fmat) < 36:
        raise XvagError("This XVAG sound file has no format block.")
    channels, codec, samples, _, block, rate, size = struct.unpack_from("<7I", fmat)
    if not 1 <= channels <= 16 or rate == 0:
        raise XvagError("This XVAG sound file's format block is broken.")
    return Xvag(channels, codec, samples, block, rate, offset, size, chunks, bytes(data[base + 8:base + HEAD]))


def read(path, offset: int = 0) -> Xvag:
    """The XVAG at `offset` in a file (its header only is read)."""
    with open(path, "rb") as f:
        return read_from(f, offset)


def read_from(f, offset: int = 0) -> Xvag:
    """The XVAG at `offset` in an open file."""
    f.seek(offset)
    head = f.read(HEAD)
    if head[:4] != b"XVAG" or len(head) < HEAD:
        raise XvagError("This is not an XVAG sound file.")
    size = struct.unpack_from("<I", head, 4)[0]
    if not HEAD < size <= MAX_HEAD:
        raise XvagError("This XVAG sound file's header is broken.")
    return parse(head + f.read(size - HEAD))


SADPCM_HEAD = bytes.fromhex("02000061")   # header flags 2 (interleave padded), version 0x61: the game's SADPCM streams


def build(original: Xvag, audio: bytes, samples: int, codec: int = SADPCM, block: int = 16) -> bytes:
    """A new XVAG with `audio`: the original's chunks in the same order, fmat's samples, size, codec and block
    changed (the rest of fmat kept), "a9in" left out unless the codec is still ATRAC9. A stream made SADPCM from
    another codec gets the header of the game's own SADPCM streams: flags and version SADPCM_HEAD and a 36-byte fmat
    ending in one layer of one bitstream (its ATRAC9 streams have flags 0, version 0x62 or 0x63, a 40-byte fmat)."""
    convert = codec == SADPCM and original.codec != SADPCM
    out = []
    for tag, body in original.chunks:
        if tag == b"a9in" and codec != ATRAC9:
            continue
        if tag == b"fmat":
            fm = bytearray(body)
            struct.pack_into("<5I", fm, 4, codec, samples, samples, block, original.rate)
            struct.pack_into("<I", fm, 24, len(audio))
            if convert:
                fm = fm[:28] + struct.pack("<II", 1, 1)
            body = bytes(fm)
        out.append(tag + struct.pack("<I", len(body)) + body)
    chunks = b"".join(out)
    offset = HEAD + len(chunks)
    rest = (original.head or SADPCM_HEAD).ljust(24, b"\0")[:24]
    if convert:
        rest = SADPCM_HEAD + rest[4:]
    return b"XVAG" + struct.pack("<I", offset) + rest + chunks + audio


def info(x: Xvag) -> dict:
    return {"codec": x.codec_name, "channels": x.channels, "rate": x.rate, "samples": x.samples,
            "seconds": round(x.seconds, 3)}


def is_xvag(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"XVAG"
    except OSError:
        return False
