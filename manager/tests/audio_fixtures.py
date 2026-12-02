"""Synthetic audio files for the sounds tests: XVAG streams, WAVs, AT9 headers, TBL/KEY/SKX archives, banks.
Nothing here comes from the game; the layouts follow the format facts in the phase 6 plan."""
import struct

SADPCM, ATRAC9 = 0x0E, 0x09
CPAN = bytes.fromhex("0400000000000000030000000c000000000000000100008000000000")
MD5 = bytes(range(16))
A9IN = bytes.fromhex("000400000004000000fe7a1ff0bda15500000100000001000000")


def chunk(tag: bytes, data: bytes) -> bytes:
    return tag + struct.pack("<I", len(data)) + data


def xvag(audio: bytes, channels=2, codec=SADPCM, samples=None, rate=48000, block=16, extra=None, fmat_extra=b"",
         head="02000061", tail=(1, 1)):
    """An XVAG file: header (`head`: bytes 8..11 as hex), fmat (ending in `tail`), the chunks in `extra` (default
    cpan + md5, plus a9in for ATRAC9), 0000, audio."""
    if samples is None:
        samples = len(audio) // 96 // max(channels, 1) * 168 if codec == SADPCM else 1000
    fmat = struct.pack("<9I", channels, codec, samples, samples, block, rate, len(audio), *tail) + fmat_extra
    if extra is None:
        extra = [(b"cpan", CPAN), (b"md5 ", MD5)] + ([(b"a9in", A9IN)] if codec == ATRAC9 else [])
    body = chunk(b"fmat", fmat) + b"".join(chunk(t, d) for t, d in extra) + chunk(b"0000", b"")
    offset = 0x20 + len(body)
    head = b"XVAG" + struct.pack("<I", offset) + bytes.fromhex(head) + bytes(20)
    return head + body + audio


def wav(frames: bytes, channels=2, rate=48000, bits=16, tag=1, extensible_sub=None) -> bytes:
    """A RIFF WAVE file; tag 1 PCM, 3 float, 0xFFFE extensible (with sub-format tag `extensible_sub`)."""
    align = channels * bits // 8
    fmt = struct.pack("<HHIIHH", tag, channels, rate, rate * align, align, bits)
    if tag == 0xFFFE:
        guid = struct.pack("<H", extensible_sub) + bytes.fromhex("000000001000800000aa00389b71")
        fmt += struct.pack("<HHI", 22, bits, 0) + guid
    body = b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"LIST", b"INFOjunk") + chunk(b"data", frames)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def at9(channels=1, rate=48000, samples=4800, data=b"\0" * 64) -> bytes:
    guid = bytes.fromhex("d242e147ba368d4d88fc61654f8c836c")
    fmt = struct.pack("<HHIIHH", 0xFFFE, channels, rate, 12000, 256, 0) + struct.pack("<HHI", 34, 256, 4) + guid \
        + bytes(12)
    body = b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"fact", struct.pack("<III", samples, 0, 0)) + chunk(b"data", data)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def tbl(records, sector=2048) -> bytes:
    """A .TBL: records [(value, type)], the end value after them."""
    head = bytearray(0x64)
    head[0:4] = b"STBL"
    head[4:8] = bytes.fromhex("01510500")
    struct.pack_into("<I", head, 8, len(records))
    struct.pack_into("<H", head, 0x18, sector)
    struct.pack_into("<I", head, 0x24, len(records))
    out = bytes(head) + b"".join(struct.pack("<IBB", v, 0, t) for v, t in records)
    return out + struct.pack("<I", 0) + bytes(6)


def key(entries) -> bytes:
    """A .KEY: entries [(name, script or None)], windows-1252."""
    lines = ['<?xml version="1.0" encoding="windows-1252"?>', "", "<!-- SKAT log key file for: t.kxt -->", "",
             '<SKATLOGKEY key="T">', "<SAMPLEFILES>"]
    for i, (name, script) in enumerate(entries):
        attr = f' script="{script}"' if script is not None else ""
        lines.append(f'<SAMPLEFILE value="{i}"{attr}>{name}</SAMPLEFILE>')
    lines += ["</SAMPLEFILES>", "</SKATLOGKEY>", ""]
    return "\r\n".join(lines).encode("cp1252")


def skx(clips, sector=2048) -> bytes:
    """An .SKX: one header sector, then each clip padded to whole sectors."""
    out = bytearray(b"SKEX" + bytes.fromhex("01510500") + bytes(sector - 8))
    for c in clips:
        out += c + bytes(-len(c) % sector)
    return bytes(out)


def bank(name=b"BP00_BG") -> bytes:
    out = bytearray(0x80)
    out[0x20:0x24] = b"SBlk"
    out[0x40:0x40 + len(name)] = name
    return bytes(out)


def bnk_wave(name: str, codec=0, channels=1, samples=100, loop_start=-1, rate=48000, fill=0x11,
             loop_end=None) -> bytes:
    """One bank waveform (format facts in the phase 10c plan): name room, the 0x38-byte block, the codec block and the
    sound (PCM: `samples` x channels 16-bit values of `fill`; ATRAC9: a small .AT9; codec 7: some bytes)."""
    raw = name.encode("latin-1") + b"\0"
    room = -(-len(raw) // 16) * 16
    first = (codec << 16) | (channels - 1)
    if loop_end is None:
        loop_end = 0 if loop_start == -1 else samples    # the game's looping sounds loop the whole sound
    if codec == 0:
        body = struct.pack("<IIIIIIiI", first, 1, 16, 0, samples, channels, loop_start, loop_end) + \
            bytes([fill]) * (samples * 2 * channels)
    elif codec == 1:
        riff = at9(channels, rate, samples)
        body = struct.pack("<IIIIIIIIIIiIII", first, 1, 0x80, 0, 0x80, 0xF00740FE, samples, channels, 0,
                           loop_end, loop_start, rate, 0x64, len(riff) - 0x64)
        body = body.ljust(0x90, b"\0") + riff
    else:
        body = struct.pack("<IIIIIIiI", first, 1, 16, 0, samples, channels, -1, 0) + bytes([fill]) * 96
    block = bytearray(0x38)
    struct.pack_into("<f", block, 0x20, 1.0)
    struct.pack_into("<I", block, 0x30, len(body))
    return struct.pack("<II", room, 0) + raw.ljust(room, b"\0") + bytes(block) + body


def bnk_file(waves, streams=(), extra_slots=(), version=0x34, name=b"TEST NSW") -> bytes:
    """A whole bank: `waves` (bnk_wave bytes) one after another 16-aligned in the data section, then the stream
    names `streams` (not aligned, as in the game); the waveform table lists each wave twice and each stream once,
    plus `extra_slots` (all ones = none). A str among `waves` is a stream name placed there, between waveforms (as
    806 of the game's are), starting off the 16-byte grid."""
    blob, slots = bytearray(), []
    for w in waves:
        if isinstance(w, str):
            blob += bytes(5)
            slots.append(len(blob))
            blob += w.encode("latin-1") + bytes(1)
            blob += bytes(-len(blob) % 16)
            continue
        slots += [len(blob), len(blob)]
        blob += w + bytes(-len(w) % 16)
    blob += b"\0" * 5
    for s in streams:
        slots.append(len(blob))
        blob += s.encode("latin-1") + b"\0"
    slots += list(extra_slots) + [0xFFFFFFFFFFFFFFFF]
    sblk = bytearray(0x200)
    sblk[0:4] = b"SBlk"
    struct.pack_into("<I", sblk, 4, version)
    sblk[0x20:0x20 + len(name)] = name
    table = b"".join(struct.pack("<Q", s) for s in slots)
    struct.pack_into("<QQ", sblk, 0x130, 0x200, 0x200 + len(table))
    sblk = bytes(sblk) + table
    sblk += bytes(-(0x20 + len(sblk)) % 0x1000)
    d_off = 0x20 + len(sblk)
    d_size = -(-max(len(blob), 1) // 0x1000) * 0x1000
    blob += bytes(d_size - len(blob))
    zlsd = b"ZLSD" + struct.pack("<III", 1, 0, 0x28) + bytes(0x20)
    head = struct.pack("<IIIIIIII", 3, 3, 0x20, len(sblk), d_off, d_size, d_off + d_size, len(zlsd))
    return head + sblk + bytes(blob) + zlsd
