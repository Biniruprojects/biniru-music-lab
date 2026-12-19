"""M2 (16 dec): de wachtrij. Stoppen, uit de rij halen, opnieuw proberen, batch, en een rij die een herstart overleeft.
Zonder GPU: een nep-model, plus de echte stopkranen van de ACE-motor en van YuE2's proces.

  venv_rocm python -m unittest tests.test_rij   (vanuit de studiomap)
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import dataclass

import numpy as np
import soundfile as sf
import torch

TMP = tempfile.mkdtemp(prefix="ace_rij_")
os.environ.setdefault("MUSICLAB_LIBRARY", os.path.join(TMP, "library"))  # vóór de import van de server

from tests import TestClient  # noqa: E402

from app import cover, server  # noqa: E402
from app.backends.base import Backend  # noqa: E402
from app.engine import Engine, Request  # noqa: E402
from app.jobs import MAX_ATTEMPTS, Job, JobRunner  # noqa: E402
from app.library import Library  # noqa: E402
from app.stop import Stopped  # noqa: E402


def flac(path, seconds, sr=48000):
    x = 0.3 * np.sin(2 * np.pi * 440 * np.arange(int(seconds * sr)) / sr).astype("float32")
    sf.write(path, np.stack([x, x], axis=1), sr, format="FLAC")
    return path


@dataclass
class NepVerzoek:
    naam: str = ""
    wacht: bool = False   # loopt tot iemand op Stop drukt
    faal: bool = False
    laat: bool = False    # Stop komt net als het model klaar is


class NepModel(Backend):
    key = "nep"
    request_types = (NepVerzoek,)

    def __init__(self):
        self.gezien, self.bezig = [], threading.Event()

    def cards(self):
        return []

    def owns(self, req):
        return isinstance(req, NepVerzoek)

    def kind(self, req):
        return "create"

    def uses_gpu(self, req):
        return False

    def run(self, job, req, tmp):
        self.gezien.append(req.naam)
        self.bezig.set()
        if req.wacht:
            while not job.stop.wait(0.02):
                pass
            raise Stopped()
        if req.faal:
            raise RuntimeError("kapot")
        if req.laat:
            job.stop.set()  # alsof Stop gedrukt werd tijdens de laatste stap
        return [(flac(os.path.join(tmp, "v.flac"), 1.0), {"seed": 1})]


def wacht(job, seconden=10.0):
    eind = time.time() + seconden
    while job.state in ("queued", "running") and time.time() < eind:
        time.sleep(0.02)
    return job.state


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_rij_test_")
        self.lib = Library(os.path.join(self.tmp, "library"))
        self.model = NepModel()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def rij(self, klaar=True, model=None):
        r = JobRunner(None, self.lib, backends=[model or self.model])
        r.startup_done = klaar
        return r


class WerkerTest(Basis):
    """Eindronde B5 (19 dec): de takenwerker blijft lopen, en een gelukte taak blijft gelukt."""

    def test_fout_buiten_de_taak_stopt_de_werker_niet(self):
        r = self.rij()
        echt, eerste = r._plan, [True]

        def plan(req):
            if eerste.pop() if eerste else False:
                raise RuntimeError("plan kapot")
            return echt(req)
        r._plan = plan
        a = r.submit(NepVerzoek("a"), {"style": "a"})
        b = r.submit(NepVerzoek("b"), {"style": "b"})
        self.assertEqual(wacht(a), "error")
        self.assertIn("plan kapot", a.error)
        self.assertEqual(wacht(b), "done")  # vroeger bleef b voor altijd "Waiting in line"

    def test_leren_mislukt_maar_de_nummers_zijn_er(self):
        r = self.rij()

        def slot(*_a):
            raise PermissionError("bestand vergrendeld (virusscanner)")
        r._learn = slot
        a = r.submit(NepVerzoek("a"), {"style": "a"})
        self.assertEqual(wacht(a), "done")  # vroeger "error", en Retry maakte de nummers dubbel
        self.assertEqual(len(self.lib.list()), 1)


class StoppenTest(Basis):
    def test_wachtende_taak_uit_de_rij_halen(self):
        r = self.rij(klaar=False)
        a = r.submit(NepVerzoek("a"), {"style": "a"})
        b = r.submit(NepVerzoek("b"), {"style": "b"})
        r.stop(b.id)
        self.assertEqual(b.state, "stopped")
        r.startup_done = True
        self.assertEqual(wacht(a), "done")
        time.sleep(0.2)
        self.assertEqual(self.model.gezien, ["a"])  # b is nooit gestart

    def test_lopende_taak_stoppen_bewaart_niets_en_de_volgende_loopt(self):
        r = self.rij()
        a = r.submit(NepVerzoek("a", wacht=True), {"style": "a"})
        b = r.submit(NepVerzoek("b"), {"style": "b"})
        self.assertTrue(self.model.bezig.wait(5))
        self.assertEqual(r.stop(a.id).public()["stage"], "Stopping…")
        self.assertEqual(wacht(a), "stopped")
        self.assertEqual(a.error, "")
        self.assertEqual(wacht(b), "done")
        self.assertEqual(len(self.lib.list()), 1)  # alleen b

    def test_stop_tijdens_de_laatste_stap_wint(self):
        r = self.rij()
        a = r.submit(NepVerzoek("a", laat=True), {"style": "a"})
        self.assertEqual(wacht(a), "stopped")
        self.assertEqual(self.lib.list(), [])


class OpnieuwTest(Basis):
    def test_mislukte_taak_opnieuw_proberen(self):
        r = self.rij()
        a = r.submit(NepVerzoek("a", faal=True), {"style": "a"})
        self.assertEqual(wacht(a), "error")
        b = r.retry(a.id)
        self.assertNotEqual(b.id, a.id)
        self.assertTrue(a.dismissed)  # de oude kaart verdwijnt van de pagina
        self.assertEqual(wacht(b), "error")  # zelfde verzoek, zelfde fout
        self.assertEqual(self.model.gezien, ["a", "a"])

    def test_alleen_mislukte_of_gestopte_taken(self):
        r = self.rij(klaar=False)
        a = r.submit(NepVerzoek("a"), {"style": "a"})
        with self.assertRaises(ValueError):
            r.retry(a.id)


class RijOverzichtTest(Basis):
    def test_volgorde_plaats_en_sluiten(self):
        r = self.rij()
        a = r.submit(NepVerzoek("a", wacht=True), {"style": "eerste lied"})
        self.assertTrue(self.model.bezig.wait(5))
        b = r.submit(NepVerzoek("b"), {"style": "tweede"})
        c = r.submit(NepVerzoek("c"), {"style": "derde"})
        v = r.queue_view()
        self.assertEqual([x["id"] for x in v], [a.id, b.id, c.id])
        self.assertEqual([x.get("place") for x in v], [None, 1, 2])
        self.assertEqual(v[0]["title"], "eerste lied")
        r.stop(a.id)
        wacht(c)
        ids = [x["id"] for x in r.queue_view()]
        self.assertIn(a.id, ids)  # gestopt: blijft staan tot hij gesloten wordt
        r.dismiss(a.id)
        self.assertNotIn(a.id, [x["id"] for x in r.queue_view()])


class HerstartTest(Basis):
    def test_rij_overleeft_een_herstart_in_dezelfde_volgorde(self):
        r1 = self.rij(klaar=False)
        a = r1.submit(NepVerzoek("a"), {"style": "a"})
        b = r1.submit(NepVerzoek("b"), {"style": "b"})
        with open(r1.queue_file, encoding="utf-8") as f:
            self.assertEqual([x["id"] for x in json.load(f)], [a.id, b.id])
        model2 = NepModel()
        r2 = self.rij(klaar=True, model=model2)  # "de studio start opnieuw"
        self.assertEqual(wacht(r2.get(b.id)), "done")
        self.assertEqual(model2.gezien, ["a", "b"])
        # klaar = uit het bestand. De taak meldt "done" net vóór de rij het bestand bijwerkt (in finally): even wachten,
        # anders leest de toets soms precies daartussen (1 keer gezien op 16 dec)
        eind = time.time() + 3
        while True:
            with open(r2.queue_file, encoding="utf-8") as f:
                rij = json.load(f)
            if rij == [] or time.time() > eind:
                break
            time.sleep(0.02)
        self.assertEqual(rij, [])

    def test_lopende_taak_start_na_een_herstart_opnieuw_maar_niet_eindeloos(self):
        r1 = self.rij()
        a = r1.submit(NepVerzoek("a", wacht=True), {"style": "a"})
        self.assertTrue(self.model.bezig.wait(5))
        with open(r1.queue_file, encoding="utf-8") as f:
            rij = json.load(f)
        self.assertEqual((rij[0]["id"], rij[0]["attempts"]), (a.id, 1))
        # de studio sluit hier (de taak draaide nog); bij het opstarten staat hij weer in de rij
        r1.stop(a.id)
        wacht(a)
        with open(r1.queue_file, "w", encoding="utf-8") as f:
            json.dump(rij, f)
        r2 = self.rij(klaar=False, model=NepModel())
        self.assertEqual(r2.get(a.id).state, "queued")
        # twee keer na elkaar bezig bij het sluiten = misschien de oorzaak: niet vanzelf opnieuw
        rij[0]["attempts"] = MAX_ATTEMPTS
        with open(r1.queue_file, "w", encoding="utf-8") as f:
            json.dump(rij, f)
        r3 = self.rij(klaar=True, model=NepModel())
        j = r3.get(a.id)
        self.assertEqual(j.state, "error")
        self.assertIn("Retry", j.error)
        nieuw = r3.retry(a.id)  # met de hand mag het wel
        self.assertNotEqual(nieuw.id, a.id)
        r3.stop(nieuw.id)  # dit nep-verzoek wacht tot iemand op Stop drukt
        self.assertEqual(wacht(nieuw), "stopped")

    def test_kapot_queuebestand_stopt_de_studio_niet(self):
        with open(os.path.join(self.lib.root, "_queue.json"), "w", encoding="utf-8") as f:
            f.write("[{\"id\": \"x\", \"type\": \"BestaatNiet\", \"request\": {}}]")
        r = self.rij()
        self.assertEqual(r.queue_view(), [])


class BestandOpenTest(unittest.TestCase):
    def test_vervangen_wacht_tot_een_lezer_het_bestand_loslaat(self):
        """16 dec: 'Toegang geweigerd' bij os.replace terwijl het rijbestand openstond; de rij bleef op een oude stand."""
        from app import fileutil
        tmp = tempfile.mkdtemp(prefix="ace_bestand_")
        try:
            pad = os.path.join(tmp, "_queue.json")
            fileutil.write_json(pad, ["oud"])
            f = open(pad, encoding="utf-8")  # een lezer houdt het bestand open
            threading.Timer(0.3, f.close).start()
            fileutil.write_json(pad, ["nieuw"])
            with open(pad, encoding="utf-8") as g:
                self.assertEqual(json.load(g), ["nieuw"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class MotorStopTest(unittest.TestCase):
    """De echte stopkranen van de ACE-motor, zonder model: songwriter per token, muziekmodel per stap."""

    def test_songwriter_stopt_voor_het_volgende_token(self):
        e = Engine()
        llm = type("NepLLM", (), {})()
        llm._forward_pass = lambda *a, **k: "token"
        e._watch_llm(llm)
        self.assertEqual(llm._forward_pass(), "token")
        e.should_stop = lambda: True
        with self.assertRaises(Stopped):
            llm._forward_pass()
        e._watch_llm(llm)  # twee keer laden = één controle, niet twee lagen
        e.should_stop = None
        self.assertEqual(llm._forward_pass(), "token")

    def test_muziekmodel_stopt_voor_de_volgende_stap(self):
        e = Engine()
        dit = type("NepDiT", (), {})()
        dit.model = type("M", (), {})()
        dit.model.decoder = torch.nn.Linear(2, 2)
        e._watch_dit(dit)
        dit.model.decoder(torch.zeros(1, 2))
        e.should_stop = lambda: True
        with self.assertRaises(Stopped):
            dit.model.decoder(torch.zeros(1, 2))

    def test_geen_model_meer_naar_de_kaart_na_stop(self):
        """16 dec gemeten: 8,9 s heen + 3,7 s terug voor de eerste stap kon stoppen. Nu vóór het verplaatsen."""
        import contextlib
        e = Engine()
        verplaatst = []

        class NepDiT:
            model = None

            @contextlib.contextmanager
            def _load_model_context(self, naam):
                verplaatst.append(naam)
                yield

        dit = NepDiT()
        e._watch_dit(dit)
        with dit._load_model_context("vae"):
            pass
        e.should_stop = lambda: True
        with self.assertRaises(Stopped):
            with dit._load_model_context("model"):
                pass
        self.assertEqual(verplaatst, ["vae"])  # "model" is nooit verplaatst


class ProcesStopTest(unittest.TestCase):
    def test_yue2_proces_wordt_meteen_beeindigd(self):
        stop = threading.Event()
        threading.Timer(0.5, stop.set).start()
        t0 = time.time()
        with self.assertRaises(Stopped):
            cover._run([sys.executable, "-c", "import time; time.sleep(30)"], None, lambda line: None, timeout=60,
                       stop=stop)
        self.assertLess(time.time() - t0, 5)


class Vanger:
    def __init__(self):
        self.gevangen = []

    def __call__(self, req, meta):
        self.gevangen.append(req)
        return Job(id=f"t{len(self.gevangen)}", kind="create")


class BatchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(server.app)
        cls._oud = cover.available
        cover.available = lambda: True

    @classmethod
    def tearDownClass(cls):
        cover.available = cls._oud
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        self.vanger = Vanger()
        self._oud_submit = server.runner.submit
        server.runner.submit = self.vanger

    def tearDown(self):
        server.runner.submit = self._oud_submit

    def ace_model(self):
        for m in self.c.get("/api/status").json()["models"]:
            if m["backend"] == "ace":
                return m["key"]
        self.skipTest("geen ACE-model geïnstalleerd")

    def test_ace_batch_opeenvolgende_seeds_per_taak(self):
        r = self.c.post("/api/create", json={"profile": self.ace_model(), "style": "dub", "seed": 10, "batch": 3})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([q.seed for q in self.vanger.gevangen], [10, 12, 14])  # 2 versies per taak
        self.assertEqual(r.json()["batch"], ["t1", "t2", "t3"])

    def test_seed_tot_aan_de_grens_van_acestep(self):
        """Eindronde A4: ACE-Step kiest zelf seeds tot 2**32 - 1; het recept van zo'n nummer gaf fout 422."""
        top = 2**32 - 1
        r = self.c.post("/api/create", json={"profile": self.ace_model(), "style": "dub", "seed": top, "batch": 2})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([q.seed for q in self.vanger.gevangen], [top, 1])  # gaat rond over de top
        r = self.c.post("/api/create", json={"profile": self.ace_model(), "style": "dub", "seed": top + 1})
        self.assertEqual(r.status_code, 422)

    def test_batch_zonder_seed_geeft_toch_verschillende_taken(self):
        self.c.post("/api/create", json={"profile": self.ace_model(), "style": "dub", "batch": 2, "versions": 1})
        a, b = (q.seed for q in self.vanger.gevangen)
        self.assertEqual(b, a + 1)

    def test_een_taak_zonder_seed_blijft_willekeurig_zoals_vroeger(self):
        self.c.post("/api/create", json={"profile": self.ace_model(), "style": "dub"})
        self.assertIsNone(self.vanger.gevangen[0].seed)

    def test_yue2_batch(self):
        r = self.c.post("/api/create", json={"profile": "yue2", "style": "English, pop", "seed": 5, "versions": 2,
                                             "batch": 2, "lyrics": "[Verse]\nla la la\n"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([q.seeds for q in self.vanger.gevangen], [[5, 6], [7, 8]])

    def test_batch_heeft_grenzen(self):
        r = self.c.post("/api/create", json={"profile": self.ace_model(), "style": "dub", "batch": 21})
        self.assertEqual(r.status_code, 422)

    def test_onbekende_taak(self):
        for route in ("stop", "retry", "dismiss"):
            self.assertEqual(self.c.post(f"/api/jobs/bestaatniet/{route}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
