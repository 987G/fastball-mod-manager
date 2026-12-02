"""The manager's own modules import each other relatively, so the package works under any name (the release's
packaging check imports it from the exported tree, where `app` is not on the path)."""
import re
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
ABSOLUTE = re.compile(r"^\s*(?:from\s+app(?:\.|\s)|import\s+app\b)", re.M)


class RelativeImportTests(unittest.TestCase):
    def test_no_module_imports_app_by_name(self):
        found = [f"{p.relative_to(APP.parent)}:{text[:m.start()].count(chr(10)) + 1}"
                 for p in sorted(APP.rglob("*.py")) if "__pycache__" not in p.parts
                 for text in [p.read_text(encoding="utf-8")] for m in ABSOLUTE.finditer(text)]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
