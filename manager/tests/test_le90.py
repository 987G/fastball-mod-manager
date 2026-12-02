"""app/le90.py: the game's stats databases read and written back, every untouched byte kept."""
import random
import struct
import unittest

from app import le90

from tests.le90_fixtures import record, within, write_db

TEAM = [("CITY_NAME", 20), ("TEAM_NAME", 20), ("SHORT_NAME", 5), ("TEAM_INX", 4)]
COLOR = [("COLORS", 4)]
STATS = [("WINS", 2), ("LOSSES", 2)]


def small_db() -> bytes:
    """Two teams, each owning three colours; then a stats table with no children."""
    teams = [(record(TEAM, {"CITY_NAME": "Springfield", "TEAM_NAME": "Isotopes", "SHORT_NAME": "SPI",
                            "TEAM_INX": 0}),
              [("D_TEAM_COLORS", [record(COLOR, {"COLORS": bytes([i, 2, 3, 4])}) for i in range(3)])]),
             (record(TEAM, {"CITY_NAME": "Shelbyville", "TEAM_NAME": "Shelbyvillians", "SHORT_NAME": "SHE",
                            "TEAM_INX": 1}),
              [("D_TEAM_COLORS", [record(COLOR, {"COLORS": bytes([9, 9, 9, i])}) for i in range(3)])])]
    stats = [record(STATS, {"WINS": 10 + i, "LOSSES": 5}) for i in range(2)]
    return write_db([("D_TEAM_PROF", TEAM), ("D_TEAM_STATS", STATS), ("D_TEAM_COLORS", COLOR)],
                    [("D_TEAM_PROF", teams), ("D_TEAM_STATS", stats)])


class Le90(unittest.TestCase):
    def test_reads_desc_and_tables(self):
        db = le90.Database(small_db())
        self.assertEqual(list(db.schemas), ["D_TEAM_PROF", "D_TEAM_STATS", "D_TEAM_COLORS"])
        schema = db.schemas["D_TEAM_PROF"]
        self.assertEqual([f.name for f in schema.fields], ["CITY_NAME", "TEAM_NAME", "SHORT_NAME", "TEAM_INX"])
        self.assertEqual(schema.size, 49)
        self.assertEqual(schema.field("SHORT_NAME").offset, 40)
        self.assertEqual(list(db.tables), ["D_TEAM_PROF", "D_TEAM_STATS"])
        teams = db.tables["D_TEAM_PROF"]
        self.assertEqual(db.text(teams[1], "TEAM_NAME"), "Shelbyvillians")
        self.assertEqual(db.int(teams[1], "TEAM_INX"), 1)
        self.assertEqual([db.int(r, "WINS") for r in db.tables["D_TEAM_STATS"]], [10, 11])

    def test_children_belong_to_records(self):
        db = le90.Database(small_db())
        teams = db.tables["D_TEAM_PROF"]
        self.assertEqual(list(teams[0].children), ["D_TEAM_COLORS"])
        colours = teams[1].children["D_TEAM_COLORS"].records
        self.assertEqual([db.get(c, "COLORS") for c in colours], [bytes([9, 9, 9, i]) for i in range(3)])
        self.assertEqual(db.tables["D_TEAM_STATS"][0].children, {})

    def test_rewrite_unchanged_is_identical(self):
        data = small_db()
        self.assertEqual(le90.Database(data).to_bytes(), data)

    def test_put_changes_only_that_field(self):
        data = small_db()
        db = le90.Database(data)
        team = db.tables["D_TEAM_PROF"][0]
        db.put(team, "SHORT_NAME", b"GTH\0\0")
        out = db.to_bytes()
        start = team.start + db.schemas["D_TEAM_PROF"].field("SHORT_NAME").offset
        self.assertEqual(out[start:start + 5], b"GTH\0\0")
        self.assertEqual(out[:start] + out[start + 5:], data[:start] + data[start + 5:])
        self.assertEqual(le90.Database(out).text(le90.Database(out).tables["D_TEAM_PROF"][0], "SHORT_NAME"), "GTH")

    def test_put_wrong_size_refuses(self):
        db = le90.Database(small_db())
        with self.assertRaises(le90.Le90Error):
            db.put(db.tables["D_TEAM_PROF"][0], "SHORT_NAME", b"TOOLONG")
        with self.assertRaises(le90.Le90Error):
            db.put(db.tables["D_TEAM_PROF"][0], "NO_SUCH_FIELD", b"x")

    def test_bad_magic_and_truncated_refuse(self):
        data = small_db()
        for bad in (b"LE91" + data[4:], data[:-3], data[:40], b""):
            with self.assertRaises(le90.Le90Error):
                le90.Database(bad)

    def test_trailing_bytes_refuse(self):
        with self.assertRaises(le90.Le90Error):
            le90.Database(small_db() + b"\0" * 7)


def data_at(data: bytes, name: bytes) -> int:
    """Where the table `name` starts in [DATA] (its first appearance there)."""
    return data.index(name + b"\0", data.index(b"[DATA]"))


def with_u32(data: bytes, at: int, value: int) -> bytes:
    return data[:at] + struct.pack("<I", value) + data[at + 4:]


class Hostile(unittest.TestCase):
    """A broken or made-up file is refused with one sentence, quickly; nothing else escapes the reader."""

    def refuses(self, data: bytes) -> str:
        text = str(within(10, lambda: le90.Database(data), le90.Le90Error))
        self.assertTrue(text and "\n" not in text)
        return text

    def test_record_count_past_the_end(self):
        data = small_db()
        at = data_at(data, b"D_TEAM_STATS")
        for count in (3, 1000, 0xFFFFFFFF):
            self.assertIn("claims more records", self.refuses(with_u32(data, at + 16, count)))

    def test_zero_size_table_with_a_huge_count(self):
        data = write_db([("EMPTY", []), ("D_TEAM_STATS", STATS)],
                        [("EMPTY", [b"", b""]), ("D_TEAM_STATS", [record(STATS, {"WINS": 1})])])
        self.assertEqual(le90.Database(data).to_bytes(), data)
        at = data_at(data, b"EMPTY")
        self.assertIn("claims more records", self.refuses(with_u32(data, at + 16, 0xFFFFFFFF)))

    def test_child_count_past_the_end(self):
        data = small_db()
        at = data_at(data, b"D_TEAM_COLORS")
        for count in (4, 0x7FFFFFFF):
            self.refuses(with_u32(data, at + 16, count))

    def test_field_count_past_the_end(self):
        data = small_db()
        at = data.index(b"D_TEAM_STATS")          # its layout in [DESC]
        self.assertIn("more fields than the file holds", self.refuses(with_u32(data, at + 20, 0xFFFFFFFF)))
        self.refuses(with_u32(data, at + 20, 3))

    def test_data_pointer_wrong(self):
        data = small_db()
        length = struct.unpack_from("<I", data, 4)[0]
        for wrong in (length - 1, length + 1, 0, 0xFFFFFFF0):
            self.refuses(with_u32(data, 4, wrong))

    def test_empty_short_and_unknown_table(self):
        for bad in (b"", b"LE90", b"LE90" + bytes(10), small_db()[:14]):
            self.refuses(bad)
        data = small_db()
        at = data_at(data, b"D_TEAM_STATS")
        self.assertIn("does not describe", self.refuses(data[:at] + b"D_TEAM_STATZ" + data[at + 12:]))

    def test_cut_and_changed_bytes_parse_or_refuse(self):
        """Every cut of the file and a few thousand single-byte changes: parsed or refused, nothing else."""
        data = small_db()
        rng = random.Random(90)
        tries = [data[:n] for n in range(len(data))]
        for _ in range(3000):
            at = rng.randrange(len(data))
            tries.append(data[:at] + bytes([rng.randrange(256)]) + data[at + 1:])

        def run_all():
            for bad in tries:
                try:
                    db = le90.Database(bad)
                except le90.Le90Error:
                    continue
                self.assertEqual(db.to_bytes(), bad)
            raise le90.Le90Error("done")
        self.assertEqual(str(within(60, run_all, le90.Le90Error)), "done")


if __name__ == "__main__":
    unittest.main()
