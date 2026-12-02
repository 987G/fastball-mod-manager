"""All Equipment: every Road to the Show equipment item is owned.

Runs Fastball's own equipment tool (tools/equipment/equipment.py in the Fastball setup folder) under the setup's
Python, which has the numpy and lz4 the item pictures need.

    python -E -s all_equipment.py install|uninstall|status --game <game folder> --state <manager state folder>

Fastball's setup may already list every item without owning any (its offline Packages hand them out), may own them
all, or may not have added them. install remembers which (state/all-equipment-before.json) and uninstall puts that
back: listed but not owned, left owned, or taken out.
"""
import argparse
import functools
import json
import os
import re
import subprocess
import sys
from pathlib import Path

RECORD = "all-equipment-before.json"
print = functools.partial(print, flush=True)   # our lines stay in order with the tool's
STATUS = re.compile(r"equipment: (\d+) items, (\d+) owned")


def setup_folder(state: Path) -> Path:
    """The Fastball setup folder from the manager's settings; exits with a plain sentence when it is missing."""
    try:
        setup = json.loads((state / "settings.json").read_text(encoding="utf-8")).get("setup")
    except (OSError, ValueError, AttributeError):
        setup = None
    if not setup:
        sys.exit("All Equipment needs the Fastball setup folder: set Setup folder in SETTINGS.")
    folder = Path(setup)
    if not (folder / "tools" / "equipment" / "equipment.py").is_file() or not (folder / "python" / "python.exe").is_file():
        sys.exit(f"{folder} has no equipment tool: set Setup folder in SETTINGS to the folder with Fastball.exe.")
    return folder


def tool(setup: Path, game: Path, *args: str, capture: bool = False) -> str:
    """Run Fastball's equipment tool; exits with its code when it fails."""
    cmd = [str(setup / "python" / "python.exe"), "-I", str(setup / "tools" / "equipment" / "equipment.py"),
           *args, "--game", str(game)]
    if capture:
        done = subprocess.run(cmd, capture_output=True, text=True)
        if done.returncode:
            sys.stderr.write(done.stdout + done.stderr)
            sys.exit(done.returncode)
        return done.stdout
    if subprocess.run(cmd).returncode:
        sys.exit("Fastball's equipment tool failed (its lines are above).")
    return ""


def standing(setup: Path, game: Path) -> str:
    """"owned" (every listed item owned), "listed" (listed, not all owned) or "none" (not added)."""
    found = STATUS.search(tool(setup, game, "status", capture=True))
    if not found:
        return "none"
    items, owned = int(found[1]), int(found[2])
    return "owned" if items and owned >= items else "listed"


def write_record(state: Path, before: str) -> None:
    tmp = state / (RECORD + ".tmp")
    tmp.write_text(json.dumps({"before": before}), encoding="utf-8")
    os.replace(tmp, state / RECORD)


def read_record(state: Path) -> str:
    try:
        before = json.loads((state / RECORD).read_text(encoding="utf-8")).get("before")
    except (OSError, ValueError, AttributeError):
        before = None
    # no record: listed but not owned keeps the catalog the offline Packages hand items out from
    return before if before in ("owned", "listed", "none") else "listed"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["install", "uninstall", "status"])
    ap.add_argument("--game", type=Path, required=True)
    ap.add_argument("--state", type=Path, required=True)
    a = ap.parse_args()
    setup = setup_folder(a.state)
    now = standing(setup, a.game)
    if a.action == "status":
        print("all equipment: owned" if now == "owned" else f"all equipment: not owned ({now})")
    elif a.action == "install":
        if now == "owned":
            print("all equipment: every item is owned already")
            if not (a.state / RECORD).exists():
                write_record(a.state, "owned")
            return
        write_record(a.state, now)
        print("all equipment: adding every item as owned (the first time, the item pictures take a few minutes)")
        tool(setup, a.game, "install")
        print("all equipment: owned")
    else:
        before = read_record(a.state)
        if before == "owned":
            print("all equipment: Fastball's setup owns every item, so they stay owned")
        elif before == "listed":
            tool(setup, a.game, "install", "--no-own")
        else:
            tool(setup, a.game, "uninstall")
        (a.state / RECORD).unlink(missing_ok=True)
        print(f"all equipment: back as before ({before})")


if __name__ == "__main__":
    main()
