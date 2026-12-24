"""Takes what names the player out of a problem report's text: the Windows account's name and home folder, the PC's name,
what the player typed in the game, folders that may be called after a person, e-mail and network addresses, controllers
and sound devices with a name of their own, and keys.

A name comes in many forms, all of them looked for: any case, slashes either way, once, doubled or percent-encoded, 8.3
short names (JANEDO~1), JSON, HTML and C escapes, UTF-8 read as another code page, letters lost to "?", UTF-16 inside a
plain log, and glued to another word (janesgames). A path keeps its drive, the folders every PC has and the file's name;
the manager's own folders are called [game], [setup] and so on. Names that are everyday words are taken out only where
they stand as a name, or a log could not be read any more."""
import html
import html.entities
import ipaddress
import json
import os
import re
import threading
import unicodedata
from pathlib import Path
from typing import Iterable
from urllib.parse import quote, unquote

SEP = r"(?:[\\/]{1,16}|%5c|%2f)"
PART = r"(?:(?!%5c|%2f)[^\\/:*?\"<>|\r\n])+"       # one folder or file name, with its spaces
# the same inside a path of its own: it ends where the next path, argument or list entry begins
_APART = r"(?!\s)(?:(?!%5c|%2f|[\s=,'(\[]+[a-z]:[\\/]|'\s*[,\])]|\s--?\w)[^\\/:*?\"<>|\r\n;])+"
# words that are user or PC names too, but no person's: taken out of paths under Users only
PLAIN = frozenset("""admin administrator app baseball build builds cache code computer content data default desktop dev
    fastball file files folder game gamer games gaming guest home laptop local log logs main manager microsoft mlb mod
    mods owner packages pc play player private profile profiles program public python release roster rosters runtime save
    saves server setup show state steam switch system temp test text the tools user users version windows workgroup
    """.split())
# names that are everyday words in these logs: taken out only alone and with a capital ("Mark", not "mark" or "marked")
WORDS = frozenset("""alias angel april art august ball banks base bell best bill black block blue brand branch brown buffer
    card case cash center chain chance change chase church city clay cliff clock cole cook count cross dale date dawn day
    dean depth device dot draw drew east ember error event face field first fisher flash frame frank free gene glass
    grace grant gray green guy hall hand happy head heap heart hill hit home hook hope host hunter image input iron ivy
    jack joy june keen key king lane last layer legend level light line list lock long loop love low major map march mark
    marks max may merit miles mint moon miss mode music name new nick night north output page pages park parks pat path
    pool porter power press price prince queue range rate ray read red reed rich ring rob robin rock rose round run
    sample scene screen second shader shape sharp short size skip sky small song sound south speed spring sprint stadium
    stage star start stat stats step stone storm street strong sue summer sunny swift table tag team texture thread tile
    time title track trace union upper video view wade wait walker wave west white will win winter wood woods word world
    write yard young zero""".split())
_GLUE = r"(?:the|my|mr|mrs|old|new|big|games?|gaming|gamer|pc|laptop|notebook|desktop|tower|rig|home|house|user|stuff|mods?|backups?|saves?)"
_STUFF = r"(?:pcs?|games?|gaming|laptop|desktop|stuff|mods)"
_LETTER = r"[^\W\d_]"

# --- paths ------------------------------------------------------------------------------------------------------------
_ROOT = (rf"(?:(?<![A-Za-z0-9])[A-Za-z](?::|%3a)(?={SEP})|(?<![\w.:/\\\]%~-])/(?:mnt/)?[a-z](?=/)"
         rf"|\\{{1,4}}Device\\{{1,2}}HarddiskVolume\d+(?=\\)|(?:\\{{2}}|\\{{4}}|//|(?<![a-z])[a-z]{2,6}://)\[pc\](?={SEP})"
         rf"|%[A-Z_]{{3,20}}%(?={SEP})|(?<![\w\]])~(?=[\\/]))")
_PATH = re.compile(rf"(?P<root>{_ROOT})(?P<rest>(?:{SEP}{_APART})*)", re.I)
_PIECES = re.compile(rf"({SEP})({_APART})", re.I)
_EXT = r"""7z|arc|asm|atrac9|bak|bat|bin|bmp|c|cat|cfg|cmd|cpp|css|csv|dat|dds|dll|dmp|exe|gif|h|hpp|htm|html|ico|inc|ini|jpe?g|
    js|json|lib|lnk|lock|log|map|md|mp3|msi|ninja|npdm|o|obj|ogg|old|orig|pack|partial|patch|pdb|pem|png|ps1|py|pyc|pyd|pyw|rar|
    rc|res|s|spv|svg|sys|tab|tar|tex|tmp|toml|tsv|ttf|txt|uid|url|wav|webp|xml|ya?ml|zip""".replace("\n", "").replace(" ", "")
_FILE = re.compile(rf"(.{{1,120}}?\.(?:{_EXT}))(?=$|[\s,;.)'\]}}!&])(.*)", re.I | re.S)
# folders every PC, or every game folder, has
_DIR = re.compile(r"""(?:\[[a-z ]+\]|windows|system32|syswow64|program\ files(?:\ \(x86\))?|programdata|appdata|local|locallow|roaming|te?mp
    |desktop|downloads|documents|pictures|music|videos|onedrive|dropbox|google\ drive|games|games?\ files|programs|common\ files
    |steam|steamapps|common|epic\ games|gog\ games|emulation|roms|ryujinx|yuzu|portable|microsoft|nvidia(?:\ corporation)?|amd|edge
    |chrome|google|application|packages|python(?:\ ?[\d.]+)?|scripts|site-packages|lib|libs|bin|include|share|src|build|builds|tools
    |llvm|node|nodejs|git|mlb\ the\ show(?:\ 26)?|mlbts|mlbts-setup-[\d.]+|fastball(?:[- ][\d.]+)?|show\ ?mod\ ?manager(?:-[\d.]+)?
    |manager|mod-backups|game|romfs|exefs|logs?|runtime|recomp|installer|docs|mods|state|cross|frontend|nsw|temp-[\d-]+|\d{1,4}|[a-z])
    (?=$|[,;.)'\]}!]*$|\s+(?:\(|-|:|is|and|to|in|on|at|from|with|was|has|as|does|could|cannot|for|again|exists|not)\b|\s+\()""",
                  re.I | re.X)
_PROSE = re.compile(r"\s+(?:is|was|does|has|cannot|could|already|not|->|=>)(?:\s|$).*", re.S)
_HOMES = re.compile(r"users|documents and settings|docume~\d", re.I)
_USERS = re.compile(rf"({SEP}|\b[a-z](?::|%3a))(users|documents and settings|docume~\d|home)({SEP})({PART})", re.I)
_SHARED_HOMES = ("public", "default", "all users", "[user]")
_ONEDRIVE = re.compile(rf"(OneDrive - |Dropbox \(){PART}", re.I)
_HOST = re.compile(r"(?<![^\s\"'=(\[,;])(\\{2}|\\{4}|//)([\w.\-$]+)(?=[\\/])")   # \\nas\share
_SCHEME = re.compile(r"\b((?:smb|cifs|nfs|afp|s?ftp|ssh|https?|wss?)://)([^\s/:@\"'<>\[\]]+)", re.I)
_LAN = re.compile(r"(?<![\w.-])[\w-]+(?:\.[\w-]+)*\.(?:local|lan|localdomain|fritz\.box|home\.arpa)(?![\w-])", re.I)
_IMPORTED = re.compile(r"(\bsaves? imported from |\bimporting )(?!\[)[^\r\n]*?(?=:? \(?\d+ files|$)", re.M)

# --- addresses and keys -------------------------------------------------------------------------------------------------
_MAIL = re.compile(r"(?<![\w.+%-])[\w.+-]{1,64}(?:@|%40)(?:[\w-]{1,63}\.){1,8}[^\W\d_]{2,24}(?!\w)")
_IP4 = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.]*\d)")
_IP6 = re.compile(r"(?<![\w:.])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?:%\w{1,16})?(?![\w:])", re.I)
_MAC = re.compile(r"(?<![\w:-])[0-9a-f]{2}([:-])[0-9a-f]{2}(?:\1[0-9a-f]{2}){4}(?![\w:-])", re.I)
_A_VERSION = re.compile(r"(?:version|driver|ver\.?|\bv|release|dlss|fsr|ngx|sdl|build|api|python)[\s:=\"'(]{0,3}$", re.I)
_PEM = re.compile(r"-----BEGIN ([A-Z0-9 ]+)-----.*?(?:-----END \1-----|\Z)", re.S)
_VALUE = r"(?:\"[^\"\r\n]*\"?|'[^'\r\n]*'?|[^\s\"'&,;<>)}\]]+)"
_KEYS = ((re.compile(r"(://)[^\s/@:]{1,200}:[^\s/@]{1,200}@"), r"\1[key]@"),
         (re.compile(r"((?:proxy-)?authorization[\"']?\s*[:=]\s*)[^\r\n]+", re.I), r"\1[key]"),
         (re.compile(r"((?:set-)?cookie[\"']?\s*[:=]\s*)[^\r\n]+", re.I), r"\1[key]"),
         (re.compile(r"((?<![A-Za-z])(?:Bearer|Basic)\s+)[\w+/=.~-]{8,}", re.I), r"\1[key]"),
         (re.compile(r"((?:token|secret|passw(?:or)?d|passphrase|pass_?word|api[_-]?key|(?:access|private|secret|session|auth|"
                     r"account|client|storage)[_-]?key(?:[_-]?id)?|session[_-]?id|credentials?|signature|(?<![A-Za-z])(?:sig|jwt|"
                     r"hm|hmac|pwd|sid|hdnts|hdnea))[\"']?\s*(?:=|:(?!:))\s*)" + _VALUE, re.I), r"\1[key]"),
         (re.compile(r"(?<![A-Za-z0-9])(?:gh[pousr]_|github_pat_|glpat-|xox[abprs]-|sk-|hf_)[\w-]{10,}"), "[key]"),
         (re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])"), "[key]"),
         (re.compile(r"(?<![A-Za-z0-9])eyJ[\w-]{8,}\.[\w-]+(?:\.[\w-]*)?"), "[key]"),
         (re.compile(r"(discord(?:app)?\.com/api/webhooks/)\S+", re.I), r"\1[key]"),
         (re.compile(r"(?<![A-Za-z0-9])S-1-(?:5-21|12-1)(?:-\d+){3,4}(?!\d)"), "[id]"))

# --- what the game and its packages server log of the player and the PC (runtime/mlb/swkbd.c, hid.c, cfg.c, audio) ------
_TYPED = re.compile(r"(\bswkbd: [^\r\n]{0,2000}?-> )\"([^\r\n]*)")
_ANSWER = re.compile(r"(\b\w{0,20}SWKBD_ANSWER[ \t]*=[ \t]*)(?!<(?:cancel|initial)>)[^\r\n]+", re.I)
_NICKNAME = re.compile(r"(\b\w{0,20}nickname[\"']?[ \t]*[=:][ \t]*)(?!Player[ \t]*(?:$|\r|\n))[^\r\n]+", re.I)
_REQUEST = re.compile(r"(?:\brequest |diamond dynasty: \w+ \{)[^\r\n]*")   # a request of the game with its parameters
_NAMED = re.compile(r"([\"'](?:\w*_)?(?:name|nickname|username|abbrev\w*|city|text|message|motto|title)[\"']\s*:\s*)"
                    r"(\"(?:[^\"\\\r\n]|\\.)*\"?|'(?:[^'\\\r\n]|\\.)*'?)", re.I)
_LOGIN = re.compile(r"(\blogin complete for )[^\r\n]+")
_PAD = re.compile(r"(\bhid: controller \d+ )\"([^\r\n]*)\"(?= connected|$)", re.M)
_SPEAKER = re.compile(r"(\boutput device )'([^\r\n]*)'(?= opened|$)", re.M)
_MAKES = frozenset("""2 3 360 4 5 a adapter amd audio bluetooth cable controller definition device digital display dualsense
    dualshock edge elite f310 f710 for game gamepad generic hands-free hd hdmi headphone headphones headset high hid input joy-con
    joystick l line logitech microsoft nintendo nvidia one optical out output pad playstation pro ps3 ps4 ps5 r realtek s series
    sony sound speaker speakers spdif standard steam stereo switch tm usb virtual vigem windows wireless x xbox xinput 8bitdo""".split())

_SAVEDIR = (r"(?:profiles?|profile-(?:(?!%5c|%2f)[^\\/:*?\"<>|\r\n])*|\[profile\]|saves?|save-(?:tx|backups?|before-import))")
_SAVES = re.compile(rf"((?<![\w.~\[-]){_SAVEDIR}(?={SEP}|$|[:*?\"<>|\r\n]))((?:{SEP}{PART})*)", re.I | re.M)
_IS_SAVEDIR = re.compile(_SAVEDIR, re.I)
_STAMP = r"\d{8}-\d{6}(?:-\d+)?"
_OWN = re.compile(rf"""(?:saves?|save-(?:tx|backups?|before-import|size)|work|new|old|import|ready-\d+|{_STAMP}|cache|\d+|temp
    |offline-packages|account\.uid|playtime\.txt(?:\.bad)?|tutorials-seen\.txt|profile\.lock|state\.json|dd-[a-z-]+(?:\.json)?
    |unlock-all-cards\.json|cert\.pem|key\.pem|ui_download|fs_debug|texture_cache\.xml|lg\.dat|p(?:xp_milb|xp|a)_save\.bin
    |[A-Z]{{4}}[0-9A-F]{{16}}|SAVE_\d+|SAVEINFO|load|mod-manager-backup\.json|restore\.json)(?=$|[\s),;.'\]}}])""", re.I | re.X)
_ID = re.compile(r"[0-9a-f]{32}(?=$|\W)", re.I)
_BACKUP = rf"(?:-(?:auto|backup)-{_STAMP})?(?:\.(?:restoring|before-restore|partial))?(?=$|[\s),;.'\]}}])"
_COLOUR = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WIDE = re.compile(rb"(?:[\t\r\n\x20-\xff]\x00){4,}")
_PAGES = ("cp1252", "latin-1", "cp437", "cp850")
_SPELT = {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "ø": "oe", "å": "aa", "æ": "ae", "œ": "oe"}


# --- names ------------------------------------------------------------------------------------------------------------
def _character(c: str, lost: bool) -> str:
    """The pattern for one letter or sign of a name: as it is, and as other programs write it. `lost`: also as "?"."""
    if c.isascii() and c.isalnum():
        return re.escape(c)
    if c in " _.-+":
        return r"(?:[ _.+-]|%20|&nbsp;|\\{1,4}x20)?" if c == " " else r"(?:[ _.+-]|%2b)?"
    out = set()
    for one in {c, c.upper(), c.lower()}:
        raw = one.encode("utf-8")
        out |= {re.escape(one), re.escape(unicodedata.normalize("NFD", one)), re.escape(quote(one, safe=""))}
        out |= {re.escape(json.dumps(one)[1:-1]).replace(r"\\", r"\\{1,4}"), re.escape(html.escape(one))}
        for data in {raw, one.encode("latin-1", "ignore")} - {b""}:
            out |= {"".join(rf"\\{{1,4}}x{b:02x}" for b in data), "".join(rf"\\{{1,4}}{b:03o}" for b in data),
                    "".join(f"%{b:02x}" for b in data)}
        if len(one) == 1:
            out |= {rf"&\#0*{ord(one)};", rf"&\#x0*{ord(one):x};"}
            if ord(one) in html.entities.codepoint2name:
                out.add(f"&{html.entities.codepoint2name[ord(one)]};")
        if not one.isascii():
            for page in _PAGES:
                out.add(re.escape(raw.decode(page, "replace")))
                for read in ("cp1252", "latin-1"):
                    try:
                        out.add(re.escape(one.encode(page).decode(read, "replace")))
                    except UnicodeEncodeError:
                        pass
            plain = "".join(x for x in unicodedata.normalize("NFKD", one) if x.isascii())
            out |= {re.escape(x) for x in (plain, _SPELT.get(one.lower(), "")) if x}
    if lost and not c.isascii():
        out.add(r"[?\ufffd_]{1,4}")
    return "(?:" + "|".join(sorted(out, key=len, reverse=True)) + ")"


def _form(name: str) -> str:
    name = unicodedata.normalize("NFC", name)
    lost = sum(c.isascii() and c.isalnum() for c in name) > 1
    return "".join(_character(c, lost) for c in name)


def _short(name: str) -> list[str]:
    """8.3: JANEDO~1, and JA3F0C~1 when those are taken."""
    plain = re.sub(r"[^A-Za-z0-9_-]", "", name)
    if len(plain) < 2 or (len(name) <= 8 and plain == name):
        return []
    return [re.escape(plain[:6]) + r"~\d+", re.escape(plain[:2]) + r"[0-9A-F]{4}~\d+"]


def _names(name: str) -> list[str]:
    """A name and its words: "Jane Doe" is there as "Doe, Jane" too."""
    words = [w for w in re.split(r"[\s.,_-]+", name) if len(w) > 2 and not w.isdigit()]
    return [name.strip(), *(words if len(words) > 1 else ())]


def _patterns(names: Iterable[str], to: str) -> list[tuple[re.Pattern, str]]:
    """The substitutions that take `names` out. The longer the name, the less it can be a part of another word."""
    whole, part, short, words, capital, eight = [], [], [], [], [], []
    for name in sorted({n for n in names if n}, key=lambda n: (-len(n), n)):
        key = name.casefold()
        if len(name) < 2 or key in PLAIN or name.isdigit():
            continue
        if key in WORDS:
            words.append(_form(name))
            capital.append(re.escape(name[0].upper() + name[1:].lower()))
            continue
        (whole if len(name) > 6 else part if len(name) > 4 else short).append(_form(name))
        if 2 < len(name) < 7 and name[0].isalpha():
            capital.append(re.escape(name[0].upper() + name[1:].lower()) + "(?=[A-Z0-9_])")
        eight += _short(name)
    out = []

    def add(found: list, pattern: str, flags=re.I) -> None:
        if found:
            out.append((re.compile(pattern.replace("NAME", "(?:" + "|".join(found) + ")"), flags), rf"\g<before>{to}"))
    add(eight, rf"(?P<before>)(?<![A-Za-z0-9])NAME")
    add(whole, r"(?P<before>)NAME")
    add(part, rf"(?P<before>(?<!{_LETTER})(?:{_GLUE}){{0,2}})NAME")
    add(short, rf"(?P<before>(?<!{_LETTER})(?:{_GLUE}){{0,2}})NAME(?=(?:{_GLUE}|s){{0,2}}(?!{_LETTER}))")
    add(words, rf"(?P<before>(?<!{_LETTER}))NAME(?={_STUFF}(?!{_LETTER}))")
    camel = [c for c in capital if c.endswith("(?=[A-Z0-9_])")]
    add(camel, r"(?P<before>(?<![A-Z]))NAME", 0)
    add([c for c in capital if c not in camel], rf"(?P<before>(?<!{_LETTER}))NAME(?!{_LETTER})", 0)
    return out


def typed(text: str) -> set[str]:
    """What the player typed on the game's keyboard, from the game's log."""
    return {found.strip().removesuffix('"').strip() for _head, found in _TYPED.findall(text)
            if not found.startswith("(password")} - {""}


class Cleaner:
    """text() and data() give a text without what names the player. `folders`: (path, "[what it is]") of the manager's own;
    `profiles`: the profile folder of the player's own choice."""

    def __init__(self, user: str = "", homes: Iterable = (), pcs: Iterable[str] = (), names: Iterable[str] = (),
                 profiles: Iterable = (), mod_ids: Iterable[str] = (), folders: Iterable[tuple] = ()):
        self._seen: dict[str, str] = {}
        homes = [str(h).rstrip("\\/") for h in homes if h]
        profiles = [str(p).rstrip("\\/") for p in profiles if p]
        people = {n for name in (user, *names, *(re.split(r"[\\/]", h)[-1] for h in homes)) if name for n in _names(name)}
        ids = "|".join(sorted((re.escape(i) for i in mod_ids if i), key=len, reverse=True)) or r"(?!)"
        self._known = re.compile(rf"(?:{ids}){_BACKUP}", re.I)
        self._profile = re.compile(rf"profile(?:-(?:{ids}))?{_BACKUP}", re.I)
        own = [p for p in profiles if not self._profile.fullmatch(re.split(r"[\\/]", p)[-1])]
        places = [(p, "[profile]") for p in own] + [(str(p), to) for p, to in folders if p]
        places += [(h, "[home]") for h in homes if not re.search(r"[\\/]users[\\/][^\\/]+$", h, re.I)]
        self._places = sorted(((self._parts(p), to) for p, to in places), key=lambda f: -len(f[0]))
        # a folder of the player's choice is a name of its own, as a whole
        self._phrases = [(re.compile(_form(name), re.I), "[profile]") for p in own
                         if len(name := re.split(r"[\\/]", p)[-1]) > 4 and name.casefold() not in PLAIN | WORDS]
        self._bare = _patterns([n for n in pcs if n], "[pc]") + _patterns(people, "[user]")
        # a name with broken letters is put right first: a path with "&ouml;" or "?" in it would end there
        self._broken = [(re.compile(_form(n), re.I), n) for n in sorted(people, key=len, reverse=True)
                        if not n.isascii() and len(n) > 1]
        self._raw = [(re.compile(re.escape(form.encode("utf-16-le"))), "[user]".encode("utf-16-le"))
                     for n in people if not n.isascii() for form in {n, n.lower(), n.upper()}]

    # -- paths -----------------------------------------------------------------------------------------------------------
    @staticmethod
    def _parts(path: str) -> list[str]:
        return [p.lower() for p in re.split(r"[\\/]+", path) if p]

    def _place(self, root: str, parts: list[str]) -> tuple[str, int, str] | None:
        """([what it is], how many of `parts` that is, what follows in the last of them) for a path in a known folder."""
        drive = unquote(root).strip("/").lower().removeprefix("mnt/")
        have = [drive if drive.endswith(":") else drive + ":", *(unquote(p).lower() for p in parts)]
        for place, to in self._places:
            n = len(place)
            if len(have) < n or have[:n - 1] != place[:-1] or not have[n - 1].startswith(place[-1]):
                continue
            after = have[n - 1][len(place[-1]):]
            last = len(have) == n
            if not after or re.fullmatch(_BACKUP, after) or (last and re.match(r"[\s,;.)'\]}!]", after)):
                tail = parts[n - 2][len(parts[n - 2]) - len(after):] if after and n > 1 else ""
                return to, n - 1, tail
        return None

    def _path(self, m: re.Match) -> str:
        """The same paths come by the thousand in a log."""
        if m[0] not in self._seen:
            self._seen[m[0]] = self._clean_path(m)
        return self._seen[m[0]]

    def _clean_path(self, m: re.Match) -> str:
        """A path from its drive on: a known folder by what it is, else its drive, the folders every PC has, and its file."""
        root, pieces = m["root"], _PIECES.findall(m["rest"])
        end = ""   # what follows the path in the same line
        for i, (sep, part) in enumerate(pieces):
            file = _FILE.fullmatch(part)
            if file and (file[2] or i == len(pieces) - 1):
                end = file[2] + "".join(s + p for s, p in pieces[i + 1:])
                pieces = [*pieces[:i], (sep, file[1])]
                break
        known = self._place(root, [p for _s, p in pieces])
        if known:
            to, n, tail = known
            head, pieces = to + tail, pieces[n:]
            if to != "[home]":
                return head + "".join(s + p for s, p in pieces) + end
        else:
            head = root
            if pieces and _HOMES.fullmatch(pieces[0][1]):
                head += "".join(pieces[0])
                pieces = pieces[1:]
                if pieces:
                    sep, who = pieces[0]
                    head += sep + (who if who.strip().lower() in _SHARED_HOMES else "[user]")
                    pieces = pieces[1:]
        out, hidden = [head], False
        for i, (sep, part) in enumerate(pieces):
            if _IS_SAVEDIR.fullmatch(part) or self._profile.match(part):   # _after_saves does the rest
                return "".join(out) + "".join(s + p for s, p in pieces[i:]) + end
            last = i == len(pieces) - 1
            found = _DIR.match(part)
            if found and (last or found.end() == len(part)) or last and _FILE.fullmatch(part):
                out.append(sep + part)
                hidden = False
            elif last:
                prose = _PROSE.search(part)
                out.append(sep + "[folder]" + (prose[0] if prose else ""))
            elif not hidden:
                out.append(sep + "[...]")
                hidden = True
        return "".join(out) + end

    def _own(self, part: str) -> bool:
        return bool(_OWN.match(part) or self._known.match(part) or self._profile.match(part))

    def _after_saves(self, m: re.Match) -> str:
        """A path from a profile or save folder on: the game's own names stay, the first other one and the rest go."""
        head, rest = m[1], m[2]
        if head.lower().startswith("profile-") and not self._profile.match(head):
            return "profile-[name]"
        out = [head]
        for sep, part in re.findall(rf"({SEP})({PART})", rest, re.I):
            found = _ID.match(part)
            if found:
                part = "[id]" + part[found.end():]
            elif not self._own(part):
                return "".join(out) + sep + "[name]"
            out += [sep, part]
        return "".join(out)

    # -- the rest ----------------------------------------------------------------------------------------------------------
    @staticmethod
    def _ip(m: re.Match) -> str:
        """An address of a network; this PC's own ("127.0.0.1", "::1") and what is a version number stay."""
        found = m[0]
        try:
            address = ipaddress.ip_address(found.partition("%")[0])
        except ValueError:
            return found
        if address.is_loopback or address.is_unspecified or found == "255.255.255.255":
            return found
        return found if address.version == 4 and _A_VERSION.search(m.string, max(0, m.start() - 24), m.start()) else "[ip]"

    @staticmethod
    def _thing(to: str):
        def name(m: re.Match) -> str:
            words = re.findall(r"[\w-]+", m[2].lower())
            return m[0] if all(w in _MAKES for w in words) else m[1] + to
        return name

    def text(self, text: str) -> str:
        text = _CONTROL.sub("", _COLOUR.sub("", text))
        for pattern, name in self._broken:
            text = pattern.sub(lambda m, name=name: m[0] if m[0].isalnum() else name, text)
        text = _TYPED.sub(r"\1[typed]", text)
        text = _ANSWER.sub(r"\1[typed]", text)
        text = _REQUEST.sub(lambda m: _NAMED.sub(r"\1[typed]", m[0]), text)
        text = _LOGIN.sub(r"\1[name]", text)
        text = _PAD.sub(self._thing("[controller]"), text)
        text = _SPEAKER.sub(self._thing("[sound device]"), text)
        text = _PEM.sub("[key]", text)
        for pattern, to in _KEYS:
            text = pattern.sub(to, text)
        text = _MAIL.sub("[email]", text)
        text = _MAC.sub("[mac]", text)
        text = _IP4.sub(self._ip, text)
        text = _IP6.sub(self._ip, text)
        text = _NICKNAME.sub(r"\1[name]", text)
        text = _HOST.sub(r"\1[pc]", text)
        text = _SCHEME.sub(self._server, text)
        text = _LAN.sub("[pc]", text)
        text = _PATH.sub(self._path, text)
        text = _IMPORTED.sub(r"\1[folder]", text)
        text = _USERS.sub(lambda m: m[0] if m[4].strip().lower() in _SHARED_HOMES or m[4].startswith("[")
                          else f"{m[1]}{m[2]}{m[3]}[user]", text)
        text = _ONEDRIVE.sub(r"\1[name]", text)
        text = _SAVES.sub(self._after_saves, text)
        for pattern, to in (*self._phrases, *self._bare):
            text = pattern.sub(to, text)
        return text

    @staticmethod
    def _server(m: re.Match) -> str:
        """A server on the web stays; one without a dot in its name is a PC in the house."""
        web = m[1].lower().startswith(("http", "ws"))
        return m[0] if web and ("." in m[2] or m[2].lower() == "localhost") else m[1] + "[pc]"

    def data(self, data: bytes) -> str:
        return self.text(self.decode(data))

    def decode(self, data: bytes) -> str:
        """The text of a log in any encoding; one that changes on the way is read line by line."""
        for bom, name in ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
            if data.startswith(bom):
                data = data[len(bom):]
                if name != "utf-8":
                    return data.decode(name, "replace")
        start = data[:4096]
        if start.count(0) * 3 > len(start):
            return data.decode("utf-16-le" if start[1::2].count(0) >= start[::2].count(0) else "utf-16-be", "replace")
        for pattern, to in self._raw:
            data = pattern.sub(lambda _m, to=to: to, data)
        data = _WIDE.sub(lambda m: m[0].decode("utf-16-le", "replace").encode("utf-8"), data)
        out = []
        for line in data.splitlines(keepends=True):
            try:
                out.append(line.decode("utf-8"))
            except UnicodeDecodeError:
                out.append(line.decode("cp1252", "replace"))
        return "".join(out)


# --- this PC ------------------------------------------------------------------------------------------------------------
def _long_and_short(path: str) -> list[str]:
    out = [path]
    try:
        import ctypes
        for call in ("GetShortPathNameW", "GetLongPathNameW"):
            room = ctypes.create_unicode_buffer(1024)
            if getattr(ctypes.windll.kernel32, call)(path, room, 1024):
                out.append(room.value)
    except (ImportError, AttributeError, OSError):
        pass
    return out


def full_name(wait: float = 2.0) -> str:
    """The Windows account's full name ("Jane Doe" for jdoe), "" when it has none. A PC in a company's network may ask its
    server, so that is given `wait` seconds."""
    found = []

    def ask() -> None:
        try:
            import ctypes
            size = ctypes.c_ulong(512)
            room = ctypes.create_unicode_buffer(size.value)
            if ctypes.windll.secur32.GetUserNameExW(3, room, ctypes.byref(size)):   # NameDisplay
                found.append(room.value)
                return
        except (ImportError, AttributeError, OSError):
            return
        found.append(_local_full_name())
    thread = threading.Thread(target=ask, daemon=True)
    thread.start()
    thread.join(wait)
    return found[0] if found else ""


def _local_full_name() -> str:
    """The same for an account of this PC alone, which GetUserNameExW does not name (NetUserGetInfo, level 10)."""
    import ctypes

    class Info(ctypes.Structure):
        _fields_ = [(n, ctypes.c_wchar_p) for n in ("name", "comment", "usr_comment", "full_name")]
    try:
        netapi, info = ctypes.windll.netapi32, ctypes.POINTER(Info)()
        if netapi.NetUserGetInfo(None, ctypes.c_wchar_p(os.environ.get("USERNAME", "")), 10, ctypes.byref(info)):
            return ""
        name = info.contents.full_name or ""
        netapi.NetApiBufferFree(info)
        return name
    except (AttributeError, OSError, ValueError):
        return ""


def for_this_pc(names: Iterable[str] = (), profiles: Iterable = (), mod_ids: Iterable[str] = (),
                folders: Iterable[tuple] = ()) -> Cleaner:
    """The Cleaner for the account and the PC the manager runs on."""
    import getpass
    import platform
    env = os.environ.get
    users = {env("USERNAME", ""), full_name()}
    try:
        users.add(getpass.getuser())
    except (OSError, ImportError, KeyError):
        pass
    homes = {env("USERPROFILE", "")}
    try:
        homes.add(str(Path.home()))
    except (OSError, RuntimeError):
        pass
    homes = {form for home in homes if home for form in _long_and_short(home)}
    pcs = {env("COMPUTERNAME", ""), platform.node(), platform.node().split(".")[0], env("USERDOMAIN", ""),
           env("USERDNSDOMAIN", "")}
    folders = [(form, to) for path, to in folders if path for form in _long_and_short(str(path))]
    return Cleaner(homes=homes, pcs=pcs, names=[*users, *names], profiles=profiles, mod_ids=mod_ids, folders=folders)
