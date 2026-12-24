"""python -m app: serve the manager on 127.0.0.1 and show it in the default browser: in an app window of its
own when that browser is built on Chromium (Chrome, Edge, Brave, ...), else in a normal tab (Firefox and
others). When the default can't be read, Edge's app window, then a tab.

Stays up while that window is open, and after it closes until a running Play ends;
in the default browser it stays up until QUIT MANAGER. The mod servers a Play started
never outlive the manager. pythonw has no console, so a startup failure is shown in a
message box and written to state/logs/manager.log."""
import http.client
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from datetime import datetime
from pathlib import Path

from . import builtin, config, extras, launcher, releases, selfupdate, server

EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
SETTINGS = config.MANAGER / "state" / "settings.json"
HANDOFF_SECONDS = 10.0  # an Edge that exits sooner handed the URL to an open window
LOG_LIMIT = 5 * 1024 * 1024  # manager.log above this moves to manager.log.1 at startup


def note(settings: config.Settings, text: str) -> None:
    """A line in state/logs/manager.log (pythonw has no console)."""
    try:
        logs = Path(settings.state) / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        with open(logs / "manager.log", "a", encoding="utf-8") as f:
            f.write(f"[manager {datetime.now():%Y-%m-%d %H:%M:%S}] {text}\n")
    except OSError:
        pass


def rotate_log(settings: config.Settings, limit: int = LOG_LIMIT) -> None:
    """Keep manager.log (Play and build output go there too) bounded: when it is over
    `limit` bytes, it replaces manager.log.1 and a new one starts."""
    log = Path(settings.state) / "logs" / "manager.log"
    try:
        if log.stat().st_size > limit:
            os.replace(log, log.with_name("manager.log.1"))
    except OSError:
        pass


def message_box(text: str) -> None:
    """Show `text` in a Windows message box (pythonw has no console); nothing where
    there is no user32 (not Windows)."""
    try:
        import ctypes
        # MB_ICONERROR | MB_SETFOREGROUND | MB_TOPMOST: not hidden behind other windows
        ctypes.windll.user32.MessageBoxW(None, text, "Show Mod Manager", 0x10 | 0x10000 | 0x40000)
    except (AttributeError, ImportError, OSError):
        pass


URL_ASSOCIATIONS = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations"
# browsers built on Chromium: they all take --app (a window of its own) and --user-data-dir; exe name -> its name
CHROMIUM = {"chrome.exe": "Chrome", "msedge.exe": "Edge", "brave.exe": "Brave", "vivaldi.exe": "Vivaldi",
            "opera.exe": "Opera", "chromium.exe": "Chromium", "thorium.exe": "Thorium", "yandex.exe": "Yandex"}


def _exe_of(command: str) -> Path | None:
    """The program of an open command ('"C:\\...\\chrome.exe" --single-argument %1'), or None. %VARS% in it are
    expanded (an open command may be REG_EXPAND_SZ: "%LOCALAPPDATA%\\...\\vivaldi.exe")."""
    command = os.path.expandvars(command.strip())
    if command.startswith('"'):
        end = command.find('"', 1)
        return Path(command[1:end]) if end > 1 else None
    low = command.lower()
    at = low.find(".exe")
    return Path(command[:at + 4]) if at > 0 else None


def _assoc_exe(protocol: str) -> Path | None:
    """The program Windows itself opens `protocol` links with (shlwapi AssocQueryStringW, ASSOCSTR_EXECUTABLE), or
    None. It is what a click on a link uses, so it is right on every Windows version, including Windows 11 builds
    that keep the user's current choice under UserChoiceLatest while UserChoice still names an older browser."""
    try:
        import ctypes
        from ctypes import wintypes
        query = ctypes.windll.shlwapi.AssocQueryStringW
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        # ASSOCF_IS_PROTOCOL = 0x1000, ASSOCSTR_EXECUTABLE = 2; S_OK = 0
        if query(0x1000, 2, protocol, None, buf, ctypes.byref(size)) != 0 or not buf.value:
            return None
    except (AttributeError, ImportError, OSError, ValueError):
        return None
    return Path(os.path.expandvars(buf.value))


def _registry_exe(protocol: str) -> Path | None:
    """The program named by the user's `protocol` choice in the registry (UserChoiceLatest first, then UserChoice)
    and that ProgId's open command, or None."""
    try:
        import winreg
    except ImportError:
        return None
    for choice in ("UserChoiceLatest", "UserChoice"):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{URL_ASSOCIATIONS}\{protocol}\{choice}") as key:
                prog_id = winreg.QueryValueEx(key, "ProgId")[0]
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{prog_id}\shell\open\command") as key:
                command = winreg.QueryValueEx(key, "")[0]
        except (OSError, TypeError, ValueError):
            continue
        if isinstance(command, str) and (exe := _exe_of(command)) is not None:
            return exe
    return None


def default_browser() -> Path | None:
    """The program Windows opens web links with, or None when it can't be read (no choice made, not Windows):
    Windows' own answer first, then the registry; https before http."""
    for find in (_assoc_exe, _registry_exe):
        for protocol in ("https", "http"):
            if (exe := find(protocol)) is not None:
                return exe
    return None


def chromium_name(exe: Path) -> str | None:
    """"Chrome", "Edge", ... for a Chromium-based browser's program; None for any other (Firefox, unknown).
    Opera starts from launcher.exe in its own folder."""
    name = exe.name.lower()
    if name == "launcher.exe" and "opera" in str(exe).lower():
        return "Opera"
    return CHROMIUM.get(name)


def window_browser(settings: config.Settings) -> tuple[Path, str] | None:
    """(program, name) of the browser whose app window shows the manager: the default browser when it is built on
    Chromium; nothing (a normal tab in the default browser) when the default is another browser such as Firefox;
    Edge when the default can't be read."""
    default = default_browser()
    if default is None:
        note(settings, "The default browser can't be read; trying Edge.")
        if EDGE.is_file():
            return EDGE, "Edge"
        note(settings, f"Edge not found at {EDGE}.")
        return None
    name = chromium_name(default)
    if name is None:
        note(settings, f"The default browser ({default.name}) has no app window; opening a tab in it.")
        return None
    if name == "Opera" and default.name.lower() == "launcher.exe":
        default = opera_exe(default) or default   # the launcher hands off and exits: wait on opera.exe itself
    if not default.is_file():
        note(settings, f"The default browser {name} is not at {default}.")
        return None
    return default, name


def _version_key(name: str) -> tuple:
    return tuple(int(p) if p.isdigit() else -1 for p in name.split("."))


def opera_exe(launcher: Path) -> Path | None:
    """opera.exe of the newest version folder beside Opera's launcher.exe (<Opera>\\<version>\\opera.exe), or None.
    The launcher starts it and exits at once, so the manager could not tell when the window closes."""
    try:
        found = [d / "opera.exe" for d in launcher.parent.iterdir() if d.is_dir() and (d / "opera.exe").is_file()]
    except OSError:
        return None
    return max(found, key=lambda p: _version_key(p.parent.name)) if found else None


# flags so a new profile opens straight to the page: no welcome, sign-in or "make me your default" screens
FRESH_PROFILE_FLAGS = ("--no-first-run", "--no-default-browser-check", "--disable-sync",
                       "--disable-features=SigninInterceptBubble,ChromeWhatsNewUI")


def profile_folder(exe: Path, name: str) -> str:
    """The state folder name of a browser's own profile: "edge", "chrome", ... and one per channel ("edge-beta",
    "chrome-sxs": a newer channel upgrades a profile the stable one then refuses). The channel is read from the
    install folder (...\\Edge Beta\\Application\\msedge.exe)."""
    base = name.lower()
    if exe.parent.name.lower() == "application":
        words = exe.parent.parent.name.split()
        if len(words) > 1:
            return base + "-" + "-".join(w.lower() for w in words[1:])
    return base


def open_window(settings: config.Settings, url: str) -> subprocess.Popen | None:
    """The browser's app window (its process): the default browser's when it is built on Chromium (Chrome, Edge,
    Brave, ...), Edge's when the default can't be read; None when the page was opened in a normal tab of the
    default browser instead (Firefox and others, or that window will not start)."""
    pick = window_browser(settings)
    if pick is not None:
        exe, name = pick
        profile = profile_folder(exe, name)   # stable Edge keeps the folder it always had ("edge")
        argv = [str(exe), f"--app={url}", "--user-data-dir=" + str(Path(settings.state) / profile),
                "--window-size=1600,900", *FRESH_PROFILE_FLAGS]
        try:
            window = subprocess.Popen(argv)
        except OSError as err:
            note(settings, f"Cannot start {name} ({err}).")
        else:
            note(settings, f"Opened {url} in a {name} window.")
            return window
    try:
        opened = webbrowser.open(url)
    except webbrowser.Error as err:
        note(settings, f"Cannot open the default browser ({err}).")
        opened = False
    if opened:
        note(settings, f"Opened {url} in the default browser; serving until Quit.")
    else:
        note(settings, f"No browser opened {url}.")
        message_box(f"Show Mod Manager is running, but no browser opened; open {url} in "
                    "your web browser.")
    return None


def _get_json(port: int, path: str, timeout: float):
    """GET http://127.0.0.1:<port><path>: "refused" when nothing accepts the connection,
    "unsure" when it is accepted but no reply comes in `timeout` seconds (or it breaks
    off), else the reply's JSON on a 200, or None for any other reply. http.client, not
    urllib, so no proxy setting gets in the way."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        try:
            conn.connect()
        except ConnectionRefusedError:
            return "refused"
        except OSError:
            return "unsure"
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            body = resp.read(4 * 1024 * 1024)
        except (OSError, http.client.HTTPException):
            return "unsure"
        if resp.status != 200:
            return None
        try:
            return json.loads(body)
        except ValueError:
            return None
    finally:
        conn.close()


def port_owner(port: int, timeout: float = 5.0) -> str:
    """Who has 127.0.0.1:port: "ours" (a manager answers /api/ping, or /api/state for one
    from before /api/ping), "other" only on a definite answer (connection refused, or a
    reply that is not ours), else "unsure": a manager still starting (bound, not serving
    yet) or busy accepts the connection but has not answered."""
    probes = (("/api/ping", lambda d: d == server.PING),
              ("/api/state", lambda d: isinstance(d.get("session"), dict) and "mods" in d))
    for path, ours in probes:
        answer = _get_json(port, path, timeout)
        if answer in ("refused", "unsure"):
            return "other" if answer == "refused" else "unsure"
        if isinstance(answer, dict) and ours(answer):
            return "ours"
    return "other"


def wait_for_exit(app: server.App, edge: subprocess.Popen | None, launched: float) -> None:
    """Return when the manager should stop: POST /api/quit, or the window we opened
    was closed and no Play/build is under way. An Edge that exits within
    HANDOFF_SECONDS handed off to an open window: then only /api/quit ends it. So does
    no Edge at all (`edge` None: the default browser has the page, and closing its tab
    leaves the manager serving; starting it again opens a new tab)."""
    while not app.quit.wait(0.5):
        if edge is None or edge.poll() is None:
            continue
        if time.monotonic() - launched < HANDOFF_SECONDS:
            note(app.settings, "The browser handed the window to one already open; serving until "
                               "Quit.")
            edge = None
            continue
        while app.session.status in launcher.BUSY:
            if app.quit.wait(1):
                return
        return


def recover(app: server.App) -> None:
    """Put back what a mod download or removal left half done when the manager stopped (only
    the instance that serves runs this, before the page can start another one); a failure
    shows in the page's status line."""
    settings = app.settings
    try:
        releases.recover(settings, lambda line: note(settings, line))
    except releases.ReleaseError as err:
        note(settings, str(err))
        app.session.set("error", str(err))


def moved(settings: config.Settings) -> str:
    """What to say of the All Equipment mod once it is put away; true at the time it is asked."""
    if extras.unlocks_at_play(settings):
        then = ", and the next PLAY unlocks all the equipment."
    elif extras.state(settings)["equipment"] != "owned":
        then = ", and your equipment stays as it is."
    elif settings.keep_equipment_unlocked:
        then = ", and all the equipment is unlocked."
    else:
        then = ". The mod was off, but the equipment is still unlocked; you can change that there."
    return f"The All Equipment mod is now SETTINGS > OFFLINE EXTRAS{then}"


def take_over(app: server.App) -> bool:
    """Put the old All Equipment mod away for good (extras.take_over) and say so; whether it did. Never raises: the
    manager starts."""
    settings = app.settings
    try:
        if extras.take_over(settings, lambda line: note(settings, line), SETTINGS):
            if app.session.status == "idle":
                app.session.set("idle", moved(settings))
            return True
    except Exception as err:
        note(settings, f"The All Equipment mod could not be put away ({type(err).__name__}: {err}).")
    return False


def main(serving: threading.Event | None = None) -> int:
    """Serve and show the manager; `serving` is set once the page is served."""
    settings = config.with_found_setup(config.load(SETTINGS), SETTINGS)
    url = f"http://127.0.0.1:{settings.port}/"
    app = server.App(settings, SETTINGS)
    try:
        httpd = server.make_server(app, settings.port)
    except OSError as err:
        owner = port_owner(settings.port)
        if owner != "other":  # the manager is already running (or likely is): show its window
            if owner == "unsure":
                note(settings, f"Port {settings.port} is taken and gave no clear answer; "
                               "opening the window anyway.")
            open_window(settings, url)
            return 0
        note(settings, f"Cannot use port {settings.port} ({err}); another program has it.")
        other = 8646 if settings.port != 8646 else 8647
        message_box(f"Show Mod Manager cannot start because another program is using port "
                    f"{settings.port}; set \"port\" to another number, such as {other}, in "
                    f"{SETTINGS} (if that file is missing, create it holding "
                    f"{{\"port\": {other}}}) and start it again.")
        return 1
    rotate_log(settings)  # only the instance that serves: a second one just shows the window
    updated = selfupdate.recover(settings, lambda line: note(settings, line))
    recover(app)
    app.support.finish()   # a backup of the saves that was being put back
    builtin.ensure(settings)  # Music+ and Developer come with the manager (off), once the swaps above are settled
    taken = take_over(app)
    if updated and app.session.status == "idle":
        app.session.set("error" if updated.startswith(selfupdate.UNDO_FAILED) else "idle",
                        f"{updated} {app.session.message}".rstrip())
    # UPDATE EVERYTHING that was begun: by itself right after its manager step
    app.go_on_updating(updated, lambda: moved(app.settings) if taken else "")
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    note(settings, f"Serving {url}")
    if serving is not None:
        serving.set()
    try:
        app.refresh_in_background()
        app.check_newer_in_background()   # a dev copy (no release.json) never asks GitHub
        launched = time.monotonic()
        edge = open_window(settings, url)
        wait_for_exit(app, edge, launched)
    except KeyboardInterrupt:
        pass
    finally:
        launcher.shutdown(app.session)
        httpd.shutdown()
        httpd.server_close()
        note(app.settings, "Stopped.")
    return 0


def run() -> int:
    """main(), with any startup failure written to manager.log and shown in a message
    box instead of pythonw exiting silently ("could not start", or "stopped because of
    an error" once the page was served). The exit code: 0, or 1 on a failure."""
    serving = threading.Event()
    try:
        return main(serving) or 0
    except KeyboardInterrupt:
        return 0
    except Exception as err:
        what, head = (("stopped because of an error", "Stopped because of an error")
                      if serving.is_set() else ("could not start", "Could not start"))
        log = Path(config.load(SETTINGS).state) / "logs" / "manager.log"
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            with open(log, "a", encoding="utf-8") as f:
                f.write(f"[manager {datetime.now():%Y-%m-%d %H:%M:%S}] {head}:\n"
                        f"{traceback.format_exc()}")
        except OSError:
            message_box(f"Show Mod Manager {what}: {err}")
        else:
            message_box(f"Show Mod Manager {what}; the details are in {log}.")
        return 1


if __name__ == "__main__":
    sys.exit(run())
