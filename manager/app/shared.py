"""Mods shared by players: the list kept in this project's repo and Mod the Show Manager's own list, both in
MTSM's community index format {"mods": [{id, name, author, version, kinds, description, url}]}, and ADD.

Both lists come from the network, so nothing in them is trusted: a list is read only over https from
github.com or raw.githubusercontent.com (a redirect may go on to GitHub's own download hosts, FOLLOW_HOSTS, never elsewhere),
it is capped in size, and an entry with a missing or odd field is dropped. ADD looks the entry up in the
list again (the page only names it), downloads the zip from the same hosts with a size cap, and hands it to
transfer.import_zip, so every import check holds: programs are refused, code is labelled as someone
else's and stays off, and the mod comes in switched off. The entry's id goes into the mod's mod.json as
shared_id, as Mod the Show Manager does, so "In your mods" works for mods either manager added."""
import http.client
import json
import re
import shutil
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from . import mods, transfer
from .config import Settings

LISTS = [
    ("ours", "Show Mod Manager",
     "https://raw.githubusercontent.com/987G/fastball-mod-manager/main/community/index.json"),
    ("mtsm", "Mod the Show Manager",
     "https://raw.githubusercontent.com/elripalda/ModTheShowManager/main/community/index.json"),
]
START_HOSTS = {"github.com", "raw.githubusercontent.com"}
FOLLOW_HOSTS = START_HOSTS | {"objects.githubusercontent.com", "release-assets.githubusercontent.com",
                              "codeload.github.com"}   # where GitHub sends a download on to
USER_AGENT = "ShowModManager"
TIMEOUT = 30                 # seconds without data
MAX_LIST = 1 << 20           # bytes in one list
MAX_ZIP = 300 * 1000 * 1000  # bytes in one shared mod's zip
MAX_ENTRIES = 1000
NAME_MAX = 60
DESCRIPTION_MAX = 600
VERSION_MAX = 24
KINDS_MAX = 8
BLOCK = 1 << 20
DOWNLOADS = "shared-downloads"   # in state, while a zip is on its way in
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
_UNSAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class SharedError(Exception):
    """A plain sentence for the player; nothing was added."""


# --- addresses -------------------------------------------------------------------------------
def _https_host(url) -> str | None:
    """The host of a plain https address (no user name, no other port), else None."""
    if not isinstance(url, str) or len(url) > 2048:
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        return None
    return (parts.hostname or "").lower() or None


def allowed_url(url) -> bool:
    """Whether a list may name this address for a download: https on github.com or raw.githubusercontent.com."""
    return _https_host(url) in START_HOSTS


def redirect_ok(url) -> bool:
    """Where a download may be sent on to: the start hosts, or GitHub's own download hosts."""
    return _https_host(url) in FOLLOW_HOSTS


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not redirect_ok(newurl):
            raise urllib.error.URLError(f"it sent the download on to another site ({_https_host(newurl) or newurl})")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str, timeout: float):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.build_opener(_Redirects).open(request, timeout=timeout)


def _read(url: str, limit: int, opener, out=None) -> bytes:
    """The bytes at `url` (or written to the file `out`), refusing more than `limit` bytes or an answer that ended
    up on another site. Raises SharedError("too big"), or what the network raised."""
    with (opener or _open)(url, TIMEOUT) as stream:
        final = stream.geturl() if hasattr(stream, "geturl") else url
        if not redirect_ok(final):
            raise urllib.error.URLError(f"it sent the download on to another site ({_https_host(final) or final})")
        try:
            length = int((getattr(stream, "headers", None) or {}).get("Content-Length") or -1)
        except (TypeError, ValueError):
            length = -1
        if length > limit:
            raise SharedError("too big")
        got, chunks = 0, []
        while True:
            block = stream.read(BLOCK)
            if not block:
                break
            got += len(block)
            if got > limit:
                raise SharedError("too big")
            if out is None:
                chunks.append(block)
            else:
                out.write(block)
        return b"".join(chunks)


# --- the lists -------------------------------------------------------------------------------
def _text(value, limit: int, required: bool = False) -> str | None:
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    if required and not value:
        return None
    return value[:limit]


def clean_entry(raw, list_key: str) -> dict | None:
    """One list entry as the page may show it, or None when it cannot be used."""
    if not isinstance(raw, dict):
        return None
    mod_id = raw.get("id")
    if not (isinstance(mod_id, str) and _ID.match(mod_id) and ".." not in mod_id):
        return None
    name = _text(raw.get("name"), NAME_MAX, required=True)
    author = _text(raw.get("author"), NAME_MAX)
    version = _text(raw.get("version"), VERSION_MAX)
    description = _text(raw.get("description"), DESCRIPTION_MAX)
    kinds = raw.get("kinds", [])
    if None in (name, author, version, description) or not isinstance(kinds, list):
        return None
    kinds = [k for k in (_text(k, 30, required=True) for k in kinds[:KINDS_MAX]) if k]
    if not allowed_url(raw.get("url")):
        return None
    return {"id": mod_id, "name": name, "author": author, "version": version, "kinds": kinds,
            "description": description, "url": raw["url"], "list": list_key}


def _fetch_one(key: str, name: str, url: str, opener) -> dict:
    out = {"key": key, "name": name, "ok": False, "error": None, "mods": [], "skipped": 0}
    try:
        raw = _read(url, MAX_LIST, opener)
    except SharedError:
        out["error"] = "This list is too large to be a list of mods, so nothing from it is shown."
        return out
    except urllib.error.HTTPError as err:
        out["error"] = ("This list is not online yet." if err.code == 404 else
                        f"Could not get this list (the site answered {err.code}); try REFRESH later.")
        return out
    except (OSError, http.client.HTTPException, ValueError) as err:
        why = " ".join(str(getattr(err, "reason", err)).split()) or type(err).__name__
        out["error"] = (f"Could not get this list ({why}); check your internet connection, then press REFRESH.")
        return out
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        data = None
    if not (isinstance(data, dict) and isinstance(data.get("mods"), list)):
        out["error"] = "This list is damaged, so nothing from it is shown."
        return out
    seen = set()
    for raw_entry in data["mods"][:MAX_ENTRIES]:
        entry = clean_entry(raw_entry, key)
        if entry is None or entry["id"].casefold() in seen:
            out["skipped"] += 1
            continue
        seen.add(entry["id"].casefold())
        out["mods"].append(entry)
    out["skipped"] += max(0, len(data["mods"]) - MAX_ENTRIES)
    out["ok"] = True
    return out


def _in_mods(settings: Settings) -> dict[str, str]:
    """{shared_id (case-folded): mod folder id} of the mods here that came from a shared list."""
    try:
        all_mods = mods.load_all(settings)
    except (mods.ManifestError, OSError):
        return {}
    return {m.shared_id.casefold(): m.id for m in all_mods if isinstance(m.shared_id, str) and m.shared_id}


def mark(lists: list[dict], settings: Settings) -> list[dict]:
    """The lists with each entry's in_mods (the mod here that came from it, or None) worked out afresh."""
    here = _in_mods(settings)
    return [dict(one, mods=[dict(m, in_mods=here.get(m["id"].casefold())) for m in one["mods"]])
            for one in lists]


def fetch_lists(settings: Settings, opener=None) -> list[dict]:
    """Both lists, each {"key", "name", "ok", "error" (a sentence when not ok), "mods", "skipped"}. Never raises
    for anything the network or a list does."""
    return mark([_fetch_one(key, name, url, opener) for key, name, url in LISTS], settings)


# --- ADD -------------------------------------------------------------------------------------
def _zip_name(name: str) -> str:
    """The list's name for a mod as a zip file name (a flat zip is unpacked into a folder of that name)."""
    base = _UNSAFE_NAME.sub("", name).strip(" .")[:NAME_MAX] or "Shared mod"
    if base.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)),
                                      *(f"LPT{i}" for i in range(10))}:
        base = "Shared mod"
    return base + ".zip"


def find(lists: list[dict], list_key, mod_id) -> dict | None:
    one = next((l for l in lists if l["key"] == list_key), None)
    if one is None:
        return None
    return next((m for m in one["mods"] if m["id"] == mod_id), None)


def add(settings: Settings, list_key: str, mod_id: str, opener=None, lists: list[dict] | None = None) -> str:
    """Download the shared mod `mod_id` of list `list_key` and add it to the mods, switched off; its new id.
    SharedError (nothing added, nothing left in state) when it cannot be."""
    if lists is None:
        lists = fetch_lists(settings, opener)
    entry = find(lists, list_key, mod_id)
    if entry is None:
        raise SharedError("That mod is not on the list any more; press REFRESH and try again.")
    folder = Path(settings.state) / DOWNLOADS / uuid.uuid4().hex
    folder.mkdir(parents=True)
    path = folder / _zip_name(entry["name"])
    try:
        try:
            with open(path, "wb") as out:
                _read(entry["url"], MAX_ZIP, opener, out)
        except SharedError:
            raise SharedError(f"{entry['name']} is too big to add (the limit is {MAX_ZIP // 1000000} MB).") from None
        except urllib.error.HTTPError as err:
            raise SharedError(f"Could not download {entry['name']} (the site answered {err.code}); "
                              "try again later.") from None
        except (OSError, http.client.HTTPException, ValueError) as err:
            why = " ".join(str(getattr(err, "reason", err)).split()) or type(err).__name__
            raise SharedError(f"Could not download {entry['name']} ({why}); check your internet connection, "
                              "then try again.") from None
        try:
            return transfer.import_zip(path, settings, set_keys={"shared_id": entry["id"]},
                                       default_keys={"author": entry["author"]} if entry["author"] else None)
        except transfer.TransferError as err:
            raise SharedError(str(err)) from None
    finally:
        shutil.rmtree(folder, ignore_errors=True)
