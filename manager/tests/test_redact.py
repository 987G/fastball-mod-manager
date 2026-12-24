"""app/redact.py: names, folders and addresses taken out of a problem report, in every form they come in. All names are
made up."""
import json
import time
import unittest
from unittest import mock
from urllib.parse import quote

from app import redact


def real(text: str) -> str:
    """The texts here say <U> and (at): check_release.py lets no file with a user path or an address be published."""
    return text.replace("<U>", "Users").replace("<u>", "users").replace("(at)", "@")


class Cleaner(redact.Cleaner):
    def __init__(self, homes=(), folders=(), **more):
        super().__init__(homes=[real(h) for h in homes], folders=[(real(str(p)), to) for p, to in folders], **more)

    def text(self, text):
        return super().text(real(text))


HOME = real(r"C:\<U>\Marvolo Quillfeather")


def cleaner(user="Marvolo Quillfeather", home=HOME, pcs=("ATTIC-TOWER9",), **more) -> Cleaner:
    return Cleaner(user=user, homes=[home], pcs=pcs, mod_ids=("rtts-bundle", "perks-plus"), **more)


class Case(unittest.TestCase):
    def gone(self, text, *names, by=None, keeps=()):
        out = (by or cleaner()).text(text)
        for name in names or ("marvolo", "quillfeather", "marvol~", "attic-tower9"):
            self.assertNotIn(name.lower(), out.lower(), f"{text!r} -> {out!r}")
        for part in keeps:
            self.assertIn(part, out, f"{text!r} -> {out!r}")
        return out


class NameTests(Case):
    def test_paths_in_every_form(self):
        for text in (HOME + r"\Desktop\x.log", HOME.replace("\\", "/") + "/Desktop/x.log",
                     HOME.replace("\\", "\\\\") + r"\\Desktop\\x.log", HOME.replace("\\", "\\\\\\\\") + r"\\\\Desktop\\\\x.log",
                     HOME.upper() + r"\DESKTOP\X.LOG", HOME.lower() + r"\desktop\x.log",
                     "/c/<U>/Marvolo Quillfeather/Desktop/x.log", "/mnt/c/<u>/marvolo quillfeather/x.log",
                     r"C:\<U>\MARVOL~1\AppData\Local\Temp\x.log", r"c:/<u>/marvol~2/appdata/x.log",
                     r"C:\<U>\MA3F0C~1\AppData\x.log", r"C:\DOCUME~1\MARVOL~1\LOCALS~1\x.log",
                     r"\\?\C:\<U>\Marvolo Quillfeather\x.log", r"\Device\HarddiskVolume3\<U>\Marvolo Quillfeather\x.log",
                     "file:///C:/<U>/Marvolo%20Quillfeather/x.log", "C%3A%5C<U>%5CMarvolo%20Quillfeather%5Cx.log",
                     "file:///C:/<U>/Marvolo+Quillfeather/x.log",
                     r"C:\<U>/Marvolo Quillfeather\\mixed/x.log", "C:\\<U>\\\\Marvolo Quillfeather/x.log",
                     r"MLB_PROFILE=C:\<U>\Marvolo Quillfeather\x.log", r"cannot open 'C:\<U>\Marvolo Quillfeather\x.log'",
                     json.dumps({"path": HOME + r"\x.log"}), json.dumps(json.dumps({"path": HOME + r"\x.log"}))):
            with self.subTest(text):
                self.gone(text, keeps=[".log" if ".LOG" not in text else ".LOG"])

    def test_the_folder_alone_at_the_end(self):
        for text in (HOME, HOME + "\n", f'"{HOME}"', f"({HOME})", f"{HOME}: not found", f"at {HOME}, line 3", f"{HOME}."):
            self.gone(text)

    def test_the_name_without_a_path(self):
        for text in ("hello Marvolo Quillfeather", "USERNAME=Marvolo Quillfeather", "marvolo.quillfeather",
                     "Marvolo_Quillfeather", "MarvoloQuillfeather", "marvolo-quillfeather-backup", "QUILLFEATHER, Marvolo",
                     "Marvolo's roster", "ATTIC-TOWER9\\Marvolo Quillfeather", "on attic-tower9.local",
                     r"\\ATTIC-TOWER9\share\x", "//attic-tower9/share"):
            with self.subTest(text):
                self.gone(text)

    def test_somebody_elses_folder(self):
        for text in (r"C:\<U>\Philippa\Desktop\x", "D:/<U>/philippa/x", r"C:\\<U>\\Philippa", "/home/philippa/x",
                     r"C:\Documents and Settings\Philippa\x", r"E:\OneDrive - Philippa and Sons\x",
                     r"\\PHILIPPA-NAS\games\x", r'"\\\\philippa-nas\\games\\x"'):
            with self.subTest(text):
                self.gone(text, "philippa")

    def test_short_names_do_not_break_other_words(self):
        by = cleaner(user="Gus", home=r"C:\<U>\Gus", pcs=("GUSPC",))
        self.gone(r"C:\<U>\Gus\x", "gus", by=by)
        out = self.gone(r"gus GUS Gus's profile_gus GusPC gus2", "gus", by=by)
        self.assertIn("profile_", out)
        self.assertEqual(by.text("August, disgust, Angus"), "August, disgust, Angus")
        self.assertEqual(self.gone("GusStuff", "gus", by=by), "[user]Stuff")

    def test_an_everyday_word_as_name_goes_from_paths_only(self):
        by = cleaner(user="Games", home=r"C:\<U>\Games", pcs=("PC",))
        self.assertEqual(by.text(r"C:\Games\MLB The Show 26 on a PC"), r"C:\Games\MLB The Show 26 on a PC")
        self.assertEqual(by.text(r"C:\<U>\Games\x"), real(r"C:\<U>\[user]\x"))

    def test_names_with_signs_of_patterns(self):
        by = cleaner(user="a.b(c)+[d]$", home=r"C:\<U>\a.b(c)+[d]$")
        self.gone(r"C:\<U>\a.b(c)+[d]$\x and a.b(c)+[d]$!", "a.b(c)", by=by)

    def test_a_home_folder_with_another_name_or_elsewhere(self):
        by = cleaner(user="mquill", home=r"D:\People\marvo.ATTIC")
        for text in (r"D:\People\marvo.ATTIC\x", "d:/people/MARVO.attic/x", "marvo.ATTIC", "mquill"):
            self.gone(text, "marvo", "mquill", by=by)

    def test_letters_beyond_ascii(self):
        name = "Zoë Åkerström"
        by = cleaner(user=name, home="C:\\<U>\\" + name)
        import unicodedata
        forms = [name, name.upper(), name.lower(), unicodedata.normalize("NFD", name), quote(name), quote(name).lower(),
                 json.dumps(name), json.dumps(json.dumps(name)), name.encode("utf-8").decode("cp1252", "replace"),
                 name.encode("utf-8").decode("latin-1"), name.encode("cp850").decode("cp1252", "replace"),
                 name.encode("ascii", "replace").decode(), name.encode("ascii", "replace").decode().replace("?", "\ufffd")]
        for text in forms:
            for full in (text, f"see {text} there", f"C:\\Temp\\{text}\\x"):
                with self.subTest(full):
                    out = by.text(full)
                    self.assertNotIn("kerstr", out.lower(), out)
                    self.assertNotIn("zo", out.lower(), out)

    def test_a_name_in_another_alphabet(self):
        by = cleaner(user="Мария", home="C:\\<U>\\Мария")
        self.assertNotIn("мария", by.text("C:\\<U>\\Мария\\x Мария МАРИЯ").lower())
        self.assertEqual(by.text("what????? ok"), "what????? ok")

    def test_ordinary_lines_stay(self):
        for text in ("[manager 2026-12-23 17:00:00] Serving http://127.0.0.1:8645/",
                     r"[host] log: C:\Games\MLB The Show 26/logs/mlb.log", "[120/333] CC runtime/mlb/hid.c",
                     "FATAL: access violation (0xc0000005) at host 0x7ff6 (mlb+0x12ab), reading address 0x10",
                     r"[host] playtime: 3 h (C:\Games\MLB The Show 26/profile/playtime.txt)", "save/load options",
                     r"C:\<U>\Public\x", "python 3.14.7, numpy@2.1.0", "TypeError: 'NoneType' object"):
            self.assertEqual(cleaner().text(text), real(text))


    def test_a_short_name_glued_to_another_word(self):
        by = cleaner(user="Gus", home=r"C:\<U>\Gus", pcs=("GUSPC",))
        for text in ("gusgames", "GusGames", "GUSPC", "gus-pc", "gus_2", "gus2", "thegus", "MyGusLaptop", "gusmods", "gus's"):
            self.gone(text, "gus", by=by)

    def test_a_name_in_the_middle_of_ordinary_words(self):
        by = cleaner(user="Ender", home=r"C:\<U>\Ender")
        self.assertEqual(by.text("render sender gfx_render: rendering blenders"), "render sender gfx_render: rendering blenders")
        self.gone("Ender ender's enderpc ENDER_1 thisIsEnderStuff", "ender", by=by)
        self.gone("xxmarvoloxx quillfeatherfan99")

    def test_a_name_that_is_an_everyday_word_here(self):
        by = cleaner(user="Mark", home=r"C:\<U>\Mark", pcs=("MarkPC",))
        said = "mark 3 of marked pages, watermark, benchmark; markers"
        self.assertEqual(by.text(said), said)
        self.gone("Mark's PC, Mark, markpc, C:\\<U>\\mark\\x.log", "mark", by=by)

    def test_escaped_and_broken_letters(self):
        by = cleaner(user="J\u00f6rg", home="C:\\<U>\\J\u00f6rg")
        for text in (r"J\xf6rg", r"J\xc3\xb6rg", r"J\\xc3\\xb6rg", r"J\303\266rg", r"J\366rg", "J&ouml;rg", "J&#246;rg", "J&#xF6;rg",
                     "J&#xf6;rg", "J&Ouml;RG", "J%C3%B6rg", "J%F6rg", r"J\u00f6rg", "Jorg", "Joerg", "joergpc", "J?rg", "J\ufffdrg",
                     "J\u00c3\u00b6rg", "Jo\u0308rg"):
            for whole in (text, f"see {text}.", f"C:\\<U>\\{text}\\x.log", f"b'C:\\\\<U>\\\\{text}\\\\x.log'"):
                with self.subTest(whole):
                    out = by.text(whole).lower()
                    self.assertNotIn("rg", out.replace("[user]", ""), out)

    def test_the_accounts_full_name(self):
        by = cleaner(user="pq", home=r"C:\<U>\pq", names=["Philippa Hoxworth"])
        self.gone("Philippa Hoxworth, HOXWORTH, philippa.hoxworth, hoxworthfan", "philippa", "hoxworth", by=by)
        self.assertIsInstance(redact.full_name(), str)
        with mock.patch.object(redact, "_local_full_name", side_effect=lambda: time.sleep(5)), \
                mock.patch("ctypes.windll") as dll:
            dll.secur32.GetUserNameExW.return_value = 0
            began = time.monotonic()
            self.assertEqual(redact.full_name(wait=0.1), "")   # a company's server that does not answer
        self.assertLess(time.monotonic() - began, 2)


class PlayerTests(Case):
    """What the runtime and the packages server log of the player and the PC."""
    ASK = 'swkbd: ShowKeyboard from main+0x1234 (UTF-16 out): "First Name" (1-12 units, disabled keys 0x26)'

    def test_what_was_typed(self):
        for text, want in ((f'{self.ASK} -> "Philippa"', f"{self.ASK} -> [typed]"),
                           (f'[host] {self.ASK} [SWKBD_ANSWER] -> "Phil "Pip" -> "x"', f"[host] {self.ASK} [SWKBD_ANSWER] -> [typed]"),
                           (f'{self.ASK.replace("ShowKeyboard", "inline keyboard:")} -> "Philippa', None),
                           (f"{self.ASK} -> cancelled", f"{self.ASK} -> cancelled")):
            out = self.gone(text, "phil", "pip")
            self.assertEqual(out, want or out)

    def test_what_was_typed_goes_everywhere_else(self):
        log = (f'{self.ASK} -> "Philippa"\n{self.ASK.replace("First", "Last")} -> "Hoxworth-Lee"\n{self.ASK} -> "27"\n'
               f'{self.ASK} -> "The Home Run Kings"\n{self.ASK} -> "(password, 5 units, not logged)"\n{self.ASK} -> cancelled\n')
        found = redact.typed(log)
        self.assertEqual(found, {"Philippa", "Hoxworth-Lee", "27", "The Home Run Kings"})
        by = cleaner(names=found)
        self.gone(log + "now batting: P. HOXWORTH-LEE, Philippa; the home run kings win", "philippa", "hoxworth", "kings", by=by)
        said = "home run at frame 27, 127 runs, password"
        self.assertEqual(by.text(said), said)

    def test_settings_the_player_wrote(self):
        self.gone("[host] cfg: mlb.cfg: MLB_SWKBD_ANSWER=Philippa", "philippa")
        self.assertEqual(cleaner().text("MLB_SWKBD_ANSWER=<initial>"), "MLB_SWKBD_ANSWER=<initial>")

    def test_controllers_and_sound(self):
        head = "[host] hid: controller 1 "
        for name in ("Xbox 360 Controller", "DualSense Wireless Controller", "Nintendo Switch Pro Controller", "Joy-Con (L)"):
            text = f'{head}"{name}" connected as player 1 (xbox layout, rumble)'
            self.assertEqual(cleaner().text(text), text)
        for name in ("Philippa's DualSense", 'Philippa "P" Pad'):
            out = self.gone(f'{head}"{name}" connected as player 1 (xbox layout, rumble)', "philippa", '"p"')
            self.assertIn("[controller] connected as player 1", out)
        sound = "[host] audio: output device '{}' opened, 48000 Hz"
        self.assertEqual(cleaner().text(sound.format("Speakers (Realtek(R) Audio)")), sound.format("Speakers (Realtek(R) Audio)"))
        self.gone(sound.format("Headphones (Philippa's AirPods)"), "philippa", keeps=["[sound device] opened, 48000 Hz"])

    def test_the_games_requests_and_the_login(self):
        for text in ("12:00:01 #1 request club.rename {'team_name': \"Philippa's Nine\", 'id': 4} answered",
                     '12:00:01 diamond dynasty: create_team {"city": "Philippa", "abbreviation": "PHILIPPA", "id": 4}',
                     "12:00:01 #1 login complete for Philippa"):
            self.gone(text, "philippa")
        self.gone("request x {'name': 'a', 'id': 4} answered", "'a'", keeps=["'id': 4} answered"])


class FolderTests(Case):
    def setUp(self):
        self.by = cleaner(folders=[(r"D:\Philippa Hoxworth\Games\MLB The Show 26", "[game]"),
                                   (r"D:\Philippa Hoxworth\Fastball", "[setup]"), (r"E:\Hoxworth Ltd\Mod Manager", "[manager]"),
                                   (r"E:\Hoxworth Ltd\Mod Manager\state", "[state]")],
                          profiles=[r"D:\Philippa Hoxworth\Games\MLB The Show 26\Philippa saves"])

    def out(self, text):
        return self.gone(text, "philippa", "hoxworth", by=self.by)

    def test_the_managers_own_folders_are_called_what_they_are(self):
        for text, want in (
                (r"D:\Philippa Hoxworth\Games\MLB The Show 26\logs\mlb.log", r"[game]\logs\mlb.log"),
                ("d:/philippa hoxworth/games/mlb the show 26/logs/mlb.log", "[game]/logs/mlb.log"),
                (r"D:\\Philippa Hoxworth\\Games\\MLB The Show 26\\game", r"[game]\\game"),
                ("D:/Philippa%20Hoxworth/Games/MLB%20The%20Show%2026/x.txt", "[game]/x.txt"),
                (r"/d/Philippa Hoxworth/Games/MLB The Show 26/mlb.exe", "[game]/mlb.exe"),
                (r"cwd D:\Philippa Hoxworth\Games\MLB The Show 26 is there", "cwd [game] is there"),
                (r"E:\Hoxworth Ltd\Mod Manager\state\logs\build.log", r"[state]\logs\build.log"),
                (r"E:\Hoxworth Ltd\Mod Manager\app\x.py", r"[manager]\app\x.py"),
                (r"D:\Philippa Hoxworth\Games\MLB The Show 26\Philippa saves\playtime.txt", r"[profile]\playtime.txt"),
                (r"D:\Philippa Hoxworth\Games\MLB The Show 26\Philippa saves-backup-20260101-000000\save",
                 r"[profile]-backup-20260101-000000\save"),
                (r"D:\Philippa Hoxworth\Fastball\python\python.exe -I tools/build.py --deps D:\Philippa Hoxworth\Fastball\llvm --fast",
                 r"[setup]\python\python.exe -I tools/build.py --deps [setup]\llvm --fast"),
                (r"['D:\\Philippa Hoxworth\\Fastball\\a.exe', '-I', 'E:\\Hoxworth Ltd\\Mod Manager', '--port', '10010']",
                 r"['[setup]\\a.exe', '-I', '[manager]', '--port', '10010']")):
            with self.subTest(text):
                self.assertEqual(self.out(text), want)

    def test_other_folders_keep_their_drive_and_file(self):
        for text, want in (
                (r"D:\Philippa Hoxworth\Games\Other\x.log", r"D:\[...]\Games\[...]\x.log"),
                (r"D:\Philippa Hoxworth\Games\MLB The Show 26 old\x.log", None),
                (r"D:\Philippa Hoxworth", r"D:\[folder]"),
                (r"E:\Philippa saves-backup-20260101-000000", r"E:\[folder]"),
                (r"C:\<U>\Marvolo Quillfeather\Hoxworth Ltd\Team - Documents", r"C:\<U>\[user]\[...]\[folder]"),
                (r"C:\<U>\Marvolo Quillfeather\Dropbox (Hoxworth Family)\x.zip", r"C:\<U>\[user]\[...]\x.zip"),
                (r"C:\<U>\Marvolo Quillfeather\AppData\Local\Temp\tmp1\x.zip", r"C:\<U>\[user]\AppData\Local\Temp\[...]\x.zip"),
                (r"%USERPROFILE%\Hoxworth Ltd\x.zip", r"%USERPROFILE%\[...]\x.zip"),
                ("~/Hoxworth Ltd/x.zip", "~/[...]/x.zip"),
                (r"\\PHILIPPA-NAS\Hoxworth\x.zip", r"\\[pc]\[...]\x.zip"),
                (r"\\?\D:\Hoxworth\x.zip", r"\\?\D:\[...]\x.zip"),
                (r"\Device\HarddiskVolume3\Hoxworth\x.zip", r"\Device\HarddiskVolume3\[...]\x.zip"),
                ("smb://philippa-nas/hoxworth/x.zip", "smb://[pc]/[...]/x.zip"),
                ("smb://philippa-nas/", "smb://[pc]/"), ("http://philippa-nas:8080/x", "http://[pc]:8080/x"),
                ("PATH=C:\\Windows;D:\\Hoxworth;C:\\Windows\\System32", "PATH=C:\\Windows;D:\\[folder];C:\\Windows\\System32"),
                (r"copy D:\Hoxworth\a.txt to E:\Philippa\b.txt", r"copy D:\[...]\a.txt to E:\[...]\b.txt"),
                ("fs: save imported from D:/Hoxworth/save: 12 files, 3.0 MiB", None),
                ("fs: save imported from hoxworth/x: 12 files, 3.0 MiB", "fs: save imported from [folder]: 12 files, 3.0 MiB"),
                ("save import: importing hoxworth/x (12 files)", "save import: importing [folder] (12 files)")):
            with self.subTest(text):
                out = self.out(text)
                self.assertEqual(out, real(want) if want else out)

    def test_backups_of_a_profile_with_a_name(self):
        self.out(r"D:\Philippa Hoxworth\Games\MLB The Show 26\save-backups\Philippa saves-auto-20260101-000000\account.uid")
        self.out("the saves in Philippa saves are fine")

    def test_what_is_useful_stays(self):
        for text in (r"C:\Program Files (x86)\Steam\steamapps\common\x.exe", r"C:\Windows\System32\nvapi64.dll",
                     r"runtime\mlb\hid.c:120: error", "https://github.com/o/r/releases/tag/1", "a/b/c and and/or 1/2",
                     "[120/333] CC gen/main_12.c", "FATAL: x at mlb+0x12", "driver 32.0.16.2147", "// comment/here",
                     "the drive C:\\ has 3 MB free and it needs 67 MB"):
            self.assertEqual(self.by.text(text), text)


class OtherTests(Case):
    def test_mail_addresses(self):
        for text in ("jo.bloggs+games(at)mail.example.co.uk", "<jo.bloggs(at)example.com>", "mailto:jo.bloggs%40example.com",
                     "user=jo.bloggs(at)example.com;", "JO.BLOGGS(at)EXAMPLE.COM"):
            self.gone(text, "bloggs", "example")

    def test_what_comes_after_a_profile_or_save_folder(self):
        for text in (r"C:\Games\MLB\profile\Philippa's team\x.dat", "C:/Games/MLB/profile/save/Philippa/SAVE_000",
                     r"C:\\Games\\profile-Philippa\\save", r"C:\Games\MLB\profile-Philippa", r"D:\saves\Philippa\1",
                     r"C:\Games\profile\cache\0\Philippa_LIVE_ROSTERS.zip (12 B)", "x/profiles/philippa/x",
                     r"C:\Games\save-backups\profile-philippa-auto-20260101-000000\x", r"C:\G\Save\PHILIPPA"):
            with self.subTest(text):
                self.gone(text, "philippa")

    def test_the_games_own_names_there_stay(self):
        for text in (r"C:\G\profile-rtts-bundle\save", "G/profile/save-tx/ready-0000000004", r"G\profile\offline-packages\state.json",
                     r"C:\G\profile\cache\0", r"C:\G\profile-rtts-bundle-backup-20260101-000000",
                     r"C:\G\save-backups\profile-auto-20260101-000000"):
            self.assertEqual(cleaner().text(text), text)
        uid = "0123456789abcdef0123456789abcdef"
        self.assertEqual(cleaner().text(rf"G\profile\save\{uid}\CARR0000000074C4F11F\SAVE_000 is held"),
                         r"G\profile\save\[id]\CARR0000000074C4F11F\SAVE_000 is held")

    def test_a_profile_folder_of_the_players_choice(self):
        by = cleaner(profiles=[r"E:\Philippa plays\here"])
        for text in (r"E:\Philippa plays\here\save\x", "e:/philippa plays/HERE/playtime.txt", r"E:\\Philippa plays\\here"):
            self.gone(text, "philippa", by=by)

    def test_the_players_name_in_the_game(self):
        for text in ("MLB_NICKNAME=Philippa", "[host] cfg: mlb.cfg: MLB_NICKNAME=Philippa Q", "nickname = philippa",
                     "TOTK_NICKNAME=Philippa # me"):
            self.gone(text, "philippa")
        self.gone("welcome, philippa!", "philippa", by=cleaner(names=["Philippa"]))

    def test_addresses_of_the_network(self):
        for text in ("192.168.1.23", "from 10.0.0.7:49732 refused", "http://192.168.1.23/x", "peer 81.2.69.142.", "(81.2.69.142)",
                     "2001:db8:85a3::8a2e:370:7334", "[fe80::1ff:fe23:4567:890a%12]:80", "00:1A:2b:3c:4D:5e", "00-1a-2b-3c-4d-5e"):
            out = self.gone(text, "192.168", "10.0.0.7", "81.2", "2001:db8", "fe80", "1a:2b", "1a-2b")
            self.assertRegex(out, r"\[(ip|mac)\]")
        for text in ("127.0.0.1:8645", "localhost", "0.0.0.0", "::1", "std::vector", "12:30:45", "version 1.2.3.4", "driver 31.0.15.3",
                     "FSR 3.1.0.2", "v10.0.22.1", "2026-12-23 17:00:00", "1.0.20", "a::b::c", "0x7ff6:0x12"):
            self.assertEqual(cleaner().text(text), text)

    def test_keys_of_every_shape(self):
        for text in ("client_secret=Zq81xVv", "refresh_token: Zq81xVv", "authToken=Zq81xVv", "MLB_API_KEY=Zq81xVv", "jwt=Zq81xVv",
                     "Authorization: Basic Zq81xVv==", "Authorization: Digest username=x, response=Zq81xVv", "cookie: a=b; sid=Zq81xVv",
                     "Set-Cookie: s=1; t=Zq81xVv", "?X-Amz-Credential=Zq81xVv%2F2026&x=1", "&hm=Zq81xVv", "?hm=Zq81xVv&x",
                     '{"accessToken": "Zq81xVv"}', "'password': 'a Zq81xVv'", "X_API-Key: Zq81xVv", "AWS_SECRET_ACCESS_KEY=Zq81xVv",
                     "X-Amz-Signature=Zq81xVv", "session_id=Zq81xVv", "MY_PASSWORD=Zq81xVv", "sig=Zq81xVv", "Bearer Zq81xVv.a.b",
                     "MY_ghp_Zq81xVvAAAAAAAAAAAAAAAAAAAA", "eyJhbGciOiJI.Zq81xVv.abc", "AKIAZQ81XVVAAAAAAAAA",
                     "https://discord.com/api/webhooks/123/Zq81xVv"):
            with self.subTest(text):
                self.gone(text, "zq81xvv", "AAAAAAAA", keeps=["[key]"])
        for text in ("TokenAllocation, tokens: 5", "key 0x12 released", "disabled keys 0x26", "design=1", "helm=2", "monkey: 3"):
            self.assertEqual(cleaner().text(text), text)

    def test_keys_and_ids(self):
        pem = "-----BEGIN PRIVATE KEY-----\nMIIEv\nabcd\n-----END PRIVATE KEY-----"
        self.gone(f"a\n{pem}\nb", "MIIEv", "abcd", keeps=["a\n", "\nb"])
        self.gone("https://jo:hunter2(at)example.com/x?token=abc123&y=1", "hunter2", "abc123")
        self.gone("Authorization: Bearer abc.def-123", "abc.def")
        self.gone("key ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ012345", "ghp_ABC")
        self.gone("S-1-5-21-1111111111-2222222222-3333333333-1001", "1111111111")


class BytesTests(Case):
    def test_encodings(self):
        name = "Zoë Åkerström"
        by = cleaner(user=name, home="C:\\<U>\\" + name)
        line = real(f"cannot open C:\\<U>\\{name}\\x.log\r\nnext line\r\n")
        for data in (line.encode("utf-8"), line.encode("utf-8-sig"), line.encode("utf-16"), line.encode("utf-16-le"),
                     line.encode("utf-16-be"), b"\xfe\xff" + line.encode("utf-16-be"), line.encode("cp1252"),
                     line.encode("cp850"), b"plain first line\n" * 40 + line.encode("utf-16-le"),
                     b"plain\n" * 40 + line.encode("utf-16-be"), line.encode("cp1252") + line.encode("utf-8")):
            with self.subTest(data[:40]):
                out = by.data(data)
                self.assertNotIn("kerstr", out.lower())
                self.assertNotIn("zo", out.lower())
                self.assertIn("next line", out)

    def test_a_name_in_another_alphabet_inside_a_plain_log(self):
        by = cleaner(user="Мария", home="C:\\<U>\\Мария")
        out = by.data(b"plain\n" * 30 + real("C:\\<U>\\Мария\\x").encode("utf-16-le") + b"\nend")
        self.assertNotIn("Мария".encode("utf-16-le"), out.encode("latin-1", "replace"))
        self.assertNotIn("Мария", out)
        self.assertIn("end", out)

    def test_colours_and_odd_bytes_are_taken_out(self):
        self.assertEqual(cleaner().data(b"\x1b[31mred\x1b[0m\x07 ok\x00\n"), "red ok\n")

    def test_a_long_log_is_quick(self):
        line = r"[host] cfg: C:\Games\MLB The Show 26\profile\cache\0 and C:\<U>\Marvolo Quillfeather\x 12345" + "\n"
        began = time.monotonic()
        self.gone(line * 20000)
        cleaner().text("x" * 1_000_000 + "\\" * 200_000 + "a@" * 100_000)
        self.assertLess(time.monotonic() - began, 20)


if __name__ == "__main__":
    unittest.main()
