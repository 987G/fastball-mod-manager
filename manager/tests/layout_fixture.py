"""Synthetic screen layouts (IFF0ASSH) for tests: no game data.

make_layout([...assets]) writes a file the way the game's are laid out: the directory (table headers at 0x20, tables
of (hash, 0, chunk offset) rows sorted by hash), then one VOIDASS0 chunk per asset, back to back, 16-byte aligned.
An asset body is 13 section offsets, a header to 0x90, the node tree (section 0), the animations (section 1), then
the asset's text (its "seen" name), padded to 16 bytes.

A node is a dict: {"kind": 0x0F | 0x18, "x", "y", "w", "h", "kids": [nodes]} (a group holds kids; an image holds
none). An animation is [(node path, [(property, [(frame, value)...])...])...], a node path being the child indexes
from the root ((0,) = the root's first child).
"""
import struct

from app.layouts.assh import name_hash

GROUP, IMAGE = 0x0F, 0x18
SWITCH, INSTANCE, TEXT, SPRITE = 0x1C, 0x1E, 0x22, 0x01


def node(kind=GROUP, x=0.0, y=0.0, w=0.0, h=0.0, kids=(), colour=0xFFFFFFFF, **more):
    """more: texture (image/sprite name, "" for none), slot (image: a query instead of a texture), query (switch;
    group: its colour query), looks (switch: per look the index of its kid, or None), asset (instance: the asset's
    name), args (instance: one query per argument), lang, size, font, align, outline (text), clip (group)."""
    return {"kind": kind, "x": x, "y": y, "w": w, "h": h, "kids": list(kids), "colour": colour, **more}


def tokens(query: str) -> list[int]:
    """A query in words ("[ SCOREBAR OUT_TAB ]") as the game stores it: one u32 per word, last word first."""
    out = []
    for word in query.split():
        out.append(int(word) if word.isdigit() else name_hash(word))
    return out[::-1]


def _queries(n: dict, found: list) -> None:
    for key in ("query", "slot"):
        if n.get(key) and n[key] not in found:
            found.append(n[key])
    for q in n.get("args") or []:
        if q not in found:
            found.append(q)
    for kid in n["kids"]:
        _queries(kid, found)


def _node_bytes(n: dict, at: int, where: dict, path: tuple, qat: dict | None = None) -> bytes:
    """The node's bytes when it starts at body offset `at`; where[path] = at for every node written. qat: query
    text -> offset of its record in the body."""
    qat = qat or {}
    where[path] = at
    kind = n["kind"]
    head = bytearray(0x80 if kind == TEXT else 0x50)
    struct.pack_into(">I", head, 0, n["colour"])          # R G B A bytes: 0xRRGGBBAA reads as written
    struct.pack_into("<5f", head, 4, n["x"], n["y"], 0.0, n["w"], n["h"])
    struct.pack_into("<hHHHH", head, 0x1C, 0, 0, 0, 0x80, 0x80)
    head[0x26] = kind
    head[0x29] = 1
    if kind in (IMAGE, SPRITE, 0x04):
        if n.get("slot"):
            struct.pack_into("<Q", head, 0x30, qat[n["slot"]])
            head[0x4A] = 1
        else:
            tex = n.get("texture", "tex_" + str(len(path)))
            struct.pack_into("<I", head, 0x30, name_hash(tex) if tex else 0x80000000)
        if kind == SPRITE:
            head += bytes(8)
        elif kind == 0x04:
            head += bytes(0x90 - len(head))
        return bytes(head)
    if kind == TEXT:
        struct.pack_into(">I", head, 0x40, n.get("outline", 0x000000FF))
        struct.pack_into("<I", head, 0x4C, n.get("lang", 0))
        size = int(n.get("size", 20) * 16)
        struct.pack_into("<H", head, 0x58, size)
        struct.pack_into("<H", head, 0x60, size)
        struct.pack_into("<I", head, 0x70, (n.get("font", 0) & 0x3F) | (n.get("align", 0) << 18))
        return bytes(head)
    if kind == INSTANCE:
        args = n.get("args") or []
        body = bytearray(head + bytes(8 + 8 * len(args)))
        struct.pack_into("<I", body, 0x30, name_hash(n["asset"]))
        struct.pack_into("<HH", body, 0x50, len(body), len(args))
        for i, q in enumerate(args):
            struct.pack_into("<Q", body, 0x58 + 8 * i, qat[q])
        return bytes(body)
    if kind == SWITCH:
        looks = n.get("looks") or []
        head = bytearray(head + bytes(0x80 + 8 * len(looks) - len(head)))
        first = len(head)
        while first % 8:
            first += 1
        head += bytes(first - len(head))
        kids, starts = bytearray(), []
        for i, kid in enumerate(n["kids"]):
            starts.append(first + len(kids))
            kids += _node_bytes(kid, at + first + len(kids), where, path + (i,), qat)
        if n.get("query"):
            struct.pack_into("<Q", head, 0x30, qat[n["query"]])
        struct.pack_into("<I", head, 0x48, first)
        struct.pack_into("<I", head, 0x6C, first + len(kids))
        struct.pack_into("<I", head, 0x70, len(looks))
        for i, k in enumerate(looks):
            struct.pack_into("<Q", head, 0x78 + 8 * i, 0 if k is None else starts[k])
        return bytes(head + kids)
    kids = bytearray()
    for i, kid in enumerate(n["kids"]):
        kids += _node_bytes(kid, at + 0x50 + len(kids), where, path + (i,), qat)
    size = 0x50 + len(kids)
    struct.pack_into("<I", head, 0x38, 0x50)
    struct.pack_into("<Q", head, 0x40, qat[n["query"]] if n.get("query") else 0)
    struct.pack_into("<I", head, 0x48, size)
    struct.pack_into("<I", head, 0x4C, (0x8000 | len(n["kids"])) | (0x100 if n.get("clip") else 0))
    return bytes(head + kids)


def asset_body(root: dict, anims=(), seen: str | None = None, actions: dict | None = None) -> bytes:
    """anims: [[(node path, [(property, [(frame, value)...])...])...]...]; actions: {name: [animation index...]}."""
    body = bytearray(0x90)
    found: list = []
    _queries(root, found)
    qat = {}
    if found:
        lists = []
        for q in found:
            lists.append(tokens(q))
        recs_at = len(body)
        body += bytes(16 * len(found))
        for i, (q, toks) in enumerate(zip(found, lists)):
            toks_at = len(body)
            body += struct.pack(f"<{len(toks)}I", *toks)
            while len(body) % 8:
                body += bytes(1)
            struct.pack_into("<QQ", body, recs_at + 16 * i, toks_at, len(toks))
            qat[q] = recs_at + 16 * i
        while len(body) % 16:
            body += bytes(1)
    s0 = len(body)
    where: dict = {}
    tree = _node_bytes(root, s0, where, (), qat)
    body += tree
    s1 = len(body)
    anims = list(anims)
    if anims:
        # entries, then every track, channel and key after them
        entries = bytearray(16 * len(anims))
        rest = bytearray()
        base = s1 + len(entries)
        tracks_at = []
        for a, tracks in enumerate(anims):
            tracks_at.append(base + len(rest))
            rest += bytes(24 * len(tracks))
        for a, tracks in enumerate(anims):
            frames = 0
            for t, (path, chans) in enumerate(tracks):
                chan_at = base + len(rest)
                rest += bytes(16 * len(chans))
                for c, (prop, keys) in enumerate(chans):
                    keys_at = base + len(rest)
                    for frame, value in keys:
                        k = bytearray(8)
                        struct.pack_into("<H", k, 0, frame)
                        if prop == 11:
                            k[2] = int(value)
                        else:
                            struct.pack_into("<f", k, 4, value)
                        rest += k
                    last = keys[-1][0] if keys else 0
                    frames = max(frames, last)
                    struct.pack_into("<QHBB", rest, chan_at - base + 16 * c, keys_at, last, len(keys), prop)
                struct.pack_into("<QQHHHH", rest, tracks_at[a] - base + 24 * t, chan_at, where[path], 0xFFFF,
                                 frames, len(chans), 0)
            struct.pack_into("<QHHI", entries, 16 * a, tracks_at[a], len(tracks), frames, 0)
        body += entries + rest
    else:
        s1 = 0
    s8 = 0
    if actions:
        while len(body) % 16:
            body += bytes(1)
        s8 = len(body)
        names = list(actions)
        body += bytes(24 * len(names))
        for i, name in enumerate(names):
            call = len(body)
            block = call + 16
            body += struct.pack("<HHIQ", 0x3E, 0, 0, block)   # the row leads to a call of the action's block
            plays = actions[name]
            size = 16 * (1 + len(plays))
            body += struct.pack("<HHIQ", 0, 1, 0, (len(plays) << 32) | size)
            for a in plays:
                body += struct.pack("<HHIQ", 0x82A, 0, 0, s1 + 16 * a)
            struct.pack_into("<QI", body, s8 + 24 * i, call, name_hash(name))
    s12 = 0
    if seen:   # the asset's text (section 12, as the game's files have it): its name first
        body += b"\0"
        s12 = len(body)
        body += seen.encode("latin1") + b"\0"
    while len(body) % 16:
        body += b"\0"
    struct.pack_into("<13Q", body, 0, s0, s1, *([0] * 6), s8, 0, 0, 0, s12)
    struct.pack_into("<HH", body, 0x84, 1920, 1080)
    return bytes(body)


def make_layout(assets: list[tuple[str, bytes, int]], tables: int = 2) -> bytes:
    """assets: [(name, body, table index)] in file order."""
    head = bytearray(0x20 + 16 * tables)
    head[:8] = b"IFF0ASSH"
    struct.pack_into("<I", head, 0x10, tables)
    struct.pack_into("<I", head, 0x18, 0x20)
    hashes = [name_hash(name) for name, _b, _t in assets]
    per_table = [sorted(i for i, a in enumerate(assets) if a[2] == t) for t in range(tables)]
    table_at, at = [], len(head)
    for rows in per_table:
        table_at.append(at)
        at += 16 * len(rows)
    while at % 16:
        at += 1
    chunk_at = []
    for _name, body, _t in assets:
        chunk_at.append(at)
        at += 16 + len(body)
    out = bytearray(at)
    out[:len(head)] = head
    struct.pack_into("<I", out, 0x0C, at)
    for t, rows in enumerate(per_table):
        struct.pack_into("<IIQ", out, 0x20 + 16 * t, len(rows), 0x1000 + t, table_at[t])
        for r, i in enumerate(sorted(rows, key=lambda i: hashes[i])):
            struct.pack_into("<IIQ", out, table_at[t] + 16 * r, hashes[i], 0, chunk_at[i])
    for i, (_name, body, _t) in enumerate(assets):
        o = chunk_at[i]
        out[o:o + 8] = b"VOIDASS0"
        struct.pack_into("<II", out, o + 8, hashes[i], len(body))
        out[o + 16:o + 16 + len(body)] = body
    return bytes(out)


def scorebug(x=1390.0, y=838.0, anims=True) -> bytes:
    """A small theme: a full-screen root, the scorebug frame (with a slide-in x animation and a y one), a batter
    bar inside it (with its own x keys), and two other assets."""
    root = node(w=1920, h=1080, kids=[
        node(x=x, y=y, w=473, h=192, kids=[node(IMAGE, 10, 20, 100, 30),
                                           node(x=0, y=150, w=400, h=40, kids=[node(IMAGE, 5, 5, 50, 20)])])])
    tracks = [[((0,), [(0, [(0, x - 600), (10, x)]), (1, [(0, y), (10, y)])]),
               ((0, 1), [(0, [(0, -400.0), (8, 0.0)])])],
              [((0, 1), [(11, [(0, 0), (5, 255)])])]] if anims else []
    bug = asset_body(root, tracks, seen="Scorebar")
    ticker = asset_body(node(w=1920, h=1080, kids=[node(x=0, y=1000, w=1920, h=80)]), seen="BottomTicker")
    part = asset_body(node(w=1920, h=1080, kids=[node(IMAGE, 0, 0, 1920, 1080)]), seen="SharedPiece")
    return make_layout([("PBInterface\\ScoreBar", bug, 0), ("PBInterface\\Ticker", ticker, 0),
                        ("Parts\\Piece", part, 1)])


def make_lang(fixed: dict[int, str], live: dict[int, tuple[str, list[str]]]) -> bytes:
    """A .LANG_EN: fixed words {id: text} and live text {id: (text with ^dN^, [one query per value])}."""
    fixed_rows = sorted(fixed)
    live_rows = sorted(live)
    head = 0x20
    t1 = head
    t2 = t1 + 16 * len(fixed_rows)
    rest_at = t2 + 24 * len(live_rows)
    rest = bytearray()

    def put(data: bytes, align=8) -> int:
        while (rest_at + len(rest)) % align:
            rest.append(0)
        at = rest_at + len(rest)
        rest.extend(data)
        return at
    out_rows1, out_rows2 = [], []
    for i in fixed_rows:
        out_rows1.append(struct.pack("<IIQ", i, 0, put(fixed[i].encode("utf-8") + b"\0", 1)))
    for i in live_rows:
        text, queries = live[i]
        s = put(text.encode("utf-8") + b"\0", 1)
        lists = [put(struct.pack(f"<{len(tokens(q))}I", *tokens(q)), 4) for q in queries]
        recs = bytearray()
        for k, (q, at) in enumerate(zip(queries, lists)):
            recs += struct.pack("<QQ", at, len(tokens(q)) | ((len(queries) - 1 - k) << 16))
        b = put(bytes(recs)) if queries else 0
        out_rows2.append(struct.pack("<QQQ", i, s, b))
    data = bytearray(struct.pack("<QQIIII", t1, t2, len(fixed_rows), len(live_rows), rest_at + len(rest), 2))
    data += bytes(head - len(data))
    for r in out_rows1 + out_rows2:
        data += r
    data += rest
    return bytes(data)
