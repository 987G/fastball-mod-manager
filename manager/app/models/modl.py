r"""A model: NAME.MOD (what the meshes are) and NAME.0.MOD (their vertex and index buffers), read and edited.

Little-endian. Settled on 952 of the game's model files (see iff.py) and checked by drawing them (bats, balls, props,
caps, shoes, gloves, bodies) on the 3D MODELS screen:

NAME.MOD chunks used here (count = the chunk header's u32):
  CLAS_VBO   count records of 0x40: u32 vertex count, u32 buffer number in its layout, u32 stride (low 16 bits) and
             layout number (high 16 bits), u32 -1. The .0.MOD has the same chunk (its own padding).
  CLAS_EBO   count records of 0x78: u32 flags (0x80000000: 16-bit indices; every file has it), u32 0, u32 index
             count. One index buffer per layout, the layout's number.
  STRGINLA   u32 layout count, 0x14 bytes, then one <InputLayout name=...> XML per layout: BufferDesc (one per buffer
             number) > AttributeDesc (name, semantic) > ComponentDesc (format). Formats: kFloat_32, kFloat_16,
             kFP_0_0_8 (a byte, 0..1), kUInt_8 (a byte), and three kFP_1_0_9 + one kFP_0_0_2 packed in one u32
             (10:10:10:2: x, y, z as signed 10 bits / 511, w the top 2 bits). kSInt_Compressed (progressive mesh
             tables) is not read. Every attribute takes its components back to back; the buffer's stride is theirs.
  STRGDGRP   u32 group count, 12 bytes, 8 zero bytes per group, then the group names (NUL-ended), e.g.
             "|bat_Torpedo|bat_TorpedoShape". INT0DGRP: count records of 0x10: u32 mesh count, 4 x 0xAD, u32 first
             mesh, u32 0.
  VOIDDNFO   u32 mesh count, u32 0, u32 0x10, u32 0, then per mesh 10 floats: box min (3), box max (3), sphere
             centre (3; the box's centre), radius (the box's half diagonal).
  SPHRNONE   4 floats: the whole model's sphere (centre, radius).
  STRGTEXN   count texture names, NUL-ended (the first may be empty).
  INT0MREF   count (one per mesh) records of 0x18: u32 hash, u32 0, u32 parameter count, 4 x 0xAD, u32 first
             parameter, u32 0. VOIDPRMS: u32 count, u32 0, u32 0x10, u32 0, then records of 0x28: u32 hash (which
             slot; 0xD5DBE45D is BaseColorTexture, matched with props' .XML files), 4 x 0xAD, u32 value (for type
             0x12345, a texture: the number in STRGTEXN), ..., u32 type at +0x18.
  INT0DRBL   count (one per mesh) records of 0x10: u32 number, 4 x 0xAD, u32 offset of its record in VOIDDRBL's
             data, u32 0.
  VOIDDRBL   the mesh records. Record: +0x0C u32 vertex count; +0x28 u16 stream count, u16 offset of the stream
             blocks, u16 offset of the LOD table, u16 its end (offsets from the record). LOD table: (u32 index count,
             u32 first index) pairs, entry 0 full detail. Stream block (0x18 each, one per buffer of the layout, in
             buffer order): +4 u32 first vertex, +8 u32 offset from that field to the stream's record +8. Stream
             record: u32 first vertex * stride, u32 kind (0x14 for plain vertices), u16 LOD count, u16 stride * 8,
             u32 0, u32 0, u32 vertex count, u32 the vertex count's bit_length() (all 9,353 plain stream records of
             534 models checked). Indices are the mesh's own (0 = its first vertex).
NAME.0.MOD: VOID_PAD, CLAS_VBO, then a VOID_VBO per vertex buffer in CLAS_VBO order (u32 = vertex count) with a
VOID_EBO per layout (u32 = index count) after that layout's first buffer, IFF0VERS, VOIDDRBL.

Positions: the bat (and the props) keep a copy of z in position.w (the bat's length axis); edits that move vertices
leave w as it was, so whatever the game draws from it stays where it was on the bat. A model is "static" when no
layout one of its meshes uses has bone indices or progressive mesh tables and every stream is plain; only static
models are edited (hide, scale, replace, put back).
"""
import math
import re
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from . import iff

TEXTURE_TYPE = 0x12345
BASE_COLOUR = 0xD5DBE45D        # the parameter hash of a material's BaseColorTexture
PLAIN = 0x14
MAX_VERTICES = 0xFFFF            # 16-bit indices
SIZES = {"kFloat_32": 4, "kFloat_16": 2, "kFP_0_0_8": 1, "kUInt_8": 1}
SKINNED = ("BLENDINDICES", "BLENDWEIGHT")
DRAWN = ("POSITION", "NORMAL", "TEXCOORD")
SKINNED_WHY = ("This model is tied to a player's skeleton, so it can be looked at and exported but not changed "
               "yet.")


class ModelError(Exception):
    """A plain sentence: why the model can't be read or changed this way."""


@dataclass
class Attribute:
    name: str
    semantic: str
    kind: str          # f32, f16, unorm8, u8, packed (10:10:10:2), or "" when not readable
    count: int         # components
    offset: int
    size: int


@dataclass
class Buffer:
    name: str
    attributes: list
    stride: int        # from the formats; 0 when a format is not known

    def find(self, semantic):
        return next((a for a in self.attributes if a.semantic == semantic), None)


@dataclass
class Layout:
    name: str
    buffers: list

    @property
    def skinned(self) -> bool:
        return any(a.semantic in SKINNED or a.kind == "" for b in self.buffers for a in b.attributes)


@dataclass
class Vbo:
    count: int
    number: int        # buffer number in its layout
    stride: int
    layout: int


@dataclass
class Stream:
    block: int         # offset of its block in VOIDDRBL's data
    record: int        # offset of its record in VOIDDRBL's data
    first: int
    kind: int
    stride: int
    count: int


@dataclass
class Mesh:
    index: int
    name: str
    record: int        # offset in VOIDDRBL's data
    vertices: int
    layout: int | None
    streams: list
    lods: list         # [(count, first)]
    bounds: list       # 10 floats
    params: list = field(default_factory=list)   # [(hash, type, value)]
    why: str | None = None   # why it can't be read, when it can't


def _cstrings(data: bytes, start: int, count: int) -> list:
    out, pos = [], start
    for _ in range(count):
        if pos >= len(data):          # a count bigger than the chunk: no more names
            break
        end = data.find(b"\0", pos)
        if end < 0:
            end = len(data)
        out.append(data[pos:end].decode("latin-1"))
        pos = end + 1
    return out


def _attribute(name, semantic, formats, offset) -> Attribute:
    if formats and set(formats) <= {"kFP_1_0_9", "kFP_0_0_2"}:
        bits = 10 * formats.count("kFP_1_0_9") + 2 * formats.count("kFP_0_0_2")
        if bits == 32:
            return Attribute(name, semantic, "packed", len(formats), offset, 4)
        return Attribute(name, semantic, "", len(formats), offset, 0)
    if len(set(formats)) != 1 or formats[0] not in SIZES:
        return Attribute(name, semantic, "", len(formats), offset, 0)
    kind = {"kFloat_32": "f32", "kFloat_16": "f16", "kFP_0_0_8": "unorm8", "kUInt_8": "u8"}[formats[0]]
    return Attribute(name, semantic, kind, len(formats), offset, SIZES[formats[0]] * len(formats))


def parse_layouts(text: str) -> list:
    """The <InputLayout> elements of STRGINLA's XML, in order."""
    out = []
    for m in re.finditer(r"<InputLayout\b.*?</InputLayout>", text, re.S):
        try:
            root = ET.fromstring(m.group(0))
        except ET.ParseError:
            raise ModelError("This model's vertex layouts can't be read.") from None
        buffers = []
        for b in root.findall("BufferDesc"):
            attrs, offset, known = [], 0, True
            for a in b.findall("AttributeDesc"):
                formats = [c.get("format", "") for c in a.findall("ComponentDesc")]
                attr = _attribute(a.get("name", ""), a.get("semantic", ""), formats, offset)
                attrs.append(attr)
                if attr.kind == "":
                    known = False
                offset += attr.size
            buffers.append(Buffer(b.get("name", ""), attrs, offset if known else 0))
        out.append(Layout(root.get("name", ""), buffers))
    return out


def _struct_code(a: Attribute) -> str:
    return {"f32": "f", "f16": "e", "unorm8": "B", "u8": "B", "packed": "I"}[a.kind] * (1 if a.kind == "packed"
                                                                                           else a.count)


def unpack10(v: int) -> tuple:
    out = []
    for k in range(3):
        x = (v >> (10 * k)) & 0x3FF
        if x & 0x200:
            x -= 0x400
        out.append(x / 511.0)
    return out[0], out[1], out[2], v >> 30


def pack10(x, y, z, w) -> int:
    v = 0
    for k, c in enumerate((x, y, z)):
        n = int(round(max(-1.0, min(1.0, c)) * 511)) & 0x3FF
        v |= n << (10 * k)
    return v | ((int(w) & 3) << 30)


def _half(x: float) -> float:
    return max(-65504.0, min(65504.0, x))


def _norm(v):
    length = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if length < 1e-12:
        return (0.0, 0.0, 1.0)
    return (v[0] / length, v[1] / length, v[2] / length)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def bounds_of(positions) -> list:
    if not positions:
        return [0.0] * 10
    lo = [min(p[k] for p in positions) for k in range(3)]
    hi = [max(p[k] for p in positions) for k in range(3)]
    c = [(lo[k] + hi[k]) / 2 for k in range(3)]
    r = math.sqrt(sum((hi[k] - lo[k]) ** 2 for k in range(3))) / 2
    return lo + hi + c + [r]


def smooth_normals(positions, triangles):
    acc = [[0.0, 0.0, 0.0] for _ in positions]
    for a, b, c in triangles:
        pa, pb, pc = positions[a], positions[b], positions[c]
        n = _cross((pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]), (pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]))
        for i in (a, b, c):
            acc[i][0] += n[0]
            acc[i][1] += n[1]
            acc[i][2] += n[2]
    return [_norm(n) for n in acc]


def tangents(positions, normals, uvs, triangles):
    """A tangent per vertex from the UVs (along u), made square to the normal; any square direction without UVs."""
    acc = [[0.0, 0.0, 0.0] for _ in positions]
    if uvs:
        for a, b, c in triangles:
            p0, p1, p2 = positions[a], positions[b], positions[c]
            u0, u1, u2 = uvs[a], uvs[b], uvs[c]
            e1 = [p1[k] - p0[k] for k in range(3)]
            e2 = [p2[k] - p0[k] for k in range(3)]
            du1, dv1, du2, dv2 = u1[0] - u0[0], u1[1] - u0[1], u2[0] - u0[0], u2[1] - u0[1]
            det = du1 * dv2 - du2 * dv1
            if abs(det) < 1e-20:
                continue
            f = 1.0 / det
            t = [(e1[k] * dv2 - e2[k] * dv1) * f for k in range(3)]
            for i in (a, b, c):
                for k in range(3):
                    acc[i][k] += t[k]
    out = []
    for n, t in zip(normals, acc):
        d = t[0] * n[0] + t[1] * n[1] + t[2] * n[2]
        t = (t[0] - n[0] * d, t[1] - n[1] * d, t[2] - n[2] * d)
        if t[0] * t[0] + t[1] * t[1] + t[2] * t[2] < 1e-16:
            t = _cross(n, (0.0, 1.0, 0.0) if abs(n[1]) < 0.9 else (1.0, 0.0, 0.0))
        out.append(_norm(t))
    return out


class Model:
    """One model, read from its two files' bytes. Edits change it in memory; to_bytes() gives the new files."""

    def __init__(self, desc: bytes, geo: bytes):
        self.desc = iff.read(desc)
        self.geo = iff.read(geo)
        self.writable = iff.same(desc) and iff.same(geo)
        self._d = {c.tag: i for i, c in enumerate(self.desc)}
        need = [b"CLAS_VBO", b"CLAS_EBO", b"STRGINLA", b"INT0DRBL", b"VOIDDRBL"]
        if any(t not in self._d for t in need):
            raise ModelError("This model is stored in a way the manager can't read yet.")
        self._drbl = bytearray(self._chunk(b"VOIDDRBL").data)
        self._dnfo = bytearray(self._chunk(b"VOIDDNFO").data) if b"VOIDDNFO" in self._d else None
        self._sphere = bytearray(self._chunk(b"SPHRNONE").data) if b"SPHRNONE" in self._d else None
        self._read_buffers()
        self._read_meshes()
        self.changed = False

    # ---- reading ----------------------------------------------------------------------------------------------
    def _chunk(self, tag) -> iff.Chunk:
        return self.desc[self._d[tag]]

    def _read_buffers(self):
        c = self._chunk(b"CLAS_VBO")
        self.vbos = []
        for k in range(c.count):
            count, number, stride, _ = struct.unpack_from("<IIIi", c.data, 0x40 * k)
            self.vbos.append(Vbo(count, number, stride & 0xFFFF, stride >> 16))
        c = self._chunk(b"CLAS_EBO")
        self.ebo_flags = [struct.unpack_from("<I", c.data, 0x78 * k)[0] for k in range(c.count)]
        self.ebo_counts = [struct.unpack_from("<I", c.data, 0x78 * k + 8)[0] for k in range(c.count)]
        inla = self._chunk(b"STRGINLA").data
        self.layouts = parse_layouts(inla.decode("latin-1"))
        self.vbo_chunks = [i for i, c in enumerate(self.geo) if c.tag == b"VOID_VBO"]
        self.ebo_chunks = [i for i, c in enumerate(self.geo) if c.tag == b"VOID_EBO"]
        if len(self.vbo_chunks) != len(self.vbos) or len(self.ebo_chunks) != len(self.ebo_counts):
            raise ModelError("This model's two files don't belong together.")
        self.vdata, self.idata = [], []
        for v, ci in zip(self.vbos, self.vbo_chunks):
            ch = self.geo[ci]
            if ch.count != v.count or len(ch.data) < v.count * v.stride:
                raise ModelError("This model's two files don't belong together.")
            self.vdata.append(bytearray(ch.data[:v.count * v.stride]))
        for k, (n, ci) in enumerate(zip(self.ebo_counts, self.ebo_chunks)):
            ch = self.geo[ci]
            width = 2 if self.ebo_flags[k] & 0x80000000 else 4
            if ch.count != n or len(ch.data) < n * width:
                raise ModelError("This model's two files don't belong together.")
            self.idata.append(bytearray(ch.data[:n * width]))

    def _layout_buffers(self, layout: int) -> list:
        """The vertex buffers of a layout by buffer number: [vbo index]."""
        found = sorted((v.number, k) for k, v in enumerate(self.vbos) if v.layout == layout)
        return [k for _, k in found]

    def _read_meshes(self):
        d = self._chunk(b"INT0DRBL")
        offsets = [struct.unpack_from("<I", d.data, 0x10 * k + 8)[0] for k in range(d.count)]
        names = self._mesh_names(len(offsets))
        params = self._params(len(offsets))
        self.textures = self._texture_names()
        self.meshes = []
        drbl = self._drbl
        for i, rec in enumerate(offsets):
            vertices = struct.unpack_from("<I", drbl, rec + 0xC)[0]
            nst, sbo, lodo, lode = struct.unpack_from("<4H", drbl, rec + 0x28)
            lods = [struct.unpack_from("<II", drbl, rec + lodo + 8 * k) for k in range(max(0, (lode - lodo) // 8))]
            streams = []
            for k in range(nst):
                b = rec + sbo + 0x18 * k
                first, rel = struct.unpack_from("<II", drbl, b + 4)
                r = b + rel
                if 0 <= r and r + 0x18 <= len(drbl):
                    kind = struct.unpack_from("<I", drbl, r + 4)[0]
                    stride8 = struct.unpack_from("<H", drbl, r + 10)[0]
                    count = struct.unpack_from("<I", drbl, r + 0x14)[0]
                else:               # a progressive-mesh stream laid out otherwise: never read here
                    kind, stride8, count = -1, 0, 0
                streams.append(Stream(b, r, first, kind, stride8 // 8, count))
            bounds = (list(struct.unpack_from("<10f", self._dnfo, 0x10 + 0x28 * i))
                      if self._dnfo is not None and len(self._dnfo) >= 0x10 + 0x28 * (i + 1) else [0.0] * 10)
            mesh = Mesh(i, names[i], rec, vertices, None, streams, lods, bounds, params[i])
            mesh.layout, mesh.why = self._which_layout(mesh)
            self.meshes.append(mesh)

    def _which_layout(self, mesh):
        plain = [s for s in mesh.streams if s.kind == PLAIN]
        if not plain or not mesh.lods:
            return None, "This mesh has nothing the manager can draw."
        for li, layout in enumerate(self.layouts):
            bufs = self._layout_buffers(li)
            if len(bufs) < len(mesh.streams):
                continue
            # the streams of the buffers that hold what is drawn (positions, normals, UVs) must fit their buffers;
            # the others (progressive mesh tables of skinned models) are never read here
            drawn = [k for k, b in enumerate(layout.buffers[:len(mesh.streams)])
                     if b.stride and any(a.semantic in DRAWN for a in b.attributes)]
            if drawn and all(mesh.streams[k].kind == PLAIN and self.vbos[bufs[k]].stride == mesh.streams[k].stride
                             and mesh.streams[k].first + mesh.vertices <= self.vbos[bufs[k]].count
                             for k in drawn):
                if li >= len(self.idata):
                    break
                width = self._index_width(li)
                if any(first + count > len(self.idata[li]) // width for count, first in mesh.lods):
                    break
                return li, None
        return None, "This mesh is stored in a way the manager can't read yet."

    def _index_width(self, layout) -> int:
        return 2 if self.ebo_flags[layout] & 0x80000000 else 4

    def _mesh_names(self, count) -> list:
        names = [f"Mesh {i + 1}" for i in range(count)]
        if b"STRGDGRP" not in self._d or b"INT0DGRP" not in self._d:
            return names
        g = self._chunk(b"STRGDGRP").data
        if len(g) < 4:
            return names
        n = min(struct.unpack_from("<I", g, 0)[0], max(0, (len(g) - 0x10) // 8))   # a count the chunk can hold
        groups = _cstrings(g, 0x10 + 8 * n, n)
        r = self._chunk(b"INT0DGRP")
        for k in range(min(r.count, len(groups), len(r.data) // 0x10)):
            many, first = struct.unpack_from("<I", r.data, 0x10 * k)[0], struct.unpack_from("<I", r.data, 0x10 * k + 8)[0]
            parts = [p for p in groups[k].split("|") if p]
            label = parts[-2] if len(parts) >= 2 else (parts[0] if parts else f"Group {k + 1}")
            for j in range(min(many, count)):
                if first + j >= count:
                    break
                names[first + j] = label if many == 1 else f"{label} ({j + 1})"
        return names

    def _texture_names(self) -> list:
        if b"STRGTEXN" not in self._d:
            return []
        c = self._chunk(b"STRGTEXN")
        return _cstrings(c.data, 0, c.count)

    def _params(self, count) -> list:
        out = [[] for _ in range(count)]
        if b"INT0MREF" not in self._d or b"VOIDPRMS" not in self._d:
            return out
        m, p = self._chunk(b"INT0MREF"), self._chunk(b"VOIDPRMS")
        total = p.count
        for i in range(min(count, m.count)):
            n, first = struct.unpack_from("<I", m.data, 0x18 * i + 8)[0], struct.unpack_from("<I", m.data, 0x18 * i + 16)[0]
            for k in range(first, min(first + n, total)):
                at = 0x10 + 0x28 * k
                if at + 0x28 > len(p.data):
                    break
                h, value, kind = (struct.unpack_from("<I", p.data, at)[0], struct.unpack_from("<I", p.data, at + 8)[0],
                                  struct.unpack_from("<I", p.data, at + 0x18)[0])
                out[i].append((h, kind, value))
        return out

    # ---- what a mesh is -------------------------------------------------------------------------------------------
    def mesh_textures(self, i) -> list:
        """The texture names the mesh's material names, in its order, without repeats or the empty name."""
        out = []
        for _, kind, value in self.meshes[i].params:
            if kind == TEXTURE_TYPE and 0 <= value < len(self.textures):
                name = self.textures[value]
                if name and name not in out:
                    out.append(name)
        return out

    def colour_texture(self, i) -> str | None:
        """The mesh's colour texture: its base-colour slot (hash BASE_COLOUR, as the props' .XML files name it), else
        the first name that says colour."""
        for h, kind, value in self.meshes[i].params:
            if h == BASE_COLOUR and kind == TEXTURE_TYPE and 0 <= value < len(self.textures) and self.textures[value]:
                return self.textures[value]
        names = self.mesh_textures(i)
        for n in names:
            low = n.lower()
            if low.endswith(("-color", "_color", "-colour", "_basecolor", "-basecolor", "_diffuse", "-diffuse")):
                return n
        for n in names:
            if "color" in n.lower() or "diffuse" in n.lower():
                return n
        return None

    @property
    def skinned(self) -> bool:
        used = {m.layout for m in self.meshes if m.layout is not None}
        return any(self.layouts[li].skinned for li in used) or any(
            s.kind != PLAIN for m in self.meshes for s in m.streams)

    def why_not_editable(self) -> str | None:
        """None when the model can be changed here, else a plain sentence."""
        if self.skinned:
            return SKINNED_WHY
        if any(m.why for m in self.meshes):
            return "Part of this model is stored in a way the manager can't read yet, so it can't be changed."
        if not self.writable:
            return "This model's files are laid out in an older way the manager can't write yet."
        if not self._meshes_in_order():
            return "This model's meshes share their buffers in a way the manager can't change yet."
        return None

    def _meshes_in_order(self) -> bool:
        """Every layout's meshes take their vertices and indices one after another, without overlap."""
        for li in range(len(self.layouts)):
            ms = [m for m in self.meshes if m.layout == li]
            spans = sorted((m.streams[0].first, m.streams[0].first + m.vertices) for m in ms)
            if any(a[1] > b[0] for a, b in zip(spans, spans[1:])):
                return False
            for m in ms:
                if any(s.first != m.streams[0].first for s in m.streams):
                    return False
            ispans = sorted(self._index_span(m) for m in ms)
            if any(a[1] > b[0] for a, b in zip(ispans, ispans[1:])):
                return False
        return True

    @staticmethod
    def _index_span(m) -> tuple:
        return min(f for _, f in m.lods), max(f + c for c, f in m.lods)

    # ---- vertices -------------------------------------------------------------------------------------------------
    def _attr(self, mesh, semantic, nth=0):
        """(vbo index, attribute) of the nth attribute with this semantic in the mesh's layout, or None."""
        if mesh.layout is None:
            return None
        bufs = self._layout_buffers(mesh.layout)
        seen = 0
        for k, b in enumerate(self.layouts[mesh.layout].buffers):
            if k >= len(bufs) or self.vbos[bufs[k]].stride != b.stride:
                continue
            for a in b.attributes:
                if a.semantic == semantic and a.kind:
                    if seen == nth:
                        return bufs[k], a
                    seen += 1
        return None

    def _values(self, mesh, found, count=None) -> list:
        """The attribute's values for the mesh's vertices (or `count` vertices from its first): tuples (packed: x,
        y, z, w)."""
        vi, a = found
        v = self.vbos[vi]
        start = mesh.streams[0].first * v.stride
        n = mesh.vertices if count is None else count
        data = memoryview(self.vdata[vi])[start:start + n * v.stride]
        fmt = f"<{a.offset}x{_struct_code(a)}{v.stride - a.offset - a.size}x"
        rows = struct.iter_unpack(fmt, data)
        if a.kind == "packed":
            return [unpack10(r[0]) for r in rows]
        if a.kind == "unorm8":
            return [tuple(x / 255.0 for x in r) for r in rows]
        return list(rows)

    def _put_values(self, mesh, found, values):
        vi, a = found
        v = self.vbos[vi]
        buf = self.vdata[vi]
        base = mesh.streams[0].first * v.stride + a.offset
        code = "<" + _struct_code(a)
        for k, val in enumerate(values):
            if a.kind == "packed":
                struct.pack_into(code, buf, base + k * v.stride, pack10(*val))
            elif a.kind == "f16":
                struct.pack_into(code, buf, base + k * v.stride, *(_half(x) for x in val))
            elif a.kind == "unorm8":
                struct.pack_into(code, buf, base + k * v.stride, *(max(0, min(255, int(round(x * 255)))) for x in val))
            elif a.kind == "u8":
                struct.pack_into(code, buf, base + k * v.stride, *(max(0, min(255, int(x))) for x in val))
            else:
                struct.pack_into(code, buf, base + k * v.stride, *val)

    def triangles(self, i, lod=0) -> list:
        m = self.meshes[i]
        count, first = m.lods[lod]
        width = self._index_width(m.layout)
        code = "H" if width == 2 else "I"
        idx = struct.unpack_from(f"<{count}{code}", self.idata[m.layout], first * width)
        return [idx[k:k + 3] for k in range(0, count - count % 3, 3)]

    def hidden(self, i) -> bool:
        m = self.meshes[i]
        if m.layout is None:
            return False
        tris = self.triangles(i)
        return bool(tris) and all(a == b == c for a, b, c in tris)

    def decode(self, i) -> dict:
        """The mesh as plain lists: positions [(x, y, z)], normals, uvs [(u, v)] (None when it has none), triangles
        [(a, b, c)] of full detail."""
        m = self.meshes[i]
        if m.why:
            raise ModelError(m.why)
        pos = self._attr(m, "POSITION")
        if pos is None:
            raise ModelError("This mesh has no positions the manager can read.")
        tris = self.triangles(i)
        # a few stadium scenes let a mesh use corners past its own count (shared with the next one)
        top = max((max(t) for t in tris), default=-1) + 1
        room = min(self.vbos[vi].count - m.streams[0].first for vi in self._layout_buffers(m.layout)
                   if vi == pos[0])
        count = max(m.vertices, min(top, room))
        if top > count:
            tris = [t for t in tris if max(t) < count]
        positions = [tuple(p[:3]) for p in self._values(m, pos, count)]
        nrm = self._attr(m, "NORMAL")
        normals = [tuple(n[:3]) for n in self._values(m, nrm, count)] if nrm else None
        uv = self._attr(m, "TEXCOORD")
        uvs = [tuple(t[:2]) for t in self._values(m, uv, count)] if uv else None
        return {"positions": positions, "normals": normals, "uvs": uvs, "triangles": tris}

    def uv_set(self, i, name) -> list | None:
        """The mesh's UV set of this attribute name (e.g. "UV_decal", "UV_playerNumber") as [(u, v)], or None."""
        m = self.meshes[i]
        if m.why or m.layout is None:
            return None
        bufs = self._layout_buffers(m.layout)
        for k, b in enumerate(self.layouts[m.layout].buffers):
            if k >= len(bufs) or self.vbos[bufs[k]].stride != b.stride:
                continue
            for a in b.attributes:
                if a.name == name and a.kind and a.count >= 2:
                    count = len(self.decode(i)["positions"])
                    return [tuple(t[:2]) for t in self._values(m, (bufs[k], a), count)]
        return None

    # ---- edits (static models) ------------------------------------------------------------------------------------
    def _editable(self, i):
        why = self.why_not_editable()
        if why:
            raise ModelError(why)
        if not 0 <= i < len(self.meshes):
            raise ModelError("This model has no such mesh.")
        return self.meshes[i]

    def _set_bounds(self, i, positions):
        b = bounds_of(positions)
        self.meshes[i].bounds = b
        if self._dnfo is not None and len(self._dnfo) >= 0x10 + 0x28 * (i + 1):
            struct.pack_into("<10f", self._dnfo, 0x10 + 0x28 * i, *b)
        self._grow_sphere(b)

    def _grow_sphere(self, b):
        """The model's sphere keeps its centre and grows to take in the mesh's box."""
        if self._sphere is None or len(self._sphere) < 16:
            return
        cx, cy, cz, r = struct.unpack_from("<4f", self._sphere, 0)
        far = max(math.sqrt((x - cx) ** 2 + (y - cy) ** 2 + (z - cz) ** 2)
                  for x in (b[0], b[3]) for y in (b[1], b[4]) for z in (b[2], b[5]))
        if far > r:
            struct.pack_into("<4f", self._sphere, 0, cx, cy, cz, far)

    def hide(self, i):
        """Every triangle of the mesh made into a point, at every level of detail: the game draws nothing."""
        m = self._editable(i)
        width = self._index_width(m.layout)
        lo, hi = self._index_span(m)
        self.idata[m.layout][lo * width:hi * width] = bytes((hi - lo) * width)
        self.changed = True

    def move_vertices(self, i, fn_pos, fn_normal, fn_tangent):
        """Each vertex position p becomes fn_pos(p); a normal n becomes fn_normal(p, n), a tangent t
        fn_tangent(p, t) (both made unit long again). position.w, UVs and everything else stay as they are."""
        m = self._editable(i)
        pos = self._attr(m, "POSITION")
        old = self._values(m, pos)
        new = [tuple(fn_pos(p[:3])) + tuple(p[3:]) for p in old]
        for semantic, fn in (("NORMAL", fn_normal), ("TANGENT", fn_tangent)):
            found = self._attr(m, semantic)
            if found:
                vals = self._values(m, found)
                self._put_values(m, found, [_norm(fn(p[:3], v[:3])) + tuple(v[3:]) for p, v in zip(old, vals)])
        self._put_values(m, pos, new)
        self._set_bounds(i, [p[:3] for p in new])
        self.changed = True

    def scale(self, i, sx, sy, sz):
        """The mesh made sx, sy, sz times as big along x, y, z, around the middle of its box."""
        for s in (sx, sy, sz):
            if not isinstance(s, (int, float)) or not 0.01 <= s <= 100:
                raise ModelError("Each scale must be a number from 0.01 to 100 (use HIDE MESH to take a mesh away).")
        m = self._editable(i)
        b = m.bounds if any(m.bounds[:6]) else bounds_of(self.decode(i)["positions"])
        c = [(b[k] + b[k + 3]) / 2 for k in range(3)]
        self.move_vertices(i, lambda p: (c[0] + (p[0] - c[0]) * sx, c[1] + (p[1] - c[1]) * sy,
                                         c[2] + (p[2] - c[2]) * sz),
                           lambda p, n: (n[0] / sx, n[1] / sy, n[2] / sz),
                           lambda p, t: (t[0] * sx, t[1] * sy, t[2] * sz))

    def _shift_after(self, mesh, dv, di):
        """Moves every later mesh of the same layout by dv vertices and di indices."""
        v_from = mesh.streams[0].first
        i_from = self._index_span(mesh)[0]
        bufs = self._layout_buffers(mesh.layout)
        for o in self.meshes:
            if o is mesh or o.layout != mesh.layout:
                continue
            if dv and o.streams[0].first > v_from:
                for k, s in enumerate(o.streams):
                    s.first += dv
                    struct.pack_into("<I", self._drbl, s.block + 4, s.first)
                    struct.pack_into("<I", self._drbl, s.record, s.first * self.vbos[bufs[k]].stride)
            if di and self._index_span(o)[0] > i_from:
                rec = o.record
                lodo = struct.unpack_from("<H", self._drbl, rec + 0x2C)[0]
                o.lods = [(c, f + di) for c, f in o.lods]
                for k, (c, f) in enumerate(o.lods):
                    struct.pack_into("<II", self._drbl, rec + lodo + 8 * k, c, f)

    def _set_mesh(self, i, streams: list, vertices: int, indices: bytes, lods_rel: list, positions):
        """Puts new vertex bytes (one per buffer of the layout, in buffer order) and index bytes (the mesh's own
        numbering) in mesh i's place; lods_rel: [(count, first)] from the mesh's first index."""
        m = self._editable(i)
        bufs = self._layout_buffers(m.layout)
        width = self._index_width(m.layout)
        if vertices > MAX_VERTICES:
            raise ModelError(f"A mesh can have at most {MAX_VERTICES:,} corners; this one has {vertices:,}.")
        first_v = m.streams[0].first
        for k, data in enumerate(streams):
            vi = bufs[k]
            stride = self.vbos[vi].stride
            if len(data) != vertices * stride:
                raise ModelError("The new mesh's vertex data has the wrong size.")
            buf = self.vdata[vi]
            buf[first_v * stride:(first_v + m.vertices) * stride] = data
            self.vbos[vi].count += vertices - m.vertices
        lo, hi = self._index_span(m)
        self.idata[m.layout][lo * width:hi * width] = indices
        self.ebo_counts[m.layout] += len(indices) // width - (hi - lo)
        dv, di = vertices - m.vertices, len(indices) // width - (hi - lo)
        self._shift_after(m, dv, di)
        # the mesh's own record
        struct.pack_into("<I", self._drbl, m.record + 0xC, vertices)
        for s in m.streams:
            struct.pack_into("<II", self._drbl, s.record + 0x14, vertices, vertices.bit_length())
            s.count = vertices
        lodo = struct.unpack_from("<H", self._drbl, m.record + 0x2C)[0]
        m.lods = [(c, lo + f) for c, f in lods_rel]
        for k, (c, f) in enumerate(m.lods):
            struct.pack_into("<II", self._drbl, m.record + lodo + 8 * k, c, f)
        m.vertices = vertices
        self._set_bounds(i, positions)
        self.changed = True

    def _encode(self, mesh, positions, normals, uvs, triangles) -> list:
        """The vertex bytes of each buffer of the mesh's layout for a new mesh. Attributes the new mesh has no
        values for take the old mesh's (its average colour, its average lightmap place, its usual w)."""
        old = {}
        def old_values(semantic, nth=0):
            key = (semantic, nth)
            if key not in old:
                found = self._attr(mesh, semantic, nth)
                old[key] = self._values(mesh, found) if found else []
            return old[key]

        def common(values, k):
            if not values:
                return 0
            counts: dict = {}
            for v in values:
                counts[v[k]] = counts.get(v[k], 0) + 1
            return max(counts, key=counts.get)

        def mean(values):
            if not values:
                return None
            n = len(values)
            return tuple(sum(v[k] for v in values) / n for k in range(len(values[0])))

        tans = tangents(positions, normals, uvs, triangles)
        out = []
        bufs = self._layout_buffers(mesh.layout)
        for k, b in enumerate(self.layouts[mesh.layout].buffers[:len(bufs)]):
            stride = self.vbos[bufs[k]].stride
            if b.stride != stride:
                raise ModelError("This model has a buffer the manager can't write yet.")
            buf = bytearray(len(positions) * stride)
            seen: dict = {}
            for a in b.attributes:
                nth = seen.get(a.semantic, 0)
                seen[a.semantic] = nth + 1
                prev = old_values(a.semantic, nth)
                if a.semantic == "POSITION":
                    w_is_z = bool(prev) and len(prev[0]) > 3 and all(abs(p[3] - p[2]) < 1e-6 for p in prev)
                    w = 1.0 if not prev or len(prev[0]) < 4 else prev[0][3]
                    vals = [tuple(p) + ((p[2] if w_is_z else w),) for p in positions]
                elif a.semantic == "NORMAL":
                    w = common(prev, 3) if prev and len(prev[0]) > 3 else 0
                    vals = [tuple(n) + (w,) for n in normals]
                elif a.semantic == "TANGENT":
                    w = common(prev, 3) if prev and len(prev[0]) > 3 else 0
                    vals = [tuple(t) + (w,) for t in tans]
                elif a.semantic == "TEXCOORD" and nth == 0:
                    vals = [tuple(t[:2]) for t in (uvs or [(0.0, 0.0)] * len(positions))]
                else:
                    keep = mean(prev) if "LIGHT" in a.name.upper() or a.semantic != "TEXCOORD" else None
                    if keep is not None:
                        vals = [keep] * len(positions)
                    else:   # a second set of UVs (logos): the first set's
                        vals = [tuple(t[:2]) for t in (uvs or [(0.0, 0.0)] * len(positions))]
                vals = [tuple(v)[:a.count] if a.kind != "packed" else tuple(v)[:4] for v in vals]
                if a.kind != "packed":
                    vals = [v + (0.0,) * (a.count - len(v)) for v in vals]
                self._pack_into(buf, stride, a, vals)
            out.append(bytes(buf))
        return out

    @staticmethod
    def _pack_into(buf, stride, a, values):
        code = "<" + _struct_code(a)
        for k, val in enumerate(values):
            at = k * stride + a.offset
            if a.kind == "packed":
                struct.pack_into(code, buf, at, pack10(*val))
            elif a.kind == "f16":
                struct.pack_into(code, buf, at, *(_half(x) for x in val))
            elif a.kind == "unorm8":
                struct.pack_into(code, buf, at, *(max(0, min(255, int(round(x * 255)))) for x in val))
            elif a.kind == "u8":
                struct.pack_into(code, buf, at, *(max(0, min(255, int(x))) for x in val))
            else:
                struct.pack_into(code, buf, at, *val)

    def replace(self, i, positions, normals, uvs, triangles, fit=False):
        """Mesh i becomes this mesh (corners, their normals or None, their UVs or None, triangles); every level of
        detail shows it. fit: made as big as the old mesh (same proportions, the longest side that fits) and put
        where it was."""
        m = self._editable(i)
        if not positions or not triangles:
            raise ModelError("The new mesh has no triangles.")
        if len(positions) > MAX_VERTICES:
            raise ModelError(f"A mesh can have at most {MAX_VERTICES:,} corners; this one has {len(positions):,}.")
        if any(not 0 <= x < len(positions) for t in triangles for x in t):
            raise ModelError("The new mesh's triangles point at corners it doesn't have.")
        positions = [tuple(float(x) for x in p[:3]) for p in positions]
        if fit:
            old = m.bounds if any(m.bounds[:6]) else bounds_of(self.decode(i)["positions"])
            new = bounds_of(positions)
            ratios = [(old[k + 3] - old[k]) / (new[k + 3] - new[k]) for k in range(3) if new[k + 3] - new[k] > 1e-9]
            s = min(ratios) if ratios else 1.0
            oc = [(old[k] + old[k + 3]) / 2 for k in range(3)]
            nc = [(new[k] + new[k + 3]) / 2 for k in range(3)]
            positions = [tuple(oc[k] + (p[k] - nc[k]) * s for k in range(3)) for p in positions]
        if normals is None or len(normals) != len(positions):
            normals = smooth_normals(positions, triangles)
        else:
            normals = [_norm(n) for n in normals]
        if uvs is not None and len(uvs) != len(positions):
            uvs = None
        streams = self._encode(m, positions, normals, uvs, triangles)
        width = self._index_width(m.layout)
        flat = [x for t in triangles for x in t]
        indices = struct.pack(f"<{len(flat)}{'H' if width == 2 else 'I'}", *flat)
        self._set_mesh(i, streams, len(positions), indices, [(len(flat), 0)] * len(m.lods), positions)

    def put_back(self, i, original: "Model"):
        """Mesh i as it is in `original` (the same model before any edit)."""
        self._editable(i)
        o = original.meshes[i]
        if o.layout != self.meshes[i].layout or len(original.meshes) != len(self.meshes):
            raise ModelError("The original of this model has other meshes.")
        bufs = original._layout_buffers(o.layout)
        streams = []
        for k in range(len(bufs)):
            st = original.vbos[bufs[k]].stride
            streams.append(bytes(original.vdata[bufs[k]][o.streams[0].first * st:(o.streams[0].first + o.vertices) * st]))
        width = original._index_width(o.layout)
        lo, hi = original._index_span(o)
        indices = bytes(original.idata[o.layout][lo * width:hi * width])
        lods = [(c, f - lo) for c, f in o.lods]
        self._set_mesh(i, streams, o.vertices, indices, lods, [])
        self.meshes[i].bounds = list(o.bounds)
        if self._dnfo is not None and len(self._dnfo) >= 0x10 + 0x28 * (i + 1):
            struct.pack_into("<10f", self._dnfo, 0x10 + 0x28 * i, *o.bounds)
        # the model's sphere: the original's, grown again for whatever other meshes still change
        if self._sphere is not None and original._sphere is not None:
            self._sphere[:] = original._sphere
            for m, om in zip(self.meshes, original.meshes):
                if m.bounds != om.bounds:
                    self._grow_sphere(m.bounds)

    # ---- writing --------------------------------------------------------------------------------------------------
    def to_bytes(self) -> tuple:
        """(NAME.MOD bytes, NAME.0.MOD bytes) with every edit in them."""
        if not self.writable:
            raise ModelError("This model's files are laid out in an older way the manager can't write yet.")
        vbo_head = bytearray(self._chunk(b"CLAS_VBO").data)
        for k, v in enumerate(self.vbos):
            struct.pack_into("<I", vbo_head, 0x40 * k, v.count)
        ebo_head = bytearray(self._chunk(b"CLAS_EBO").data)
        for k, n in enumerate(self.ebo_counts):
            struct.pack_into("<I", ebo_head, 0x78 * k + 8, n)
        desc_new = {self._d[b"CLAS_VBO"]: bytes(vbo_head[:0x40 * len(self.vbos)]),
                    self._d[b"CLAS_EBO"]: bytes(ebo_head[:0x78 * len(self.ebo_counts)])}
        desc_chunks = [iff.Chunk(c.tag, c.count, c.data, c.inside) for c in self.desc]
        for tag, data in ((b"VOIDDRBL", self._drbl), (b"VOIDDNFO", self._dnfo), (b"SPHRNONE", self._sphere)):
            if data is not None:
                ci = self._d[tag]
                desc_chunks[ci] = iff.Chunk(tag, desc_chunks[ci].count, bytes(data), desc_chunks[ci].inside)
        desc = iff.write(desc_chunks, desc_new)
        geo_chunks = [iff.Chunk(c.tag, c.count, c.data, c.inside) for c in self.geo]
        contents = {}
        for k, ci in enumerate(self.vbo_chunks):
            geo_chunks[ci].count = self.vbos[k].count
            contents[ci] = bytes(self.vdata[k])
        for k, ci in enumerate(self.ebo_chunks):
            geo_chunks[ci].count = self.ebo_counts[k]
            contents[ci] = bytes(self.idata[k])
        for ci, c in enumerate(geo_chunks):
            if c.tag == b"CLAS_VBO":
                contents[ci] = desc_new[self._d[b"CLAS_VBO"]]
            elif c.tag == b"CLAS_EBO":
                contents[ci] = desc_new[self._d[b"CLAS_EBO"]]
        return desc, iff.write(geo_chunks, contents)
