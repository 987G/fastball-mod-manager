"""Synthetic LE90 databases for tests (our own writer; no game data).

write_db(schemas, data): schemas = [(table name, [(field name, byte size), ...])] for [DESC]; data = [(table name,
rows)] for [DATA], each row either a record's bytes or (bytes, [(child table name, [child record bytes, ...]), ...]).
record(fields, values) packs one record: ints little-endian at the field's size, text NUL-padded Latin-1, bytes as
they are; missing fields are zero.
"""
import struct
import threading

TYPES = {1: 1, 2: 2, 4: 4}


def _name(text: str) -> bytes:
    raw = text.encode("latin-1")
    return raw + b"\0" * (16 - len(raw))


def desc_block(schemas) -> bytes:
    out = bytearray(b"[DESC]")
    for name, fields in schemas:
        out += _name(name) + struct.pack("<II", 0x40 + 4 * sum(s for _, s in fields), len(fields))
        for fid, (fname, size) in enumerate(fields):
            raw = fname.encode("latin-1")
            ftype = TYPES.get(size, 1)
            count = 1 if size in TYPES else size
            out += raw + b"\0" * (22 - len(raw)) + struct.pack("<5H", fid, ftype, count, size, 0)
    return bytes(out)


def write_db(schemas, data) -> bytes:
    desc = desc_block(schemas)
    out = bytearray(b"LE90" + struct.pack("<I", len(desc)) + desc + b"[DATA]")
    for name, rows in data:
        out += _name(name) + struct.pack("<I", len(rows))
        for row in rows:
            rec, kids = (row, []) if isinstance(row, (bytes, bytearray)) else row
            out += rec
            for kname, krows in kids:
                out += _name(kname) + struct.pack("<I", len(krows)) + b"".join(krows)
    return bytes(out)


def record(fields, values: dict) -> bytes:
    out = bytearray()
    for fname, size in fields:
        v = values.get(fname, 0)
        if isinstance(v, int):
            out += v.to_bytes(size, "little")
        elif isinstance(v, str):
            raw = v.encode("latin-1")[:size]
            out += raw + b"\0" * (size - len(raw))
        else:
            assert len(v) == size, (fname, len(v), size)
            out += v
    return bytes(out)


# ---- a small made-up league in the game's roster layout ------------------------------------------------------------
TEAM_PROF = [("CITY_NAME", 20), ("TEAM_NAME", 20), ("SHORT_NAME", 5), ("LEAGUE_INX", 1)]
TEAM_COLORS = [("COLORS", 4)]
ROSTER_HLPR = [("DB_TYPE", 4), ("PLAYER_NUMS", 380), ("ROT_INDEX", 1)]
LINEUP = [("ROSTER", 10), ("BATTING_ORDER", 9)]
PROFS = [("UNSIGNED_PACK", 28), ("SIGNED_PACK", 4), ("PLAYER_ID", 2), ("FIRST_NAME", 16), ("LAST_NAME", 16),
         ("POSITION", 1)]
FLAGS = [("FLAGS", 4)]
ACC = [("PACKED_U32", 12), ("BAT", 2), ("BAT_GRIP", 1), ("BATTING_GLOVES", 1), ("CATCHER_MASK", 1),
       ("CATCHER_SHN_GRD", 1), ("CHEST_PROTECTOR", 1), ("COMP_SLEEVES", 1), ("ELBOW_GUARD", 1), ("GLASSES", 1),
       ("GLOVE", 1), ("SHOES", 1), ("SHIN_GUARD", 1), ("WRIST_BRACES", 1)]
APP = [("FACE_HAIR_STYLE", 4), ("SKIN_U", 1), ("HEAD_SHAPE", 1), ("HAIR_STYLE", 1), ("APPEAR_VALUES", 8)]
# the looks with the game's head and body sizes (Arcade Rosters), each 127 to start with
APP_SIZES = APP + [(f, 1) for f in ("WEIGHT_ADJUST", "HEAD_SCALE", "NECK_SCALE", "SHOULDERS_SCALE", "SLEEVES_SCALE",
                                    "SPINE_SCALE", "COLLARBONE_SCALE", "HIPS_SCALE", "THIGHS_SCALE", "GLUTES_SCALE",
                                    "ARMS_SCALE")]
# the looks as the game has them: 194 slider bytes (Big Heads writes the head size slider, 0x22)
APP_GAME = [(f, n if f != "APPEAR_VALUES" else 194) for f, n in APP_SIZES]
ATT = [(f, 1) for f in ("RANK", "CONTACT_LEFT", "CONTACT_RIGHT", "POWER_LEFT", "POWER_RIGHT", "BATTING_CLUTCH",
                        "BUNTING_ABILITY", "PLATE_VISION", "PLATE_DISCIPLINE", "POTENTIAL", "DURABILITY", "SPEED",
                        "BASE_STEALING", "ARM_STRENGTH", "ARM_ACCURACY", "FIELDING_ABILITY", "REACTION_TIME",
                        "BLOCKING", "HIT_ZONES", "STAMINA", "PITCHING_CLUTCH", "HITS_PER_BF", "HR_PER_BF",
                        "K_PER_BF_RIGHT", "BB_PER_BF")]
TEAM_COUNT = 70


def team_names(i):
    return {0: ("Springfield", "Isotopes", "SPI"), 1: ("Shelbyville", "Shelbyvillians", "SHE"),
            2: ("Capital City", "Goofballs", "CAP"), 30: ("Stars", "Stars", "STR")}.get(
        i, (f"City {i}", f"Club {i}", f"C{i}"))


def player(first, last, team=255, pos=2, pid=None, head=0, rank=50, bat=60, **extra):
    """One made-up player: team index (255 free agent), position (0 pitcher), head 0 = scanned, > 0 = built."""
    return dict(first=first, last=last, team=team, pos=pos, pid=pid, head=head, rank=rank, bat=bat, **extra)


def league_bytes(players, lineups=2, trim=None, att=None, app=None):
    """(ROSTERS.BIN, PLAYERS.BIN) bytes of a TEAM_COUNT-team league holding `players` (player() dicts), each team's
    roster slots filled in player order (pitchers from slot 0, others from 30) and its first `lineups` lineups set
    (the first with a DH from slots 30-38, the second with slots 30-37 and the pitcher batting ninth). `trim`:
    {PLAYERS.BIN table name: records kept} to make a table that does not line up with the players; `att`: another
    PLR_ATT layout (a list of (field, size)); `app`: another D_PLAYER_APP layout (its *_SCALE and WEIGHT_ADJUST
    fields start at 127)."""
    att_fields = ATT if att is None else att
    app_fields = APP if app is None else app
    slots = {t: [0] * 95 for t in range(TEAM_COUNT)}
    prof_rows, acc, app, att = [], [], [], []
    for i, p in enumerate(players):
        team = p["team"]
        if team < TEAM_COUNT:
            group = range(0, 30) if p["pos"] == 0 else range(30, 95)
            k = next(j for j in group if slots[team][j] == 0)
            slots[team][k] = i + 1
        signed = team | (p.get("throws", 0) << 30)
        unsigned = (p.get("height", 72) << 9) | (p.get("bats", 0) << 23) | (p.get("number", 7) << 128) \
            | (p.get("number", 7) << 135)
        prof_rows.append((record(PROFS, {"UNSIGNED_PACK": unsigned, "SIGNED_PACK": signed,
                                         "PLAYER_ID": p["pid"] if p["pid"] is not None else 1000 + i,
                                         "FIRST_NAME": p["first"], "LAST_NAME": p["last"], "POSITION": p["pos"]}),
                          [("D_PLYR_FLAGS", [record(FLAGS, {"FLAGS": i})])]))
        acc.append(record(ACC, {"BAT": 300 + i, "GLOVE": i % 200}))
        sizes = {f: 127 for f, _ in app_fields if f.endswith("_SCALE") or f == "WEIGHT_ADJUST"}
        looks = bytearray([i % 256] * dict(app_fields)["APPEAR_VALUES"])
        if len(looks) > 0x24:   # the game's 194 sliders: head size, width, height at 0x22-0x24 (255 on a scanned face)
            looks[0x22:0x25] = bytes([255] * 3) if p["head"] == 0 else bytes([33, 50, 50])
        app.append(record(app_fields, {"SKIN_U": i % 250, "HEAD_SHAPE": p["head"], "HAIR_STYLE": (i * 7) % 250,
                                       "APPEAR_VALUES": bytes(looks), **sizes}))
        att.append(record(att_fields, {"RANK": p["rank"], "CONTACT_LEFT": p["bat"], "CONTACT_RIGHT": p["bat"],
                                "POWER_LEFT": p["bat"], "POWER_RIGHT": p["bat"], "HIT_ZONES": 77,
                                "STAMINA": p.get("stamina", 40)}))
    teams, helpers = [], []
    for t in range(TEAM_COUNT):
        city, name, short = team_names(t)
        teams.append((record(TEAM_PROF, {"CITY_NAME": city, "TEAM_NAME": name, "SHORT_NAME": short,
                                         "LEAGUE_INX": t % 2}),
                      [("D_TEAM_COLORS", [record(TEAM_COLORS, {"COLORS": bytes([t % 256, c, 0, 255])})
                                          for c in range(3)])]))
        rows = []
        for k in range(5):
            if k == 0 and lineups > 0:
                roster, order = [0] + list(range(30, 39)), [1, 2, 3, 4, 5, 6, 7, 8, 9]
            elif k == 1 and lineups > 1:
                roster, order = [0] + list(range(30, 38)) + [255], [1, 2, 3, 4, 5, 6, 7, 8, 0]
            else:
                roster, order = [255] * 10, [0] * 9
            rows.append(record(LINEUP, {"ROSTER": bytes(roster), "BATTING_ORDER": bytes(order)}))
        num = b"".join(n.to_bytes(4, "little") for n in slots[t])
        helpers.append((record(ROSTER_HLPR, {"DB_TYPE": 1, "PLAYER_NUMS": num, "ROT_INDEX": 0}),
                        [("D_LINEUP", rows)]))
    rosters = write_db([("D_TEAM_PROF", TEAM_PROF), ("D_ROSTER_HLPR", ROSTER_HLPR), ("D_LINEUP", LINEUP),
                        ("D_TEAM_COLORS", TEAM_COLORS)],
                       [("D_TEAM_PROF", teams), ("D_ROSTER_HLPR", helpers)])
    keep = trim or {}
    players_db = write_db([("PLR_PROFS", PROFS), ("D_PLYR_FLAGS", FLAGS), ("D_PLAYER_ACC", ACC),
                           ("D_PLAYER_APP", app_fields), ("PLR_ATT", att_fields)],
                          [(name, rows[:keep.get(name, len(rows))])
                           for name, rows in (("PLR_PROFS", prof_rows), ("D_PLAYER_ACC", acc),
                                              ("D_PLAYER_APP", app), ("PLR_ATT", att))])
    return rosters, players_db


def full_team(team, tag, pitchers=6, hitters=10, head=0, rank=60):
    """A team's worth of players: `pitchers` pitchers then `hitters` position players covering C..RF then 1B."""
    out = [player(f"P{tag}{k}", f"Arm{tag}{k}", team, 0, head=head, rank=rank - k) for k in range(pitchers)]
    positions = [1, 2, 3, 4, 5, 6, 7, 8, 2, 7]
    out += [player(f"H{tag}{k}", f"Bat{tag}{k}", team, positions[k % len(positions)], head=head, rank=rank - k,
                   bat=70 - k) for k in range(hitters)]
    return out


def within(seconds, work, error=Exception):
    """Run work() in a thread and give back the `error` it raised; fail when it takes longer than `seconds`, raises
    anything else, or raises nothing (a hostile file must be refused, never read for ever)."""
    box = {}

    def run():
        try:
            box["value"] = work()
        except BaseException as err:   # noqa: BLE001 - handed to the test
            box["error"] = err
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        raise AssertionError(f"still running after {seconds} s")
    err = box.get("error")
    if err is None:
        raise AssertionError(f"nothing was raised (returned {box.get('value')!r})")
    if not isinstance(err, error):
        raise AssertionError(f"{type(err).__name__} raised instead of {error.__name__}: {err}")
    return err
