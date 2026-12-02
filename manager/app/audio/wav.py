"""RIFF WAVE files: the header of any PCM or float WAV (to read it in), 16-bit PCM out, and .AT9 headers.

A WAV the manager takes: format 1 (PCM, 8/16/24/32-bit), 3 (float, 32/64-bit) or 0xFFFE (extensible) holding one of
those; 1..16 channels; a rate of 1000..384000 Hz; a "data" chunk with at least one frame. .AT9: RIFF WAVE with format
0xFFFE and the ATRAC9 sub-format; "fact" holds the sample count.
"""
import os
import struct
from dataclasses import dataclass
from pathlib import Path

ATRAC9_GUID = bytes.fromhex("d242e147ba368d4d88fc61654f8c836c")
PCM_TAIL = bytes.fromhex("000000001000800000aa00389b71")   # the KSDATAFORMAT GUID after the 2-byte format tag
CANT_READ = "That file is not a WAV the manager can read; save it as a 16-bit PCM WAV and try again."


class WavError(Exception):
    """A plain sentence: why this WAV can't be used."""


@dataclass
class WavInfo:
    kind: str           # "int" or "float"
    channels: int
    rate: int
    bits: int
    data_offset: int
    data_size: int

    @property
    def frames(self) -> int:
        return self.data_size // (self.channels * self.bits // 8)

    @property
    def seconds(self) -> float:
        return self.frames / self.rate


def _chunks(f, size):
    """(tag, offset of data, size) of each chunk of a RIFF file of `size` bytes."""
    pos = 12
    while pos + 8 <= size:
        f.seek(pos)
        head = f.read(8)
        if len(head) < 8:
            return
        tag, n = head[:4], struct.unpack("<I", head[4:])[0]
        yield tag, pos + 8, min(n, size - pos - 8)
        pos += 8 + n + (n & 1)


def _riff(path):
    size = os.path.getsize(path)
    f = open(path, "rb")
    head = f.read(12)
    if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
        f.close()
        raise WavError(CANT_READ)
    return f, size


def read_header(path) -> WavInfo:
    try:
        f, size = _riff(path)
    except OSError:
        raise WavError("That file could not be read.") from None
    with f:
        fmt = data = None
        for tag, at, n in _chunks(f, size):
            if tag == b"fmt " and fmt is None:
                f.seek(at)
                fmt = f.read(min(n, 64))
            elif tag == b"data" and data is None:
                data = (at, n)
    if fmt is None or data is None or len(fmt) < 16:
        raise WavError(CANT_READ)
    tag, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", fmt)
    if tag == 0xFFFE:
        if len(fmt) < 40 or fmt[26:40] != PCM_TAIL:
            raise WavError(CANT_READ)
        tag = struct.unpack_from("<H", fmt, 24)[0]
    if tag == 1 and bits in (8, 16, 24, 32):
        kind = "int"
    elif tag == 3 and bits in (32, 64):
        kind = "float"
    else:
        raise WavError(CANT_READ)
    if not 1 <= channels <= 16 or not 1000 <= rate <= 384000:
        raise WavError(CANT_READ)
    info = WavInfo(kind, channels, rate, bits, data[0], data[1])
    if info.frames < 1:
        raise WavError("That WAV holds no sound.")
    return info


def write16(path, rate: int, channels: int, frames: bytes) -> None:
    """A 16-bit PCM WAV of interleaved little-endian frames (written whole; the caller makes it atomic)."""
    fmt = struct.pack("<HHIIHH", 1, channels, rate, rate * channels * 2, channels * 2, 16)
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 4 + 8 + len(fmt) + 8 + len(frames) + (len(frames) & 1)) + b"WAVE")
        f.write(b"fmt " + struct.pack("<I", len(fmt)) + fmt)
        f.write(b"data" + struct.pack("<I", len(frames)))
        f.write(frames)
        if len(frames) & 1:
            f.write(b"\0")


def at9_info(path) -> dict:
    """{"codec": "ATRAC9", channels, rate, samples, seconds} of an .AT9 file."""
    try:
        f, size = _riff(path)
    except OSError:
        raise WavError("That file could not be read.") from None
    with f:
        fmt = fact = None
        for tag, at, n in _chunks(f, size):
            if tag in (b"fmt ", b"fact"):
                f.seek(at)
                body = f.read(min(n, 64))
                if tag == b"fmt ":
                    fmt = body
                else:
                    fact = body
    if fmt is None or len(fmt) < 40 or struct.unpack_from("<H", fmt)[0] != 0xFFFE or fmt[24:40] != ATRAC9_GUID:
        raise WavError("This is not an ATRAC9 (.AT9) sound file.")
    channels, rate = struct.unpack_from("<HI", fmt, 2)
    samples = struct.unpack_from("<I", fact)[0] if fact and len(fact) >= 4 else 0
    return {"codec": "ATRAC9", "channels": channels, "rate": rate, "samples": samples,
            "seconds": round(samples / rate, 3) if rate else 0.0}


def is_wav(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            head = f.read(12)
        return head[:4] == b"RIFF" and head[8:12] == b"WAVE"
    except OSError:
        return False
