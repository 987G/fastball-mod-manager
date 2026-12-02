"""Builds tools/musicplus-helper/musicplus-helper.exe, the Music+ start-point helper, from helper.c.

  python -I tools/musicplus-helper/build.py [--toolchain <llvm-mingw folder>]

The compiler is the llvm-mingw clang of the Fastball setup: --toolchain if given, else the setup folder in the
manager's state/settings.json ("setup"), else a Fastball setup folder (MLBTS-Setup-*) beside the manager. Only the
standard library is used; the release tooling calls build() too.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent                    # the manager
SOURCE = HERE / "helper.c"
EXE = HERE / "musicplus-helper.exe"
LIBS = ["mfplat", "mfreadwrite", "mfuuid", "ole32", "oleaut32", "propsys", "shlwapi", "shell32", "winhttp", "uuid"]
FLAGS = ["-O2", "-std=c11", "-municode", "-Wall", "-Wno-unknown-pragmas", "-s", "-static"]


class BuildError(Exception):
    pass


def _clang(toolchain: Path) -> Path | None:
    for name in ("x86_64-w64-mingw32-clang.exe", "clang.exe"):
        exe = Path(toolchain) / "bin" / name
        if exe.is_file():
            return exe
    return None


def toolchains(root: Path = ROOT) -> list[Path]:
    """Where llvm-mingw may be, in order: the setup in the manager's settings, then setups beside the manager."""
    out = []
    try:
        setup = json.loads((root / "state" / "settings.json").read_text(encoding="utf-8")).get("setup")
        if isinstance(setup, str) and setup:
            out.append(Path(setup) / "llvm")
    except (OSError, ValueError, AttributeError):
        pass
    for base in (root.parent, root.parent.parent):
        try:
            out += [p / "llvm" for p in sorted(base.glob("MLBTS-Setup-*"), reverse=True) if p.is_dir()]
        except OSError:
            pass
    return out


def find_clang(toolchain: Path | None = None) -> Path:
    for tc in ([Path(toolchain)] if toolchain else toolchains()):
        exe = _clang(tc)
        if exe:
            return exe
    raise BuildError("No llvm-mingw clang found: pass --toolchain <the Fastball setup's llvm folder>.")


def build(toolchain: Path | None = None, out: Path = EXE) -> Path:
    clang = find_clang(toolchain)
    cmd = [str(clang), *FLAGS, str(SOURCE), "-o", str(out), *("-l" + lib for lib in LIBS)]
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0 or not Path(out).is_file():
        raise BuildError("clang failed:\n" + (r.stderr or r.stdout))
    if r.stderr.strip():
        print(r.stderr.strip(), file=sys.stderr)
    return Path(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build the Music+ start-point helper.")
    ap.add_argument("--toolchain", type=Path, help="llvm-mingw folder (the Fastball setup's llvm)")
    ap.add_argument("--out", type=Path, default=EXE)
    a = ap.parse_args(argv)
    try:
        exe = build(a.toolchain, a.out)
    except BuildError as err:
        print(err, file=sys.stderr)
        return 1
    print(f"built {exe} ({exe.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
