r"""Texture pixels: Tegra block-linear swizzle, decode and encode of the game's BC1, BC3, BC4, BC7 and RGBA8 textures,
mip chains, resizing, the loading preview and the average colour.

Needs numpy, so it runs only in the texture worker under the Fastball setup's Python; the manager never imports it.
Pictures are numpy arrays (height, width, 4) of uint8 RGBA. Formats are tx12.FORMATS codes.

Block-linear (what tx12 stores and the game reads, tx12's docstring): a mip is rows of blocks (4x4 texels for BCn,
one texel for RGBA8), `width_bytes` bytes a row; those bytes are laid in GOBs of 64 bytes x 8 rows, GOBs stacked in
blocks of 1..16 GOBs (the smallest power of two covering the mip's rows, at most 16), blocks left to right, then the
next band; padded to whole blocks (tx12.mip_size). Inside a GOB: its left and right 32 bytes, each as 4 pairs of
rows, each pair as its two 16-byte columns, each column's two rows one after the other.

Decoders: after mods/rtts-equipment render/tx12.py (BC1, BC3, BC4 and all eight BC7 modes in numpy), run in batches.
BC7 encoder: modes 6, 5 and 4, from Fastball 0.2.1's tools/make_prompts.py (MIT; docs/public/THIRD_PARTY_NOTICES.md)
by way of mods/rtts-equipment render/bc7.py. Changed: indices by projection onto the endpoint line (not a distance to
every palette entry), one least-squares round, batches of blocks in float32 on a few threads (a 4096 a side BC7
texture in about 4 s), every texel's colour counts the same (a game texture's alpha is often a mask, not coverage),
the principal axis found from the covariance (starting from the colour range finds nothing when channels run
opposite ways), and mode 6's p-bit keeps alpha 0 and 255 exact. BC1, BC3 and BC4 encoders: our own, the same fit
(range on the principal axis, then least squares on the indices found) with the format's endpoints and palette. BC1
keeps one-bit alpha: a block with texels under 128 alpha uses three colours and see-through black.
"""
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .tx12 import FORMATS, TexError, max_mips, mip_dims
from .tx12 import block_gobs as tx12_block_gobs

REFUSED = "This texture uses a format the manager can't change yet."
CODECS = {0x02: "rgba8", 0x05: "bc1", 0x0D: "bc1", 0x06: "bc3", 0x07: "bc3", 0x13: "bc4", 0x16: "bc7"}
BATCH = 1 << 14                 # blocks per numpy pass: bounds memory on the biggest textures
THREADS = max(1, min(6, (os.cpu_count() or 2) // 2))   # passes at once (numpy lets go of the GIL in its loops)


def _run(jobs):
    """Runs the callables, a few at a time when there are several."""
    if len(jobs) < 2 or THREADS < 2:
        for job in jobs:
            job()
        return
    with ThreadPoolExecutor(min(THREADS, len(jobs))) as pool:
        for _ in pool.map(lambda job: job(), jobs):
            pass


def _codec(fmt):
    codec = CODECS.get(fmt)
    if codec is None:
        raise TexError(REFUSED)
    return codec


def check_picture(rgba):
    """The picture itself (not a copy) when it is an (h, w, 4) uint8 RGBA array of at least 1x1; TexError
    otherwise."""
    if not (isinstance(rgba, np.ndarray) and rgba.dtype == np.uint8 and rgba.ndim == 3 and rgba.shape[2] == 4
            and rgba.shape[0] > 0 and rgba.shape[1] > 0):
        raise TexError("A texture picture must be red, green, blue and alpha at 8 bits each.")
    return rgba


_picture = check_picture


# ---- block-linear ---------------------------------------------------------------------------------------------------

def layout(fmt, w, h):
    """(bytes per row of blocks, rows of blocks) of a w x h mip of `fmt`: what swizzle and deswizzle take."""
    f = FORMATS.get(fmt)
    if f is None:
        raise TexError(REFUSED)
    if not (0 < w < 0x10000 and 0 < h < 0x10000):
        raise TexError("A texture must be 1 to 65535 pixels a side.")
    return -(-w // f.block_w) * f.block_bytes, -(-h // f.block_h)


def block_gobs(fmt, h, top=None):
    """GOBs per block of an h pixels tall mip of `fmt`: what swizzle and deswizzle take as block_height. top: the
    height in pixels of the texture's mip 0, for a smaller mip (tx12.block_gobs); without it the mip is a mip 0."""
    f = FORMATS.get(fmt)
    if f is None:
        raise TexError(REFUSED)
    return tx12_block_gobs(-(-h // f.block_h), top and -(-top // f.block_h))


def _shape(width_bytes, rows, bh):
    if width_bytes <= 0 or rows <= 0:
        raise TexError("A texture must be at least one pixel a side.")
    bh = bh or tx12_block_gobs(rows)
    return -(-rows // (8 * bh)), bh, -(-width_bytes // 64)


def swizzle(linear, width_bytes, rows, block_height=None):
    """Rows of blocks, one after another (rows x width_bytes bytes) -> the game's block-linear bytes, padded to whole
    blocks of GOBs (tx12.mip_size of the mip). block_height: block_gobs() of the mip; without it the mip is laid out
    as a mip 0, which is wrong for some smaller mips of a texture whose height is not a power of two."""
    bands, bh, gx = _shape(width_bytes, rows, block_height)
    src = np.frombuffer(linear, np.uint8)
    if src.size != width_bytes * rows:
        raise TexError("A texture's pixels don't fill its size.")
    pad = np.zeros((bands * bh * 8, gx * 64), np.uint8)
    pad[:rows, :width_bytes] = src.reshape(rows, width_bytes)
    # row = ((band * bh + gob) * 4 + pair) * 2 + odd; byte = (gob_x * 2 + half) * 32 + sixteen * 16 + byte
    # address order: band, gob_x, gob, half, pair, sixteen, odd, byte
    return pad.reshape(bands, bh, 4, 2, gx, 2, 2, 16).transpose(0, 4, 1, 5, 2, 6, 3, 7).tobytes()


def _deswizzled(data, width_bytes, rows, bh=None):
    bands, bh, gx = _shape(width_bytes, rows, bh)
    size = bands * bh * 8 * gx * 64
    src = np.frombuffer(data, np.uint8)
    if src.size < size:
        raise TexError("A texture's data is cut short.")
    tiles = src[:size].reshape(bands, gx, bh, 2, 4, 2, 2, 16).transpose(0, 2, 4, 6, 1, 3, 5, 7)
    return tiles.reshape(bands * bh * 8, gx * 64)[:rows, :width_bytes]


def deswizzle(data, width_bytes, rows, block_height=None):
    """Block-linear bytes (a mip as the game stores it; anything after it is ignored) -> rows of blocks, one after
    another (rows x width_bytes bytes)."""
    return _deswizzled(data, width_bytes, rows, block_height).tobytes()


# ---- decoding (after mods/rtts-equipment render/tx12.py) ---------------------------------------------------------------

def _rgb565(c):
    """(N,) 16-bit colours -> (N, 3) 8-bit, bits replicated."""
    r, g, b = (c >> 11) & 31, (c >> 5) & 63, c & 31
    return np.stack([(r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)], 1)


def _colour_blocks(c, four):
    """BC1 colour blocks (N, 8) -> (N, 16, 4); texel k = 4 * row + column. four: always four colours (BC3's colour
    half); otherwise c0 <= c1 means three colours and see-through black."""
    c = c.astype(np.int64)
    c0, c1 = c[:, 0] | (c[:, 1] << 8), c[:, 2] | (c[:, 3] << 8)
    p0, p1 = _rgb565(c0), _rgb565(c1)
    pal = np.zeros((len(c), 4, 4), np.int64)
    pal[:, 0, :3], pal[:, 1, :3] = p0, p1
    pal[:, 2, :3], pal[:, 3, :3] = (2 * p0 + p1) // 3, (p0 + 2 * p1) // 3
    pal[:, :, 3] = 255
    if not four:
        three = c0 <= c1
        pal[three, 2, :3] = ((p0 + p1) // 2)[three]
        pal[three, 3] = 0
    lut = c[:, 4] | (c[:, 5] << 8) | (c[:, 6] << 16) | (c[:, 7] << 24)
    idx = (lut[:, None] >> (2 * np.arange(16))[None, :]) & 3
    return np.take_along_axis(pal, idx[:, :, None], 1)


def _alpha_blocks(a):
    """BC4 / BC3-alpha blocks (N, 8) -> (N, 16) values."""
    a = a.astype(np.int64)
    a0, a1 = a[:, 0], a[:, 1]
    pal = np.zeros((len(a), 8), np.int64)
    pal[:, 0], pal[:, 1] = a0, a1
    for i in range(1, 7):
        pal[:, i + 1] = ((7 - i) * a0 + i * a1) // 7
    six = a0 <= a1
    for i in range(1, 5):
        pal[six, i + 1] = (((5 - i) * a0 + i * a1) // 5)[six]
    pal[six, 6], pal[six, 7] = 0, 255
    lut = np.zeros(len(a), np.int64)
    for i in range(6):
        lut |= a[:, 2 + i] << (8 * i)
    idx = (lut[:, None] >> (3 * np.arange(16))[None, :]) & 7
    return np.take_along_axis(pal, idx, 1)


# BC7 (BPTC) tables of the format itself: which subset each of the 16 texels belongs to for the 64 two-subset and
# 64 three-subset partitions, and the anchor texel (one index bit fewer) of the second and third subsets.
_P2 = ('001100110011001100010001000100010111011101110111000100110011011100000001000100110011011101111111'
       '000100110111111100000001001101110000000000010011001101111111111100000001011111110000000000010111'
       '000101111111111100000000111111110000111111111111000000000000111100001000111011110111000100000000'
       '000000001000111001110011000100000011000100000000000010001100111000000000100011000111001100110001'
       '001100010001000000001000100011000110011001100110001101100110110000010111111010000000111111110000'
       '011100011000111000111001100111000101010101010101000011110000111101011010010110100011001111001100'
       '001111000011110001010101101010100110100101101001010110101010010101110011110011100001001111001000'
       '001100100100110000111011110111000110100110010110001111001100001101100110100110010000011001100000'
       '010011100100000000100111001000000000001001110010000001001110010001101100100100110011011011001001'
       '011000111001110000111001110001100110110011001001011000110011100101111110100000010001100011100111'
       '0000111100110011001100111111000000100010111011100100010001110111')
_P3 = ('001100110221222200010011221122210000200122112211022200220011011100000000112211220011001100220022'
       '002200221111111100110011221122110000000011112222000011111111222200001111222222220012001200120012'
       '011201120112011201220122012201220011011211221222001120012200222000010011011211220111001120012200'
       '000011221122112200220022002211110111011102220222000100012221222100000011012201220000110022102210'
       '012201220011000000120012112222220110122112210110000001101221122100221102110200220110011020022222'
       '001101220122001100002000221122210000000211221222022200220012001100110012002202220120012001200120'
       '000011112222000001201201201201200120201212010120001122001122001100111122220000110101010122222222'
       '000000002121212100221122002211220022001100220011022012210220122101012222222201010000212121212121'
       '010101010101222202220111022201110002111200021112000021122112211202220111011102220002111211120002'
       '011001100110222200000000211221120110011022222222002200110011002200221122112200220000000000002112'
       '0002000100020001022212220222122201012222222222220111201122012220')
_A2 = [15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 2, 8, 2, 2, 8, 8, 15, 2, 8, 2, 2, 8, 8, 2, 2,
       15, 15, 6, 8, 2, 8, 15, 15, 2, 8, 2, 2, 2, 15, 15, 6, 6, 2, 6, 8, 15, 15, 2, 2, 15, 15, 15, 15, 15, 2, 2, 15]
_A3A = [3, 3, 15, 15, 8, 3, 15, 15, 8, 8, 6, 6, 6, 5, 3, 3, 3, 3, 8, 15, 3, 3, 6, 10, 5, 8, 8, 6, 8, 5, 15, 15,
        8, 15, 3, 5, 6, 10, 8, 15, 15, 3, 15, 5, 15, 15, 15, 15, 3, 15, 5, 5, 5, 8, 5, 10, 5, 10, 8, 13, 15, 12, 3, 3]
_A3B = [15, 8, 8, 3, 15, 15, 3, 8, 15, 15, 15, 15, 15, 15, 15, 8, 15, 8, 15, 3, 15, 8, 15, 8, 3, 15, 6, 10, 15, 15, 10, 8,
        15, 3, 15, 10, 10, 8, 9, 10, 6, 15, 8, 15, 3, 6, 6, 8, 15, 3, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 3, 15, 15, 8]
_PART2 = np.frombuffer(_P2.encode(), np.uint8).reshape(64, 16) - 48
_PART3 = np.frombuffer(_P3.encode(), np.uint8).reshape(64, 16) - 48
_ANCH2, _ANCH3A, _ANCH3B = np.array(_A2), np.array(_A3A), np.array(_A3B)
# mode: subsets, partition bits, rotation bits, index-selection bits, colour bits, alpha bits, p-bits per endpoint,
#       p-bits shared per subset, index bits, second index bits
_BC7 = {0: (3, 4, 0, 0, 4, 0, 1, 0, 3, 0), 1: (2, 6, 0, 0, 6, 0, 0, 1, 3, 0), 2: (3, 6, 0, 0, 5, 0, 0, 0, 2, 0),
        3: (2, 6, 0, 0, 7, 0, 1, 0, 2, 0), 4: (1, 0, 2, 1, 5, 6, 0, 0, 2, 3), 5: (1, 0, 2, 0, 7, 8, 0, 0, 2, 2),
        6: (1, 0, 0, 0, 7, 7, 1, 0, 4, 0), 7: (2, 6, 0, 0, 5, 5, 1, 0, 2, 0)}
_WEIGHTS = {2: np.array([0, 21, 43, 64]), 3: np.array([0, 9, 18, 27, 37, 46, 55, 64]),
            4: np.array([0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64])}


def _bc7_mode(bits, m):
    """The blocks of one mode, as their 128 bits each (n, 128), lowest bit first -> (n, 16, 4) RGBA."""
    ns, pb, rb, isb, cb, ab, epb, spb, ib, ib2 = _BC7[m]
    n = len(bits)
    pos = m + 1
    rows = np.arange(n)[:, None]

    def take(k):
        nonlocal pos
        v = (bits[:, pos:pos + k].astype(np.int64) << np.arange(k)).sum(1) if k else np.zeros(n, np.int64)
        pos += k
        return v

    part, rot, swap = take(pb), take(rb), take(isb)
    ne = 2 * ns
    ep = np.zeros((n, ne, 4), np.int64)
    for ch in range(3):
        for e in range(ne):
            ep[:, e, ch] = take(cb)
    for e in range(ne):
        ep[:, e, 3] = take(ab)
    cbits, abits = cb, ab
    if epb:                                          # one p-bit per endpoint: the lowest bit of all its channels
        for e in range(ne):
            ep[:, e] = (ep[:, e] << 1) | take(1)[:, None]
        cbits, abits = cb + 1, ab + 1 if ab else 0
    if spb:                                          # one p-bit per subset, shared by its two endpoints
        for s in range(ns):
            ep[:, 2 * s:2 * s + 2] = (ep[:, 2 * s:2 * s + 2] << 1) | take(1)[:, None, None]
        cbits = cb + 1
    ep[..., :3] = (ep[..., :3] << (8 - cbits)) | (ep[..., :3] >> (2 * cbits - 8))
    if ab:
        ep[..., 3] = (ep[..., 3] << (8 - abits)) | (ep[..., 3] >> (2 * abits - 8))
    else:
        ep[..., 3] = 255

    sub = np.zeros((n, 16), np.int64) if ns == 1 else (_PART2 if ns == 2 else _PART3)[part].astype(np.int64)
    anchor = np.zeros((n, 16), bool)
    anchor[:, 0] = True
    if ns == 2:
        anchor[rows[:, 0], _ANCH2[part]] = True
    elif ns == 3:
        anchor[rows[:, 0], _ANCH3A[part]] = True
        anchor[rows[:, 0], _ANCH3B[part]] = True

    def indices(k, anchors):
        """16 indices of k bits each, the anchors one bit shorter, read from the current position."""
        nonlocal pos
        width = k - anchors
        start = pos + np.cumsum(width, 1) - width
        idx = np.zeros((n, 16), np.int64)
        for j in range(k):
            idx |= (bits[rows, np.minimum(start + j, 127)].astype(np.int64) * (j < width)) << j
        pos += 16 * k - int(anchors[0].sum())
        return idx

    i1 = indices(ib, anchor)
    w1 = _WEIGHTS[ib][i1]
    wc = wa = w1
    if ib2:                                          # modes 4 and 5: colour and alpha have their own indices
        first = np.zeros((n, 16), bool)
        first[:, 0] = True
        w2 = _WEIGHTS[ib2][indices(ib2, first)]
        use2 = (swap == 1)[:, None]
        wc, wa = np.where(use2, w2, w1), np.where(use2, w1, w2)
    e0 = ep[rows, 2 * sub]
    e1 = ep[rows, 2 * sub + 1]
    out = np.empty((n, 16, 4), np.int64)
    out[..., :3] = ((64 - wc)[..., None] * e0[..., :3] + wc[..., None] * e1[..., :3] + 32) >> 6
    out[..., 3] = ((64 - wa) * e0[..., 3] + wa * e1[..., 3] + 32) >> 6
    for r in (1, 2, 3):                              # rotation: alpha changes places with red, green or blue
        k = rot == r
        if k.any():
            a = out[k, :, 3].copy()
            out[k, :, 3] = out[k, :, r - 1]
            out[k, :, r - 1] = a
    return out


def _bc7_blocks(b):
    """BC7 blocks (N, 16) uint8 -> (N, 16, 4); texel k = 4 * row + column. A block with no mode bit is see-through
    black."""
    bits = np.unpackbits(b, axis=1, bitorder='little')
    first = b[:, 0].astype(np.int64)
    mode = np.full(len(b), 8)
    for m in range(7, -1, -1):
        mode[(first >> m) & 1 == 1] = m              # the lowest set bit of the first byte
    out = np.zeros((len(b), 16, 4), np.int64)
    for m in range(8):
        sel = np.nonzero(mode == m)[0]
        if len(sel):
            out[sel] = _bc7_mode(bits[sel], m)
    return out


def _decode_blocks(codec, b):
    if codec == "bc1":
        return _colour_blocks(b, False)
    if codec == "bc3":
        px = _colour_blocks(b[:, 8:], True)
        px[:, :, 3] = _alpha_blocks(b[:, :8])
        return px
    if codec == "bc4":                               # one channel, shown grey and opaque
        v = _alpha_blocks(b)
        return np.stack([v, v, v, np.full_like(v, 255)], 2)
    return _bc7_blocks(b)


def decode(fmt, w, h, data, linear=False, top=None):
    """One mip of `fmt`, w x h, as an (h, w, 4) uint8 RGBA picture. data: the mip as the game stores it
    (block-linear; anything after it, such as the smaller mips of a chain, is ignored), or with linear=True rows of
    blocks one after another (what encode returns). BC4 comes out grey (its value in red, green and blue) and opaque.
    top: the height in pixels of the texture's mip 0 when this is a smaller mip (block_gobs).
    Refuses formats it can't change (ASTC, 0x14, 0x15, unknown) like tx12.write does."""
    codec = _codec(fmt)
    width_bytes, rows = layout(fmt, w, h)
    if linear:
        buf = np.frombuffer(data, np.uint8)
        if buf.size < width_bytes * rows:
            raise TexError("A texture's data is cut short.")
        buf = buf[:width_bytes * rows].reshape(rows, width_bytes)
    else:
        buf = _deswizzled(data, width_bytes, rows, block_gobs(fmt, h, top))
    if codec == "rgba8":
        return np.ascontiguousarray(buf).reshape(h, w, 4).copy()
    size = FORMATS[fmt].block_bytes
    cols = width_bytes // size
    blocks = np.ascontiguousarray(buf).reshape(rows * cols, size)
    texels = np.empty((rows * cols, 16, 4), np.uint8)

    def job(at):
        texels[at:at + BATCH] = _decode_blocks(codec, blocks[at:at + BATCH])
    _run([lambda at=at: job(at) for at in range(0, len(blocks), BATCH)])
    image = texels.reshape(rows, cols, 4, 4, 4).transpose(0, 2, 1, 3, 4).reshape(rows * 4, cols * 4, 4)
    return np.ascontiguousarray(image[:h, :w])


# ---- encoding -------------------------------------------------------------------------------------------------------

def _range(x, wt=None):
    """Endpoints at the two ends of the texels x (n, 16, c) along their principal axis; wt (n, 16): only texels with
    weight count (None: all)."""
    seen = None if wt is None else wt > 0
    if x.shape[2] == 1:                              # one channel: its smallest and largest value
        v = x[..., 0]
        if seen is None:
            return v.min(1)[:, None], v.max(1)[:, None]
        lo, hi = np.where(seen, v, np.inf).min(1), np.where(seen, v, -np.inf).max(1)
        return np.nan_to_num(lo, posinf=0)[:, None], np.nan_to_num(hi, neginf=0)[:, None]
    if wt is None:
        mean = x.mean(1)
        d = x - mean[:, None]
        dw = d
    else:
        mean = (x * wt[..., None]).sum(1) / np.maximum(wt.sum(1), 1e-9)[:, None]
        d = x - mean[:, None]
        dw = d * np.sqrt(wt)[..., None]
    cov = np.einsum('nkc,nkd->ncd', dw, dw)
    # power iteration from the covariance column of the channel that varies most (never at right angles to the
    # axis, as the colour range can be when channels run opposite ways)
    j = np.argmax(np.einsum('ncc->nc', cov), 1)
    axis = np.take_along_axis(cov, j[:, None, None], 2)[..., 0] + 1e-3
    for _ in range(6):
        axis = np.einsum('ncd,nd->nc', cov, axis)
        axis /= np.linalg.norm(axis, axis=1, keepdims=True) + 1e-12
    t = np.einsum('nkc,nc->nk', d, axis)
    if seen is None:
        lo, hi = t.min(1), t.max(1)
    else:
        lo = np.nan_to_num(np.where(seen, t, np.inf).min(1), posinf=0)
        hi = np.nan_to_num(np.where(seen, t, -np.inf).max(1), neginf=0)
    return mean + lo[:, None] * axis, mean + hi[:, None] * axis


class _Pal:
    """A palette on the line between two 8-bit endpoints a and b: place k is ((den - w[k]) a + w[k] b + add) / den
    rounded down, as the decoder makes it."""

    def __init__(self, w, den, add=0):
        self.w = np.asarray(w, np.float32)
        self.den, self.add = np.float32(den), np.float32(add)
        frac = self.w / self.den
        self.frac = frac
        self.mids = (frac[1:] + frac[:-1]) / 2
        self.last = len(w) - 1

    def at(self, a, d, idx):
        """Decoded texels (n, 16, c) for endpoint a and b - a = d (n, c) and places idx (n, 16): a + (w d + add) / den
        rounded down, the same as the decoder's sum since a is whole."""
        y = self.w[idx][..., None] * d[:, None]
        y += self.add
        y /= self.den
        np.floor(y, out=y)
        y += a[:, None]
        return y


def _fit(x, wt, pal, quant, expand, rounds=1, ends=None):
    """One line of colours per block: x (n, 16, c) float32 texels, wt (n, 16) their weights (None: all 1), pal the
    format's _Pal. quant: float endpoints (n, c) -> codes; expand: codes -> 8-bit endpoints (n, c). ends: the range
    endpoints when already known. Range fit, then `rounds` least-squares refinements on the places found; the best
    kept. Returns codes0, codes1, places (n, 16) into pal, squared error (n,)."""
    e0, e1 = _range(x, wt) if ends is None else ends
    sw = None if wt is None else np.sqrt(wt)
    best = None
    for r in range(rounds + 1):
        q0, q1 = quant(np.clip(e0, 0, 255)), quant(np.clip(e1, 0, 255))
        a, b = expand(q0).astype(np.float32), expand(q1).astype(np.float32)
        d = b - a
        dd = (d * d).sum(1)
        t = np.einsum('nkc,nc->nk', x - a[:, None], d) / np.where(dd > 0, dd, 1)[:, None]
        idx = np.searchsorted(pal.mids, t)
        y = pal.at(a, d, idx)
        y -= x
        err = (y * y).sum(-1)
        err = (err if wt is None else err * wt).sum(1)
        if best is None:
            best = [q0, q1, idx, err]
        else:
            k = err < best[3]
            best = [np.where(k[:, None], q0, best[0]), np.where(k[:, None], q1, best[1]),
                    np.where(k[:, None], idx, best[2]), np.where(k, err, best[3])]
        if r == rounds:
            break
        f = pal.frac[idx]
        g = 1 - f
        xs = x
        if sw is not None:
            f, g, xs = f * sw, g * sw, x * sw[..., None]
        a11, a12, a22 = (g * g).sum(1), (g * f).sum(1), (f * f).sum(1)
        b1, b2 = np.einsum('nk,nkc->nc', g, xs), np.einsum('nk,nkc->nc', f, xs)
        det = a11 * a22 - a12 * a12
        ok = np.abs(det) > 1e-3
        det = np.where(ok, det, 1.0)[:, None]
        e0 = np.where(ok[:, None], (a22[:, None] * b1 - a12[:, None] * b2) / det, e0)
        e1 = np.where(ok[:, None], (a11[:, None] * b2 - a12[:, None] * b1) / det, e1)
    return best


# BC1 / BC3 colour: 5:6:5 endpoints
_BITS565 = np.array([5, 6, 5])


def _q565(e):
    m = (1 << _BITS565) - 1
    return np.clip(np.round(e * m / 255.0), 0, m).astype(np.int64)


def _x565(c):
    return (c << (8 - _BITS565)) | (c >> (2 * _BITS565 - 8))


def _v565(c):
    return (c[:, 0] << 11) | (c[:, 1] << 5) | c[:, 2]


_FOUR = _Pal([0, 1, 2, 3], 3)                   # c0, 2/3 c0 + 1/3 c1, 1/3 c0 + 2/3 c1, c1
_FOUR_IDX = np.array([0, 2, 3, 1])               # place -> BC1 index
_THREE = _Pal([0, 1, 2], 2)                      # c0, half way, c1
_THREE_IDX = np.array([0, 2, 1])


def _colour(px, cut=None):
    """BC1 colour blocks (n, 8) uint8 for texels px (n, 16, 4). cut (n, 16): texels to leave see-through (BC1's
    one-bit alpha), or None for BC3's colour half (always four colours)."""
    n = len(px)
    x = px[..., :3].astype(np.float32)
    v0, v1, idx = np.zeros(n, np.int64), np.zeros(n, np.int64), np.zeros((n, 16), np.int64)
    holes = np.zeros(n, bool) if cut is None else cut.any(1)
    for three, sel in ((False, np.nonzero(~holes)[0]), (True, np.nonzero(holes)[0])):
        if not len(sel):
            continue
        pal = _THREE if three else _FOUR
        wt = (~cut[sel]).astype(np.float32) if three else None
        c0, c1, place, _ = _fit(x[sel] if len(sel) < n else x, wt, pal, _q565, _x565)
        a, b = _v565(c0), _v565(c1)
        # four colours need c0 > c1 and three c0 <= c1 (what every decoder agrees on): swap and mirror where not
        flip = (a > b) if three else (a < b)
        a, b = np.where(flip, b, a), np.where(flip, a, b)
        place = np.where(flip[:, None], pal.last - place, place)
        if three:
            i = _THREE_IDX[place]
            i[cut[sel]] = 3
        else:
            i = np.where((a == b)[:, None], 0, _FOUR_IDX[place])
        v0[sel], v1[sel], idx[sel] = a, b, i
    out = np.empty((n, 2), '<u4')
    out[:, 0] = v0 | (v1 << 16)
    out[:, 1] = (idx << (2 * np.arange(16))).sum(1)
    return out.view(np.uint8).reshape(n, 8)


_EIGHT = _Pal(range(8), 7)                      # a0, 6/7 a0 + 1/7 a1, ..., a1
_EIGHT_IDX = np.array([0, 2, 3, 4, 5, 6, 7, 1])
_SHIFTS3 = np.uint64(16) + np.uint64(3) * np.arange(16, dtype=np.uint64)   # texel k's 3 bits, after a0 and a1


def _q8(e):
    return np.clip(np.round(e), 0, 255).astype(np.int64)


def _x8(c):
    return c


def _single(v):
    """BC4 blocks (n, 8) uint8 for one channel v (n, 16): eight values from a0 > a1."""
    n = len(v)
    a, b, place, _ = _fit(v[..., None].astype(np.float32), None, _EIGHT, _q8, _x8)
    a, b = a[:, 0], b[:, 0]
    flip = a < b
    a, b = np.where(flip, b, a), np.where(flip, a, b)
    place = np.where(flip[:, None], 7 - place, place)
    idx = np.where((a == b)[:, None], 0, _EIGHT_IDX[place])        # a0 == a1: six-value mode, index 0 is a0
    word = a.astype(np.uint64) | (b.astype(np.uint64) << np.uint64(8))
    word |= (idx.astype(np.uint64) << _SHIFTS3).sum(1, dtype=np.uint64)
    return word.astype('<u8').view(np.uint8).reshape(n, 8)


def _enc_bc1(px):
    return _colour(px, px[..., 3] < 128)


def _enc_bc3(px):
    return np.concatenate([_single(px[..., 3]), _colour(px)], 1)


def _enc_bc4(px):
    return _single(px[..., 0])


# ---- BC7 (modes 6, 5 and 4; after Fastball's tools/make_prompts.py) ---------------------------------------------------

_W2, _W3, _W4 = _WEIGHTS[2], _WEIGHTS[3], _WEIGHTS[4]


class _Quant:
    """BC7 endpoint precision: bits per channel, expanded to 8 by bit replication; pbit: mode 6's lowest bit, one per
    endpoint for all four channels."""

    def __init__(self, bits, pbit=False):
        self.bits, self.pbit = bits, pbit

    def codes(self, e):
        if not self.pbit:
            m = (1 << self.bits) - 1
            return np.clip(np.round(e * m / 255.0), 0, m).astype(np.int64)
        err = [((np.clip(np.round((e - p) / 2.0), 0, 127) * 2 + p - e) ** 2).sum(1) for p in (0, 1)]
        p = (err[1] < err[0]).astype(np.int64)       # the p-bit that brings the endpoint closest
        # but alpha 255 needs p 1 and alpha 0 p 0: an opaque or see-through texture stays exactly so
        p = np.where(e[:, 3] >= 254.5, 1, np.where(e[:, 3] <= 0.5, 0, p))
        c = np.clip(np.round((e - p[:, None]) / 2.0), 0, 127).astype(np.int64)
        return np.concatenate([c, p[:, None]], 1)

    def expand(self, c):
        if self.pbit:
            return c[:, :-1] * 2 + c[:, -1:]
        b = self.bits
        return (c << (8 - b)) | (c >> (2 * b - 8))


def _anchor(c0, c1, idx, nbits):
    """Texel 0's index must have its top bit clear: where it has not, swap the endpoints and mirror the indices."""
    top = 1 << (nbits - 1)
    s = idx[:, 0] >= top
    return (np.where(s[:, None], c1, c0), np.where(s[:, None], c0, c1), np.where(s[:, None], 2 * top - 1 - idx, idx))


class _Bits:
    """BC7 blocks written field by field, lowest bit first (two 64-bit halves per block)."""

    def __init__(self, n):
        self.lo, self.hi, self.pos = np.zeros(n, np.uint64), np.zeros(n, np.uint64), 0

    def put(self, vals, nbits):
        v = np.broadcast_to(np.asarray(vals, dtype=np.int64), self.lo.shape).astype(np.uint64)
        v &= np.uint64((1 << nbits) - 1)
        p = self.pos
        if p < 64:
            self.lo |= v << np.uint64(p)
            if p + nbits > 64:
                self.hi |= v >> np.uint64(64 - p)
        else:
            self.hi |= v << np.uint64(p - 64)
        self.pos += nbits

    def indices(self, idx, nbits):
        self.put(idx[:, 0], nbits - 1)
        for k in range(1, 16):
            self.put(idx[:, k], nbits)


_Q6, _Q7, _Q8, _Q5, _Q6A = _Quant(7, pbit=True), _Quant(7), _Quant(8), _Quant(5), _Quant(6)
_PAL2, _PAL3, _PAL4 = _Pal(_W2, 64, 32), _Pal(_W3, 64, 32), _Pal(_W4, 64, 32)


def _enc_bc7(px):
    """BC7 blocks (n, 16) for texels px (n, 16, 4): per block the best of mode 6 (colour and alpha on one line,
    4-bit indices), mode 5 (colour and alpha apart, 7-bit colour, 8-bit alpha) and mode 4 (apart, 5-bit colour with
    3-bit indices, 6-bit alpha)."""
    n = len(px)
    x = px.astype(np.float32)
    rgb, a = x[..., :3], x[..., 3:]
    m6 = _fit(x, None, _PAL4, _Q6.codes, _Q6.expand)
    ends = _range(rgb)                               # the colour's range: the same for modes 5 and 4
    m5c = _fit(rgb, None, _PAL2, _Q7.codes, _Q7.expand, ends=ends)
    m5a = _fit(a, None, _PAL2, _Q8.codes, _Q8.expand)
    m4c = _fit(rgb, None, _PAL3, _Q5.codes, _Q5.expand, ends=ends)
    m4a = _fit(a, None, _PAL2, _Q6A.codes, _Q6A.expand)
    choice = np.argmin(np.stack([m6[3], m5c[3] + m5a[3], m4c[3] + m4a[3]]), 0)
    out = np.zeros((n, 2), '<u8')
    for mode, sel in ((6, np.nonzero(choice == 0)[0]), (5, np.nonzero(choice == 1)[0]),
                      (4, np.nonzero(choice == 2)[0])):
        if not len(sel):
            continue
        b = _Bits(len(sel))
        if mode == 6:
            c0, c1, idx = _anchor(m6[0][sel], m6[1][sel], m6[2][sel], 4)
            b.put(1 << 6, 7)
            for ch in range(4):
                b.put(c0[:, ch], 7)
                b.put(c1[:, ch], 7)
            b.put(c0[:, 4], 1)
            b.put(c1[:, 4], 1)
            b.indices(idx, 4)
        else:
            mc, ma = (m5c, m5a) if mode == 5 else (m4c, m4a)
            cbits, abits, cidx_bits = (7, 8, 2) if mode == 5 else (5, 6, 3)
            c0, c1, ci = _anchor(mc[0][sel], mc[1][sel], mc[2][sel], cidx_bits)
            a0, a1, ai = _anchor(ma[0][sel], ma[1][sel], ma[2][sel], 2)
            if mode == 5:
                b.put(1 << 5, 6)
                b.put(0, 2)                          # rotation: none
            else:
                b.put(1 << 4, 5)
                b.put(0, 2)                          # rotation: none
                b.put(1, 1)                          # index mode 1: the 3-bit indices are the colour's
            for ch in range(3):
                b.put(c0[:, ch], cbits)
                b.put(c1[:, ch], cbits)
            b.put(a0[:, 0], abits)
            b.put(a1[:, 0], abits)
            if mode == 5:
                b.indices(ci, 2)
                b.indices(ai, 2)
            else:
                b.indices(ai, 2)                     # the 2-bit set comes first; in index mode 1 that is alpha's
                b.indices(ci, 3)
        assert b.pos == 128, b.pos
        out[sel, 0], out[sel, 1] = b.lo, b.hi
    return out.view(np.uint8).reshape(n, 16)


_ENCODERS = {"bc1": _enc_bc1, "bc3": _enc_bc3, "bc4": _enc_bc4, "bc7": _enc_bc7}


def encode(fmt, rgba):
    """An (h, w, 4) uint8 RGBA picture as one mip of `fmt`: rows of blocks one after another (swizzle() makes the
    game's block-linear bytes of it). Edge blocks are filled out with the edge's texels. BC4 keeps red; BC1 keeps
    alpha only as see-through (under 128) or not. Refuses formats it can't change (ASTC, 0x14, 0x15, unknown)."""
    codec = _codec(fmt)
    rgba = _picture(rgba)
    if codec == "rgba8":
        return np.ascontiguousarray(rgba).tobytes()
    h, w = rgba.shape[:2]
    rows, cols = -(-h // 4), -(-w // 4)
    if (rows * 4, cols * 4) != (h, w):
        rgba = np.pad(rgba, ((0, rows * 4 - h), (0, cols * 4 - w), (0, 0)), mode="edge")
    size = FORMATS[fmt].block_bytes
    out = np.empty((rows, cols, size), np.uint8)
    band = max(1, BATCH // cols)                     # rows of blocks per pass

    def job(r):
        strip = rgba[r * 4:(r + band) * 4]
        k = len(strip) // 4
        px = strip.reshape(k, 4, cols, 4, 4).transpose(0, 2, 1, 3, 4).reshape(k * cols, 16, 4)
        out[r:r + k] = _ENCODERS[codec](px).reshape(k, cols, size)
    _run([lambda r=r: job(r) for r in range(0, rows, band)])
    return out.tobytes()


# ---- mips, resizing, preview, average --------------------------------------------------------------------------------

def _taps(n_in, n_out):
    """Per output pixel along one axis: source indices and weights (n_out, taps). Shrinking: the average of the
    source pixels it covers (by area); growing: bilinear between pixel centres."""
    if n_out < n_in:
        scale = n_in / n_out
        start = np.arange(n_out) * scale
        idx = np.floor(start).astype(np.int64)[:, None] + np.arange(int(np.ceil(scale)) + 1)[None, :]
        wt = np.clip(np.minimum(idx + 1, (start + scale)[:, None]) - np.maximum(idx, start[:, None]), 0, None)
    else:
        pos = np.clip((np.arange(n_out) + 0.5) * n_in / n_out - 0.5, 0, n_in - 1)
        i0 = np.floor(pos).astype(np.int64)
        fr = pos - i0
        idx, wt = np.stack([i0, i0 + 1], 1), np.stack([1 - fr, fr], 1)
    wt /= wt.sum(1, keepdims=True)
    return np.minimum(idx, n_in - 1), wt.astype(np.float32)


def resize(rgba, w, h):
    """The picture at w x h: by area when shrinking, bilinear when growing (each axis on its own), straight
    (not premultiplied, not sRGB-aware) like the game's mips."""
    rgba = _picture(rgba)
    if not (0 < w < 0x10000 and 0 < h < 0x10000):
        raise TexError("A texture must be 1 to 65535 pixels a side.")
    H, W = rgba.shape[:2]
    if (W, H) == (w, h):
        return rgba.copy()
    if W % w == 0 and H % h == 0:                    # whole factors: the average of each fx x fy box
        fx, fy = W // w, H // h
        s = rgba.reshape(h, fy, w, fx, 4).sum((1, 3), dtype=np.uint32)
        return ((s + fx * fy // 2) // (fx * fy)).astype(np.uint8)
    xi, xw = _taps(W, w)
    yi, yw = _taps(H, h)
    out = np.empty((h, w, 4), np.uint8)
    step = max(1, int((1 << 21) / (max(W, w) * max(1.0, H / h))))   # output rows per pass: bounded memory
    for r0 in range(0, h, step):
        rows = yi[r0:r0 + step]
        lo, hi = int(rows.min()), int(rows.max()) + 1
        part = rgba[lo:hi].astype(np.float32)
        across = np.zeros((hi - lo, w, 4), np.float32)
        for t in range(xi.shape[1]):
            across += part[:, xi[:, t]] * xw[None, :, t, None]
        down = np.zeros((len(rows), w, 4), np.float32)
        for t in range(yi.shape[1]):
            down += across[rows[:, t] - lo] * yw[r0:r0 + step, t, None, None]
        out[r0:r0 + len(rows)] = np.clip(np.floor(down + 0.5), 0, 255)   # halves up, like the mips' box
    return out


def mips(rgba, count):
    """The mip chain: `count` pictures, the given one first, each next one half the size (tx12.mip_dims, down to
    1x1) by a 2x2 box average, rounded (by area where a side is odd)."""
    rgba = _picture(rgba)
    h, w = rgba.shape[:2]
    if not 1 <= count <= max_mips(w, h):
        raise TexError(f"A {w}x{h} texture can't have {count} sizes.")
    chain = [rgba]
    for m in range(1, count):
        prev = chain[-1]
        nw, nh = mip_dims(w, h, m)
        if prev.shape[:2] == (nh * 2, nw * 2):
            s = prev[0::2, 0::2].astype(np.uint16)
            s += prev[1::2, 0::2]
            s += prev[0::2, 1::2]
            s += prev[1::2, 1::2]
            s += 2
            s >>= 2
            chain.append(s.astype(np.uint8))
        else:
            chain.append(resize(prev, nw, nh))
    return chain


def stand_in(rgba, w=32, h=32):
    """The small loading preview the game shows while a texture streams in: the picture at w x h (32x32 unless the
    original's preview had another size; at most 32 a side, tx12.MAX_PREVIEW)."""
    return resize(rgba, w, h)


def differs(a, b, limit):
    """(h, w) bools: where two same-size pictures' red, green or blue differ by more than `limit` (alpha not
    counted)."""
    a, b = _picture(a), _picture(b)
    if a.shape != b.shape:
        raise TexError("Two pictures compared must be one size.")
    return (np.abs(a[..., :3].astype(np.int16) - b[..., :3]) > limit).any(-1)


def median(values):
    """The median of uint8 values (at least one), rounded halves up."""
    return int(np.floor(np.median(values) + 0.5))


def average(rgba):
    """The picture's average (red, green, blue, alpha), floats 0..1, as a pack keeps it (+0x110)."""
    rgba = _picture(rgba)
    total = rgba.reshape(-1, 4).sum(0, dtype=np.uint64)
    n = rgba.shape[0] * rgba.shape[1] * 255
    return tuple(int(t) / n for t in total)
