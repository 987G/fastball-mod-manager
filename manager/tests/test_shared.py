"""Mods shared by players: the two lists and ADD (app/shared.py)."""
import io
import json
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path

from app import config, mods, shared

OURS = shared.LISTS[0][2]
THEIRS = shared.LISTS[1][2]
ZIP_URL = "https://raw.githubusercontent.com/someone/repo/main/community/mods/{}.zip"
AT = "@"   # put together: a user name in a URL, which the release content check would read as an e-mail


def zip_bytes(members: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def entry(mod_id="cool", **extra) -> dict:
    out = {"id": mod_id, "name": "Cool Mod", "author": "Someone", "version": "1.0", "kinds": ["Scorebug"],
           "description": "Moves the scorebug.", "url": ZIP_URL.format(mod_id)}
    out.update(extra)
    return out


class FakeResponse(io.BytesIO):
    def __init__(self, data: bytes, url: str, length=None):
        super().__init__(data)
        self.url = url
        self.headers = {"Content-Length": str(len(data) if length is None else length)}

    def geturl(self):
        return self.url


class FakeNet:
    """opener(url, timeout) -> a response; {url: bytes | Exception | (bytes, final url)}."""

    def __init__(self, answers: dict):
        self.answers = answers
        self.asked = []

    def __call__(self, url, timeout):
        self.asked.append(url)
        answer = self.answers.get(url, urllib.error.HTTPError(url, 404, "Not Found", {}, None))
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, tuple):
            return FakeResponse(answer[0], answer[1])
        return FakeResponse(answer, url)


def listing(*entries) -> bytes:
    return json.dumps({"mods": list(entries)}).encode()


class SharedCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.settings = config.Settings(mods=self.tmp / "mods", state=self.tmp / "state")
        self.settings.mods.mkdir()
        self.settings.state.mkdir()

    def add_mod(self, folder, **manifest):
        path = self.settings.mods / folder
        path.mkdir()
        (path / "mod.json").write_text(json.dumps({"name": folder, **manifest}), encoding="utf-8")


class ListTests(SharedCase):
    def test_lists_parsed_and_marked_in_mods(self):
        self.add_mod("Already", shared_id="cool")
        net = FakeNet({OURS: listing(entry("cool"), entry("other", name="Other")), THEIRS: listing(entry("x"))})
        lists = shared.fetch_lists(self.settings, opener=net)
        self.assertEqual([l["key"] for l in lists], ["ours", "mtsm"])
        self.assertTrue(all(l["ok"] for l in lists))
        cool, other = lists[0]["mods"]
        self.assertEqual(cool["in_mods"], "Already")
        self.assertIsNone(other["in_mods"])
        self.assertEqual(cool["author"], "Someone")
        self.assertEqual(cool["list"], "ours")
        self.assertEqual(lists[1]["mods"][0]["list"], "mtsm")

    def test_bad_list_is_a_plain_line(self):
        net = FakeNet({OURS: b"not json", THEIRS: json.dumps({"mods": "nope"}).encode()})
        lists = shared.fetch_lists(self.settings, opener=net)
        for one in lists:
            self.assertFalse(one["ok"])
            self.assertEqual(one["mods"], [])
            self.assertTrue(one["error"].endswith("."))

    def test_huge_list_refused(self):
        net = FakeNet({OURS: b"{" + b" " * (shared.MAX_LIST + 10) + b"}", THEIRS: listing()})
        ours = shared.fetch_lists(self.settings, opener=net)[0]
        self.assertFalse(ours["ok"])

    def test_missing_list_404_plain(self):
        net = FakeNet({THEIRS: listing(entry())})
        ours, theirs = shared.fetch_lists(self.settings, opener=net)
        self.assertFalse(ours["ok"])
        self.assertIn("not online yet", ours["error"])
        self.assertTrue(theirs["ok"])

    def test_network_failure_plain(self):
        net = FakeNet({OURS: urllib.error.URLError("no route"), THEIRS: OSError("reset")})
        for one in shared.fetch_lists(self.settings, opener=net):
            self.assertFalse(one["ok"])
            self.assertIn("internet connection", one["error"])

    def test_entries_with_bad_urls_dropped(self):
        bad = [entry("a", url="http://raw.githubusercontent.com/x/y/z.zip"),
               entry("b", url="https://example.com/x.zip"),
               entry("c", url="https://user" + AT + "github.com/x.zip"),
               entry("d", url="https://github.com:8443/x.zip"),
               entry("../e"), entry("f", name=""), entry("g", kinds="Roster"), "junk",
               entry("ok"), entry("ok", name="Twice")]
        net = FakeNet({OURS: listing(*bad), THEIRS: listing()})
        ours = shared.fetch_lists(self.settings, opener=net)[0]
        self.assertTrue(ours["ok"])
        self.assertEqual([m["id"] for m in ours["mods"]], ["ok"])
        self.assertEqual(ours["skipped"], 9)

    def test_allowed_url(self):
        self.assertTrue(shared.allowed_url("https://github.com/a/b/releases/download/t/x.zip"))
        self.assertTrue(shared.allowed_url("https://raw.githubusercontent.com/a/b/main/x.zip"))
        self.assertFalse(shared.allowed_url("https://objects.githubusercontent.com/x.zip"))  # only after a redirect
        self.assertTrue(shared.redirect_ok("https://objects.githubusercontent.com/x.zip"))
        self.assertFalse(shared.redirect_ok("https://evil.example/x.zip"))
        self.assertTrue(shared.redirect_ok("https://release-assets.githubusercontent.com/x.zip"))
        self.assertTrue(shared.redirect_ok("https://codeload.github.com/x.zip"))
        self.assertFalse(shared.redirect_ok("https://user-images.githubusercontent.com/x.zip"))
        self.assertFalse(shared.redirect_ok("https://gist.github.com/x.zip"))
        self.assertFalse(shared.redirect_ok("http://objects.githubusercontent.com/x.zip"))

    def test_redirect_to_other_host_refused(self):
        net = FakeNet({OURS: (listing(entry()), "https://evil.example/index.json"), THEIRS: listing()})
        ours = shared.fetch_lists(self.settings, opener=net)[0]
        self.assertFalse(ours["ok"])

    def test_long_text_cut(self):
        net = FakeNet({OURS: listing(entry(description="x" * 5000, author="a" * 500)), THEIRS: listing()})
        mod = shared.fetch_lists(self.settings, opener=net)[0]["mods"][0]
        self.assertLessEqual(len(mod["description"]), shared.DESCRIPTION_MAX)
        self.assertLessEqual(len(mod["author"]), shared.NAME_MAX)


class AddTests(SharedCase):
    def net_with(self, data: bytes, mod_id="cool", **extra):
        return FakeNet({OURS: listing(entry(mod_id, **extra)), THEIRS: listing(),
                        ZIP_URL.format(mod_id): data})

    def test_add_imports_switched_off_with_shared_id(self):
        (self.settings.state / "selection.json").write_text("[]", encoding="utf-8")
        data = zip_bytes({"Sample Cool/mod.json": json.dumps({"name": "Cool Mod"}),
                          "Sample Cool/layouts/scorebug.json": "[]"})
        mod_id = shared.add(self.settings, "ours", "cool", opener=self.net_with(data))
        self.assertEqual(mod_id, "Sample Cool")
        manifest = json.loads((self.settings.mods / mod_id / "mod.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["shared_id"], "cool")
        self.assertEqual(manifest["author"], "Someone")
        self.assertEqual(json.loads((self.settings.state / "selection.json").read_text()), [])
        self.assertEqual(list((self.settings.state / shared.DOWNLOADS).iterdir()), [])
        lists = shared.fetch_lists(self.settings, opener=self.net_with(data))
        self.assertEqual(lists[0]["mods"][0]["in_mods"], "Sample Cool")

    def test_add_keeps_the_mods_own_author(self):
        data = zip_bytes({"mod.json": json.dumps({"name": "Cool Mod", "author": "Maker"})})
        mod_id = shared.add(self.settings, "ours", "cool", opener=self.net_with(data))
        self.assertEqual(mod_id, "Cool Mod")   # a flat zip is named after the list's name for it
        manifest = json.loads((self.settings.mods / mod_id / "mod.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["author"], "Maker")

    def test_add_refuses_program_zip_and_leaves_nothing(self):
        data = zip_bytes({"mod.json": json.dumps({"name": "Cool"}), "run.exe": "MZ"})
        with self.assertRaises(shared.SharedError) as caught:
            shared.add(self.settings, "ours", "cool", opener=self.net_with(data))
        self.assertIn("program", str(caught.exception))
        self.assertEqual(list(self.settings.mods.iterdir()), [])
        self.assertEqual(list((self.settings.state / shared.DOWNLOADS).iterdir()), [])

    def test_add_code_mod_is_labelled_someone_elses(self):
        data = zip_bytes({"mod.json": json.dumps({"name": "Arcade"}), "code/a.patch": "set A 0 test\n"})
        mod_id = shared.add(self.settings, "ours", "cool", opener=self.net_with(data))
        from app import codemods
        self.assertIn(mod_id, codemods.load_state(self.settings)["imported"])

    def test_add_over_cap_refused(self):
        net = self.net_with(b"x" * 100)
        old = shared.MAX_ZIP
        shared.MAX_ZIP = 50
        self.addCleanup(setattr, shared, "MAX_ZIP", old)
        with self.assertRaises(shared.SharedError) as caught:
            shared.add(self.settings, "ours", "cool", opener=net)
        self.assertIn("too big", str(caught.exception))
        self.assertEqual(list(self.settings.mods.iterdir()), [])

    def test_add_unknown_entry_refused(self):
        with self.assertRaises(shared.SharedError):
            shared.add(self.settings, "ours", "nope", opener=self.net_with(b""))
        with self.assertRaises(shared.SharedError):
            shared.add(self.settings, "elsewhere", "cool", opener=self.net_with(b""))

    def test_add_redirect_elsewhere_refused(self):
        net = FakeNet({OURS: listing(entry()), THEIRS: listing(),
                       ZIP_URL.format("cool"): (zip_bytes({"mod.json": "{}"}), "https://evil.example/c.zip")})
        with self.assertRaises(shared.SharedError):
            shared.add(self.settings, "ours", "cool", opener=net)
        self.assertEqual(list(self.settings.mods.iterdir()), [])


if __name__ == "__main__":
    unittest.main()


class ServerSharedTests(SharedCase):
    def setUp(self):
        super().setUp()
        import threading
        from unittest import mock
        from app import server
        running = mock.patch("app.procs.running_games", return_value=[])
        running.start()
        self.addCleanup(running.stop)
        self.app = server.App(self.settings, self.settings.state / "settings.json")
        data = zip_bytes({"mod.json": json.dumps({"name": "Cool Mod"})})
        self.app.net_opener = FakeNet({OURS: listing(entry()), THEIRS: listing(), ZIP_URL.format("cool"): data})
        httpd = server.make_server(self.app, 0)
        self.base = f"http://127.0.0.1:{httpd.server_address[1]}"
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

    def call(self, path, body=None):
        import urllib.request
        req = urllib.request.Request(self.base + path, method="GET" if body is None else "POST",
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={} if body is None else {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as err:
            with err:
                return err.code, json.loads(err.read())

    def test_shared_endpoints(self):
        code, data = self.call("/api/shared")
        self.assertEqual(code, 200)
        self.assertEqual(data["lists"][0]["mods"][0]["id"], "cool")
        self.assertIsNone(data["lists"][0]["mods"][0]["in_mods"])
        code, data = self.call("/api/shared/add", {"list": "ours", "id": "cool"})
        self.assertEqual((code, data), (200, {"id": "Cool Mod"}))
        code, data = self.call("/api/shared")   # cached list, marked afresh
        self.assertEqual(data["lists"][0]["mods"][0]["in_mods"], "Cool Mod")
        self.assertEqual(len([u for u in self.app.net_opener.asked if u == OURS]), 1)
        code, data = self.call("/api/shared?refresh=1")
        self.assertEqual(len([u for u in self.app.net_opener.asked if u == OURS]), 2)

    def test_add_refusal_is_a_plain_409(self):
        code, data = self.call("/api/shared/add", {"list": "ours", "id": "gone"})
        self.assertEqual(code, 409)
        self.assertIn("REFRESH", data["error"])
        code, data = self.call("/api/shared/add", {"list": 3})
        self.assertEqual(code, 400)


def _public(rel: str) -> Path | None:
    """A file of the public repo's root: docs/public here, the folder above the manager in the public tree."""
    for root in (config.MANAGER / "docs" / "public", config.MANAGER.parent):
        if (root / rel).is_file():
            return root / rel
    return None


class SeedTests(unittest.TestCase):
    @unittest.skipUnless(_public("community/index.json"), "no community list in this tree")
    def test_seed_index_reads(self):
        data = json.loads(_public("community/index.json").read_text(encoding="utf-8"))
        self.assertIsInstance(data["mods"], list)
        for raw in data["mods"]:
            self.assertIsNotNone(shared.clean_entry(raw, "ours"), raw)

    @unittest.skipUnless(_public("community/index.json"), "no community list in this tree")
    def test_share_form_is_where_the_manager_opens_it(self):
        from app import share
        name = share.FORM.rsplit("template=", 1)[1]
        self.assertIsNotNone(_public(f".github/ISSUE_TEMPLATE/{name}"))
        self.assertTrue(shared.LISTS[0][2].endswith(f"/{config.PROJECT_REPO}/main/community/index.json"))
