"""ACE Music v1 Flash (v1.2, 22 dec): de aansturing, de wachtrij en de routes, zonder GPU en zonder Flash. Een nep-runner
spreekt hetzelfde protocol als app/flash_runner.py.

  venv_rocm python -m unittest tests.test_flash   (vanuit de studiomap)
"""
import dataclasses
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import numpy as np
import soundfile as sf

TMP = tempfile.mkdtemp(prefix="ace_flash_")
os.environ.setdefault("MUSICLAB_LIBRARY", os.path.join(TMP, "library"))  # vóór de import van de server

from tests import TestClient  # noqa: E402

from app import flash, flash_install, server, settings  # noqa: E402
from app.backends import FlashBackend  # noqa: E402
from app.jobs import Job, JobRunner  # noqa: E402
from app.library import Library  # noqa: E402
from app.stop import Stopped  # noqa: E402

TEKST = "[Verse]\nNeon fades along the lane\nFootsteps keep the time of rain\n\n[Chorus]\nLet the day come into view\n"

# Een nep-runner: zelfde argumenten en regels als app/flash_runner.py. Wat hij doet staat in mode.txt naast het verzoek.
NEP = r'''
import argparse, json, os, subprocess, sys, time
import numpy as np, soundfile as sf
ap = argparse.ArgumentParser()
for a in ("--request", "--models", "--out", "--seeds", "--stop"):
    ap.add_argument(a, required=True)
a = ap.parse_args()
req = json.load(open(a.request, encoding="utf-8"))
mode = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mode.txt")).read().strip()
say = lambda k, d=None: print("[runner] " + k + ("" if d is None else " " + json.dumps(d)), flush=True)
print("some log line of the model processes", flush=True)
if mode == "error":
    print("Traceback (most recent call last):\nRuntimeError: HIP out of memory", flush=True)
    sys.exit(1)
if mode in ("stop", "deaf"):  # een kind dat blijft hangen, zoals de modelprocessen
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    open(os.path.join(a.out, "child.pid"), "w").write(str(child.pid))
say("loading"); say("loaded", {"seconds": 0.1})
print("[runner] progress {not json", flush=True)  # 1.2.1 (review C10): one broken line may not end the job
if mode == "half":  # what a model process writes in its own log (review C4)
    os.makedirs(os.path.join(a.out, "logs"), exist_ok=True)
    open(os.path.join(a.out, "logs", "audio.log"), "w").write("worker said: HIP error 719\n")
seeds = [int(s) for s in a.seeds.split(",")]
for i, seed in enumerate(seeds, 1):
    say("version", {"index": i, "of": len(seeds)})
    say("event", {"event": "stage_end", "stage": "plan"})
    for n in (1, 384, 768):
        say("progress", {"stage": "first_window", "current": n, "total": 768})
    if mode in ("stop", "deaf"):
        while True:
            if mode == "stop" and os.path.exists(a.stop):
                sys.exit(3)
            time.sleep(0.1)
    if mode == "half" and i == 2:
        sys.exit(1)
    p = os.path.join(a.out, f"v{i}.flac")
    x = (0.1 * np.sin(np.arange(48000 * 3) / 20)).astype("float32")
    sf.write(p, np.stack([x, x], 1), 48000, format="FLAC", subtype="PCM_24")
    say("done", {"path": p, "seed": seed, "seconds": 1.5, "duration": 3.0, "plan": "bpm: 90\ncaption: " + req["caption"]})
'''


def flac(path, seconds, sr=48000):
    x = 0.3 * np.sin(2 * np.pi * 440 * np.arange(int(seconds * sr)) / sr).astype("float32")
    sf.write(path, np.stack([x, x], axis=1), sr, format="FLAC")
    return path


def leeft(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
    return str(pid) in out.stdout


class AansturingTest(unittest.TestCase):
    """app/flash.py: de runner starten, zijn regels lezen, stoppen."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ace_flash_run_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.runner = os.path.join(self.dir, "nep_runner.py")
        with open(self.runner, "w", encoding="utf-8") as f:
            f.write(NEP)
        self.out = os.path.join(self.dir, "uit")
        self.labels, self.tokens = [], []
        p = mock.patch.object(flash, "FLASH_HOME", os.path.join(self.dir, "flash"))  # nooit de echte motormap
        p.start()
        self.addCleanup(p.stop)

    def maak(self, mode, seeds=(7, 8), stop=None):
        with open(os.path.join(self.dir, "mode.txt"), "w") as f:
            f.write(mode)
        req = flash.FlashRequest(caption="warm piano pop", lyrics=TEKST, seeds=list(seeds), duration=30)
        return flash.make_song(req, self.out, progress=self.labels.append, stop=stop,
                               on_tokens=lambda v, c, t: self.tokens.append((v, c, t)),
                               python=sys.executable, runner=self.runner)

    def test_twee_versies_in_een_proces(self):
        done = self.maak("ok")
        self.assertEqual([d["seed"] for d in done], [7, 8])
        self.assertTrue(all(os.path.isfile(d["path"]) and d["path"].endswith(".flac") for d in done))
        self.assertIn("caption: warm piano pop", done[0]["plan"])
        # laden, plan, maken; per versie opnieuw plan en maken
        self.assertEqual(self.labels[0], flash.LOADING)
        self.assertEqual([x for i, x in enumerate(self.labels) if i == 0 or x != self.labels[i - 1]],
                         [flash.LOADING, flash.PLANNING, flash.MAKING, flash.PLANNING, flash.MAKING])
        self.assertIn((2, 768, 768), self.tokens)
        with open(os.path.join(self.out, "request.json"), encoding="utf-8") as f:
            req = json.load(f)
        self.assertEqual((req["caption"], req["duration"]), ("warm piano pop", 30))

    def test_een_fout_zegt_wat_het_model_zei(self):
        with self.assertRaises(RuntimeError) as e:
            self.maak("error")
        self.assertIn("HIP out of memory", str(e.exception))

    def test_half_gelukt_geeft_wat_er_is(self):
        import io
        with mock.patch("sys.stdout", new=io.StringIO()) as log:
            done = self.maak("half")
        self.assertEqual([d["seed"] for d in done], [7])  # ook met een kapotte [runner]-regel ervoor (C10)
        # 1.2.1 (review C4): "the log says why" klopt nu: de runner en het logbestand van een modelproces (dat met de
        # tijdelijke map verdwijnt) staan in het logboek van de studio
        self.assertIn("the runner stopped with an error", log.getvalue())
        self.assertIn("worker said: HIP error 719", log.getvalue())

    def test_slaap_telt_niet_mee(self):
        """1.2.1 (review C5): de grens van 4 uur rekent met de tijd dat de pc wakker was; een geslapen nacht telt bij
        het leren hoogstens 10 keer het tempo mee; de pc blijft wakker zolang er een taak loopt."""
        from app import jobs
        a = flash.awake_seconds()
        time.sleep(0.05)
        self.assertGreater(flash.awake_seconds(), a)
        t = jobs.Timing(os.path.join(self.dir, "rates.json"))
        t.rates["flash:create"] = 0.5
        t.learn("flash:create", 480.0)  # 8 uur slaap in één taak
        self.assertEqual(t.rates["flash:create"], 2.75)  # 0,5·0,5 + 0,5·5: niet 240
        t.learn("flash:create", 2.4)  # een kaart die echt trager is, komt er wel
        self.assertGreater(t.rates["flash:create"], 1.9)
        with mock.patch("ctypes.windll.kernel32.SetThreadExecutionState") as wakker:
            jobs.stay_awake(True)
            jobs.stay_awake(False)
        self.assertEqual([c.args[0] for c in wakker.call_args_list], [0x80000001, 0x80000000])

    def test_stop_via_het_stopbestand_en_niets_blijft_hangen(self):
        stop = threading.Event()
        threading.Timer(1.5, stop.set).start()
        t = time.time()
        with self.assertRaises(Stopped):
            self.maak("stop", seeds=(1,), stop=stop)
        self.assertLess(time.time() - t, 12)  # 22 dec: 120 s, tot zijn kind (dat de uitvoer vasthield) vanzelf stopte
        self.assertTrue(os.path.isfile(os.path.join(self.out, "STOP")))
        with open(os.path.join(self.out, "child.pid")) as f:
            child = int(f.read())
        time.sleep(0.5)
        self.assertFalse(leeft(child), "wat de runner achterliet, hield de kaart vast")

    def test_een_runner_die_niet_luistert_gaat_met_zijn_kinderen_weg(self):
        stop = threading.Event()
        threading.Timer(1.5, stop.set).start()
        t = time.time()
        with mock.patch.object(flash, "STOP_GRACE", 1):
            with self.assertRaises(Stopped):
                self.maak("deaf", seeds=(1,), stop=stop)
        self.assertLess(time.time() - t, 15)
        with open(os.path.join(self.out, "child.pid")) as f:
            child = int(f.read())
        time.sleep(0.5)
        self.assertFalse(leeft(child), "het modelproces bleef de kaart vasthouden")

    def test_lengteschatting(self):
        self.assertEqual(flash.expected_seconds(90, TEKST, 13.0), 90.0)
        self.assertEqual(flash.expected_seconds(None, TEKST, 13.0), 60.0)  # 3 regels × 13 s, minstens een minuut
        self.assertEqual(flash.expected_seconds(None, TEKST * 40, 13.0), flash.MAX_SECONDS)
        self.assertEqual(flash.expected_seconds(None, "", 13.0), 120.0)  # instrumentaal

    def test_paden_voor_triton_en_miopen_altijd_ascii(self):
        # 22 dec, map "flash-proef-Zoë": Triton las TRITON_CACHE_DIR met zijn eigen getenv en stopte op de ë, MIOpen
        # stopte op een gebruikersmap met ë. Die drie paden moeten dus ASCII zijn, ook voor een gebruiker Zoë.
        d = tempfile.mkdtemp(prefix="ace_flash_Zoë_")
        self.addCleanup(shutil.rmtree, d, True)
        fallback = tempfile.mkdtemp(prefix="ace_flash_pd_")
        self.addCleanup(shutil.rmtree, fallback, True)
        with mock.patch.dict(os.environ, {"ProgramData": fallback}):
            env = flash.flash_env(os.path.join(d, "flash"))
        for k in ("TRITON_CACHE_DIR", "MIOPEN_USER_DB_PATH", "MIOPEN_CUSTOM_CACHE_DIR"):
            self.assertTrue(env[k].isascii(), (k, env[k]))
            self.assertTrue(os.path.isdir(env[k]), k)
        self.assertIn("Zoë", env["XDG_DATA_HOME"])  # wat Python zelf leest, mag gewoon in de eigen map
        ascii_home = tempfile.mkdtemp(prefix="ace_flash_ascii_")
        self.addCleanup(shutil.rmtree, ascii_home, True)
        self.assertEqual(flash.ascii_dir(os.path.join(ascii_home, "triton"), "x"), os.path.join(ascii_home, "triton"))

    def test_terugval_is_een_eigen_map_van_deze_gebruiker(self):
        """1.2.1 (review H1): de reservemap was C:\\ProgramData\\BiniruMusicLab, waar elk Windows-account mag schrijven,
        en Triton laadt de kernels in zijn cache als code. Nu: één eigen map met een naam die niemand raadt, de rechten
        meteen bij het maken (eigenaar, SYSTEM, Administrators; niets geërfd), bewaard en bij elke start nagekeken."""
        d = tempfile.mkdtemp(prefix="ace_flash_Zoë_")
        self.addCleanup(shutil.rmtree, d, True)
        pd = tempfile.mkdtemp(prefix="ace_flash_pd_")
        self.addCleanup(shutil.rmtree, pd, True)
        home = os.path.join(d, "home")
        with mock.patch.dict(os.environ, {"ProgramData": pd}), mock.patch.object(flash, "_short_name", return_value=""):
            a = flash.ascii_dir(os.path.join(home, "triton"), "flash-triton")
            b = flash.ascii_dir(os.path.join(home, "miopen"), "flash-miopen")
            root = os.path.dirname(a)
            self.assertTrue(a.isascii() and os.path.isdir(a))
            self.assertEqual(os.path.dirname(b), root)  # één eigen map, en die blijft
            self.assertEqual(os.path.dirname(root), pd)
            self.assertRegex(os.path.basename(root), r"^BiniruMusicLab-[0-9a-f]{16}$")
            with open(os.path.join(home, "ascii-folder.txt"), encoding="utf-8") as f:
                self.assertEqual(f.read(), root)
            acl = subprocess.run(["icacls", root], capture_output=True, text=True, errors="replace").stdout
            self.assertNotIn("(I)", acl)  # niets geërfd van ProgramData (daar mag elk account mappen maken)
            self.assertEqual(acl.count("(OI)(CI)(F)"), 3, acl)  # alleen eigenaar, SYSTEM en Administrators
            with mock.patch.object(flash, "_owned_by_me", return_value=False):  # niet (meer) van mij: een nieuwe
                c = flash.ascii_dir(os.path.join(home, "triton"), "flash-triton")
            self.assertNotEqual(os.path.dirname(c), root)
        self.assertTrue(flash._owned_by_me(root))
        self.assertFalse(flash._owned_by_me(pd + "-bestaat-niet"))

    def test_omgeving_blijft_in_de_eigen_map(self):
        # Altijd een tijdelijke map: flash_env maakt de cachemappen aan. 22 dec liep deze toets op de echte
        # standaardplek (%LOCALAPPDATA%\BiniruMusicLab\flash), en de installer weigerde daarna die map als "niet van
        # Biniru Music Lab" (er stonden alleen lege mappen in, zonder merkteken).
        home = tempfile.mkdtemp(prefix="ace_flash_home_")
        self.addCleanup(shutil.rmtree, home, True)
        with mock.patch.dict(os.environ, {"PYTHONPATH": "C:\\elders", "VIRTUAL_ENV": "C:\\venv"}), \
                mock.patch.object(flash, "FLASH_HOME", home):
            env = flash._env()
        self.assertNotIn("PYTHONPATH", env)
        self.assertNotIn("VIRTUAL_ENV", env)
        for k in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "HF_HOME", "TRITON_CACHE_DIR", "MIOPEN_USER_DB_PATH"):
            self.assertTrue(env[k].startswith(home), k)
        self.assertEqual(env["HF_HUB_OFFLINE"], "1")


class RoutesTest(unittest.TestCase):
    """De pagina: Flash in de modelkiezer, Create, de licentie en de installatieknop."""

    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(server.app)

    def test_installeren_en_de_kaart_wachten_op_elkaar(self):
        """1.2.1 (review C1): de proefsong van de installer liep buiten de wachtrij, met ACE op de kaart en 'go on
        making music meanwhile' in het venster. Nu: niet starten terwijl een nummer gemaakt wordt; bij de start laten
        alle modellen de kaart los; zolang de installatie loopt wachten taken en lyric video's."""
        import contextlib
        bezig = Job(id="bezig", kind="create")
        bezig.state, bezig.title = "running", "A song"
        with mock.patch.dict(server.runner.jobs, {"bezig": bezig}), \
                mock.patch.object(server.flash_install, "start") as start:
            r = self.c.post("/api/flash/install", json={})
        self.assertEqual(r.status_code, 409)
        self.assertIn("A song", r.json()["detail"])
        start.assert_not_called()
        with contextlib.ExitStack() as s:
            los = [s.enter_context(mock.patch.object(b, "release_gpu")) for b in server.runner.backends]
            s.enter_context(mock.patch.object(server.flash_install, "start", return_value={"state": "running"}))
            self.assertEqual(self.c.post("/api/flash/install", json={}).status_code, 200)
        self.assertTrue(all(m.called for m in los))
        with mock.patch.object(server.flash_install, "running", return_value=True):
            self.assertEqual(server.runner.install_hold(), "ACE Music v1 Flash")
            r = server.card_hold.ask("song-x", "Song X")
        self.assertFalse(r["granted"])
        self.assertIn("ACE Music v1 Flash install", r["title"])
        server.card_hold.waiting = None
        self.assertIsNone(server.runner.install_hold())

    def setUp(self):
        self.gevangen = []

        def vang(req, meta):
            self.gevangen.append((req, meta))
            return Job(id=f"t{len(self.gevangen)}", kind="create")

        for target, name, value in ((flash, "available", lambda: True), (server.runner, "submit", vang)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def modellen(self):
        return {m["key"]: m for m in self.c.get("/api/status").json()["models"]}

    def test_flash_in_de_modelkiezer(self):
        m = self.modellen()["flash"]
        self.assertEqual((m["backend"], m["group"], m["label"]), ("flash", "ACE Music", "ACE Music v1 Flash"))
        self.assertTrue(m["modes"]["create"]["ok"])
        self.assertFalse(m["modes"]["remix"]["ok"])
        self.assertFalse(m["modes"]["cover"]["ok"])
        self.assertEqual(m["modes"]["cover"]["use"], "yue2")
        self.assertIn("Community License", m["license"])
        self.assertIn("train", m["license"])  # de beperking die de gebruiker moet kennen

    def test_status_geeft_de_vermelding(self):
        s = self.c.get("/api/status").json()["flash"]
        self.assertEqual((s["credit"], s["credit_url"]), ("ACE Music", "https://acemusic.ai"))
        self.assertTrue(s["available"])
        self.assertIn("state", s["install"])

    def test_niet_geinstalleerd_staat_niet_in_de_kiezer(self):
        with mock.patch.object(flash, "available", lambda: False):
            self.assertNotIn("flash", self.modellen())
            r = self.c.post("/api/create", json={"profile": "flash", "style": "pop"})
        self.assertEqual(r.status_code, 400)

    def test_create_met_flash(self):
        r = self.c.post("/api/create", json={"profile": "flash", "style": "warm piano pop, female vocal",
                                             "lyrics": TEKST, "bpm": 92, "keyscale": "A minor", "seed": 5,
                                             "versions": 2, "duration": 150, "title": "Neon"})
        self.assertEqual(r.status_code, 200, r.text)
        req, meta = self.gevangen[-1]
        self.assertIsInstance(req, flash.FlashRequest)
        self.assertEqual((req.caption, req.bpm, req.keyscale, req.duration, req.seeds),
                         ("warm piano pop, female vocal", 92, "A minor", 150, [5, 6]))
        self.assertEqual(req.lyrics, TEKST)
        self.assertEqual(req.expected, 150.0)
        self.assertEqual((meta["profile"], meta["mode"], meta["title"], meta["instrumental"]),
                         ("flash", "create", "Neon", False))

    def test_lengte_volgt_het_model(self):
        """U7 (1.2.1): Flash maakt tot 10 minuten, ACE-Step tot 8. De pagina leest het van de kaart, de server keurt
        het per model."""
        self.assertEqual(self.modellen()["flash"]["modes"]["create"]["max_seconds"], 600)
        r = self.c.post("/api/create", json={"profile": "flash", "style": "pop", "duration": 600})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.gevangen[-1][0].duration, 600)
        from app import engine as engine_mod
        with mock.patch.object(engine_mod, "profile_available", lambda key: True):
            self.assertEqual(self.modellen()["standard"]["modes"]["create"]["max_seconds"], 480)
            r = self.c.post("/api/create", json={"profile": "standard", "style": "pop", "duration": 540})
            self.assertEqual(r.status_code, 400)
            self.assertIn("at most 8 minutes", r.json()["detail"])
            r = self.c.post("/api/create", json={"profile": "standard", "style": "pop", "duration": 480})
            self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post("/api/create", json={"profile": "flash", "style": "pop", "duration": 660})
        self.assertEqual(r.status_code, 422)

    def test_instrumentaal_en_auto_lengte(self):
        r = self.c.post("/api/create", json={"profile": "flash", "style": "ambient", "lyrics": TEKST,
                                             "instrumental": True, "versions": 1})
        self.assertEqual(r.status_code, 200, r.text)
        req, meta = self.gevangen[-1]
        self.assertEqual((req.lyrics, req.duration, meta["instrumental"]), ("", None, True))
        self.assertEqual(len(req.seeds), 1)

    def test_batch_krijgt_volgende_seeds(self):
        self.c.post("/api/create", json={"profile": "flash", "style": "dub", "seed": 10, "versions": 2, "batch": 3})
        self.assertEqual([r.seeds for r, _m in self.gevangen], [[10, 11], [12, 13], [14, 15]])

    def test_zonder_stijl_geweigerd(self):
        r = self.c.post("/api/create", json={"profile": "flash", "style": "  ", "lyrics": TEKST})
        self.assertEqual(r.status_code, 400)
        self.assertIn("needs a style", r.json()["detail"])
        self.assertEqual(self.gevangen, [])

    def test_geen_remix(self):
        r = self.c.post("/api/remix", json={"profile": "flash", "style": "dub"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("ACE-Step", r.json()["detail"])

    def test_licentie_volledig_met_aup(self):
        r = self.c.get("/api/flash/license").json()
        self.assertIn("Acceptable Use Policy", r["text"])
        self.assertIn("Exhibit A", r["text"])
        self.assertIn(flash.HF_REVISION, r["url"])
        self.assertEqual(r["latest"], f"https://huggingface.co/{flash.HF_REPO}/blob/main/LICENSE")  # 1.2.1: in het venster

    def test_recept_maakt_dezelfde_song_opnieuw(self):
        # 22 dec gemeten: zelfde seed = zelfde song, ook in een nieuw proces. Het recept van versie 2 begint dus
        # één lager, zoals bij ACE-Step en YuE2.
        src = os.path.join(TMP, "v2.flac")
        flac(src, 3.0)
        meta = {"mode": "create", "profile": "flash", "decoder": "official", "style": "warm pop", "lyrics": TEKST,
                "instrumental": False, "bpm": 92, "keyscale": "A minor", "duration_req": 30, "seed": 41, "version": 2,
                "batch": "bx", "flash_plan": "bpm: 92"}
        song = server.library.add(src, meta)
        r = self.c.get(f"/api/library/{song['id']}/recipe").json()
        body = r["body"]
        self.assertEqual((body["profile"], body["seed"], body["duration"], body["bpm"]), ("flash", 40, 30, 92))
        res = self.c.post("/api/create", json=dict(body, versions=2))
        self.assertEqual(res.status_code, 200, res.text)
        req, _meta = self.gevangen[-1]
        self.assertEqual((req.seeds, req.keyscale), ([40, 41], "A minor"))

    def test_benchmark_kent_flash(self):
        from app.server import _bench_request
        card = next(c for c in FlashBackend().cards())
        req = _bench_request(card)
        self.assertIsInstance(req, flash.FlashRequest)
        self.assertEqual(req.duration, req.expected)


class RijTest(unittest.TestCase):
    """De wachtrij: Flash maakt de kaart vrij, leert zijn tempo, de bibliotheek bewaart het plan."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_flashrij_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.lib = Library(os.path.join(self.tmp, "library"))

        class Motor:
            ready, profile, decoder, dit, llm = True, "standard", "official", object(), None
            vrij = 0

            def release_gpu(self):
                Motor.vrij += 1
                self.ready, self.dit = False, None

        self.motor = Motor()
        self.r = JobRunner(self.motor, self.lib)
        self.r.startup_done = True

        def nep(req, uit, progress=None, stop=None, **_kw):
            progress(flash.LOADING)
            time.sleep(0.05)
            progress(flash.PLANNING)
            progress(flash.MAKING)
            time.sleep(0.05)
            return [{"path": flac(os.path.join(uit, f"v{i}.flac"), 4.0), "seed": s, "seconds": 2.0, "duration": 4.0,
                     "plan": "bpm: 90"} for i, s in enumerate(req.seeds)]

        p = mock.patch.object(flash, "make_song", nep)
        p.start()
        self.addCleanup(p.stop)

    def wacht(self, job):
        eind = time.time() + 10
        while job.state in ("queued", "running") and time.time() < eind:
            time.sleep(0.05)
        return job.state

    def test_flash_in_de_rij(self):
        oud = dict(self.r.timing.rates)
        job = self.r.submit(flash.FlashRequest("warm pop", TEKST, [3, 4], None, expected=60.0),
                            {"mode": "create", "profile": "flash", "style": "warm pop"})
        self.assertEqual(job.kind, "create")
        self.assertEqual(self.wacht(job), "done", job.error)
        self.assertEqual(self.motor.vrij, 1)  # ACE gaf de kaart eerst vrij
        songs = self.lib.list()
        self.assertEqual(sorted(m["seed"] for m in songs), [3, 4])
        self.assertTrue(all(m["profile"] == "flash" and m["flash_plan"] == "bpm: 90" for m in songs))
        for k in ("flash:create", "flash:load_s", "flash:line_s"):
            self.assertNotEqual(self.r.timing.rates[k], oud[k], k)
        self.assertEqual(self.r.timing.rates["yue2:create"], oud["yue2:create"])  # YuE2's tempo blijft

    def test_rij_overleeft_een_herstart(self):
        req = flash.FlashRequest("warm pop", TEKST, [3], 120.0, bpm=90, keyscale="C major", expected=120.0)
        rows = [{"id": "abc", "type": "FlashRequest", "request": dataclasses.asdict(req),
                 "meta": {"mode": "create", "profile": "flash"}, "attempts": 0}]
        with open(self.r.queue_file, "w", encoding="utf-8") as f:
            json.dump(rows, f)
        r2 = JobRunner(self.motor, self.lib)
        r2.startup_done = True
        job = r2.get("abc")
        self.assertIsNotNone(job)
        self.assertEqual(self.wacht(job), "done", job.error)


class InstellingenTest(unittest.TestCase):
    def test_flash_map_standaard_in_de_motormap(self):
        self.assertTrue(settings.ENGINE_FLASH.endswith("flash"))
        with mock.patch.object(settings, "has_flash", lambda _h: False):
            self.assertEqual(settings.default_flash_home(), settings.ENGINE_FLASH)

    def test_pas_geinstalleerd_na_de_proefsong(self):
        # 22 dec, bij een echte installatie: na stap 5 van 7 (omgeving + gewichten) zei de rij al "✓ Installed" terwijl
        # de pil nog "Installing… step 6 of 7" zei. In de motormap telt nu pas installed.txt, het laatste wat de
        # installer schrijft (na de proefsong).
        home = tempfile.mkdtemp(prefix="ace_flash_klaar_")
        self.addCleanup(shutil.rmtree, home, True)
        for f in (os.path.join("venv", "Scripts", "python.exe"),
                  *(os.path.join("models", d, "config.json") for d in ("lm", "dit", "decoder"))):
            os.makedirs(os.path.dirname(os.path.join(home, f)), exist_ok=True)
            open(os.path.join(home, f), "w").close()
        ready = os.path.join(home, "installed.txt")
        with mock.patch.multiple(flash, FLASH_HOME=home, FLASH_PY=os.path.join(home, "venv", "Scripts", "python.exe"),
                                 MODELS=os.path.join(home, "models")), \
                mock.patch.multiple(settings, ENGINE_FLASH=home, ENGINE_FLASH_READY=ready):
            self.assertFalse(flash.available())  # stap 6: de proefsong loopt nog
            open(ready, "w").close()
            self.assertTrue(flash.available())
        os.remove(ready)
        with mock.patch.multiple(flash, FLASH_HOME=home, FLASH_PY=os.path.join(home, "venv", "Scripts", "python.exe"),
                                 MODELS=os.path.join(home, "models")):
            self.assertTrue(flash.available())  # een eigen map (flash_home): de bestanden volstaan

    def test_knop_kent_zijn_eigen_bestanden(self):
        inst = flash_install.FlashInstall(status=os.path.join(TMP, "flash-install.json"))
        with mock.patch.object(flash, "available", lambda: False):
            v = inst.view()
        self.assertEqual((v["state"], v["available"]), ("idle", False))
        self.assertTrue(inst.script.endswith("install_flash.py"))
        self.assertEqual(inst.name, "ACE Music v1 Flash")


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
