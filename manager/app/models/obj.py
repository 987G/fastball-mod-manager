"""Wavefront OBJ out (with an MTL naming each mesh's colour texture as a PNG) and in.

Axes and units are the game's own (feet; the bat lies along z), so a mesh exported, changed in Blender with the same
axis settings and brought back fits where it was. UVs: the game's v runs down the picture, OBJ's up, so v is written
as 1 - v and read back the same way. Reading takes v, vt, vn and f lines (any polygon, fanned into triangles;
negative numbers count back from the end); groups, objects and materials are all one mesh.
"""
import math

MAX_CORNERS = 0xFFFF
MAX_BYTES = 64 * 1024 * 1024
MAX_COORD = 1e6                 # a corner further out than this (feet) is a mistake, not a model
MAX_FLOAT = 3.4e38              # the largest a float32 holds


class ObjError(Exception):
    """A plain sentence: why the OBJ can't be used."""


def _f(x: float) -> str:
    s = f"{x:.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def write(meshes: list, mtl_name: str | None = None) -> str:
    """OBJ text. meshes: [{"name", "positions", "normals" (or None), "uvs" (or None), "triangles",
    "material" (or None)}]."""
    out = ["# Exported by Show Mod Manager. Units: feet, the game's own axes."]
    if mtl_name:
        out.append(f"mtllib {mtl_name}")
    base_v = base_t = base_n = 0
    for m in meshes:
        name = "".join(c if c.isalnum() or c in "-_." else "_" for c in m["name"]) or "mesh"
        out.append(f"o {name}")
        out.extend(f"v {_f(p[0])} {_f(p[1])} {_f(p[2])}" for p in m["positions"])
        uvs, normals = m.get("uvs"), m.get("normals")
        if uvs:
            out.extend(f"vt {_f(u)} {_f(1.0 - v)}" for u, v in uvs)
        if normals:
            out.extend(f"vn {_f(n[0])} {_f(n[1])} {_f(n[2])}" for n in normals)
        if m.get("material"):
            out.append(f"usemtl {m['material']}")
        for tri in m["triangles"]:
            if tri[0] == tri[1] == tri[2]:
                continue
            corners = []
            for k in tri:
                v = base_v + k + 1
                t = f"{base_t + k + 1}" if uvs else ""
                n = f"{base_n + k + 1}" if normals else ""
                corners.append(f"{v}/{t}/{n}" if n else (f"{v}/{t}" if t else f"{v}"))
            out.append("f " + " ".join(corners))
        base_v += len(m["positions"])
        base_t += len(uvs) if uvs else 0
        base_n += len(normals) if normals else 0
    return "\n".join(out) + "\n"


def write_mtl(materials: dict) -> str:
    """MTL text: {material name: PNG file name or None}."""
    out = ["# Exported by Show Mod Manager."]
    for name, png in materials.items():
        out += [f"newmtl {name}", "Kd 1 1 1"]
        if png:
            out.append(f"map_Kd {png}")
    return "\n".join(out) + "\n"


def _index(word: str, count: int, what: str) -> int:
    try:
        k = int(word)
    except ValueError:
        raise ObjError(f"The OBJ has a face with a {what} number that is not a number.") from None
    k = k - 1 if k > 0 else count + k
    if not 0 <= k < count:
        raise ObjError(f"The OBJ has a face pointing at a {what} it doesn't have.")
    return k


def read(text: str) -> dict:
    """{"positions", "normals" (or None), "uvs" (or None), "triangles"}: one mesh, corners shared where position,
    UV and normal are all the same."""
    vs, vts, vns = [], [], []
    corners: dict = {}
    positions, uvs, normals, triangles = [], [], [], []
    has_t = has_n = None
    for line in text.splitlines():
        bits = line.split()
        if not bits or bits[0].startswith("#"):
            continue
        tag = bits[0]
        try:
            if tag == "v":
                vs.append(tuple(float(x) for x in bits[1:4]))
                if len(vs[-1]) != 3:
                    raise ValueError
            elif tag == "vt":
                vts.append((float(bits[1]), float(bits[2]) if len(bits) > 2 else 0.0))
            elif tag == "vn":
                vns.append(tuple(float(x) for x in bits[1:4]))
        except (ValueError, IndexError):
            raise ObjError("The OBJ has a line with numbers that can't be read.") from None
        if tag != "f":
            continue
        face = []
        for word in bits[1:]:
            parts = word.split("/")
            v = _index(parts[0], len(vs), "corner")
            t = _index(parts[1], len(vts), "UV") if len(parts) > 1 and parts[1] else None
            n = _index(parts[2], len(vns), "normal") if len(parts) > 2 and parts[2] else None
            has_t = (t is not None) if has_t is None else (has_t and t is not None)
            has_n = (n is not None) if has_n is None else (has_n and n is not None)
            key = (v, t, n)
            k = corners.get(key)
            if k is None:
                k = corners[key] = len(positions)
                positions.append(vs[v])
                uvs.append(vts[t] if t is not None else None)
                normals.append(vns[n] if n is not None else None)
                if len(positions) > MAX_CORNERS:
                    raise ObjError(f"The OBJ has more than {MAX_CORNERS:,} corners, more than one mesh of the game "
                                   "can take; make it simpler.")
            face.append(k)
        if len(face) < 3:
            continue
        for j in range(1, len(face) - 1):
            triangles.append((face[0], face[j], face[j + 1]))
    if not triangles:
        raise ObjError("The OBJ has no faces.")
    if any(not all(math.isfinite(c) and abs(c) <= MAX_COORD for c in p) for p in positions):
        raise ObjError("The OBJ has a corner that is not a number or is more than a million units from the middle.")
    for what, values in (("UV", uvs), ("normal", normals)):
        if any(v is not None and not all(math.isfinite(c) and abs(c) <= MAX_FLOAT for c in v) for v in values):
            raise ObjError(f"The OBJ has a {what} that is not a usable number.")
    out_uvs = [(u, 1.0 - v) for u, v in uvs] if has_t and all(t is not None for t in uvs) else None
    out_normals = normals if has_n and all(n is not None for n in normals) else None
    return {"positions": positions, "normals": out_normals, "uvs": out_uvs, "triangles": triangles}
