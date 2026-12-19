"""M5 (16 dec): het recept van een nummer en "More like this". Zonder GPU: de taken worden opgevangen, niet gemaakt.

  venv_rocm python -m unittest tests.test_recept   (vanuit de studiomap)
"""
import json
import os
import shutil
import tempfile
import unittest

import numpy as np
import soundfile as sf
from tests import TestClient

from app import cover, recipe, server
from app.jobs import Job
from tests.test_cover import ABC

TMP = tempfile.mkdtemp(prefix="ace_recept_")
SID = "d" * 16


def song(seconds=2.0):
    path = os.path.join(TMP, f"s{len(os.listdir(TMP))}.flac")
    x = 0.2 * np.sin(2 * np.pi * 220 * np.arange(int(seconds * 48000)) / 48000).astype("float32")
    sf.write(path, np.stack([x, x], axis=1), 48000, format="FLAC")
    return path


CREATE = {"mode": "create", "style": "dub, melodica", "lyrics": "", "instrumental": True, "bpm": 92,
          "keyscale": "A minor", "duration_req": 60, "use_lm": False, "rewrite_style": False, "lokr": None,
          "lokr_scale": 1.0, "profile": "standard", "decoder": "official", "seed": 501, "version": 2, "batch": "job1"}


class ReceptTest(unittest.TestCase):
    def test_tweede_versie_begint_een_seed_lager(self):
        self.assertEqual(recipe.first_seed(CREATE), 500)
        self.assertEqual(recipe.first_seed(dict(CREATE, version=1, seed=7)), 7)
        self.assertIsNone(recipe.first_seed(dict(CREATE, seed=None)))

    def test_aantal_versies_van_de_taak(self):
        broer = dict(CREATE, version=1, seed=500)
        self.assertEqual(recipe.job_versions(CREATE, [CREATE, broer]), 2)
        # de broer is gewist: versie 2 bewijst nog altijd dat de taak er 2 maakte
        self.assertEqual(recipe.job_versions(CREATE, [CREATE]), 2)
        alleen = dict(CREATE, version=1, batch="job2")
        self.assertEqual(recipe.job_versions(alleen, [alleen, broer]), 1)

    def test_recept_create_heeft_alles(self):
        r = recipe.recipe_of(CREATE, 2)
        self.assertEqual(r["mode"], "create")
        b = r["body"]
        self.assertEqual((b["style"], b["bpm"], b["keyscale"], b["duration"], b["use_lm"], b["seed"], b["versions"]),
                         ("dub, melodica", 92, "A minor", 60, False, 500, 2))

    def test_recept_remix_en_cover(self):
        remix = dict(CREATE, mode="remix", remix={"source": "Jolene", "entry_id": "e1", "source_id": None,
                                                    "start": 10, "end": 40, "keep": 0.3, "method": "morph"})
        b = recipe.recipe_of(remix)["body"]
        self.assertEqual((b["entry_id"], b["start"], b["end"], b["keep"], b["method"], b["source_caption"]),
                         ("e1", 10, 40, 0.3, "morph", ""))  # oudere nummers bewaarden de omschrijving niet
        cov = {"mode": "cover", "style": "trip-hop, 64 BPM", "lyrics": "x", "seed": 9, "version": 1,
               "cover": {"score_id": SID, "keep_chords": True, "entry_id": "e2"}}
        b = recipe.recipe_of(cov)["body"]
        self.assertEqual((b["score_id"], b["keep_chords"], b["entry_id"], b["seed"]), (SID, True, "e2", 9))

    def test_geimporteerd_nummer_heeft_geen_recept(self):
        self.assertIsNone(recipe.recipe_of({"mode": "import", "title": "Jolene"}))

    def test_taken_plannen(self):
        self.assertEqual(recipe.plan_jobs(3, 2), [2, 1])
        self.assertEqual(recipe.plan_jobs(4, 2), [2, 2])
        self.assertEqual(recipe.plan_jobs(3, 1), [1, 1, 1])
        self.assertEqual(recipe.plan_jobs(1, 2), [1])


class Vanger:
    def __init__(self):
        self.gevangen = []

    def __call__(self, req, meta):
        self.gevangen.append((req, meta))
        return Job(id=f"t{len(self.gevangen)}", kind="create")


class MeerZoalsDitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(server.app)
        cls._oud = (cover.available, server.loras.by_key)
        cover.available = lambda: True
        folder = os.path.join(server.runner.scores_root, SID)
        os.makedirs(folder, exist_ok=True)
        for f in ("score_melody.abc", "score_full.abc"):
            with open(os.path.join(folder, f), "w", encoding="utf-8") as fh:
                fh.write(ABC)
        with open(os.path.join(folder, "info.json"), "w", encoding="utf-8") as fh:
            json.dump(dict(cover.score_facts(ABC), score_id=SID, source="Song.mp3", duration=30.0), fh)

    @classmethod
    def tearDownClass(cls):
        cover.available, server.loras.by_key = cls._oud
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        self.vanger = Vanger()
        self._oud_submit = server.runner.submit
        server.runner.submit = self.vanger

    def tearDown(self):
        server.runner.submit = self._oud_submit
        server.loras.by_key = self._oud[1]

    def models(self, backend="ace", family=None):
        keys = [m["key"] for m in self.c.get("/api/status").json()["models"]
                if m["backend"] == backend and (family is None or m["family"] == family)]
        if not keys:
            self.skipTest(f"geen {backend} {family or ''}-model geïnstalleerd")
        return keys

    def add(self, meta):
        return server.library.add(song(), dict(meta))["id"]

    def test_recept_via_de_server(self):
        key = self.models()[0]
        eid = self.add(dict(CREATE, profile=key))
        r = self.c.get(f"/api/library/{eid}/recipe").json()
        self.assertEqual((r["mode"], r["body"]["seed"], r["body"]["versions"], r["body"]["profile"]),
                         ("create", 500, 2, key))
        self.assertEqual(self.c.get("/api/library/bestaatniet/recipe").status_code, 404)

    def test_nog_drie_met_nieuwe_seeds(self):
        key = self.models()[0]
        eid = self.add(dict(CREATE, profile=key))
        r = self.c.post(f"/api/library/{eid}/more", json={"count": 3})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["jobs"], ["t1", "t2"])
        (a, ma), (b, mb) = self.vanger.gevangen
        self.assertEqual((a.versions, b.versions), (2, 1))  # 3 = 2 + 1 op ACE-Step
        self.assertNotIn(500, (a.seed, b.seed))
        self.assertEqual((a.style, a.bpm, a.keyscale, a.duration, a.use_lm), ("dub, melodica", 92, "A minor", 60, False))
        self.assertEqual((ma["variant_of"], mb["variant_of"]), (eid, eid))

    def test_ander_model_laat_een_klank_vallen_die_niet_past(self):
        server.loras.by_key = lambda k: {"key": k, "label": "Testklank", "fits": ["2b"], "path": TMP}
        small = self.models(family="2b")[0]
        xl = self.models(family="xl")[0]
        eid = self.add(dict(CREATE, profile=small, lokr="testklank", lokr_scale=0.7))
        r = self.c.post(f"/api/library/{eid}/more", json={"count": 1, "profile": xl}).json()
        self.assertIn("Testklank", r["note"])
        req, meta = self.vanger.gevangen[0]
        self.assertEqual((req.profile, req.lokr, meta["profile"]), (xl, None, xl))

    def test_ace_naar_yue2_en_terug(self):
        self.models("yue2")
        key = self.models()[0]
        gezongen = dict(CREATE, profile=key, instrumental=False, lyrics="[Verse]\nla la la\nwe go home\n")
        r = self.c.post(f"/api/library/{self.add(gezongen)}/more", json={"count": 2, "profile": "yue2"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([len(q.seeds) for q, _ in self.vanger.gevangen], [1, 1])  # YuE2: 1 per taak
        self.assertEqual(self.vanger.gevangen[0][0].style, "dub, melodica, 92 BPM")
        # een instrumentaal nummer kan YuE2 niet zingen: dat zegt de server, er komt niets in de rij
        r = self.c.post(f"/api/library/{self.add(dict(CREATE, profile=key))}/more", json={"profile": "yue2"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(len(self.vanger.gevangen), 2)

    def test_cover_opnieuw(self):
        lyrics = cover.fit_lyrics(ABC, "the sun goes down again\nwe walk along the line\n")
        eid = self.add({"mode": "cover", "style": "English, dub, 92 BPM", "lyrics": lyrics, "profile": "yue2",
                        "seed": 40, "version": 1, "batch": "jobc",
                        "cover": {"source": "Song.mp3", "score_id": SID, "keep_chords": True}})
        r = self.c.post(f"/api/library/{eid}/more", json={"count": 2, "profile": "standard"})  # model telt niet
        self.assertEqual(r.status_code, 200, r.text)
        (a, ma), (b, _mb) = self.vanger.gevangen
        self.assertEqual((a.style, a.keep_chords, len(a.seeds)), ("English, dub, 92 BPM", True, 1))
        self.assertNotEqual(a.seeds, b.seeds)
        self.assertEqual(ma["variant_of"], eid)

    def test_geimporteerd_en_grenzen(self):
        eid = self.add({"mode": "import", "title": "Jolene", "style": "", "lyrics": ""})
        self.assertEqual(self.c.post(f"/api/library/{eid}/more", json={}).status_code, 400)
        self.assertEqual(self.c.get(f"/api/library/{eid}/recipe").status_code, 400)
        key = self.models()[0]
        eid = self.add(dict(CREATE, profile=key))
        self.assertEqual(self.c.post(f"/api/library/{eid}/more", json={"count": 9}).status_code, 422)
        self.assertEqual(self.vanger.gevangen, [])

    def test_triggerwoord_gaat_vooraan_en_de_bibliotheek_houdt_de_stijl_zonder(self):
        # 16 dec: "automatisch ingevuld … niet te wissen" + titel/genre zonder "roti-t3kn0"
        server.loras.by_key = lambda k: {"key": k, "label": "Techno", "fits": ["2b", "xl"], "path": TMP,
                                         "trigger": "roti-t3kn0"}
        key = self.models()[0]
        for stijl in ("driving techno, deep bass", "roti-t3kn0, driving techno, deep bass"):
            self.vanger.gevangen.clear()
            r = self.c.post("/api/create", json={"profile": key, "style": stijl, "lokr": "techno", "seed": 1})
            self.assertEqual(r.status_code, 200, r.text)
            req, meta = self.vanger.gevangen[0]
            self.assertEqual(req.style, "roti-t3kn0, driving techno, deep bass")  # nooit dubbel
            self.assertEqual((meta["style"], meta["trigger"]), ("driving techno, deep bass", "roti-t3kn0"))
        src = self.add({"mode": "import", "title": "Bron", "style": "", "lyrics": ""})
        self.c.post("/api/remix", json={"profile": key, "entry_id": src, "style": "dub", "lokr": "techno", "seed": 3})
        req, meta = self.vanger.gevangen[-1]
        self.assertEqual((req.style, meta["style"]), ("roti-t3kn0, dub", "dub"))
        h = self.c.get("/api/prompts").json()["history"]
        self.assertNotIn("roti-t3kn0", " ".join(x["style"] for x in h))
        # zonder klank: niets verandert
        self.vanger.gevangen.clear()
        self.c.post("/api/create", json={"profile": key, "style": "dub", "seed": 1})
        req, meta = self.vanger.gevangen[0]
        self.assertEqual((req.style, meta["style"], "trigger" in meta), ("dub", "dub", False))

    def test_remix_bewaart_de_omschrijving_van_het_origineel(self):
        key = self.models()[0]
        src = self.add({"mode": "import", "title": "Bron", "style": "", "lyrics": ""})
        r = self.c.post("/api/remix", json={"profile": key, "entry_id": src, "style": "dubstep", "keep": 0.4,
                                            "source_caption": "country, female vocal", "seed": 3})
        self.assertEqual(r.status_code, 200, r.text)
        meta = self.vanger.gevangen[0][1]
        self.assertEqual(meta["remix"]["source_caption"], "country, female vocal")
        self.assertNotIn("variant_of", meta)


if __name__ == "__main__":
    unittest.main()
