r"""Sound banks (NSW/AUDIO/*.BNK): the short sounds the game keeps in memory (bat cracks, catches, menu clicks), read
and one sound replaced with new 16-bit PCM. Standard library only.

Settled on private copies of the game's 157 banks (2026-12-01); all numbers little-endian.

File: u32 3, u32 section count (3), then (u32 offset, u32 size) per section: the "SBlk" block (at 0x20), the sound
data, and a 0x30-byte "ZLSD" block. The data section's size is a whole number of 0x1000 bytes (its end is padding) and
the ZLSD block follows it.

SBlk: "SBlk", u32 version (0x32 or 0x34), ..., the bank's name at +0x20. At +0x130 two u64 offsets inside the SBlk
mark the start and the end of the "waveform table": u64 slots, each the offset of a waveform in the data section, or
all ones for none; a waveform used by several sounds has several slots. Nothing else in the bank points into the data
section (checked: no other copy of any offset), so moving a waveform means changing its slots only.

Waveform (at its offset in the data section, 16-byte aligned): u32 X (the name's room, a multiple of 16), u32 0, the
name (NUL-terminated, X bytes: "Bat Crack Hard_01.wav"), then a 0x38-byte block H whose u32 at +0x30 is the number of
bytes after it (the codec block and the sound), then the codec block C:
  u8 channels - 1, u8 0, u8 codec, u8 0 (codec 0 = PCM 16-bit, 1 = ATRAC9, 7 = another ADPCM), then
  PCM:    u32 1, u32 16 (bits), u32 0, u32 samples, u32 channels, i32 -1, u32 0, then the samples (interleaved)
  ATRAC9: u32 1, u32 0x80, u32 0, u32 0x80, u32 ATRAC9 config, u32 samples, u32 channels, u32 0, u32 loop end,
          i32 loop start (-1: no loop), u32 rate, u32 offset of the audio in the RIFF, u32 its size, zeros, and at
          C + 0x90 a whole RIFF WAVE .AT9 file (H's size = 0x90 + the RIFF's size).
Other slots point at a stream's name (a bank's sound that plays a .XVAG/.AT9 stream file): not a waveform.
PCM waveforms carry no rate: the game plays them at RATE (48000 Hz; checked in a test game, see the plan).
"""
import struct
from dataclasses import dataclass

RATE = 48000
PCM, ATRAC9, ADPCM7 = 0, 1, 7
CODECS = {PCM: "PCM", ATRAC9: "ATRAC9", ADPCM7: "ADPCM"}
TABLE_AT = 0x130               # inside the SBlk
SBLK = 0x20
ALIGN = 0x10
SECTION_ALIGN = 0x1000
MAX_SECONDS = 60
MAX_BANK = 24 * 1024 * 1024    # the biggest bank written: 23.8 MB played in a test game, 59 MB did not load


class BnkError(Exception):
    """A plain sentence: why a bank can't be read or a sound can't be put in it."""


@dataclass
class Wave:
    index: int          # its place among the bank's waveforms, in data order
    offset: int         # in the data section
    length: int         # bytes up to the end of its sound (not counting the padding after it)
    name: str
    codec: int
    channels: int
    samples: int
    rate: int           # RATE for PCM
    loops: bool
    loop_start: int = -1   # first sample of the loop, -1 none
    loop_end: int = 0      # the loop's end as the bank stores it (the whole sound: the sample count)

    @property
    def loops_whole(self) -> bool:
        """It loops, from its first sample to its last (every looping sound the game's banks have but two)."""
        return self.loops and self.loop_start == 0 and self.loop_end == self.samples

    @property
    def codec_name(self) -> str:
        return CODECS.get(self.codec, f"codec {self.codec}")

    @property
    def seconds(self) -> float:
        return self.samples / self.rate if self.rate else 0.0

    def as_dict(self) -> dict:
        return {"index": self.index, "name": self.name, "codec": self.codec_name, "channels": self.channels,
                "rate": self.rate, "seconds": round(self.seconds, 3), "loops": self.loops}


@dataclass
class Bank:
    data: bytes
    sections: list          # [(offset, size)] x 3
    table: tuple            # (start, end) of the waveform table, file offsets
    slots: list             # the table's values
    waves: list             # [Wave] in data order

    @property
    def data_offset(self) -> int:
        return self.sections[1][0]

    def find(self, key) -> list:
        """The waveforms a key means: an int (or "#12") is that index, a name matches any case, with or without
        ".wav" (every waveform of that name)."""
        if isinstance(key, int) or (isinstance(key, str) and key.startswith("#") and key[1:].isdigit()):
            n = key if isinstance(key, int) else int(key[1:])
            return [w for w in self.waves if w.index == n]
        want = plain_name(str(key))
        return [w for w in self.waves if plain_name(w.name) == want]


def plain_name(name: str) -> str:
    """The one rule that matches a sound's name: lower-case, a ".wav" at the end left out, then the spaces round it
    ("Stats In T1 .wav" -> "stats in t1"). The layer names a mod's WAV by the same rule."""
    name = name.lower()
    if name.endswith(".wav"):
        name = name[:-4]
    return name.strip()


def _u32(d, at) -> int:
    return struct.unpack_from("<I", d, at)[0]


def _up(n: int, k: int) -> int:
    return -(-n // k) * k


def _wave(d: bytes, base: int, offset: int, end: int):
    """The waveform at data offset `offset`, or None when the slot points at something else (a stream's name)."""
    at = base + offset
    if offset % ALIGN or at + 8 > end:
        return None
    room, zero = struct.unpack_from("<II", d, at)
    if room == 0 or room % ALIGN or room > 0x200 or zero != 0 or at + 8 + room + 0x38 + 0x20 > end:
        return None
    raw = d[at + 8:at + 8 + room]
    if b"\0" not in raw:
        return None
    name = raw.split(b"\0", 1)[0].decode("latin-1")
    h = at + 8 + room
    size = _u32(d, h + 0x30)
    c = h + 0x38
    first = _u32(d, c)
    codec, chm1 = (first >> 16) & 0xFF, first & 0xFF
    if first & 0xFF00FF00 or codec not in CODECS or at + 8 + room + 0x38 + size > end:
        return None
    length = 8 + room + 0x38 + size
    if codec == PCM:
        _, bits, _, samples, channels, loop, loop_end = struct.unpack_from("<IIIIIiI", d, c + 4)
        if bits != 16 or channels != chm1 + 1 or size != 0x20 + samples * 2 * channels:
            return None
        return Wave(0, offset, length, name, codec, channels, samples, RATE, loop != -1, loop, loop_end)
    if codec == ATRAC9:
        samples, channels, _, loop_end, loop_start, rate = struct.unpack_from("<IIIIiI", d, c + 0x18)
        if d[c + 0x90:c + 0x94] != b"RIFF" or channels != chm1 + 1:
            return None
        return Wave(0, offset, length, name, codec, channels, samples, rate, loop_start != -1, loop_start, loop_end)
    samples, channels = struct.unpack_from("<II", d, c + 0x10)
    return Wave(0, offset, length, name, codec, chm1 + 1, samples, 0, False)


def read(data: bytes) -> Bank:
    """The bank's sections, waveform table and waveforms (BnkError when it isn't a bank the manager knows)."""
    d = bytes(data)
    if len(d) < 0x200 or d[SBLK:SBLK + 4] != b"SBlk" or _u32(d, 0) != 3 or _u32(d, 4) != 3:
        raise BnkError("This is not a sound bank the manager can read.")
    sections = [struct.unpack_from("<II", d, 8 + 8 * i) for i in range(3)]
    (s_off, s_size), (d_off, d_size), (z_off, z_size) = sections
    if s_off != SBLK or d_off < s_off + s_size or z_off != d_off + d_size or z_off + z_size != len(d):
        raise BnkError("This sound bank's layout is not one the manager knows.")
    t0, t1 = struct.unpack_from("<QQ", d, SBLK + TABLE_AT)
    if not 0 < t0 <= t1 <= s_size or (t1 - t0) % 8:
        raise BnkError("This sound bank's list of sounds can't be read.")
    start, stop = SBLK + t0, SBLK + t1
    slots = list(struct.unpack_from(f"<{(t1 - t0) // 8}Q", d, start))
    waves = []
    for offset in sorted({s for s in slots if s < d_size}):
        w = _wave(d, d_off, offset, d_off + d_size)
        if w is not None:
            w.index = len(waves)
            waves.append(w)
    return Bank(d, sections, (start, stop), slots, waves)


def pcm_of(bank: Bank, wave: Wave) -> bytes:
    """A PCM waveform's samples (interleaved 16-bit)."""
    if wave.codec != PCM:
        raise BnkError("Only sounds stored as plain PCM can be read by the manager itself.")
    c = bank.data_offset + wave.offset + wave.length - wave.samples * 2 * wave.channels
    return bank.data[c:c + wave.samples * 2 * wave.channels]


def check_new(wave: Wave, channels: int, rate: int, frames: int) -> None:
    """BnkError when a sound of that shape can't go in place of `wave`."""
    if wave.codec not in (PCM, ATRAC9):
        raise BnkError(f"{wave.name} is stored in a format the manager can't write yet, so it can't be replaced.")
    if wave.loops:   # PCM loop fields written for a whole-sound loop were not heard to repeat in a test game
        raise BnkError(f"{wave.name} repeats in the game, and the manager can't make a new sound repeat yet, so it "
                       "can't be replaced.")
    if channels != wave.channels:
        raise BnkError(f"The new sound for {wave.name} needs {wave.channels} channel"
                       f"{'s' if wave.channels != 1 else ''}; it has {channels}.")
    if rate != RATE:
        raise BnkError(f"The new sound for {wave.name} needs to be {RATE} Hz; it is {rate} Hz.")
    if frames < 1 or frames > RATE * MAX_SECONDS:
        raise BnkError(f"The new sound for {wave.name} must be between a moment and {MAX_SECONDS} seconds long.")


ENTRY_EXTRA = 0x38 + 0x20     # after the name: the block with the byte count, the PCM codec block


def _entry_size(bank: Bank, wave: Wave, pcm_len: int) -> int:
    room = _u32(bank.data, bank.data_offset + wave.offset)
    samples = pcm_len // (2 * wave.channels)
    return 8 + room + ENTRY_EXTRA + samples * 2 * wave.channels


def _entry(bank: Bank, wave: Wave, pcm) -> bytes:
    """The waveform with its name and block H kept and `pcm` (16-bit, the wave's channels, RATE) as its sound (no
    loop: check_new refuses sounds that repeat)."""
    d, at = bank.data, bank.data_offset + wave.offset
    room = _u32(d, at)
    head = bytearray(d[at:at + 8 + room + 0x38])
    ch = wave.channels
    samples = len(pcm) // (2 * ch)
    block = struct.pack("<IIIIIIiI", ((PCM << 16) | (ch - 1)), 1, 16, 0, samples, ch, -1, 0)
    struct.pack_into("<I", head, 8 + room + 0x30, len(block) + samples * 2 * ch)
    return bytes(head) + block + bytes(memoryview(pcm)[:samples * 2 * ch])


def _plan(bank: Bank, sizes: dict) -> tuple:
    """Where everything goes when the waveforms at the offsets in `sizes` get entries of those sizes: ([(old offset,
    its room, new room)] in data order, [(old offset from which on, total shift)], new data size). A new entry that
    fits its old room stays there; a bigger one takes its room plus whole 16-byte steps, so all that follows moves by
    a multiple of 16 (stream names off the grid too)."""
    (_, _), (d_off, d_size), _ = bank.sections
    places, shifts, shift, used = [], [], 0, None
    for w in bank.waves:
        if w.offset not in sizes:
            continue
        nxt = min([x.offset for x in bank.waves if x.offset > w.offset] +
                  [s for s in bank.slots if w.offset < s < d_size] + [d_size])
        room = nxt - w.offset
        size = sizes[w.offset]
        new_room = room if size <= room else room + _up(size - room, ALIGN)
        if new_room != room:
            shift += new_room - room
            shifts.append((nxt, shift))
        places.append((w.offset, room, new_room))
    used = d_size + shift
    return places, shifts, d_size if shift == 0 else _up(used, SECTION_ALIGN)


def _changes(bank: Bank, changes) -> dict:
    """{offset: (wave, pcm or its length)} for (key, pcm or its length) changes; BnkError for a key that matches
    nothing or a sound that can't go in. A later change of the same waveform wins."""
    new: dict = {}
    for key, pcm in changes:
        found = bank.find(key)
        if not found:
            raise BnkError(f"This sound bank has no sound called {str(key)}.")
        size = pcm if isinstance(pcm, int) else len(pcm)
        for w in found:
            check_new(w, w.channels, RATE, size // (2 * w.channels))
            new[w.offset] = (w, pcm)
    return new


def size_limit(base_size: int) -> int:
    """The biggest a bank may become: MAX_BANK, or its own size when it is already bigger (a mod's whole copy): the
    cap is for what our sounds add."""
    return max(MAX_BANK, base_size)


def _check_size(bank: Bank, total: int) -> None:
    if total > size_limit(len(bank.data)):
        raise BnkError(f"With these sounds the sound bank would be bigger than {MAX_BANK / (1024 * 1024):.1f} MB "
                       f"({total / (1024 * 1024):.1f} MB); use fewer or shorter sounds.")


def planned_size(data, changes) -> int:
    """The size the bank would have with `changes` [(key, length of the new PCM in bytes)], nothing built and no
    size limit applied; BnkError for a key that matches nothing or a sound that can't go in."""
    bank = read(data)
    new = _changes(bank, changes)
    _, _, d_new = _plan(bank, {o: _entry_size(bank, w, n) for o, (w, n) in new.items()})
    (_, _), (d_off, _), (_, z_size) = bank.sections
    return d_off + d_new + z_size


def new_size(data, changes) -> int:
    """planned_size, and BnkError when that passes size_limit."""
    total = planned_size(data, changes)
    _check_size(read(data), total)
    return total


def replace(data, changes) -> bytes:
    """The bank with each (key, pcm) of `changes` put in: every waveform the key means (Bank.find) becomes 16-bit
    PCM at RATE with the original's channel count; a later change of the same waveform wins. A new sound that fits
    the old one's room is written there; a longer one moves everything after it by whole 16-byte steps (their table
    slots follow). BnkError, nothing built, when a key matches nothing, a sound can't go in or the bank would pass
    MAX_BANK. Written into one buffer (no copies of the whole bank on the way)."""
    bank = read(data)
    new = _changes(bank, changes)
    entries = {o: _entry(bank, w, pcm) for o, (w, pcm) in new.items()}
    places, shifts, d_new = _plan(bank, {o: len(e) for o, e in entries.items()})
    d = memoryview(bank.data)
    (_, _), (d_off, d_size), (z_off, z_size) = bank.sections
    total = d_off + d_new + z_size
    _check_size(bank, total)
    out = bytearray(total)
    out[:d_off] = d[:d_off]
    src = dst = 0                       # data-section offsets, old and new
    for offset, room, new_room in places:
        n = offset - src
        out[d_off + dst:d_off + dst + n] = d[d_off + src:d_off + offset]
        dst += n
        e = entries[offset]
        out[d_off + dst:d_off + dst + len(e)] = e
        dst += new_room                 # the rest of the room stays zero
        src = offset + room
    n = d_size - src
    out[d_off + dst:d_off + dst + n] = d[d_off + src:d_off + d_size]
    out[d_off + d_new:] = d[z_off:z_off + z_size]

    def where(o: int) -> int:
        s = 0
        for start, total_shift in shifts:
            if o >= start:
                s = total_shift
        return o + s

    for i, s in enumerate(bank.slots):
        if s < d_size:
            struct.pack_into("<Q", out, bank.table[0] + i * 8, where(s))
    struct.pack_into("<II", out, 16, d_off, d_new)
    struct.pack_into("<II", out, 24, d_off + d_new, z_size)
    return bytes(out)
