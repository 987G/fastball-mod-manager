"""Fastball's Diamond Dynasty server adds a block of its own to the item list (INVENTORYDATA.XML) at each start of the
game. A game-file mod that replaces that file has it on top of its bytes then: that is no change by a stranger."""
import json
from pathlib import Path
from unittest import mock

from app import applier, layer, packs, server
from tests.fixtures import PackFixture

INVENTORY = "FRONTEND/RTTS/INVENTORYDATA.XML"
STOCK = b'<response>\r\n\t<items>\r\n\t\t<item id="1"/>\r\n\t</items>\r\n</response>\r\n'
MOD = b'<response>\r\n\t<items>\r\n\t\t<item id="1" name="Caf\xc3\xa9"/>\r\n\t</items>\r\n</response>\r\n'
START, END = "<!-- diamond-dynasty-equipment start -->", "<!-- diamond-dynasty-equipment end -->"


def server_start(romfs: Path, *items: str) -> None:
    """What dd_cosmetics.install_catalog of Fastball 0.2.2 does to the file: the old block out, one with `items` before the
    line of the last </items>, the first version kept beside it, and the new size in the game's index."""
    path = romfs / INVENTORY
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    if START in text and END in text:
        a = text.rindex("\n", 0, text.index(START)) + 1
        b = text.index("\n", text.index(END)) + 1
        text = text[:a] + text[b:]
    if items:
        i = text.rindex("</items>")
        i = text.rindex("\n", 0, i) + 1
        lines = "".join(f'\t\t<item id="{item}" name="Sock &lt;{item}&gt;"/>\r\n' for item in items)
        text = text[:i] + f"\t\t{START}\r\n{lines}\t\t{END}\r\n" + text[i:]
    data = text.encode("utf-8")
    if data == raw:
        return
    backup = path.with_name(path.name + ".dd-orig")
    if not backup.exists():
        backup.write_bytes(raw)
    path.write_bytes(data)
    tsv = romfs.parent / "romfs_list.tsv"
    rows = [line.split("\t") for line in tsv.read_bytes().decode().split("\n")]
    for row in rows:
        if len(row) == 3 and row[2].rstrip("\r").upper() == "/" + INVENTORY:
            row[0] = str(len(data))
    tsv.write_bytes("\n".join("\t".join(row) for row in rows).encode())


class DynastyBlockTests(PackFixture):
    def setUp(self):
        super().setUp()
        path = self.romfs / INVENTORY
        path.parent.mkdir(parents=True)
        path.write_bytes(STOCK)
        self.tsv.write_bytes(self.tsv.read_bytes() + f"{len(STOCK)}\t0\t/{INVENTORY}\r\n".encode())
        self.pack("list", {INVENTORY: MOD})
        self.go({"list"})
        self.assertEqual(self.data(), MOD)

    def data(self) -> bytes:
        return (self.romfs / INVENTORY).read_bytes()

    def start(self, *items) -> None:
        server_start(self.romfs, *(items or ("7", "8")))

    def foreign(self, data: bytes) -> None:
        """The file holds `data`: nothing goes on, and nothing is changed."""
        (self.romfs / INVENTORY).write_bytes(data)
        with self.assertRaises((applier.StepFailed, layer.LayerError)):
            self.go({"list"})
        with self.assertRaises(layer.LayerError):
            layer.restore_all(self.settings, lambda line: None)
        self.assertEqual(self.data(), data)
        self.assertEqual(layer.foreign_files(self.settings, "list"), [INVENTORY])

    def test_the_next_play_has_nothing_to_do(self):
        """Not even a write: it would be refused while another copy of the game runs."""
        for items in (("7", "8"), ("9",)):   # the second is another release's list
            self.start(*items)
            held = self.data()
            self.assertIn(START.encode(), held)
            self.assertEqual(self.go({"list"}), [])
            self.assertEqual(self.data(), held)
            self.assertEqual(layer.foreign_files(self.settings, "list"), [])
            self.assertEqual(layer.mod_state(self.settings, self.mod("list"), [self.mod("list")]), "on")

    def test_the_mod_comes_out(self):
        self.start()
        self.go(set())
        self.assertEqual(self.data(), STOCK)
        self.assertEqual(self.tsv_sizes()["/" + INVENTORY], len(STOCK))
        self.assertFalse(self.backups().exists())

    def test_put_the_game_back(self):
        self.start()
        layer.restore_all(self.settings, lambda line: None)
        self.assertEqual(self.data(), STOCK)

    def test_another_mod_goes_in_and_the_record_stays_right(self):
        """What is recorded is what the manager wrote, not the server's block: that is another one after an update."""
        self.start()
        self.pack("other", {"CROSS/OTHER.BIN": b"new"})
        self.go({"list", "other"})
        entry = json.loads((self.backups() / "layer.json").read_text())["files"][INVENTORY]
        self.assertEqual(entry["built"], packs.sha256_bytes(MOD))
        self.start("9", "10")
        self.assertEqual(self.go({"list", "other"}), [])
        self.go(set())
        self.assertEqual(self.data(), STOCK)

    def test_a_new_version_of_the_mod_goes_in(self):
        self.start()
        newer = MOD.replace(b'id="1"', b'id="22"')
        (self.settings.mods / "list" / "romfs" / INVENTORY).write_bytes(newer)
        packs.forget_hashes()
        self.go({"list"})
        self.assertEqual(self.data(), newer)

    def test_an_original_that_has_the_block_comes_back_as_it_was(self):
        self.go(set())
        self.start()
        original = self.data()
        self.go({"list"})
        self.start("9")
        self.go(set())
        self.assertEqual(self.data(), original)

    def test_before_an_update_of_the_mod(self):
        self.start()
        self.settings.state.mkdir(parents=True, exist_ok=True)
        (self.settings.state / "installed.json").write_text(json.dumps({"list": "2026.12.1"}))
        app = server.App(self.settings, self.settings.state / "settings.json")
        app._take_out_before_update({"release": "2026.12.12", "mods": []}, self.settings, lambda line: None)
        self.assertEqual(self.data(), STOCK)

    def test_an_old_backup_of_one_pack(self):
        """From before the layer: its record names the pack's file too."""
        layer.restore_all(self.settings, lambda line: None)
        old = self.game / "mod-backups" / "list"
        (old / "romfs" / INVENTORY).parent.mkdir(parents=True)
        (old / "romfs" / INVENTORY).write_bytes(STOCK)
        (old / packs.RECORD).write_text(json.dumps({"files": [
            {"path": INVENTORY, "original": packs.sha256_bytes(STOCK), "pack": packs.sha256_bytes(MOD)}]}))
        (self.romfs / INVENTORY).write_bytes(MOD)
        self.start()
        self.go(set())
        self.assertEqual(self.data(), STOCK)
        self.assertFalse(old.exists())

    def test_any_other_difference_is_still_refused(self):
        self.start()
        held = self.data()
        block = held[held.index(b"\t\t" + START.encode()):held.index(b"\t</items>")]
        for name, data in {"a byte outside": held.replace(b'id="1"', b'id="2"'),
                           "something else inside": held.replace(b"\t\t" + END.encode(), b"\t\t<brand/>\r\n\t\t" + END.encode()),
                           "text beside the marker": held.replace(b"\t\t" + START.encode(), b"\t\tx" + START.encode()),
                           "two blocks": held.replace(block, block + block),
                           "no end": held.replace(END.encode(), b""), "no start": held.replace(START.encode(), b""),
                           "the mod's file with other line ends": held.replace(b"\r\n", b"\n"),
                           "another block": held.replace(b"diamond-dynasty-equipment", b"rtts-equipment")}.items():
            with self.subTest(name):
                self.assertNotEqual(data, held)
                self.foreign(data)

    def test_only_in_the_item_list(self):
        self.pack("teams", {"FRONTEND/STATS/OWN.XML": MOD})
        path = self.romfs / "FRONTEND/STATS/OWN.XML"
        path.write_bytes(STOCK)
        self.go({"list", "teams"})
        self.start()
        path.write_bytes(self.data())
        with self.assertRaises(applier.StepFailed):
            self.go({"list"})

    def test_the_page_reads_the_file_once(self):
        self.start()
        layer.foreign_files(self.settings, "list")
        with mock.patch.object(Path, "read_bytes", side_effect=AssertionError("read again")):
            self.assertEqual(layer.foreign_files(self.settings, "list"), [])
