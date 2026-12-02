"""Music+ walkupdb sync: pages of walkupdb.com's public player list, cached per
page for a day, written to <state>/music/walkupdb.json once every page is in."""
import json
import time
import urllib.request

from .. import config
from . import state

URL = "https://walkupdb.com/api/players?page=1"
PREFIX = "https://walkupdb.com/api/players?"
USER_AGENT = "music-plus/1.0"
GAP = 1.5          # seconds between requests
MAX_AGE = 24 * 3600
MAX_PAGES = 1000   # safety stop against a looping next link


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def _player(p: dict) -> dict:
    team = p.get("team")
    songs = []
    for s in p.get("songs") or []:
        if s.get("deleted_at"):
            continue
        artists = [a.get("name") if isinstance(a, dict) else a for a in s.get("artists") or []]
        songs.append({"title": s.get("title"),
                      "artists": [a for a in artists if isinstance(a, str)],
                      "spotify": s.get("spotify_id")})
    return {"id": p.get("id"), "name": p.get("name"), "mlb_id": p.get("mlb_id"),
            "number": p.get("number"),
            "team": team.get("name") if isinstance(team, dict) else team,
            "songs": songs}


def parse_page(doc: dict):
    """One API page -> (players, url of the next page or None)."""
    players = [_player(p) for p in doc.get("data") or []]
    return players, (doc.get("links") or {}).get("next") or None


def _check_next(doc: dict) -> None:
    nxt = parse_page(doc)[1]
    if nxt is not None and not (isinstance(nxt, str) and nxt.startswith(PREFIX)):
        raise ValueError(f"walkupdb next link leaves the API: {nxt!r}")


def _fresh(path) -> bool:
    try:
        return time.time() - path.stat().st_mtime < MAX_AGE
    except OSError:
        return False


def sync(settings, fetch=_get, sleep=time.sleep, progress=None) -> dict:
    cache = state.folder(settings) / "walkupdb-cache"
    cache.mkdir(parents=True, exist_ok=True)
    players, requests, pages, url = [], 0, 0, URL
    while url and pages < MAX_PAGES:
        pages += 1
        path = cache / f"page-{pages}.json"
        doc = None
        if _fresh(path):
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                doc = None
            if not isinstance(doc, dict):
                doc = None
        if doc is None:
            if requests:
                sleep(GAP)
            doc = fetch(url)
            requests += 1
            if not isinstance(doc, dict):
                raise ValueError("walkupdb page is not an object")
            _check_next(doc)
            config.write_json_atomic(path, doc)
        page, url = parse_page(doc)
        _check_next(doc)
        players += page
        if progress:
            progress(pages, len(players))
    if players:
        state.save(settings, "walkupdb", players)
        state.save(settings, "walkupdb-sync", {"pages": pages, "players": len(players), "at": time.time()})  # sizes the next progress
    return {"players": len(players), "pages": pages, "requests": requests}
