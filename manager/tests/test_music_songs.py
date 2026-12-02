"""Music+ songs folder: stdlib tag/duration reading and matching (synthetic MP3 bytes, no audio files needed)."""
import struct
import tempfile
import unittest
from pathlib import Path

from app.music import songs

DB = [
    {"id": 2638, "name": "Josh Walker", "songs": [
        {"title": "No More Tears", "artists": ["Ozzy Osbourne"], "spotify": "7w6"},
        {"title": "Joker And The Thief", "artists": ["Wolfmother"], "spotify": "5Bv"},
    ]},
    {"id": 2737, "name": "Pete Alonso", "songs": [
        {"title": "Money For Nothing - Single Edit / Remastered 2022", "artists": ["Dire Straits", "Mark Knopfler"],
         "spotify": "mfn"},
    ]},
]

FRAME = bytes([0xFF, 0xFB, 0x90, 0x00]) + b"\x00" * 413  # MPEG-1 L3, 128 kbps, 44.1 kHz, 417 bytes


def audio(frames=100):
    return FRAME * frames   # 100 * 1152 / 44100 = 2.612 s


def syncsafe(n):
    return bytes([(n >> 21) & 127, (n >> 14) & 127, (n >> 7) & 127, n & 127])


def text_frame(fid, text, enc=0, v=3):
    codec = {0: "latin-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}[enc]
    body = bytes([enc]) + text.encode(codec)
    size = syncsafe(len(body)) if v == 4 else struct.pack(">I", len(body))
    return fid.encode() + size + b"\x00\x00" + body


def id3v2(frames, v=3, flags=0, pre=b""):
    body = pre + b"".join(frames)
    return b"ID3" + bytes([v, 0, flags]) + syncsafe(len(body)) + body


def id3v1(title, artist):
    return b"TAG" + title.encode("latin-1").ljust(30, b"\0") + artist.encode("latin-1").ljust(30, b"\0") \
        + b"\0" * 64 + b"\xff"


class Tags(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, data):
        p = self.dir / name
        p.write_bytes(data)
        return p

    def test_id3v23_tags(self):
        p = self.put("a.mp3", id3v2([text_frame("TIT2", "No More Tears (Clean)"),
                                     text_frame("TPE1", "Ozzy Osbourne", 1)]) + audio())
        t = songs.read_tags(p)
        self.assertEqual((t["title"], t["artist"]), ("No More Tears (Clean)", "Ozzy Osbourne"))
        self.assertAlmostEqual(t["duration_s"], 2.606, places=2)

    def test_id3v24_utf8_and_v22(self):
        p = self.put("b.mp3", id3v2([text_frame("TIT2", "Señor", 3, 4), text_frame("TPE1", "Beyoncé", 3, 4)], v=4)
                     + audio())
        self.assertEqual(songs.read_tags(p)["title"], "Señor")
        self.assertEqual(songs.read_tags(p)["artist"], "Beyoncé")
        f = lambda fid, s: fid.encode() + struct.pack(">I", 1 + len(s))[1:] + b"\x00" + s.encode("latin-1")
        p = self.put("c.mp3", id3v2([f("TT2", "Joker"), f("TP1", "Wolfmother")], v=2) + audio())
        t = songs.read_tags(p)
        self.assertEqual((t["title"], t["artist"]), ("Joker", "Wolfmother"))

    def test_extended_header_and_unsync(self):
        ext = struct.pack(">I", 6) + b"\x00\x00" + b"\x00" * 4   # v2.3 ext header: size 6 + 6 bytes
        p = self.put("d.mp3", id3v2([text_frame("TIT2", "Song"), text_frame("TPE1", "Band")], flags=0x40, pre=ext)
                     + audio())
        self.assertEqual(songs.read_tags(p)["title"], "Song")
        raw = text_frame("TIT2", "A\xff\xfeB", 0)   # contains FF FE -> not changed; use FF 00 form below
        body = raw.replace(b"\xff", b"\xff\x00")
        size = struct.pack(">I", len(body))
        data = b"ID3" + bytes([3, 0, 0x80]) + syncsafe(len(body)) + body
        p = self.put("e.mp3", data + audio())
        self.assertEqual(songs.read_tags(p)["title"], "A\xff\xfeB")

    def test_id3v1_fallback(self):
        p = self.put("f.mp3", audio() + id3v1("Joker And The Thief", "Wolfmother"))
        t = songs.read_tags(p)
        self.assertEqual((t["title"], t["artist"]), ("Joker And The Thief", "Wolfmother"))
        self.assertAlmostEqual(t["duration_s"], 2.606, places=2)   # the 128 tag bytes are not audio

    def test_xing_frame_count(self):
        x = bytearray(FRAME)
        x[36:44] = b"Xing" + struct.pack(">I", 1) 
        x[44:48] = struct.pack(">I", 1000)
        p = self.put("g.mp3", bytes(x) + audio(3))
        self.assertAlmostEqual(songs.read_tags(p)["duration_s"], 1000 * 1152 / 44100, places=3)

    def test_vbri_duration(self):
        x = bytearray(FRAME)
        x[36:40] = b"VBRI"
        x[50:54] = struct.pack(">I", 1000)
        p = self.put("v.mp3", bytes(x) + audio(3))
        self.assertAlmostEqual(songs.read_tags(p)["duration_s"], 1000 * 1152 / 44100, places=3)

    def test_garbage_never_raises(self):
        for data in (b"", b"ID3", b"ID3\x03\x00\x00\x7f\x7f\x7f\x7f" + b"x" * 5, b"\xff" * 50, b"hello world" * 99):
            t = songs.read_tags(self.put("h.mp3", data))
            self.assertIsNone(t["duration_s"])
            self.assertFalse(t.get("title"))
        self.assertIsNone(songs.read_tags(self.dir / "missing.mp3")["duration_s"])


class Matching(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def scan(self, files):
        for name, data in files.items():
            (self.dir / name).write_bytes(data)
        return songs.scan(self.dir)

    def test_scan_shape_and_recursion(self):
        (self.dir / "sub").mkdir()
        (self.dir / "sub" / "z.mp3").write_bytes(id3v2([text_frame("TIT2", "T"), text_frame("TPE1", "A")]) + audio())
        (self.dir / "note.txt").write_bytes(b"x")
        files = songs.scan(self.dir)
        self.assertEqual(len(files), 1)
        f = files[0]
        self.assertEqual((f["title"], f["artist"], f["source"]), ("T", "A", "tags"))
        self.assertTrue(f["duration_s"] and f["path"].endswith("z.mp3"))

    def test_filename_artist_title(self):
        files = self.scan({"03 - Joker And The Thief - Wolfmother.mp3": b""})
        self.assertEqual(files[0]["source"], "filename")
        m = songs.match_songs(files, DB)
        self.assertEqual(Path(m["5Bv"]).name, "03 - Joker And The Thief - Wolfmother.mp3")

    def test_untagged_unmatched(self):
        files = self.scan({"01 track.mp3": audio()})
        m = songs.match_songs(files, DB)
        self.assertEqual(m, {})
        self.assertEqual([Path(p).name for p in songs.unmatched(files, m)], ["01 track.mp3"])

    def test_clean_edit_suffix_ignored_and_any_artist(self):
        files = self.scan({"x.mp3": id3v2([text_frame("TIT2", "Money For Nothing (Clean)"),
                                           text_frame("TPE1", "Mark Knopfler")]) + audio()})
        self.assertEqual(Path(songs.match_songs(files, DB)["mfn"]).name, "x.mp3")

    def test_wrong_artist_not_matched(self):
        files = self.scan({"z.mp3": id3v2([text_frame("TIT2", "No More Tears"),
                                           text_frame("TPE1", "Someone Else")]) + audio()})
        self.assertEqual(songs.match_songs(files, DB), {})

    def test_band_name_fragment_does_not_match(self):
        db = [{"id": 1, "name": "A", "songs": [
            {"title": "Song One", "artists": ["Malcolm"], "spotify": "m"},
            {"title": "Song Two", "artists": ["Florence"], "spotify": "f"},
            {"title": "Song Three", "artists": ["Simon"], "spotify": "s"},
            {"title": "Song Four", "artists": ["Malcolm X"], "spotify": "mx"}]}]
        tag = lambda t, a: id3v2([text_frame("TIT2", t), text_frame("TPE1", a)]) + audio()
        files = self.scan({"1.mp3": tag("Song One", "Malcolm X"), "2.mp3": tag("Song Two", "Florence + The Machine"),
                           "3.mp3": tag("Song Three", "Simon and Garfunkel"), "4.mp3": tag("Song Four", "Malcolm X")})
        m = songs.match_songs(files, db)
        self.assertEqual(set(m), {"mx"})

    def test_full_collab_credit_matches(self):
        db = [{"id": 1, "name": "A", "songs": [
            {"title": "Jimmy Cooks", "artists": ["Drake", "21 Savage"], "spotify": "j"},
            {"title": "Other", "artists": ["Drake"], "spotify": "o"},
            {"title": "Third", "artists": ["Ann"], "spotify": "t"}]}]
        tag = lambda t, a: id3v2([text_frame("TIT2", t), text_frame("TPE1", a)]) + audio()
        files = self.scan({"1.mp3": tag("Jimmy Cooks", "Drake & 21 Savage"), "2.mp3": tag("Other", "Drake & 21 Savage"),
                           "3.mp3": tag("Third", "Bob feat. Ann")})
        self.assertEqual(set(songs.match_songs(files, db)), {"j", "t"})

    def test_real_title_part_not_stripped(self):
        from app.music.names import core_title
        self.assertNotEqual(core_title("Song - With You"), core_title("Song"))
        self.assertNotEqual(core_title("Song (With Or Without You)"), core_title("Song"))
        self.assertNotEqual(core_title("Song (Live)"), core_title("Song"))
        self.assertNotEqual(core_title("Song - Live at Wembley"), core_title("Song"))
        for t in ("Song (Clean)", "Song - Radio Edit", "Song [Official Audio]", "Song - Remastered 2011",
                  "Song - Album Version", "Song (feat. X)", "Song (Explicit)"):
            self.assertEqual(core_title(t), "song", t)

    def test_reads_only_the_head(self):
        p = self.dir / "big.mp3"
        p.write_bytes(id3v2([text_frame("TIT2", "T"), text_frame("TPE1", "A")]) + audio(3000) + id3v1("x", "y"))
        t = songs.read_tags(p)
        self.assertEqual((t["title"], t["artist"]), ("T", "A"))
        self.assertAlmostEqual(t["duration_s"], 3000 * 417 * 8 / 128000, places=2)
        seen = []
        real = Path.read_bytes
        Path.read_bytes = lambda self: seen.append(self) or real(self)
        try:
            songs.read_tags(p)
        finally:
            Path.read_bytes = real
        self.assertEqual(seen, [])


if __name__ == "__main__":
    unittest.main()
