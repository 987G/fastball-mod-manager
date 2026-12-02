"""Scorebug designs: a scorebug (or a broadcast card) described as data, the way MTSM's public docs describe its design
files (SCOREBUG_DESIGN.md "Building one from nothing", SCOREBUG_AI.md), compiled by compile.py into the game's own
layout format.

    {"name": "SMM_Mine", "size": [w, h], "x": left, "y": top, "bars": false, "replaces": "<screen>",
     "team_color": "club" | "uniform", "team_colors": {"HOU": "#eb6e1f", "HOU CC": "#1d2a5e"},
     "fonts": {"25": "<font name>"}, "pieces": [piece, ...]}

A piece is exactly one of
    {"box": [x, y, w, h]}                         a filled rectangle
    {"image": "<texture name or file.png>"}       a picture
    {"text": "words ^d0^", "data": ["QUERY"]}     words; ^dN^ is the answer of data[N]
    {"logo": side, "kind": 1-5}                   a team's logo
    {"team": side}                                a box in the team's colour ("shade": 1 its second colour)
    {"tint": side, "group": [pieces]}             a group whose boxes and images take the team's colour
    {"switch": "QUERY", "looks": [[pieces], ...]} look N while the query answers N
    {"group": [pieces], "clip": bool}             pieces kept together
with "at": [x, y, w, h] inside its parent, and any of "color" "#rrggbb", "opacity" 0-100, "name", "size" (text px),
"font" (a game font number), "align" left/centre/right, "shade" 0/1, "source" club/uniform, "when" (a rule:
{"data", "is", "value"}, {"all": [rules]} or {"any": [rules]}), "enter" ({"from": [dx, dy], "fade", "frames",
"delay"}). Sides: away, home, batting, fielding, card.

check() refuses anything else with a sentence naming the piece (pieces are numbered from 1, nested ones as "3.2").
A `.mtsbug` file is a zip holding one design .json with its pictures and font files beside it.
Written from MTSM's public docs only; no third-party code.
"""
from __future__ import annotations

import copy
import io
import json
import math
import re
import zipfile

KINDS = ("box", "image", "text", "logo", "team", "tint", "switch", "group")
COMMON = {"at", "color", "opacity", "name", "when", "enter"}
ALLOWED = {
    "box": COMMON,
    "image": COMMON,
    "text": COMMON | {"data", "size", "font", "align"},
    "logo": COMMON | {"kind"},
    "team": COMMON | {"shade", "source"},
    "tint": COMMON | {"group", "shade", "source"},
    "switch": COMMON | {"looks"},
    "group": COMMON | {"clip"},
}
TOP = {"name", "size", "x", "y", "bars", "pieces", "team_color", "team_colors", "fonts", "replaces"}
SIDES = ("away", "home", "batting", "fielding", "card")
OPS = ("==", "!=", ">", ">=", "<", "<=")
ALIGNS = ("left", "centre", "center", "right")
MAX_PIECES = 400
MAX_DEPTH = 8
MAX_COORD = 4096
MAX_TEXT = 200
MAX_DATA = 8
MAX_LOOKS = 32
MAX_RULES = 8
MAX_FILE = 32 * 1024 * 1024
MAX_JSON = 4 * 1024 * 1024     # the design .json inside a bundle
MAX_TEXT_PX = 255              # the size fields hold 1/16 px in 16 bits; the game's own texts stay far below
_HEX = re.compile(r"#[0-9a-fA-F]{6}")
_WORD = re.compile(r"[A-Za-z0-9_]+|==|!=|>=|<=|[\[\],<>]")
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_ .-]{0,47}")
_FILE = re.compile(r"[^\\/:*?\"<>|\x00-\x1f]{1,80}")
_RESERVED = re.compile(r"(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?", re.I)


def file_ok(name) -> bool:
    """A file name a design may carry: no folders, not "." or "..", not a name Windows keeps for devices."""
    return (isinstance(name, str) and bool(_FILE.fullmatch(name)) and name.strip(". ") != ""
            and not _RESERVED.fullmatch(name.strip()) and not name.endswith((" ", ".")))


def path_ok(path) -> bool:
    """A picture's path beside the design file (MTSM's docs: paths that are not full ones are looked for beside
    the design file): file names joined by "/", never going up, never a full path."""
    if not isinstance(path, str) or len(path) > 200 or "\\" in path:
        return False
    parts = path.split("/")
    return 0 < len(parts) <= 4 and all(file_ok(x) for x in parts)


class DesignError(ValueError):
    """A design the manager can't read or build: a plain sentence."""


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _rect(v) -> bool:
    return isinstance(v, list) and len(v) == 4 and all(_num(x) and abs(x) <= MAX_COORD for x in v) \
        and v[2] >= 0 and v[3] >= 0


def query_ok(text) -> bool:
    """A query written the docs' way: words, numbers, brackets, commas and comparisons, brackets matched."""
    if not isinstance(text, str) or not text.strip() or len(text) > 400:
        return False
    tokens = text.split()
    depth = 0
    for t in tokens:
        if not _WORD.fullmatch(t):
            return False
        depth += (t == "[") - (t == "]")
        if depth < 0:
            return False
    return depth == 0


def _rule_ok(rule, depth=0) -> bool:
    if not isinstance(rule, dict) or depth > 3:
        return False
    if set(rule) == {"all"} or set(rule) == {"any"}:
        parts = next(iter(rule.values()))
        return isinstance(parts, list) and 1 <= len(parts) <= MAX_RULES and all(_rule_ok(r, depth + 1) for r in parts)
    return (set(rule) == {"data", "is", "value"} and query_ok(rule["data"]) and rule["is"] in OPS
            and _int(rule["value"]) and 0 <= rule["value"] <= 0xFFFF)


def _enter_ok(e) -> bool:
    if not isinstance(e, dict) or not set(e) <= {"from", "fade", "frames", "delay"}:
        return False
    f = e.get("from", [0, 0])
    return (isinstance(f, list) and len(f) == 2 and all(_num(x) and abs(x) <= MAX_COORD for x in f)
            and isinstance(e.get("fade", False), bool)
            and _int(e.get("frames", 20)) and 1 <= e.get("frames", 20) <= 600
            and _int(e.get("delay", 0)) and 0 <= e.get("delay", 0) <= 600)


def kind_of(piece: dict) -> str | None:
    """The piece's kind; a tint holds its pieces under "group", so "tint" wins over "group"."""
    found = [k for k in KINDS if k in piece and not (k == "group" and "tint" in piece)]
    return found[0] if len(found) == 1 else None


class _Checker:
    def __init__(self):
        self.count = 0

    def pieces(self, items, where: str, depth: int) -> None:
        if not isinstance(items, list):
            raise DesignError(f"The pieces {('of piece ' + where) if where else 'of the design'} must be a list.")
        if depth > MAX_DEPTH:
            raise DesignError(f"Piece {where} nests pieces deeper than the manager can build.")
        for i, p in enumerate(items, 1):
            self.piece(p, f"{where}.{i}" if where else str(i), depth)

    def piece(self, p, where: str, depth: int) -> None:
        self.count += 1
        if self.count > MAX_PIECES:
            raise DesignError(f"The design has more than {MAX_PIECES} pieces.")
        if not isinstance(p, dict):
            raise DesignError(f"Piece {where} is not a piece.")
        kind = kind_of(p)
        if kind is None:
            raise DesignError(f"Piece {where} must be exactly one of: box, image, text, logo, team, tint, switch, "
                              f"group.")
        extra = sorted(set(p) - ALLOWED[kind] - {kind})
        if extra:
            raise DesignError(f"Piece {where} has a key the manager doesn't know: {extra[0]}.")
        bad = lambda what: DesignError(f"Piece {where} has a {what} the manager can't read.")   # noqa: E731
        if "at" in p and not _rect(p["at"]):
            raise bad("place (at)")
        if "color" in p and not (isinstance(p["color"], str) and _HEX.fullmatch(p["color"])):
            raise bad("colour")
        if "opacity" in p and not (_num(p["opacity"]) and 0 <= p["opacity"] <= 100):
            raise bad("opacity")
        if "name" in p and not (isinstance(p["name"], str) and len(p["name"]) <= 60):
            raise bad("name")
        if "when" in p and not _rule_ok(p["when"]):
            raise bad("rule (when)")
        if "enter" in p and not _enter_ok(p["enter"]):
            raise bad("motion (enter)")
        v = p[kind]
        if kind == "box" and not _rect(v):
            raise bad("box")
        if kind == "image" and not path_ok(v):
            raise bad("picture name")
        if kind == "text":
            if not (isinstance(v, str) and len(v) <= MAX_TEXT):
                raise bad("text")
            data = p.get("data", [])
            if not (isinstance(data, list) and len(data) <= MAX_DATA and all(query_ok(q) for q in data)):
                raise bad("data list")
            slots = sorted({int(n) for n in re.findall(r"\^d(\d+)\^", v)})
            if any(n >= len(data) for n in slots):
                raise DesignError(f"Piece {where} shows ^d{max(slots)}^ but has only {len(data)} data.")
            if slots != list(range(len(data))):   # the game hands the queries to ^d0^, ^d1^... in order
                raise DesignError(f"Piece {where} needs one query for each of ^d0^ to ^d{len(data) - 1}^, "
                                  f"each shown in its words.")
            if "size" in p and not (_num(p["size"]) and 1 <= p["size"] <= MAX_TEXT_PX):
                raise bad("text size")
            if "font" in p and not (_int(p["font"]) and 0 <= p["font"] <= 63):
                raise bad("font")
            if "align" in p and p["align"] not in ALIGNS:
                raise bad("alignment")
        if kind in ("logo", "team", "tint") and v not in SIDES:
            raise DesignError(f"Piece {where} names a team the manager doesn't know: use away, home, batting, "
                              f"fielding or card.")
        if kind == "logo" and not (_int(p.get("kind", 2)) and 1 <= p.get("kind", 2) <= 5):
            raise bad("logo kind (1 to 5)")
        if "shade" in p and p["shade"] not in (0, 1):
            raise bad("shade (0 or 1)")
        if "source" in p and p["source"] not in ("club", "uniform"):
            raise bad("colour source")
        if kind == "switch":
            if not query_ok(v):
                raise bad("query")
            looks = p.get("looks")
            if not (isinstance(looks, list) and 1 <= len(looks) <= MAX_LOOKS):
                raise bad("list of looks")
            for li, look in enumerate(looks):
                self.pieces(look, f"{where} look {li}", depth + 1)
        if kind == "group":
            self.pieces(v, where, depth + 1)
            if "clip" in p and not isinstance(p["clip"], bool):
                raise bad("clip setting")
        if kind == "tint":
            self.pieces(p.get("group", []), where, depth + 1)


def check(obj) -> dict:
    """The design, checked (a deep copy); DesignError naming what is wrong."""
    if not isinstance(obj, dict):
        raise DesignError("This is not a design file.")
    extra = sorted(set(obj) - TOP)
    if extra:
        raise DesignError(f"The design has a key the manager doesn't know: {extra[0]}.")
    name = obj.get("name")
    if not (isinstance(name, str) and _NAME.fullmatch(name)):
        raise DesignError("Give the design a name of letters, digits, spaces or _ (at most 48).")
    size = obj.get("size")
    if not (isinstance(size, list) and len(size) == 2 and all(_num(v) and 1 <= v <= 1920 for v in size)):
        raise DesignError("The design's size must be [width, height] in screen pixels.")
    for k in ("x", "y"):
        if k in obj and not (_num(obj[k]) and abs(obj[k]) <= MAX_COORD):
            raise DesignError(f"The design's {k} must be a number of screen pixels.")
    if "bars" in obj and not isinstance(obj["bars"], bool):
        raise DesignError("The design's bars setting must be true or false.")
    if "team_color" in obj and obj["team_color"] not in ("club", "uniform"):
        raise DesignError("The design's team_color must be club or uniform.")
    tc = obj.get("team_colors", {})
    if not (isinstance(tc, dict) and len(tc) <= 120 and all(
            isinstance(k, str) and re.fullmatch(r"[A-Za-z]{2,4}( CC)?", k) and isinstance(v, str) and _HEX.fullmatch(v)
            for k, v in tc.items())):
        raise DesignError("The design's team colours must look like {\"HOU\": \"#eb6e1f\", \"HOU CC\": \"#1d2a5e\"}.")
    fonts = obj.get("fonts", {})
    if not (isinstance(fonts, dict) and all(isinstance(k, str) and re.fullmatch(r"[0-9]{1,2}", k) and isinstance(v, str)
                                            for k, v in fonts.items())):
        raise DesignError("The design's fonts can't be read.")
    if "replaces" in obj and not (isinstance(obj["replaces"], str) and _NAME.fullmatch(obj["replaces"])):
        raise DesignError("The design's replaces must name a screen.")
    _Checker().pieces(obj.get("pieces"), "", 0)
    return copy.deepcopy(obj)


# ---- walking a design ---------------------------------------------------------------------------------------------

def children(p: dict) -> list[list]:
    """The lists of pieces inside a piece (a group's, a tint's, each look of a switch)."""
    k = kind_of(p)
    if k == "group":
        return [p["group"]]
    if k == "tint":
        return [p.get("group", [])]
    if k == "switch":
        return list(p.get("looks", []))
    return []


def walk(items: list, path=()):
    """(path, piece) for every piece, depth first; a path is the indexes down the lists (a switch's looks count as
    lists after the piece: (2, 0, 1) is look 0's second piece of piece 2)."""
    for i, p in enumerate(items):
        yield path + (i,), p
        for li, inner in enumerate(children(p)):
            yield from walk(inner, path + (i, li))


def queries(d: dict) -> list[str]:
    """Every query the design asks, once each, in order."""
    out: list[str] = []

    def add(q):
        if q not in out:
            out.append(q)

    def rule(r):
        if "data" in r:
            add(r["data"])
        for part in r.get("all", []) + r.get("any", []):
            rule(part)
    for _path, p in walk(d.get("pieces", [])):
        for q in p.get("data", []):
            add(q)
        if kind_of(p) == "switch":
            add(p["switch"])
        if "when" in p:
            rule(p["when"])
    return out


def pictures(d: dict) -> list[str]:
    """The PNG files of its own a design draws (image pieces ending in .png), once each."""
    out = []
    for _path, p in walk(d.get("pieces", [])):
        if kind_of(p) == "image" and p["image"].lower().endswith(".png") and p["image"] not in out:
            out.append(p["image"])
    return out


def colours(d: dict) -> list[dict]:
    """[{"colour", "count"}] of every colour the design paints, most used first."""
    counts: dict[str, int] = {}
    for _path, p in walk(d.get("pieces", [])):
        if "color" in p:
            c = p["color"].lower()
            counts[c] = counts.get(c, 0) + 1
    for c in (d.get("team_colors") or {}).values():
        counts.setdefault(c.lower(), 0)
    return [{"colour": c, "count": n} for c, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]


def recolour(d: dict, old: str, new: str) -> dict:
    """A copy with every piece painted `old` painted `new` (Colours of the design)."""
    if not (_HEX.fullmatch(old or "") and _HEX.fullmatch(new or "")):
        raise DesignError("Pick a colour as #rrggbb.")
    out = copy.deepcopy(d)
    for _path, p in walk(out.get("pieces", [])):
        if p.get("color", "").lower() == old.lower():
            p["color"] = new.lower()
    return out


# ---- files ---------------------------------------------------------------------------------------------------------

def read_file(name: str, data: bytes) -> tuple[dict, dict[str, bytes]]:
    """(design, {file name: bytes} of its pictures and fonts) from a .json or .mtsbug file."""
    if len(data) > MAX_FILE:
        raise DesignError("This design file is too big.")
    if name.lower().endswith(".mtsbug") or data[:2] == b"PK":
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
            names = [n for n in zf.namelist() if not n.endswith("/")]
            designs = [n for n in names if n.lower().endswith(".json")]
            if len(designs) != 1:
                raise DesignError("This .mtsbug file should hold one design .json; it holds "
                                  f"{len(designs)}.")
            files = {}
            total = 0
            home = designs[0].rsplit("/", 1)[0] + "/" if "/" in designs[0] else ""
            for n in names:   # pictures and fonts by their path beside the design .json
                if n == designs[0] or not n.startswith(home) or not path_ok(n[len(home):]):
                    continue
                info = zf.getinfo(n)
                total += info.file_size
                if total > MAX_FILE:
                    raise DesignError("This design file is too big.")
                files[n[len(home):]] = zf.read(n)
            if zf.getinfo(designs[0]).file_size > MAX_JSON:
                raise DesignError("This design file is too big.")
            obj = json.loads(zf.read(designs[0]).decode("utf-8-sig"))
        except DesignError:
            raise
        except (zipfile.BadZipFile, KeyError, ValueError, OSError, RuntimeError, NotImplementedError,
                MemoryError):   # RecursionError is a RuntimeError: JSON nested too deep
            raise DesignError("This .mtsbug file can't be read.") from None
        return check(obj), files
    try:
        obj = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise DesignError("This design file is not JSON the manager can read.") from None
    return check(obj), {}


def bundle(d: dict, files: dict[str, bytes]) -> bytes:
    """A .mtsbug: the design as design.json and its files beside it at their own paths (a picture named
    "art/plate.png" in the design is the file art/plate.png). Reading takes the one .json a bundle holds, so
    bundles written with <name>.json still open."""
    d = check(d)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("design.json", json.dumps(d, indent=1))
        for name, data in sorted(files.items()):
            if path_ok(name):
                zf.writestr(name, data)
    return buf.getvalue()


def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_") or "design"


# ---- starters of our own ------------------------------------------------------------------------------------------

def _t(text, at, size=26, **more):
    return {"text": text, "at": at, "size": size, **more}


def _bases(x, y, s=12, on="#ffc83d"):
    """Three base diamonds-as-squares, lit by a rule each."""
    spots = [(x + 2 * s, y + s), (x + s, y), (x, y + s)]
    out = []
    for i, (bx, by) in enumerate(spots):
        word = ("1ST", "2ND", "3RD")[i]
        out.append({"box": [bx, by, s - 2, s - 2], "color": "#3a4150", "name": f"{word.lower()} base"})
        out.append({"box": [bx, by, s - 2, s - 2], "color": on, "name": f"runner on {word.lower()}",
                    "when": {"data": f"SCOREBAR {word}_BASE_TAB", "is": "==", "value": 1}})
    return out


def _outs(x, y, on="#ffc83d"):
    out = []
    for i in range(2):
        out.append({"box": [x + 14 * i, y, 9, 9], "color": "#3a4150", "name": f"out {i + 1}"})
        out.append({"box": [x + 14 * i, y, 9, 9], "color": on, "name": f"out {i + 1} lit",
                    "when": {"data": "SCORER OUTS", "is": ">=", "value": i + 1}})
    return out


STARTERS: dict[str, dict] = {
    "Slate Bar": {
        "name": "SMM_SlateBar", "size": [760, 44], "x": 580, "y": 990, "pieces": [
            {"box": [0, 0, 760, 44], "color": "#14171f", "opacity": 92, "name": "plate"},
            {"team": "away", "at": [0, 0, 8, 44], "name": "away stripe"},
            _t("^d0^", [16, 6, 70, 32], 26, data=["AWAY_TEAM TEAM_PROF SHORT_NAME"], align="left", name="away club"),
            _t("^d0^", [88, 6, 44, 32], 28, data=["SCORER AWAY_SCORE"], color="#ffc83d", align="centre",
               name="away score"),
            {"team": "home", "at": [150, 0, 8, 44], "name": "home stripe"},
            _t("^d0^", [166, 6, 70, 32], 26, data=["HOME_TEAM TEAM_PROF SHORT_NAME"], align="left", name="home club"),
            _t("^d0^", [238, 6, 44, 32], 28, data=["SCORER HOME_SCORE"], color="#ffc83d", align="centre",
               name="home score"),
            {"box": [298, 8, 2, 28], "color": "#5a6070", "name": "divider"},
            {"switch": "IG IS_BOTTOM", "at": [312, 6, 40, 32], "name": "top or bottom", "looks": [
                [_t("TOP", [0, 0, 40, 32], 18)], [_t("BOT", [0, 0, 40, 32], 18)]]},
            _t("^d0^", [352, 6, 40, 32], 26, data=["SCOREBAR INNING_STR [ 0 ]"], name="inning"),
            {"group": _bases(0, 0), "at": [410, 6, 40, 32], "name": "bases"},
            _t("^d0^-^d1^", [470, 6, 80, 32], 26, data=["IG BALLS", "IG STRIKES"], name="count"),
            {"group": _outs(0, 0), "at": [560, 17, 30, 12], "name": "outs"},
            _t("^d0^ OUT", [600, 6, 150, 32], 22, data=["SCORER OUTS"], align="right", color="#c8ccd6",
               name="outs words"),
        ]},
    "Corner Stack": {
        "name": "SMM_CornerStack", "size": [330, 96], "x": 60, "y": 930, "pieces": [
            {"box": [0, 0, 330, 96], "color": "#0f1218", "opacity": 90, "name": "plate"},
            {"tint": "away", "at": [0, 0, 230, 46], "name": "away row", "group": [
                {"box": [0, 0, 230, 46], "color": "#ffffff", "opacity": 85}]},
            {"tint": "home", "at": [0, 50, 230, 46], "name": "home row", "group": [
                {"box": [0, 0, 230, 46], "color": "#ffffff", "opacity": 85}]},
            {"logo": "away", "kind": 2, "at": [6, 5, 36, 36], "name": "away logo"},
            {"logo": "home", "kind": 2, "at": [6, 55, 36, 36], "name": "home logo"},
            _t("^d0^", [50, 7, 110, 32], 28, data=["AWAY_TEAM TEAM_PROF SHORT_NAME"], align="left",
               name="away club"),
            _t("^d0^", [50, 57, 110, 32], 28, data=["HOME_TEAM TEAM_PROF SHORT_NAME"], align="left",
               name="home club"),
            _t("^d0^", [166, 6, 58, 34], 32, data=["SCORER AWAY_SCORE"], align="right", name="away score"),
            _t("^d0^", [166, 56, 58, 34], 32, data=["SCORER HOME_SCORE"], align="right", name="home score"),
            _t("^d0^", [236, 4, 90, 26], 22, data=["SCOREBAR INNING_STR [ 1 ]"], name="inning"),
            {"group": _bases(0, 0, 11), "at": [262, 32, 36, 24], "name": "bases"},
            _t("^d0^-^d1^", [236, 60, 56, 30], 22, data=["IG BALLS", "IG STRIKES"], name="count"),
            {"group": _outs(0, 0), "at": [296, 71, 30, 10], "name": "outs"},
        ]},
    "Top Ribbon": {
        "name": "SMM_TopRibbon", "size": [880, 34], "x": 520, "y": 24, "pieces": [
            {"box": [0, 0, 880, 34], "color": "#f4f1ea", "opacity": 94, "name": "plate"},
            {"box": [0, 30, 880, 4], "color": "#c0392b", "name": "under line"},
            _t("^d0^  ^d1^", [12, 4, 200, 26], 22, data=["AWAY_TEAM TEAM_PROF SHORT_NAME", "SCORER AWAY_SCORE"],
               color="#1b1e26", align="left", name="away"),
            _t("^d0^  ^d1^", [222, 4, 200, 26], 22, data=["HOME_TEAM TEAM_PROF SHORT_NAME", "SCORER HOME_SCORE"],
               color="#1b1e26", align="left", name="home"),
            _t("^d0^", [440, 4, 110, 26], 22, data=["SCOREBAR INNING_STR [ 1 ]"], color="#1b1e26", name="inning"),
            _t("^d0^-^d1^  ^d2^ OUT", [560, 4, 300, 26], 22, data=["IG BALLS", "IG STRIKES", "SCORER OUTS"],
               color="#1b1e26", align="right", name="count and outs"),
            _t("FULL COUNT", [700, 36, 160, 22], 16, color="#c0392b", align="right", name="full count tag",
               when={"all": [{"data": "IG BALLS", "is": "==", "value": 3},
                             {"data": "IG STRIKES", "is": "==", "value": 2}]}),
        ]},
}

LINEUP_ROWS = 9
CARDS: dict[str, dict] = {
    "Lineup Card": {
        "name": "SMM_LineupCard", "replaces": "PresIntroStartingLineup", "size": [720, 760], "x": 100, "y": 160,
        "pieces": [
            {"box": [0, 0, 720, 760], "color": "#10131a", "opacity": 92, "name": "card"},
            {"team": "card", "at": [0, 0, 720, 104], "name": "club band"},
            {"logo": "card", "kind": 2, "at": [20, 10, 84, 84], "name": "club logo"},
            _t("STARTING LINEUP", [124, 28, 560, 48], 40, align="left", name="title"),
        ] + [
            {"group": [
                _t(str(i + 1), [0, 0, 40, 52], 30, align="right", color="#ffc83d"),
                _t("^d0^", [56, 0, 70, 52], 26,
                   data=[f"PAUSE_MENU LINEUP_FROM_TEAM_POS_STR [ OFF_TEAM_HOME_AWAY ] [ {i} ]"]),
                _t("^d0^", [130, 0, 380, 52], 30, data=[f"NAME [ FULL_NAME ] PAUSE_MENU LINEUP [ {i} ] PROFILE"],
                   align="left"),
                _t("^d0^", [512, 0, 40, 52], 22, color="#c8ccd6", name="bats",
                   data=[f"HAND_STR [ PLAYER_UI BAT_HAND [ PAUSE_MENU LINEUP [ {i} ] ] , 0 ]"]),
                _t("^d0^", [560, 0, 120, 52], 22, data=[f"LINEUP_STAT [ {i} ]"], align="right", color="#c8ccd6"),
            ], "at": [24, 124 + 70 * i, 680, 52], "name": f"batter {i + 1}"}
            for i in range(LINEUP_ROWS)
        ]},
    "Inning Break Card": {
        "name": "SMM_InningBreakCard", "replaces": "PresFSDueUp", "size": [900, 420], "x": 510, "y": 560,
        "pieces": [
            {"box": [0, 0, 900, 420], "color": "#10131a", "opacity": 92, "name": "card"},
            _t("DUE UP", [24, 210, 300, 40], 30, align="left", color="#ffc83d", name="due up title"),
        ] + [
            _t(str(inn + 1), [150 + 52 * inn, 16, 48, 30], 20, color="#c8ccd6",
               name=f"inning {inn + 1}") for inn in range(9)
        ] + [
            {"group": [
                _t("^d0^", [0, 0, 120, 40], 28, data=[f"{side}_TEAM TEAM_PROF SHORT_NAME"], align="left"),
            ] + [
                _t("^d0^", [126 + 52 * inn, 0, 48, 40], 26, data=[f"BoxScore INNING_VAL [ {t} , {inn} ]"])
                for inn in range(9)
            ] + [
                _t("^d0^", [604, 0, 70, 40], 28, data=[f"BoxScore RUNS [ {t} ]"], color="#ffc83d"),
                _t("^d0^", [680, 0, 70, 40], 26, data=[f"BoxScore HITS [ {t} ]"]),
                _t("^d0^", [756, 0, 70, 40], 26, data=[f"BoxScore ERRORS [ {t} ]"]),
            ], "at": [24, 56 + 60 * t, 852, 40], "name": f"{side.lower()} line"}
            for t, side in ((0, "AWAY"), (1, "HOME"))
        ] + [
            _t("R          H          E", [628, 16, 230, 30], 20, color="#c8ccd6", name="R H E"),
        ] + [
            {"group": [
                _t("^d0^", [0, 0, 90, 40], 24, data=[f"POS_STR [ PLAYER_UI POSITION [ DUEUP PLAYER [ {i} ] ] ]"],
                   align="left", color="#c8ccd6"),
                _t("^d0^", [96, 0, 460, 40], 28, data=[f"NAME [ FULL_NAME ] DUEUP PLAYER [ {i} ] PROFILE"],
                   align="left"),
                _t("^d0^", [560, 0, 290, 40], 22, data=[f"DUEUP PLAYER_AB_STAT [ {i} ]"], align="right",
                   color="#c8ccd6"),
            ], "at": [24, 260 + 50 * i, 852, 40], "name": f"due up {i + 1}"}
            for i in range(3)
        ]},
}


def blank(name: str = "SMM_New") -> dict:
    """New Blank Design: a plate to start from."""
    return {"name": name, "size": [600, 60], "x": 660, "y": 980, "pieces": [
        {"box": [0, 0, 600, 60], "color": "#15181f", "opacity": 90, "name": "plate"}]}


# ---- data by plain name (the "Add live data" list) ------------------------------------------------------------------
# Queries MTSM's public notes list for a scorebug (SCOREBUG_DATA.md), each with a plain name of our own; "proven"
# ones are answered on the scorebug during play, the rest come from other screens of the game.
DATA: list[tuple[str, str, bool]] = [
    ("Away club", "AWAY_TEAM TEAM_PROF SHORT_NAME", True),
    ("Home club", "HOME_TEAM TEAM_PROF SHORT_NAME", True),
    ("Away score", "SCORER AWAY_SCORE", True),
    ("Home score", "SCORER HOME_SCORE", True),
    ("Inning number", "SCOREBAR INNING_STR [ 0 ]", True),
    ("Inning, like 6TH", "SCOREBAR INNING_STR [ 1 ]", True),
    ("Bottom of the inning (1) or top (0)", "IG IS_BOTTOM", True),
    ("Balls", "IG BALLS", True),
    ("Strikes", "IG STRIKES", True),
    ("Outs", "SCORER OUTS", True),
    ("Runner on first", "SCOREBAR 1ST_BASE_TAB", True),
    ("Runner on second", "SCOREBAR 2ND_BASE_TAB", True),
    ("Runner on third", "SCOREBAR 3RD_BASE_TAB", True),
    ("Pitch clock", "SCORER PITCH_CLOCK", True),
    ("Batter's number", "CURRENT_BATTER PLAYER_NUM", False),
    ("Batter's average", "CURRENT_BATTER SEASON_STATS AVG", False),
    ("Batter's home runs", "CURRENT_BATTER SEASON_STATS HR", False),
    ("Batter's RBIs", "CURRENT_BATTER SEASON_STATS RBI", False),
    ("Batter's hits today", "CURRENT_BATTER GAME_STATS HITS", False),
    ("Batter's at bats today", "CURRENT_BATTER GAME_STATS AT_BATS", False),
    ("Batter's name", "SCOREBAR BATTER_BAR_NAME [ 0 ]", False),
    ("Pitcher's number", "CURRENT_PITCHER PLAYER_NUM", False),
    ("Pitch count", "PITCH_BAT_STATS PITCH_COUNT", False),
    ("Pitch speed", "SCOREBAR SPEED", False),
    ("Exit speed", "SCOREBAR BATTER_BAR_EXIT_VELO", False),
    ("Away hits", "BoxScore HITS [ 0 ]", False),
    ("Home hits", "BoxScore HITS [ 1 ]", False),
    ("Away errors", "BoxScore ERRORS [ 0 ]", False),
    ("Home errors", "BoxScore ERRORS [ 1 ]", False),
    ("Away runs in the 1st", "BoxScore INNING_VAL [ 0 , 0 ]", False),
    ("Home runs in the 1st", "BoxScore INNING_VAL [ 1 , 0 ]", False),
    ("Home run distance", "SCOREBAR HR_DIST", False),
    ("Away team wears City Connect", "TEAM_UI IS_CITY_CONNECT_ACTIVE [ AWAY_TEAM_ID ]", False),
    ("Home team wears City Connect", "TEAM_UI IS_CITY_CONNECT_ACTIVE [ HOME_TEAM_ID ]", False),
    ("Away colour is a light one", "CAP_CLR_BRIGHTNESS_TAB [ AWAY_TEAM_ID ]", False),
    ("Home colour is a light one", "CAP_CLR_BRIGHTNESS_TAB [ HOME_TEAM_ID ]", False),
    ("Batter in lineup spot 1 (cards)", "NAME [ FULL_NAME ] PAUSE_MENU LINEUP [ 0 ] PROFILE", False),
    ("First batter due up (cards)", "NAME [ FULL_NAME ] DUEUP PLAYER [ 0 ] PROFILE", False),
]
