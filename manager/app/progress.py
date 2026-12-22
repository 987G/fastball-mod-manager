"""The state of a long job's progress bar: which step of how many, what it is doing, its count and the time left.

A job makes one Progress, puts it in the session (launcher.Session.progress) and reports to it; /api/state shows
its snapshot() and the session drops it when the job ends. The steps' lengths cannot be compared beforehand, so there
is no count over the whole job: each stage (what one step does at a time) has its own, or none."""
import threading
import time
from collections import deque

WINDOW = 60.0      # seconds: the time left comes from the speed of the last WINDOW
SETTLE = 20.0      # seconds of one stage before a time left is shown
EVERY = 1.0        # seconds between two kept samples


def megabytes(text: str, done, total) -> tuple:
    """A report in bytes as (text, done, total) in MB; one without a count stays as it is."""
    if done is None or not total:
        return text, None, None
    return f"{text} (MB)", round(done / 1e6, 1), round(total / 1e6, 1)


class Progress:
    """One job's bar. `clock` (seconds) is a parameter so that tests need no waiting."""

    def __init__(self, steps: int, clock=time.monotonic):
        self._lock, self._clock = threading.Lock(), clock
        self._steps = steps
        self._step, self._title = 1, ""
        self._stage()

    def _stage(self, text: str = "", done=None, total=None) -> None:
        self._text, self._done, self._total = text, done, total
        self._began = self._clock()
        self._samples = deque([(self._began, done)])   # (when, done), oldest first

    def step(self, number: int, title: str, steps: int | None = None) -> None:
        """Step `number` starts; `steps` when how many there are is known better now."""
        with self._lock:
            self._step, self._title, self._steps = number, title, steps or self._steps
            self._stage()

    def tell(self, text: str, done=None, total=None) -> None:
        """What the step does now, and how much of it is done when that is known (None or no total: it is not).
        A count that goes on is the same stage whatever its text says ("120 of 300 pictures"): one that starts again,
        or another text with another total, is the next one."""
        if done is None or not total:
            done = total = None
        with self._lock:
            goes_on = (done is not None and self._done is not None and done >= self._done
                       and (text == self._text or total == self._total))
            if not goes_on:
                self._stage(text, done, total)
                return
            self._text, self._done, self._total = text, done, total
            now = self._clock()
            if now - self._samples[-1][0] >= EVERY:
                self._samples.append((now, done))
            self._trim(now)

    def _trim(self, now: float) -> None:
        """Drop the samples older than WINDOW, but the newest of those: the speed starts there."""
        while len(self._samples) > 1 and self._samples[1][0] <= now - WINDOW:
            self._samples.popleft()

    def _left(self) -> int | None:
        now = self._clock()
        if self._done is None or now - self._began < SETTLE:
            return None
        if self._done >= self._total:
            return 0
        self._trim(now)
        since, before = self._samples[0]
        if self._done <= before or now <= since:
            return None
        return round((self._total - self._done) * (now - since) / (self._done - before))

    def snapshot(self) -> dict:
        """{"title", "step", "steps", "text", "done", "total", "left"}: done and total are None in a stage without a
        count; left is in seconds, None until SETTLE seconds into a stage, without a count, or when nothing moves."""
        with self._lock:
            return {"title": self._title, "step": self._step, "steps": self._steps, "text": self._text,
                    "done": self._done, "total": self._total, "left": self._left()}
