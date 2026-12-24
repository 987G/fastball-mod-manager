"""The texture worker: puts a mod's PNG pictures into one texture pack.

layer.py runs it under the setup's Python (it needs numpy), below normal priority, one pack at a time:

    <python> -I -X utf8 -c <procs.BOOT> texworker.py <job.json>

The job: {"pack": the pack to start from, "out": where the new pack goes, "replace": [{"name": a texture
name, "png": a picture, "normal": optional, the colour texture's normal map}, ...]}. Every texture of that name
(any case) is replaced by the picture, the way app/tex/replace.py says; with "normal", each texture of that name
also has the old logo taken out of its shine where the picture changes the colour (replace.flattened_normal; left
as it is where it changes nothing). The pack is written to "out" only (tx12.write: a temporary file beside it, synced,
then put in place); nothing else is written. Output is UTF-8. While it works it prints a line at each step
(the manager stops a worker that says nothing for a few minutes): "reading <png>: row <d> of <t>" every 256
rows of a picture, "encoded <name> <k> of <m>" after each texture of that name, "progress <done> <total>"
after each picture. Prints one JSON line last: {"ok": true, "notes": ["name: 2x larger", "<normal>: old logo
taken out of the shine", ...]} and exits 0,
or {"ok": false, "error": "<one plain sentence>"} and exits 1.

A stadium's lighting texture takes an EXR: {"name", "exr": the picture, "layer": 1 or up, null for a texture with one
layer} (replace.lit_entry). Prints "encoding <name>: <done> of <total> blocks" as it goes.

With "fonts": {"sheet": a texture name, "top": its first free row, "glyphs": [{"x", "y", "w", "h", "pad",
"contours"}, ...]} (app/layouts/fontsheet.py's job()), the letters are drawn into that texture's rows from "top" down
(app/tex/sdf.py), the rows above kept as the game's blocks.

A "pictures" job draws textures for the TEXTURES screen instead: {"job": "pictures", "pack": the pack, "items":
[{"index": the entry, "png": the whole texture as a PNG, "max": draw it no larger than this a side (from the
smallest mip that is at least that big; 0 or none: mip 0), "opaque": true leaves the alpha out of "png", "mask":
its alpha as a grey PNG, "rgb": its colour with the alpha left out, "raw": the game's own blocks of mip 0 in a file
other programs read (.astc for ASTC, .dds otherwise)}, ...]}; each of png/mask/rgb/raw is optional. ASTC is drawn
by tex/astc.py; a format nothing here can draw (0x14) only goes out raw. A lighting texture (tx12.LIGHT) is drawn toned
to its own brightest light (bc6h.toned), its layers one under another, or only "layer": k. For one, "layers": [{"exr":
the layer with its whole range, "png": the toned view}, ...] writes one of each per layer, and "view": an EXR of a mod
is drawn into "png" in its place. Prints
"picture <index>" after each item and "progress <done> <total>"; one texture that can't be drawn is a "failed"
entry, not a stop. Last line: {"ok": true, "failed": {"<index>": "<one
plain sentence>", ...}}.
"""
import json
import os
import sys
from pathlib import Path

if __package__:
    from .tex import exr, png, tx12
else:                       # run as a script through procs.BOOT: app/ is first on sys.path
    from tex import exr, png, tx12

THREADS = max(1, min(6, (os.cpu_count() or 2) // 2))   # encoder threads: leave the rest of the PC free


def _say(line):
    print(line, flush=True)


def _answer(result):
    print(json.dumps(result), flush=True)
    return 0 if result.get("ok") else 1


def _normals(pack, replaced, colours, name, rgba, replace):
    """Takes the old logo out of the shine of each texture called `name` (the colour's normal) the picture `rgba`
    changes (replace.flattened_normal, from the pack's own normal), into `replaced`; the note when any was. Each
    normal is compared with the colour texture of the same place in the pack when the counts match, else the
    first. A normal a picture already replaces is left to it."""
    normals = pack.find(name)
    changed = 0
    for k, entry in enumerate(normals):
        if entry.index in replaced:
            continue
        colour = colours[k] if len(colours) == len(normals) else colours[0]
        try:
            new = replace.flattened_normal(pack, colour, entry, rgba)
        except tx12.TexError as err:
            raise tx12.TexError(f"{name} in {pack.name}: {err}") from None
        if new is not None:
            replaced[entry.index] = new
            changed += 1
        _say(f"encoded {name} {k + 1} of {len(normals)}")
    return [f"{name}: {replace.NORMAL_NOTE}"] if changed else []


def build(job):
    """Builds the job's pack; the notes for each picture."""
    import numpy as np

    if __package__:
        from .tex import pixels, replace
    else:
        from tex import pixels, replace
    pixels.THREADS = THREADS

    pack = tx12.Pack.read(job["pack"])
    replaced, notes = {}, []
    total = len(job["replace"])
    _say(f"progress 0 {total}")
    for done, item in enumerate(job["replace"], 1):
        name, picture = item["name"], Path(item.get("exr") or item["png"])
        _say(f"reading {picture.name}")
        entries = pack.find(name)
        if not entries:
            raise tx12.TexError(f"{pack.name} has no texture called {name}.")
        if item.get("exr"):
            notes.append(_light(pack, replaced, entries, picture, item.get("layer"), replace))
            _say(f"progress {done} {total}")
            continue
        try:
            w, h, data = png.read(picture, lambda d, t, n=picture.name: _say(f"reading {n}: row {d} of {t}"))
        except png.PngError as err:
            raise tx12.TexError(f"{picture.name}: {err}") from None
        rgba = np.frombuffer(data, np.uint8).reshape(h, w, 4)
        del data
        for k, entry in enumerate(entries, 1):
            try:
                replaced[entry.index] = replace.new_entry(pack, entry, rgba)
            except tx12.TexError as err:
                raise tx12.TexError(f"{name} in {pack.name}: {err}") from None
            _say(f"encoded {name} {k} of {len(entries)}")
        notes.append(f"{name}: {replace.describe(entries[0], w, h)}")
        normal = item.get("normal")
        if isinstance(normal, str) and normal:
            notes += _normals(pack, replaced, entries, normal, rgba, replace)
        del rgba
        _say(f"progress {done} {total}")
    if isinstance(job.get("fonts"), dict):
        notes += _fonts(pack, replaced, job["fonts"])
    _say(f"writing {pack.name}")
    tx12.write(pack, replaced, job["out"])
    return notes


def _light(pack, replaced, entries, picture, layer, replace):
    """Puts an EXR in as the light of one layer of `entries`, into `replaced`; the note."""
    try:
        _w, _h, halves = exr.read(picture)
        box = exr.stored(picture)
    except exr.ExrError as err:
        raise tx12.TexError(f"{picture.name}: {err}") from None
    changed = 0
    for entry in entries:
        def say(done, total, name=entry.name):
            _say(f"encoding {name}: {done} of {total} blocks")
        try:
            replaced[entry.index], n = replace.lit_entry(pack, entry, halves, layer, replaced.get(entry.index), say,
                                                         box)
        except tx12.TexError as err:
            raise tx12.TexError(f"{pack.name}: {err}") from None
        changed += n
    name = entries[0].name + (f" layer {layer}" if layer else "")
    return f"{name}: {changed} of its 4x4 blocks changed"


def _fonts(pack, replaced, spec):
    """Draws imported letters (layouts/fontsheet.py's job) into the font sheet's free rows: only the blocks from
    row `top` down are encoded again, the rows above keep the game's own blocks."""
    import numpy as np

    if __package__:
        from .tex import pixels, sdf
    else:
        from tex import pixels, sdf
    entries = pack.find(spec.get("sheet", ""))
    if not entries:
        raise tx12.TexError(f"{pack.name} has no font sheet called {spec.get('sheet')}.")
    entry = entries[0]
    w, h, top = entry.width, entry.height, spec.get("top")
    if (entry.fmt not in pixels.CODECS or entry.mips != 1 or entry.layers > 1 or entry.depth > 1
            or not isinstance(top, int) or not 0 <= top < h or top % 4):
        raise tx12.TexError(f"The font sheet in {pack.name} is not one the manager can draw letters into.")
    region = np.zeros((h - top, w, 4), np.uint8)
    region[..., :3] = 255
    glyphs = spec.get("glyphs") or []
    for k, g in enumerate(glyphs, 1):
        x, y, gw, gh = (int(g[key]) for key in ("x", "y", "w", "h"))
        if not (0 <= x and x + gw <= w and top <= y and y + gh <= h and gw > 0 and gh > 0):
            raise tx12.TexError("An imported letter doesn't fit in the font sheet's free rows.")
        a = sdf.draw(gw, gh, g.get("contours") or [], int(g.get("pad", 0)))
        rows = region[y - top:y - top + gh, x:x + gw, 3]
        np.maximum(rows, a, out=rows)
        if k % 64 == 0:
            _say(f"drew {k} of {len(glyphs)} letters")
    if entry.index in replaced:
        data = replaced[entry.index].levels[0][2]
    else:
        data = pack.unpacked(entry)
    width_bytes, rows = pixels.layout(entry.fmt, w, h)
    linear = bytearray(pixels.deswizzle(data, width_bytes, rows))
    block_h = tx12.FORMATS[entry.fmt].block_h
    start = (top // block_h) * width_bytes
    _say(f"encoding the letters into {entry.name}")
    new = pixels.encode(entry.fmt, region)
    linear[start:start + len(new)] = new
    avg = entry.average or (1.0, 1.0, 1.0, 0.5)
    replaced[entry.index] = tx12.NewEntry(entry.fmt, [(w, h, pixels.swizzle(bytes(linear), width_bytes, rows))],
                                          None, tuple(avg))
    return [f"{entry.name}: {len(glyphs)} imported letters drawn"]


DXGI = {0x02: 28, 0x05: 71, 0x0D: 71, 0x06: 77, 0x07: 77, 0x13: 80, 0x14: 83, 0x15: 95, 0x16: 98}
CANT_DRAW = "The manager can't draw this texture's format; EXPORT saves the game's own copy of it."


def _mip(entry, smallest):
    """(mip, width, height, offset in the unpacked texture): mip 0, or with `smallest` the smallest mip whose longer
    side is still at least that big."""
    m = 0
    if smallest and len(entry.levels) == entry.mips:
        while (m + 1 < len(entry.levels)
               and max(entry.levels[m + 1].width, entry.levels[m + 1].height) >= smallest):
            m += 1
    lv = entry.levels[m]
    return m, lv.width, lv.height, sum(x.size for x in entry.levels[:m])


def _write_raw(entry, data, path):
    """Mip 0's blocks, deswizzled, in an .astc or a DDS (DX10 header) file."""
    if __package__:
        from .tex import pixels
    else:
        from tex import pixels
    f = tx12.FORMATS.get(entry.fmt)
    dxgi = DXGI.get(entry.fmt)
    if entry.layers > 1 or entry.depth > 1:
        raise tx12.TexError("This texture has several layers, which the manager can't export yet.")
    if f is None or (dxgi is None and entry.fmt != 0x59):
        raise tx12.TexError("This texture's format is not one the manager knows.")
    w, h = entry.levels[0].width, entry.levels[0].height
    blocks = pixels.deswizzle(data, *pixels.layout(entry.fmt, w, h))
    if entry.fmt == 0x59:
        head = (bytes.fromhex("13aba15c") + bytes([f.block_w, f.block_h, 1]) + w.to_bytes(3, "little")
                + h.to_bytes(3, "little") + (1).to_bytes(3, "little"))
    else:
        import struct
        pitch = len(blocks) // -(-h // f.block_h) if f.block_w > 1 else w * 4
        flags = 0x1 | 0x2 | 0x4 | 0x1000 | (0x80000 if f.block_w > 1 else 0x8)
        head = b"DDS " + struct.pack("<7I44x", 124, flags, h, w, pitch if f.block_w == 1 else len(blocks), 0, 1)
        head += struct.pack("<2I4s5I", 32, 0x4, b"DX10", 0, 0, 0, 0, 0)
        head += struct.pack("<5I", 0x1000, 0, 0, 0, 0)
        head += struct.pack("<5I", dxgi, 3, 0, 1, 0)
    _atomic(Path(path), head + blocks)


def _atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    os.replace(part, path)


def _png_out(path, rgba):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    png.write(part, rgba.shape[1], rgba.shape[0], rgba.tobytes())
    os.replace(part, path)


def _light_pictures(pack, entry, item):
    """What an item asks of a lighting texture: its layers, or one of them, toned as a PNG, and each layer's EXR."""
    import numpy as np

    if __package__:
        from .tex import bc6h, pixels
    else:
        from tex import bc6h, pixels
    if not tx12.takes_light(entry):
        raise tx12.TexError(CANT_DRAW)
    if item.get("view"):
        _png_out(item["png"], bc6h.toned(exr.read(item["view"])[2]))
        return
    w, h, size = entry.width, entry.height, entry.levels[0].size
    data = pack.unpacked(entry)
    if item.get("raw"):
        _write_raw(entry, data, item["raw"])
    files = item.get("layers") or []
    one, views = item.get("layer"), []
    most = item.get("max") or 0                          # a small picture alone needs only some of the blocks
    every = max(1, min(max(w, h) // (most * 4), min(w, h) // 32)) if most and not files else 1
    for k in range(max(1, entry.layers)):
        out = files[k] if k < len(files) else {}
        if not out and (not item.get("png") or one not in (None, k + 1)):
            continue
        halves = bc6h.decode(w, h, data[k * size:(k + 1) * size], every=every)
        _say(f"decoded {entry.name} layer {k + 1}")
        if out.get("exr"):
            path = Path(out["exr"])
            path.parent.mkdir(parents=True, exist_ok=True)
            exr.write(path, halves, pixels._run)
        view = bc6h.toned(halves)
        if out.get("png"):
            _png_out(out["png"], view)
        if item.get("png") and one in (None, k + 1):
            views.append(view)
    if item.get("png"):
        if not views:
            raise tx12.TexError(f"{entry.name} has no layer {one}.")
        rgba = np.concatenate(views)
        longest = max(rgba.shape[:2])
        if most and longest > most:
            k = most / longest
            rgba = pixels.resize(rgba, max(1, round(rgba.shape[1] * k)), max(1, round(rgba.shape[0] * k)))
        _png_out(item["png"], rgba)


def _picture(pack, item):
    import numpy as np

    if __package__:
        from .tex import astc, pixels
    else:
        from tex import astc, pixels
    index = item.get("index")
    if not isinstance(index, int) or not 0 <= index < len(pack.entries):
        raise tx12.TexError(f"{pack.name} has no texture number {index}.")
    entry = pack.entries[index]
    if entry.fmt == tx12.LIGHT:
        return _light_pictures(pack, entry, item)
    data = None
    if item.get("raw"):
        data = pack.unpacked(entry)
        _write_raw(entry, data, item["raw"])
    if not any(item.get(k) for k in ("png", "mask", "rgb")):
        return
    if entry.fmt != 0x59 and entry.fmt not in pixels.CODECS or len(entry.levels) != entry.mips:
        raise tx12.TexError(CANT_DRAW)
    smallest = item.get("max") or 0
    m, w, h, at = _mip(entry, smallest)
    if data is None:
        data = pack.unpacked(entry)
    if entry.fmt == 0x59:
        lin = pixels.deswizzle(data[at:], *pixels.layout(entry.fmt, w, h),
                               pixels.block_gobs(entry.fmt, h, entry.levels[0].height))
        rgba = np.frombuffer(astc.decode(w, h, lin), np.uint8).reshape(h, w, 4)
    else:
        rgba = pixels.decode(entry.fmt, w, h, data[at:], top=entry.levels[0].height)
    if smallest and max(w, h) > smallest:
        k = smallest / max(w, h)
        rgba = pixels.resize(np.ascontiguousarray(rgba), max(1, round(w * k)), max(1, round(h * k)))
    if item.get("png"):
        if item.get("opaque"):            # uniforms: alpha is a mask, not see-through
            rgba = np.array(rgba)
            rgba[..., 3] = 255
        _png_out(item["png"], rgba)
    if item.get("mask"):
        a = rgba[..., 3]
        _png_out(item["mask"], np.stack([a, a, a, np.full_like(a, 255)], 2))
    if item.get("rgb"):
        out = np.array(rgba)
        out[..., 3] = 255
        _png_out(item["rgb"], out)


def pictures(job):
    """Draws the job's items; {index: why} for the ones that could not be drawn."""
    if __package__:
        from .tex import pixels
    else:
        from tex import pixels
    pixels.THREADS = THREADS
    pack = tx12.Pack.read(job["pack"])
    items = [i for i in job["items"] if isinstance(i, dict)]
    failed = {}
    _say(f"progress 0 {len(items)}")
    for done, item in enumerate(items, 1):
        try:
            _picture(pack, item)
        except (tx12.TexError, png.PngError, exr.ExrError, ValueError, OSError) as err:
            failed[str(item.get("index"))] = str(err) or type(err).__name__
        _say(f"picture {item.get('index')}")
        _say(f"progress {done} {len(items)}")
    return failed


def main(argv):
    if hasattr(sys.stdout, "reconfigure"):   # file names in the lines may be outside the Windows code page
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        job = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        if isinstance(job, dict) and job.get("job") == "pictures":
            return _pictures_main(job)
        if not (isinstance(job, dict) and isinstance(job.get("pack"), str) and isinstance(job.get("out"), str)
                and isinstance(job.get("replace"), list)):
            raise ValueError
    except (IndexError, OSError, ValueError):
        return _answer({"ok": False, "error": "The texture builder was given no job it could read."})
    try:
        import numpy  # noqa: F401
    except ImportError:
        return _answer({"ok": False, "error": f"The Python that builds textures ({sys.executable}) has no "
                                              "numpy, which it needs."})
    try:
        notes = build(job)
    except (tx12.TexError, png.PngError) as err:
        return _answer({"ok": False, "error": str(err)})
    except MemoryError:
        return _answer({"ok": False, "error": "There was not enough memory to build this pack."})
    except Exception as err:   # anything else: still one answer, never a half-written pack
        return _answer({"ok": False, "error": f"The texture builder stopped on an error ({type(err).__name__}: "
                                              f"{err})."})
    return _answer({"ok": True, "notes": notes})


def _pictures_main(job):
    if not (isinstance(job.get("pack"), str) and isinstance(job.get("items"), list)):
        return _answer({"ok": False, "error": "The texture builder was given no job it could read."})
    try:
        import numpy  # noqa: F401
    except ImportError:
        return _answer({"ok": False, "error": f"The Python that draws textures ({sys.executable}) has no "
                                              "numpy, which it needs."})
    try:
        failed = pictures(job)
    except (tx12.TexError, png.PngError) as err:
        return _answer({"ok": False, "error": str(err)})
    except MemoryError:
        return _answer({"ok": False, "error": "There was not enough memory to draw this pack."})
    except Exception as err:
        return _answer({"ok": False, "error": f"The texture drawer stopped on an error ({type(err).__name__}: "
                                              f"{err})."})
    return _answer({"ok": True, "failed": failed})


if __name__ == "__main__":
    sys.exit(main(sys.argv))
