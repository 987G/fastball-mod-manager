"""app/hostmem.py: a build never starts more processes than the PC has the memory for."""
import unittest
from unittest import mock

from app import hostmem

GB = 1 << 30


class Jobs(unittest.TestCase):
    def jobs(self, free, cpus=16):
        with mock.patch.object(hostmem, "free", return_value=free), mock.patch.object(hostmem.os, "cpu_count", return_value=cpus):
            return hostmem.gen_jobs(), hostmem.compiler_jobs()

    def test_with_plenty_of_memory_as_before(self):
        self.assertEqual(self.jobs(64 * GB), (16, 18))
        self.assertEqual(self.jobs(None), (16, 18))   # Windows does not say

    def test_little_memory_means_fewer(self):
        for free in (11 * GB, 6 * GB, 3 * GB):
            gen, clang = self.jobs(free)
            with self.subTest(free=free // GB):
                self.assertLess(gen, 16)
                self.assertLessEqual(clang, 18)
                self.assertLessEqual(gen * hostmem.GEN_WORKER + hostmem.GEN_PARENT, free)
                self.assertLessEqual(clang * hostmem.COMPILER, free)

    def test_the_compiler_is_held_back_only_when_it_is_really_tight(self):
        self.assertEqual(self.jobs(11 * GB)[1], 18)
        self.assertEqual(self.jobs(3 * GB)[1], 6)

    def test_never_none(self):
        self.assertEqual(self.jobs(0), (1, 1))
        self.assertEqual(self.jobs(200 << 20, cpus=None), (1, 1))

    def test_this_pc_answers(self):
        got = hostmem.free()
        self.assertIsInstance(got, int)
        self.assertGreater(got, 0)


if __name__ == "__main__":
    unittest.main()
