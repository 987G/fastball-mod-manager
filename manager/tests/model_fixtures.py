"""Synthetic models for the 3D MODELS tests: NAME.MOD + NAME.0.MOD laid out by hand the way the game's are (phase 8a
plan, "Format facts"). Nothing here comes from the game, and nothing here uses app/models to build them.

model(meshes, kind) -> (desc, geo). meshes: [{"name", "positions" [(x, y, z)], "normals", "uvs", "triangles"}],
"light" too for "prop": its places in the baked light.
kind "bat": positions 4 x half (w = z), normal + tangent packed 10:10:10:2, two UV sets as halves (strides 8, 8, 8);
"prop": positions 4 x float + colour 4 x byte, tangent and normal 4 x half, UV halves + lightmap UV floats (20, 16,
12); "skinned": bone indices and weights + positions as halves, normal + tangent packed (16, 8); "plain3": positions,
normals, tangents as 3 floats, UVs as 2 floats (12, 24, 8). A stream record's +0x18 holds the vertex count's
bit_length(), as in every game model.
"""
import math
import struct

PAD = b"\xad"
ALIGN = {b"CLAS_VBO": 256, b"CLAS_EBO": 256, b"VOID_VBO": 256, b"VOID_EBO": 256, b"VOIDDRBL": 128}
TEX_HASH = 0xD5DBE45D

LAYOUTS = {
    "bat": ("Bat", [("Positions", [("Position", "POSITION", ["kFloat_16"] * 4)]),
                    ("VertexData", [("Normal", "NORMAL", ["kFP_1_0_9"] * 3 + ["kFP_0_0_2"]),
                                    ("Tangent", "TANGENT", ["kFP_1_0_9"] * 3 + ["kFP_0_0_2"])]),
                    ("UVs", [("UV_color", "TEXCOORD", ["kFloat_16"] * 2),
                             ("UV_logo0", "TEXCOORD", ["kFloat_16"] * 2)])]),
    "prop": ("POS_TF_N_UVMAP1_UVLIGHTMAP",
             [("Positions", [("Position", "POSITION", ["kFloat_32"] * 4), ("Color", "COLOR", ["kFP_0_0_8"] * 4)]),
              ("NormTanFlip", [("TanFlip", "TANGENT", ["kFloat_16"] * 4), ("Normal", "NORMAL", ["kFloat_16"] * 4)]),
              ("UVs", [("UV_MAP1", "TEXCOORD", ["kFloat_16"] * 2), ("UV_LIGHTMAP", "TEXCOORD", ["kFloat_32"] * 2)])]),
    "skinned": ("Shoes", [("Positions", [("Indices", "BLENDINDICES", ["kUInt_8"] * 4),
                                         ("Weights", "BLENDWEIGHT", ["kFP_0_0_8"] * 4),
                                         ("Position", "POSITION", ["kFloat_16"] * 4)]),
                          ("VertexData", [("Normal", "NORMAL", ["kFP_1_0_9"] * 3 + ["kFP_0_0_2"]),
                                          ("Tangent", "TANGENT", ["kFP_1_0_9"] * 3 + ["kFP_0_0_2"])])]),
    "plain3": ("POS_N_UV", [("Positions", [("Position", "POSITION", ["kFloat_32"] * 3)]),
                            ("Vectors", [("Normal", "NORMAL", ["kFloat_32"] * 3),
                                         ("Tangent", "TANGENT", ["kFloat_32"] * 3)]),
                            ("UVs", [("UV", "TEXCOORD", ["kFloat_32"] * 2)])]),
}
STRIDES = {"bat": [8, 8, 8], "prop": [20, 16, 12], "skinned": [16, 8], "plain3": [12, 24, 8]}


def p10(x, y, z, w):
    v = 0
    for k, c in enumerate((x, y, z)):
        v |= (int(round(max(-1, min(1, c)) * 511)) & 0x3FF) << (10 * k)
    return v | (w << 30)


def vertex_bytes(kind, m):
    """One bytes per buffer."""
    pos, nrm, uvs = m["positions"], m.get("normals") or [(0.0, 0.0, 1.0)] * len(m["positions"]), \
        m.get("uvs") or [(0.0, 0.0)] * len(m["positions"])
    out = []
    if kind == "bat":
        out.append(b"".join(struct.pack("<4e", x, y, z, z) for x, y, z in pos))
        out.append(b"".join(struct.pack("<II", p10(*n, 0), p10(1.0, 0.0, 0.0, 3)) for n in nrm))
        out.append(b"".join(struct.pack("<4e", u, v, u * 0.5, v * 0.5) for u, v in uvs))
    elif kind == "prop":
        out.append(b"".join(struct.pack("<4f4B", x, y, z, z, 200, 100, 50, 255) for x, y, z in pos))
        out.append(b"".join(struct.pack("<8e", 1, 0, 0, 1, *n, 0) for n in nrm))
        light = m.get("light") or [(0.25, 0.75)] * len(pos)
        out.append(b"".join(struct.pack("<2e2f", u, v, *b) for (u, v), b in zip(uvs, light)))
    elif kind == "plain3":
        out.append(b"".join(struct.pack("<3f", *p) for p in pos))
        out.append(b"".join(struct.pack("<6f", *n, 1.0, 0.0, 0.0) for n in nrm))
        out.append(b"".join(struct.pack("<2f", u, v) for u, v in uvs))
    else:
        out.append(b"".join(struct.pack("<4B4B4e", 1, 0, 0, 0, 255, 0, 0, 0, x, y, z, 1) for x, y, z in pos))
        out.append(b"".join(struct.pack("<II", p10(*n, 0), p10(1.0, 0.0, 0.0, 3)) for n in nrm))
    return out


def lay(chunks, outside=()):
    """Bytes of chunks [(tag, count, data)] with the game's boundaries; `outside` the ones after the container."""
    out = bytearray(16)
    inside_end = 16
    every = list(chunks) + list(outside)
    for i, (tag, count, data) in enumerate(every):
        start = len(out)
        out += tag + struct.pack("<II", count, 0) + data
        if i + 1 < len(every):
            align = ALIGN.get(every[i + 1][0], 16)
            while (len(out) + 16) % align:
                out += PAD
        struct.pack_into("<I", out, start + 12, len(out) - start - 16)
        if i < len(chunks):
            inside_end = len(out)
    out[:16] = b"IFF0MODL" + struct.pack("<II", 0, inside_end - 16)
    return bytes(out)


def _pad16(b, fill=b"\0"):
    return b + fill * (-len(b) % 16)


def _layout_xml(kind):
    name, bufs = LAYOUTS[kind]
    x = [f'<InputLayout name="{name}">']
    for bname, attrs in bufs:
        x.append(f' <BufferDesc name="{bname}">')
        for aname, sem, fmts in attrs:
            x.append(f'  <AttributeDesc name="{aname}" semantic="{sem}">')
            x += [f'   <ComponentDesc format="{f}"/>' for f in fmts]
            x.append("  </AttributeDesc>")
        x.append(" </BufferDesc>")
    x.append("</InputLayout>\n")
    return "\n".join(x).encode()


def bounds(pos):
    lo = [min(p[k] for p in pos) for k in range(3)]
    hi = [max(p[k] for p in pos) for k in range(3)]
    c = [(lo[k] + hi[k]) / 2 for k in range(3)]
    return lo + hi + c + [math.dist(lo, hi) / 2]


def model(meshes, kind="bat", lods=1):
    """(desc, geo) of a model with these meshes, one after another in shared buffers."""
    strides = STRIDES[kind]
    nb = len(strides)
    per = [vertex_bytes(kind, m) for m in meshes]
    counts = [len(m["positions"]) for m in meshes]
    total_v = sum(counts)
    idx = []
    firsts_i = []
    for m in meshes:
        firsts_i.append(len(idx))
        flat = [k for t in m["triangles"] for k in t]
        idx += flat * lods if lods > 1 else flat
    vbo_rec = b"".join(struct.pack("<IIIi", total_v, k, strides[k], -1) + bytes(0x30) for k in range(nb))
    ebo_rec = struct.pack("<III", 0x80000000, 0, len(idx)) + bytes(0x78 - 12)
    inla = struct.pack("<I", 1) + bytes(0x14) + _layout_xml(kind)
    names = [f"|{m['name']}|{m['name']}Shape" for m in meshes]
    dgrp = struct.pack("<I", len(meshes)) + bytes(12) + bytes(8 * len(meshes)) + b"".join(
        n.encode() + b"\0" for n in names)
    dnfo = struct.pack("<IIII", len(meshes), 0, 0x10, 0) + b"".join(
        struct.pack("<10f", *bounds(m["positions"])) for m in meshes)
    texn_names = [""] + [f"{m['name']}-color" for m in meshes] + ["shared-normal"]
    texn = b"".join(n.encode() + b"\0" for n in texn_names)
    sphere = struct.pack("<4f", 0, 0, 0, 10.0)
    mref = b"".join(struct.pack("<III", 0x1000 + i, 0, 2) + PAD * 4 + struct.pack("<II", 2 * i, 0)
                    for i in range(len(meshes)))
    prms = struct.pack("<IIII", 2 * len(meshes), 0, 0x10, 0)
    for i in range(len(meshes)):
        for h, value in ((TEX_HASH, 1 + i), (0x1234, len(texn_names) - 1)):
            prms += struct.pack("<I", h) + PAD * 4 + struct.pack("<IIIIII", value, 0, value, 0, 0x12345, 0) + bytes(8)
    # mesh records, 0x100 apart from 0x40 in VOIDDRBL's data
    drbl = bytearray(0x40 + 0x100 * len(meshes))
    drbl_rec = b""
    first_v = 0
    for i, m in enumerate(meshes):
        rec = 0x40 + 0x100 * i
        n = counts[i]
        ni = len(m["triangles"]) * 3
        lodo, sbo = 0x30, 0x30 + 8 * lods
        srec0 = sbo + 0x18 * nb + 4
        struct.pack_into("<iIII", drbl, rec, -2, 0, 1, n)
        struct.pack_into("<I", drbl, rec + 0x18, 0x80)
        struct.pack_into("<4H", drbl, rec + 0x28, nb, sbo, lodo, sbo)
        for k in range(lods):
            struct.pack_into("<II", drbl, rec + lodo + 8 * k, ni, firsts_i[i] + ni * k)
        for k in range(nb):
            b = rec + sbo + 0x18 * k
            r = rec + srec0 + 0x1C * k
            struct.pack_into("<IIII", drbl, b, 0, first_v, (r + 8) - (b + 8), 1)
            struct.pack_into("<IIHHIIII", drbl, r, first_v * strides[k], 0x14, lods, strides[k] * 8, 0, 0, n,
                             n.bit_length())
        drbl_rec += struct.pack("<I", i) + PAD * 4 + struct.pack("<II", rec, 0)
        first_v += n
    dgrp_rec = b"".join(struct.pack("<I", 1) + PAD * 4 + struct.pack("<II", i, 0) for i in range(len(meshes)))
    desc = lay([
        (b"VOIDSOFS", 0, bytes(0xD0)),
        (b"CLAS_VBO", nb, vbo_rec),
        (b"CLAS_EBO", 1, _pad16(ebo_rec)),
        (b"STRGINLA", 0, _pad16(inla)),
        (b"STRGDGRP", 0, _pad16(dgrp)),
        (b"VOIDDNFO", 0, _pad16(dnfo)),
        (b"IFF0VERS", 0x31303030, b""),
        (b"STRGTEXN", len(texn_names), _pad16(texn)),
        (b"SPHRNONE", 0, sphere),
        (b"INT0MREF", len(meshes), _pad16(mref)),
        (b"VOIDPRMS", 2 * len(meshes), _pad16(prms)),
        (b"INT0DRBL", len(meshes), drbl_rec),
        (b"INT0DGRP", len(meshes), dgrp_rec),
        (b"VOIDDRBL", 0, bytes(drbl)),
    ], outside=[(b"STRGCMDL", 0xFFFFFFFF, _pad16(b"export command line", PAD) + PAD * 32)])
    vb = [b"".join(p[k] for p in per) for k in range(nb)]
    ib = struct.pack(f"<{len(idx)}H", *idx)
    geo_chunks = [(b"VOID_PAD", 0, PAD * 0xD0), (b"CLAS_VBO", nb, vbo_rec), (b"VOID_VBO", total_v,
                                                                              vb[0] + bytes(16 - len(vb[0]) % 16)),
                  (b"CLAS_EBO", 1, _pad16(ebo_rec)), (b"VOID_EBO", len(idx), _pad16(ib))]
    geo_chunks += [(b"VOID_VBO", total_v, vb[k] + bytes(16 - len(vb[k]) % 16)) for k in range(1, nb)]
    geo_chunks += [(b"IFF0VERS", 0x31303030, b""), (b"VOIDDRBL", 0, bytes(0x40))]
    return desc, lay(geo_chunks)


def box(name="box", size=1.0, at=(0.0, 0.0, 0.0)):
    """A cube of 24 corners (4 a side, own normals and UVs) and 12 triangles."""
    s = size / 2
    pos, nrm, uvs, tris = [], [], [], []
    faces = [((1, 0, 0), (0, 1, 0)), ((-1, 0, 0), (0, 1, 0)), ((0, 1, 0), (0, 0, 1)), ((0, -1, 0), (0, 0, 1)),
             ((0, 0, 1), (1, 0, 0)), ((0, 0, -1), (1, 0, 0))]
    for n, u in faces:
        v = (n[1] * u[2] - n[2] * u[1], n[2] * u[0] - n[0] * u[2], n[0] * u[1] - n[1] * u[0])
        base = len(pos)
        for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            pos.append(tuple(at[k] + s * (n[k] + a * u[k] + b * v[k]) for k in range(3)))
            nrm.append(n)
            uvs.append(((a + 1) / 2, (b + 1) / 2))
        tris += [(base, base + 1, base + 2), (base, base + 2, base + 3)]
    return {"name": name, "positions": pos, "normals": nrm, "uvs": uvs, "triangles": tris}


def bat(name="bat", corners=12, rings=9, z0=-1.4, z1=1.45):
    """A turned bat along z: thin handle, thick barrel; rings x corners vertices."""
    pos, nrm, uvs, tris = [], [], [], []
    for r in range(rings):
        t = r / (rings - 1)
        z = z0 + (z1 - z0) * t
        radius = 0.045 + 0.06 * max(0.0, min(1.0, (t - 0.3) / 0.4))
        for c in range(corners):
            a = 2 * math.pi * c / corners
            pos.append((radius * math.cos(a), radius * math.sin(a), z))
            nrm.append((math.cos(a), math.sin(a), 0.0))
            uvs.append((c / corners, t))
    for r in range(rings - 1):
        for c in range(corners):
            a, b = r * corners + c, r * corners + (c + 1) % corners
            tris += [(a, b, b + corners), (a, b + corners, a + corners)]
    return {"name": name, "positions": pos, "normals": nrm, "uvs": uvs, "triangles": tris}
