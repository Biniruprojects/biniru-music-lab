"""M11 (18 dec): de studio zelf. Quit, Restart, de log, "bijgewerkt", en de nieuwe namen van de omgevingsvariabelen.
Zonder echte Quit (dat zou de toets zelf stoppen) en zonder het icoon bij de klok (dat is met de hand getest).

  venv_rocm python -m unittest tests.test_studio   (vanuit de studiomap)
"""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from tests import TestClient

from app import NAME, VERSION, launcher, server, settings
from app.engine import Request
from app.jobs import Job, JobRunner
from app.library import Library


class NamenTest(unittest.TestCase):
    def test_nieuwe_naam_wint_oude_werkt_nog(self):
        with mock.patch.dict(os.environ, {"MUSICLAB_PORT": "", "ACE_STUDIO_PORT": "7999"}):
            self.assertEqual(settings.env("PORT"), "7999")       # de oude naam werkt nog
            self.assertEqual(settings.load()["port"], 7999)
        with mock.patch.dict(os.environ, {"MUSICLAB_PORT": "7888", "ACE_STUDIO_PORT": "7999"}):
            self.assertEqual(settings.load()["port"], 7888)      # de nieuwe wint
        with mock.patch.dict(os.environ, {"MUSICLAB_PORT": "", "ACE_STUDIO_PORT": ""}):
            self.assertEqual(settings.env("PORT", "x"), "x")

    def test_overridden_kent_beide_namen(self):
        with mock.patch.dict(os.environ, {"MUSICLAB_YUE_HOME": "", "ACE_STUDIO_YUE_HOME": r"E:\oud"}):
            self.assertIn("yue_home", settings.overridden())


class StudioRouteTest(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(server.app)
        self.tmp = tempfile.mkdtemp(prefix="ace_studio_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_naam_versie_boot(self):
        s = self.c.get("/api/studio").json()
        self.assertEqual((s["name"], s["version"]), (NAME, VERSION))
        self.assertEqual(len(s["boot"]), 8)
        self.assertFalse(s["updated"])  # niets veranderd sinds de import

    def test_bijgewerkt_als_de_code_nieuwer_is(self):
        with mock.patch.object(server, "CODE_STAMP", 0.0):
            self.assertTrue(self.c.get("/api/studio").json()["updated"])

    def test_herstart_zonder_launcher_kan_niet(self):
        with mock.patch.object(server, "SUPERVISED", False), mock.patch.object(server, "_exit_soon") as weg:
            r = self.c.post("/api/studio/restart")
        self.assertEqual(r.status_code, 409)
        weg.assert_not_called()

    def test_herstart_en_stop_geven_de_juiste_code(self):
        with mock.patch.object(server, "SUPERVISED", True), mock.patch.object(server, "_exit_soon") as weg:
            self.assertEqual(self.c.post("/api/studio/restart").status_code, 200)
            self.assertEqual(self.c.post("/api/studio/quit").status_code, 200)
        self.assertEqual([c.args for c in weg.call_args_list], [(3,), (0,)])

    def test_log_zonder_launcher(self):
        with mock.patch.object(server, "LOG_FILE", ""):
            self.assertEqual(self.c.get("/api/studio/log").status_code, 404)
            self.assertFalse(self.c.get("/api/studio").json()["log"])

    def test_log_geeft_het_einde(self):
        log = os.path.join(self.tmp, "music-lab.log")
        with open(log, "w", encoding="utf-8", newline="\n") as f:
            f.write("begin\n" + "x" * 50 + "\n" + "Traceback: het einde\n")
        with mock.patch.object(server, "LOG_FILE", log):
            self.assertTrue(self.c.get("/api/studio").json()["log"])
            self.assertTrue(self.c.get("/api/studio/log").json()["text"].startswith("begin"))
            with mock.patch.object(server, "LOG_MAX", 40):
                t = self.c.get("/api/studio/log").json()["text"]
        self.assertTrue(t.startswith("… (the older lines are left out)"))
        self.assertTrue(t.endswith("Traceback: het einde\n"))
        self.assertNotIn("begin", t)


class GuardTest(unittest.TestCase):
    """Eindronde A1 (19 dec): alleen de eigen pagina mag de studio gebruiken."""

    def setUp(self):
        from fastapi.testclient import TestClient as Kaal
        self.kaal = Kaal(server.app, base_url="http://127.0.0.1:7870")  # zonder de header
        self.c = TestClient(server.app)

    def test_lezen_mag_zonder_header(self):
        r = self.kaal.get("/api/studio")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["x-frame-options"], "DENY")
        self.assertIn("frame-ancestors 'none'", r.headers["content-security-policy"])
        self.assertIn("script-src 'self'", r.headers["content-security-policy"])

    def test_wijzigen_zonder_header_wordt_geweigerd(self):
        with mock.patch.object(server, "_exit_soon") as weg:
            for pad in ("/api/studio/quit", "/api/storage/trash/empty", "/api/studio/log/folder"):
                r = self.kaal.post(pad)
                self.assertEqual(r.status_code, 403, pad)
                self.assertIn("own page", r.json()["detail"])
            self.assertEqual(self.kaal.delete("/api/library/20260101-000000-00").status_code, 403)
        weg.assert_not_called()

    def test_een_ander_adres_wordt_geweigerd(self):
        """DNS-rebinding: een site laat zijn eigen naam naar 127.0.0.1 wijzen; de browser stuurt dan die naam."""
        from fastapi.testclient import TestClient as Kaal
        vreemd = Kaal(server.app, base_url="http://evil.example:7870", headers={"X-Music-Lab": "1"})
        self.assertEqual(vreemd.get("/api/library").status_code, 403)
        self.assertEqual(vreemd.get("/api/settings").status_code, 403)
        self.assertEqual(self.kaal.get("/", headers={"Host": "testserver"}).status_code, 403)
        self.assertEqual(self.kaal.get("/api/status", headers={"Host": "localhost:7870"}).status_code, 200)

    def test_een_andere_site_laat_de_studio_niet_naar_buiten_gaan(self):
        """1.2.1 (audit 23 dec): een plaatje of link op een andere site (een gewone GET) liet de studio naar HuggingFace
        of GitHub gaan. /api/ antwoordt nu alleen de eigen pagina (same-origin) en de adresbalk (none); geen header =
        geen browser (het icoon) en gaat door. De pagina zelf openen vanaf een link elders blijft kunnen."""
        from app import community
        with mock.patch.object(community, "index", return_value=[]) as lijst:
            for site in ("cross-site", "same-site", "Cross-Site"):
                r = self.kaal.get("/api/lyricvideo/community?refresh=true", headers={"Sec-Fetch-Site": site})
                self.assertEqual(r.status_code, 403, site)
                self.assertIn("another website", r.json()["detail"])
            self.assertEqual(self.kaal.get("/api/sounds/search?q=goa&refresh=1",
                                           headers={"Sec-Fetch-Site": "cross-site"}).status_code, 403)
            lijst.assert_not_called()  # niets ging naar buiten
            for site in ("same-origin", "none", None):
                head = {"Sec-Fetch-Site": site} if site else {}
                self.assertEqual(self.kaal.get("/api/lyricvideo/community", headers=head).status_code, 200, site)
        self.assertEqual(lijst.call_count, 3)
        r = self.kaal.get("/", headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"})
        self.assertEqual(r.status_code, 200)  # een link naar de studio vanaf een andere site opent de pagina gewoon

    def test_zonder_lengte_wordt_geweigerd(self):
        """1.0.1: een body in stukjes (Transfer-Encoding: chunked) heeft geen Content-Length; de controle hierboven las
        dan "0" en liet elke grootte door. Nu 411, en de studio doet er niets mee."""
        with mock.patch.object(server, "MAX_BODY", 10), mock.patch.object(server, "_exit_soon") as weg:
            r = self.c.post("/api/studio/quit", content=(b"x" * 100 for _ in range(3)))
            self.assertEqual(r.status_code, 411)
            r = self.c.post("/api/library/import", content=iter([b"--x\r\n", b"y" * 100]),
                            headers={"Content-Type": "multipart/form-data; boundary=x"})
            self.assertEqual(r.status_code, 411)
            self.assertIn("size", r.json()["detail"])
        weg.assert_not_called()
        with mock.patch.object(server, "_exit_soon") as weg:  # met lengte (zoals de pagina en het icoon) gaat het door
            self.assertEqual(self.c.post("/api/studio/quit", content=b"{}").status_code, 200)
        weg.assert_called_once()

    def test_te_grote_aanvraag_en_upload(self):
        """Eindronde B2: een aanvraag boven MAX_BODY wordt niet gelezen; een bestand boven MAX_BYTES niet bewaard."""
        with mock.patch.object(server, "MAX_BODY", 10):
            r = self.c.post("/api/library/import", files=[("files", ("a.wav", b"x" * 100, "audio/wav"))])
        self.assertEqual(r.status_code, 413)
        with mock.patch.object(server.libmod, "MAX_BYTES", 10):
            r = self.c.post("/api/source", files={"file": ("a.wav", b"x" * 100, "audio/wav")})
            self.assertEqual(r.status_code, 400)
            self.assertIn("larger than", r.json()["detail"])
            r = self.c.post("/api/library/import", files=[("files", ("a.wav", b"x" * 100, "audio/wav"))])
            self.assertIn("larger than", r.json()["errors"][0])
        r = self.c.post("/api/library/import", files=[("files", ("lijst.m3u8", b"#EXTM3U\n", "audio/x-mpegurl"))])
        self.assertIn("not an audio file this studio takes", r.json()["errors"][0])

    def test_een_andere_origin_wordt_geweigerd(self):
        with mock.patch.object(server, "_exit_soon") as weg:
            r = self.c.post("/api/studio/quit", headers={"Origin": "http://evil.example"})
            self.assertEqual(r.status_code, 403)
            r = self.c.post("/api/studio/quit", headers={"Origin": "null"})
            self.assertEqual(r.status_code, 403)
            weg.assert_not_called()
            r = self.c.post("/api/studio/quit", headers={"Origin": "http://127.0.0.1"})  # de eigen pagina
            self.assertEqual(r.status_code, 200)
        weg.assert_called_once_with(0)


class ClosingTest(unittest.TestCase):
    """Bewust stoppen telt niet als een crash: na twee crashes start een taak niet meer vanzelf."""

    def test_lopende_taak_telt_niet_mee(self):
        tmp = tempfile.mkdtemp(prefix="ace_closing_")
        try:
            r = JobRunner(None, Library(os.path.join(tmp, "library")), backends=[])
            job = Job(id="abc", kind="create", state="running", attempts=1)
            wacht = Job(id="def", kind="create", state="queued")
            r.jobs.update({"abc": job, "def": wacht})
            r._work.update({"abc": (Request(style="x"), {}), "def": (Request(style="y"), {})})
            r.closing()
            self.assertEqual(job.attempts, 0)
            with open(r.queue_file, encoding="utf-8") as f:
                rows = json.load(f)
            self.assertEqual([(x["id"], x["attempts"]) for x in rows], [("abc", 0), ("def", 0)])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class LauncherTest(unittest.TestCase):
    def test_staart_van_de_log(self):
        tmp = tempfile.mkdtemp(prefix="ace_launcher_")
        try:
            log = os.path.join(tmp, "music-lab.log")
            with open(log, "w", encoding="utf-8") as f:
                f.write("\n".join(f"regel {i}" for i in range(40)) + "\n\n" + "y" * 300 + "\n")
            with mock.patch.object(launcher, "LOG", log):
                t = launcher.log_tail(5)
            rijen = t.split("\n")
            self.assertEqual(rijen[:4], ["regel 36", "regel 37", "regel 38", "regel 39"])  # lege regels tellen niet
            self.assertEqual(len(rijen[4]), 160)  # een lange regel wordt afgeknipt
            with mock.patch.object(launcher, "LOG", os.path.join(tmp, "bestaat-niet.log")):
                self.assertEqual(launcher.log_tail(), "(no log)")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_gekozen_map_wordt_onthouden(self):
        """Eindronde I2 (19 dec): de map uit het mapvenster van het startbestand komt in settings.json."""
        tmp = tempfile.mkdtemp(prefix="ace_gekozen_")
        oud = settings.FILE
        settings.FILE = os.path.join(tmp, "settings.json")
        try:
            ace = os.path.join(tmp, "ACE-Step-1.5")
            os.makedirs(os.path.join(ace, "acestep"))
            with mock.patch.dict(os.environ, {"MUSICLAB_PICKED_ACE": ace}):
                self.assertEqual(launcher.remember_picked(), "")
                self.assertNotIn("MUSICLAB_PICKED_ACE", os.environ)  # niet door naar de studio zelf
            self.assertEqual(settings.file_values()["ace_root"], ace)
            with mock.patch.dict(os.environ, {"MUSICLAB_PICKED_ACE": os.path.join(tmp, "Music & AI")}):
                self.assertIn("&", launcher.remember_picked())  # geweigerd, met de reden
            self.assertEqual(settings.file_values()["ace_root"], ace)
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("MUSICLAB_PICKED_ACE", None)
                self.assertEqual(launcher.remember_picked(), "")  # niets gekozen: niets te doen
        finally:
            settings.FILE = oud
            shutil.rmtree(tmp, ignore_errors=True)

    def test_alleen_de_laatste_start_zonder_kleuren(self):
        """18 dec, echte proef: de melding toonde ook de vorige starts, en kleurcodes van ACE-Step als rommel."""
        tmp = tempfile.mkdtemp(prefix="ace_launcher_")
        try:
            log = os.path.join(tmp, "music-lab.log")
            with open(log, "w", encoding="utf-8") as f:
                f.write(f"=== {NAME} 1.0.0 · eerste ===\noude regel\n=== running ===\n=== restart (page) ===\n"
                        f"=== {NAME} 1.0.0 · tweede ===\n\x1b[32m2026\x1b[0m | \x1b[33mWARNING\x1b[0m\n"
                        "ModuleNotFoundError: No module named 'acestep'\n")
            with mock.patch.object(launcher, "LOG", log):
                t = launcher.log_tail()
            self.assertEqual(t, "2026 | WARNING\nModuleNotFoundError: No module named 'acestep'")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
