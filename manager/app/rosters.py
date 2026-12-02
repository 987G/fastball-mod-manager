"""Roster files from mods ("format": "modtheshow-roster", as Mod the Show Manager writes them) carried out on the
game's roster databases.

A roster file is JSON: a list of teams, each with an optional rename, an optional "replace" (everyone the entry
does not name goes to free agency) and a list of players to put on the team. A listed player is found by id or by
name; a player the game does not have takes over a spare player record with a built face. All roster files of
all mods run one after another on one League made from ROSTERS.BIN and PLAYERS.BIN; afterwards every field they
changed is copied into the six roster databases (write_into).

These keys are the manager's own (Mod the Show Manager ignores keys it does not know): "lineup": "auto" on a
team, or the team named in "auto_lineup" (a list beside "teams", carried out last), makes its lineups again;
"free_agents", a list of player entries beside "teams", sets
each one's values and makes him a free agent; "arcade" beside "teams" sets rating groups, the overall, the bat
and the head and body sizes of every player (or the MLB teams' only) before the file's teams. "match":
{"first", "last", "from"} on a player entry says who he must be: with an id, only that record and only while
it keeps that last name and first initial (same_man; a whole-file roster mod puts new people in old records and
keeps their ids, and a namesake elsewhere is someone else); without one, that name. A player not found is skipped (one sentence per
file, naming the "from" mods), never made from a spare. The ROSTERS screen writes it on every player it changes,
so its edits follow the man, not the record.

The manager never turns a mod away for what its roster file says: a value it cannot use is cut, clamped or
skipped the way Mod the Show Manager handles it, and a note in one plain sentence says so (League.notes,
check_doc). Only base files that cannot be read stop Play.

Written from a specification of the roster file format and its behaviour (no third-party code).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import le90

FORMAT = "modtheshow-roster"
_FOLDER = "FRONTEND/STATS/"
ROSTERS = _FOLDER + "ROSTERS.BIN"
PLAYERS = _FOLDER + "PLAYERS.BIN"
ROSTER_FILES = tuple(_FOLDER + name + ".BIN" for name in
                     ("ROSTERS", "ROSTERS_LIVE", "ROSTERS_INJ", "PLAYERS", "PLAYERS_LIVE", "PLAYERS_INJ"))


MISSING_NOTE = "not in the rosters now"   # a "match" entry the league does not have (see _say_missing)


def same_man(first: str, last: str, other_first: str, other_last: str) -> bool:
    """Whether a record still holds the man an entry names: the same last name and first initial ("Mike" ->
    "Michael" is him, another Smith is not). In Clubhouse 2.1 against 1.0.20 none of the 315 records that hold
    someone new shares both with the man it held."""
    return (last.strip().lower() == other_last.strip().lower()
            and first.strip().lower()[:1] == other_first.strip().lower()[:1])


class RecipeError(ValueError):
    """A roster file that can't be read as JSON. The text follows "its roster file <name>"."""


# ---- the game's numbers --------------------------------------------------------------------------------------------
FREE_AGENT = 255
SLOT_COUNT = 95
PITCHER_SLOTS = range(0, 30)
HITTER_SLOTS = range(30, 95)
BULLPEN = range(6, 30)
LAST_HEADLINER = 5           # slots 0-4 starters, 5 closer
FIRST_SPARE_TEAM = 65        # Double-A and below may give up players
NOBODY = 255                 # an empty lineup spot
PITCHER_CAP, HITTER_CAP = len(PITCHER_SLOTS), len(HITTER_SLOTS)

POSITION_WORDS = {"P": 0, "SP": 0, "RP": 0, "CP": 0, "C": 1, "1B": 2, "2B": 3, "3B": 4, "SS": 5,
                  "LF": 6, "CF": 7, "RF": 8, "OF": 7, "IF": 5, "DH": 2}

# (bit where it starts, bits) inside UNSIGNED_PACK
PACKED = {"height": (9, 7), "bats": (23, 2), "jersey": (128, 7), "jersey2": (135, 7)}
THROWS_BIT = 30              # inside SIGNED_PACK; byte 0 of it is the team
HANDS = {"R": 0, "L": 1, "S": 2}

RATING_FIELDS = {
    "RANK": "Overall", "POTENTIAL": "Potential", "CONTACT_LEFT": "Contact vs L", "CONTACT_RIGHT": "Contact vs R",
    "POWER_LEFT": "Power vs L", "POWER_RIGHT": "Power vs R", "PLATE_VISION": "Vision",
    "PLATE_DISCIPLINE": "Discipline", "BATTING_CLUTCH": "Clutch", "BUNTING_ABILITY": "Bunting", "SPEED": "Speed",
    "BASE_STEALING": "Stealing", "ARM_STRENGTH": "Arm Strength", "ARM_ACCURACY": "Arm Accuracy",
    "FIELDING_ABILITY": "Fielding", "REACTION_TIME": "Reaction", "DURABILITY": "Durability",
    "BLOCKING": "Blocking", "STAMINA": "Stamina", "PITCHING_CLUTCH": "Pitching Clutch", "HITS_PER_BF": "H per 9",
    "HR_PER_BF": "HR per 9", "K_PER_BF_RIGHT": "K per 9", "BB_PER_BF": "BB per 9"}
GEAR_FIELDS = {
    "BAT": "Bat", "BAT_GRIP": "Bat Grip", "BATTING_GLOVES": "Batting Gloves", "GLOVE": "Glove", "SHOES": "Cleats",
    "ELBOW_GUARD": "Elbow Guard", "SHIN_GUARD": "Shin Guard", "WRIST_BRACES": "Wrist Guard",
    "COMP_SLEEVES": "Sleeve", "GLASSES": "Eyewear", "CATCHER_MASK": "Catcher Mask",
    "CHEST_PROTECTOR": "Chest Protector", "CATCHER_SHN_GRD": "Leg Guards"}
RATING_TOP = 125
SIZE_TOP = 255
MLB_TEAMS = 30               # teams 0-29

# Arcade Rosters: rating groups and the sizes of the looks table
RATING_GROUPS = {
    "hitting": ("CONTACT_LEFT", "CONTACT_RIGHT", "POWER_LEFT", "POWER_RIGHT", "PLATE_VISION", "PLATE_DISCIPLINE",
                "BATTING_CLUTCH", "BUNTING_ABILITY"),
    "pitching": ("STAMINA", "PITCHING_CLUTCH", "HITS_PER_BF", "HR_PER_BF", "K_PER_BF_RIGHT", "BB_PER_BF"),
    "fielding": ("ARM_STRENGTH", "ARM_ACCURACY", "FIELDING_ABILITY", "REACTION_TIME", "BLOCKING"),
    "running": ("SPEED", "BASE_STEALING")}
BODY_FIELDS = {"HEAD_SCALE": "Head size", "NECK_SCALE": "Neck", "SHOULDERS_SCALE": "Shoulders",
               "SLEEVES_SCALE": "Sleeves", "SPINE_SCALE": "Spine", "COLLARBONE_SCALE": "Collarbone",
               "HIPS_SCALE": "Hips", "THIGHS_SCALE": "Thighs", "GLUTES_SCALE": "Glutes", "ARMS_SCALE": "Arms",
               "WEIGHT_ADJUST": "Weight"}
BODY_PARTS = {"neck": "NECK_SCALE", "shoulders": "SHOULDERS_SCALE", "sleeves": "SLEEVES_SCALE",
              "spine": "SPINE_SCALE", "collarbone": "COLLARBONE_SCALE", "hips": "HIPS_SCALE",
              "thighs": "THIGHS_SCALE", "glutes": "GLUTES_SCALE", "arms": "ARMS_SCALE", "weight": "WEIGHT_ADJUST"}
OVERALL_TOP = 255
# The face builder's sliders (D_PLAYER_APP APPEAR_VALUES): head size at 0x22 (then head width, height), 0-100 on a
# built face (33 usual), 255 on a scanned one (the game's appearance keys list, f_70017c690c: HEAD_SIZE = 0x22).
HEAD_SLIDER, HEAD_SLIDER_TOP, SCANNED_SLIDER = 0x22, 100, 255
NUMBER_TOP = 99
SHORTEST, TALLEST = 60, 90

# The field sizes of the 1.0.20 databases, for checks made without the game's files (check_doc).
_GAME_TEXT = {"CITY_NAME": 20, "TEAM_NAME": 20, "SHORT_NAME": 5, "FIRST_NAME": 16, "LAST_NAME": 16}
_GAME_GEAR = {name: (2 if name == "BAT" else 1) for name in GEAR_FIELDS}

# Lineup refill: the fielding spots in the order they are chosen, and the positions each accepts, best first.
_FILL_ORDER = (1, 5, 7, 3, 4, 2, 8, 6)        # C, SS, CF, 2B, 3B, 1B, RF, LF
_ACCEPTS = {1: (1,), 2: (2, 4, 3), 3: (3, 5, 4), 4: (4, 5, 3, 2), 5: (5, 3, 4), 6: (6, 8, 7), 7: (7, 6, 8),
            8: (8, 6, 7)}
_DH_SPOT = 9


def _key(text: str) -> str:
    """A rating or gear name boiled down: lower case, anything else between words one underscore."""
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _lookup(fields: dict[str, str]) -> dict[str, str]:
    out = {}
    for name, label in fields.items():
        out[_key(label)] = name
        out[name.lower()] = name
    return out


_RATING_KEYS = _lookup(RATING_FIELDS)
_GEAR_KEYS = _lookup(GEAR_FIELDS)


# ---- reading values ------------------------------------------------------------------------------------------------
_DIGITS = re.compile(r"[0-9]+")
_WHOLE_TEXT = re.compile(r"\s*-?[0-9]+\s*")


def _whole(value) -> int | None:
    """A whole number from JSON: an integer, a float with nothing after the point, or digit text."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str) and _WHOLE_TEXT.fullmatch(value):
        try:
            return int(value)
        except ValueError:   # more digits than Python turns into a number
            return None
    return None


def height(value) -> int | None:
    """Inches from a number or from text such as "6'2", "6-2", "74" or "6"; None when it can't be read."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return int(value)
        except (ValueError, OverflowError):
            return None
    if not isinstance(value, str):
        return None
    try:
        runs = [int(run) for run in _DIGITS.findall(value)[:2]]
    except ValueError:
        return None
    if not runs:
        return None
    if len(runs) == 1:
        return runs[0] if runs[0] > 11 else runs[0] * 12
    return runs[0] * 12 + runs[1]


def _shown(value) -> str:
    """A value from the file as it reads in a note."""
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            text = str(value)
    return text if len(text) <= 40 else text[:37] + "..."


def _team_text(value) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else str(value)
    return None


def _fit_text(text: str, limit: int) -> tuple[str, bool, bool]:
    """(text the game can hold, whether letters became "?", whether it was cut to `limit` letters)."""
    fixed = "".join(ch if 32 <= ord(ch) <= 255 else "?" for ch in text)
    return fixed[:limit], fixed != text, len(fixed) > limit


def load(path) -> object:
    """A roster file's JSON (a byte-order mark at the start is fine). RecipeError when it is not UTF-8 text or
    not JSON; OSError when it can't be opened."""
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise RecipeError("is not text the manager can read (it should be saved as UTF-8)") from None
    try:
        return json.loads(text)
    except json.JSONDecodeError as err:
        raise RecipeError(f"is not readable JSON (line {err.lineno}, column {err.colno})") from None
    except (RecursionError, ValueError):
        raise RecipeError("is not readable JSON") from None


# ---- a roster file, checked ----------------------------------------------------------------------------------------
@dataclass
class _Wish:
    """One player entry that passed the checks: what it asks for, cleaned."""
    who: str                       # the player as the notes name him
    id: int | None = None
    first: str | None = None
    last: str | None = None
    pos: int | None = None
    number: int | None = None
    bats: int | None = None
    throws: int | None = None
    height: int | None = None
    overall: int | None = None
    ratings: dict = field(default_factory=dict)
    gear: dict = field(default_factory=dict)
    like: str | None = None
    known: tuple[str, str] | None = None   # "match" (ours): who he must be; never made from a spare
    known_from: str | None = None          # "match" "from": the mod that gave him that name (for the skip note)


@dataclass
class _TeamWish:
    wanted: str                    # the team as written
    rename: dict                   # field name -> new text
    replace: bool
    listed: int                    # player entries in the file, skipped ones too
    wishes: list
    auto_lineup: bool = False      # "lineup": "auto" (ours)


@dataclass
class _Arcade:
    """The "arcade" settings that passed the checks (ours)."""
    mlb_only: bool = False
    groups: dict = field(default_factory=dict)     # rating group -> value (hitting: position players only,
                                                   # pitching: pitchers only, fielding and running: everyone)
    ratings: dict = field(default_factory=dict)    # "RANK" -> the overall, for everyone
    gear: dict = field(default_factory=dict)       # "BAT" -> style
    looks: dict = field(default_factory=dict)      # looks field -> size
    head_size: int | None = None                   # the face builder's head size slider (0-100), built faces only


class _Checker:
    """Reads a parsed roster file into _TeamWish rows; everything it can't use becomes a note through `say`."""

    def __init__(self, say, text_limit, gear_top):
        self.say = say
        self.text_limit = text_limit   # field name -> letters it holds
        self.gear_top = gear_top       # gear field -> largest item number, None when the game can't tell
        self.free: list[_Wish] = []    # "free_agents" (ours)
        self.auto: list[str] = []      # "auto_lineup": teams whose lineups are made again (ours)
        self.arcade: _Arcade | None = None   # "arcade" (ours)

    def doc(self, doc) -> list[_TeamWish] | None:
        if not isinstance(doc, dict) or not isinstance(doc.get("teams"), list):
            self.say('this is not a roster file the manager can use (it needs a "teams" list), so it was skipped')
            return None
        self.arcade = self.arcade_settings(doc.get("arcade"))
        out = []
        for n, entry in enumerate(doc["teams"], 1):
            row = self.team(n, entry)
            if row is not None:
                out.append(row)
        free = doc.get("free_agents")
        if free is not None and not isinstance(free, list):
            self.say("the free agents are not given as a list, so they were skipped")
        elif free:
            self.free = [w for k, raw in enumerate(free, 1)
                         if (w := self.player("", k, raw, where="among the free agents")) is not None]
        auto = doc.get("auto_lineup")
        if auto is not None and not isinstance(auto, list):
            self.say("the teams for new lineups are not given as a list, so they were skipped")
        elif auto:
            self.auto = [t for t in (_team_text(x) for x in auto) if t is not None and t.strip()]
        return out

    def _arcade_number(self, key, value, top: int, rule: str) -> int | None:
        got = _whole(value)
        if got is None:
            self.say(f"the arcade {key} {_shown(value)} is not a whole number, so it was left out")
            return None
        fixed = min(max(got, 0), top)
        if fixed != got:
            self.say(f"the arcade {key} {got} was set to {fixed} ({rule})")
        return fixed

    def arcade_settings(self, raw) -> _Arcade | None:
        """The "arcade" block: rating groups and the overall 0-125, a bat style, head and body sizes 0-255."""
        if raw is None:
            return None
        if not isinstance(raw, dict):
            self.say("the arcade settings are not in the form the manager reads, so they were left out")
            return None
        out = _Arcade()
        teams = raw.get("teams")
        if teams is not None:
            word = teams.strip().lower() if isinstance(teams, str) else None
            if word not in ("mlb", "all"):
                self.say(f'the arcade teams "{_shown(teams)}" are not "mlb" or "all", so every team was used')
            out.mlb_only = word == "mlb"
        rating_rule, size_rule = f"ratings go from 0 to {RATING_TOP}", f"sizes go from 0 to {SIZE_TOP}"
        ratings = raw.get("ratings")
        if ratings is not None and not isinstance(ratings, dict):
            self.say("the arcade ratings are not in the form the manager reads, so they were left out")
        elif ratings:
            for key, value in ratings.items():
                word = str(key).strip().lower()
                if word not in RATING_GROUPS:
                    self.say(f'the arcade settings have a rating group called "{key}", which the manager does '
                             "not know, so it was left out")
                    continue
                got = self._arcade_number(key, value, RATING_TOP, rating_rule)
                if got is not None:
                    out.groups[word] = got
        if raw.get("overall") is not None:
            got = self._arcade_number("overall", raw["overall"], RATING_TOP, rating_rule)
            if got is not None:
                out.ratings["RANK"] = got
        if raw.get("bat") is not None:
            top = self.gear_top("BAT")
            got = self._arcade_number("bat", raw["bat"], top if top is not None else 0xFFFF,
                                      "bat numbers go no higher")
            if got is not None:
                out.gear["BAT"] = got
        if raw.get("head") is not None:
            got = self._arcade_number("head", raw["head"], SIZE_TOP, size_rule)
            if got is not None:
                out.looks["HEAD_SCALE"] = got
        if raw.get("head_size") is not None:
            out.head_size = self._arcade_number("head size", raw["head_size"], HEAD_SLIDER_TOP,
                                                f"the head size slider goes from 0 to {HEAD_SLIDER_TOP}")
        body = raw.get("body")
        if body is not None and not isinstance(body, dict):
            self.say("the arcade body sizes are not in the form the manager reads, so they were left out")
        elif body:
            for key, value in body.items():
                name = BODY_PARTS.get(str(key).strip().lower())
                if name is None:
                    self.say(f'the arcade settings have a body part called "{key}", which the game does not '
                             "have, so it was left out")
                    continue
                got = self._arcade_number(key, value, SIZE_TOP, size_rule)
                if got is not None:
                    out.looks[name] = got
        return out

    def team(self, n: int, entry) -> _TeamWish | None:
        if not isinstance(entry, dict):
            self.say(f"team entry {n} is not in the form the manager reads, so it was skipped")
            return None
        wanted = _team_text(entry.get("team"))
        if wanted is None or not wanted.strip():
            self.say(f"team entry {n} does not say which team it is for, so it was skipped")
            return None
        players = entry.get("players")
        if players is None:
            players = []
        if not isinstance(players, list):
            self.say(f'the players of team "{wanted}" are not given as a list, so that team entry was skipped')
            return None
        rename = self.rename(wanted, entry.get("rename"))
        wishes = [w for k, raw in enumerate(players, 1) if (w := self.player(wanted, k, raw)) is not None]
        lineup = entry.get("lineup")
        auto = isinstance(lineup, str) and lineup.strip().lower() == "auto"
        if lineup is not None and not auto:
            self.say(f'the lineup of team "{wanted}" is not "auto", so the lineups were left as they were')
        return _TeamWish(wanted, rename, bool(entry.get("replace")), len(players), wishes, auto)

    def rename(self, team: str, raw) -> dict:
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            self.say(f'the rename of team "{team}" is not in the form the manager reads, so the team kept its names')
            return {}
        out = {}
        for key, name, what in (("city", "CITY_NAME", "city name"), ("name", "TEAM_NAME", "team name"),
                                ("short", "SHORT_NAME", "short name")):
            if key not in raw or raw[key] is None:
                continue
            value = raw[key]
            if not isinstance(value, str):
                self.say(f'the new {what} of team "{team}" is not text, so it was left as it was')
                continue
            if not value.strip():
                self.say(f'the new {what} of team "{team}" is empty, so it was left as it was')
                continue
            limit = self.text_limit[name]
            text, swapped, cut = _fit_text(value.strip(), limit)
            if swapped:
                self.say(f'the new {what} of team "{team}" had letters the game can\'t show, which became "?"')
            if cut:
                self.say(f'the new {what} of team "{team}" was cut to {limit} letters')
            out[name] = text
        return out

    def player(self, team: str, n: int, raw, where: str | None = None) -> _Wish | None:
        """One player entry; `where` ("among the free agents") stands in for the team in the notes."""
        entry = f"free agent entry {n}" if where else f'player entry {n} of team "{team}"'
        if not isinstance(raw, dict):
            self.say(f"{entry} is not in the form the manager reads, so it was skipped")
            return None
        names = {}
        for key, name in (("first", "FIRST_NAME"), ("last", "LAST_NAME")):
            value = raw.get(key)
            if value is not None and not isinstance(value, str):
                self.say(f"{entry} has a {key} name that is not text, so it was skipped")
                return None
            names[key] = value
        written = " ".join(v for v in (names["first"], names["last"]) if v).strip()
        w = _Wish(who=written or f"player entry {n}")
        where = where or f'in team "{team}"'
        say = lambda text: self.say(f"{where}, {text}")   # noqa: E731
        for key, name in (("first", "FIRST_NAME"), ("last", "LAST_NAME")):
            if names[key] is None:
                continue
            limit = self.text_limit[name]
            text, swapped, cut = _fit_text(names[key], limit)
            if swapped:
                say(f'{w.who}\'s {key} name had letters the game can\'t show, which became "?"')
            if cut:
                say(f"{w.who}'s {key} name was cut to {limit} letters")
            setattr(w, key, text)

        match = raw.get("match")
        if match is not None:
            if isinstance(match, dict) and isinstance(match.get("first"), str) and isinstance(match.get("last"), str):
                w.known = (match["first"], match["last"])
                if isinstance(match.get("from"), str) and match["from"].strip():
                    w.known_from = match["from"].strip()
                if not written:
                    w.who = f'{match["first"]} {match["last"]}'.strip()
            else:
                say(f"{w.who}'s match is not in the form the manager reads, so he was found as usual")

        if raw.get("id") is not None:
            w.id = _whole(raw["id"])
            if w.id is None:
                say(f"{w.who}'s id {_shown(raw['id'])} is not a whole number, so he was matched by name")

        if raw.get("pos") is not None:
            w.pos = self.position(raw["pos"])
            if w.pos is None:
                say(f"{w.who}'s position {_shown(raw['pos'])} is not one the game has, so he was skipped")
                return None

        if raw.get("number") is not None:
            number = _whole(raw["number"])
            if number is None:
                say(f"{w.who}'s number {_shown(raw['number'])} is not a whole number, so he was skipped")
                return None
            w.number = min(max(number, 0), NUMBER_TOP)
            if w.number != number:
                say(f"{w.who}'s number {number} was set to {w.number} (numbers go from 0 to {NUMBER_TOP})")

        if raw.get("bats") is not None:
            text = raw["bats"].strip().upper() if isinstance(raw["bats"], str) else ""
            if not text or text[0] not in HANDS:
                say(f"{w.who} bats {_shown(raw['bats'])}, which is not R, L or S, so he was skipped")
                return None
            w.bats = HANDS[text[0]]

        if raw.get("throws") is not None:
            value = raw["throws"]
            w.throws = 1 if isinstance(value, str) and value.strip()[:1] in ("L", "l") else 0

        if raw.get("height") is not None:
            inches = height(raw["height"])
            if inches is None:
                say(f"{w.who}'s height {_shown(raw['height'])} can't be read, so he was skipped")
                return None
            w.height = min(max(inches, SHORTEST), TALLEST)
            if w.height != inches:
                say(f"{w.who}'s height of {inches} inches was set to {w.height} "
                    f"(heights go from {SHORTEST} to {TALLEST} inches)")

        if raw.get("overall") is not None:
            overall = _whole(raw["overall"])
            if overall is None:
                say(f"{w.who}'s overall {_shown(raw['overall'])} is not a whole number, so it was left as it was")
            else:
                w.overall = min(max(overall, 0), OVERALL_TOP)
                if w.overall != overall:
                    say(f"{w.who}'s overall {overall} was set to {w.overall} (it goes from 0 to {OVERALL_TOP})")

        w.ratings = self.block(w.who, say, raw.get("ratings"), "ratings", "rating", _RATING_KEYS,
                               lambda name: RATING_TOP, "ratings go from 0 to {top}")
        w.gear = self.block(w.who, say, raw.get("gear"), "gear", "gear slot", _GEAR_KEYS, self.gear_top,
                            "item numbers in that slot go from 0 to {top}")

        if raw.get("like") is not None:
            if isinstance(raw["like"], str):
                w.like = raw["like"]
            else:
                say(f"{w.who}'s look-alike {_shown(raw['like'])} is not a name, so his look was left as it was")
        return w

    @staticmethod
    def position(value) -> int | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, str):
            word = value.strip().upper()
            if word in POSITION_WORDS:
                return POSITION_WORDS[word]
        code = _whole(value)
        return code if code is not None and 0 <= code <= 8 else None

    def block(self, who, say, raw, plural, what, keys, top_of, rule) -> dict:
        """Ratings or gear: field name -> value, each clamped to what its field takes."""
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            say(f"{who}'s {plural} are not in the form the manager reads, so they were left as they were")
            return {}
        out = {}
        for key, value in raw.items():
            name = keys.get(_key(str(key)))
            if name is None:
                say(f'{who} has a {what} called "{key}", which the game does not have, so it was left out')
                continue
            number = _whole(value)
            if number is None:
                say(f"{who}'s {key} {_shown(value)} is not a whole number, so it was left out")
                continue
            top = top_of(name)
            if top is not None:
                fixed = min(max(number, 0), top)
                if fixed != number:
                    say(f"{who}'s {key} {number} was set to {fixed} ({rule.format(top=top)})")
                number = fixed
            out[name] = number
        return out


def _sentence(file_name: str, text: str) -> str:
    if file_name:
        return f"{file_name}: {text}."
    return text[:1].upper() + text[1:] + "."


def _game_gear_top(name: str) -> int:
    return (1 << (8 * _GAME_GEAR[name])) - 1


def check_doc(doc, name: str = "") -> list[str]:
    """The notes a roster file gets before it meets the game (bad values, cut names, unknown keys), one sentence
    each, starting with `name` when it is given. The field sizes are the game's own."""
    notes: list[str] = []
    limits = {k: v - 1 for k, v in _GAME_TEXT.items()}
    _Checker(lambda text: notes.append(_sentence(name, text)), limits, _game_gear_top).doc(doc)
    return notes


# ---- SHOW CHANGES helpers -----------------------------------------------------------------------------------------
def summary(doc) -> list[dict]:
    """For each team entry: the team as written, how many players it lists and whether it replaces the team."""
    if not isinstance(doc, dict) or not isinstance(doc.get("teams"), list):
        return []
    out = []
    for entry in doc["teams"]:
        if not isinstance(entry, dict):
            continue
        players = entry.get("players")
        out.append({"team": _team_text(entry.get("team")) or "",
                    "players": len(players) if isinstance(players, list) else 0,
                    "replace": bool(entry.get("replace"))})
    return out


def _full_name(city: str, name: str) -> str:
    return name.strip() if city == name else f"{city} {name}".strip()


def _match_team(names: list[list[str]], wanted) -> int | None:
    """The index of the first team (city, name, short) whose full name, name or short name is `wanted`; else a
    team number written as digits; else None."""
    text = _team_text(wanted)
    if text is None:
        return None
    text = text.strip().lower()
    if not text:
        return None
    for index, (city, name, short) in enumerate(names):
        if text in (_full_name(city, name).lower(), name.lower(), short.lower()):
            return index
    if re.fullmatch(r"[0-9]+", text) and int(text) < len(names):
        return int(text)
    return None


def team_keys(rosters: bytes | None, docs: list) -> list[list[str]]:
    """For each roster file (None: one that could not be loaded), one key per team entry: "#<index>" for a team
    the given ROSTERS.BIN has (earlier renames counted), else the name as written in lower case."""
    names = None
    if rosters is not None:
        try:
            db = le90.Database(rosters)
            schema = db.schemas["D_TEAM_PROF"]
            sizes = {f: schema.field(f).size for f in ("CITY_NAME", "TEAM_NAME", "SHORT_NAME")}
            names = [[db.text(r, "CITY_NAME"), db.text(r, "TEAM_NAME"), db.text(r, "SHORT_NAME")]
                     for r in db.tables["D_TEAM_PROF"]]
        except (le90.Le90Error, KeyError):
            names = None
    out = []
    for doc in docs:
        if doc is None:
            out.append([])
            continue
        keys = []
        entries = [e for e in doc["teams"] if isinstance(e, dict)] if summary(doc) else []
        for row, entry in zip(summary(doc), entries):
            index = _match_team(names, entry.get("team")) if names is not None else None
            if index is None:
                keys.append(row["team"].strip().lower())
                continue
            keys.append(f"#{index}")
            rename = entry.get("rename")
            if isinstance(rename, dict):
                for key, column, fname in (("city", 0, "CITY_NAME"), ("name", 1, "TEAM_NAME"),
                                           ("short", 2, "SHORT_NAME")):
                    value = rename.get(key)
                    if isinstance(value, str) and value.strip():
                        names[index][column] = _fit_text(value.strip(), max(sizes[fname] - 1, 0))[0]
        out.append(keys)
    return out


# ---- the league ----------------------------------------------------------------------------------------------------
class Team:
    __slots__ = ("index", "city", "name", "short")

    def __init__(self, index: int, city: str, name: str, short: str):
        self.index, self.city, self.name, self.short = index, city, name, short

    @property
    def full(self) -> str:
        return _full_name(self.city, self.name)


class Player:
    """A view of one player record; every value is read from the database when asked for."""
    __slots__ = ("_lg", "i", "rec")

    def __init__(self, league: "League", i: int, rec):
        self._lg, self.i, self.rec = league, i, rec

    @property
    def id(self) -> int:
        return self._lg.pdb.int(self.rec, "PLAYER_ID")

    @property
    def first(self) -> str:
        return self._lg.pdb.text(self.rec, "FIRST_NAME")

    @property
    def last(self) -> str:
        return self._lg.pdb.text(self.rec, "LAST_NAME")

    @property
    def name(self) -> str:
        return f"{self.first} {self.last}".strip()

    @property
    def pos(self) -> int:
        return self._lg.pdb.int(self.rec, "POSITION")

    @property
    def pitcher(self) -> bool:
        return self.pos == 0

    @property
    def team(self) -> int:
        return self._lg.pdb.get(self.rec, "SIGNED_PACK")[0]

    @property
    def built_face(self) -> bool:
        looks = self._lg._looks
        if looks is None or "HEAD_SHAPE" not in looks[0].schema.by_name:
            return False
        return self._lg.pdb.int(looks[self.i], "HEAD_SHAPE") > 0

    def bits(self, key: str) -> int:
        if key == "throws":
            return (self._lg.pdb.int(self.rec, "SIGNED_PACK") >> THROWS_BIT) & 1
        start, width = PACKED[key]
        return (self._lg.pdb.int(self.rec, "UNSIGNED_PACK") >> start) & ((1 << width) - 1)

    def _side(self, rows, name: str) -> int:
        if rows is None or name not in rows[0].schema.by_name:
            return 0
        return self._lg.pdb.int(rows[self.i], name)

    def rating(self, name: str) -> int:
        return self._side(self._lg._ratings, name)

    def gear(self, name: str) -> int:
        return self._side(self._lg._gear, name)


class Roster:
    """A team's 95 slots and its lineups, as the league holds them now."""

    def __init__(self, slots: list[int], lineups: list[tuple[bytearray, bytearray]]):
        self.slots = slots
        self.lineups = lineups
        # how each lineup was when the league was read: in use at all, and with a designated hitter
        self.in_use = [any(b != NOBODY for b in spots) for spots, _order in lineups]
        self.with_dh = [used and spots[_DH_SPOT] != NOBODY for used, (spots, _o) in zip(self.in_use, lineups)]

    def _empty(self, slot: int) -> bool:
        return slot >= SLOT_COUNT or self.slots[slot] == 0

    def holes(self) -> bool:
        """Whether a lineup in use has a fielding spot (or the pitcher) with nobody in it."""
        return any(used and any(self._empty(spots[k]) for k in range(_DH_SPOT))
                   for used, (spots, _order) in zip(self.in_use, self.lineups))


def _u32s(raw: bytes) -> list[int]:
    return [int.from_bytes(raw[k:k + 4], "little") for k in range(0, len(raw), 4)]


class League:
    """ROSTERS.BIN and PLAYERS.BIN read together; roster files are carried out on it with apply_doc."""

    def __init__(self, rosters: bytes, players: bytes):
        self.rdb = self._open(rosters, "ROSTERS.BIN")
        self.pdb = self._open(players, "PLAYERS.BIN")
        self._players_before = bytes(players)
        self.notes: list[str] = []
        self._changed: dict[tuple, None] = {}
        self._recent: set[tuple[str, int]] = set()   # (kind, index) the roster file being carried out changed
        self._check_tables()
        rdb, pdb = self.rdb, self.pdb
        self._team_rows = rdb.tables["D_TEAM_PROF"]
        self._helpers = rdb.tables["D_ROSTER_HLPR"]
        self._profs = pdb.tables["PLR_PROFS"]
        self.teams = [Team(k, rdb.text(r, "CITY_NAME"), rdb.text(r, "TEAM_NAME"), rdb.text(r, "SHORT_NAME"))
                      for k, r in enumerate(self._team_rows)]
        self.players = [Player(self, k, r) for k, r in enumerate(self._profs)]
        self._ratings = self._side_table("PLR_ATT")
        self._gear = self._side_table("D_PLAYER_ACC")
        self._looks = self._side_table("D_PLAYER_APP")
        self._rosters = [self._read_roster(k) for k in range(len(self.teams))]
        self._check_rosters()
        self._file = ""
        self._said: set = set()
        self._by_name: dict[tuple[str, str], int] = {}
        self._by_id: dict[int, int] = {}
        self._reserved: set[int] = set()
        self._spares: list[int] | None = None
        self._missing: list[tuple[str, str | None]] = []

    # ---- reading and checking the two files ------------------------------------------------------------------------
    @staticmethod
    def _open(data: bytes, what: str) -> le90.Database:
        try:
            return le90.Database(data)
        except le90.Le90Error as err:
            raise le90.Le90Error(f"{what}: {err}") from None

    def _check_tables(self) -> None:
        def need(db, file_name, table, fields=()):
            if table not in db.tables:
                raise le90.Le90Error(f"{file_name} has no {table} table")
            schema = db.schemas[table]
            for name, at_least in fields:
                f = schema.by_name.get(name)
                if f is None:
                    raise le90.Le90Error(f"the {table} table of {file_name} has no {name} field")
                if f.size < at_least:
                    raise le90.Le90Error(f"the {name} field of {file_name} is smaller than the game's")
        need(self.rdb, "ROSTERS.BIN", "D_TEAM_PROF", (("CITY_NAME", 0), ("TEAM_NAME", 0), ("SHORT_NAME", 0)))
        need(self.rdb, "ROSTERS.BIN", "D_ROSTER_HLPR", (("PLAYER_NUMS", 0),))
        need(self.pdb, "PLAYERS.BIN", "PLR_PROFS", (("UNSIGNED_PACK", 18), ("SIGNED_PACK", 4), ("PLAYER_ID", 0),
                                                     ("FIRST_NAME", 0), ("LAST_NAME", 0), ("POSITION", 0)))
        if self.rdb.schemas["D_ROSTER_HLPR"].field("PLAYER_NUMS").size != SLOT_COUNT * 4:
            raise le90.Le90Error("the roster slots in ROSTERS.BIN are not laid out the way the game's are")
        teams = len(self.rdb.tables["D_TEAM_PROF"])
        if teams > FREE_AGENT:
            raise le90.Le90Error("ROSTERS.BIN has more teams than the game can tell apart")
        if len(self.rdb.tables["D_ROSTER_HLPR"]) < teams:
            raise le90.Le90Error("ROSTERS.BIN has fewer roster rows than teams")
        lineup = self.rdb.schemas.get("D_LINEUP")
        if any("D_LINEUP" in h.children for h in self.rdb.tables["D_ROSTER_HLPR"]):
            if (lineup is None or "ROSTER" not in lineup.by_name or "BATTING_ORDER" not in lineup.by_name
                    or lineup.field("ROSTER").size != 10 or lineup.field("BATTING_ORDER").size != 9):
                raise le90.Le90Error("the lineups in ROSTERS.BIN are not laid out the way the game's are")

    def _check_rosters(self) -> None:
        count = len(self.players)
        for helper in self._helpers:
            if any(n > count for n in _u32s(self.rdb.get(helper, "PLAYER_NUMS"))):
                raise le90.Le90Error("a roster in ROSTERS.BIN names a player PLAYERS.BIN does not have")
            kids = helper.children.get("D_LINEUP")
            for lineup in (kids.records if kids else []):
                spots, order = self.rdb.get(lineup, "ROSTER"), self.rdb.get(lineup, "BATTING_ORDER")
                if all(b == NOBODY for b in spots):
                    continue   # unused: whatever it holds is never read
                # the game's own files leave the batting order of some lineups in use all 255
                if any(b != NOBODY and b >= SLOT_COUNT for b in spots) or any(9 < b < 255 for b in order):
                    raise le90.Le90Error("a lineup in ROSTERS.BIN points at a roster slot that does not exist")

    def _side_table(self, name: str):
        rows = self.pdb.tables.get(name)
        return rows if rows is not None and len(rows) == len(self._profs) and rows else None

    def _read_roster(self, k: int) -> Roster:
        helper = self._helpers[k]
        kids = helper.children.get("D_LINEUP")
        lineups = [(bytearray(self.rdb.get(r, "ROSTER")), bytearray(self.rdb.get(r, "BATTING_ORDER")))
                   for r in (kids.records if kids else [])]
        return Roster(_u32s(self.rdb.get(helper, "PLAYER_NUMS")), lineups)

    # ---- notes ---------------------------------------------------------------------------------------------------
    def _say(self, text: str) -> None:
        self.notes.append(_sentence(self._file, text))

    def _say_once(self, key, text: str) -> None:
        if key not in self._said:
            self._said.add(key)
            self._say(text)

    # ---- writing into the league, remembering what changed ---------------------------------------------------------
    def _set(self, db, kind: str, table: str, index: int, rec, name: str, value: bytes,
             child: str | None = None, child_index: int | None = None) -> None:
        if db.get(rec, name) == value:
            return
        db.put(rec, name, value)
        self._changed[(kind, table, index, child, child_index, name)] = None
        self._recent.add((kind, index))

    def _set_player(self, table: str, rows, i: int, name: str, value: bytes) -> None:
        self._set(self.pdb, "P", table, i, rows[i], name, value)

    def _set_number(self, table: str, rows, i: int, name: str, value: int) -> None:
        size = rows[i].schema.field(name).size
        self._set_player(table, rows, i, name, (value & ((1 << (8 * size)) - 1)).to_bytes(size, "little"))

    def _set_text(self, db, kind, table, index, rec, name, text: str) -> None:
        size = rec.schema.field(name).size
        raw = text.encode("latin-1", "replace")[:max(size - 1, 0)]
        self._set(db, kind, table, index, rec, name, raw + b"\0" * (size - len(raw)))

    def _store_roster(self, t: int) -> None:
        roster, helper = self._rosters[t], self._helpers[t]
        raw = b"".join(n.to_bytes(4, "little") for n in roster.slots)
        self._set(self.rdb, "R", "D_ROSTER_HLPR", t, helper, "PLAYER_NUMS", raw)
        kids = helper.children.get("D_LINEUP")
        for k, (spots, order) in enumerate(roster.lineups):
            rec = kids.records[k]
            self._set(self.rdb, "R", "D_ROSTER_HLPR", t, rec, "ROSTER", bytes(spots), "D_LINEUP", k)
            self._set(self.rdb, "R", "D_ROSTER_HLPR", t, rec, "BATTING_ORDER", bytes(order), "D_LINEUP", k)

    def _set_signed(self, p: Player, team: int | None = None, throws: int | None = None) -> None:
        size = p.rec.schema.field("SIGNED_PACK").size
        value = self.pdb.int(p.rec, "SIGNED_PACK")
        if team is not None:
            value = (value & ~0xFF) | team
        if throws is not None:
            value = (value & ~(1 << THROWS_BIT)) | (throws << THROWS_BIT)
        self._set_player("PLR_PROFS", self._profs, p.i, "SIGNED_PACK", value.to_bytes(size, "little"))

    # ---- looking things up -----------------------------------------------------------------------------------------
    def find_team(self, name) -> Team | None:
        index = _match_team([[t.city, t.name, t.short] for t in self.teams], name)
        return None if index is None else self.teams[index]

    def roster_of(self, index: int) -> Roster:
        return self._rosters[index]

    def last_touched(self) -> tuple[set[int], set[int]]:
        """(team indexes, player indexes) whose records the last roster file carried out changed."""
        return ({i for kind, i in self._recent if kind == "R"}, {i for kind, i in self._recent if kind == "P"})

    def _index_players(self) -> None:
        """Name and id lookups as the league stands when a roster file starts."""
        self._by_name, self._by_id = {}, {}
        for p in self.players:
            self._by_name.setdefault((p.first.lower(), p.last.lower()), p.i)
            self._by_id.setdefault(p.id, p.i)

    def _match(self, w: _Wish) -> int | None:
        if w.known is not None:
            key = (w.known[0].lower(), w.known[1].lower())
            if w.id is None:
                return self._by_name.get(key)
            # with an id, only that record, and only while it is still the same man: a real rosters mod puts new
            # people in old records and keeps their ids, and a namesake elsewhere is someone else.
            i = self._by_id.get(w.id)
            if i is not None and same_man(self.players[i].first, self.players[i].last, *w.known):
                return i
            return None
        if w.id is not None and w.id in self._by_id:
            return self._by_id[w.id]
        return self._by_name.get(((w.first or "").lower(), (w.last or "").lower()))

    def _side(self, rows, what: str) -> bool:
        """Whether a ratings, gear or looks table lines up with the players; says so once per file when not."""
        if rows is None:
            self._say_once(("table", what), f"PLAYERS.BIN's {what} do not line up with its players, "
                                            f"so {what} were left as they were")
            return False
        return True

    # ---- spare players ---------------------------------------------------------------------------------------------
    def _spare_order(self) -> list[int]:
        if self._spares is None:
            self._side(self._looks, "looks")
            ranked = []
            for p in self.players:
                if p.i in self._reserved or not p.built_face:
                    continue
                team = p.team
                if team == FREE_AGENT:
                    group = (0, 0)
                elif team >= FIRST_SPARE_TEAM:
                    group = (1, -team)
                else:
                    continue
                ranked.append((group, p.rating("RANK"), p.i))
            ranked.sort()
            self._spares = [i for _group, _rank, i in ranked]
        return self._spares

    def _take_spare(self, pitcher: bool) -> int | None:
        spares = self._spare_order()
        pick = next((i for i in spares if self.players[i].pitcher == pitcher), spares[0] if spares else None)
        if pick is not None:
            spares.remove(pick)
            self._reserved.add(pick)
        return pick

    # ---- slots and lineups -----------------------------------------------------------------------------------------
    def _leave(self, t: int, i: int) -> None:
        """Player index i leaves team t's slots; the bullpen fills a starter's or the closer's place, and every
        lineup spot that pointed at the emptied slot gets someone else (or nobody)."""
        roster = self._rosters[t]
        if i + 1 not in roster.slots:
            return
        gone = roster.slots.index(i + 1)
        roster.slots[gone] = 0
        if gone <= LAST_HEADLINER:
            up = next((k for k in BULLPEN if roster.slots[k]), None)
            if up is not None:
                roster.slots[gone], roster.slots[up] = roster.slots[up], 0
                gone = up
        for spots, order in roster.lineups:
            for spot in range(len(spots)):
                if spots[spot] != gone:
                    continue
                pool = BULLPEN if spot == 0 else HITTER_SLOTS
                sub = next((k for k in pool if roster.slots[k] and k not in spots), None)
                if sub is not None:
                    spots[spot] = sub
                    continue
                spots[spot] = NOBODY
                if spot:
                    for b in range(len(order)):
                        if order[b] == spot:
                            order[b] = 0
        self._store_roster(t)

    def _release(self, p: Player) -> None:
        if p.team < len(self.teams):
            self._leave(p.team, p.i)
        self._set_signed(p, team=FREE_AGENT)

    def _move(self, p: Player, team: Team, w: _Wish) -> None:
        roster = self._rosters[team.index]
        if p.i + 1 not in roster.slots:
            group = PITCHER_SLOTS if p.pitcher else HITTER_SLOTS
            free = next((k for k in group if roster.slots[k] == 0), None)
            if free is None:
                what, cap = ("pitchers", PITCHER_CAP) if p.pitcher else ("position players", HITTER_CAP)
                self._say(f"the {team.full} already have {cap} {what}, so {w.who} stayed where he was")
                return
            roster.slots[free] = p.i + 1
            self._store_roster(team.index)
        if p.team < len(self.teams):
            self._leave(p.team, p.i)
        self._set_signed(p, team=team.index)

    def _bat(self, i: int) -> int:
        p = self.players[i]
        return sum(p.rating(f) for f in ("CONTACT_LEFT", "CONTACT_RIGHT", "POWER_LEFT", "POWER_RIGHT"))

    def _refill(self, team: Team) -> None:
        """Every lineup in use made again from the team's slots: the best player at each position, the best bat
        left as designated hitter, and the batting order by bat."""
        roster = self._rosters[team.index]
        hitters = [k for k in HITTER_SLOTS if roster.slots[k]]
        chosen: dict[int, int] = {}   # spot -> slot
        if roster.slots[0] and hitters:
            for spot in _FILL_ORDER:
                left = [k for k in hitters if k not in chosen.values()]
                if not left:
                    break
                pool = left
                for pos in _ACCEPTS[spot]:
                    fits = [k for k in left if self.players[roster.slots[k] - 1].pos == pos]
                    if fits:
                        pool = fits
                        break
                chosen[spot] = min(pool, key=lambda k: (-self.players[roster.slots[k] - 1].rating("RANK"), k))
        if len(chosen) < len(_FILL_ORDER):
            self._say(f"the {team.full} could not get a full lineup (it needs a starting pitcher and a hitter "
                      "for every position), so their lineups were left as they were")
            return
        bat = {k: self._bat(roster.slots[k] - 1) for k in hitters}
        left = [k for k in hitters if k not in chosen.values()]
        dh = min(left, key=lambda k: (-bat[k], k)) if left else None
        rank = {spot: n for n, spot in enumerate(_FILL_ORDER + (_DH_SPOT,))}
        for used, with_dh, (spots, order) in zip(roster.in_use, roster.with_dh, roster.lineups):
            if not used:
                continue
            spots[0] = 0
            for spot, slot in chosen.items():
                spots[spot] = slot
            spots[_DH_SPOT] = dh if with_dh and dh is not None else NOBODY
            batting = list(chosen) + ([_DH_SPOT] if spots[_DH_SPOT] != NOBODY else [])
            batting.sort(key=lambda s: (-bat[spots[s]], rank[s]))
            batting = batting[:9]
            if len(batting) < 9:
                batting.append(0)   # no designated hitter: the pitcher bats ninth
            order[:] = bytes(batting)
        self._store_roster(team.index)

    # ---- one player ------------------------------------------------------------------------------------------------
    def _write_values(self, p: Player, w: _Wish, fresh: bool) -> None:
        renamed = fresh
        for key, name in (("first", "FIRST_NAME"), ("last", "LAST_NAME")):
            value = getattr(w, key)
            if value is not None and value != getattr(p, key):
                self._set_text(self.pdb, "P", "PLR_PROFS", p.i, p.rec, name, value)
                renamed = True
        if renamed:   # later entries find him by his new name; his old one still works until someone takes it
            self._by_name[(p.first.lower(), p.last.lower())] = p.i
        if w.pos is not None:
            self._set_number("PLR_PROFS", self._profs, p.i, "POSITION", w.pos)

        packed = {"jersey": w.number, "jersey2": w.number, "bats": w.bats, "height": w.height}
        if any(v is not None for v in packed.values()):
            value = self.pdb.int(p.rec, "UNSIGNED_PACK")
            for key, wanted in packed.items():
                if wanted is not None:
                    start, width = PACKED[key]
                    mask = (1 << width) - 1
                    value = (value & ~(mask << start)) | ((wanted & mask) << start)
            self._set_number("PLR_PROFS", self._profs, p.i, "UNSIGNED_PACK", value)
        if w.throws is not None:
            self._set_signed(p, throws=w.throws)

        ratings = {"RANK": w.overall} if w.overall is not None else {}
        ratings.update(w.ratings)   # an overall inside "ratings" comes after the top-level one
        self._write_side(p, "PLR_ATT", self._ratings, "ratings", ratings, RATING_FIELDS)
        self._write_side(p, "D_PLAYER_ACC", self._gear, "gear", w.gear, GEAR_FIELDS)
        if w.like is not None:
            self._copy_look(p, w)

    def _write_side(self, p: Player, table: str, rows, what: str, values: dict, labels: dict) -> None:
        if not values or not self._side(rows, what):
            return
        fields = rows[0].schema.by_name
        for name, value in values.items():
            if name not in fields:
                label = labels[name]
                self._say_once(("field", table, name),
                               f"the game's {what} have no {label}, so {label} values were left out")
                continue
            self._set_number(table, rows, p.i, name, value)

    def _copy_look(self, p: Player, w: _Wish) -> None:
        text = w.like.strip().lower()
        target = None
        if " " in text:
            first, last = text.rsplit(" ", 1)
            target = self._by_name.get((first, last))
        if target is None:
            target = next((q.i for q in self.players if q.name.lower() == text), None)
        if target is None:
            self._say(f'the game has no player called "{w.like.strip()}" for {w.who} to look like, '
                      "so his look was left as it was")
            return
        if target == p.i or not self._side(self._looks, "looks"):
            return
        source = self._looks[target]
        for f in source.schema.fields:
            self._set_player("D_PLAYER_APP", self._looks, p.i, f.name, self.pdb.get(source, f))

    # ---- a roster file -----------------------------------------------------------------------------------------------
    def _text_limits(self) -> dict[str, int]:
        out = {}
        for table, names in (("D_TEAM_PROF", ("CITY_NAME", "TEAM_NAME", "SHORT_NAME")),
                             ("PLR_PROFS", ("FIRST_NAME", "LAST_NAME"))):
            schema = (self.rdb if table == "D_TEAM_PROF" else self.pdb).schemas[table]
            for name in names:
                out[name] = max(schema.field(name).size - 1, 0)
        return out

    def _gear_top(self, name: str) -> int | None:
        if self._gear is None or name not in self._gear[0].schema.by_name:
            return None
        return (1 << (8 * self._gear[0].schema.field(name).size)) - 1

    def apply_doc(self, doc, name: str = "") -> list[dict]:
        """Carry out one parsed roster file; returns a row per team entry carried out (team, players listed, new
        players made from spares, players released). What it can't use goes to `notes`; it never raises for
        anything in the file."""
        self._file, self._said, self._recent = name, set(), set()
        checker = _Checker(self._say, self._text_limits(), self._gear_top)
        plan = checker.doc(doc)
        if plan is None:
            return []
        self._index_players()
        self._spares = None
        self._missing = []
        wishes = [w for row in plan for w in row.wishes] + checker.free
        self._reserved = {i for w in wishes if (i := self._match(w)) is not None}
        if checker.arcade is not None:
            self._arcade(checker.arcade)
        rows = [r for row in plan if (r := self._apply_team(row)) is not None]
        if checker.free:
            self._apply_free(checker.free)
        for wanted in checker.auto:
            team = self.find_team(wanted)
            if team is None:
                self._say(f'the game has no team called "{wanted.strip()}" to make lineups for, so it was skipped')
                continue
            self._refill(team)
        self._say_missing()
        return rows

    def _say_missing(self) -> None:
        """One sentence for every player a "match" entry names that the league does not have."""
        if not self._missing:
            return
        one = len(self._missing) == 1
        froms = list(dict.fromkeys(f for _who, f in self._missing if f))
        if froms and all(f for _who, f in self._missing):
            names = froms[0] if len(froms) == 1 else ", ".join(froms[:-1]) + " and " + froms[-1]
            why = f"{'he comes' if one else 'they come'} from {names}, which may be switched off"
        else:
            why = f"a roster mod was switched on or off since {'he was' if one else 'they were'} changed"
        if one:
            self._say(f"{self._missing[0][0]} is {MISSING_NOTE} ({why}), so his changes were skipped")
        else:
            self._say(f"{len(self._missing)} players it changes are {MISSING_NOTE} ({why}), "
                      "so their changes were skipped")
        self._missing = []

    def _arcade(self, a: _Arcade) -> None:
        """The arcade settings on every player (on the MLB teams' players only with mlb_only)."""
        for p in self.players:
            if a.mlb_only and p.team >= MLB_TEAMS:
                continue
            ratings = dict(a.ratings)
            for group, value in a.groups.items():
                if (group == "hitting" and p.pitcher) or (group == "pitching" and not p.pitcher):
                    continue
                ratings.update({name: value for name in RATING_GROUPS[group]})
            self._write_side(p, "PLR_ATT", self._ratings, "ratings", ratings, RATING_FIELDS)
            self._write_side(p, "D_PLAYER_ACC", self._gear, "gear", a.gear, GEAR_FIELDS)
            self._write_side(p, "D_PLAYER_APP", self._looks, "looks", a.looks, BODY_FIELDS)
            if a.head_size is not None:
                self._head_slider(p, a.head_size)

    def _head_slider(self, p: Player, value: int) -> None:
        """The head size, width and height sliders of a built face (APPEAR_VALUES[HEAD_SLIDER..+2]); a scanned face holds 255 there and keeps
        its own head (the game has no slider for it)."""
        rows = self._looks
        if not self._side(rows, "looks") or "APPEAR_VALUES" not in rows[0].schema.by_name:
            self._say_once(("field", "D_PLAYER_APP", "APPEAR_VALUES"),
                           "the game's looks have no face sliders, so the head size was left out")
            return
        raw = bytearray(self.pdb.get(rows[p.i], "APPEAR_VALUES"))
        if len(raw) < HEAD_SLIDER + 3 or raw[HEAD_SLIDER] == SCANNED_SLIDER:
            return
        raw[HEAD_SLIDER:HEAD_SLIDER + 3] = bytes([value] * 3)    # head size, width and height
        self._set_player("D_PLAYER_APP", rows, p.i, "APPEAR_VALUES", bytes(raw))

    def _apply_free(self, wishes: list) -> None:
        """Each entry's values set, then he is a free agent; a team he left with a hole gets its lineups again."""
        for w in wishes:
            i, fresh = self._match(w), False
            if i is None and w.known is not None:
                self._missing.append((" ".join(w.known).strip(), w.known_from))
                continue
            if i is None:
                if not w.last:
                    self._say(f"among the free agents, {w.who} is a new player without a last name, so he was "
                              "skipped")
                    continue
                i = self._take_spare(w.pos == 0)
                if i is None:
                    self._say(f"among the free agents, no spare player was left to turn into {w.who}, so he was "
                              "skipped")
                    continue
                fresh = True
            p = self.players[i]
            self._write_values(p, w, fresh)
            if p.team == FREE_AGENT:
                continue
            old = p.team
            self._release(p)
            if old < len(self.teams) and self._rosters[old].holes():
                self._refill(self.teams[old])

    def _apply_team(self, row: _TeamWish) -> dict | None:
        team = self.find_team(row.wanted)
        if team is None:
            self._say(f'the game has no team called "{row.wanted.strip()}", so that team was skipped')
            return None
        rec = self._team_rows[team.index]
        for name, text in row.rename.items():
            self._set_text(self.rdb, "R", "D_TEAM_PROF", team.index, rec, name, text)
        team.city, team.name, team.short = (self.rdb.text(rec, n) for n in ("CITY_NAME", "TEAM_NAME", "SHORT_NAME"))

        released = 0
        if row.replace:
            keep = {i for w in row.wishes if (i := self._match(w)) is not None}
            for p in self.players:
                if p.team == team.index and p.i not in keep:
                    self._release(p)
                    released += 1
        made = 0
        for w in row.wishes:
            i, fresh = self._match(w), False
            if i is None and w.known is not None:
                self._missing.append((" ".join(w.known).strip(), w.known_from))
                continue
            if i is None:
                if not w.last:
                    self._say(f'in team "{row.wanted}", {w.who} is a new player without a last name, '
                              "so he was skipped")
                    continue
                i = self._take_spare(w.pos == 0)
                if i is None:
                    self._say(f'in team "{row.wanted}", no spare player was left to turn into {w.who}, '
                              "so he was skipped")
                    continue
                fresh = True
                made += 1
            p = self.players[i]
            self._write_values(p, w, fresh)
            if p.team != team.index:
                self._move(p, team, w)
        if row.auto_lineup or self._rosters[team.index].holes():
            self._refill(team)
        return {"team": team.full, "players": row.listed, "new": made, "released": released}

    # ---- copying the changes into a roster database ------------------------------------------------------------------
    def _source_record(self, kind, table, index, child, child_index):
        db = self.rdb if kind == "R" else self.pdb
        rec = db.tables[table][index]
        return db, (rec.children[child].records[child_index] if child else rec)

    def _player_map(self, copy: le90.Database):
        """league player index -> the copy's record index (same order when it looks the same, else by id)."""
        profs = copy.tables.get("PLR_PROFS")
        if not profs or "PLAYER_ID" not in profs[0].schema.by_name:
            return lambda i: None
        if len(profs) == len(self.players) and all(
                copy.int(profs[k], "PLAYER_ID") == self.players[k].id for k in range(0, len(profs), 97)):
            return lambda i: i
        by_id: dict[int, int] = {}
        for k, rec in enumerate(profs):
            by_id.setdefault(copy.int(rec, "PLAYER_ID"), k)
        return lambda i: by_id.get(self.players[i].id)

    def write_into(self, rel: str, data: bytes) -> bytes:
        """`data` (one of the six roster databases) with every field the roster files changed set to the
        league's value. Unchanged bytes stay as they are; a copy that can't be read comes back as it was."""
        base = rel.replace("\\", "/").rsplit("/", 1)[-1]
        kind = "R" if base.upper().startswith("ROSTERS") else "P"
        todo = [key for key in self._changed if key[0] == kind]
        if not todo:
            return data
        self._file = ""
        try:
            copy = le90.Database(data)
        except le90.Le90Error as err:
            self._say(f"{base} can't be read ({err}), so the roster changes were not copied into it")
            return data
        where = (lambda i: i) if kind == "R" else self._player_map(copy)
        short = False
        for key in todo:
            _kind, table, index, child, child_index, name = key
            db, source = self._source_record(*key[:5])
            rows = copy.tables.get(table)
            at = where(index)
            if rows is None or at is None or at >= len(rows):
                continue
            rec = rows[at]
            if child:
                kids = rec.children.get(child)
                if kids is None or child_index >= len(kids.records):
                    continue
                rec = kids.records[child_index]
            mine, theirs = source.schema.by_name[name], rec.schema.by_name.get(name)
            if theirs is None or theirs.size != mine.size:
                short = True
                continue
            value = db.get(source, name)
            if table == "PLR_PROFS" and name == "SIGNED_PACK":
                a, b = db.span(source, name)
                if self._players_before[a + 1:b] == value[1:]:   # only the team moved: keep the copy's other bits
                    value = value[:1] + copy.get(rec, name)[1:]
            copy.put(rec, name, value)
        if short:
            self._say(f"{base} lacks some fields the roster changes use, so those changes were not copied into it")
        return copy.to_bytes()

