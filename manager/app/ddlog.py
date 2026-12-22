"""The counts of Diamond Dynasty's downloads, from the log of Fastball's setup.

The setup's JSON events name each download but never how far it is: that is only in the lines of its tools
(tools/packages, tools/equipment), which it copies into the log its "start" event names. count() reads one line of
those tools; a Follower reads that log while it grows and tells a progress bar (progress.Progress)."""
import re
import threading
from pathlib import Path

EVERY = 0.5   # seconds between two looks at the log
_TIME = re.compile(r"\[ *\d+\.\d+\] ?", re.ASCII)   # what the setup puts before each line
# A line of the setup itself, not of a tool (those are indented): the next stage began
_STAGE = re.compile(r"\[ *\d+\.\d+\] (?!run: )\S", re.ASCII)
_COUNTS = tuple((re.compile(pattern, re.ASCII), text) for pattern, text in (
    (r"import: page (\d+)/(\d+)", "Reading the card list"),                            # card_import26.py
    (r"import: pictures (\d+)/(\d+)(?: \d+ bytes)?", "Downloading card pictures"),     # card_art26.py
    (r"packed (\d+)/(\d+)", "Packing the card pictures"),                              # pack_card_art.py
    (r"pictures: (\d+) of (\d+)(?:, about .*| in .*)?", "Making the item pictures"),   # equipment/pictures.py
))
_LIST = re.compile(r"([a-z][a-z ]*): page (\d+) of (\d+)(?:, \d+ items)?", re.ASCII)   # fetch_cosmetics.py
_LISTS = {"equipment": "equipment list", "unlockable": "list of unlockables", "sponsorship": "list of sponsorships",
          "stadium": "list of stadiums"}
# What follows the end of a count without a line of its own, for over a minute
_NEXT = {"Reading the equipment list": "Downloading the equipment pictures"}


def count(line: str) -> tuple[str, int, int] | None:
    """(what is being done, done, total) of a tool's line, with or without the log's time before it; None for a line
    that counts nothing."""
    time = _TIME.match(line)
    line = line[time.end() if time else 0:].strip()
    for pattern, text in _COUNTS:
        found = pattern.fullmatch(line)
        if found:
            done, total = int(found[1]), int(found[2])
            break
    else:
        found = _LIST.fullmatch(line)
        if not found:
            return None
        text, done, total = f"Reading the {_LISTS.get(found[1], found[1])}", int(found[2]), int(found[3])
    return (text, done, total) if 0 < total and done <= total else None


class Follower:
    """Tells `progress` (its tell(text, done, total)) the newest count of the log at `path`, from start() to stop().
    The log may not exist yet; only whole lines count."""

    def __init__(self, path: Path, progress):
        self._path, self._progress = Path(path), progress
        self._at, self._rest = 0, b""
        self._end = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Ends the thread; nothing is told after this."""
        self._end.set()
        if self._thread.is_alive():
            self._thread.join()

    def _run(self) -> None:
        while not self._end.is_set():
            newest = self._look()
            if newest:
                text, done, total = newest
                if done == total and text in _NEXT:
                    text, done, total = _NEXT[text], None, None
                self._progress.tell(text, done, total)
            self._end.wait(EVERY)

    def _look(self) -> tuple[str, int, int] | None:
        """The last count among the lines written since the last look, None when a new stage began after it: the
        setup's own event has told that one already."""
        try:
            with open(self._path, "rb") as f:
                f.seek(self._at)
                data = f.read()
        except OSError:
            return None   # not there yet, or held for a moment
        self._at += len(data)
        *lines, self._rest = (self._rest + data).split(b"\n")
        newest = None
        for raw in lines:
            line = raw.decode("utf-8", errors="replace")
            found = count(line)
            if found or _STAGE.match(line):
                newest = found
        return newest
