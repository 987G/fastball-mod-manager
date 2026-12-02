"""Sound banks (app/audio/bnk.py): reading waveforms and putting PCM sounds in, on synthetic banks."""
import struct
import unittest

from app.audio import bnk
from tests import audio_fixtures as fx


def pcm(frames: int, channels: int = 1, value: int = 0x0102) -> bytes:
    return struct.pack("<h", value) * frames * channels


def sample_bank(streams=("sfx_streams/thunder.at9",)) -> bytes:
    return fx.bnk_file([fx.bnk_wave("Bat1_v3_07.wav", 0, 1, 100),
                        fx.bnk_wave("Bat Crack Hard_01.wav", 1, 2, 4000),
                        fx.bnk_wave("Loop_Amb.wav", 1, 1, 4000, loop_start=0),
                        fx.bnk_wave("GoBack.wav", 7, 1, 300),
                        fx.bnk_wave("Bat1_v3_07.wav", 0, 1, 50, fill=0x22),
                        fx.bnk_wave("Catch_v3_01.wav", 0, 1, 64),
                        fx.bnk_wave("Shower.wav", 1, 1, 4000, loop_start=100, loop_end=3000)], streams)


def wave_bytes(data: bytes, bank: bnk.Bank, w: bnk.Wave) -> bytes:
    start = bank.data_offset + w.offset
    return data[start:start + w.length]


class ReadTest(unittest.TestCase):
    def test_read_waves_names_codecs(self):
        b = bnk.read(sample_bank())
        got = [(w.index, w.name, w.codec_name, w.channels, w.samples, w.loops) for w in b.waves]
        self.assertEqual(got, [(0, "Bat1_v3_07.wav", "PCM", 1, 100, False),
                               (1, "Bat Crack Hard_01.wav", "ATRAC9", 2, 4000, False),
                               (2, "Loop_Amb.wav", "ATRAC9", 1, 4000, True),
                               (3, "GoBack.wav", "ADPCM", 1, 300, False),
                               (4, "Bat1_v3_07.wav", "PCM", 1, 50, False),
                               (5, "Catch_v3_01.wav", "PCM", 1, 64, False),
                               (6, "Shower.wav", "ATRAC9", 1, 4000, True)])
        self.assertEqual(b.waves[0].rate, bnk.RATE)
        self.assertEqual(bnk.pcm_of(b, b.waves[4]), b"\x22" * 100)

    def test_stream_names_are_not_waves(self):
        b = bnk.read(sample_bank(("reaction_streams/a.xvag", "b.at9")))
        self.assertEqual(len(b.waves), 7)

    def test_not_a_bank(self):
        for bad in (b"RIFF" + bytes(0x300), fx.bank()):
            with self.assertRaises(bnk.BnkError):
                bnk.read(bad)
        data = bytearray(sample_bank())
        struct.pack_into("<I", data, 24, 0x10)     # ZLSD no longer right after the data
        with self.assertRaises(bnk.BnkError):
            bnk.read(bytes(data))

    def test_find_by_name_any_case_or_index(self):
        b = bnk.read(sample_bank())
        self.assertEqual([w.index for w in b.find("bat1_V3_07")], [0, 4])
        self.assertEqual([w.index for w in b.find("BAT1_v3_07.WAV")], [0, 4])
        self.assertEqual([w.index for w in b.find("#4")], [4])
        self.assertEqual([w.index for w in b.find(1)], [1])
        self.assertEqual(b.find("nothing"), [])


class ReplaceTest(unittest.TestCase):
    def test_same_sound_same_bytes(self):
        data = sample_bank()
        b = bnk.read(data)
        self.assertEqual(bnk.replace(data, [("#5", bnk.pcm_of(b, b.waves[5]))]), data)

    def test_shorter_sound_in_place(self):
        data = sample_bank()
        new = bnk.replace(data, [("Catch_v3_01", pcm(10))])
        self.assertEqual(len(new), len(data))
        b, nb = bnk.read(data), bnk.read(new)
        self.assertEqual([w.offset for w in b.waves], [w.offset for w in nb.waves])
        self.assertEqual(nb.waves[5].samples, 10)
        self.assertEqual(bnk.pcm_of(nb, nb.waves[5]), pcm(10))
        self.assertEqual(new[:b.data_offset], data[:b.data_offset])

    def test_longer_sound_moves_later_waves(self):
        data = sample_bank()
        long_pcm = pcm(48000, 2)
        new = bnk.replace(data, [("bat crack hard_01.wav", long_pcm)])
        b, nb = bnk.read(data), bnk.read(new)
        self.assertEqual(len(nb.waves), len(b.waves))
        w = nb.waves[1]
        self.assertEqual((w.name, w.codec, w.channels, w.samples, w.rate), ("Bat Crack Hard_01.wav", bnk.PCM, 2, 48000,
                                                                            bnk.RATE))
        self.assertEqual(bnk.pcm_of(nb, w), long_pcm)
        for old, now in zip(b.waves, nb.waves):
            self.assertEqual(now.offset % 16, 0)
            if old.index != 1:
                self.assertEqual(wave_bytes(new, nb, now), wave_bytes(data, b, old))
        shift = nb.waves[2].offset - b.waves[2].offset
        self.assertGreater(shift, 0)
        self.assertEqual(shift % 16, 0)
        # every slot follows its waveform (stream names too), the empty slot stays
        self.assertEqual(len(nb.slots), len(b.slots))
        for s0, s1 in zip(b.slots, nb.slots):
            if s0 == 0xFFFFFFFFFFFFFFFF:
                self.assertEqual(s1, s0)
            elif s0 > b.waves[1].offset:
                self.assertEqual(s1, s0 + shift)
            else:
                self.assertEqual(s1, s0)
        stream_at = nb.data_offset + nb.slots[-2]
        self.assertEqual(new[stream_at:stream_at + 11], b"sfx_streams")
        # sections: data a whole number of 0x1000 bytes, ZLSD after it, the file ends there
        (_, _), (d_off, d_size), (z_off, z_size) = nb.sections
        self.assertEqual(d_size % 0x1000, 0)
        self.assertEqual(z_off, d_off + d_size)
        self.assertEqual(len(new), z_off + z_size)
        self.assertEqual(new[z_off:z_off + 4], b"ZLSD")

    def test_name_matches_every_copy_and_later_change_wins(self):
        data = sample_bank()
        new = bnk.replace(data, [("Bat1_v3_07", pcm(20, value=1)), ("#4", pcm(30, value=2))])
        nb = bnk.read(new)
        self.assertEqual(bnk.pcm_of(nb, nb.waves[0]), pcm(20, value=1))
        self.assertEqual(bnk.pcm_of(nb, nb.waves[4]), pcm(30, value=2))

    def test_refusals(self):
        data = sample_bank()
        cases = [("Nope.wav", pcm(10), "no sound called Nope.wav"),
                 ("Shower.wav", pcm(10), "repeats in the game"),
                 ("GoBack.wav", pcm(10), "can't write yet"),
                 ("Catch_v3_01", b"", "between a moment")]
        for key, sound, words in cases:
            with self.assertRaises(bnk.BnkError) as err:
                bnk.replace(data, [(key, sound)])
            self.assertIn(words, str(err.exception))
        b = bnk.read(data)
        with self.assertRaisesRegex(bnk.BnkError, "needs 2 channels"):
            bnk.check_new(b.waves[1], 1, bnk.RATE, 100)
        with self.assertRaisesRegex(bnk.BnkError, "48000 Hz"):
            bnk.check_new(b.waves[1], 2, 44100, 100)

    def test_one_name_rule(self):
        # I1: ".wav" goes first, then the spaces round the name (the game has "Stats In T1 .wav")
        for name, key in (("Stats In T1 .wav", "stats in t1"), (" X.wav", "x"), ("X", "x"), ("Y.WAV", "y"),
                          ("transition_05.wav l", "transition_05.wav l")):
            self.assertEqual(bnk.plain_name(name), key)
        b = bnk.read(fx.bnk_file([fx.bnk_wave("Stats In T1 .wav"), fx.bnk_wave(" X.wav")]))
        self.assertEqual([w.index for w in b.find("Stats In T1")], [0])
        self.assertEqual([w.index for w in b.find("stats in t1 .WAV")], [0])
        self.assertEqual([w.index for w in b.find("x")], [1])

    def test_repeating_sounds_refused_whole_or_part(self):
        # a test game (phase 10c fix wave) heard replaced looping sounds play, but never heard them repeat: refused
        data = sample_bank()
        b = bnk.read(data)
        self.assertEqual((b.waves[2].loops, b.waves[2].loops_whole), (True, True))
        self.assertEqual((b.waves[6].loops, b.waves[6].loops_whole), (True, False))
        for key in ("Loop_Amb", "Shower"):
            with self.assertRaisesRegex(bnk.BnkError, "repeats in the game"):
                bnk.replace(data, [(key, pcm(300))])
        plain = bnk.read(bnk.replace(data, [("Catch_v3_01", pcm(20))]))
        c = plain.data_offset + plain.waves[5].offset + plain.waves[5].length - 40 - 0x20
        self.assertEqual(struct.unpack_from("<iI", plain.data, c + 0x18), (-1, 0))

    def test_bank_size_cap(self):
        # I3: a bank past MAX_BANK is refused before anything is built; new_size says the size without building
        data = sample_bank()
        changes = [("Bat Crack Hard_01", pcm(48000, 2))]
        size = bnk.new_size(data, [(k, len(p)) for k, p in changes])
        self.assertEqual(size, len(bnk.replace(data, changes)))
        old = bnk.MAX_BANK
        bnk.MAX_BANK = size - 1
        try:
            with self.assertRaisesRegex(bnk.BnkError, "bigger than"):
                bnk.replace(data, changes)
            with self.assertRaisesRegex(bnk.BnkError, "bigger than"):
                bnk.new_size(data, [(k, len(p)) for k, p in changes])
        finally:
            bnk.MAX_BANK = old

    def test_growing_before_an_unaligned_stream_name(self):
        # M2/M3: a waveform followed by a stream name (off the 16-byte grid) grows: the name and the waveforms after
        # it move by a multiple of 16, every slot follows, the name's bytes are unchanged
        data = fx.bnk_file([fx.bnk_wave("A.wav", 0, 1, 10), "sfx_streams/odd name.at9", fx.bnk_wave("B.wav", 0, 1, 10)])
        b = bnk.read(data)
        new = bnk.replace(data, [("A", pcm(1000))])
        nb = bnk.read(new)
        self.assertEqual([w.name for w in nb.waves], ["A.wav", "B.wav"])
        self.assertEqual(nb.waves[1].offset % 16, 0)
        shift = nb.waves[1].offset - b.waves[1].offset
        self.assertEqual(shift % 16, 0)
        name_slot = [s for s in b.slots if s % 16][0]
        moved = [s for s in nb.slots if s % 16][0]
        self.assertEqual(moved, name_slot + shift)
        at = nb.data_offset + moved
        self.assertEqual(new[at:at + 24], b"sfx_streams/odd name.at9")
        self.assertEqual(bnk.pcm_of(nb, nb.waves[1]), bnk.pcm_of(b, b.waves[1]))

    def test_cap_only_when_our_sounds_make_it_bigger(self):
        # round 2: a bank already over the cap (a mod's whole copy) takes a sound that doesn't grow it
        data = sample_bank()
        old = bnk.MAX_BANK
        bnk.MAX_BANK = len(data) - 1
        try:
            new = bnk.replace(data, [("Catch_v3_01", pcm(10))])          # in place: same size
            self.assertEqual(len(new), len(data))
            self.assertEqual(bnk.new_size(data, [("Catch_v3_01", 20)]), len(data))
            with self.assertRaisesRegex(bnk.BnkError, "bigger"):
                bnk.replace(data, [("Bat Crack Hard_01", pcm(48000, 2))])
        finally:
            bnk.MAX_BANK = old
        self.assertEqual(bnk.planned_size(data, [("Bat Crack Hard_01", 48000 * 4)]),
                         len(bnk.replace(data, [("Bat Crack Hard_01", pcm(48000, 2))])))


if __name__ == "__main__":
    unittest.main()
