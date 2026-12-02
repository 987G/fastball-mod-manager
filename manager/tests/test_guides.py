"""The public guides (docs/public/guides): the design example is our own Slate Bar starter, and it reads as a design."""
import json
import re
import unittest
from pathlib import Path

from app.layouts import design as dz

REPO = Path(__file__).resolve().parent.parent
# the public docs: docs/public in the developer copy, the root of the public repository (the manager is in manager/)
PUBLIC = REPO / "docs" / "public" if (REPO / "docs" / "public").is_dir() else REPO.parent
GUIDES = PUBLIC / "guides"
CONFIG = REPO / "tools" / "release-config.json"   # private: only in the developer copy
# what a player would be sent after while a mod is held back from the release (tools/release-config.json "hold"):
# the mod by name and what only it makes possible; ARCADE ROSTERS is the manager's own roster tool, not the mod
HELD_WORDS = {"arcade": re.compile(r'\bArcade\b|(?i:\bmoonshot\b)|\["arcade"\]|\barcade/'),
              "developer": re.compile(r"(?i:\bDeveloper mod\b)")}
FENCE = re.compile(r"```json\s*\n(.*?)```", re.S)


class GuidesTest(unittest.TestCase):
    def test_scorebug_example_is_our_slate_bar(self):
        text = (GUIDES / "SCOREBUGS.md").read_text(encoding="utf-8")
        blocks = []
        for b in FENCE.findall(text):
            try:
                blocks.append(json.loads(b))
            except ValueError:      # an excerpt with "..." in it
                continue
        designs = [b for b in blocks if isinstance(b, dict) and "pieces" in b]
        self.assertEqual(len(designs), 1)
        self.assertEqual(designs[0], dz.STARTERS["Slate Bar"])
        dz.check(designs[0])


    @unittest.skipUnless(CONFIG.is_file(), "the release config is only in the developer copy")
    def test_held_mods_are_never_offered(self):
        """A held mod can't be downloaded, so the public docs and the screens never point a player at it."""
        config = json.loads(CONFIG.read_text(encoding="utf-8"))
        held = [m for m, e in config["mods"].items() if e.get("hold")]
        self.assertTrue(held)
        files = sorted(PUBLIC.rglob("*.md")) + sorted((REPO / "web").glob("*.js"))             + sorted((REPO / "web").glob("*.html"))
        found = []
        for mod_id in held:
            words = HELD_WORDS[mod_id]
            for path in files:
                for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                    if mod_id == "arcade" and path.name == "ROSTER-FILES.md" and '"arcade":' in line:
                        continue   # the roster file's "arcade" key (ARCADE ROSTERS), not the mod
                    if words.search(line.replace("ARCADE ROSTERS", "").replace("Arcade Rosters", "")):
                        found.append(f"{path.relative_to(REPO)}:{no}")
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
