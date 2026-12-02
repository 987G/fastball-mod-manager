"""Draw lists for the SCOREBOARDS sandbox: one overlay of a layout as the page draws it on a canvas.

build() walks the overlay's node tree the way the game lays it out (MTSM's docs, "UI layouts (IFF0ASSH)"): a node's
box is relative to its parent; colours multiply down the tree and alpha 0 hides a node and what it holds; a group with
a colour query paints its uncoloured art in the colour the query returns (a team's colour); a switch draws the children no look names
plus the look its query picks; an instance draws another asset of the file, its arguments answered in the parent's
context; a text box shows its words from the .LANG_EN, live values filled in for a pretend game (query.answer); an
image slot shows the logo its query names. Queries the sandbox can't answer pick look 0 (or what the page forced) and
are counted as guesses.

Each node of the list: {"id", "parent" (-1 for the top), "key" ("<asset hash>:<body offset>", what an edit names),
"kind" ("group", "image", "text", "switch", "instance", "other"), "x", "y", "w", "h", "colour" [r, g, b, a], "tint"
[r, g, b] or None, "texture" (hash as 8 hex digits) or None, "logo" {"pack", "name"} or None, "text", "font",
"size", "align", "outline", "clip", "hidden" (shown only by an animation), "scale" [sx, sy], "flip"}.
"""
from __future__ import annotations

from . import lang as lang_mod
from . import query as q
from .assh import Asset, Layout, Node

MAX_NODES = 20000
MAX_INSTANCE_DEPTH = 8
KINDS = {0x0F: "group", 0x18: "image", 0x01: "image", 0x19: "image", 0x22: "text", 0x1C: "switch",
         0x1E: "instance"}
LOGO_PACK = "NSW/UI/ART/TEXTURES/LOGO{}.TEX"
_FULL = (1920.0, 1080.0)


def key(asset: Asset, node: Node) -> str:
    return f"{asset.hash:08x}:{node.off - asset.body}"


def overlays(lay: Layout) -> list[dict]:
    """The overlays a theme draws on screen: named assets whose top node is a 1920 x 1080 screen with a piece on it
    (the scorebug first)."""
    out = []
    for a in lay.assets:
        if not a.seen:
            continue
        nodes = lay.nodes(a)
        if not nodes or (nodes[0].w, nodes[0].h) != _FULL:
            continue
        frame = lay.frame(a)
        if frame is None:
            continue
        out.append({"name": a.seen, "hash": f"{a.hash:08x}", "x": frame.x, "y": frame.y, "w": frame.w, "h": frame.h,
                    "pieces": len(nodes)})
    out.sort(key=lambda o: (o["name"].lower() != "scorebar", o["name"].lower()))
    return out


class _Walk:
    def __init__(self, lay: Layout, game: q.Game, words: q.Words, text: lang_mod.Text, forced: dict):
        self.lay, self.game, self.words, self.text, self.forced = lay, game, words, text, forced or {}
        self.out: list[dict] = []
        self.switches: list[dict] = []
        self.guessed = 0
        self.textures: set[int] = set()
        self.logos: set[tuple] = set()
        self._settled: dict[int, dict[int, dict[int, float]]] = {}   # copied asset -> node offset -> property

    def ask(self, asset: Asset, at: int, ctx: list):
        toks = self.lay.tokens(asset, at)
        if not toks:
            return None, ""
        tree = q.parse(toks, self.words)
        return q.answer(tree, self.game, ctx), q.text(toks, self.words)

    def children(self, asset: Asset) -> tuple[list[Node], dict[int, list[Node]]]:
        """The asset's nodes and, per node offset, its direct children in order."""
        nodes = self.lay.nodes(asset)
        kids: dict[int, list[Node]] = {}
        stack: list[Node] = []
        for n in nodes:
            while stack and stack[-1].depth >= n.depth:
                stack.pop()
            if stack:
                kids.setdefault(stack[-1].off, []).append(n)
            stack.append(n)
        return nodes, kids

    def asset(self, asset: Asset, parent: int, ctx: list, depth: int, tint) -> None:
        nodes, kids = self.children(asset)
        if not nodes:
            return
        if depth > 0 and asset.hash not in self._settled:
            # a shown copy of another asset is drawn as its own animations leave it in play (its scene)
            settled: dict[int, dict[int, float]] = {}
            i = default_scene(self.lay, asset)
            anim = self.lay.animation(asset, i) if i is not None else None
            for off, prop, keys in anim["tracks"] if anim else []:
                if keys:
                    settled.setdefault(off, {})[prop] = keys[-1][1]
            self._settled[asset.hash] = settled
        self.node(asset, nodes[0], kids, parent, ctx, depth, tint)

    def node(self, asset: Asset, n: Node, kids, parent: int, ctx: list, depth: int, tint) -> None:
        if len(self.out) >= MAX_NODES:
            return
        d = self.lay.detail(asset, n)
        kind = KINDS.get(n.kind, "other")
        item = {"id": len(self.out), "parent": parent, "key": key(asset, n), "kind": kind,
                "x": n.x, "y": n.y, "w": n.w, "h": n.h, "colour": list(d["colour"]), "tint": tint,
                "texture": None, "logo": None, "text": None, "clip": False,
                # only the overlay's own animations run in the sandbox: a copy's pieces are drawn as they end up
                "hidden": bool(d["flags"] & 0x80) and depth == 0,
                "scale": list(d["scale"]), "flip": d["flip"], "additive": bool(d["flags"] & 0x20)}
        settled = self._settled.get(asset.hash, {}).get(n.off) if depth > 0 else None
        if settled:
            for prop, name in ((0, "x"), (1, "y"), (7, "w"), (8, "h")):
                if prop in settled:
                    item[name] = settled[prop]
            if 11 in settled:
                item["colour"][3] = int(max(0, min(255, settled[11])))
            item["hidden"] = False
        self.out.append(item)
        me = item["id"]
        if n.kind in (0x18, 0x01, 0x19):
            if d.get("slot"):
                value, words = self.ask(asset, d["slot"], ctx)
                if isinstance(value, dict) and "logo" in value:
                    name = f"logo{value['logo']}_{value['abbr'].lower()}" + ("_cc" if value["cc"] else "")
                    item["logo"] = {"pack": LOGO_PACK.format(value["logo"]), "name": name}
                    self.logos.add((item["logo"]["pack"], name))
                else:
                    self.guessed += 1
                item["tint"] = None
            elif d.get("texture") is not None:
                item["texture"] = f"{d['texture']:08x}"
                self.textures.add(d["texture"])
            return
        if n.kind == 0x22:
            item.update(font=d["font"], size=d["size"], align=d["align"], outline=list(d["outline"]),
                        text=self.words_of(d["lang"], ctx), tint=None)
            return
        if n.kind == 0x0F:
            item["clip"] = d.get("clip", False)
            if d.get("query"):
                value, words = self.ask(asset, d["query"], ctx)
                if isinstance(value, tuple) and len(value) == 3:
                    tint = list(value)
                    item["tint"] = tint
                else:
                    self.guessed += 1
        if n.kind == 0x1E:
            other = self.lay.by_hash.get(d["asset"])
            if other is not None and depth < MAX_INSTANCE_DEPTH:
                args = [self.ask(asset, a, ctx)[0] for a in d["args"]]
                self.asset(other, me, args, depth + 1, tint)
            return
        children = kids.get(n.off, [])
        if n.kind == 0x1C:
            looks = d["looks"]
            k = item["key"]
            value, words = self.ask(asset, d["query"], ctx) if d["query"] else (None, "")
            guessed = not isinstance(value, int)
            pick = value if isinstance(value, int) and 0 <= value < len(looks) else 0
            if k in self.forced and isinstance(self.forced[k], int) and 0 <= self.forced[k] < len(looks):
                pick, guessed = self.forced[k], False
            if guessed:
                self.guessed += 1
            self.switches.append({"key": k, "query": words, "looks": len(looks), "picked": pick, "guessed": guessed,
                                  "node": me})
            named = {off for off in looks if off is not None}
            chosen = looks[pick] if looks else None
            children = [c for c in children if c.off not in named or c.off == chosen]
        for c in children:
            self.node(asset, c, kids, me, ctx, depth, tint)

    def words_of(self, lang_id: int, ctx: list) -> str:
        if not lang_id:
            return ""
        if lang_id in self.text.fixed:
            return lang_mod.plain(self.text.fixed[lang_id])
        live = self.text.live.get(lang_id)
        if live is None:
            return ""
        string, lists = live
        values = []
        for toks in lists:
            value = q.answer(q.parse(toks, self.words), self.game, ctx)
            if value is None:
                self.guessed += 1
            values.append(value if isinstance(value, (int, str)) else None)
        return lang_mod.fill(string, values)


def build(lay: Layout, asset: Asset, game: q.Game, words: q.Words, text: lang_mod.Text | None = None,
          forced: dict | None = None) -> dict:
    """The draw list of one overlay: {"nodes", "switches", "textures" (hashes, 8 hex digits), "logos" [{"pack",
    "name"}], "guessed"}."""
    w = _Walk(lay, game, words, text or lang_mod.Text(), forced or {})
    w.asset(asset, -1, [], 0, None)
    return {"nodes": w.out, "switches": w.switches, "textures": sorted(f"{t:08x}" for t in w.textures),
            "logos": [{"pack": p, "name": n} for p, n in sorted(w.logos)], "guessed": w.guessed}


def animations(lay: Layout, asset: Asset, words: q.Words) -> list[dict]:
    """The overlay's animations: {"index", "name" (the action that plays it, when one does), "frames"}, named ones
    first."""
    names: dict[int, str] = {}
    for h, plays in lay.actions(asset).items():
        word = words.name(h)
        for i in plays:
            if word and i not in names:
                names[i] = word
    out = []
    for i in range(lay.animation_count(asset)):
        anim = lay.animation(asset, i)
        out.append({"index": i, "name": names.get(i), "frames": anim["frames"] if anim else 0})
    out.sort(key=lambda a: (a["name"] is None, a["name"] or "", a["index"]))
    return out


def tracks(lay: Layout, asset: Asset, index: int) -> dict | None:
    """One animation's keys by node key: {"frames", "tracks": [{"key", "prop", "keys": [[frame, value]...]}]}."""
    anim = lay.animation(asset, index)
    if anim is None:
        return None
    return {"frames": anim["frames"],
            "tracks": [{"key": f"{asset.hash:08x}:{off - asset.body}", "prop": prop, "keys": [list(k) for k in keys]}
                       for off, prop, keys in anim["tracks"]]}


def default_scene(lay: Layout, asset: Asset) -> int | None:
    """The animation that brings up the most pieces (alpha keys ending above 0, less those ending at 0): what the
    game shows in play, which the sandbox draws first. None when no animation brings anything up."""
    best, best_score = None, 0
    for i in range(lay.animation_count(asset)):
        anim = lay.animation(asset, i)
        score = 0
        for _off, prop, keys in anim["tracks"] if anim else []:
            if prop == 11 and keys:
                score += 1 if keys[-1][1] > 0 else -1
        if score > best_score:
            best, best_score = i, score
    return best
