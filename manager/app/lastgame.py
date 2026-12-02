"""What the last game says about the code mods: how often each set's code ran (codemods-runs.txt beside mlb.exe, written
by the runtime's code mod list, mod/code-menu) and numbers the game itself printed into its log (logs\\mlb.log beside
mlb.exe, game 1.0.20):
  hits: `Hit Type: <TYPE>` then `AutoHit::m_fPowerMPH = <mph>f;` and `AutoHit::m_fAirDensity = <density>f;`
        (a hit whose type is BUNT counts as a bunt);
  pitches: the pitch-movement line, `Movement: <x>, <y>, (<distance> ft)` (how far the pitch ended from where it
        was aimed);
  swings: the `{CrossXY: ..., ErrorMag: <n>}` line under `BATTER SWING DIAGNOSTICS` (how far the PCI was off).
Only numbers the log had are given; the rest are None."""
import os
import re
from pathlib import Path

RUNS = "codemods-runs.txt"
LOG = Path("logs") / "mlb.log"
MAX_LOG = 256 << 20   # a log larger than this is not read

_HIT_TYPE = re.compile(r"Hit Type: ([A-Z_ ]+?)\s*$", re.M)
_POWER = re.compile(r"AutoHit::m_fPowerMPH\s*=\s*(-?[0-9.]+)f?;")
_AIR = re.compile(r"AutoHit::m_fAirDensity\s*=\s*(-?[0-9.]+)f?;")
_MOVE = re.compile(r"Movement:[^(\n]*\(([-0-9.]+) ft\)")   # the pitch-movement line: its distance at the end
_ERROR = re.compile(r"\{CrossXY: .*ErrorMag: (-?[0-9.]+)\}")
_EVENT = re.compile("|".join(f"(?P<{n}>{p.pattern})" for n, p in
                             (("type", _HIT_TYPE), ("power", _POWER), ("air", _AIR), ("move", _MOVE), ("err", _ERROR))),
                    re.M)

_cache: dict[str, tuple] = {}


def forget() -> None:
    _cache.clear()


def _float(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def values(text: str) -> dict:
    """{"hits", "hardest_hit", "bunts", "hardest_bunt", "air_density" (mean over hits), "pitches", "pitch_break"
    (mean feet), "swings", "pci_error" (the last swing's)} from a game log's text."""
    hit_type, powers, bunts, air, moves, errors = None, [], [], [], [], []
    for m in _EVENT.finditer(text):
        kind = m.lastgroup
        if kind == "type":
            hit_type = m.group(m.lastindex + 1).strip()
            continue
        v = _float(m.group(m.lastindex + 1))
        if v is None:
            continue
        if kind == "power":
            (bunts if hit_type == "BUNT" else powers).append(v)
            hit_type = None
        elif kind == "air":
            air.append(v)
        elif kind == "move":
            moves.append(v)
        elif kind == "err":
            errors.append(v)
    return {"hits": len(powers), "hardest_hit": max(powers) if powers else None,
            "bunts": len(bunts), "hardest_bunt": max(bunts) if bunts else None,
            "air_density": sum(air) / len(air) if air else None,
            "pitches": len(moves), "pitch_break": sum(moves) / len(moves) if moves else None,
            "swings": len(errors), "pci_error": errors[-1] if errors else None}


def _runs_lines(folder) -> list[tuple[str, str]] | None:
    try:
        text = (Path(folder) / RUNS).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    out = []
    for raw in text.splitlines():
        key, sep, value = raw.strip().partition("=")
        if sep and key and not key.startswith("#") and value.strip().isdigit():
            out.append((key.strip(), value.strip()))
    return out


def runs(folder) -> dict[str, int] | None:
    """{set: runs} from codemods-runs.txt in the exe's folder; None without the file."""
    lines = _runs_lines(folder)
    return None if lines is None else {k: int(v) for k, v in lines if not k.startswith("on.")}


def was_on(folder) -> dict[str, bool] | None:
    """{set: whether it was on at any time in that game} (the runs file's on.<set> lines); None without the file."""
    lines = _runs_lines(folder)
    return None if lines is None else {k[3:]: v != "0" for k, v in lines if k.startswith("on.")}


def _stamp(path: Path):
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


def read(folder, running: bool = False) -> dict:
    """{"runs": runs(folder), "on": was_on(folder), "values": values() of logs\\mlb.log or None, "when": the log's
    time (seconds) or None, "in_progress": running}; the log is read again only when its size or time changed, and
    never while a game runs (`running`: the values of the last read, or None)."""
    log = Path(folder) / LOG
    key = os.path.normcase(os.path.abspath(log))
    out = {"runs": runs(folder), "on": was_on(folder), "values": None, "when": None, "in_progress": running}
    if running:
        cached = _cache.get(key)
        if cached is not None:
            out["values"], out["when"] = cached[1], cached[0][1] // 1_000_000_000
        return out
    stamp = _stamp(log)
    if stamp is None or stamp[0] > MAX_LOG:
        return out
    cached = _cache.get(key)
    if cached is None or cached[0] != stamp:
        try:
            text = log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return out
        cached = _cache[key] = (stamp, values(text))
    out["values"], out["when"] = cached[1], stamp[1] // 1_000_000_000
    return out
