"""REPORT A PROBLEM and SAVE BACKUPS: every request under /api/report/ and /api/saves (server.py hands them over), and
what the rest of the manager needs of the save backups.

POST  report/make             gathers a report (app/report.py), kept in memory: {"id", "files": [{"name", "about", "size"}]}
GET   report/file?id=&name=   one of its files, as it would be saved: {"text"}
POST  report/save {id}        writes the zip and shows it in Explorer: {"path"}
POST  report/page             opens GitHub's new-issue page in the browser
GET   saves                   the backups of the profile in use (app/savebackups.py): {"profile", "backups"}
POST  saves/restore {id}      puts one back, as a session job"""
import uuid
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs

from . import actions, mods, procs, report, savebackups

REPORT, SAVES = "/api/report/", "/api/saves"
WHY = {"update": {"fastball": "before Fastball was changed", "build": "before the game was built again"},
       "extras": "before the offline extras were changed"}


class Support:
    """The report that is on the page now, and why the last job could not back up the saves."""

    def __init__(self, app):
        self.app = app
        self._report: tuple[str, list] | None = None
        self.failed: dict[str, str | None] = {"update": None, "extras": None}

    # -- save backups --------------------------------------------------------------------------------------------------
    def state(self, profile) -> dict:
        """"saves" in /api/state: {"auto", "last": {"when", "why"} | None, "failed": {job: why its backup failed | None}}."""
        settings = self.app.settings
        try:
            last = savebackups.last(settings, Path(profile))
        except (OSError, TypeError, ValueError):
            last = None
        return {"auto": settings.auto_save_backups, "last": last, "failed": dict(self.failed)}

    def finish(self) -> None:
        """At the manager's start: a restore that was cut short is ended."""
        log = lambda line: actions.note(self.app.settings, line)  # noqa: E731
        try:
            savebackups.finish(self.app.settings, log)
        except savebackups.BackupError as err:
            log(str(err))
            self.app.session.set("error", str(err))

    def keep(self, job: str, without: bool):
        """The backup a job makes before it changes the game: a function of the job's step. When it fails the job stops,
        so that the page can ask; `without`: the player said to go on then."""
        app = self.app
        self.failed[job] = None

        def keep(step: str = "") -> None:
            why = WHY[job]
            try:
                try:
                    all_mods = mods.load_all(app.settings)
                except (mods.ManifestError, OSError):
                    all_mods = []   # the normal profile at least; the job itself says what is wrong with the mods
                savebackups.before_change(app.settings, all_mods, why if isinstance(why, str) else why[step], app.session.add)
            except Exception as err:  # noqa: BLE001 - whatever it was, there is no backup
                text = str(err) if isinstance(err, savebackups.BackupError) else f"{type(err).__name__}: {err}."
                if without:
                    app.session.add(f"Going on without a backup of the saves: {text}")
                    return
                self.failed[job] = text
                raise savebackups.BackupError(
                    f"your saves could not be backed up: {text} Press the button again to try again or to go on without a backup."
                    if job == "update" else f"Your saves could not be backed up: {text} Nothing was changed; press CHANGE to "
                    "try again or to go on without a backup.") from err
        return keep

    def saves(self) -> dict:
        app = self.app
        profile = app._current_profile(mods.load_all(app.settings))
        return {"profile": str(profile), "backups": savebackups.listing(app.settings, profile)}

    def restore(self, body) -> tuple[int, dict]:
        app = self.app
        busy = app._busy("put a backup back")
        if busy:
            return busy
        if procs.running_games():
            return HTTPStatus.CONFLICT, {"error": "Close the game first, then put the backup back."}
        profile = app._current_profile(mods.load_all(app.settings))
        wanted = body.get("id") if isinstance(body, dict) else None
        if not any(b["id"] == wanted for b in savebackups.listing(app.settings, profile)):
            return HTTPStatus.NOT_FOUND, {"error": "That backup is not there any more."}
        if not app.session.claim():
            return HTTPStatus.CONFLICT, {"error": app.session.message}

        def work(settings) -> str:
            return savebackups.restore(settings, profile, wanted, app.session.add)
        return app._run_session("applying", "Putting the backup of your saves back ...", work)

    # -- the report ----------------------------------------------------------------------------------------------------
    def make(self) -> dict:
        items = report.gather(self.app)
        self._report = (uuid.uuid4().hex, items)
        return {"id": self._report[0],
                "files": [{"name": i.name, "about": i.about, "size": len(i.data)} for i in items]}

    def _items(self, report_id) -> list:
        if self._report is None or self._report[0] != report_id:
            raise actions.ActionError("That report is not there any more; open REPORT A PROBLEM again.", 404)
        return self._report[1]

    def file(self, query: dict) -> dict:
        name = query.get("name", [""])[0]
        for item in self._items(query.get("id", [""])[0]):
            if item.name == name:
                return {"name": name, "text": item.data.decode("utf-8", "replace")}
        raise actions.ActionError("The report has no such file.", 404)

    def save(self, body) -> dict:
        items = self._items(body.get("id") if isinstance(body, dict) else None)
        try:
            path = report.save(self.app.settings, items)
        except OSError as err:
            raise actions.ActionError(f"The report could not be saved ({err}).", 409) from err
        actions.show_file(path)
        return {"path": str(path)}

    def page(self) -> dict:
        address = report.page(self.app._repo(), report.manager_version(), report.fastball_version(self.app.settings))
        actions.open_page(address)
        return {"opened": address}


def handle(handler, method: str, url) -> None:
    """Answers one request on `handler` (server.Handler)."""
    here: Support = handler.app.support
    body = handler._body() if method == "POST" else None
    calls = {("POST", REPORT + "make"): lambda: (200, here.make()),
             ("GET", REPORT + "file"): lambda: (200, here.file(parse_qs(url.query))),
             ("POST", REPORT + "save"): lambda: (200, here.save(body)),
             ("POST", REPORT + "page"): lambda: (200, here.page()),
             ("GET", SAVES): lambda: (200, here.saves()),
             ("POST", SAVES + "/restore"): lambda: here.restore(body)}
    call = calls.get((method, url.path))
    handler._json(*(call() if call else (404, {"error": f"no such endpoint: {method} {url.path}"})))
