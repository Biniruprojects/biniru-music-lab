"""M8b (17 dec): de benchmark. Cijfers per taak en per model, oude nummers apart, de vaste opdracht, en dat een
benchmarktaak niets in de bibliotheek achterlaat. Zonder GPU (nep-model, nep-monitor).

  venv_rocm python -m unittest tests.test_bench   (vanuit de studiomap)
"""
import os
import shutil
import tempfile
import time
import unittest
from dataclasses import dataclass
from types import SimpleNamespace
from unittest import mock

import numpy as np
import soundfile as sf

from app import bench
from app.backends.base import Backend
from app.backends.yue2 import YuE2Backend
from app.jobs import JobRunner
from app.library import Library


def rij(**kw):
    r = {"model": "xl", "mode": "create", "audio_s": 60.0, "seconds": 50.0, "gen_s": 48.0, "steps": {}, "cold": False,
         "hw": {"vram_studio_gb": 12.4, "temp_hotspot": 70, "energy_wh": 1.8}}
    r.update(kw)
    return r


class CijfersTest(unittest.TestCase):
    def test_een_taak(self):
        s = bench.score(rij())
        self.assertEqual(s["s_per_min"], 48)
        self.assertEqual(s["realtime"], 1.25)        # 60 / 48
        self.assertEqual(s["wh_per_min"], 1.8)
        self.assertIsNone(s["start_s"])              # warm: geen koude start
        k = bench.score(rij(cold=True, seconds=80.0, audio_s=30.0, gen_s=24.0, hw={"energy_wh": 0.45}))
        self.assertEqual(k["s_per_min"], 48)         # per minuut muziek, ook bij 30 s
        self.assertEqual(k["start_s"], 56.0)         # 80 − 24: wat het laden erbij deed
        self.assertEqual(k["wh_per_min"], 0.9)

    def test_regel_van_voor_gen_s(self):
        r = rij(gen_s=None, seconds=75.0, steps={"load": 25.0, "codes": 30.0})  # M8a-regels hadden geen gen_s
        self.assertEqual(bench.generation(r), 50.0)

    def test_niets_verzonnen(self):
        s = bench.score(rij(hw={}, audio_s=0))
        for k in ("s_per_min", "realtime", "wh_per_min", "vram_gb", "temp"):
            self.assertIsNone(s[k])

    def test_samenvatting_per_model_en_modus(self):
        rows = [rij(gen_s=48.0), rij(gen_s=52.0, hw={"vram_studio_gb": 13.1, "temp_hotspot": 66}),
                rij(gen_s=50.0, cold=True, seconds=80.0), rij(mode="remix", gen_s=30.0),
                rij(model="standard", gen_s=15.0, hw={})]
        older = [{"model": "xl", "mode": "create", "gen_s": 100.0, "audio_s": 120.0},
                 {"model": "yue2", "mode": "cover", "gen_s": 50.0, "audio_s": 60.0}]
        g = {(x["model"], x["mode"]): x for x in bench.summary(rows, older)}
        xl = g[("xl", "create")]
        self.assertEqual(xl["jobs"], 3)
        self.assertEqual(xl["s_per_min"], 50)        # mediaan van 48, 52, 50
        self.assertEqual(xl["vram_gb"], 13.1)        # het hoogste, niet het gemiddelde
        self.assertEqual(xl["temp"], 70)
        self.assertEqual(xl["start_s"], 30)          # alleen de koude taak
        self.assertEqual((xl["older"], xl["older_s_per_min"]), (1, 50))  # apart, niet gemengd
        self.assertEqual(g[("xl", "remix")]["jobs"], 1)
        self.assertIsNone(g[("standard", "create")]["vram_gb"])
        yue = g[("yue2", "cover")]
        self.assertEqual((yue["jobs"], yue["s_per_min"], yue["older"]), (0, None, 1))

    def test_nieuwste_run(self):
        rows = [rij(benchmark={"run": "a", "version": 1}, model="standard"), rij(),
                rij(benchmark={"run": "b", "version": 1}, model="standard", system={"gpu": "RX 9070"}),
                rij(benchmark={"run": "b", "version": 1}, model="xl")]
        r = bench.latest_run(rows)
        self.assertEqual(r["run"], "b")
        self.assertEqual([s["model"] for s in r["scores"]], ["standard", "xl"])
        self.assertEqual(bench.latest_run([rij()]), {})

    def test_vaste_opdracht(self):
        p = bench.PRESET
        self.assertEqual((p["version"], p["seed"], p["duration"], p["versions"]), (2, 42, 120, 1))  # v2: 2 minuten
        self.assertTrue(p["style"].startswith("English"))  # YuE2 wil de taal vooraan
        from app import cover
        self.assertEqual(len(cover.lyric_lines(p["lyrics"])), 8)  # YuE2: ±12,5 s per regel → ±2 minuten
        self.assertEqual(bench.WARMUP_SECONDS, 10)

    def test_videogeheugen_in_drieen_en_kaart_vol(self):
        # Een echte XL-run van 17 dec: kaart 15,47 van 15,9 GB, studio 14,05
        s = bench.score(rij(hw={"vram_studio_gb": 14.05, "vram_card_gb": 15.47}, system={"vram_gb": 15.9}))
        self.assertEqual((s["vram_gb"], s["vram_other_gb"], s["vram_card_gb"]), (14.05, 1.42, 15.47))  # uit de pieken
        self.assertTrue(s["pressure"])                     # 97 % ≥ 95 %
        s = bench.score(rij(hw={"vram_studio_gb": 10.5, "vram_card_gb": 11.9, "vram_others_gb": 1.3},
                            system={"vram_gb": 15.9}))
        self.assertEqual(s["vram_other_gb"], 1.3)          # gemeten op hetzelfde moment: dat getal wint
        self.assertFalse(s["pressure"])
        self.assertFalse(bench.score(rij(hw={"vram_card_gb": 15.8}))["pressure"])  # zonder kaarttotaal: niets beweren

    def test_gemiddelde_met_spreiding(self):
        a = bench.score(rij(gen_s=40.0, audio_s=120.0, hw={"vram_studio_gb": 14.0, "vram_card_gb": 15.5},
                            system={"vram_gb": 15.9}, cold=True, seconds=78.0))
        b = bench.score(rij(gen_s=32.0, audio_s=120.0, hw={"vram_studio_gb": 14.1, "vram_card_gb": 14.9},
                            system={"vram_gb": 15.9}))
        m = bench.per_model([a, b])
        self.assertEqual((m["runs"], m["times"], m["s_per_min"], m["spread"]), (2, [20, 16], 18, 2.0))  # niet de snelste
        self.assertEqual(m["realtime"], 3.33)
        self.assertEqual(m["start_s"], 38.0)               # van de koude run
        self.assertEqual((m["vram_gb"], m["vram_card_gb"], m["pressure"]), (14.1, 15.5, 1))
        self.assertIsNone(bench.per_model([a])["spread"])  # één run: geen spreiding

    def test_run_per_model_samengevoegd(self):
        rows = [rij(benchmark={"run": "c", "version": 2, "runs": 2, "i": 1}, model="xl", gen_s=40.0, audio_s=120.0),
                rij(benchmark={"run": "c", "version": 2, "runs": 2, "i": 2}, model="xl", gen_s=32.0, audio_s=120.0),
                rij(benchmark={"run": "c", "version": 2, "runs": 2, "i": 1}, model="yue2", gen_s=90.0, audio_s=90.0)]
        r = bench.latest_run(rows)
        self.assertEqual(r["runs"], 2)
        self.assertEqual([(s["model"], s["runs"], s["s_per_min"]) for s in r["scores"]], [("xl", 2, 18), ("yue2", 1, 60)])

    def test_lengte_hoort_bij_de_run(self):
        oud = bench.latest_run([rij(benchmark={"run": "a", "version": 1})])
        self.assertEqual(oud["duration"], 30)       # v1-regels hadden geen lengte: v1 was 30 s
        nieuw = bench.latest_run([rij(benchmark={"run": "b", "version": 2, "duration": 120})])
        self.assertEqual(nieuw["duration"], 120)

    def test_generatietijd_per_model(self):
        self.assertEqual(Backend.generation_seconds([120.0, 120.0]), 120.0)  # ACE: elke versie = de hele taak
        self.assertEqual(YuE2Backend.generation_seconds([60.0, 55.0]), 115.0)  # YuE2: per versie
        self.assertTrue(YuE2Backend.loads_every_job)
        self.assertFalse(Backend.loads_every_job)


# ------------------------------------------------------------------------------------------------ de runner
@dataclass
class NepVerzoek:
    versies: int = 1


class NepModel(Backend):
    key = "nep"
    request_types = (NepVerzoek,)
    loads_every_job = False

    def cards(self):
        return []

    def owns(self, req):
        return isinstance(req, NepVerzoek)

    def kind(self, req):
        return "create"

    def uses_gpu(self, req):
        return False

    def run(self, job, req, tmp):
        out = []
        for i in range(req.versies):
            path = os.path.join(tmp, f"v{i}.flac")
            sf.write(path, np.zeros((48000 * 30, 2), dtype="float32"), 48000, format="FLAC")
            out.append((path, {"seed": 42 + i, "gen_seconds": 12.0}))
        return out


class NepGpu(NepModel):
    def uses_gpu(self, req):
        return True


class NepYue(NepModel):
    loads_every_job = True

    def uses_gpu(self, req):
        return True

    @staticmethod
    def generation_seconds(g):
        return sum(g)


class NepMonitor:
    job = None

    def job_start(self, job_id):
        self.job = job_id

    def job_end(self):
        self.job = None
        return {"vram_studio_gb": 8.6, "energy_wh": 0.4}

    def latest(self):
        return {}

    def info(self):
        return {"gpu": "AMD Radeon RX 9070"}


class RunnerTest(unittest.TestCase):
    def maak(self, model):
        self.root = tempfile.mkdtemp(prefix="ace_m8b_lib_")
        self.addCleanup(shutil.rmtree, self.root, True)
        r = JobRunner(engine=None, library=Library(self.root), backends=[model], monitor=NepMonitor())
        r.startup_done = True
        return r

    def wacht(self, job):
        for _ in range(500):
            if job.state in ("done", "error", "stopped"):
                return
            time.sleep(0.02)
        self.fail("taak liep niet af")

    def test_benchmark_niet_in_de_bibliotheek(self):
        r = self.maak(NepModel())
        job = r.submit(NepVerzoek(), {"mode": "create", "profile": "xl", "title": "Benchmark · XL",
                                      "benchmark": {"run": "20261217-120000", "version": 1}})
        self.wacht(job)
        self.assertEqual(job.state, "done")
        self.assertEqual(job.entries, [])
        self.assertEqual(r.library.list(), [])
        self.assertEqual([d for d in os.listdir(self.root) if d.startswith("ace_job_")], [])  # bestanden weg
        row = bench.rows(self.root)[0]
        self.assertEqual(row["benchmark"]["run"], "20261217-120000")
        self.assertEqual((row["versions"], row["audio_s"], row["gen_s"]), (1, 30.0, 12.0))
        self.assertEqual(bench.latest_run(bench.rows(self.root))["scores"][0]["s_per_min"], 24)

    def test_gewone_taak_twee_versies(self):
        r = self.maak(NepModel())
        job = r.submit(NepVerzoek(versies=2), {"mode": "create", "profile": "xl"})
        self.wacht(job)
        self.assertEqual(len(job.entries), 2)
        row = bench.rows(self.root)[0]
        self.assertEqual((row["versions"], row["audio_s"], row["gen_s"]), (2, 60.0, 12.0))  # ACE: niet optellen
        self.assertNotIn("benchmark", row)
        self.assertFalse(row["cold"])

    def test_yue2_altijd_koud(self):
        r = self.maak(NepYue())
        job = r.submit(NepVerzoek(versies=2), {"mode": "create", "profile": "yue2"})
        self.wacht(job)
        row = bench.rows(self.root)[0]
        self.assertTrue(row["cold"])
        self.assertEqual(row["gen_s"], 24.0)           # YuE2: per versie, dus opgeteld
        self.assertFalse(r.warmed)                     # zijn eigen proces warmt de studio niet op

    def test_opwarmen_telt_niet_mee(self):
        r = self.maak(NepGpu())
        self.assertFalse(r.warmed)
        w = r.submit(NepVerzoek(), {"mode": "create", "profile": "standard", "title": "Benchmark · warming up",
                                    "benchmark": {"run": "r1", "version": 2, "warmup": True}})
        self.wacht(w)
        self.assertEqual(w.state, "done")
        self.assertEqual(bench.rows(self.root), [])   # niet in het logboek
        self.assertEqual(r.library.list(), [])        # en niet in de bibliotheek
        self.assertTrue(r.warmed)                     # maar de studio is nu wel opgewarmd

    def test_gewone_taak_warmt_op(self):
        r = self.maak(NepGpu())
        self.wacht(r.submit(NepVerzoek(), {"mode": "create", "profile": "xl"}))
        self.assertTrue(r.warmed)


# ------------------------------------------------------------------------------------------------ de server
@dataclass
class NepRequest:
    duration: float = 120.0


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests import TestClient
        from app import server
        cls.server = server
        cls.c = TestClient(server.app)

    def kaart(self, key, backend="ace"):
        return SimpleNamespace(key=key, label=key.upper(), backend=backend, available=True,
                               modes={"create": SimpleNamespace(ok=True)})

    def start(self, models, warmed, profile="xl", runs=1):
        kaarten = [self.kaart("standard"), self.kaart("yue2", "yue2"), self.kaart("xl")]
        gezien = []

        def nep(req, meta):
            gezien.append((meta["profile"], meta["benchmark"], meta["title"], req.duration))
            return SimpleNamespace(id=f"j{len(gezien)}")
        with mock.patch.object(self.server, "_bench_models", return_value=kaarten), \
                mock.patch.object(self.server, "_bench_request", return_value=NepRequest()), \
                mock.patch.object(self.server.runner, "submit", side_effect=nep), \
                mock.patch.object(self.server.runner, "warmed", warmed), \
                mock.patch.object(self.server.engine, "profile", profile):
            r = self.c.post("/api/bench/run", json={"models": models, **({"runs": runs} if runs else {})})
        return r, gezien

    def test_run_volgorde_en_controle(self):
        r, gezien = self.start(["yue2", "standard", "xl"], warmed=True)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["order"], ["xl", "standard", "yue2"])  # geladen eerst, YuE2 laatst
        self.assertEqual(gezien[0][0], "xl")
        self.assertEqual(gezien[0][1], {"run": r.json()["run"], "version": 2, "duration": 120, "runs": 1, "i": 1})
        self.assertEqual(gezien[0][2], "Benchmark · XL")
        self.assertEqual(len(gezien), 3)                                 # opgewarmd: geen opwarmtaak
        fout, _ = self.start(["xl_base"], warmed=True)
        self.assertEqual(fout.status_code, 400)
        leeg, _ = self.start([], warmed=True)
        self.assertEqual(leeg.status_code, 422)

    def test_koude_studio_warmt_eerst_op(self):
        r, gezien = self.start(["yue2", "standard", "xl"], warmed=False)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(gezien), 4)
        model, b, titel, duur = gezien[0]
        self.assertEqual((model, b["warmup"], duur), ("xl", True, 10))  # het eerste model, 10 s, niet geteld
        self.assertIn("not counted", titel)
        self.assertEqual([g[0] for g in gezien[1:]], ["xl", "standard", "yue2"])

    def test_alleen_yue2_geen_opwarming(self):
        r, gezien = self.start(["yue2"], warmed=False)
        self.assertEqual([g[0] for g in gezien], ["yue2"])  # YuE2 start altijd een eigen proces

    def test_twee_runs_per_model(self):
        r, gezien = self.start(["standard", "xl"], warmed=True, runs=None)  # niets gevraagd = 2 (standaard)
        self.assertEqual(r.json()["runs"], 2)
        self.assertEqual([g[0] for g in gezien], ["xl", "xl", "standard", "standard"])  # per model na elkaar
        self.assertEqual([g[2] for g in gezien[:2]], ["Benchmark · XL (1 of 2)", "Benchmark · XL (2 of 2)"])
        self.assertEqual([g[1]["i"] for g in gezien], [1, 2, 1, 2])
        te_veel, _ = self.start(["xl"], warmed=True, runs=4)
        self.assertEqual(te_veel.status_code, 422)

    def test_oude_nummers_per_taak(self):
        lijst = [{"id": "a0", "batch": "b1", "profile": "xl", "mode": "create", "gen_seconds": 120.0, "duration": 60.0},
                 {"id": "a1", "batch": "b1", "profile": "xl", "mode": "create", "gen_seconds": 120.0, "duration": 60.0},
                 {"id": "c0", "batch": "b2", "profile": "yue2", "mode": "cover", "gen_seconds": 50.0, "duration": 100.0},
                 {"id": "c1", "batch": "b2", "profile": "yue2", "mode": "cover", "gen_seconds": 55.0, "duration": 100.0},
                 {"id": "m0", "batch": "b3", "profile": "xl", "mode": "create", "gen_seconds": 9.0, "duration": 30.0,
                  "hw": {"vram_studio_gb": 9}},                         # gemeten: telt bij de metingen, niet hier
                 {"id": "e0", "batch": None, "profile": "xl", "mode": "edit", "duration": 30.0},  # bewerking: geen tijd
                 {"id": "i0", "batch": "b4", "profile": "xl", "mode": "create", "gen_seconds": 40.0, "duration": 30.0}]
        with mock.patch.object(self.server.library, "list", return_value=lijst):
            oud = {(o["model"], o["mode"]): o for o in self.server._older_jobs({"b4"})}
        self.assertEqual(oud[("xl", "create")]["gen_s"], 120.0)   # ACE: niet optellen
        self.assertEqual(oud[("xl", "create")]["audio_s"], 120.0)
        self.assertEqual(oud[("yue2", "cover")]["gen_s"], 105.0)  # YuE2: optellen
        self.assertEqual(len(oud), 2)                               # b3 gemeten, b4 in het logboek, edit zonder tijd

    def test_bench_pagina_leeg(self):
        with mock.patch.object(self.server, "_bench_models", return_value=[]):
            d = self.c.get("/api/bench").json()
        self.assertEqual(d["preset"]["version"], 2)
        self.assertEqual(d["models"], [])
        self.assertIn("labels", d)
        self.assertEqual(d["warmup_s"], 0)  # geen model in de studio: niets om op te warmen


if __name__ == "__main__":
    unittest.main()
