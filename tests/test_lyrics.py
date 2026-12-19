"""Find lyrics op LRCLIB (17 dec, optie A). Zonder internet: een nagemaakt LRCLIB-antwoord, gelijk aan wat
lrclib.net op 17 dec gaf voor Careless Whisper (versies van 5:01 en 6:32).

  venv_rocm python -m unittest tests.test_lyrics   (vanuit de studiomap)
"""
import io
import json
import unittest
import urllib.parse
from unittest import mock

from app import lyrics

CW = [
    {"artistName": "Wham", "trackName": "Careless Whisper", "albumName": "Hotel California CD2", "duration": 301.0,
     "instrumental": False, "plainLyrics": "I feel so unsure\nAs I take your hand", "syncedLyrics": "[00:10.00] I feel"},
    {"artistName": "Wham!", "trackName": "Careless Whisper", "albumName": "Make It Big", "duration": 392.0,
     "instrumental": False, "plainLyrics": "", "syncedLyrics": "[00:31.20] I feel so unsure\n[00:35.00] As I take your hand"},
    {"artistName": "Karaoke Band", "trackName": "Careless Whisper", "albumName": "Sing along", "duration": 393.0,
     "instrumental": True, "plainLyrics": "", "syncedLyrics": ""},
]


class NepNet:
    """Answers like lrclib.net: per search the list it would give. Remembers what was asked."""

    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def __call__(self, req, timeout=None):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(req.full_url).query))
        self.asked.append((q, req.get_header("User-agent")))
        key = "q" if "q" in q else "artist" if "artist_name" in q else "title"
        body = json.dumps(self.answers.get(key, [])).encode()
        resp = io.BytesIO(body)
        resp.__enter__ = lambda *a: resp  # noqa: E731
        resp.__exit__ = lambda *a: False  # noqa: E731
        return resp


class NaamTest(unittest.TestCase):
    def test_bestandsnamen(self):
        for name, want in [
            ("Wham! - 08 - Careless Whisper [CD][FLAC][820 kbps].flac", ("Wham!", "Careless Whisper")),
            ("01. Dolly Parton - Jolene (Official Audio).mp3", ("Dolly Parton", "Jolene")),
            ("03 Hotel California.mp3", ("", "Hotel California")),
            ("03 - Hotel California (2013 Remaster).mp3", ("", "Hotel California")),
            ("2 Unlimited - No Limit.mp3", ("2 Unlimited", "No Limit")),        # een band met een getal
            ("Nena - 99 Luftballons.mp3", ("Nena", "99 Luftballons")),          # een titel met een getal
            ("jolene.mp3", ("", "jolene")),
        ]:
            self.assertEqual(lyrics.from_name(name), want, name)

    def test_tekst_uit_lrc_zonder_tijden(self):
        self.assertEqual(lyrics.plain(CW[1]), "I feel so unsure\nAs I take your hand")


class ZoekTest(unittest.TestCase):
    def test_versie_met_de_juiste_lengte(self):
        net = NepNet({"artist": CW})
        r = lyrics.find("Wham!", "Careless Whisper", 394.0, opener=net)   # een cd-versie: 6:34
        self.assertTrue(r["found"])
        self.assertEqual(r["match"]["album"], "Make It Big")                # 6:32, niet de single van 5:01
        self.assertIsNone(r["length_differs"])
        self.assertIn("As I take your hand", r["lyrics"])
        q, agent = net.asked[0]
        self.assertEqual(q, {"track_name": "Careless Whisper", "artist_name": "Wham!"})  # alleen artiest en titel
        self.assertEqual(agent, lyrics.USER_AGENT)

    def test_alle_versies_beste_eerst_dubbels_eens(self):
        refrein = {"artistName": "Wham!", "trackName": "Careless Whisper", "albumName": "Deadpool", "duration": 392.0,
                   "instrumental": False, "plainLyrics": "Time can never mend\nThe careless whispers", "syncedLyrics": ""}
        r = lyrics.find("Wham!", "Careless Whisper", 394.0, opener=NepNet({"artist": [CW[0], refrein, CW[1], dict(refrein)]}))
        # 17 dec: dezelfde song, door verschillende mensen anders ingetypt (het refrein eerst)
        # van de versies van 6:32 beginnen er 2 met het refrein en 1 met "I feel so unsure": de meerderheid eerst.
        # CW[0] en CW[1] zijn dezelfde tekst (1x), het refrein staat er 2x in (1x)
        self.assertEqual([v["album"] for v in r["versions"]], ["Deadpool", "Make It Big"])
        self.assertEqual(r["versions"][0]["lyrics"], r["lyrics"])
        self.assertTrue(r["lyrics"].startswith("Time can never mend"))
        self.assertIsNone(r["versions"][1]["length_differs"])

    def test_de_meerderheid_beslist_het_begin(self):
        # 17 dec: ik zette refrein-eerst achteraan; feedback: "mijn versie start ook met Time can never mend". Op LRCLIB
        # begonnen 11 van de 16 zo; de versie met "I feel so unsure" liet het begin weg. Geen gok meer: wat de meeste
        # mensen als eerste regel typten, dan de volledigste tekst.
        def v(album, text, synced=""):
            return {"artistName": "Wham!", "trackName": "Careless Whisper", "albumName": album, "duration": 392.0,
                    "instrumental": False, "plainLyrics": text, "syncedLyrics": synced}
        vol = "Time can never mend\nThe careless whispers\nI feel so unsure\nAs I take your hand\nTime can never mend"
        kort = "Time can never mend\nThe careless whispers\nI feel so unsure"
        zonder_begin = "I feel so unsure\nAs I take your hand\nTime can never mend"
        r = lyrics.find("Wham!", "Careless Whisper", 394.0, opener=NepNet({"artist": [
            v("Make It Big", zonder_begin, "[01:52.75] I feel so unsure"), v("Billboard", kort), v("Deadpool", vol)]}))
        self.assertTrue(r["lyrics"].startswith("Time can never mend"))  # 2 van de 3 beginnen zo
        self.assertEqual(r["match"]["album"], "Deadpool")                 # daarvan de volledigste
        self.assertEqual([x["album"] for x in r["versions"]], ["Deadpool", "Billboard", "Make It Big"])  # alles kiesbaar

    def test_andere_lengte_wordt_gemeld(self):
        r = lyrics.find("Wham!", "Careless Whisper", 240.0, opener=NepNet({"artist": CW[:1]}))
        self.assertEqual(r["length_differs"], 61)

    def test_terugval_en_niets_gevonden(self):
        net = NepNet({"q": [], "title": CW[:1]})
        r = lyrics.find("Wahm", "Careless Whisper", 301.0, opener=net)      # tikfout in de artiest
        self.assertTrue(r["found"])
        self.assertEqual([("q" in q, "artist_name" in q) for q, _ in net.asked], [(False, True), (True, False), (False, False)])
        leeg = lyrics.find("", "Bestaat niet", None, opener=NepNet({}))
        self.assertFalse(leeg["found"])
        self.assertEqual(lyrics.find("x", "", None, opener=NepNet({}))["found"], False)

    def test_instrumentaal_telt_niet(self):
        r = lyrics.find("Karaoke Band", "Careless Whisper", 393.0, opener=NepNet({"artist": CW[2:]}))
        self.assertFalse(r["found"])


class RouteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests import TestClient
        from app import server
        cls.server = server
        cls.c = TestClient(server.app)

    def test_tags_eerst_dan_naam_dan_getypt(self):
        meta = {"id": "x", "title": "Careless Whisper", "source_name": "Wham! - 08 - Careless Whisper [CD].flac",
                "duration": 394.0}
        with mock.patch.object(self.server.library, "get", return_value=meta), \
                mock.patch.object(self.server.library, "audio_path", return_value="x.flac"), \
                mock.patch.object(lyrics, "from_tags", return_value=("", "")), \
                mock.patch.object(lyrics, "find", return_value={"found": True, "lyrics": "la"}) as zoek:
            r = self.c.post("/api/lyrics/find", json={"entry_id": "x"}).json()
            self.assertEqual((r["artist"], r["title"]), ("Wham!", "Careless Whisper"))  # uit de bestandsnaam
            self.assertEqual(zoek.call_args[0], ("Wham!", "Careless Whisper", 394.0))
            with mock.patch.object(lyrics, "from_tags", return_value=("George Michael", "Careless Whisper")):
                r = self.c.post("/api/lyrics/find", json={"entry_id": "x"}).json()
            self.assertEqual(r["artist"], "George Michael")                                 # tags winnen
            r = self.c.post("/api/lyrics/find", json={"entry_id": "x", "artist": "Wham", "title": "Last Christmas"}).json()
            self.assertEqual((r["artist"], r["title"]), ("Wham", "Last Christmas"))         # getypt wint

    def test_geen_internet_en_weg(self):
        with mock.patch.object(self.server.library, "get", side_effect=KeyError("x")):
            self.assertEqual(self.c.post("/api/lyrics/find", json={"entry_id": "x"}).status_code, 404)
        meta = {"id": "x", "title": "Song", "duration": 100.0}
        with mock.patch.object(self.server.library, "get", return_value=meta), \
                mock.patch.object(self.server.library, "audio_path", return_value="x.flac"), \
                mock.patch.object(lyrics, "from_tags", return_value=("", "")), \
                mock.patch.object(lyrics, "find", side_effect=OSError("offline")):
            r = self.c.post("/api/lyrics/find", json={"entry_id": "x"})
        self.assertEqual(r.status_code, 502)
        self.assertIn("lrclib.net", r.json()["detail"])


if __name__ == "__main__":
    unittest.main()
