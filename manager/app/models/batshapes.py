r"""Bat Shapes: every bat of the game (NSW/OBJECTS/G4GAMEBAT.MOD) reshaped at once.

How the game's bat is made (read from the file, 2026-11-30): ten meshes, one per bat style (bat, bat_Axe, bat_noCup,
bat_college, bat_collegeRing, bat_Torpedo and four grip-tape meshes laid over the handles), all along the z axis in
feet with the bat's middle line on x = y = 0, the knob at the low end (z about -1.41) and the barrel's end at the
high end (z about 1.45 to 1.48); position.w holds a copy of z (the length axis). The main bat is about 0.087 ft
round at the knob, 0.043 at the handle and 0.107 at the barrel.

A preset says how thick the bat is along its length as a factor on the bat's own thickness, k(t) with t = 0 at the
knob and 1 at the end, and how much longer it gets (L, from the hands, a little above the knob). Each vertex keeps its
height along the bat (t from z) and moves out or in from the middle line by k; the thickness setting multiplies
every k. Normals and tangents follow the shape exactly (the inverse transpose of the change, with dk/dz), UVs and
position.w are not touched, so every skin and logo stays where it was on the bat.
"""
import math

GRIP = 0.12                    # where the hands hold the bat (t), kept in place when the bat gets longer


def _smooth(a, b, t):
    if t <= a:
        return 0.0
    if t >= b:
        return 1.0
    x = (t - a) / (b - a)
    return x * x * (3 - 2 * x)


PRESETS = {
    "normal": {"label": "Normal", "about": "The game's own bats; only the thickness setting changes them.",
               "length": 1.0, "k": lambda t, ref: 1.0},
    "big_barrel": {"label": "Big Barrel", "about": "The handle stays; the barrel gets half as thick again.",
                   "length": 1.0, "k": lambda t, ref: 1.0 + 0.5 * _smooth(0.35, 0.68, t)},
    "wiffle": {"label": "Wiffle", "about": "A thin bat about as wide as the handle from the grip to the end.",
               "length": 1.0, "k": None},
    "fungo": {"label": "Fungo", "about": "A coach's bat: a tenth longer, with a thinner barrel.",
              "length": 1.1, "k": lambda t, ref: 1.0 - 0.32 * _smooth(0.3, 0.75, t)},
    "toothpick": {"label": "Toothpick", "about": "Every part of the bat a little over half as thick.",
                  "length": 1.0, "k": lambda t, ref: 0.55},
    "club": {"label": "Club", "about": "A cartoon club: the barrel swells to twice its thickness.",
             "length": 1.0, "k": lambda t, ref: 1.0 + 1.0 * _smooth(0.25, 0.92, t) ** 1.5},
}
THICKNESS = (0.5, 2.0)


class ShapeError(Exception):
    """A plain sentence: why the bats can't take this shape."""


def profile(positions, z0, z1, bins=32) -> list:
    """The bat's thickness (largest distance from the middle line) in `bins` steps from knob to end, smoothed."""
    r = [0.0] * bins
    for x, y, z in positions:
        k = min(bins - 1, max(0, int((z - z0) / (z1 - z0) * bins)))
        r[k] = max(r[k], math.hypot(x, y))
    for k in range(bins):          # an empty step takes its neighbour's
        if r[k] == 0.0:
            r[k] = next((r[j] for j in range(k, -1, -1) if r[j]), next((x for x in r if x), 1.0))
    return [(r[max(0, k - 1)] + 2 * r[k] + r[min(bins - 1, k + 1)]) / 4 for k in range(bins)]


def _wiffle(ref):
    handle = min(ref[len(ref) // 8:len(ref) // 2])
    width = handle * 1.15
    bins = len(ref)

    def k(t, _ref):
        r = ref[min(bins - 1, max(0, int(t * bins)))]
        return 1.0 + (width / r - 1.0) * _smooth(0.04, 0.1, t)
    return k


def shaper(preset: str, thickness: float, z0: float, z1: float, ref: list):
    """(fn_pos, fn_normal, fn_tangent) for Model.move_vertices."""
    if preset not in PRESETS:
        raise ShapeError("That is not one of the bat shapes.")
    if not isinstance(thickness, (int, float)) or not THICKNESS[0] <= thickness <= THICKNESS[1]:
        raise ShapeError(f"Thickness must be from {THICKNESS[0]:g} to {THICKNESS[1]:g} times the game's.")
    p = PRESETS[preset]
    kfun = _wiffle(ref) if p["k"] is None else p["k"]
    length = p["length"]
    span = z1 - z0
    zg = z0 + GRIP * span

    def k_at(z):
        t = (z - z0) / span
        return kfun(max(0.0, min(1.0, t)), ref) * thickness

    def dk(z):
        h = span * 1e-3
        return (k_at(z + h) - k_at(z - h)) / (2 * h)

    def pos(p3):
        x, y, z = p3
        k = k_at(z)
        return (x * k, y * k, zg + (z - zg) * length)

    def normal(p3, n):
        x, y, z = p3
        k, kd = k_at(z), dk(z)
        return (n[0] / k, n[1] / k, -kd * (x * n[0] + y * n[1]) / (k * length) + n[2] / length)

    def tangent(p3, t):
        x, y, z = p3
        k, kd = k_at(z), dk(z)
        return (k * t[0] + kd * x * t[2], k * t[1] + kd * y * t[2], length * t[2])
    return pos, normal, tangent


def reshape(model, preset: str, thickness: float = 1.0) -> int:
    """Gives every mesh of the bat model the shape; the number of meshes changed. The model must be the game's own
    bat (a model whose meshes run along z), as it came: shapes don't stack."""
    if model.why_not_editable():
        raise ShapeError(model.why_not_editable())
    meshes = [m for m in model.meshes if m.why is None]
    if not meshes:
        raise ShapeError("This model has no bat in it.")
    main = next((m for m in meshes if m.name.lower() == "bat"), meshes[0])
    data = model.decode(main.index)
    zs = [p[2] for p in data["positions"]]
    z0, z1 = min(zs), max(zs)
    for m in meshes:
        b = m.bounds
        if b[2] < b[5]:
            z0, z1 = min(z0, b[2]), max(z1, b[5])
    if z1 - z0 < 1e-6:
        raise ShapeError("This model has no bat in it.")
    ref = profile(data["positions"], z0, z1)
    pos, normal, tangent = shaper(preset, thickness, z0, z1, ref)
    if preset == "normal" and thickness == 1.0:
        return 0                        # the game's bat as it is
    for m in meshes:
        model.move_vertices(m.index, pos, normal, tangent)
    return len(meshes)
