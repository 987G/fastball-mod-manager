"""The picture worker: one texture of a texture pack saved as a PNG (the ROSTERS screen's faces, logos, uniforms).

app/rosterpics.py runs it under the setup's Python (it needs numpy), below normal priority:

    <python> -I -X utf8 -c <procs.BOOT> picworker.py <job.json>

The job: {"pack": the pack, "name": a texture name (any case; the first texture of that name), "out": the PNG to
write}. The largest picture of the texture is written (a temporary file beside "out", then put in place); nothing
else is written. Prints one JSON line: {"ok": true, "width": w, "height": h} and exits 0, or {"ok": false,
"error": "<one plain sentence>"} and exits 1.
"""
import json
import os
import sys
from pathlib import Path

if __package__:
    from .tex import png, tx12
else:                       # run as a script through procs.BOOT: app/ is first on sys.path
    from tex import png, tx12


def _answer(result):
    print(json.dumps(result), flush=True)
    return 0 if result.get("ok") else 1


def export(job):
    if __package__:
        from .tex import pixels
    else:
        from tex import pixels
    pack = tx12.Pack.read(job["pack"])
    entries = pack.find(job["name"])
    if not entries:
        raise tx12.TexError(f"{pack.name} has no picture called {job['name']}.")
    entry = entries[0]
    rgba = pixels.decode(entry.fmt, entry.width, entry.height, pack.unpacked(entry))
    out = Path(job["out"])
    tmp = out.with_name(out.name + ".tmp")
    png.write(tmp, entry.width, entry.height, rgba.tobytes())
    os.replace(tmp, out)
    return entry.width, entry.height


def main(argv):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        job = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        if not all(isinstance(job.get(k), str) for k in ("pack", "name", "out")):
            raise ValueError
    except (IndexError, OSError, ValueError, AttributeError):
        return _answer({"ok": False, "error": "The picture maker was given no job it could read."})
    try:
        import numpy  # noqa: F401
    except ImportError:
        return _answer({"ok": False, "error": f"The Python that makes pictures ({sys.executable}) has no numpy, "
                                              "which it needs."})
    try:
        w, h = export(job)
    except (tx12.TexError, png.PngError) as err:
        return _answer({"ok": False, "error": str(err)})
    except Exception as err:   # anything else: still one answer
        return _answer({"ok": False, "error": f"The picture maker stopped on an error ({type(err).__name__}: {err})."})
    return _answer({"ok": True, "width": w, "height": h})


if __name__ == "__main__":
    sys.exit(main(sys.argv))
