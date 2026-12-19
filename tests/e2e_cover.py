"""Eindtest Cover-tab via de echte server en de echte SheetSage2 + YuE2 (yue_home). CPU + GPU, ±3-5 min.

  venv_rocm python -m unittest tests.e2e_cover   (vanuit de studiomap; de studio zelf NIET tegelijk)
  set MUSICLAB_TEST_SONG=<een mp3 van jezelf, minstens 31 s>

Server op poort 7871 met een TIJDELIJKE bibliotheek en zonder ACE-modellen. Leest 31 s van MUSICLAB_TEST_SONG
(alleen gelezen), verdeelt eigen Engelse testregels, maakt 1 cover.
"""
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 7871
BRON = os.environ.get("MUSICLAB_TEST_SONG", "")  # een eigen mp3 om te remixen (wordt alleen gelezen)
TEKST = ("[Verse]\nThe city lights are fading slow\nI walk the road I used to know\n"
         "[Chorus]\nCarry me home before the morning\nCarry me home")


def vraag(method, path, body=None, headers=None, timeout=60):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    data = json.dumps(body).encode() if isinstance(body, dict) else body
    h = {"Content-Type": "application/json"} if isinstance(body, dict) else (headers or {})
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    out = r.read().decode("utf-8", "replace")
    c.close()
    return r.status, (json.loads(out) if out.startswith(("{", "[")) else out)


def upload(pad):
    grens = uuid.uuid4().hex
    with open(pad, "rb") as f:
        inhoud = f.read()
    body = (f"--{grens}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"bron.mp3\"\r\n"
            f"Content-Type: audio/mpeg\r\n\r\n").encode() + inhoud + f"\r\n--{grens}--\r\n".encode()
    return vraag("POST", "/api/source", body, {"Content-Type": f"multipart/form-data; boundary={grens}"})


def wacht_op(job_id, limiet):
    eind = time.time() + limiet
    while time.time() < eind:
        _, j = vraag("GET", f"/api/jobs/{job_id}")
        if j["state"] in ("done", "error"):
            return j
        time.sleep(2)
    raise TimeoutError(job_id)


@unittest.skipUnless(os.path.isfile(BRON), "MUSICLAB_TEST_SONG ontbreekt")
class CoverEindTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="ace_e2e_cover_")
        env = dict(os.environ, MUSICLAB_LIBRARY=os.path.join(cls.tmp, "library"))
        code = (f"import sys; sys.path.insert(0, r'{PROJECT}'); import uvicorn; from app import server; "
                f"server.runner.startup_done = True; "  # geen ACE-modellen nodig voor covers
                f"uvicorn.run(server.app, host='127.0.0.1', port={PORT}, log_level='warning')")
        cls.log = open(os.path.join(cls.tmp, "server.log"), "w", encoding="utf-8")
        cls.server = subprocess.Popen([sys.executable, "-c", code], env=env, cwd=cls.tmp,
                                      stdout=subprocess.DEVNULL, stderr=cls.log)
        for _ in range(240):
            try:
                vraag("GET", "/api/status", timeout=2)
                return
            except OSError:
                time.sleep(0.5)
        raise RuntimeError("server kwam niet op")

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait(timeout=30)
        cls.log.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_lezen_passen_maken(self):
        _, s = vraag("GET", "/api/status")
        self.assertTrue(s["cover"]["available"])
        st, src = upload(BRON)
        self.assertEqual(st, 200, src)
        deel = {"source_id": src["source_id"], "start": 9, "end": 40}
        t = time.time()
        st, r = vraag("POST", "/api/cover/read", deel)
        self.assertEqual(st, 200, r)
        job = wacht_op(r["job"]["id"], 900)
        self.assertEqual(job["state"], "done", job.get("error"))
        score = job["result"]
        print(f"\nlezen: {time.time() - t:.0f} s | {score['key']} {score['bpm']} BPM | "
              f"{[(x['name'], x['notes']) for x in score['sections']]}", flush=True)
        st, r = vraag("POST", "/api/cover/read", deel)  # tweede keer: meteen, uit het geheugen
        self.assertEqual(r["score"]["score_id"], score["score_id"])

        _, fit = vraag("POST", "/api/cover/fit", {"score_id": score["score_id"], "lyrics": TEKST})
        t = time.time()
        st, job = vraag("POST", "/api/cover", {"score_id": score["score_id"], "style": "English, acoustic folk, "
                                               "fingerpicked guitar, soft female vocal", "lyrics": fit["lyrics"],
                                               "seed": 42, "versions": 1, **deel})
        self.assertEqual(st, 200, job)
        job = wacht_op(job["id"], 900)
        self.assertEqual(job["state"], "done", job.get("error"))
        _, lib = vraag("GET", "/api/library")
        m = lib[0]
        print(f"cover: {time.time() - t:.0f} s | {m['duration']} s audio | {m['title']} | {m['style']}", flush=True)
        self.assertEqual(m["mode"], "cover")
        self.assertAlmostEqual(m["duration"], 31, delta=6)
        self.assertTrue(m["style"].endswith("BPM"))


if __name__ == "__main__":
    unittest.main()
