"""Music+ lookup.tsv: the song list the game's runtime reads at boot.

One line per song: key<TAB>role<TAB>file<TAB>start (UTF-8; role "walkup" or "entrance"; file an absolute path;
start in seconds). The runtime plays the lines of one key and role in file order, one per appearance, so each
player's list is written in the order to play: songs not yet played in the current cycle (from played.tsv, which
the runtime appends to) come first, shuffled, then the ones already played. Per player the source is, in order, a
hand pick (songs or playlist), else his walkupdb songs the songs folder has. Keys are `id:<id>|<last>` for players
with their own id, `rtts`, and `made:<last>|<jersey>|<bats>` for created players.
"""
import logging
import os
import random
import tempfile
from pathlib import Path

from .. import rostereditor as ed
from . import match, picks, songs, state

LOG = logging.getLogger("music")
MOD_ID = "walkup-music"
LOOKUP = "lookup.tsv"
PLAYED = "played.tsv"


def key_last(last) -> str:
    """The last name as the runtime keys it: Latin-1 (what it cannot hold becomes "?"), the first 16 bytes."""
    return str(last or "").encode("latin-1", "replace")[:16].decode("latin-1")


def _clean(text) -> bool:
    """True when a path can go on a song-list line: no tab or line break, and it can be written as UTF-8 (a name with a
    lone surrogate cannot; it is dropped with one log line, so one bad file never stops the whole list)."""
    if "\t" in text or "\n" in text or "\r" in text:
        return False
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        LOG.warning("Music+ skips a song whose file name cannot be written as UTF-8: %r", text)
        return False
    return True


def _bats(value) -> int:
    """The runtime's bats number: 0 R, 1 L, 2 S (rosters.HANDS, the two bits at 23 of the player's packed field).
    Accepts a digit or a letter."""
    if isinstance(value, str) and value.strip().upper() in ed.HANDS:
        return ed.HANDS.index(value.strip().upper())
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 0
    return n if 0 <= n <= 2 else 0


def _made_key(key: str) -> str:
    """A picks.resolve_made key with its last name cut as the runtime does."""
    if not key.startswith("made:"):
        return key
    last, jersey, bats = key[5:].rsplit("|", 2)
    return f"made:{key_last(last)}|{jersey}|{_bats(bats)}"


def _read_played(settings) -> list:
    try:
        text = (state.folder(settings) / PLAYED).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            out.append(tuple(parts))
    return out


def _cycle(files: list, played: list) -> list:
    """The files played in the current, unfinished cycle (a finished cycle starts a new one)."""
    wanted, seen, order = set(files), set(), []
    for f in played:
        if f in wanted:
            seen.add(f)
            order.append(f)
            if len(seen) == len(wanted):
                seen, order = set(), []
    return order


def _starts(settings) -> dict:
    data = state.load(settings, "starts", {})
    return data if isinstance(data, dict) else {}


def _start(starts: dict, folder: Path, path: Path) -> float:
    try:
        rel = path.resolve().relative_to(Path(folder).resolve()).as_posix()
    except (OSError, ValueError):
        rel = path.name
    return state.start_seconds(starts, rel)


def _roster_key(view, i: int) -> str | None:
    p = view.league.players[i]
    if p.id != ed.NO_OWN_ID:
        return f"id:{p.id}|{key_last(p.last)}"
    row = ed.player_row(view, i)
    return f"made:{key_last(p.last)}|{row['number']}|{_bats(view.league.players[i].bits('bats'))}"


def _cached_reader(settings, reader):
    """A tag reader that re-reads only new or changed files (path -> size, mtime, tags in state's songs.json);
    returns (reader, save) where save() writes the index with the files seen."""
    old = state.load(settings, "songs", {})
    old = old if isinstance(old, dict) else {}
    new: dict = {}

    def read(path):
        key = str(path)
        try:
            st = os.stat(path)
            sig = [st.st_size, st.st_mtime_ns]
        except OSError:
            return reader(path)
        hit = old.get(key)
        if isinstance(hit, dict) and hit.get("sig") == sig and isinstance(hit.get("tags"), dict):
            tags = hit["tags"]
        else:
            tags = reader(path) or {}
        new[key] = {"sig": sig, "tags": tags}
        return tags

    def save():
        if new != old:
            state.save(settings, "songs", new)
    return read, save


def _playable(folder: Path, files) -> list:
    """The files of a list that can be played: there, and with no tab or line break in the path."""
    paths = []
    for f in files:
        p = folder / f
        if _clean(str(p)) and p.is_file() and p not in paths:
            paths.append(p)
    return paths


def role_sources(settings, view, folder, reader=None) -> tuple:
    """Where each roster player's songs come from, the one rule the game (plan) and the tab both use: a hand pick
    (songs or a playlist) with at least one file on disk, else his walkupdb songs the folder has (walk-up only).
    Returns (chosen, hand, db): chosen {(index, role): (source "pick"|"playlist"|"walkupdb", [playable paths])};
    hand {(index, role): (kind, playlist name or None, [files as picked])} for every pick that applies, played or
    not (a pick whose files are all gone falls through to walkupdb but is still listed here); db {index: [(walkupdb
    song, file path or None)]} for the players walkupdb matched (not created players, not those with a playing
    walk-up pick)."""
    folder = Path(folder)
    chosen, hand = {}, {}
    for i, role, files, value in picks.resolve_detail(settings, view):
        kind = "playlist" if "playlist" in value else "pick"
        hand[(i, role)] = (kind, value.get("playlist"), list(files))
        paths = _playable(folder, files)
        if paths:
            chosen[(i, role)] = (kind, paths)
    db = walkupdb_songs(settings, view, folder, reader, skip=lambda i: (i, "walkup") in chosen)
    for i, rows in db.items():
        paths = _playable(folder, [f for _s, f in rows if f])
        if paths:
            chosen[(i, "walkup")] = ("walkupdb", paths)
    return chosen, hand, db


def walkupdb_songs(settings, view, folder, reader=None, skip=lambda i: False) -> dict:
    """{roster index: [(walkupdb song, file path in the songs folder or None)]} for the players walkupdb matched
    (never created players; `skip(i)` leaves one out). The folder is not scanned when nobody is left to look up."""
    db = state.load(settings, "walkupdb", [])
    if not (isinstance(db, list) and db and view.league.players):
        return {}
    by_id = {r.get("id"): r for r in db if isinstance(r, dict)}
    need = [(i, wid) for i, wid in sorted(match.match(view, db).items())
            if wid is not None and view.league.players[i].id != ed.NO_OWN_ID and not skip(i)]
    if not need:
        return {}
    read, save = _cached_reader(settings, reader or songs.read_tags)
    mapping = songs.match_songs(songs.scan(Path(folder), read), db)
    save()
    out = {}
    for i, wid in need:
        out[i] = [(s, mapping.get(s.get("spotify")))
                  for s in (by_id.get(wid) or {}).get("songs") or [] if isinstance(s, dict)]
    return out


def build(settings, view, selected, folder, rng=None, reader=None) -> list:
    """The lookup.tsv lines for this league and the player's picks; the played file is trimmed too (see plan)."""
    lines, played = plan(settings, view, selected, folder, rng, reader)
    _write(state.folder(settings) / PLAYED, played)
    return lines


def plan(settings, view, selected, folder, rng=None, reader=None) -> tuple:
    """(lookup lines, the new played.tsv text); nothing is written. `folder` is the songs folder; picked files are
    relative to it."""
    rng = rng or random.Random()
    folder = Path(folder)
    wants: dict = {}      # (key, role) -> [file paths], first source wins

    def add(key, role, files):
        if (key, role) in wants:
            return
        paths = _playable(folder, files)
        if paths:
            wants[(key, role)] = paths

    chosen, _hand, _db = role_sources(settings, view, folder, reader)
    for (i, role), (source, paths) in sorted(chosen.items()):
        if source != "walkupdb":
            add(_roster_key(view, i), role, paths)
    for key, role, files in picks.resolve_made(settings):
        add(_made_key(key), role, files)
    for (i, role), (source, paths) in sorted(chosen.items()):
        if source == "walkupdb":
            add(_roster_key(view, i), role, paths)

    played = _read_played(settings)
    starts = _starts(settings)
    lines, keep, mine_keys = [], [], set()
    for (key, role), paths in sorted(wants.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        names = [str(p) for p in paths]
        mine = [f for k, r, f in played if k == key and r == role]
        done = _cycle(names, mine)
        fresh = [n for n in names if n not in set(done)]
        again = [n for n in names if n in set(done)]
        rng.shuffle(fresh)
        rng.shuffle(again)
        keep += [(key, role, f) for f in done]
        mine_keys.add((key, role))
        by_name = dict(zip(names, paths))
        for n in fresh + again:
            lines.append(f"{key}\t{role}\t{n}\t{_start(starts, folder, by_name[n])!r}")
    rest = [e for e in played if (e[0], e[1]) not in mine_keys]    # others' history stays as it is
    return lines, "".join(f"{k}\t{r}\t{f}\n" for k, r, f in rest + keep)


def _write(path: Path, text: str) -> None:
    try:
        if path.read_text(encoding="utf-8", errors="replace") == text:
            return
    except OSError:
        pass
    fd, tmp = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write(settings, selected, all_mods) -> None:
    """Write <state>/music/lookup.tsv for the game about to start; nothing when Music+ is not selected."""
    if MOD_ID not in selected:
        return
    mod = next((m for m in all_mods if m.id == MOD_ID), None)
    if mod is None:
        return
    state.ensure_migrated(settings, mod.folder)
    folder = state.songs_folder(settings)
    chosen = ed.in_order(settings, all_mods, set(selected))
    view = ed.build_view(settings, chosen)
    lines, played = plan(settings, view, selected, folder)
    _write(state.folder(settings) / LOOKUP, "".join(line + "\n" for line in lines))
    _write(state.folder(settings) / PLAYED, played)      # only once the song list is in place
