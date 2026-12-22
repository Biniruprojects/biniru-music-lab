"""LRC-module L3: de lyric video aan de kant van de server. Het project per nummer, de open tabbladen, de kaart (een
render en de rij wachten op elkaar), de video in stukken en ffmpeg die het geluid eronder zet.

  venv_rocm python -m unittest tests.test_lyric_video   (vanuit de studiomap)

Het tekenen en coderen zelf gebeurt in de pagina (web/lyric-video.js); dat toetst tests/e2e_video.py in Edge.
"""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse

from app import lyric_video as lv
from app.engine import Request
from app.jobs import JobRunner
from app.library import Library, _ffmpeg
from tests.test_jobs import NepMotor, flac


def h264(path, seconds=2.0, fps=30, size="320x180"):
    """Ruwe H.264 (Annex-B), zoals de pagina hem stuurt."""
    subprocess.run([_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc=duration={seconds}:size={size}:rate={fps}", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-bsf:v", "h264_mp4toannexb", "-f", "h264", path], check=True, capture_output=True)
    return path


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,codec_type,width,height:"
                          "format=duration", "-of", "json", path], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


class ProjectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_lv_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_standaard_zonder_bestand(self):
        p = lv.load_project(self.tmp)
        self.assertEqual((p["look"], p["format"], p["resolution"], p["made_with"]), ("plain", "16:9", "1080p", True))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, lv.PROJECT_FILE)))  # pas geschreven bij een wijziging

    def test_alleen_geldige_waarden(self):
        p = lv.clean_project({"look": "../x", "font": "Anton!", "format": "4:3", "resolution": "8k", "made_with": "ja",
                              "position": -5, "script": "alert(1)"})
        self.assertEqual((p["look"], p["font"], p["format"], p["resolution"], p["made_with"], p["position"]),
                         ("plain", "", "16:9", "1080p", True, 0.0))
        self.assertNotIn("script", p)
        p = lv.clean_project({"look": "kinetic-type", "font": "anton", "format": "9:16", "resolution": "4k",
                              "made_with": False, "position": 12.345})
        self.assertEqual((p["look"], p["font"], p["format"], p["resolution"], p["made_with"], p["position"]),
                         ("kinetic-type", "anton", "9:16", "4k", False, 12.35))

    def test_bewaren_en_terug(self):
        lv.save_project(self.tmp, {"format": "1:1", "made_with": False})
        p = lv.load_project(self.tmp)
        self.assertEqual((p["format"], p["made_with"], p["v"]), ("1:1", False, lv.VERSION))

    def test_tabbladen_zonder_verdwenen_nummers(self):
        lv.save_tabs(self.tmp, ["a", "b", "a", "c"], "b")
        t = lv.load_tabs(self.tmp, lambda x: x != "c")
        self.assertEqual(t, {"open": ["a", "b"], "active": "b"})
        t = lv.load_tabs(self.tmp, lambda x: x == "a")
        self.assertEqual(t, {"open": ["a"], "active": ""})
        self.assertEqual(lv.load_tabs(os.path.join(self.tmp, "nergens"), lambda x: True), {"open": [], "active": ""})

    def test_videonamen(self):
        self.assertEqual(lv.video_name("plain", "9:16", "4k"), "video-plain-9x16-4k.mp4")
        for bad in (("..", "16:9", "1080p"), ("plain", "4:3", "1080p"), ("plain", "16:9", "720p")):
            with self.assertRaises(ValueError):
                lv.video_name(*bad)
        for name in ("video-plain-16x9-1080p.mp4", "video-plain-1x1-4k.mp4", "audio.flac", "video-x-16x9-1080p.mp4.tmp"):
            open(os.path.join(self.tmp, name), "wb").close()
        vids = lv.videos(self.tmp)
        self.assertEqual(sorted(v["file"] for v in vids), ["video-plain-16x9-1080p.mp4", "video-plain-1x1-4k.mp4"])
        self.assertEqual({v["format"] for v in vids}, {"16:9", "1:1"})

    def test_geen_regeleinde_achter_een_naam(self):
        # SEC L3: "$" liet "naam\n" door. "plain\n" werd als look bewaard en ffmpeg kreeg een naam met "\n" (500)
        from app import cover, library, sounds, storage
        self.assertEqual(lv.clean_project({"look": "neon-grid\n"})["look"], "plain")
        self.assertEqual(lv.clean_project({"look": "neon-grid"})["look"], "neon-grid")
        with self.assertRaises(ValueError):
            lv.video_name("plain\n", "16:9", "1080p")
        for rx, good in ((lv.VIDEO_RE, "video-plain-16x9-1080p.mp4"), (library._ID_RE, "20261222-101010-00"),
                         (storage._SAFE, "20261222-101010-00"), (sounds.REPO_RE, "someone/a-lora")):
            self.assertTrue(rx.match(good), good)
            self.assertIsNone(rx.match(good + "\n"), good)
        with self.assertRaises(KeyError):
            cover.score_path(self.tmp, "0123456789abcdef\n", False)
        with self.assertRaises(KeyError):
            Library(os.path.join(self.tmp, "lib")).source("0123456789abcdef\n")

    def test_vrije_schijfruimte(self):
        # SEC L7: een 4K-render is GB's aan stukken plus de MP4; eerst kijken of dat past
        class Vrij:
            def __init__(self, mb):
                self.free = mb * 1024 ** 2

        lv.check_space(self.tmp, 3000, usage=lambda _p: Vrij(6000))  # 2 x 3000 past precies
        with self.assertRaises(ValueError) as cm:
            lv.check_space(self.tmp, 3000, usage=lambda _p: Vrij(5999))
        self.assertEqual(str(cm.exception), "Not enough free disk space for this video: it needs about 5.9 GB, "
                                            "5.9 GB is free.")
        with self.assertRaises(ValueError) as cm:  # een klein filmpje: toch minstens 500 MB
            lv.check_space(self.tmp, 10, usage=lambda _p: Vrij(300))
        self.assertIn("about 0.5 GB, 0.3 GB is free", str(cm.exception))
        with self.assertRaises(ValueError) as cm:  # zonder schatting: 1 GB
            lv.check_space(self.tmp, None, usage=lambda _p: Vrij(1000))
        self.assertIn("about 1 GB", str(cm.exception))
        with self.assertRaises(ValueError) as cm:
            lv.check_space(self.tmp, 20000, usage=lambda _p: Vrij(12 * 1024))
        self.assertIn("about 39 GB, 12 GB is free", str(cm.exception))
        lv.check_space(self.tmp)  # de echte schijf van de toetsen heeft meer dan 1 GB vrij

    def test_te_groot_voor_een_bestand_vooraf_geweigerd(self):
        # 1.1.1 (review van buiten): MAX_VIDEO werd pas bij de binnenkomende stukken getoetst, dus een lange 4K-video
        # liep minutenlang en faalde dan. Nu vooraf, met 15 % marge voor de encoder (13,4 gemeten voor 12 Mb/s).
        mb = lambda mbps, minutes: int(mbps / 8 * minutes * 60)  # noqa: E731 (zoals de pagina: bits/8 x duur / 1e6)
        lv.check_size(None)
        lv.check_size(mb(12, 60))  # het langste nummer (60 min) in 1080p met Particle Words: past, dus 1080p helpt altijd
        lv.check_size(mb(8, 60))
        lv.check_size(mb(40, 15))  # het langste dat een model maakt (±15 min) in 4K: past
        for mbps, minutes in ((40, 21), (26, 33)):  # de getallen uit de review
            with self.assertRaises(ValueError) as cm:
                lv.check_size(mb(mbps, minutes))
            self.assertIn("too large for one file. Choose 1080p", str(cm.exception))


class NepRij:
    def __init__(self):
        self._lock = threading.RLock()
        self.jobs = {}


class NepTaak:
    def __init__(self, state, title="Song A"):
        self.state, self.title = state, title


class KaartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_lv_hold_")
        self.now = [1000.0]
        self.rij = NepRij()
        self.hold = lv.CardHold(self.rij, self.tmp, ttl=20, clock=lambda: self.now[0])

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_wacht_op_een_lopende_taak(self):
        self.rij.jobs["j"] = NepTaak("running", "Paper Boats")
        self.assertEqual(self.hold.ask("s1", "Mijn lied"), {"granted": False, "wait": "job", "title": "Paper Boats"})
        self.rij.jobs["j"].state = "done"
        r = self.hold.ask("s1", "Mijn lied")
        self.assertTrue(r["granted"])
        self.assertEqual(self.hold.busy()["entry"], "s1")

    def test_een_render_tegelijk(self):
        a = self.hold.ask("s1", "Een")
        b = self.hold.ask("s2", "Twee")
        self.assertEqual((b["granted"], b["wait"], b["title"]), (False, "video", "Een"))
        self.hold.cancel(a["render"])
        self.assertTrue(self.hold.ask("s2", "Twee")["granted"])

    def test_stukken_in_volgorde_en_klaar(self):
        r = self.hold.ask("s1", "Een")["render"]
        self.assertEqual(self.hold.add_part(r, 0, b"abc"), 3)
        with self.assertRaises(ValueError):
            self.hold.add_part(r, 2, b"x")  # stuk 1 ontbreekt
        self.assertEqual(self.hold.add_part(r, 1, b"de"), 5)
        entry, path = self.hold.finish(r)
        self.assertEqual(entry, "s1")
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"abcde")
        self.assertIsNone(self.hold.busy())  # de kaart is vrij zodra het laatste beeld er is
        with self.assertRaises(KeyError):
            self.hold.add_part(r, 2, b"x")

    def test_pagina_dicht_dan_kaart_vrij(self):
        r = self.hold.ask("s1", "Een")["render"]
        self.hold.add_part(r, 0, b"abc")
        self.now[0] += 15
        self.hold.beat(r)  # nog in leven
        self.now[0] += 15
        self.assertIsNotNone(self.hold.busy())
        self.now[0] += 6  # 21 s zonder bericht
        self.assertIsNone(self.hold.busy())
        with self.assertRaises(KeyError):
            self.hold.beat(r)
        self.assertFalse(os.listdir(os.path.join(self.tmp, lv.PARTS_DIR)))  # het halve bestand is weg

    def test_leeg_afgemaakt(self):
        r = self.hold.ask("s1", "Een")["render"]
        with self.assertRaises(ValueError):
            self.hold.finish(r)

    def test_te_groot_stuk(self):
        r = self.hold.ask("s1", "Een")["render"]
        with self.assertRaises(ValueError):
            self.hold.add_part(r, 0, b"x" * (lv.MAX_PART + 1))

    def test_wachtende_render_houdt_de_volgende_beurt(self):
        # CODE 3.4: zolang de pagina blijft vragen (elke 2 s), heeft de render de volgende beurt; daarna vervalt ze
        self.assertIsNone(self.hold.reserved())
        self.rij.jobs["j"] = NepTaak("running", "Paper Boats")
        self.assertFalse(self.hold.ask("s1", "Mijn lied")["granted"])
        self.assertEqual(self.hold.reserved()["title"], "Mijn lied")
        self.now[0] += 4
        self.assertFalse(self.hold.ask("s1", "Mijn lied")["granted"])  # opnieuw gevraagd: weer vers
        self.now[0] += 5
        self.assertIsNotNone(self.hold.reserved())
        self.now[0] += 2  # 7 s niet gevraagd: vervallen
        self.assertIsNone(self.hold.reserved())
        self.assertFalse(self.hold.ask("s1", "Mijn lied")["granted"])
        self.rij.jobs["j"].state = "done"
        self.assertTrue(self.hold.ask("s1", "Mijn lied")["granted"])
        self.assertIsNone(self.hold.reserved())  # gekregen: niets meer gereserveerd


class RijWachtTest(unittest.TestCase):
    """De echte rij met een nep-motor: een taak start niet zolang een video de kaart heeft."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_lv_rij_")
        self.lib = Library(os.path.join(self.tmp, "library"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_taak_wacht_op_de_video(self):
        r = JobRunner(NepMotor(), self.lib)
        r.startup_done = True
        hold = lv.CardHold(r, self.lib.root)
        r.card_hold = hold
        render = hold.ask("s1", "Mijn lied")["render"]
        job = r.submit(Request(), {"mode": "create"})
        time.sleep(0.8)
        self.assertEqual(job.state, "queued")
        self.assertIn("lyric video of “Mijn lied”", job.stage)
        hold.cancel(render)
        eind = time.time() + 10
        while job.state in ("queued", "running") and time.time() < eind:
            time.sleep(0.05)
        self.assertEqual(job.state, "done")
        # en omgekeerd: terwijl de taak loopt, wacht de video
        r2 = JobRunner(NepMotor(), self.lib)
        r2.card_hold = lv.CardHold(r2, self.lib.root)
        j2 = r2.submit(Request(), {"mode": "create"})  # startup_done = False: blijft wachten, maar "queued"
        self.assertTrue(r2.card_hold.ask("s1", "x")["granted"])  # een wachtende taak houdt de video niet tegen
        r2.stop(j2.id)

    # CODE 3.4: een render die wacht, krijgt de VOLGENDE beurt (vroeger pas als de hele rij leeg was)
    def rij(self, clock=time.time):
        motor = TraagMotor()
        r = JobRunner(motor, self.lib)
        r.startup_done = True
        r.card_hold = lv.CardHold(r, self.lib.root, clock=clock)
        return r, motor

    def loopt(self, job, state="running", seconden=5.0):
        eind = time.time() + seconden
        while job.state != state and time.time() < eind:
            time.sleep(0.02)
        return job.state

    def test_render_tussen_twee_taken(self):
        r, motor = self.rij()
        j1 = r.submit(Request(), {"mode": "create", "title": "Een"})
        j2 = r.submit(Request(), {"mode": "create", "title": "Twee"})
        self.assertEqual(self.loopt(j1), "running")
        self.assertEqual(r.card_hold.ask("s1", "Mijn lied")["wait"], "job")
        motor.go.set()  # taak 1 is klaar; taak 2 start niet zolang de render blijft vragen
        self.assertEqual(self.loopt(j1, "done"), "done")
        time.sleep(0.8)
        self.assertEqual(j2.state, "queued")
        self.assertIn("lyric video of “Mijn lied”", j2.stage)
        got = r.card_hold.ask("s1", "Mijn lied")
        self.assertTrue(got["granted"])
        time.sleep(0.6)
        self.assertEqual(j2.state, "queued")  # de render heeft de kaart
        r.card_hold.cancel(got["render"])
        self.assertEqual(self.loopt(j2, "done"), "done")

    def test_verlaten_reservering_vervalt(self):
        now = [time.time()]
        r, motor = self.rij(clock=lambda: now[0])
        j1 = r.submit(Request(), {"mode": "create"})
        j2 = r.submit(Request(), {"mode": "create"})
        self.assertEqual(self.loopt(j1), "running")
        self.assertFalse(r.card_hold.ask("s1", "Mijn lied")["granted"])
        motor.go.set()
        self.assertEqual(self.loopt(j1, "done"), "done")
        time.sleep(0.6)
        self.assertEqual(j2.state, "queued")
        now[0] += lv.RESERVE_SECONDS + 1  # de pagina vraagt niet meer (tabblad dicht): de rij gaat verder
        self.assertEqual(self.loopt(j2, "done"), "done")
        self.assertIsNone(r.card_hold.reserved())

    def test_lopende_taak_nooit_onderbroken(self):
        r, motor = self.rij()
        j1 = r.submit(Request(), {"mode": "create"})
        self.assertEqual(self.loopt(j1), "running")
        for _ in range(3):
            self.assertEqual(r.card_hold.ask("s1", "Mijn lied")["wait"], "job")
            time.sleep(0.2)
        self.assertEqual(j1.state, "running")
        self.assertFalse(j1.stop.is_set())
        motor.go.set()
        self.assertEqual(self.loopt(j1, "done"), "done")
        self.assertEqual(len(j1.entries), 2)  # gewoon afgemaakt
        self.assertTrue(r.card_hold.ask("s1", "Mijn lied")["granted"])


class TraagMotor(NepMotor):
    """Een taak die loopt tot go gezet wordt."""

    def __init__(self):
        super().__init__()
        self.go = threading.Event()

    def generate(self, req, out_dir, progress=None):
        self.go.wait(10)
        return super().generate(req, out_dir, progress)


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg niet gevonden")
class MuxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_lv_mux_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_geluid_onder_de_video(self):
        v = h264(os.path.join(self.tmp, "v.h264"), seconds=3.0)
        a = flac(os.path.join(self.tmp, "a.flac"), 2.5)
        out = os.path.join(self.tmp, "video-plain-16x9-1080p.mp4")
        lv.mux(_ffmpeg(), v, a, out, 30, 2.5)
        p = probe(out)
        kinds = {s["codec_type"]: s["codec_name"] for s in p["streams"]}
        self.assertEqual(kinds, {"video": "h264", "audio": "aac"})
        self.assertAlmostEqual(float(p["format"]["duration"]), 2.5, delta=0.1)
        self.assertEqual([n for n in os.listdir(self.tmp) if ".tmp" in n], [])

    def test_oude_video_open_dan_ernaast(self):
        # CODE 2.2: de oude MP4 staat open (speler, download, virusscanner): de nieuwe wordt nooit weggegooid
        from unittest import mock
        v = h264(os.path.join(self.tmp, "v.h264"), seconds=1.0)
        a = flac(os.path.join(self.tmp, "a.flac"), 1.0)
        out = os.path.join(self.tmp, "video-plain-16x9-1080p.mp4")
        with open(out, "wb") as f:
            f.write(b"oud")
        with mock.patch.object(lv.fileutil, "replace", side_effect=PermissionError(13, "Access is denied")):
            self.assertEqual(lv.mux(_ffmpeg(), v, a, out, 30, 1.0), lv.numbered(out, 2))
            self.assertEqual(lv.mux(_ffmpeg(), v, a, out, 30, 1.0), lv.numbered(out, 3))  # -2 blijft staan
            for n in range(4, lv.MAX_COPY + 1):
                open(lv.numbered(out, n), "wb").close()
            with self.assertRaises(RuntimeError):  # 8 kopieën: dan pas een fout
                lv.mux(_ffmpeg(), v, a, out, 30, 1.0)
        with open(out, "rb") as f:
            self.assertEqual(f.read(), b"oud")
        self.assertEqual([n for n in os.listdir(self.tmp) if ".tmp" in n], [])
        vids = {x["file"]: x for x in lv.videos(self.tmp)}
        self.assertEqual(len(vids), 9)  # de genummerde staan in de lijst, met hun look, formaat en grootte
        self.assertEqual((vids["video-plain-16x9-1080p-2.mp4"]["look"], vids["video-plain-16x9-1080p-2.mp4"]["format"]),
                         ("plain", "16:9"))
        self.assertIsNone(lv.VIDEO_RE.match("video-plain-16x9-1080p-1.mp4"))
        self.assertIsNone(lv.VIDEO_RE.match("video-plain-16x9-1080p-10.mp4"))

    def test_kapotte_video_laat_niets_achter(self):
        bad = os.path.join(self.tmp, "v.h264")
        with open(bad, "wb") as f:
            f.write(b"geen video")
        a = flac(os.path.join(self.tmp, "a.flac"), 1.0)
        out = os.path.join(self.tmp, "video-plain-16x9-1080p.mp4")
        with self.assertRaises(RuntimeError):
            lv.mux(_ffmpeg(), bad, a, out, 30, 1.0)
        self.assertEqual(sorted(os.listdir(self.tmp)), ["a.flac", "v.h264"])


class RoutesTest(unittest.TestCase):
    """De server met zijn eigen tijdelijke bibliotheek (tests/__init__.py)."""

    @classmethod
    def setUpClass(cls):
        from tests import TestClient
        from app import server
        cls.server = server
        cls.c = TestClient(server.app)
        cls.tmp = tempfile.mkdtemp(prefix="ace_lv_routes_")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def add(self, timed=True, seconds=2.0):
        path = flac(os.path.join(self.tmp, f"{time.time_ns()}.flac"), seconds)
        m = self.server.library.add(path, {"mode": "import", "title": "Söng / één", "lyrics": "Paper boats"})
        if timed:
            doc = {"version": 1, "duration": seconds, "lines": [{"text": "Paper boats", "section": "verse", "found": 1.0,
                                                                  "words": [{"w": "Paper", "start": 0.2, "end": 0.6},
                                                                            {"w": "boats", "start": 0.6, "end": 1.1}]}]}
            self.server.library.save_words(m["id"], doc)
        return m

    def tearDown(self):
        r = self.server.card_hold.busy()
        if r:
            self.server.card_hold.cancel(r["id"])

    def test_project_bewaart_zichzelf(self):
        m = self.add()
        r = self.c.get(f"/api/library/{m['id']}/lyricvideo").json()
        self.assertEqual((r["project"]["format"], r["timed"], r["videos"]), ("16:9", True, []))
        r = self.c.put(f"/api/library/{m['id']}/lyricvideo", json={"format": "9:16", "position": 61.5})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.put(f"/api/library/{m['id']}/lyricvideo", json={"made_with": False})
        p = self.c.get(f"/api/library/{m['id']}/lyricvideo").json()["project"]
        self.assertEqual((p["format"], p["position"], p["made_with"]), ("9:16", 61.5, False))
        self.assertEqual(self.c.get("/api/library/20990101-000000-00/lyricvideo").status_code, 404)

    def test_tabbladen(self):
        a, b = self.add(), self.add()
        r = self.c.put("/api/lyricvideo/tabs", json={"open": [a["id"], "20990101-000000-00", b["id"]], "active": b["id"]})
        self.assertEqual(r.json(), {"open": [a["id"], b["id"]], "active": b["id"]})
        self.server.library.delete(b["id"])
        self.assertEqual(self.c.get("/api/lyricvideo/tabs").json(), {"open": [a["id"]], "active": ""})

    def test_niet_getimed_geen_video(self):
        m = self.add(timed=False)
        r = self.c.post("/api/video/ask", json={"entry_id": m["id"]})
        self.assertEqual(r.status_code, 400)
        self.assertIn("not timed", r.json()["detail"])

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg niet gevonden")
    def test_render_van_begin_tot_eind(self):
        m = self.add(seconds=2.0)
        r = self.c.post("/api/video/ask", json={"entry_id": m["id"]}).json()
        self.assertTrue(r["granted"], r)
        rid = r["render"]
        other = self.add()
        w = self.c.post("/api/video/ask", json={"entry_id": other["id"]}).json()
        self.assertEqual((w["granted"], w["wait"]), (False, "video"))
        self.assertEqual(self.c.get("/api/video/state").json()["render"]["entry"], m["id"])
        with open(h264(os.path.join(self.tmp, "v.h264"), seconds=2.0), "rb") as f:
            data = f.read()
        half = len(data) // 2
        self.assertEqual(self.c.post(f"/api/video/{rid}/part?n=0", content=data[:half]).status_code, 200)
        self.assertEqual(self.c.post(f"/api/video/{rid}/part?n=0", content=data[half:]).status_code, 400)  # dubbel
        self.assertEqual(self.c.post(f"/api/video/{rid}/part?n=1", content=data[half:]).json()["received"], len(data))
        self.assertEqual(self.c.post(f"/api/video/{rid}/beat").status_code, 200)
        r = self.c.post(f"/api/video/{rid}/finish", json={"look": "plain", "format": "16:9", "resolution": "1080p",
                                                          "fps": 30, "frames": 60})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["video"]["file"], "video-plain-16x9-1080p.mp4")
        self.assertIsNone(self.c.get("/api/video/state").json()["render"])
        self.assertEqual(self.server.library.get(m["id"])["videos"][0]["format"], "16:9")
        got = self.c.get(f"/api/library/{m['id']}/video/video-plain-16x9-1080p.mp4")
        self.assertEqual((got.status_code, got.headers["content-type"]), (200, "video/mp4"))
        part = self.c.get(f"/api/library/{m['id']}/video/video-plain-16x9-1080p.mp4", headers={"Range": "bytes=0-99"})
        self.assertEqual((part.status_code, len(part.content)), (206, 100))  # verspringen in de speler
        dl = self.c.get(f"/api/library/{m['id']}/video/video-plain-16x9-1080p.mp4?dl=1")
        self.assertIn("(lyric video, 16x9 1080p).mp4", urllib.parse.unquote(dl.headers["content-disposition"]))
        out = os.path.join(self.server.library.path(m["id"]), "video-plain-16x9-1080p.mp4")
        self.assertAlmostEqual(float(probe(out)["format"]["duration"]), 2.0, delta=0.1)
        self.assertEqual(self.c.get(f"/api/library/{m['id']}/video/..%2Fmeta.json").status_code, 404)
        r = self.c.delete(f"/api/library/{m['id']}/video/video-plain-16x9-1080p.mp4")
        self.assertEqual(r.json()["videos"], [])
        self.assertEqual(self.server.library.get(m["id"])["videos"], [])

    @unittest.skipUnless(HAS_FFMPEG and os.name == "nt", "ffmpeg en Windows nodig")
    def test_opnieuw_renderen_terwijl_de_oude_open_staat(self):
        # CODE 2.2, echt: Windows weigert een bestand te vervangen dat open staat. De nieuwe komt ernaast (-2), met
        # een "note" voor de pagina, en is te bekijken, te downloaden en te wissen zoals de andere
        m = self.add(seconds=1.0)
        with open(h264(os.path.join(self.tmp, "v1.h264"), seconds=1.0), "rb") as f:
            data = f.read()
        body = {"look": "plain", "format": "16:9", "resolution": "1080p", "fps": 30, "frames": 30}

        def render():
            rid = self.c.post("/api/video/ask", json={"entry_id": m["id"]}).json()["render"]
            self.c.post(f"/api/video/{rid}/part?n=0", content=data)
            return self.c.post(f"/api/video/{rid}/finish", json=body)
        first = render().json()
        self.assertNotIn("note", first)
        out = os.path.join(self.server.library.path(m["id"]), "video-plain-16x9-1080p.mp4")
        with open(out, "rb"):  # de speler in een tweede venster
            r = render()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["video"]["file"], "video-plain-16x9-1080p-2.mp4")
        self.assertEqual(r.json()["note"], "The old video was open somewhere, so this one is saved next to it.")
        self.assertEqual(sorted(v["file"] for v in r.json()["videos"]),
                         ["video-plain-16x9-1080p-2.mp4", "video-plain-16x9-1080p.mp4"])
        base = f"/api/library/{m['id']}/video/video-plain-16x9-1080p-2.mp4"
        self.assertEqual(self.c.get(base).status_code, 200)
        dl = self.c.get(base + "?dl=1")
        self.assertIn("(lyric video, 16x9 1080p, 2).mp4", urllib.parse.unquote(dl.headers["content-disposition"]))
        self.assertEqual([v["file"] for v in self.c.delete(base).json()["videos"]], ["video-plain-16x9-1080p.mp4"])

    def test_geen_ruimte_op_de_schijf(self):
        # SEC L7: de pagina stuurt haar schatting (mb); te weinig vrij = 400 met uitleg, de kaart blijft vrij
        from unittest import mock
        m = self.add()

        class Vrij:
            free = 700 * 1024 ** 2
        with mock.patch.object(lv.shutil, "disk_usage", lambda _p: Vrij()):
            r = self.c.post("/api/video/ask", json={"entry_id": m["id"], "mb": 400})
            self.assertEqual(r.status_code, 400)
            self.assertIn("Not enough free disk space for this video: it needs about 0.8 GB", r.json()["detail"])
            self.assertIsNone(self.server.card_hold.busy())
            r = self.c.post("/api/video/ask", json={"entry_id": m["id"], "mb": 300})  # 600 MB: past
            self.assertTrue(r.json()["granted"], r.text)
        self.assertEqual(self.c.post("/api/video/ask", json={"entry_id": m["id"], "mb": -1}).status_code, 422)

    def test_te_groot_stuk_niet_eerst_inlezen(self):
        # SEC L7: de grootte uit de header, vóór het lichaam in het geheugen komt
        from unittest import mock
        m = self.add()
        rid = self.c.post("/api/video/ask", json={"entry_id": m["id"]}).json()["render"]
        with mock.patch.object(lv, "MAX_PART", 10):
            r = self.c.post(f"/api/video/{rid}/part?n=0", content=b"x" * 11)
            self.assertEqual(r.status_code, 413)
            self.assertEqual(self.c.post(f"/api/video/{rid}/part?n=0", content=b"x" * 10).status_code, 200)

    def test_nummer_gewist_tijdens_de_render(self):
        # CODE 2.4: beat en part zeggen het meteen (404), niet pas /finish na minuten coderen; de kaart is vrij
        m = self.add()
        rid = self.c.post("/api/video/ask", json={"entry_id": m["id"]}).json()["render"]
        self.assertEqual(self.c.post(f"/api/video/{rid}/part?n=0", content=b"abc").status_code, 200)
        self.server.library.delete(m["id"])
        r = self.c.post(f"/api/video/{rid}/beat")
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "That song is not there any more."))
        self.assertIsNone(self.server.card_hold.busy())
        m = self.add()
        rid = self.c.post("/api/video/ask", json={"entry_id": m["id"]}).json()["render"]
        self.server.library.delete(m["id"])
        r = self.c.post(f"/api/video/{rid}/part?n=0", content=b"abc")
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "That song is not there any more."))
        self.assertIsNone(self.server.card_hold.busy())

    def test_cross_origin_resource_policy(self):
        # SEC L8: een andere site mag de video's en liedjes niet insluiten om te zien welke er zijn
        for url in ("/", "/api/lyricvideo/looks", "/api/video/state"):
            self.assertEqual(self.c.get(url).headers.get("cross-origin-resource-policy"), "same-origin", url)

    def test_verloren_render(self):
        self.assertEqual(self.c.post("/api/video/onbekend/beat").status_code, 404)
        self.assertEqual(self.c.post("/api/video/onbekend/part?n=0", content=b"x").status_code, 404)
        r = self.c.post("/api/video/onbekend/finish", json={"look": "plain", "format": "16:9", "resolution": "1080p",
                                                            "fps": 30, "frames": 1})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.c.post("/api/video/onbekend/cancel").status_code, 200)


if __name__ == "__main__":
    unittest.main()
