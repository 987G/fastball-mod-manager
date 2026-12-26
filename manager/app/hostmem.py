"""How many build processes this PC has the memory for right now.

Windows runs out in two ways: of free RAM, and of "commit" (RAM plus page file, less what every program has asked for).
The second one is what stops programs with "out of memory", and it can be nearly used up while much RAM is still free, so
both count. Fastball's gen.py looks at the RAM only, and its tools/build.py (ninja) at neither."""
import ctypes
import os

SHARE = 0.8                 # of the free memory a build may take; the rest is for Windows and other programs
GEN_WORKER = 1152 << 20     # one gen.py worker at its peak (914 MB measured 2026-12-26), with a margin
GEN_PARENT = 1024 << 20     # gen.py itself, beside its workers (961 MB measured)
COMPILER = 384 << 20        # one clang on the largest generated file (250 MB measured 2026-12-26), with a margin


class _Status(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
        (name, ctypes.c_uint64) for name in ("ram", "free_ram", "commit", "free_commit", "virtual", "free_virtual", "more")]


def free() -> int | None:
    """Bytes a new program can still get: the smaller of the free RAM and the free commit. None when Windows does not say."""
    status = _Status(length=ctypes.sizeof(_Status))
    try:
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
    except (AttributeError, OSError):
        return None
    return min(status.free_ram, status.free_commit)


def _jobs(most: int, each: int, beside: int = 0) -> int:
    got = free()
    return most if got is None else max(1, min(most, int(got * SHARE - beside) // each))


def gen_jobs() -> int:
    """Workers for gen.py: one a processor, as many as the memory allows, at least one."""
    return _jobs(os.cpu_count() or 4, GEN_WORKER, GEN_PARENT)


def compiler_jobs() -> int:
    """Compilers at a time for ninja, which by itself starts two more than there are processors."""
    return _jobs((os.cpu_count() or 4) + 2, COMPILER)
