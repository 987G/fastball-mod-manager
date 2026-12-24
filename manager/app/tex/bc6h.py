r"""BC6H (BPTC float) blocks in numpy: the high-range colours of the stadiums' lighting textures (tx12 format 0x15).

Runs in the texture worker only, like pixels.py. A block is 16 bytes for 4x4 texels of red, green and blue as 16-bit
half floats, no alpha and nothing below zero (the unsigned kind; what the game's textures hold). Texels here are the
half floats' own bits as uint16 (view them as np.float16): equal bits, equal colour, and steps in them are close to
even steps for the eye.

The format is written after the public specification (Khronos, ARB_texture_compression_bptc): _LAYOUT is its Table.F,
the field each bit of a block goes to, _MODES its Table.MF. The partitions, anchors and index weights are BC7's.

Decoder: all 14 modes. Encoder: the four modes with one pair of endpoints and 4-bit indices (10-bit endpoints on their
own, or 11, 12 and 16 bits with the second endpoint as a difference from the first), the best of them per block. A
block whose colours lie on two different lines (a lamp's edge on a tinted wall) comes out a little softer than the
game's own tool would make it; encode_over() therefore keeps the game's bytes for every block a picture leaves as
it was.
"""
import re

import numpy as np

from . import pixels
from .pixels import _ANCH2, _PART2, _WEIGHTS, _range

HALF_MAX = 0x7BFF              # 65504, the largest half float: what the format can hold at most
# mode number: (endpoint 1 and up are differences from endpoint 0, two subsets, endpoint bits, difference bits r, g, b)
_MODES = {0: (True, True, 10, (5, 5, 5)), 1: (True, True, 7, (6, 6, 6)), 2: (True, True, 11, (5, 4, 4)),
          6: (True, True, 11, (4, 5, 4)), 10: (True, True, 11, (4, 4, 5)), 14: (True, True, 9, (5, 5, 5)),
          18: (True, True, 8, (6, 5, 5)), 22: (True, True, 8, (5, 6, 5)), 26: (True, True, 8, (5, 5, 6)),
          30: (False, True, 6, (6, 6, 6)), 3: (False, False, 10, (10, 10, 10)), 7: (True, False, 11, (9, 9, 9)),
          11: (True, False, 12, (8, 8, 8)), 15: (True, False, 16, (4, 4, 4))}
# the bits after the mode number, lowest first: a field and its bits [high:low], [low:high] when they are stored
# highest first, or one bit
_LAYOUT = {
    0: "g2[4],b2[4],b3[4],r0[9:0],g0[9:0],b0[9:0],r1[4:0],g3[4],g2[3:0],g1[4:0],b3[0],g3[3:0],b1[4:0],b3[1],b2[3:0],"
       "r2[4:0],b3[2],r3[4:0],b3[3]",
    1: "g2[5],g3[4],g3[5],r0[6:0],b3[0],b3[1],b2[4],g0[6:0],b2[5],b3[2],g2[4],b0[6:0],b3[3],b3[5],b3[4],r1[5:0],"
       "g2[3:0],g1[5:0],g3[3:0],b1[5:0],b2[3:0],r2[5:0],r3[5:0]",
    2: "r0[9:0],g0[9:0],b0[9:0],r1[4:0],r0[10],g2[3:0],g1[3:0],g0[10],b3[0],g3[3:0],b1[3:0],b0[10],b3[1],b2[3:0],"
       "r2[4:0],b3[2],r3[4:0],b3[3]",
    6: "r0[9:0],g0[9:0],b0[9:0],r1[3:0],r0[10],g3[4],g2[3:0],g1[4:0],g0[10],g3[3:0],b1[3:0],b0[10],b3[1],b2[3:0],"
       "r2[3:0],b3[0],b3[2],r3[3:0],g2[4],b3[3]",
    10: "r0[9:0],g0[9:0],b0[9:0],r1[3:0],r0[10],b2[4],g2[3:0],g1[3:0],g0[10],b3[0],g3[3:0],b1[4:0],b0[10],b2[3:0],"
        "r2[3:0],b3[1],b3[2],r3[3:0],b3[4],b3[3]",
    14: "r0[8:0],b2[4],g0[8:0],g2[4],b0[8:0],b3[4],r1[4:0],g3[4],g2[3:0],g1[4:0],b3[0],g3[3:0],b1[4:0],b3[1],b2[3:0],"
        "r2[4:0],b3[2],r3[4:0],b3[3]",
    18: "r0[7:0],g3[4],b2[4],g0[7:0],b3[2],g2[4],b0[7:0],b3[3],b3[4],r1[5:0],g2[3:0],g1[4:0],b3[0],g3[3:0],b1[4:0],"
        "b3[1],b2[3:0],r2[5:0],r3[5:0]",
    22: "r0[7:0],b3[0],b2[4],g0[7:0],g2[5],g2[4],b0[7:0],g3[5],b3[4],r1[4:0],g3[4],g2[3:0],g1[5:0],g3[3:0],b1[4:0],"
        "b3[1],b2[3:0],r2[4:0],b3[2],r3[4:0],b3[3]",
    26: "r0[7:0],b3[1],b2[4],g0[7:0],b2[5],g2[4],b0[7:0],b3[5],b3[4],r1[4:0],g3[4],g2[3:0],g1[4:0],b3[0],g3[3:0],"
        "b1[5:0],b2[3:0],r2[4:0],b3[2],r3[4:0],b3[3]",
    30: "r0[5:0],g3[4],b3[0],b3[1],b2[4],g0[5:0],g2[5],b2[5],b3[2],g2[4],b0[5:0],g3[5],b3[3],b3[5],b3[4],r1[5:0],"
        "g2[3:0],g1[5:0],g3[3:0],b1[5:0],b2[3:0],r2[5:0],r3[5:0]",
    3: "r0[9:0],g0[9:0],b0[9:0],r1[9:0],g1[9:0],b1[9:0]",
    7: "r0[9:0],g0[9:0],b0[9:0],r1[8:0],r0[10],g1[8:0],g0[10],b1[8:0],b0[10]",
    11: "r0[9:0],g0[9:0],b0[9:0],r1[7:0],r0[10:11],g1[7:0],g0[10:11],b1[7:0],b0[10:11]",
    15: "r0[9:0],g0[9:0],b0[9:0],r1[3:0],r0[10:15],g1[3:0],g0[10:15],b1[3:0],b0[10:15]"}


def _places(mode):
    """[(channel, endpoint, bit of its value)] for each bit after the mode number, lowest first."""
    out = []
    for name, end, a, b in re.findall(r"([rgb])([0-3])\[(\d+)(?::(\d+))?\]", _LAYOUT[mode]):
        a, b = int(a), int(b or a)                       # [high:low]: from low up; [low:high]: from high down
        run = range(b, a + 1) if a >= b else range(b, a - 1, -1)
        out += [("rgb".index(name), int(end), bit) for bit in run]
    return out


_FIELDS = {mode: _places(mode) for mode in _LAYOUT}


def _mode_bits(mode):
    return 2 if mode < 2 else 5


def _unquantized(x, bits):
    """Endpoint values of `bits` bits spread over 0..0xFFFF, as the format does it."""
    if bits >= 15:
        return x
    return np.where(x == 0, 0, np.where(x == (1 << bits) - 1, 0xFFFF, ((x << 15) + 0x4000) >> (bits - 1)))


def _decode_mode(bits, mode):
    delta, two, eb, db = _MODES[mode]
    n = len(bits)
    ends = 4 if two else 2
    e = np.zeros((n, 4, 3), np.int64)
    at = _mode_bits(mode)
    for k, (ch, end, bit) in enumerate(_FIELDS[mode]):
        e[:, end, ch] |= bits[:, at + k].astype(np.int64) << bit
    at += len(_FIELDS[mode])
    if delta:                                            # signed differences, wrapped at the endpoint's bits
        top = np.array([1 << (b - 1) for b in db])
        e[:, 1:] = (e[:, :1] + ((e[:, 1:] ^ top) - top)) & ((1 << eb) - 1)
    rows = np.arange(n)
    if two:
        part = (bits[:, at:at + 5].astype(np.int64) << np.arange(5)).sum(1)
        at += 5
        sub = _PART2[part].astype(np.int64)
    else:
        sub = np.zeros((n, 16), np.int64)
    ib = 3 if two else 4
    width = np.full((n, 16), ib)
    width[:, 0] -= 1
    if two:
        width[rows, _ANCH2[part]] -= 1
    start = at + np.cumsum(width, 1) - width
    idx = np.zeros((n, 16), np.int64)
    for j in range(ib):
        idx |= (bits[rows[:, None], np.minimum(start + j, 127)].astype(np.int64) * (j < width)) << j
    w = _WEIGHTS[ib][idx][..., None]
    e = _unquantized(e[:, :ends], eb)
    v = ((64 - w) * e[rows[:, None], 2 * sub] + w * e[rows[:, None], 2 * sub + 1] + 32) >> 6
    return (v * 31) >> 6


def decode_blocks(b):
    """BC6H blocks (n, 16) uint8 -> (n, 16, 3) uint16, half float bits; texel k = 4 * row + column. A block of a mode
    the format keeps back is black."""
    out = np.zeros((len(b), 16, 3), np.uint16)
    # a third to two thirds of a lighting texture is the black between its pieces: blocks of modes 3 and 0 whose
    # endpoints are all 0, which stay as they are
    words = np.ascontiguousarray(b).view("<u8")
    black = (words[:, 0] == 3) & (words[:, 1] & 1 == 0) | (words[:, 0] == 0) & (words[:, 1] & 0x1FFF == 0)
    lit = np.nonzero(~black)[0]
    bits = np.unpackbits(b[lit], axis=1, bitorder="little")
    low = b[lit, 0].astype(np.int64)
    mode = np.where(low & 3 < 2, low & 3, low & 31)
    for m in _MODES:
        sel = np.nonzero(mode == m)[0]
        if len(sel):
            out[lit[sel]] = _decode_mode(bits[sel], m)
    return out


# ---- encoding -------------------------------------------------------------------------------------------------------

_W4 = _WEIGHTS[4].astype(np.float32)
_MIDS = (_W4[1:] + _W4[:-1]) / 128                       # between two neighbouring places on the line, 0..1
_ONE_LINE = (3, 7, 11, 15)                               # the modes encode() writes
_ROUNDS = 2                                              # least-squares rounds after the first fit


def _quantized(v, bits):
    """The `bits`-bit code whose endpoint value lies nearest to v (n, 3), 0..0xFFFF."""
    if bits >= 15:
        return np.clip(np.floor(v + 0.5), 0, 0xFFFF).astype(np.int64)
    step = 1 << (16 - bits)
    code = np.clip(np.floor(v / step), 1, (1 << bits) - 1)       # a code stands for the middle of its step ...
    return np.where(v < 0.75 * step, 0, code).astype(np.int64)   # ... but 0 for 0


def _line(x, target, ends, mode):
    """One line of colours per block in one mode: x the texels (n, 16, 3) float32 half bits, target the same in the
    endpoints' range, ends its two ends. Returns (codes0, codes1, places, squared error); a block whose second
    endpoint is too far from the first for the mode has an endless error."""
    delta, _two, bits, db = _MODES[mode]
    e0, e1 = ends
    best = None
    for r in range(_ROUNDS + 1):
        q0, q1 = _quantized(np.clip(e0, 0, 0xFFFF), bits), _quantized(np.clip(e1, 0, 0xFFFF), bits)
        a, b = (_unquantized(q, bits).astype(np.float32) for q in (q0, q1))
        d = b - a
        dd = (d * d).sum(1)
        t = np.einsum("nkc,nc->nk", target - a[:, None], d) / np.where(dd > 0, dd, 1)[:, None]
        idx = np.searchsorted(_MIDS, t)
        swap = idx[:, 0] > 7                             # texel 0's place has its top bit left out: it must be 0
        idx = np.where(swap[:, None], 15 - idx, idx)
        q0, q1 = np.where(swap[:, None], q1, q0), np.where(swap[:, None], q0, q1)
        a, b = np.where(swap[:, None], b, a), np.where(swap[:, None], a, b)
        w = _W4[idx][..., None]
        y = np.floor(((64 - w) * a[:, None] + w * b[:, None] + 32) / 64)    # whole numbers under 2**24: exact
        y = np.floor(y * 31 / 64) - x
        err = (y * y).sum((1, 2))
        if delta:
            half = np.array([1 << (k - 1) for k in db])
            err = np.where(((q1 - q0 >= -half) & (q1 - q0 < half)).all(1), err, np.inf)
        if best is None:
            best = [q0, q1, idx, err]
        else:
            k = err < best[3]
            best = [np.where(k[:, None], n, o) for n, o in zip((q0, q1, idx), best)] + [np.where(k, err, best[3])]
        if r == _ROUNDS:
            break
        f = w[..., 0] / 64
        g = 1 - f
        a11, a12, a22 = (g * g).sum(1), (g * f).sum(1), (f * f).sum(1)
        b1, b2 = np.einsum("nk,nkc->nc", g, target), np.einsum("nk,nkc->nc", f, target)
        det = a11 * a22 - a12 * a12
        ok = np.abs(det) > 1e-3
        det = np.where(ok, det, 1.0)[:, None]
        e0 = np.where(ok[:, None], (a22[:, None] * b1 - a12[:, None] * b2) / det, a)
        e1 = np.where(ok[:, None], (a11[:, None] * b2 - a12[:, None] * b1) / det, b)
    return best


def _packed(mode, q0, q1, idx):
    """The blocks (n, 16) uint8 of one one-line mode."""
    delta, _two, eb, _db = _MODES[mode]
    n = len(q0)
    ends = (q0, (q1 - q0) & ((1 << eb) - 1) if delta else q1)
    bits = np.zeros((n, 128), np.uint8)
    at = _mode_bits(mode)
    for k in range(at):
        bits[:, k] = (mode >> k) & 1
    for k, (ch, end, bit) in enumerate(_FIELDS[mode]):
        bits[:, at + k] = (ends[end][:, ch] >> bit) & 1
    at += len(_FIELDS[mode])
    for k in range(16):
        for j in range(3 if k == 0 else 4):
            bits[:, at] = (idx[:, k] >> j) & 1
            at += 1
    return np.packbits(bits, axis=1, bitorder="little")


def encode_blocks(texels):
    """Texels (n, 16, 3) uint16 half float bits, each at most HALF_MAX -> BC6H blocks (n, 16) uint8."""
    n = len(texels)
    x = texels.astype(np.float32)
    # the format's last step is value * 31 // 64: aim for the middle of what comes out as x (0 is 0)
    target = np.where(x > 0, (x + 0.5) * (64 / 31), 0).astype(np.float32)
    ends = [e * 256 for e in _range(target / 256)]       # smaller numbers for its squares of squares
    fits = [_line(x, target, ends, mode) for mode in _ONE_LINE]
    choice = np.argmin(np.stack([f[3] for f in fits]), 0)
    out = np.empty((n, 16), np.uint8)
    for k, mode in enumerate(_ONE_LINE):
        sel = np.nonzero(choice == k)[0]
        if len(sel):
            out[sel] = _packed(mode, *(v[sel] for v in fits[k][:3]))
    return out


# ---- pictures -------------------------------------------------------------------------------------------------------

FMT = 0x15
WHITE = 0.995                  # the preview's white: this share of the lit texels is no brighter
SAY_EVERY = 1 << 14            # blocks encoded between two progress lines


def _stored(data, w, h, top):
    """The mip's blocks (rows * cols, 16) uint8 in reading order, and rows and cols of blocks."""
    width_bytes, rows = pixels.layout(FMT, w, h)
    linear = pixels.deswizzle(data, width_bytes, rows, pixels.block_gobs(FMT, h, top))
    return np.frombuffer(linear, np.uint8).reshape(-1, 16), rows, width_bytes // 16


def _texels(blocks):
    out = np.empty((len(blocks), 16, 3), np.uint16)

    def job(at):
        out[at:at + pixels.BATCH] = decode_blocks(blocks[at:at + pixels.BATCH])
    pixels._run([lambda at=at: job(at) for at in range(0, len(blocks), pixels.BATCH)])
    return out


def decode(w, h, data, top=None, every=1):
    """One mip of one layer, block-linear as the game stores it, as an (h, w, 3) uint16 picture of half float bits.
    top: the texture's height when this is a smaller mip. every: only each such block, across and down, for a small
    picture of a big texture; it is that many times smaller."""
    blocks, rows, cols = _stored(data, w, h, top)
    if every > 1:
        blocks = blocks.reshape(rows, cols, 16)[::every, ::every]
        rows, cols = blocks.shape[:2]
        blocks, w, h = np.ascontiguousarray(blocks).reshape(-1, 16), cols * 4, rows * 4
    pic = _texels(blocks).reshape(rows, cols, 4, 4, 3).transpose(0, 2, 1, 3, 4).reshape(rows * 4, cols * 4, 3)
    return np.ascontiguousarray(pic[:h, :w])


def encode_over(w, h, data, picture, top=None, say=None, box=None):
    """(the mip's block-linear bytes with `picture` (h, w, 3 uint16 half float bits) in place of what it held, how
    many blocks that changed). A block whose texels are all what they were keeps its bytes, so an export put back
    unchanged gives the game's own texture. box (left, top, right, bottom): only this part of the picture counts, the
    rest stays what it was. say(done, total) is called as the encoding goes on."""
    blocks, rows, cols = _stored(data, w, h, top)
    pic = np.minimum(picture, HALF_MAX)
    if (rows * 4, cols * 4) != (h, w):
        pic = np.pad(pic, ((0, rows * 4 - h), (0, cols * 4 - w), (0, 0)), mode="edge")
    new = pic.reshape(rows, 4, cols, 4, 3).transpose(0, 2, 1, 3, 4).reshape(-1, 16, 3)
    inside = np.ones((rows * 4, cols * 4), bool)         # texels past the picture's edge don't count
    inside[h:], inside[:, w:] = False, False
    inside = inside.reshape(rows, 4, cols, 4).transpose(0, 2, 1, 3).reshape(-1, 16)
    old = _texels(blocks)
    if box is not None:
        part = np.zeros((rows * 4, cols * 4), bool)
        part[box[1]:box[3], box[0]:box[2]] = True
        part = part.reshape(rows, 4, cols, 4).transpose(0, 2, 1, 3).reshape(-1, 16)
        new = np.where(part[..., None], new, old)
    changed = np.nonzero(((new != old).any(2) & inside).any(1))[0]
    out = blocks.copy()
    for at in range(0, len(changed), SAY_EVERY):
        batch = changed[at:at + SAY_EVERY]
        parts = np.array_split(batch, max(1, min(pixels.THREADS, len(batch) // 256)))

        def job(part):
            out[part] = encode_blocks(new[part])
        pixels._run([lambda p=p: job(p) for p in parts])
        if say is not None:
            say(min(at + SAY_EVERY, len(changed)), len(changed))
    return pixels.swizzle(out.tobytes(), cols * 16, rows, pixels.block_gobs(FMT, h, top)), len(changed)


def toned(picture):
    """The picture for the eye, (h, w, 4) uint8: white is the light WHITE of the lit texels stay under, each
    texture's own, so a dim one shows as well as a bright one."""
    step = max(1, min(picture.shape[:2]) // 1024)        # about a million texels tell as much as all of them
    counts = np.bincount(picture[::step, ::step].max(2).reshape(-1), minlength=HALF_MAX + 1)
    counts[0] = 0
    lit = np.cumsum(counts)
    level = int(np.searchsorted(lit, lit[-1] * WHITE)) if lit[-1] else HALF_MAX
    value = np.arange(HALF_MAX + 1, dtype=np.uint16).view(np.float16).astype(np.float64)
    table = np.floor(np.clip(value / value[max(level, 1)], 0, 1) ** (1 / 2.2) * 255 + 0.5).astype(np.uint8)
    out = np.full((*picture.shape[:2], 4), 255, np.uint8)

    def job(at):
        out[at:at + 256, :, :3] = np.take(table, picture[at:at + 256])
    pixels._run([lambda at=at: job(at) for at in range(0, len(picture), 256)])
    return out
