"""Synthetic NSO modules (game\\exefs\\main, sdk) for tests: made-up words, our own writer."""
import struct


def lz4_literals(data: bytes) -> bytes:
    """One LZ4 block holding `data` as a single literal run (valid LZ4, no matches)."""
    n = len(data)
    if n < 15:
        return bytes([n << 4]) + data
    out = bytearray([0xF0])
    rest = n - 15
    while rest >= 255:
        out.append(255)
        rest -= 255
    out.append(rest)
    return bytes(out) + data


def make_nso(text: bytes, compressed: bool = True, ro: bytes = b"RODATA__", data: bytes = b"DATA",
             text_block: bytes | None = None) -> bytes:
    """An NSO0 file: header, then the text, ro and data segments (LZ4 blocks when `compressed`;
    `text_block`: the text's stored block as given)."""
    segs = [text, ro, data]
    stored = [lz4_literals(s) if compressed else s for s in segs]
    if text_block is not None:
        stored[0] = text_block
    header = bytearray(0x100)
    header[0:4] = b"NSO0"
    struct.pack_into("<I", header, 0x0C, 0b111 if compressed else 0)
    offset, memory = 0x100, 0
    for i, (seg, raw) in enumerate(zip(segs, stored)):
        struct.pack_into("<III", header, 0x10 + i * 0x10, offset, memory, len(seg))
        struct.pack_into("<I", header, 0x60 + i * 4, len(raw))
        offset += len(raw)
        memory += (len(seg) + 0xFFF) & ~0xFFF
    return bytes(header) + b"".join(stored)


def words(*values: int) -> bytes:
    """Little-endian instruction words."""
    return b"".join(struct.pack("<I", v) for v in values)
