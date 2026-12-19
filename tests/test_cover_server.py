"""Cover-routes van de server, met een tijdelijke bibliotheek; er worden geen modellen geladen en er draait niets.

  venv_rocm python -m unittest tests.test_cover_server   (vanuit de studiomap)
"""
import io
import json
import os
import shutil
import tempfile
import unittest

import numpy as np
import soundfile as sf

TMP = tempfile.mkdtemp(prefix="ace_cover_server_")
os.environ["MUSICLAB_LIBRARY"] = os.path.join(TMP, "library")  # vóór de import van de server

from tests import TestClient  # noqa: E402

from app import cover, server  # noqa: E402
from tests.test_cover import ABC  # noqa: E402

SID = "b" * 16


def wav_bytes(seconds):
    buf = io.BytesIO()
    sf.write(buf, np.zeros((int(48000 * seconds), 2), dtype="float32"), 48000, format="WAV")
    return buf.getvalue()


class CoverRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(server.app)
        folder = os.path.join(server.runner.scores_root, SID)
        os.makedirs(folder, exist_ok=True)
        for f in ("score_melody.abc", "score_full.abc"):
            with open(os.path.join(folder, f), "w", encoding="utf-8") as fh:
                fh.write(ABC)
        with open(os.path.join(folder, "info.json"), "w", encoding="utf-8") as fh:
            json.dump(dict(cover.score_facts(ABC), score_id=SID, source="Song.mp3", duration=30.0), fh)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)

    def test_status_heeft_presets(self):
        s = self.c.get("/api/status").json()["cover"]
        self.assertEqual(len(s["presets"]), len(cover.PRESETS))
        self.assertEqual(s["max_seconds"], 360)

    def test_passen_dan_maken(self):
        eigen = "[Verse 1]\nthe sun goes down again\nwe walk along the line\n"
        r = self.c.post("/api/cover", json={"score_id": SID, "style": "English, dub", "lyrics": eigen})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Fit lyrics to the song", r.json()["detail"])
        fit = self.c.post("/api/cover/fit", json={"score_id": SID, "lyrics": eigen}).json()["lyrics"]
        self.assertTrue(cover.lyrics_fit_score(ABC, fit))
        r = self.c.post("/api/cover", json={"score_id": SID, "style": "English, dub", "lyrics": fit,
                                            "keep_chords": True, "seed": 5, "versions": 2})
        self.assertEqual(r.status_code, 200, r.text)
        job = server.runner.jobs[r.json()["id"]]
        self.assertEqual(job.kind, "cover")
        req = server.runner._work[job.id][0]  # M2: the line keeps (request, meta) per job
        self.assertEqual((req.style, req.keep_chords, req.seeds), ("English, dub, 92 BPM", True, [5, 6]))

    def test_zonder_stijl_of_onbekende_partituur(self):
        self.assertEqual(self.c.post("/api/cover", json={"score_id": SID, "style": " ", "lyrics": ""}).status_code,
                         400)
        self.assertEqual(self.c.post("/api/cover/fit", json={"score_id": "c" * 16, "lyrics": ""}).status_code, 404)
        self.assertEqual(self.c.post("/api/cover/fit", json={"score_id": "../x", "lyrics": ""}).status_code, 404)

    def test_lezen_geeft_een_taak_en_weigert_te_lang(self):
        kort = self.c.post("/api/source", files={"file": ("kort.wav", wav_bytes(5), "audio/wav")}).json()
        r = self.c.post("/api/cover/read", json={"source_id": kort["source_id"]}).json()
        self.assertEqual(r["job"]["kind"], "read")
        lang = self.c.post("/api/source", files={"file": ("lang.wav", wav_bytes(370), "audio/wav")}).json()
        r = self.c.post("/api/cover/read", json={"source_id": lang["source_id"]})
        self.assertEqual(r.status_code, 400)
        self.assertIn("From and To", r.json()["detail"])
        r = self.c.post("/api/cover/read", json={"source_id": lang["source_id"], "start": 0, "end": 300}).json()
        self.assertEqual(r["job"]["kind"], "read")


if __name__ == "__main__":
    unittest.main()
