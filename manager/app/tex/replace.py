r"""One texture replaced by a mod's PNG the way Mod the Show Manager's mods expect: the new entry for tx12.write.

The rules (MTSM's docs, as the plan's format facts give them):
  size      a PNG the texture's own size goes in as it is; one exactly 2, 4 or 8 times that size on both sides, and at
            most MAX_SIDE a side, goes in at its own size (sharper); any other size is fitted to the texture's size
  mips      the original's count; a larger texture one more for each doubling (capped by tx12.max_mips), so its
            smallest mip is the size the game's was; a texture with one mip (menu art) keeps one
  alpha     a PNG whose alpha is 255 everywhere keeps the original's alpha (a jersey's or a sign's mask), resized to a
            larger texture's size, its mips made from it like the colour's; a PNG with any alpha under 255 brings
            its own
  format    the original's; a format a PNG can't go in (ASTC, 0x14, 0x15, unknown) is refused with tx12's
            sentence (the caller adds the mod's, pack's and texture's names), a layered texture with tx12's own
  preview   made again from the new picture at the original preview's size when the original had one
  average   the new picture's average colour (tx12.write puts it in where the pack keeps averages)
Each mip is encoded (pixels.encode) and laid out block-linear (pixels.swizzle) as tx12.write takes it; tx12.write
chunks it the game's way (mips 0 and 1 on their own from 64 KiB, chunks over 2 MiB in 512 KiB LZ4 blocks).

Lighting textures (tx12.LIGHT, the stadiums' FLUX_LIGHTMAPS.TEX) take an EXR, not a PNG, which would cut their light
off at white: the texture's own size, one file per layer (<name>.exr, or <name>__layer1.exr and <name>__layer2.exr
where it has two). lit_entry() puts one in; the blocks it leaves as they were, and the other layer, keep the game's
bytes. light_problem() and slot() need the standard library only.

The old logo's shine (MTSM [D]): a jersey's normal map carries the old logo's bumps and gloss, so a colour picture
with the logo painted out still shows its ghost. In a pack named UNIFORM.TEX, a picture for "<stem>-color" whose
"<stem>-normal" no mod brings (normal_pairs, decided where the manager makes the worker's job) has that normal
rebuilt too (flattened_normal): the picture as it goes in and the original colour, both resized to the normal's size,
are compared texel by texel; where any of red, green or blue differs by more than LOGO_DIFF the normal is set to the
plain fabric around that spot (_fill_from_around: the average of the nearest texels that look like plain fabric,
near the texture's fabric median, found through a pyramid of ever coarser grids, shine mask included; the stitching's
rim around a cleared logo is never copied in; a game jersey's fabric is (132, 130, 255, 0), not exactly FLAT_NORMAL,
and panels may differ); FLAT_NORMAL with the whole alpha's median when every texel changed. Elsewhere it stays as it was. Built from the pack's own normal, in its format and mip count, the mips made
again from the edited picture. Nothing over LOGO_DIFF: the normal is left as it is (its bytes untouched).

describe() and normal_pairs() need only the standard library: the manager uses them for its list of changes and the
worker's job. new_entry() and flattened_normal() need numpy and run in the texture worker; they import pixels (and
numpy with it) when called.

Memory at the largest size, an 8192x8192 PNG (the caller's array: 256 MiB): new_entry adds a copy when the
original's alpha is kept (256 MiB), the mip pictures (85 MiB), the encoded chain (BC1/BC4 43 MiB, BC3/BC7 85 MiB,
RGBA8 341 MiB) and the encoder's temporaries. Measured with the alpha kept (4096 original made 2x, tracemalloc, on
top of the PNG and the pack): BC1 about 0.5 GiB, BC7 about 0.6 GiB, RGBA8 about 1.1 GiB. tx12.write then holds the
pack and the new data once more.
"""
import re

from . import tx12

MAX_SIDE = 8192                # the largest side a larger texture may have
SCALES = (2, 4, 8)
LOGO_DIFF = 24                 # a colour texel further than this (any of r, g, b) from the original's is a new one
FLAT_NORMAL = (128, 128, 255)  # a normal map's "no bump"
NORMAL_PACK = "UNIFORM.TEX"    # the packs whose jersey normals lose an old logo's shine
NORMAL_NOTE = "old logo taken out of the shine"

LAYER = re.compile(r"__layer([1-9][0-9]?)$")


def slot(name):
    """(texture name, layer or None) of a picture's place: "atlas_0_a__layer2" -> ("atlas_0_a", 2)."""
    m = LAYER.search(name)
    return (name[:m.start()], int(m.group(1))) if m else (name, None)


def light_problem(entry, exr, layer=None, size=None):
    """Why this picture (exr: an EXR, else a PNG) can't go in `entry` when that has to do with light, as the rest of a
    sentence after the texture's name, or None. size: the EXR's (width, height)."""
    if not exr:
        return ("is a lighting texture and takes an EXR picture, not a PNG" if entry.fmt == tx12.LIGHT else None)
    if entry.fmt != tx12.LIGHT:
        return "takes a PNG, not an EXR picture"
    if not tx12.takes_light(entry):
        return "is a lighting texture of a kind the manager can't change"
    layers = max(1, entry.layers)
    if layers > 1 and layer is None or (layer or 1) > layers:
        return ("has one layer, so its picture is named without a layer" if layers == 1 else
                f"has {layers} layers, so its picture's name must end in __layer1 to __layer{layers}")
    if size is not None and tuple(size) != (entry.width, entry.height):
        return f"needs a picture of exactly {entry.width}x{entry.height}, and this one is {size[0]}x{size[1]}"
    return None


def _scale(entry, png_w, png_h):
    """1 for a PNG the texture's size, 2, 4 or 8 for a larger texture, 0 for a PNG fitted to the texture's size."""
    w, h = entry.width, entry.height
    if (png_w, png_h) == (w, h):
        return 1
    for s in SCALES:
        if (png_w, png_h) == (w * s, h * s) and max(png_w, png_h) <= MAX_SIDE:
            return s
    return 0


def describe(entry, png_w, png_h):
    """What happens to a png_w x png_h PNG put in `entry`: "same size", "2x larger" (4x, 8x) or "fitted to WxH"
    (the texture's size)."""
    s = _scale(entry, png_w, png_h)
    if s == 1:
        return "same size"
    if s:
        return f"{s}x larger"
    return f"fitted to {entry.width}x{entry.height}"


def normal_pairs(pack_rel, names):
    """{colour texture name: its normal's name, lower-case} for the colour pictures whose normal gets the old logo
    taken out of its shine: in a pack named UNIFORM.TEX, each of `names` (the texture names the mods put in) that
    ends "-color" and whose "<stem>-normal" is not among them."""
    if pack_rel.replace("\\", "/").rsplit("/", 1)[-1].upper() != NORMAL_PACK:
        return {}
    brought = {n.lower() for n in names}
    out = {}
    for name in names:
        low = name.lower()
        if low.endswith("-color") and len(low) > len("-color"):
            normal = low[:-len("-color")] + "-normal"
            if normal not in brought:
                out[name] = normal
    return out


def _changeable(entry):
    return tx12.writable(entry.fmt) and entry.depth <= 1 and entry.layers <= 1


def _built(entry, rgba, count):
    """The tx12.NewEntry holding rgba's chain of `count` mips in entry's format, with a new preview when entry had
    one and rgba's average colour."""
    from . import pixels

    def stored(pic, top=None):
        ph, pw = pic.shape[:2]
        return pixels.swizzle(pixels.encode(entry.fmt, pic), *pixels.layout(entry.fmt, pw, ph),
                              pixels.block_gobs(entry.fmt, ph, top))

    levels = [(pic.shape[1], pic.shape[0], stored(pic, rgba.shape[0])) for pic in pixels.mips(rgba, count)]
    preview = None
    if entry.preview is not None:
        pw, ph = entry.preview.width, entry.preview.height
        preview = (pw, ph, stored(pixels.stand_in(rgba, pw, ph)))
    return tx12.NewEntry(entry.fmt, levels, preview, pixels.average(rgba))


def flattened_normal(pack, colour, normal, png_rgba):
    """The tx12.NewEntry for `normal` (of `pack`, the pack the pictures go into) with the old logo taken out of its
    shine, as the module docstring says, for the picture (an (h, w, 4) uint8 RGBA array, not written to) going into
    `colour`; None when no texel's colour differs by more than LOGO_DIFF, or when either texture is one the manager
    can't read or change (ASTC, layered): the normal is then left as it is."""
    from . import pixels

    if not (_changeable(colour) and _changeable(normal)):
        return None
    rgba = pixels.check_picture(png_rgba)
    nw, nh = normal.width, normal.height
    if _scale(colour, rgba.shape[1], rgba.shape[0]) == 0:      # fitted, as new_entry puts it in
        rgba = pixels.resize(rgba, colour.width, colour.height)
    new = pixels.resize(rgba, nw, nh)
    old = pixels.decode(colour.fmt, colour.width, colour.height, pack.unpacked(colour))
    if (colour.width, colour.height) != (nw, nh):
        old = pixels.resize(old, nw, nh)
    changed = pixels.differs(new, old, LOGO_DIFF)
    del new, old
    if not changed.any():
        return None
    pic = pixels.decode(normal.fmt, nw, nh, pack.unpacked(normal))
    if changed.all():
        pic[changed] = (*FLAT_NORMAL, pixels.median(pic[..., 3]))
    else:                                     # the fabric around each cleared spot, filled in from its edge
        _fill_from_around(pic, changed)
    return _built(normal, pic, min(max(normal.mips, 1), tx12.max_mips(nw, nh)))


PLAIN_REACH = 6               # the fill looks for plain fabric up to 2**6 = 64 texels away, else takes the median
PLAIN_NEAR = (32, 32, 16, 16)  # how far from the fabric median (r, g, b, shine) a texel may be and still be plain


def _fill_from_around(pic, changed, fabric=None):
    """Each changed texel of `pic` (h, w, 4 uint8, in place) set from the plain fabric around it. Only texels that
    look like plain fabric count: untouched and within PLAIN_NEAR of the texture's fabric median (`fabric`, else the
    per-channel median of the untouched texels). On a real jersey the cleared spot stops a texel or two inside the
    stitching, so the texels right around it are the stitching's shiny, tilted rim, which must not be copied in.
    The plain texels are averaged into ever coarser grids (2x2 cells, push-pull) and each changed texel takes the
    finest cell around it that holds some, so a spot on one panel takes that panel's fabric and a spot on another its
    own; with none within 2**PLAIN_REACH texels it takes the fabric median. Time grows with the area, not with how
    much is cleared. Works inside the changed texels' bounding box plus a margin."""
    import numpy as np

    if fabric is None:
        rest = pic[~changed]
        fabric = tuple(int(np.floor(np.median(rest[:, k]) + 0.5)) for k in range(4))
    fabric = np.array(fabric, np.float64)
    ys, xs = np.nonzero(changed)
    h, w = changed.shape
    m = 2 ** PLAIN_REACH
    y0, y1 = max(0, ys.min() - m), min(h, ys.max() + m + 1)
    x0, x1 = max(0, xs.min() - m), min(w, xs.max() + m + 1)
    box = pic[y0:y1, x0:x1].astype(np.float64)
    plain = ~changed[y0:y1, x0:x1] & (np.abs(box - fabric) <= np.array(PLAIN_NEAR)).all(-1)
    weight = plain.astype(np.float64)
    value = box * weight[..., None]
    levels = [(value, weight)]               # value = sum of the plain texels, weight = how many
    for _ in range(PLAIN_REACH):
        hh, ww = value.shape[:2]
        if hh == 1 and ww == 1:
            break
        ph, pw = hh % 2, ww % 2
        v = np.pad(value, ((0, ph), (0, pw), (0, 0)))
        wt = np.pad(weight, ((0, ph), (0, pw)))
        value = v[0::2, 0::2] + v[1::2, 0::2] + v[0::2, 1::2] + v[1::2, 1::2]
        weight = wt[0::2, 0::2] + wt[1::2, 0::2] + wt[0::2, 1::2] + wt[1::2, 1::2]
        levels.append((value, weight))
    # pull: the coarsest grid's empty cells take the fabric median; finer empty cells their parent's average
    v, wt = levels[-1]
    mean = np.where((wt > 0)[..., None], v / np.maximum(wt, 1e-9)[..., None], fabric)
    for v, wt in reversed(levels[:-1]):
        up = np.repeat(np.repeat(mean, 2, 0), 2, 1)[:v.shape[0], :v.shape[1]]
        here = v / np.maximum(wt, 1e-9)[..., None]
        mean = np.where((wt > 0)[..., None], here, up)
    sub = changed[y0:y1, x0:x1]
    pic[y0:y1, x0:x1][sub] = np.clip(np.floor(mean[sub] + 0.5), 0, 255).astype(np.uint8)


def new_entry(pack, entry, png_rgba):
    """The tx12.NewEntry that puts the PNG's picture (an (h, w, 4) uint8 RGBA array, not written to) in `entry` of
    `pack`, by the rules above. Raises tx12.TexError (one plain sentence) for a texture it can't change or a picture
    that isn't 8-bit RGBA."""
    from . import pixels

    if not tx12.writable(entry.fmt):
        raise tx12.TexError(pixels.REFUSED)
    if entry.depth > 1 or entry.layers > 1:
        raise tx12.TexError(f"{entry.name} in {pack.name} is a layered texture the manager can't change.")
    rgba = pixels.check_picture(png_rgba)
    png_h, png_w = rgba.shape[:2]
    opaque = bool((rgba[..., 3] == 255).all())
    w0, h0 = entry.width, entry.height
    count = min(max(entry.mips, 1), tx12.max_mips(w0, h0))
    s = _scale(entry, png_w, png_h)
    if s == 0:
        rgba, s = pixels.resize(rgba, w0, h0), 1
    w, h = w0 * s, h0 * s
    if count > 1:                                             # one mip (menu art) stays one mip
        count = min(count + s.bit_length() - 1, tx12.max_mips(w, h))

    if opaque and pixels.CODECS.get(entry.fmt) != "bc4":      # BC4 has no alpha to keep
        alpha = _old_alpha(pack, entry, w, h)
        if alpha is not None:
            if rgba is png_rgba:
                rgba = rgba.copy()
            rgba[..., 3] = alpha
            del alpha
    return _built(entry, rgba, count)


def _old_alpha(pack, entry, w, h):
    """The original's level-0 alpha at w x h (resized when larger), or None when the original is opaque. A copy, so
    the decoded original is freed before the encoding starts."""
    from . import pixels

    old = pixels.decode(entry.fmt, entry.width, entry.height, pack.unpacked(entry))
    if (old[..., 3] == 255).all():
        return None
    if (w, h) != (entry.width, entry.height):
        old = pixels.resize(old, w, h)
    return old[..., 3].copy()


def lit_entry(pack, entry, picture, layer=None, before=None, say=None, box=None):
    """(the tx12.NewEntry with `picture` (an (h, w, 3) uint16 array of half float bits, exr.read's) as the light of
    one layer (1 is the first) of `entry`, how many of its 4x4 blocks changed). before: the NewEntry another layer's
    picture already made. box: only this part of the picture goes in (exr.stored). say(done, total):
    bc6h.encode_over's."""
    from . import bc6h

    why = light_problem(entry, True, layer, (picture.shape[1], picture.shape[0]))
    if why:
        raise tx12.TexError(f"{entry.name} {why}.")
    data = pack.unpacked(entry) if before is None else before.levels[0][2]
    w, h, size = entry.width, entry.height, entry.levels[0].size
    at = ((layer or 1) - 1) * size
    new, changed = bc6h.encode_over(w, h, data[at:at + size], picture, say=say, box=box)
    return (tx12.NewEntry(entry.fmt, [(w, h, data[:at] + new + data[at + size:])], None,
                          entry.average or (0.0, 0.0, 0.0, 0.0), max(1, entry.layers)), changed)
