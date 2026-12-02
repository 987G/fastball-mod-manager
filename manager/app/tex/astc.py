"""ASTC (LDR) texture blocks -> RGBA8, standard library only.

The game keeps stadium signs, surfaces and props as ASTC 6x6 (format 0x59). The manager can't write ASTC, but it
shows and exports those textures: the texture worker deswizzles a mip (pixels.deswizzle, 16-byte blocks) and this
module turns its blocks into pixels. Written from the ASTC specification (Khronos Data Format Specification, "ASTC
Compressed Texture Image Formats"): block modes, integer sequence encoding (trits, quints), colour endpoint modes,
the partition hash, weight infill and interpolation. Decoded as linear (not sRGB) 8-bit values; HDR endpoint modes
and illegal blocks come out as the error colour, magenta, as the specification says an LDR decoder does.

Pure Python, one block at a time, with equal blocks decoded once (signs repeat flat colours a lot): a 512x512
texture takes a second or two, so the worker draws thumbnails from a small mip.
"""

ERROR = (255, 0, 255, 255)
_CACHE_MAX = 65536

# range -> (trits, quints, bits)
_ISE = {2: (0, 0, 1), 3: (1, 0, 0), 4: (0, 0, 2), 5: (0, 1, 0), 6: (1, 0, 1), 8: (0, 0, 3), 10: (0, 1, 1),
        12: (1, 0, 2), 16: (0, 0, 4), 20: (0, 1, 2), 24: (1, 0, 3), 32: (0, 0, 5), 40: (0, 1, 3), 48: (1, 0, 4),
        64: (0, 0, 6), 80: (0, 1, 4), 96: (1, 0, 5), 128: (0, 0, 7), 160: (0, 1, 5), 192: (1, 0, 6),
        256: (0, 0, 8)}
_RANGES = (2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 48, 64, 80, 96, 128, 160, 192, 256)
_WEIGHT_RANGES = (2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32)   # quant mode 0..11


def _bits_for(count, rng):
    t, q, b = _ISE[rng]
    return count * b + (-(-8 * count // 5) if t else 0) + (-(-7 * count // 3) if q else 0)


def _trit_table():
    out = []
    for T in range(256):
        def bit(i):
            return (T >> i) & 1
        if (T >> 2) & 7 == 7:
            C = (((T >> 5) & 7) << 2) | (T & 3)
            t4, t3 = 2, 2
        else:
            C = T & 0x1F
            if (T >> 5) & 3 == 3:
                t4, t3 = 2, bit(7)
            else:
                t4, t3 = bit(7), (T >> 5) & 3
        if C & 3 == 3:
            t2, t1 = 2, (C >> 4) & 1
            c3, c2 = (C >> 3) & 1, (C >> 2) & 1
            t0 = (c3 << 1) | (c2 & (1 - c3))
        elif (C >> 2) & 3 == 3:
            t2, t1, t0 = 2, 2, C & 3
        else:
            t2, t1 = (C >> 4) & 1, (C >> 2) & 3
            c1, c0 = (C >> 1) & 1, C & 1
            t0 = (c1 << 1) | (c0 & (1 - c1))
        out.append((t0, t1, t2, t3, t4))
    return out


def _quint_table():
    out = []
    for Q in range(128):
        def bit(i):
            return (Q >> i) & 1
        if (Q >> 1) & 3 == 3 and (Q >> 5) & 3 == 0:
            q0 = q1 = 4
            q2 = (bit(0) << 2) | ((bit(4) & (1 - bit(0))) << 1) | (bit(3) & (1 - bit(0)))
        else:
            if (Q >> 1) & 3 == 3:
                q2 = 4
                C = (((Q >> 3) & 3) << 3) | ((~(Q >> 5) & 3) << 1) | bit(0)
            else:
                q2 = (Q >> 5) & 3
                C = Q & 0x1F
            if C & 7 == 5:
                q1, q0 = 4, (C >> 3) & 3
            else:
                q1, q0 = (C >> 3) & 3, C & 7
        out.append((q0, q1, q2))
    return out


_TRITS = _trit_table()
_QUINTS = _quint_table()


def _read(value, start, count):
    return (value >> start) & ((1 << count) - 1)


def _ise(value, start, count, rng):
    """`count` integers of range `rng` from the bits of `value` (an int) starting at bit `start`."""
    t, q, b = _ISE[rng]
    out = []
    # bits past the sequence count as zero: a group's trit or quint bits are decoded together
    value = (value >> start) & ((1 << _bits_for(count, rng)) - 1)
    pos = 0
    if t:
        while len(out) < count:
            m, T = [], 0
            for i, tb in enumerate((2, 2, 1, 2, 1)):
                m.append(_read(value, pos, b))
                pos += b
                T |= _read(value, pos, tb) << (0, 2, 4, 5, 7)[i]
                pos += tb
            out += [(d << b) | mm for d, mm in zip(_TRITS[T], m)]
    elif q:
        while len(out) < count:
            m, Q = [], 0
            for i, qb in enumerate((3, 2, 2)):
                m.append(_read(value, pos, b))
                pos += b
                Q |= _read(value, pos, qb) << (0, 3, 5)[i]
                pos += qb
            out += [(d << b) | mm for d, mm in zip(_QUINTS[Q], m)]
    else:
        for _ in range(count):
            out.append(_read(value, pos, b))
            pos += b
    return out[:count]


def _pattern(text, bits):
    """A 9- or 7-character unquantization bit pattern ("cb000cbcb"; letters are bits of `bits`, a lowest) -> int."""
    out = 0
    for ch in text:
        out = (out << 1) | (0 if ch == "0" else (bits >> (ord(ch) - ord("a"))) & 1)
    return out


_COLOUR_BC = {6: ("000000000", 204), 12: ("b000b0bb0", 93), 24: ("cb000cbcb", 44), 48: ("dcb000dcb", 22),
              96: ("edcb000ed", 11), 192: ("fedcb000f", 5), 10: ("000000000", 113), 20: ("b0000bb00", 54),
              40: ("cb0000cbc", 26), 80: ("dcb0000dc", 13), 160: ("edcb0000e", 6)}
_WEIGHT_BC = {6: ("0000000", 50), 12: ("b000b0b", 23), 24: ("cb000cb", 11), 10: ("0000000", 28),
              20: ("b0000b0", 13)}


def _replicate(v, bits, to):
    out, have = 0, 0
    while have < to:
        out = (out << bits) | v
        have += bits
    return out >> (have - to)


def _unq_colour(v, rng):
    t, q, b = _ISE[rng]
    if not (t or q):
        return _replicate(v, b, 8)
    m, d = v & ((1 << b) - 1), v >> b
    a = 0x1FF if m & 1 else 0
    pat, c = _COLOUR_BC[rng]
    x = (d * c + _pattern(pat, m)) ^ a
    return (a & 0x80) | (x >> 2)


def _unq_weight(v, rng):
    t, q, b = _ISE[rng]
    if not (t or q):
        x = _replicate(v, b, 6)
    elif b == 0:
        x = (0, 32, 64)[v] if t else (0, 16, 32, 48, 64)[v]
        return x
    else:
        m, d = v & ((1 << b) - 1), v >> b
        a = 0x7F if m & 1 else 0
        pat, c = _WEIGHT_BC[rng]
        x = (d * c + _pattern(pat, m)) ^ a
        x = (a & 0x20) | (x >> 2)
    return x + 1 if x > 32 else x


def _block_mode(mode):
    """(grid w, grid h, dual plane, weight range) or None for a reserved mode."""
    qbase = (mode >> 4) & 1
    H, D, A = (mode >> 9) & 1, (mode >> 10) & 1, (mode >> 5) & 3
    if mode & 3:
        qbase |= (mode & 3) << 1
        B = (mode >> 7) & 3
        sel = (mode >> 2) & 3
        if sel == 0:
            x, y = B + 4, A + 2
        elif sel == 1:
            x, y = B + 8, A + 2
        elif sel == 2:
            x, y = A + 2, B + 8
        else:
            B &= 1
            x, y = (B + 2, A + 2) if mode & 0x100 else (A + 2, B + 6)
    else:
        qbase |= ((mode >> 2) & 3) << 1
        if (mode >> 2) & 3 == 0:
            return None
        B = (mode >> 9) & 3
        sel = (mode >> 7) & 3
        if sel == 0:
            x, y = 12, A + 2
        elif sel == 1:
            x, y = A + 2, 12
        elif sel == 2:
            x, y, D, H = A + 6, B + 6, 0, 0
        else:
            sel2 = (mode >> 5) & 3
            if sel2 == 0:
                x, y = 6, 10
            elif sel2 == 1:
                x, y = 10, 6
            else:
                return None
    return x, y, bool(D), _WEIGHT_RANGES[qbase - 2 + 6 * H]


def _hash52(p):
    M = 0xFFFFFFFF
    p ^= p >> 15
    p = (p - (p << 17)) & M
    p = (p + (p << 7)) & M
    p = (p + (p << 4)) & M
    p ^= p >> 5
    p = (p + (p << 16)) & M
    p ^= p >> 7
    p ^= p >> 3
    p = (p ^ (p << 6)) & M
    p ^= p >> 17
    return p


def partition_of(seed, x, y, z, count, small):
    """The partition (0..count-1) of texel (x, y, z) for this partition seed (the specification's hash)."""
    if count == 1:
        return 0
    if small:
        x, y, z = x << 1, y << 1, z << 1
    seed += (count - 1) * 1024
    r = _hash52(seed)
    s = [(r >> sh) & 0xF for sh in (0, 4, 8, 12, 16, 20, 24, 28, 18, 22, 26)]
    s.append(((r >> 30) | (r << 2)) & 0xF)
    s = [v * v for v in s]
    if seed & 1:
        sh1, sh2 = (4 if seed & 2 else 5), (6 if count == 3 else 5)
    else:
        sh1, sh2 = (6 if count == 3 else 5), (4 if seed & 2 else 5)
    sh3 = sh1 if seed & 0x10 else sh2
    s = [v >> (sh1, sh2)[i % 2] for i, v in enumerate(s[:8])] + [v >> sh3 for v in s[8:]]
    a = (s[0] * x + s[1] * y + s[10] * z + (r >> 14)) & 0x3F
    b = (s[2] * x + s[3] * y + s[11] * z + (r >> 10)) & 0x3F
    c = (s[4] * x + s[5] * y + s[8] * z + (r >> 6)) & 0x3F if count >= 3 else 0
    d = (s[6] * x + s[7] * y + s[9] * z + (r >> 2)) & 0x3F if count >= 4 else 0
    if a >= b and a >= c and a >= d:
        return 0
    if b >= c and b >= d:
        return 1
    return 2 if c >= d else 3


def _transfer(a, b):
    """The specification's bit_transfer_signed: (offset a, base b)."""
    b = (b >> 1) | (a & 0x80)
    a = (a >> 1) & 0x3F
    if a & 0x20:
        a -= 0x40
    return a, b


def _blue(r, g, b, a):
    return (r + b) >> 1, (g + b) >> 1, b, a


def _clamp(*v):
    return tuple(min(255, max(0, x)) for x in v)


def _endpoints(cem, v):
    """(e0, e1) RGBA 0..255 for an LDR colour endpoint mode, or None for an HDR one."""
    if cem == 0:
        return (v[0], v[0], v[0], 255), (v[1], v[1], v[1], 255)
    if cem == 1:
        l0 = (v[0] >> 2) | (v[1] & 0xC0)
        l1 = min(255, l0 + (v[1] & 0x3F))
        return (l0, l0, l0, 255), (l1, l1, l1, 255)
    if cem == 4:
        return (v[0], v[0], v[0], v[2]), (v[1], v[1], v[1], v[3])
    if cem == 5:
        o0, b0 = _transfer(v[1], v[0])
        o1, b1 = _transfer(v[3], v[2])
        return _clamp(b0, b0, b0, b1), _clamp(b0 + o0, b0 + o0, b0 + o0, b1 + o1)
    if cem == 6:
        s = v[3]
        return (v[0] * s >> 8, v[1] * s >> 8, v[2] * s >> 8, 255), (v[0], v[1], v[2], 255)
    if cem == 10:
        s = v[3]
        return (v[0] * s >> 8, v[1] * s >> 8, v[2] * s >> 8, v[4]), (v[0], v[1], v[2], v[5])
    if cem in (8, 12):
        a0, a1 = (v[6], v[7]) if cem == 12 else (255, 255)
        if v[1] + v[3] + v[5] >= v[0] + v[2] + v[4]:
            return (v[0], v[2], v[4], a0), (v[1], v[3], v[5], a1)
        return _blue(v[1], v[3], v[5], a1), _blue(v[0], v[2], v[4], a0)
    if cem in (9, 13):
        o = [0] * 4
        base = [0] * 4
        for k in range(4 if cem == 13 else 3):
            o[k], base[k] = _transfer(v[2 * k + 1], v[2 * k])
        if cem == 9:
            base[3], o[3] = 255, 0
        if o[0] + o[1] + o[2] >= 0:
            return (_clamp(*base),
                    _clamp(base[0] + o[0], base[1] + o[1], base[2] + o[2], base[3] + o[3]))
        return (_clamp(*_blue(base[0] + o[0], base[1] + o[1], base[2] + o[2], base[3] + o[3])),
                _clamp(*_blue(*base)))
    return None


def _infill(weights, gw, gh, bw, bh, planes, plane):
    """The block's per-texel weights (0..64) for one plane, from a gw x gh grid."""
    grid = weights[plane::planes]
    if (gw, gh) == (bw, bh):
        return grid
    ds = (1024 + bw // 2) // (bw - 1)
    dt = (1024 + bh // 2) // (bh - 1)
    out = []
    n = len(grid)
    for t in range(bh):
        for s in range(bw):
            gs = (ds * s * (gw - 1) + 32) >> 6
            gt = (dt * t * (gh - 1) + 32) >> 6
            js, fs, jt, ft = gs >> 4, gs & 0xF, gt >> 4, gt & 0xF
            v0 = js + jt * gw
            w11 = (fs * ft + 8) >> 4
            w10, w01 = ft - w11, fs - w11
            w00 = 16 - fs - ft + w11

            def at(i):
                return grid[i] if i < n else 0
            out.append((at(v0) * w00 + at(v0 + 1) * w01 + at(v0 + gw) * w10 + at(v0 + gw + 1) * w11 + 8) >> 4)
    return out


def _error(bw, bh):
    return [ERROR] * (bw * bh)


def decode_block(block, bw=6, bh=6):
    """One 16-byte block -> bw*bh (r, g, b, a) texels, rows top to bottom."""
    value = int.from_bytes(block, "little")
    mode = value & 0x7FF
    if mode & 0x1FF == 0x1FC:                                    # void extent: one colour
        if mode & 0x200:
            return _error(bw, bh)                                # HDR
        c = tuple(_read(value, 64 + 16 * k, 16) >> 8 for k in range(4))
        return [c] * (bw * bh)
    bm = _block_mode(mode)
    if bm is None:
        return _error(bw, bh)
    gw, gh, dual, wrange = bm
    planes = 2 if dual else 1
    nweights = gw * gh * planes
    wbits = _bits_for(nweights, wrange)
    if gw > bw or gh > bh or nweights > 64 or not 24 <= wbits <= 96:
        return _error(bw, bh)
    parts = _read(value, 11, 2) + 1
    if parts == 4 and dual:
        return _error(bw, bh)
    below = 128 - wbits
    if parts == 1:
        cems = [_read(value, 13, 4)]
        seed = 0
        colour_start = 17
    else:
        seed = _read(value, 13, 10)
        low = _read(value, 23, 6)
        colour_start = 29
        if low & 3 == 0:
            cems = [(low >> 2) & 0xF] * parts
        else:
            extra = 3 * parts - 4
            below -= extra
            enc = low | (_read(value, below, extra) << 6)
            base = (enc & 3) - 1
            cems = [((base + ((enc >> (2 + i)) & 1)) << 2) | ((enc >> (2 + parts + 2 * i)) & 3)
                    for i in range(parts)]
    ccs = 0
    if dual:
        below -= 2
        ccs = _read(value, below, 2)
    count = sum(((c >> 2) + 1) * 2 for c in cems)
    avail = below - colour_start
    if count > 18 or avail < 0:
        return _error(bw, bh)
    crange = next((r for r in reversed(_RANGES) if _bits_for(count, r) <= avail), None)
    if crange is None or crange < 6:
        return _error(bw, bh)
    colours = [_unq_colour(v, crange) for v in _ise(value, colour_start, count, crange)]
    ends = []
    at = 0
    for c in cems:
        n = ((c >> 2) + 1) * 2
        e = _endpoints(c, colours[at:at + n])
        if e is None:
            return _error(bw, bh)
        ends.append(e)
        at += n
    reversed_value = int(f"{value:0128b}"[::-1], 2)
    raw = _ise(reversed_value, 0, nweights, wrange)
    weights = [_unq_weight(w, wrange) for w in raw]
    plane1 = _infill(weights, gw, gh, bw, bh, planes, 0)
    plane2 = _infill(weights, gw, gh, bw, bh, planes, 1) if dual else None
    small = bw * bh < 31
    out = []
    i = 0
    for y in range(bh):
        for x in range(bw):
            p = partition_of(seed, x, y, 0, parts, small) if parts > 1 else 0
            e0, e1 = ends[p]
            texel = []
            for ch in range(4):
                w = plane2[i] if dual and ch == ccs else plane1[i]
                c0, c1 = e0[ch] * 257, e1[ch] * 257
                texel.append(((c0 * (64 - w) + c1 * w + 32) >> 6) >> 8)
            out.append(tuple(texel))
            i += 1
    return out


def decode(width, height, data, bw=6, bh=6):
    """A width x height ASTC picture (its blocks one row of blocks after another, as pixels.deswizzle gives them)
    -> RGBA8 bytes, rows top to bottom. Blocks short of the data come out as the error colour."""
    cols, rows = -(-width // bw), -(-height // bh)
    out = bytearray(width * height * 4)
    cache = {}
    for by in range(rows):
        for bx in range(cols):
            at = (by * cols + bx) * 16
            block = bytes(data[at:at + 16])
            texels = cache.get(block)
            if texels is None:
                texels = decode_block(block, bw, bh) if len(block) == 16 else _error(bw, bh)
                texels = bytes(v for t in texels for v in t)
                if len(cache) < _CACHE_MAX:
                    cache[block] = texels
            for ty in range(bh):
                y = by * bh + ty
                if y >= height:
                    break
                x0 = bx * bw
                n = min(bw, width - x0)
                start = (y * width + x0) * 4
                out[start:start + n * 4] = texels[ty * bw * 4:(ty * bw + n) * 4]
    return bytes(out)
