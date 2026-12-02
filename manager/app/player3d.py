"""ON A PLAYER (TEXTURES > Uniforms): a mannequin made of the game's own player models, wearing a uniform's textures.

The models (all skinned, drawn in their bind pose: a T-pose facing +z, feet at y = -3.1 ft, the neck's top at 2.2):
  the body file MALEBODY24 (only its arms, high socks and undershirt collar are used: it has no torso, head or hands,
  the jersey and pants cover the rest and the game builds the head at run time), the jersey G4JERSEY_LEAN, the pants
  G4PANTS_LONG and the cap CAP (moved by CAP_AT onto the head). The head and the helmet are drawn by the page
  itself (the game has no helmet model that takes a uniform's helmet texture).
Each drawn part has a role: the uniform texture it wears (jersey-color, sleeves-color, pants-color, highsocks-color,
cap-color) or "skin". The jersey's front part also carries two more UV sets for the lettering: UV_decal (its [0,1]
square is the name plate on the back) and UV_playerNumber (on the back u 0..0.125, an eighth of the numbers strip,
two digits wide, and v 2..3 from the number's top to its bottom).

A uniform slot's textures come from its folder (NSW/UNIFORMS/<league>/<team>/<slot>/: UNIFORM.TEX, PANTS.TEX,
CAPHELMET.TEX), and from the team's folder above it when the slot has no pack of that kind. The name and number are
made by the page from a slot's letters-color and numbers-color glyph strips: the uniform's own, or another team's.
"""
import json
import struct
from array import array

from . import gamefiles, stadium3d
from .models import iff, modl

BODY = "NSW/CHARACTERS/MASTERFILES/BODIES/STANDARDMALE/MALEBODY24.MOD"
JERSEY = "NSW/CHARACTERS/MASTERFILES/CLOTH/JERSEY/G4JERSEY_LEAN.MOD"
PANTS = "NSW/CHARACTERS/MASTERFILES/CLOTH/PANTS/G4PANTS_LONG.MOD"
CAP = "NSW/CHARACTERS/MASTERFILES/CAP.MOD"
BODY_PARTS = {"arm_l": "skin", "arm_r": "skin", "sockshi": "highsocks-color", "tshirtcollar": "tshirt-color"}
ROLES = ("jersey-color", "sleeves-color", "pants-color", "highsocks-color", "cap-color", "helmet-color",
         "tshirt-color")
LETTERING = ("letters-color", "numbers-color", "helmetnumbers-color", "helmetletters-color")
CAP_AT = (0.0, 2.62, -0.04)   # the cap file is made round its own middle: moved onto the mannequin's head (feet)
MISSING = "The game's player models can't be found, so the uniform can't be shown on a player."


class PlayerError(Exception):
    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


def _model(settings, rel) -> modl.Model:
    try:
        rel = gamefiles.spelling(settings, rel)
        geo = gamefiles.spelling(settings, rel[:-4] + ".0.MOD")
        a, b = gamefiles.original(settings, rel), gamefiles.original(settings, geo)
        return modl.Model(a.read_bytes(), b.read_bytes())
    except (gamefiles.GameFileError, OSError, modl.ModelError, iff.IffError, struct.error, ValueError):
        raise PlayerError(MISSING) from None


def role_of(model: modl.Model, i: int, body: bool) -> str | None:
    """The uniform texture (or "skin") a part wears, or None when it is not part of the mannequin."""
    name = model.meshes[i].name.strip().lower()
    if body:
        return BODY_PARTS.get(name)
    names = [t.lower() for t in model.mesh_textures(i) if t]
    return next((t for t in ROLES if t in names), None)


def parts(settings) -> list:
    """[(model, mesh index, role, which file)] of the mannequin."""
    out = []
    for rel in (BODY, JERSEY, PANTS, CAP):
        model = _model(settings, rel)
        for m in model.meshes:
            if m.why:
                continue
            role = role_of(model, m.index, rel == BODY)
            if role:
                out.append((model, m.index, role, rel.rsplit("/", 1)[-1][:-4]))
    if not any(r == "jersey-color" for _, _, r, _ in out):
        raise PlayerError(MISSING)
    return out


def geometry(settings) -> bytes:
    """MDL1 (models3d.geometry's layout) of the mannequin; each mesh also has "role", "model" and, on the jersey, the
    byte offsets "uv2" (UV_decal) and "uv3" (UV_playerNumber), -1 when it has none."""
    data = bytearray()
    metas = []
    lo, hi = [float("inf")] * 3, [float("-inf")] * 3

    def put(values, code="f"):
        at = len(data)
        data.extend(array(code, values).tobytes())
        return at

    for k, (model, i, role, which) in enumerate(parts(settings)):
        d = model.decode(i)
        if which == "CAP":
            d["positions"] = [(x + CAP_AT[0], y + CAP_AT[1], z + CAP_AT[2]) for x, y, z in d["positions"]]
        meta = {"index": k, "name": f"{which}/{model.meshes[i].name}", "role": role, "model": which,
                "vertices": len(d["positions"]), "triangles": len(d["triangles"]), "hidden": False}
        meta["pos"] = put([c for p in d["positions"] for c in p])
        for p in d["positions"]:
            for j in range(3):
                lo[j], hi[j] = min(lo[j], p[j]), max(hi[j], p[j])
        meta["nrm"] = put([c for n in d["normals"] for c in n]) if d["normals"] else -1
        meta["uv"] = put([c for t in d["uvs"] for c in t]) if d["uvs"] else -1
        for key, name in (("uv2", "UV_decal"), ("uv3", "UV_playerNumber")):
            uv = model.uv_set(i, name) if role == "jersey-color" else None
            meta[key] = put([c for t in uv for c in t]) if uv else -1
        meta["idx"] = put([c for t in d["triangles"] for c in t], "H")
        data.extend(bytes(-len(data) % 4))
        metas.append(meta)
    head = json.dumps({"meshes": metas, "bounds": lo + hi}).encode()
    head += b" " * (-(len(head) + 8) % 4)
    return b"MDL1" + struct.pack("<I", len(head)) + head + bytes(data)


def _slot(settings, folder) -> str:
    parts_ = str(folder or "").replace("\\", "/").strip("/").split("/")
    if len(parts_) < 5 or parts_[0].upper() != "NSW" or parts_[1].upper() not in ("UNIFORMS", "UNIFORMS25"):
        raise PlayerError("That is not a uniform.")
    return "/".join(parts_)


def _packs_in(settings, folder) -> list:
    up = folder.upper() + "/"
    return sorted(p for p, _ in gamefiles.index(settings)
                  if p.upper().startswith(up) and p.upper().endswith(".TEX") and "/" not in p[len(up):])


def uniform(settings, folder, letters_from=None, mods_in_order=()) -> dict:
    """{"textures": {role: {pack, index, mine} | None}, "lettering": {name: {pack, index, mine} | None}, "slot",
    "letters"}; mine: a switched-on mod (or the Saving-to mod: the JERSEY BUILDER's and REPLACE's pictures) puts its
    own picture in for that texture, which the page then shows."""
    folder = _slot(settings, folder)
    letters = _slot(settings, letters_from) if letters_from else folder
    packs = _packs_in(settings, folder)
    if not packs:
        raise PlayerError("This uniform has no texture packs.")
    team = folder.rsplit("/", 1)[0]

    def look(names, pack_list):
        found = {n: None for n in names}
        for pack in pack_list:
            table = stadium3d._pack_table(settings, pack)
            for n in names:
                if found[n] is None and n in table:
                    found[n] = {"pack": pack, "index": table[n][0]}
        return found

    tex = look(ROLES, packs + _packs_in(settings, team))
    lettering = look(LETTERING, _packs_in(settings, letters))
    every = [w for w in list(tex.values()) + list(lettering.values()) if w]
    mine = stadium3d.mod_pictures(mods_in_order, sorted({w["pack"] for w in every}))
    for found in (tex, lettering):
        for name, w in found.items():
            if w:
                w["mine"] = (w["pack"], name) in mine
    return {"slot": folder, "letters": letters, "textures": tex, "lettering": lettering}
