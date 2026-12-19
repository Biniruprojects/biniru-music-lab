"""Takenrij + modelwissel, zonder GPU (nep-motor).

  venv_rocm python -m unittest tests.test_jobs   (vanuit de studiomap)

Review 5 dec: (1) een mislukte modelwissel liet elke volgende taak eeuwig op "Loading models" wachten;
(2) de tijdsleer deelde door het GEVRAAGDE aantal versies en nam de lengte van de LAATSTE versie.
"""
import os
import shutil
import tempfile
import time
import unittest

import numpy as np
import soundfile as sf

from app import engine as engine_mod
from app.engine import Engine, Request, Version
from app.jobs import Job, JobRunner
from app.library import Library


def flac(path, seconds, sr=48000):
    x = 0.3 * np.sin(2 * np.pi * 440 * np.arange(int(seconds * sr)) / sr).astype("float32")
    sf.write(path, np.stack([x, x], axis=1), sr, format="FLAC")
    return path


class NepMotor:
    """Doet wat JobRunner van de echte motor gebruikt. Een wissel naar een profiel in `faalt` mislukt één keer,
    en laat dan ready=False achter, net als Engine.use_profile."""

    def __init__(self, faalt=(), lengtes=(3.0, 3.0)):
        self.ready, self.profile, self.decoder = True, "standard", "official"
        self.faalt = set(faalt)
        self.lengtes = lengtes
        self.wissels = []

    def use_profile(self, key, decoder="official", log=print):
        self.wissels.append(key)
        self.ready = False
        if key in self.faalt:
            self.faalt.discard(key)
            raise RuntimeError(f"music model did not load: nep-fout voor {key}")
        self.profile, self.decoder, self.ready = key, decoder, True
        return True

    def generate(self, req, out_dir, progress=None):
        if not self.ready:
            raise RuntimeError("models are not loaded yet")
        return [Version(path=flac(os.path.join(out_dir, f"v{i}.flac"), s), seed=i, seconds=0.0)
                for i, s in enumerate(self.lengtes[:req.versions])]


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_jobs_test_")
        self.lib = Library(os.path.join(self.tmp, "library"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def runner(self, motor):
        r = JobRunner(motor, self.lib)
        r.startup_done = True  # de opstartlading is voorbij (in de server zet _load_models dit)
        return r

    def wacht(self, job, seconden=10.0):
        eind = time.time() + seconden
        while job.state in ("queued", "running") and time.time() < eind:
            time.sleep(0.05)
        return job.state


class MislukteWisselTest(Basis):
    def test_volgende_taken_lopen_door_na_een_mislukte_wissel(self):
        motor = NepMotor(faalt={"xl"})
        r = self.runner(motor)
        a = r.submit(Request(profile="xl"), {"mode": "create"})
        self.assertEqual(self.wacht(a), "error")
        self.assertIn("did not load", a.error)
        # Vroeger: motor.ready bleef False en deze taak wachtte voor altijd op "Loading models".
        b = r.submit(Request(profile="standard"), {"mode": "create"})
        self.assertEqual(self.wacht(b), "done", f"vast op: {b.stage}")
        c = r.submit(Request(profile="xl"), {"mode": "create"})
        self.assertEqual(self.wacht(c), "done", f"vast op: {c.stage}")
        self.assertEqual(motor.wissels, ["xl", "standard", "xl"])

    def test_zelfde_profiel_herlaadt_na_mislukking(self):
        # Mislukt op het profiel dat al geladen stond: de taak mag niet op een half geladen motor draaien.
        motor = NepMotor(faalt={"standard"})
        motor.ready = False  # vorige poging liet de motor leeg achter
        r = self.runner(motor)
        a = r.submit(Request(profile="standard"), {"mode": "create"})
        self.assertEqual(self.wacht(a), "error")
        b = r.submit(Request(profile="standard"), {"mode": "create"})
        self.assertEqual(self.wacht(b), "done", f"vast op: {b.stage}")


class NepDiT:
    """Plaats van AceStepHandler: de eerste lading crasht halverwege (bv. geheugen vol), de tweede lukt."""
    pogingen: list = []

    def initialize_service(self, **kw):
        NepDiT.pogingen.append(kw["config_path"])
        if len(NepDiT.pogingen) == 1:
            raise RuntimeError("out of memory")
        return "ok", True


class NepLM:
    def initialize(self, **kw):
        return "ok", True

    def unload(self):
        pass


class EngineWisselTest(unittest.TestCase):
    """De echte Engine.use_profile + load_dit/load_lm, met ACE-Step's modelklassen vervangen (geen GPU)."""

    def setUp(self):
        self._oud = (engine_mod.profile_available, engine_mod.AceStepHandler, engine_mod.LLMHandler,
                     engine_mod.torch.cuda.is_available)
        engine_mod.profile_available = lambda key: True
        engine_mod.AceStepHandler, engine_mod.LLMHandler = NepDiT, NepLM
        engine_mod.torch.cuda.is_available = lambda: False  # geen GPU aanraken tijdens de toets
        NepDiT.pogingen = []

    def tearDown(self):
        (engine_mod.profile_available, engine_mod.AceStepHandler, engine_mod.LLMHandler,
         engine_mod.torch.cuda.is_available) = self._oud

    def test_mislukte_laadstap_laat_geen_half_model_achter(self):
        e = Engine()
        with self.assertRaises(RuntimeError):
            e.use_profile("xl")
        self.assertFalse(e.ready)
        self.assertIsNone(e.dit)  # vroeger bleef het half geladen model staan en leek het geladen
        self.assertIsNone(e.profile)
        self.assertTrue(e.use_profile("xl"))  # tweede poging laadt opnieuw i.p.v. het half model te gebruiken
        self.assertTrue(e.ready)
        self.assertEqual(e.profile, "xl")
        self.assertEqual(NepDiT.pogingen, ["acestep-v15-xl-turbo", "acestep-v15-xl-turbo"])

    def test_zelfde_profiel_na_mislukking_laadt_opnieuw(self):
        e = Engine()
        NepDiT.pogingen = ["al eens geprobeerd"]  # eerste lading lukt meteen
        self.assertTrue(e.use_profile("standard"))
        e.ready = False  # een latere wissel mislukte halverwege
        self.assertTrue(e.use_profile("standard"), "mag niet 'niets te doen' zeggen terwijl de motor niet klaar is")
        self.assertTrue(e.ready)


class TaalStapTest(Basis):
    """De taalstap (6 dec) heeft een eigen stuk in de balk en in de tijdsleer, vóór het plannen."""

    def test_plan_rekent_de_taalstap_mee_waar_nodig(self):
        r = self.runner(NepMotor())
        self.assertEqual(list(r._plan(Request(mode="create", lyrics="la")))[0], "lang")
        self.assertNotIn("lang", r._plan(Request(mode="create", lyrics="")))  # instrumentaal
        self.assertIn("lang", r._plan(Request(mode="remix", lyrics="la", source_path=None)))

    def test_ace_tekst_en_tijdsleer(self):
        from app.jobs import friendly_stage
        self.assertEqual(friendly_stage("Detecting the language"), "Detecting the language")
        r = self.runner(NepMotor())
        oud = r.timing.rates["xl:lang_s"]
        job = Job(id="x", kind="create")
        job.seg_done = {"lang": 2.0}
        r._learn(job, Request(profile="xl"), 100.0)
        self.assertAlmostEqual(r.timing.rates["xl:lang_s"], round(0.5 * oud + 0.5 * 2.0, 4), places=4)


class TijdsleerTest(Basis):
    def test_deelt_door_wat_er_echt_gemaakt_is(self):
        r = self.runner(NepMotor())
        oud = r.timing.rates["standard:codes"]
        job = Job(id="x", kind="create")
        job.seg_done = {"codes": 100.0}
        # 2 gevraagd, 1 versie van 100 s gemaakt -> 1,0 s per audioseconde (vroeger 0,5)
        r._learn(job, Request(profile="standard", versions=2), 100.0)
        self.assertAlmostEqual(r.timing.rates["standard:codes"], round(0.5 * oud + 0.5 * 1.0, 4), places=4)

    def test_worker_telt_alle_gemaakte_lengtes(self):
        # Bij Auto-lengte verschillen de versies (5 dec: 4:14 en 4:35). Vroeger: laatste lengte x gevraagd aantal.
        motor = NepMotor(lengtes=(3.0, 5.0))
        r = self.runner(motor)
        gezien = []
        r._learn = lambda job, req, sec: gezien.append(sec)
        j = r.submit(Request(profile="standard", versions=2), {"mode": "create"})
        self.assertEqual(self.wacht(j), "done")
        self.assertEqual(len(gezien), 1)
        self.assertAlmostEqual(gezien[0], 8.0, places=2)


if __name__ == "__main__":
    unittest.main()
