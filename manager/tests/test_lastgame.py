import os
import tempfile
import unittest
from pathlib import Path

from app import lastgame

# the shapes the game's log has (game 1.0.20), with made-up numbers
LOG = """\
[host] version: Fastball 0.2.1, game MLB The Show 26 1.0.20
[lm 0] Actual Pitch Movement: 0.788, .-1.826, (2.000 ft)
[lm 0] BATTER SWING DIAGNOSTICS:
[lm 0]
[lm 0]         {CrossXY: -0.01, 0.25, AimXY: -0.14, -0.44, ErrorXY: -0.13, -0.69, ErrorMag: 0.70}
[lm 0] Hit Type: POPUP_FORWARD
[lm 0] AutoHit::m_fAzimuthAngle\t= 70.230339f;
AutoHit::m_fInclineAngle\t= 71.955544f;
AutoHit::m_fPowerMPH\t\t= 72.088646f;
AutoHit::m_fAirDensity\t= 0.072000f;
[lm 0] Actual Pitch Movement: -0.057, .0.997, (1.000 ft)
[lm 0]         {CrossXY: -0.85, -0.19, AimXY: 0.20, 0.12, ErrorXY: 1.05, 0.31, ErrorMag: 0.25}
[lm 0] Hit Type: BUNT
AutoHit::m_fPowerMPH\t\t= 40.5f;
AutoHit::m_fAirDensity\t= 0.074000f;
[lm 0] Hit Type: LINE_DRIVE
AutoHit::m_fPowerMPH\t\t= 101.25f;
AutoHit::m_fAirDensity\t= 0.076000f;
"""


class LastGameTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        lastgame.forget()

    def test_log_values(self):
        v = lastgame.values(LOG)
        self.assertEqual((v["pitches"], v["hits"], v["bunts"], v["swings"]), (2, 2, 1, 2))
        self.assertAlmostEqual(v["hardest_hit"], 101.25)
        self.assertAlmostEqual(v["air_density"], 0.074)
        self.assertAlmostEqual(v["pitch_break"], 1.5)
        self.assertAlmostEqual(v["pci_error"], 0.25)

    def test_bunt_power_kept_apart(self):
        v = lastgame.values(LOG)
        self.assertAlmostEqual(v["hardest_bunt"], 40.5)
        only_bunt = lastgame.values("[lm 0] Hit Type: BUNT\nAutoHit::m_fPowerMPH\t\t= 30.0f;\n")
        self.assertIsNone(only_bunt["hardest_hit"])
        self.assertEqual(only_bunt["hits"], 0)

    def test_empty_log_has_nothing(self):
        v = lastgame.values("[host] nothing here\n")
        self.assertEqual((v["pitches"], v["hits"], v["swings"]), (0, 0, 0))
        self.assertIsNone(v["pitch_break"])
        self.assertIsNone(v["air_density"])

    def test_runs_file(self):
        (self.folder / "codemods-runs.txt").write_text("# runs\nfly=12\non.fly=1\nwatch=0\non.watch=0\nbad line\n"
                                                       "x=y\n", encoding="utf-8")
        self.assertEqual(lastgame.runs(self.folder), {"fly": 12, "watch": 0})
        self.assertEqual(lastgame.was_on(self.folder), {"fly": True, "watch": False})

    def test_no_log_reading_while_a_game_runs(self):
        (self.folder / "logs").mkdir()
        log = self.folder / "logs" / "mlb.log"
        log.write_text(LOG, encoding="utf-8")
        self.assertEqual(lastgame.read(self.folder)["values"]["hits"], 2)
        log.write_text("[lm 0] Hit Type: BUNT\n", encoding="utf-8")
        during = lastgame.read(self.folder, running=True)
        self.assertEqual((during["values"]["hits"], during["in_progress"]), (2, True))   # the last game's, not re-read
        self.assertEqual(lastgame.read(self.folder)["values"]["hits"], 0)
        lastgame.forget()
        self.assertEqual(lastgame.read(self.folder, running=True)["values"], None)

    def test_no_files(self):
        self.assertIsNone(lastgame.runs(self.folder))
        self.assertEqual(lastgame.read(self.folder), {"runs": None, "on": None, "values": None, "when": None,
                                                      "in_progress": False})

    def test_read_uses_the_log_beside_the_exe(self):
        (self.folder / "logs").mkdir()
        (self.folder / "logs" / "mlb.log").write_text(LOG, encoding="utf-8")
        (self.folder / "codemods-runs.txt").write_text("fly=3\n", encoding="utf-8")
        os.utime(self.folder / "logs" / "mlb.log", (1_800_000_000, 1_800_000_000))
        got = lastgame.read(self.folder)
        self.assertEqual(got["runs"], {"fly": 3})
        self.assertEqual(got["values"]["hits"], 2)
        self.assertEqual(got["when"], 1_800_000_000)
        (self.folder / "logs" / "mlb.log").write_text("[lm 0] Hit Type: BUNT\n", encoding="utf-8")
        self.assertEqual(lastgame.read(self.folder)["values"]["hits"], 0)   # a new stamp is read again


if __name__ == "__main__":
    unittest.main()
