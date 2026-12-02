"""Name folding: song titles and artists to walkupdb songs (songs.py), and player names to walkupdb players (match.py
imports fold from here, so both fold the same way). Ported from the Walk-up Music tools."""
import re
import unicodedata

_SPELL = {"ß": "ss", "æ": "ae", "Æ": "ae", "ø": "o", "Ø": "o", "ð": "d",
          "Ð": "d", "þ": "th", "Þ": "th", "œ": "oe", "Œ": "oe", "ł": "l",
          "Ł": "l", "đ": "d", "Đ": "d"}
_SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}


def _ascii_words(text):
    text = "".join(_SPELL.get(c, c) for c in text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[-_/]", " ", text)
    text = re.sub(r"[^a-z0-9 ]", "", text)
    return text.split()


def fold(name):
    """Accent-folded, lower case, punctuation and Jr./Sr./II/III/IV dropped."""
    words = _ascii_words(name or "")
    kept = [w for w in words if w not in _SUFFIXES]
    return " ".join(kept or words)


# Words that make up a version note ("Clean", "Radio Edit", "Remastered 2011", "Album Version", "Official Audio").
_VERSION_WORDS = {"clean", "explicit", "dirty", "radio", "edit", "remaster", "remastered", "version", "mono",
                  "stereo", "single", "album", "bonus", "deluxe", "official", "audio", "lyrics", "lyric", "video",
                  "visualizer", "censored", "original", "extended", "mix", "from", "the", "movie"}
_CREDIT_WORDS = {"feat", "ft", "featuring", "prod"}   # "(feat. X)" / "- Prod. by X": a credit, whatever follows


def _is_version_note(text):
    """True when the whole note is a version phrase (or a feature/producer credit), not part of the title."""
    words = _ascii_words(text)
    if not words:
        return False
    if words[0] in _CREDIT_WORDS:
        return True
    if re.fullmatch(r"\s*\d{4}\s*", text):
        return True
    return all(w in _VERSION_WORDS or w.isdigit() for w in words) and any(w in _VERSION_WORDS for w in words) \
        and words[0] not in {"from", "the", "movie"}


def core_title(title):
    """Folded song title without version notes: "Song (Clean)", "Song - Radio Edit", "Song (feat. X)",
    "Song - Single Edit / Remastered 2022" and "Song" all give "song"."""
    t = title or ""
    # bracketed notes: (Clean), [Official Video], (feat. X), (2002 Remaster)
    t = re.sub(r"[\(\[]([^\)\]]*)[\)\]]", lambda m: " " if _is_version_note(m.group(1)) else m.group(0), t)
    # dash notes: "Song - Radio Edit", "Song - Prod. by X"; repeated for chained notes
    while True:
        m = re.search(r"\s[-–—]\s([^-–—]*)$", t)
        if not m or not _is_version_note(m.group(1)):
            break
        t = t[: m.start()]
    # trailing "feat. X" / "ft. X" outside brackets
    t = re.sub(r"\s(feat\.?|ft\.?|featuring)\s.*$", "", t, flags=re.I)
    return fold(t)


_STRONG = re.compile(r"\s*(?:,|;|\bfeat\.?|\bft\.?|\bfeaturing\b)\s*", re.I)
_WEAK = re.compile(r"\s*(?:&|/|\+|\bwith\b|\bx\b|\band\b)\s*", re.I)


def artist_match(file_artist, db_artists):
    """True when the file's credit is the song's artist(s). The whole credit equal to a song artist always counts.
    Parts split on , ; feat. ft. featuring each count alone. Parts split on & / + with x and count only when every
    one of them is an artist of the song ("Drake & 21 Savage"), so a band name is never cut into a fragment
    ("Malcolm X" is not "Malcolm", "Simon and Garfunkel" is not "Simon")."""
    want = {fold(a) for a in db_artists if fold(a)}
    if fold(file_artist) in want:
        return True
    for part in _STRONG.split(file_artist or ""):
        if fold(part) in want:
            return True
        weak = [fold(w) for w in _WEAK.split(part)]
        if len(weak) > 1 and all(w and w in want for w in weak):
            return True
    return False
