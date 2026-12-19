"""M1 (16 dec): eerst het model kiezen, dan de modus. Zonder GPU: er wordt niets geladen en niets gemaakt.

  venv_rocm python -m unittest tests.test_modellen   (vanuit de studiomap)
"""
import json
import os
import shutil
import tempfile
import time
import unittest

import numpy as np
import soundfile as sf

TMP = tempfile.mkdtemp(prefix="ace_modellen_")
os.environ.setdefault("MUSICLAB_LIBRARY", os.path.join(TMP, "library"))  # vóór de import van de server

from tests import TestClient  # noqa: E402

from app import cover, server  # noqa: E402
from app.backends import AceBackend, YuE2Backend  # noqa: E402
from app.engine import Request, Version  # noqa: E402
from app.jobs import Job, JobRunner  # noqa: E402
from app.library import Library  # noqa: E402

TEKST = "[Verse]\nNeon fades along the lane\nFootsteps keep the time of rain\n\n[Chorus]\nLet the day come into view\n"


def flac(path, seconds, sr=48000):
    x = 0.3 * np.sin(2 * np.pi * 440 * np.arange(int(seconds * sr)) / sr).astype("float32")
    sf.write(path, np.stack([x, x], axis=1), sr, format="FLAC")
    return path


class Vanger:
    """Neemt de plaats van runner.submit: vangt wat de server zou klaarzetten, zonder dat er iets draait."""

    def __init__(self):
        self.gevangen = []

    def __call__(self, req, meta):
        self.gevangen.append((req, meta))
        return Job(id=f"t{len(self.gevangen)}", kind="test")


class ModelkeuzeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(server.app)
        cls._oud_beschikbaar = cover.available
        cover.available = lambda: True  # YuE2 "geïnstalleerd", ook op een pc zonder YuE2

    @classmethod
    def tearDownClass(cls):
        cover.available = cls._oud_beschikbaar
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        self.vanger = Vanger()
        self._oud_submit = server.runner.submit
        server.runner.submit = self.vanger

    def tearDown(self):
        server.runner.submit = self._oud_submit

    def modellen(self):
        return {m["key"]: m for m in self.c.get("/api/status").json()["models"]}

    # ---------------------------------------------------------------- wat de pagina te zien krijgt
    def test_yue2_staat_in_de_modelkiezer_met_zijn_modi(self):
        m = self.modellen()["yue2"]
        self.assertEqual((m["backend"], m["group"], m["default_versions"]), ("yue2", "YuE2", 1))
        self.assertTrue(m["modes"]["create"]["ok"])
        self.assertTrue(m["modes"]["cover"]["ok"])
        self.assertFalse(m["modes"]["remix"]["ok"])
        self.assertIn("never hears", m["modes"]["remix"]["why"])
        self.assertIn("NC", m["license"])  # de gewichten zijn niet-commercieel: dat moet erbij staan

    def test_ace_cover_is_grijs_met_uitleg_en_een_uitweg(self):
        for key, m in self.modellen().items():
            if m["backend"] != "ace":
                continue
            self.assertTrue(m["modes"]["create"]["ok"] and m["modes"]["remix"]["ok"], key)
            self.assertFalse(m["modes"]["cover"]["ok"], key)
            self.assertEqual(m["modes"]["cover"]["use"], "yue2")
            self.assertTrue(m["modes"]["cover"]["why"])

    def test_studio_heet_klaar_ook_als_ace_zijn_kaart_heeft_vrijgegeven(self):
        oud = server.runner.startup_done, server.engine.ready
        try:
            server.runner.startup_done, server.engine.ready = True, False  # na een YuE2-taak
            self.assertTrue(self.c.get("/api/status").json()["ready"])
        finally:
            server.runner.startup_done, server.engine.ready = oud

    # ---------------------------------------------------------------- Create met YuE2
    def test_create_met_yue2_zet_een_song_klaar(self):
        r = self.c.post("/api/create", json={"profile": "yue2", "style": "English, warm piano pop", "lyrics": TEKST,
                                             "bpm": 88, "seed": 5, "versions": 2})
        self.assertEqual(r.status_code, 200, r.text)
        req, meta = self.vanger.gevangen[-1]
        self.assertIsInstance(req, cover.SongRequest)
        self.assertEqual(req.style, "English, warm piano pop, 88 BPM")  # tempo in de stijl, zoals de makers doen
        self.assertEqual(req.seeds, [5, 6])
        self.assertEqual((meta["mode"], meta["profile"], meta["instrumental"]), ("create", "yue2", False))
        self.assertGreater(req.duration, 20)

    def test_yue2_wil_woorden(self):
        for body in ({"lyrics": ""}, {"lyrics": "[Verse]\n\n[Chorus]\n"}, {"lyrics": TEKST, "instrumental": True}):
            r = self.c.post("/api/create", json=dict({"profile": "yue2", "style": "English, pop"}, **body))
            self.assertEqual(r.status_code, 400, body)
            self.assertIn("needs lyrics", r.json()["detail"])
        self.assertEqual(self.vanger.gevangen, [])

    def test_yue2_kan_geen_remix(self):
        r = self.c.post("/api/remix", json={"profile": "yue2", "style": "dub"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("never hears", r.json()["detail"])  # niet "Choose a song first": het model is het probleem

    def test_onbekend_model(self):
        r = self.c.post("/api/create", json={"profile": "bestaat-niet", "style": "dub"})
        self.assertEqual(r.status_code, 400)

    def test_ace_create_kent_nu_ook_een_aantal_versies(self):
        for p in ("standard", "xl", "xl_best"):
            if p in self.modellen():
                break
        else:
            self.skipTest("geen ACE-model geïnstalleerd")
        r = self.c.post("/api/create", json={"profile": p, "style": "dub", "versions": 1})
        self.assertEqual(r.status_code, 200, r.text)
        req, _ = self.vanger.gevangen[-1]
        self.assertIsInstance(req, Request)
        self.assertEqual(req.versions, 1)
        r = self.c.post("/api/create", json={"profile": p, "style": "dub"})
        self.assertEqual(self.vanger.gevangen[-1][0].versions, 2)  # zonder keuze zoals vroeger: twee


class SongMakenTest(unittest.TestCase):
    """make_song roept de runner aan ZONDER partituur; de cover blijft er een meegeven."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_song_")
        self._oud = cover._run
        self.cmds = []

        def nep_run(cmd, progress, label_of, timeout, stop=None):
            self.cmds.append(cmd)
            return ["[runner] done " + json.dumps({"path": "x.flac", "seed": 3, "seconds": 1.0})]

        cover._run = nep_run

    def tearDown(self):
        cover._run = self._oud
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_song_zonder_abc_en_met_cot_full(self):
        cover.make_song("English, pop", TEKST, [3], self.tmp)
        self.assertNotIn("--abc", self.cmds[-1])
        with open(os.path.join(self.tmp, "request.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["cot"], "full")

    def test_cover_geeft_de_partituur_nog_altijd_mee(self):
        cover.make_cover("score.abc", "English, pop", TEKST, False, [3], self.tmp)
        cmd = self.cmds[-1]
        self.assertEqual(cmd[cmd.index("--abc") + 1], "score.abc")

    def test_voortgang_zegt_song_en_geen_cover(self):
        self.assertEqual(cover._song_label("[YuE2] Starting Generating song: 0 tokens"), "Writing the song")
        self.assertEqual(cover._yue_label("[YuE2] Starting Generating song: 0 tokens"), "Writing the cover")


class NepMotor:
    def __init__(self):
        self.ready, self.profile, self.decoder = True, "standard", "official"
        self.vrijgemaakt, self.wissels = 0, []

    def release_gpu(self):
        self.vrijgemaakt += 1
        self.ready, self.profile = False, None

    def use_profile(self, key, decoder="official", log=print):
        self.wissels.append(key)
        self.ready, self.profile, self.decoder = True, key, decoder

    def generate(self, req, out_dir, progress=None):
        return [Version(path=flac(os.path.join(out_dir, "v.flac"), 2.0), seed=1, seconds=0.0)]


class SongInDeRijTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_songrij_")
        self.lib = Library(os.path.join(self.tmp, "library"))
        self.motor = NepMotor()
        self.r = JobRunner(self.motor, self.lib)
        self.r.startup_done = True
        self._oud = cover.make_song
        self.kaart_vrij_bij_start = []

        def nep_song(stijl, tekst, seeds, uit, progress=None, stop=None):
            self.kaart_vrij_bij_start.append(not self.motor.ready)
            if progress:
                progress("Writing the song")
            return [{"path": flac(os.path.join(uit, f"v{i}.flac"), 4.0), "seed": s, "seconds": 1.0}
                    for i, s in enumerate(seeds)]

        cover.make_song = nep_song

    def tearDown(self):
        cover.make_song = self._oud
        shutil.rmtree(self.tmp, ignore_errors=True)

    def wacht(self, job):
        eind = time.time() + 10
        while job.state in ("queued", "running") and time.time() < eind:
            time.sleep(0.05)
        return job.state

    def test_song_maakt_eerst_de_kaart_vrij_en_leert_zijn_eigen_tempo(self):
        oud = self.r.timing.rates["yue2:create"]
        job = self.r.submit(cover.SongRequest("English, pop", TEKST, [3, 4], 40.0),
                            {"mode": "create", "profile": "yue2", "style": "English, pop"})
        self.assertEqual(job.kind, "create")
        self.assertEqual(self.wacht(job), "done", job.error)
        self.assertEqual(self.kaart_vrij_bij_start, [True])
        self.assertEqual(self.motor.vrijgemaakt, 1)
        self.assertEqual(sorted(m["seed"] for m in self.lib.list()), [3, 4])
        self.assertTrue(all(m["profile"] == "yue2" for m in self.lib.list()))
        self.assertNotEqual(self.r.timing.rates["yue2:create"], oud)
        self.assertEqual(self.r.timing.rates["cover:render"], 0.85)  # het covertempo blijft onaangeroerd
        # lengte per gezongen regel: 2 versies van 4 s, 3 regels -> 4/3 s per regel, half meegeteld
        self.assertAlmostEqual(self.r.timing.rates["yue2:line_s"], round(0.5 * 13.0 + 0.5 * 4 / 3, 4), places=4)

    def test_lengteschatting_volgt_de_tekst(self):
        self.assertEqual(cover.song_length_guess(TEKST, 13.0), 39.0)  # 3 gezongen regels
        self.assertEqual(cover.song_length_guess(TEKST * 20, 13.0), cover.MAX_SECONDS)  # nooit boven 6 min

    def test_song_draait_ook_als_ace_niet_laadde(self):
        self.r.loading_error = "out of memory"
        job = self.r.submit(cover.SongRequest("English, pop", TEKST, [3], 40.0), {"mode": "create"})
        self.assertEqual(self.wacht(job), "done", job.error)

    def test_aansluitingen_kennen_hun_eigen_verzoeken(self):
        ace, yue = AceBackend(self.motor), YuE2Backend(self.r.scores_root)
        self.assertTrue(ace.owns(Request()))
        self.assertFalse(ace.owns(cover.SongRequest("s", "l")))
        for req in (cover.SongRequest("s", "l"), cover.ReadRequest("x", "y", 1.0),
                    cover.CoverRequest("a" * 16, "s", "l", False)):
            self.assertTrue(yue.owns(req))
        self.assertFalse(yue.uses_gpu(cover.ReadRequest("x", "y", 1.0)))  # SheetSage2 leest op de CPU
        with self.assertRaises(ValueError):
            self.r.submit(object(), {})  # geen enkel model: geweigerd vóór de rij


if __name__ == "__main__":
    unittest.main()
