"""Piece edits on a screen layout: MTSM's recipe rules (`pieces`, `colours`, `text`) and the SCOREBOARDS sandbox's
edits of single pieces.

Recipe rules (MTSM's docs, "Scorebug layout"). `pieces` run over the entry's own asset only; `colours` and `text`
over the asset and every asset it shows (instances, followed down; MTSM: "it reaches the overlays the scorebug shows
too"). Inside one entry: pieces, then text, then colours (recipe.Build). Opacity and hiding also rescale the piece's
alpha animation keys (assh.Layout.fade). Each apply_* returns how many pieces it changed: recipe.Build skips the rest
of an entry whose pieces or colours list changed none, as MTSM does, and says so.

  pieces   [{"texture": name, "color": "#rrggbb", "opacity": 0-100, "size": factor, "dx", "dy", "use": name}]
           every image or sprite drawing that texture ("" = images with no texture): R G B set (alpha kept), alpha
           set to opacity % of full, width and height times size (their animation keys too), moved by dx/dy with
           their keys, or drawn with another texture of the pack ("use").
  colours  [{"from": "#rrggbb", "to": "#rrggbb", "opacity": 0-100, "kind": "image"|"text", "texture": name,
             "solid": true}]
           every image or text box whose R G B is "from" (never groups, copies or switches; narrowed by kind and
           texture): R G B set to "to", alpha to opacity. A piece takes only the first rule that matches it, so
           [A -> B, B -> A] swaps two colours. "solid" leaves out pieces whose alpha is below 0xF0.
  text     {"size": "xN" | px, "font": 0-63, "color": "#rrggbb", "only_font": 0-63, "align": "left"|"centre"|
           "center"|"right", "outline": "#rrggbb"}, or a list of such specs carried out in order
           every text box (only those using font only_font): size times N or set, font, letter colour, alignment
           (bits 18-19 of +0x70), outline R G B (+0x40; its alpha kept).

Single-piece edits (the sandbox; saved inside a style, since recipes have no way to name one node):
  {"asset": hash hex, "node": body offset, "color", "opacity", "hide", "dx", "dy", "size", "use", "font",
   "text_size", "align": "left"|"centre"|"right", "outline": "#rrggbb[aa]"}

Rules that match nothing change nothing. Written from MTSM's public docs only; no third-party code.
"""
from __future__ import annotations

import math
import re

from .assh import Asset, Layout, Node, name_hash

IMAGES = (0x18, 0x01, 0x19)
COLOUR_IMAGES = (0x18, 0x01, 0x04)     # what a colours rule counts as an image
TEXT = 0x22
_HEX6 = re.compile(r"#[0-9a-fA-F]{6}")
_HEX68 = re.compile(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?")
MAX_RULES = 256
MAX_REACH = 64
ALIGN = {"left": 0, "centre": 1, "center": 1, "right": 2}
PIECE_KEYS = {"texture", "color", "opacity", "size", "dx", "dy", "use"}
COLOUR_KEYS = {"from", "to", "opacity", "kind", "texture", "solid"}
TEXT_KEYS = {"size", "font", "color", "only_font", "align", "outline"}
SOLID = 0xF0
NODE_KEYS = {"asset", "node", "color", "opacity", "hide", "dx", "dy", "size", "use", "font", "text_size", "align",
             "outline"}


class EditError(ValueError):
    """An edit that doesn't fit the layout: a plain sentence."""


# ---- checks (recipe.kind uses them; JSON only) ------------------------------------------------------------------

def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _opacity(v) -> bool:
    return _num(v) and 0 <= v <= 100


def _place(v) -> bool:
    return _num(v) and abs(v) <= 10000


def _factor(v) -> bool:
    return _num(v) and 0 < v <= 8


def _name(v) -> bool:
    return isinstance(v, str) and len(v) <= 128


def _font(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 63


def pieces_ok(rules) -> bool:
    if not isinstance(rules, list) or not 0 < len(rules) <= MAX_RULES:
        return False
    for r in rules:
        if not isinstance(r, dict) or not set(r) <= PIECE_KEYS or not _name(r.get("texture")):
            return False
        if len(r) < 2:
            return False
        if "color" in r and not (isinstance(r["color"], str) and _HEX6.fullmatch(r["color"])):
            return False
        if "opacity" in r and not _opacity(r["opacity"]):
            return False
        if "size" in r and not _factor(r["size"]):
            return False
        if any(k in r and not _place(r[k]) for k in ("dx", "dy")):
            return False
        if "use" in r and not (_name(r["use"]) and r["use"]):
            return False
    return True


def colours_ok(rules) -> bool:
    if not isinstance(rules, list) or not 0 < len(rules) <= MAX_RULES:
        return False
    for r in rules:
        if not isinstance(r, dict) or not set(r) <= COLOUR_KEYS:
            return False
        if not (isinstance(r.get("from"), str) and _HEX6.fullmatch(r["from"])):
            return False
        if "to" not in r and "opacity" not in r:
            return False
        if "to" in r and not (isinstance(r["to"], str) and _HEX6.fullmatch(r["to"])):
            return False
        if "opacity" in r and not _opacity(r["opacity"]):
            return False
        if "kind" in r and r["kind"] not in ("image", "text"):
            return False
        if "texture" in r and not _name(r["texture"]):
            return False
        if "solid" in r and not isinstance(r["solid"], bool):
            return False
    return True


def _size_ok(v) -> bool:
    if isinstance(v, str):
        m = re.fullmatch(r"x(\d+(\.\d+)?)", v)
        return bool(m) and 0 < float(m.group(1)) <= 8
    return _num(v) and 1 <= v <= 400


def text_ok(spec) -> bool:
    """One text spec, or a non-empty list of them."""
    if isinstance(spec, list):
        return 0 < len(spec) <= MAX_RULES and all(isinstance(x, dict) and text_ok(x) for x in spec)
    if not isinstance(spec, dict) or not spec or not set(spec) <= TEXT_KEYS:
        return False
    if "size" in spec and not _size_ok(spec["size"]):
        return False
    if any(k in spec and not _font(spec[k]) for k in ("font", "only_font")):
        return False
    if any(k in spec and not (isinstance(spec[k], str) and _HEX6.fullmatch(spec[k])) for k in ("color", "outline")):
        return False
    if "align" in spec and spec["align"] not in ALIGN:
        return False
    return set(spec) != {"only_font"}


# ---- carrying out -----------------------------------------------------------------------------------------------

def _rgb(text: str) -> tuple[int, int, int]:
    v = text.lstrip("#")
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)


def _rgba(text: str) -> tuple[int, int, int, int]:
    v = text.lstrip("#")
    return (*_rgb(text), int(v[6:8], 16) if len(v) == 8 else 255)


def _alpha(opacity) -> int:
    return round(255 * opacity / 100)


def reach(lay: Layout, asset: Asset) -> list[Asset]:
    """The asset and every asset it shows through instances, followed down, each once (at most MAX_REACH)."""
    out, todo, seen = [], [asset], {asset.hash}
    while todo and len(out) < MAX_REACH:
        a = todo.pop(0)
        out.append(a)
        for n in lay.nodes(a):
            if n.kind == 0x1E:
                h = lay.detail(a, n).get("asset")
                other = lay.by_hash.get(h)
                if other is not None and h not in seen:
                    seen.add(h)
                    todo.append(other)
    return out


def _texture_of(lay: Layout, a: Asset, n: Node, kinds=IMAGES):
    """The node's texture hash, None for an image with none, or False for a node that is not an image."""
    if n.kind not in kinds:
        return False
    d = lay.detail(a, n)
    if d.get("slot"):
        return False
    return d.get("texture")


def _matches_texture(lay, a, n, name: str, kinds=IMAGES) -> bool:
    t = _texture_of(lay, a, n, kinds)
    if t is False:
        return False
    return t is None if name == "" else t == name_hash(name)


def apply_pieces(lay: Layout, asset: Asset, rules: list) -> int:
    changed = 0
    nodes = lay.nodes(asset)
    for r in rules:
        for n in nodes:
            if n.kind in (0x18, 0x01) and _matches_texture(lay, asset, n, r["texture"]):
                _piece(lay, asset, n, r)
                changed += 1
    return changed


def _piece(lay: Layout, a: Asset, n: Node, r: dict) -> None:
    if "color" in r:
        lay.tint(n, _rgb(r["color"]))
    if "opacity" in r:
        lay.fade(a, n, _alpha(r["opacity"]))
    if "size" in r:
        lay.resize(a, n, float(r["size"]))
    if r.get("dx") or r.get("dy"):
        lay.shift(a, n, float(r.get("dx") or 0), float(r.get("dy") or 0))
    if r.get("use"):
        lay.texture(n, name_hash(r["use"]))


def apply_colours(lay: Layout, asset: Asset, rules: list) -> int:
    done: set[int] = set()     # pieces already recoloured by a rule of this entry: the first matching rule wins
    for a in reach(lay, asset):
        for n in lay.nodes(a):
            if n.off in done or n.kind not in COLOUR_IMAGES + (TEXT,):
                continue
            rgb = tuple(lay.data[n.off:n.off + 3])
            for r in rules:
                if rgb != _rgb(r["from"]):
                    continue
                if r.get("solid") and lay.data[n.off + 3] < SOLID:
                    continue
                if r.get("kind") == "image" and n.kind not in COLOUR_IMAGES:
                    continue
                if r.get("kind") == "text" and n.kind != TEXT:
                    continue
                if "texture" in r and not _matches_texture(lay, a, n, r["texture"], IMAGES + COLOUR_IMAGES):
                    continue
                if "to" in r:
                    lay.tint(n, _rgb(r["to"]))
                if "opacity" in r:
                    lay.fade(a, n, _alpha(r["opacity"]))
                done.add(n.off)
                break
    return len(done)


def apply_text(lay: Layout, asset: Asset, spec) -> int:
    if isinstance(spec, list):    # several specs, in order
        return sum(apply_text(lay, asset, one) for one in spec)
    changed = 0
    for a in reach(lay, asset):
        for n in lay.nodes(a):
            if n.kind != TEXT:
                continue
            d = lay.detail(a, n)
            if "only_font" in spec and d["font"] != spec["only_font"]:
                continue
            size = None
            if "size" in spec:
                v = spec["size"]
                size = d["size"] * float(v[1:]) if isinstance(v, str) else float(v)
            outline = None
            if "outline" in spec:   # R G B set, the outline's own alpha kept
                outline = (*_rgb(spec["outline"]), lay.data[n.off + 0x43])
            lay.text_style(n, size=size, font=spec.get("font"),
                           align=ALIGN[spec["align"]] if "align" in spec else None, outline=outline)
            if "color" in spec:
                lay.tint(n, _rgb(spec["color"]))
            changed += 1
    return changed


# ---- single pieces (the sandbox) --------------------------------------------------------------------------------

def node_edit_ok(e) -> bool:
    if not isinstance(e, dict) or not set(e) <= NODE_KEYS:
        return False
    if not (isinstance(e.get("asset"), str) and re.fullmatch(r"[0-9a-fA-F]{1,8}", e["asset"])):
        return False
    if not (isinstance(e.get("node"), int) and not isinstance(e.get("node"), bool) and e["node"] >= 0):
        return False
    checks = {"color": lambda v: isinstance(v, str) and _HEX6.fullmatch(v), "opacity": _opacity,
              "hide": lambda v: isinstance(v, bool), "dx": _place, "dy": _place, "size": _factor,
              "use": lambda v: _name(v) and v, "font": _font, "text_size": lambda v: _num(v) and 1 <= v <= 400,
              "align": lambda v: v in ALIGN, "outline": lambda v: isinstance(v, str) and _HEX68.fullmatch(v)}
    return all(checks[k](v) for k, v in e.items() if k in checks)


def apply_nodes(lay: Layout, edits: list) -> Layout:
    """The sandbox's single-piece edits on `lay` (in place; returned). EditError when an edit names a piece the
    layout doesn't have."""
    for e in edits:
        if not node_edit_ok(e):
            raise EditError("One of the piece edits can't be read.")
        a = lay.by_hash.get(int(e["asset"], 16))
        n = None
        if a is not None:
            n = next((x for x in lay.nodes(a) if x.off == a.body + e["node"]), None)
        if n is None:
            raise EditError("One of the edited pieces is not in this layout any more.")
        if "color" in e:
            lay.tint(n, _rgb(e["color"]))
        if "opacity" in e:
            lay.fade(a, n, _alpha(e["opacity"]))
        if e.get("hide"):
            lay.fade(a, n, 0)
        if "size" in e and e["size"] != 1:
            lay.resize(a, n, float(e["size"]))
        if e.get("dx") or e.get("dy"):
            lay.shift(a, n, float(e.get("dx") or 0), float(e.get("dy") or 0))
        if e.get("use"):
            lay.texture(n, name_hash(e["use"]))
        if n.kind == TEXT and any(k in e for k in ("font", "text_size", "align", "outline")):
            lay.text_style(n, size=e.get("text_size"), font=e.get("font"),
                           align=ALIGN[e["align"]] if "align" in e else None,
                           outline=_rgba(e["outline"]) if "outline" in e else None)
    return lay
