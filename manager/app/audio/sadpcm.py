"""SADPCM, the ADPCM codec of the game's .XVAG streams and of five .SKX archives (numpy; the sound worker uses it).

A frame is 96 bytes holding 168 samples of one channel; channels take turns frame by frame. The first 16 bytes are four
u32 group headers: bits 0-11 the group's second sample, bits 12-23 its first (signed 12-bit, worth 16x in 16-bit
terms), bits 24-27 a filter, bits 28-31 a shift. The other 80 bytes are 160 4-bit codes, high nibble first; code k
belongs to group k mod 4, so each group gets 40. The four groups follow each other in time (42 samples each: the
header pair, then one per code). Each new sample is round(k0 * s[n-1] + k1 * s[n-2]) + (code << shift), code signed,
kept within 16 bits. (Format facts as Mod the Show Manager's public notes give them; the rounding of the prediction
is ours, and the encoder makes the same one, so what it writes decodes to what it meant. Rounding note: the
game's own decoder may round the prediction differently or not at all; that moves a sample by at most about one
step of 1/32768 per sample and is not audible.)

The encoder picks, for each group, the four filters that predict it best, tries two shifts for each with the codes
worked out sample by sample from the decoded values (so errors don't build up), and keeps the closest. A code is
only ever chosen so that prediction + code stays inside 16 bits before any clipping, so a decoder that saturates
differently (or not at all) decodes the same samples; a try that can't keep inside is dropped. Padding: the
frames of each channel are made a whole number of `block`s (the game's streams use 16) with silent frames.
"""
import numpy as np

FILTERS = ((0.0, 0.0), (0.9375, 0.0), (1.796875, -0.8125), (1.53125, -0.859375), (1.90625, -0.9375),
           (0.46875, 0.0), (0.8984375, -0.40625), (0.765625, -0.4296875), (0.953125, -0.46875),
           (0.234375, 0.0), (0.44921875, -0.203125), (0.3828125, -0.21484375), (0.4765625, -0.234375),
           (0.5, -0.234375), (0.234375, -0.234375), (0.109375, -0.234375))
FRAME, SAMPLES, GROUP = 96, 168, 42
_K = np.array(FILTERS, np.float64)
TRIES = 4                     # filters tried per group by the encoder
CHUNK = 8192                  # groups the encoder works on at once


def frames_for(samples: int, channels: int, block: int = 16) -> int:
    """How many frames in all `samples` per channel take, each channel padded to whole blocks."""
    per = -(-max(samples, 1) // SAMPLES)
    block = max(block, 1)
    return -(-per // block) * block * channels


def _signed12(v):
    v = v.astype(np.int64)
    return np.where(v > 2047, v - 4096, v)


def decode(data: bytes, channels: int) -> "np.ndarray":
    """int16 samples (channels, frames per channel * 168) of SADPCM audio (a partial last frame is left out)."""
    n = len(data) // FRAME
    n -= n % channels
    if n <= 0:
        return np.zeros((channels, 0), np.int16)
    fr = np.frombuffer(data, np.uint8, n * FRAME).reshape(n, FRAME)
    hdr = fr[:, :16].copy().view("<u4").astype(np.int64)                 # n x 4
    codes = fr[:, 16:]
    nib = np.empty((n, 160), np.int64)
    nib[:, 0::2] = codes >> 4
    nib[:, 1::2] = codes & 15
    nib = np.where(nib > 7, nib - 16, nib).reshape(n, 40, 4).transpose(0, 2, 1)   # n x group x 40
    s2 = _signed12(hdr & 0xFFF) * 16
    s1 = _signed12((hdr >> 12) & 0xFFF) * 16
    filt = (hdr >> 24) & 15
    shift = (hdr >> 28) & 15
    k0, k1 = _K[filt, 0], _K[filt, 1]
    out = np.empty((n, 4, GROUP), np.int64)
    out[..., 0], out[..., 1] = s1, s2
    a, b = s2.astype(np.float64), s1.astype(np.float64)
    step = np.left_shift(1, shift).astype(np.float64)
    for i in range(40):
        y = np.clip(np.rint(k0 * a + k1 * b) + nib[..., i] * step, -32768, 32767)
        out[..., 2 + i] = y
        b, a = a, y
    pcm = out.reshape(n // channels, channels, SAMPLES).transpose(1, 0, 2).reshape(channels, -1)
    return pcm.astype(np.int16)


def encode(pcm, block: int = 16, progress=None) -> bytes:
    """SADPCM frames of int16 samples (channels, n): channels take turns frame by frame, each channel's frames padded
    with silence to whole `block`s. progress(done, total) is called after each chunk of groups."""
    pcm = np.asarray(pcm)
    channels, n = pcm.shape
    per = frames_for(n, channels, block) // channels
    x = np.zeros((channels, per * SAMPLES), np.float64)
    x[:, :n] = pcm
    g = x.reshape(-1, GROUP)                    # channel-major: channel, frame, group
    count = g.shape[0]
    gt = np.ascontiguousarray(g.T)              # sample-major: each row one position of every group (fast rows)
    h1 = np.clip(np.rint(gt[0] / 16), -2048, 2047).astype(np.int64)
    h2 = np.clip(np.rint(gt[1] / 16), -2048, 2047).astype(np.int64)
    best_codes = np.empty((40, count), np.int8)
    best_f = np.empty(count, np.int64)
    best_s = np.empty(count, np.int64)
    for lo in range(0, count, CHUNK):           # a chunk at a time: its arrays stay in the CPU's cache
        hi = min(count, lo + CHUNK)
        _encode_groups(gt[:, lo:hi], h1[lo:hi], h2[lo:hi], best_codes[:, lo:hi], best_f[lo:hi], best_s[lo:hi])
        if progress is not None:
            progress(hi, count)
    head = ((h2 & 0xFFF) | ((h1 & 0xFFF) << 12) | (best_f << 24) | (best_s << 28)).astype("<u4")
    head = head.reshape(channels, per, 4)
    nib = (best_codes.T & 15).astype(np.uint8).reshape(channels, per, 4, 40).transpose(0, 1, 3, 2).reshape(
        channels, per, 160)
    body = (nib[..., 0::2] << 4) | nib[..., 1::2]
    frames = np.concatenate([head.view(np.uint8).reshape(channels, per, 16), body], 2)   # channel, frame, 96
    return frames.transpose(1, 0, 2).tobytes()


def _encode_groups(gt, h1, h2, best_codes, best_f, best_s):
    """Codes, filter and shift of each group (columns of gt: 42 samples each), written into the best_* views."""
    count = gt.shape[1]
    energy = np.empty((16, count))
    peak = np.empty((16, count))
    for f, (q0, q1) in enumerate(FILTERS):
        res = gt[2:] - q0 * gt[1:-1] - q1 * gt[:-2]
        energy[f] = np.einsum("ij,ij->j", res, res)
        peak[f] = np.abs(res).max(0)
    order = np.argsort(energy, axis=0, kind="stable")[:TRIES]
    cols = np.arange(count)
    best_err = np.full(count, np.inf)
    base = (gt[0] - h1 * 16.0) ** 2 + (gt[1] - h2 * 16.0) ** 2
    codes = np.empty((40, count), np.int8)
    p, c, d, tmp = (np.empty(count) for _ in range(4))
    tries = [(np.zeros(count, np.int64), np.full(count, 12, np.int64))]   # always fits: no prediction, codes x 4096
    for t in range(TRIES):
        f = order[t]
        guess = np.clip(np.ceil(np.log2(np.maximum(peak[f, cols], 1.0) / 7.0)), 0, 12).astype(np.int64)
        tries += [(f, guess), (f, guess + 1)]
    for f, sh in tries:
        k0, k1 = _K[f, 0], _K[f, 1]
        step = np.ldexp(1.0, sh)
        inv = 1.0 / step
        a, b = h2 * 16.0, h1 * 16.0
        err = base.copy()
        bad = np.zeros(count, bool)
        for i in range(40):
            np.multiply(k0, a, out=p)
            np.multiply(k1, b, out=tmp)
            p += tmp
            np.rint(p, out=p)
            row = gt[2 + i]
            np.subtract(row, p, out=c)
            c *= inv
            np.rint(c, out=c)
            # the codes that keep p + code * step inside 16 bits (no clipping needed when decoding)
            hi_c = np.minimum(np.floor((32767.0 - p) * inv), 7.0)
            lo_c = np.maximum(np.ceil((-32768.0 - p) * inv), -8.0)
            bad |= lo_c > hi_c
            np.minimum(c, hi_c, out=c)
            np.maximum(c, lo_c, out=c)
            codes[i] = c
            y = c * step
            y += p
            np.minimum(y, 32767, out=y)       # only matters for a dropped try (bad)
            np.maximum(y, -32768, out=y)
            np.subtract(row, y, out=d)
            d *= d
            err += d
            b, a = a, y
        err[bad] = np.inf
        better = err < best_err
        best_err[better] = err[better]
        best_f[better] = f[better]
        best_s[better] = sh[better]
        best_codes[:, better] = codes[:, better]
