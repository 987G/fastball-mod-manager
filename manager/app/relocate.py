"""Finding one of our own code patch sites again in another game version by the code around it.

A site is an instruction word at an offset of a module's text segment. Its signature is two short hashes: of the 8
words before it and of the 8 words after it, each word masked where it holds a number that changes when code moves
(branch and literal-load distances, ADR / ADRP page numbers, and the low 12 bits an ADD / LDR / STR adds to a register
an ADRP of the same window set). Only hashes are kept, never the game's words.

In another version the site is found again where the word equals the site's original word and both halves match, at
exactly one place. A site whose own words are PC-relative (a branch, ADR / ADRP, a literal load) would mean something
else at another place, so such a site is never moved (pc_relative). The masks follow the instruction encodings of
the Arm Architecture Reference Manual (A64), where each of those fields sits.

A window with fewer than MIN_DISTINCT different masked words around the site (padding, runs of calls) says too little
to find the site by, so it gets no signature."""
import hashlib
import struct

WINDOW = 8          # words on each side of the site
MIN_DISTINCT = 6    # different masked words the 16 around a site must hold to sign it
FORMAT = 1          # the sidecar / state record format


def pc_relative(word: int) -> bool:
    """Whether an instruction word's meaning depends on where it sits (B, BL, B.cond, CBZ/CBNZ, TBZ/TBNZ, an LDR
    literal, ADR / ADRP)."""
    return (word & 0x7C000000 == 0x14000000          # B, BL
            or word & 0xFF000010 == 0x54000000       # B.cond
            or word & 0x7E000000 == 0x34000000       # CBZ, CBNZ
            or word & 0x7E000000 == 0x36000000       # TBZ, TBNZ
            or word & 0x3B000000 == 0x18000000       # LDR (literal), also the SIMD ones
            or word & 0x1F000000 == 0x10000000)      # ADR, ADRP


def _mask(word: int, pages: set) -> int:
    if word & 0x7C000000 == 0x14000000:
        return word & 0xFC000000
    if word & 0xFF000010 == 0x54000000 or word & 0x7E000000 == 0x34000000 or word & 0x3B000000 == 0x18000000:
        return word & 0xFF00001F
    if word & 0x7E000000 == 0x36000000:
        return word & 0xFFF8001F
    if word & 0x1F000000 == 0x10000000:
        if word & 0x80000000:          # ADRP: its register now holds a page whose low 12 bits come next
            pages.add(word & 0x1F)
        return word & 0x9F00001F
    base = (word >> 5) & 0x1F
    if base in pages and (word & 0x7F800000 == 0x11000000         # ADD (immediate), 32 or 64 bit
                          or word & 0x3B000000 == 0x39000000):     # LDR / STR (unsigned immediate)
        return word & 0xFFC003FF
    return word


def mask_words(words) -> list[int]:
    """The words with their place-dependent numbers set to 0, in order (an ADRP masks later uses of its register)."""
    pages: set = set()
    return [_mask(w, pages) for w in words]


def _hash(words) -> str:
    return hashlib.sha256(struct.pack(f"<{len(words)}I", *words)).hexdigest()[:16]


def _window(text: bytes, at: int) -> list[int] | None:
    start, end = at - 4 * WINDOW, at + 4 * (WINDOW + 1)
    if at % 4 or start < 0 or end > len(text):
        return None
    return list(struct.unpack_from(f"<{2 * WINDOW + 1}I", text, start))


def signature(text: bytes, at: int) -> dict | None:
    """{"before": hash, "after": hash} of the site at byte offset `at` of a text segment; None when the window
    does not fit in the text or holds fewer than MIN_DISTINCT different masked words."""
    words = _window(text, at)
    if words is None:
        return None
    masked = mask_words(words)
    if len(set(masked[:WINDOW] + masked[WINDOW + 1:])) < MIN_DISTINCT:
        return None
    return {"before": _hash(masked[:WINDOW]), "after": _hash(masked[WINDOW + 1:])}


def find(text: bytes, original: int, sig: dict) -> list[int]:
    """Byte offsets in the text where the word is `original` and both halves of the signature match."""
    out, needle, at = [], struct.pack("<I", original), 0
    while True:
        at = text.find(needle, at)
        if at < 0:
            return out
        if at % 4 == 0 and signature(text, at) == {"before": sig.get("before"), "after": sig.get("after")}:
            out.append(at)
        at += 1


def site_key(name: str, module: str, offset: int, original: int) -> str:
    """The key of a site's signature in a sidecar or the state."""
    return f"{name}|{module}|{offset:x}|{original:08x}"
