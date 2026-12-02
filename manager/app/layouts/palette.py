"""Colours of a layout, palettes and board matching (MTSM's public docs: SCOREBUG_DESIGN.md "Stadium boards" and
"A package"; DISCOVERIES.md "Stadium boards are layouts").

A board's colours are painted in, not asked of the game, so a board is recoloured with MTSM's documented `colours`
recipe rules ({"from", "to"}, recipe.py / edits.py): one entry per screen of a board file, which also works in MTSM.

  colours()   the colours a layout's screens paint their images and text in, most used first (alpha 0 left out)
  palette()   a scorebug's palette from its colours: its dark (behind everything), its light (the words) and its
              accents (the rest, most used first)
  match()     colour rules repainting a board in a palette: the board's dark colours to the palette's dark, its light
              ones to the light, the rest to the accents in order of use; colours near the park's own club colours
              left alone when asked ("keep the park's colour")

Written from MTSM's public docs only; no third-party code.
"""
from __future__ import annotations

from .assh import Asset, Layout

IMAGES = (0x18, 0x01, 0x04)
TEXT = 0x22
DARK, LIGHT = 80, 185          # luma below / above: the dark and light of a palette or board
NEAR = 60                      # colour distance counted as "the park's colour"
TOP = 8
MAX_ASSETS = 4096

# The ballpark folders under NSW/STADIUMS of the 30 clubs, and the club each one is home to (the club's
# abbreviation as the logo packs spell it). Our own table, not game data.
PARKS = {"ARZ": "az", "ATL": "atl", "BAL": "bal", "BOS": "bos", "CHC": "chc", "CHW": "cws", "CIN": "cin",
         "CLE": "cle", "COL": "col", "DET": "det", "FLA": "mia", "HOU": "hou", "KC": "kc", "LAA": "laa", "LAD": "lad",
         "MIL": "mil", "MIN": "min", "NYM": "nym", "NYY": "nyy", "SAC": "ath", "PHI": "phi", "PIT": "pit",
         "SD": "sd", "SEA": "sea", "SF": "sf", "STL": "stl", "TB": "tb", "TEX": "tex", "TOR": "tor", "WAS": "was"}


def hexc(rgb) -> str:
    return "#" + "".join(f"{int(v):02x}" for v in rgb[:3])


def rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def luma(c) -> float:
    r, g, b = rgb(c) if isinstance(c, str) else c
    return 0.299 * r + 0.587 * g + 0.114 * b


def distance(a, b) -> float:
    a, b = (rgb(a) if isinstance(a, str) else a), (rgb(b) if isinstance(b, str) else b)
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


def screens(lay: Layout) -> list[Asset]:
    """The layout's screens: named assets no other asset shows as a copy (a board's jumbotron, lineup boards...)
    that a recipe can name: their name finds them again and they have a frame to restyle (recipe.Build._move)."""
    shown = set()
    for a in lay.assets[:MAX_ASSETS]:
        for n in lay.nodes(a):
            if n.kind == 0x1E:
                shown.add(lay.detail(a, n)["asset"])
    return [a for a in lay.assets if a.seen and a.hash not in shown and lay.find(a.seen) is a
            and lay.frame(a) is not None]


def reach(lay: Layout, asset: Asset) -> list[Asset]:
    """The asset and every asset it shows, followed down (once each)."""
    out, todo, seen = [], [asset], set()
    while todo and len(out) < MAX_ASSETS:
        a = todo.pop()
        if a.hash in seen:
            continue
        seen.add(a.hash)
        out.append(a)
        for n in lay.nodes(a):
            if n.kind == 0x1E:
                other = lay.by_hash.get(lay.detail(a, n)["asset"])
                if other is not None:
                    todo.append(other)
    return out


def counts(lay: Layout, assets: list[Asset]) -> dict[str, int]:
    """{"#rrggbb": pieces} over the images and text of the assets and what they show."""
    out: dict[str, int] = {}
    seen: set[int] = set()
    for top in assets:
        for a in reach(lay, top):
            if a.hash in seen:
                continue
            seen.add(a.hash)
            for n in lay.nodes(a):
                if n.kind in IMAGES or n.kind == TEXT:
                    c = lay.data[n.off:n.off + 4]
                    if c[3] == 0:
                        continue
                    k = hexc(c)
                    out[k] = out.get(k, 0) + 1
    return out


def top(found: dict[str, int], n: int = TOP) -> list[dict]:
    return [{"colour": c, "count": k} for c, k in sorted(found.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]


def palette(found: dict[str, int]) -> dict:
    """{"dark", "light", "accents": [...]} of a scorebug from its colours and how much each is used."""
    ranked = sorted(found.items(), key=lambda kv: (-kv[1], kv[0]))
    darks = [c for c, _k in ranked if luma(c) < DARK]
    lights = [c for c, _k in ranked if luma(c) > LIGHT]
    dark = darks[0] if darks else min(found, key=luma, default="#101010")
    light = lights[0] if lights else max(found, key=luma, default="#f0f0f0")
    accents = [c for c, _k in ranked if c not in (dark, light)]
    return {"dark": dark, "light": light, "accents": accents or [light]}


def match(board: dict[str, int], pal: dict, keep: list[str] = ()) -> list[dict]:
    """Colour rules ({"from", "to"}) repainting a board's colours in a palette; colours near `keep` left alone."""
    rules = []
    accents = list(pal.get("accents") or [pal["light"]])
    i = 0
    for c, _k in sorted(board.items(), key=lambda kv: (-kv[1], kv[0])):
        if any(distance(c, k) <= NEAR for k in keep):
            continue
        y = luma(c)
        if y < DARK:
            to = pal["dark"]
        elif y > LIGHT:
            to = pal["light"]
        else:
            to = accents[i % len(accents)]
            i += 1
        if to.lower() != c.lower():
            rules.append({"from": c, "to": to.lower()})
    return rules


def recolour_rules(lay: Layout, rel: str, rules: list[dict], font: int | None = None) -> list[dict]:
    """MTSM colours entries carrying `rules` (and a font for every text box) out on every screen of a layout."""
    out, named = [], set()
    for a in screens(lay):
        if a.seen.lower() in named:     # a recipe names a screen by its name: two of one name are one target
            continue
        named.add(a.seen.lower())
        e: dict = {"file": rel, "asset": a.seen}
        here = counts(lay, [a])
        mine = [dict(r) for r in rules if r["from"].lower() in here]   # only colours this screen paints
        if mine:
            e["colours"] = mine
        if font is not None:
            e["text"] = {"font": font}
        if len(e) > 2:
            out.append(e)
    return out
