"""tools/package.py's vgmstream hook: switched off by default (tools/release-config.json), and when a release turns it
on, the pinned vgmstream zip goes into the manager zip under tools/vgmstream/ with its licence text appended to
THIRD_PARTY_NOTICES.md. Nothing is downloaded here: the zips are made by the tests."""
import io
import json
import unittest
import zipfile
from pathlib import Path

from tests import test_package as tp
from tests.test_package import REPO, TAG, TOOLS, package, put, sha

PIN = {"include": True, "tag": "r2168", "url": "https://example.invalid/vgmstream-win64.zip", "sha256": "a" * 64,
       "size": 1}


def make_vgm(path: Path, files=None) -> Path:
    files = files if files is not None else {"vgmstream-cli.exe": b"MZ cli", "libatrac9.dll": b"MZ a9",
                                             "COPYING": "Copyright (c) the vgmstream authors\nISC licence text\n",
                                             "licenses/ffmpeg.txt": "LGPL text\n", "README.md": "readme\n"}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return put(path, buf.getvalue())


class VgmstreamHookTests(unittest.TestCase):
    setUp = tp.PackageTests.setUp            # the same exported tree, runtime and embeddable Python as test_package
    run_package = tp.PackageTests.run_package
    names = tp.PackageTests.names
    read = tp.PackageTests.read

    @unittest.skipUnless((TOOLS / "release-config.json").is_file(), "the release config is only in the developer copy")
    def test_vgmstream_off_by_default(self):
        config = json.loads((TOOLS / "release-config.json").read_text(encoding="utf-8"))
        block = config["vgmstream"]
        self.assertIs(block["include"], False)
        self.assertTrue(block["url"].startswith("https://github.com/vgmstream/vgmstream/releases/download/"))
        self.assertEqual(len(block["sha256"]), 64)
        self.assertIsNone(package.vgmstream_pin(config))
        self.assertIsNone(package.vgmstream_pin({}))
        self.run_package()
        names = self.names(f"ShowModManager-{TAG}.zip")
        self.assertFalse([n for n in names if n.startswith("tools/vgmstream/")])

    def test_vgmstream_pin_checked(self):
        self.assertEqual(package.vgmstream_pin({"vgmstream": PIN})["tag"], "r2168")
        for bad in ({**PIN, "sha256": "xyz"}, {**PIN, "url": "http://insecure/x.zip"}, {**PIN, "include": "yes"}):
            with self.assertRaises(package.PackageError):
                package.vgmstream_pin({"vgmstream": bad})

    def test_vgmstream_members_and_notice(self):
        vgm = make_vgm(self.tmp / "vgm.zip")
        self.run_package(vgmstream=vgm, vgmstream_pin=PIN)
        manager = f"ShowModManager-{TAG}.zip"
        names = self.names(manager)
        for n in ("tools/vgmstream/vgmstream-cli.exe", "tools/vgmstream/libatrac9.dll", "tools/vgmstream/COPYING",
                  "tools/vgmstream/licenses/ffmpeg.txt"):
            self.assertIn(n, names)
        notices = self.read(manager, "THIRD_PARTY_NOTICES.md").decode("utf-8")
        self.assertTrue(notices.startswith("# Third-party notices\n"))
        self.assertIn("## vgmstream", notices)
        self.assertIn("r2168", notices)
        self.assertIn(PIN["url"], notices)
        self.assertIn("ISC licence text", notices)
        self.assertIn("LGPL text", notices)
        runtime = [n for n in self.names_all() if n.startswith("runtime-")][0]
        self.assertNotIn("vgmstream", self.read(runtime, "THIRD_PARTY_NOTICES.md").decode("utf-8"))
        files = package.vgmstream_files(vgm)
        self.assertEqual(files["tools/vgmstream/vgmstream-cli.exe"], sha(b"MZ cli"))

    def names_all(self):
        return sorted(p.name for p in self.out.iterdir())

    def test_vgmstream_zip_without_licence_refused(self):
        vgm = make_vgm(self.tmp / "vgm.zip", {"vgmstream-cli.exe": b"MZ", "README.md": "readme"})
        with self.assertRaises(package.PackageError) as ctx:
            self.run_package(vgmstream=vgm, vgmstream_pin=PIN)
        self.assertIn("licence", str(ctx.exception))
        self.assertFalse(self.out.exists())

    def test_vgmstream_zip_without_cli_refused(self):
        vgm = make_vgm(self.tmp / "vgm.zip", {"COPYING": "x", "other.exe": b"MZ"})
        with self.assertRaises(package.PackageError):
            self.run_package(vgmstream=vgm, vgmstream_pin=PIN)
        bad = make_vgm(self.tmp / "bad.zip", {"vgmstream-cli.exe": b"MZ", "COPYING": "x", "../evil.dll": b"x"})
        with self.assertRaises(package.PackageError):
            self.run_package(vgmstream=bad, vgmstream_pin=PIN)

    @unittest.skipUnless((TOOLS / "release-config.json").is_file(), "the release config is only in the developer copy")
    def test_main_reads_the_pin_beside_it(self):
        self.assertEqual(package.release_config(TOOLS)["vgmstream"]["include"], False)
        self.assertEqual(REPO.count("/"), 1)


if __name__ == "__main__":
    unittest.main()
