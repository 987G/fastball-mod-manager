"""Which corner of a park's baked light each part of its scene uses: FLUX_LIGHTMAPS_BINDINGS.FBN beside the scene.

The file, settled on all 104 parks that have one: 'FluxBinaryFileV1', the names LightmapBindingsHeaderv1 and
LightmapBindingsDatav1 from 0x40, u32 offset of the header at 0x74 (it holds u32 the number of records), u32 offset of
the records at 0x8c, then 0x20 bytes a record: u16 atlas number, 2 bytes, 4 floats (scale across, scale down, offset
across, offset down), 4 bytes, u64 key.

The game (main 7001a1c0d0) looks up a key per part and gives the part textures number 2 * atlas and 2 * atlas + 1 of
FLUX_LIGHTMAPS.TEX (atlas_<n>_a and atlas_<n>_b); a corner's place in them, 0..1 from the top left, is the part's own
light coordinates ("UV_LIGHTMAP") * scale + offset. The key (70019f1510) is MurmurHash64A over the model's name, its
place in the world and, for every part but the first, the part's number. The scene stands at the same place under the
same name in every park, so its first part's key is one number, SCENE; the records that no part of the scene matches
belong to props.
"""
import struct

SCENE = 0x25783E121A0F35C6
_M = 0xC6A4A7935BD1E995
_ALL = (1 << 64) - 1
NAMES = (b"LightmapBindingsHeaderv1\0", b"LightmapBindingsDatav1\0")


class LightError(Exception):
    """The file is not one this module reads."""


def key(part: int) -> int:
    """The key of the scene's part of this number (MurmurHash64A of the number, seeded with the scene's own key)."""
    if part == 0:
        return SCENE
    h = ((SCENE ^ (4 * _M & _ALL) ^ part) * _M) & _ALL
    h = ((h ^ h >> 47) * _M) & _ALL
    return h ^ h >> 47


def read(data: bytes) -> dict:
    """{key: (atlas number, scale across, scale down, offset across, offset down)}."""
    try:
        if data[:16] != b"FluxBinaryFileV1" or not data[0x40:].startswith(b"".join(NAMES)):
            raise LightError("This is not a park's light bindings file.")
        count = struct.unpack_from("<I", data, struct.unpack_from("<I", data, 0x74)[0])[0]
        at = struct.unpack_from("<I", data, 0x8C)[0]
        if at + 32 * count > len(data):
            raise LightError("This light bindings file is cut short.")
        return {k: (atlas, *place) for atlas, *place, k in struct.iter_unpack("<H2x4f4xQ", data[at:at + 32 * count])}
    except struct.error:
        raise LightError("This light bindings file is cut short.") from None


def places(model, bindings: dict) -> dict:
    """{part number: (atlas number, left, top, right, bottom)}, 0..1 of the atlas, for the scene's parts that have
    baked light: the box around the part's light coordinates, kept inside the share of the atlas the part was given
    (one part of the Kingdome has coordinates far outside it)."""
    out = {}
    for m in model.meshes:
        found = bindings.get(key(m.index))
        if found is None or m.why or m.layout is None:
            continue
        uv = next((v for v in (model.uv_set(m.index, n) for n in ("UV_LIGHTMAP", "UV_lightmap")) if v), None)
        if not uv:
            continue
        atlas, su, sv, ou, ov = found
        box = []
        for pick in (min, max):
            for c, scale, offset in ((0, su, ou), (1, sv, ov)):
                box.append(offset + scale * min(1.0, max(0.0, pick(p[c] for p in uv))))
        out[m.index] = (atlas, *box)
    return out
