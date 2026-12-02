"""The game's screen layout format (IFF0ASSH): reading the directory and node trees, finding an overlay the way MTSM
recipes name it, and the edits layout recipes make (move with its animation keys, scale, clone, byte runs).
Synthetic files from tests/layout_fixture.py; no game data."""
import struct
import unittest

from app.layouts import assh
from tests.layout_fixture import GROUP, IMAGE, INSTANCE, TEXT, asset_body, make_layout, node, scorebug


def keys(lay, asset, node_off, prop):
    """The float values of one property's keys for a node."""
    out = []
    for p, at, count in lay.channels(asset).get(node_off, []):
        if p == prop:
            out += [struct.unpack_from("<f", lay.data, at + 8 * i + 4)[0] for i in range(count)]
    return out


class Format(unittest.TestCase):
    def test_name_hash_known_values(self):
        self.assertEqual(assh.name_hash("PBInterface\\ScoreBar"), 0xF3657054)
        self.assertEqual(assh.name_hash("PBINTERFACE\\scorebar"), 0xF3657054)
        self.assertEqual(assh.name_hash(""), 0x80000000)
        # a byte of 0x80 or more goes in sign-extended
        self.assertEqual(assh.name_hash("\xe9"), 0xFFFFFFE9)

    def test_reads_directory_and_assets(self):
        lay = assh.Layout(scorebug())
        self.assertEqual([a.seen for a in lay.assets], ["Scorebar", "BottomTicker", "SharedPiece"])
        self.assertEqual(lay.assets[0].hash, 0xF3657054)
        self.assertEqual(sorted(lay.by_hash), sorted(a.hash for a in lay.assets))
        self.assertEqual([a.off for a in lay.assets], sorted(a.off for a in lay.assets))

    def test_refuses_not_a_layout_and_bad_size(self):
        with self.assertRaises(assh.LayoutError):
            assh.Layout(b"TX12NSW\0" + bytes(64))
        data = bytearray(scorebug())
        struct.pack_into("<I", data, 0x0C, len(data) + 16)
        with self.assertRaises(assh.LayoutError):
            assh.Layout(bytes(data))
        data = bytearray(scorebug())
        struct.pack_into("<Q", data, 0x20 + 8, len(data) + 64)   # a table past the end
        with self.assertRaises(assh.LayoutError):
            assh.Layout(bytes(data))

    def test_find_by_seen_name_then_hash(self):
        body = asset_body(node(w=1920, h=1080, kids=[node(x=1, y=2, w=3, h=4)]), seen="Scorebar")
        other = asset_body(node(w=1920, h=1080, kids=[node(x=5, y=6, w=7, h=8)]), seen="Elsewhere")
        lay = assh.Layout(make_layout([("Copy\\A", body, 0), ("Copy\\B", body, 0), ("scorebar", other, 0)]))
        # the seen name wins over a hash, and the first in file order wins
        self.assertEqual(lay.find("SCOREBAR").off, lay.assets[0].off)
        self.assertEqual(lay.find("copy\\b").off, lay.assets[1].off)   # by hash
        self.assertIsNone(lay.find("Nothing"))

    def test_name_is_read_from_the_text_section(self):
        """An asset's name is the first name in its text (section 12, where the game's files keep it), never a run of
        letters some other bytes happen to make: here a piece's x reads "AbcD" in front of the text."""
        x = struct.unpack("<f", b"AbcD")[0]
        body = asset_body(node(w=1920, h=1080, kids=[node(x=x, y=0, w=3, h=4)]), seen="Scorebar")
        self.assertEqual(assh.Layout(make_layout([("Bug", body, 0)])).assets[0].seen, "Scorebar")
        bare = asset_body(node(w=1920, h=1080, kids=[node(x=x, y=0, w=3, h=4)]))
        self.assertEqual(assh.Layout(make_layout([("Bug", bare, 0)])).assets[0].seen, "")   # no text: no name

    def test_old_name_still_finds_the_asset(self):
        """The name the manager (and Mod the Show Manager) read before, the first name-like word anywhere in the body,
        stays a second name: recipes and saves that use it keep working. It is taken from the file as opened and
        carried to layouts made from it (aliases=), so an edit that changes those bytes doesn't change it."""
        x = struct.unpack("<f", b"Junk")[0]
        body = asset_body(node(w=1920, h=1080, kids=[node(x=x, y=0, w=3, h=4)]), seen="Real")
        lay = assh.Layout(make_layout([("Bug", body, 0)]))
        a = lay.assets[0]
        self.assertEqual((a.seen, a.alias), ("Real", "Junk"))
        self.assertIs(lay.find("Junk"), a)
        self.assertIs(lay.find("real"), a)
        self.assertEqual(lay.aliases, {a.hash: "Junk"})
        at = bytes(lay.data).index(b"Junk")
        struct.pack_into("<f", lay.data, at, 5.0)                     # an edit wipes the word from the bytes
        again = assh.Layout(lay.bytes(), aliases=lay.aliases)
        self.assertEqual(again.find("Junk").hash, a.hash)
        self.assertIsNone(assh.Layout(lay.bytes()).find("Junk"))     # without the carried names it is gone

    def test_real_name_wins_and_old_names_keep_their_asset(self):
        """GAME.NSW's case: one asset's old name is another asset's real name ("Gameplay_Wheel"). The real name wins,
        and that old name is not kept as a second name, so no old name ever leads to another asset than the one the
        old reader gave unless a real name takes it; every other old name keeps its asset."""
        wheel = struct.unpack("<f", b"Whee")[0]
        other = asset_body(node(w=1920, h=1080, kids=[node(x=wheel, y=0, w=3, h=4)]), seen="Other")
        real = asset_body(node(w=1920, h=1080, kids=[node(x=1, y=2, w=3, h=4)]), seen="Whee")
        junk = struct.unpack("<f", b"OldA")[0]
        third = asset_body(node(w=1920, h=1080, kids=[node(x=junk, y=0, w=3, h=4)]), seen="Third")
        lay = assh.Layout(make_layout([("A", other, 0), ("B", real, 0), ("C", third, 0)]))
        a, b, c = lay.assets
        self.assertIs(lay.find("Whee"), b)                 # the real name, not the earlier asset's old name
        self.assertEqual(a.alias, "")                      # an old name another asset really has is dropped
        self.assertIs(lay.find("OldA"), c)                 # other old names keep their asset
        self.assertEqual(lay.aliases, {c.hash: "OldA"})

    def test_overlay_found_after_any_scale(self):
        """SCALE rewrites the overlay's numbers; the overlay keeps its name at every factor from 0.5 to 3 in 0.05
        steps (pieces placed so that, scaled, their x reads as letters before the name)."""
        word = struct.unpack("<f", b"AbcD")[0]
        for k in range(10, 61):
            s = k / 20
            with self.subTest(scale=s):
                frame = node(x=100, y=200, w=400, h=100, kids=[node(IMAGE, word / s, 0, 10, 10),
                                                               node(INSTANCE, 300, 0, 80, 80, asset="Parts\\Piece")])
                bug = asset_body(node(w=1920, h=1080, kids=[frame]), seen="Scorebar")
                piece = asset_body(node(w=80, h=80, kids=[node(IMAGE, word / s, 8, 64, 64)]), seen="SharedPiece")
                lay = assh.Layout(make_layout([("PBInterface\\ScoreBar", bug, 0), ("Parts\\Piece", piece, 1)]))
                a = lay.find("Scorebar")
                lay.resize_overlay(a, lay.frame(a), s)
                again = assh.Layout(lay.bytes())
                self.assertIsNotNone(again.find("Scorebar"))
                self.assertEqual(sorted(x.seen for x in again.assets if x.seen),
                                 ["Scorebar"] + ["SharedPiece"] * (1 if s == 1 else 2))   # its copy too

    def test_frame_is_first_sized_node_not_full_screen(self):
        lay = assh.Layout(scorebug())
        frame = lay.frame(lay.find("Scorebar"))
        self.assertEqual((frame.x, frame.y, frame.w, frame.h), (1390.0, 838.0, 473.0, 192.0))
        self.assertEqual(lay.frame(lay.find("BottomTicker")).y, 1000.0)
        self.assertIsNone(lay.frame(lay.find("SharedPiece")))   # only a full-screen picture
        nodes = lay.nodes(lay.find("Scorebar"))
        self.assertEqual([n.kind for n in nodes], [GROUP, GROUP, IMAGE, GROUP, IMAGE])
        self.assertFalse(any(n.problem for n in nodes))

    def test_move_sets_xy_and_shifts_keys_of_that_node_only(self):
        lay = assh.Layout(scorebug())
        bug = lay.find("Scorebar")
        frame = lay.frame(bug)
        bar = lay.nodes(bug)[3]
        self.assertEqual(keys(lay, bug, frame.off, 0), [790.0, 1390.0])
        lay.move(bug, frame, 40, 838)
        moved = assh.Layout(lay.bytes())
        f2 = moved.frame(moved.find("Scorebar"))
        self.assertEqual((f2.x, f2.y), (40.0, 838.0))
        self.assertEqual(keys(moved, moved.find("Scorebar"), f2.off, 0), [-560.0, 40.0])
        self.assertEqual(keys(moved, moved.find("Scorebar"), f2.off, 1), [838.0, 838.0])
        self.assertEqual(keys(moved, moved.find("Scorebar"), bar.off, 0), [-400.0, 0.0])   # inside: relative
        # only y given: x stays
        lay.move(bug, frame, None, 900)
        f3 = assh.Layout(lay.bytes()).frame(assh.Layout(lay.bytes()).assets[0])
        self.assertEqual((f3.x, f3.y), (40.0, 900.0))
        self.assertEqual(keys(lay, bug, frame.off, 1), [900.0, 900.0])

    def test_move_twice_starts_from_base(self):
        lay = assh.Layout(scorebug())
        bug = lay.find("Scorebar")
        lay.move(bug, lay.frame(bug), 100, 838)
        lay.move(bug, lay.frame(bug), 40, 838)
        self.assertEqual(keys(lay, bug, lay.frame(bug).off, 0), [-560.0, 40.0])   # not shifted twice

    def scaled_theme(self):
        """A theme whose scorebug frame holds an image (its width animated), a group with a text box, and an instance
        of a piece another overlay uses too; the frame slides in on x."""
        frame = node(x=100, y=200, w=400, h=100, kids=[
            node(IMAGE, 10, 20, 100, 30),
            node(x=0, y=50, w=200, h=40, kids=[node(TEXT, 4, 6, 120, 24, size=20)]),
            node(INSTANCE, 300, 0, 80, 80, asset="Parts\\Piece")])
        bug = asset_body(node(w=1920, h=1080, kids=[frame]),
                         [[((0,), [(0, [(0, -500.0), (10, 100.0)])]), ((0, 0), [(7, [(0, 0.0), (5, 100.0)])])]],
                         seen="Scorebar")
        piece = asset_body(node(w=80, h=80, kids=[node(IMAGE, 8, 8, 64, 64)]), seen="SharedPiece")
        ticker = asset_body(node(w=1920, h=1080, kids=[node(x=0, y=1000, w=1920, h=80, kids=[
            node(INSTANCE, 0, 0, 80, 80, asset="Parts\\Piece")])]), seen="BottomTicker")
        return make_layout([("PBInterface\\ScoreBar", bug, 0), ("PBInterface\\Ticker", ticker, 0),
                            ("Parts\\Piece", piece, 1)])

    def test_resize_overlay_scales_the_whole_overlay(self):
        """The game ignores a frame's own scale (+0x22; seen on two themes in test games, 2026-12-01), so SCALE resizes
        the overlay itself: every piece under the frame (place, size, their x/y/size keys, text size) times s, the
        frame's size too but not its place or its slide-in keys; an instanced piece gets a scaled copy of its own,
        so the other overlays using it keep their size."""
        lay = assh.Layout(self.scaled_theme())
        bug = lay.find("Scorebar")
        lay.resize_overlay(bug, lay.frame(bug), 1.5)
        lay = assh.Layout(lay.bytes())                     # what Play writes, read back
        bug = lay.find("Scorebar")
        nodes = lay.nodes(bug)
        frame, image, group, text, inst = nodes[1:6]
        self.assertEqual((frame.x, frame.y, frame.w, frame.h), (100.0, 200.0, 600.0, 150.0))
        self.assertEqual(struct.unpack_from("<HH", lay.data, frame.off + 0x22), (128, 128))   # left as it was
        self.assertEqual((image.x, image.y, image.w, image.h), (15.0, 30.0, 150.0, 45.0))
        self.assertEqual((group.x, group.y, group.w, group.h), (0.0, 75.0, 300.0, 60.0))
        self.assertEqual((text.x, text.y, text.w, text.h), (6.0, 9.0, 180.0, 36.0))
        self.assertEqual(struct.unpack_from("<H", lay.data, text.off + 0x58), (480,))
        self.assertEqual(struct.unpack_from("<H", lay.data, text.off + 0x60), (480,))
        self.assertEqual((inst.x, inst.y, inst.w, inst.h), (450.0, 0.0, 120.0, 120.0))
        self.assertEqual(keys(lay, bug, frame.off, 0), [-500.0, 100.0])                # the slide-in keeps its path
        self.assertEqual(keys(lay, bug, image.off, 7), [0.0, 150.0])
        copy = lay.by_hash[struct.unpack_from("<I", lay.data, inst.off + 0x30)[0]]
        self.assertNotEqual(copy.hash, assh.name_hash("Parts\\Piece"))
        self.assertEqual([(n.x, n.y, n.w, n.h) for n in lay.nodes(copy)], [(0.0, 0.0, 120.0, 120.0),
                                                                          (12.0, 12.0, 96.0, 96.0)])
        piece = lay.by_hash[assh.name_hash("Parts\\Piece")]
        self.assertEqual([(n.w, n.h) for n in lay.nodes(piece)], [(80.0, 80.0), (64.0, 64.0)])   # the original
        ticker = lay.find("BottomTicker")
        self.assertEqual(struct.unpack_from("<I", lay.data, lay.nodes(ticker)[2].off + 0x30)[0], piece.hash)

    def test_resize_overlay_twice_reuses_the_copy_and_one_is_nothing(self):
        lay = assh.Layout(self.scaled_theme())
        before = lay.bytes()
        bug = lay.find("Scorebar")
        lay.resize_overlay(bug, lay.frame(bug), 1.0)
        self.assertEqual(lay.bytes(), before)
        lay.resize_overlay(bug, lay.frame(bug), 0.5)
        count = len(lay.assets)
        lay2 = assh.Layout(self.scaled_theme())
        b2 = lay2.find("Scorebar")
        lay2.resize_overlay(b2, lay2.frame(b2), 0.5)
        self.assertEqual(lay2.bytes(), lay.bytes())                   # the same every time
        self.assertEqual(count, 4)                                    # one copy: the instanced piece

    def test_scale_clamped(self):
        lay = assh.Layout(scorebug())
        bug = lay.find("Scorebar")
        frame = lay.frame(bug)
        lay.scale(frame, 1.5)
        self.assertEqual(struct.unpack_from("<HH", lay.data, frame.off + 0x22), (192, 192))
        lay.scale(frame, 100)
        self.assertEqual(struct.unpack_from("<HH", lay.data, frame.off + 0x22), (1024, 1024))
        lay.scale(frame, 0)
        self.assertEqual(struct.unpack_from("<HH", lay.data, frame.off + 0x22), (16, 16))

    def test_clone_adds_row_moves_offsets_appends_chunk(self):
        before = scorebug()
        lay = assh.Layout(before)
        src = lay.find("BottomTicker")
        lay.clone(src.hash, "MTS_Ticker_Copy")
        after = lay.bytes()
        size = struct.unpack_from("<I", before, src.off + 12)[0]
        self.assertEqual(len(after), len(before) + 16 + 16 + size)
        self.assertEqual(struct.unpack_from("<I", after, 0x0C)[0], len(after))
        new = assh.name_hash("MTS_Ticker_Copy")
        # table 0 has one more row, in hash order; table 1 moved down 16; every chunk moved down 16
        c0, _t0, o0 = struct.unpack_from("<IIQ", after, 0x20)
        c1, _t1, o1 = struct.unpack_from("<IIQ", after, 0x30)
        old_o1 = struct.unpack_from("<Q", before, 0x38)[0]
        self.assertEqual((c0, c1, o1), (3, 1, old_o1 + 16))
        rows = [struct.unpack_from("<IIQ", after, o0 + 16 * i) for i in range(3)]
        self.assertEqual([r[0] for r in rows], sorted(r[0] for r in rows))
        self.assertIn(new, [r[0] for r in rows])
        self.assertEqual(dict((r[0], r[2]) for r in rows)[new], len(before) + 16)
        self.assertEqual(after[len(before) + 16:len(before) + 24], b"VOIDASS0")
        self.assertEqual(struct.unpack_from("<I", after, len(before) + 24)[0], new)
        self.assertEqual(after[len(before) + 32:], before[src.off + 16:src.off + 16 + size])
        again = assh.Layout(after)
        self.assertEqual(len(again.assets), 4)
        self.assertEqual(again.by_hash[new].seen, "BottomTicker")
        self.assertEqual(again.find("Scorebar").off, lay.find("Scorebar").off)
        # the base copy carries the clone too, so a move after it lines up
        self.assertEqual(len(lay.base), len(after))

    def test_clone_refuses_existing_name_and_unknown_source(self):
        lay = assh.Layout(scorebug())
        with self.assertRaises(assh.LayoutError):
            lay.clone(lay.assets[0].hash, "PBInterface\\Ticker")
        with self.assertRaises(assh.LayoutError):
            lay.clone(0x80001234, "New")
        self.assertEqual(lay.bytes(), scorebug())

    def test_runs_write_bytes_and_refuse_past_end(self):
        lay = assh.Layout(scorebug())
        frame = lay.frame(lay.find("Scorebar"))
        lay.apply_runs([[frame.off, "00ff00ff"]])
        self.assertEqual(bytes(lay.data[frame.off:frame.off + 4]), b"\x00\xff\x00\xff")
        self.assertEqual(lay.base, bytearray(scorebug()))   # moves still start from the file as it was
        with self.assertRaises(assh.LayoutError):
            lay.apply_runs([[len(lay.data) - 1, "0000"]])
        with self.assertRaises(assh.LayoutError):
            lay.apply_runs([[-4, "00"]])


if __name__ == "__main__":
    unittest.main()
