"""SHARE: pack a mod into a zip that other players can add, and point at the form that submits it.

A share zip holds only what any manager can take in without running anything: mod.json (its name, author,
version, description and workspace; settings that point at files the zip leaves out are dropped), a readme,
a licence, preview.png, textures/**.png and .exr, rosters/*.json, layouts/*.json and code/*.patch. Whole game files
(romfs/), programs and everything else stay out, and the answer lists what was left out so the modder knows.
Before it is kept, the zip is added to a throw-away mods folder with the import's own checks, so a share zip
always reads back as a mod. It is saved in "Shared mods" beside the manager (beside the state folder)."""
import json
import os
import tempfile
import zipfile
from pathlib import Path

from . import builder, config, mods, transfer
from .config import Settings

OUT_DIR = "Shared mods"
MAX_BYTES = 300 * 1000 * 1000
KEEP_KEYS = ("name", "author", "version", "description", "workspace")
FORM = "https://github.com/{repo}/issues/new?template=share-a-mod.yml"
PARTS = (("textures", "textures", {".png", ".exr"}, True), ("rosters", "rosters", {".json"}, False),
         ("layouts", "layouts", {".json"}, False), ("code", "code", {".patch"}, False))


class ShareError(Exception):
    """A plain sentence: nothing was saved."""


def out_dir(settings: Settings) -> Path:
    """Where share zips go: "Shared mods" beside the state folder (beside the manager, as installed)."""
    return Path(settings.state).parent / OUT_DIR


def form_url(repo: str = config.PROJECT_REPO) -> str:
    return FORM.format(repo=repo)


def _is_readme(name: str) -> bool:
    stem, _, ext = name.lower().partition(".")
    return stem == "readme" and ext in ("", "md", "txt")


def _is_licence(name: str) -> bool:
    stem, _, ext = name.lower().partition(".")
    return stem in ("license", "licence", "copying") and ext in ("", "md", "txt")


def _walk(root: Path, deep: bool) -> list[Path]:
    """The files under `root` (only its own when not `deep`), sorted; links, junctions and other reparse points,
    files or folders, are never followed or taken."""
    out = []
    try:
        entries = list(root.iterdir())
    except OSError:
        return out
    for path in entries:
        if builder._is_link(path):
            continue
        if path.is_dir():
            if deep:
                out += _walk(path, True)
        elif path.is_file():
            out.append(path)
    return sorted(out)


def plan(mod: mods.Mod) -> tuple[dict[str, Path], list[str], list[str]]:
    """({path in the zip: file}, files left out (relative to the mod folder), mod.json settings left out)."""
    folder = Path(mod.folder)
    keep: dict[str, Path] = {}
    for attr, name, suffixes, deep in PARTS:
        part = getattr(mod, attr)
        if part is None or not Path(part).is_dir():
            continue
        for path in _walk(Path(part), deep):
            if path.suffix.lower() in suffixes:
                keep[f"{name}/{path.relative_to(part).as_posix()}"] = path
    for path in sorted(folder.iterdir()):
        if path.is_file() and not path.is_symlink() and (_is_readme(path.name) or _is_licence(path.name)):
            keep[path.name] = path
    preview = mod.preview
    if preview is not None and preview.suffix.lower() == ".png" and preview.resolve() not in \
            {p.resolve() for p in keep.values()}:
        keep["preview.png"] = preview
    used = {p.resolve() for p in keep.values()} | {(folder / "mod.json").resolve()}
    left = []
    for path in _walk(folder, True):
        if path.resolve() not in used and path.name.lower() not in transfer.JUNK_FILES:
            left.append(path.relative_to(folder).as_posix())
    data = json.loads((folder / "mod.json").read_text(encoding="utf-8-sig"))
    dropped = [k for k in data if k not in KEEP_KEYS and k not in ("textures", "rosters", "layouts", "code",
                                                                     "preview", "shared_id")]
    return keep, left, dropped


def _manifest(mod: mods.Mod) -> bytes:
    data = json.loads((Path(mod.folder) / "mod.json").read_text(encoding="utf-8-sig"))
    return (json.dumps({k: data[k] for k in KEEP_KEYS if k in data}, indent=2, ensure_ascii=False)
            + "\n").encode("utf-8")


def summary(left: list[str]) -> list[dict]:
    """Left-out files grouped by their top folder: [{"path": "romfs/", "files": 12}, {"path": "notes.txt", ...}]."""
    groups: dict[str, int] = {}
    for rel in left:
        top = rel.split("/")[0] + ("/" if "/" in rel else "")
        groups[top] = groups.get(top, 0) + 1
    return [{"path": k, "files": v} for k, v in groups.items()]


def pack(mod: mods.Mod, settings: Settings) -> dict:
    """Save `mod`'s share zip; {"path", "files" (how many went in), "left_out" (summary), "settings_left_out"}.
    ShareError, nothing saved, when it cannot be shared."""
    folder = Path(mod.folder)
    try:
        data = json.loads((folder / "mod.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as err:
        raise ShareError(f"{mod.name}'s mod.json cannot be read ({err}).") from None
    if transfer.unsafe_manifest(data):
        raise ShareError(f"{mod.name} runs programs, so it can't be shared as a zip; only mods that change game "
                         "files and code can.")
    keep, left, dropped = plan(mod)
    if not any(k.split("/")[0] in ("textures", "rosters", "layouts", "code") for k in keep):
        raise ShareError(f"{mod.name} has nothing a share zip can carry (pictures in textures/, rosters/, "
                         "layouts/ or code/), so there is nothing to share.")
    total = sum(p.stat().st_size for p in keep.values())
    if total > MAX_BYTES:
        raise ShareError(f"{mod.name} is too big to share (over {MAX_BYTES // 1000000} MB).")
    out = out_dir(settings)
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{folder.name}.zip"
    with tempfile.TemporaryDirectory(prefix="share-", dir=out) as tmp:
        tmp = Path(tmp)
        temp_zip = tmp / target.name
        with zipfile.ZipFile(temp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(f"{folder.name}/mod.json", _manifest(mod))
            for rel, path in sorted(keep.items()):
                zf.write(path, f"{folder.name}/{rel}")
        trial = Settings(mods=tmp / "mods", state=tmp / "state")
        try:
            transfer.import_zip(temp_zip, trial)
        except transfer.TransferError as err:
            raise ShareError(f"The share zip of {mod.name} would not add as a mod ({err}).") from None
        os.replace(temp_zip, target)
    return {"path": str(target), "files": len(keep) + 1, "left_out": summary(left), "settings_left_out": dropped}


def open_out(settings: Settings) -> None:
    """Show the Shared mods folder (best effort)."""
    try:
        os.startfile(str(out_dir(settings)))
    except OSError:
        pass

