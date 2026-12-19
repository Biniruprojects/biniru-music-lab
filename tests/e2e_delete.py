"""Verwijderen via de echte server terwijl een speler het nummer open heeft. Geen modellen, geen GPU.

  venv_rocm python -m unittest tests.e2e_delete   (vanuit de studiomap, ±20 s)

Start de server op poort 7871 met een TIJDELIJKE bibliotheek. Nagebootst op 6 dec: de speler pauzeert = de server
houdt audio.flac open; Delete gaf toen 500, liet het nummer staan en zette een volledige kopie in _trash.
"""
import http.client
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

import numpy as np
import soundfile as sf

from app.library import Library

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 7871


def vraag(method, path, timeout=30):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    c.request(method, path)
    r = c.getresponse()
    body = r.read().decode("utf-8", "replace")
    c.close()
    return r.status, body


class VerwijderTijdensAfspelenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="ace_e2e_delete_")
        cls.libdir = os.path.join(cls.tmp, "library")
        cls.lib = Library(cls.libdir)
        env = dict(os.environ, MUSICLAB_LIBRARY=cls.libdir)
        cls.server = subprocess.Popen(
            [sys.executable, "-c", f"import sys; sys.path.insert(0, r'{PROJECT}'); import uvicorn; "
                                   f"from app.server import app; uvicorn.run(app, host='127.0.0.1', port={PORT}, "
                                   f"log_level='warning')"],
            env=env, cwd=cls.tmp, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(240):
            try:
                vraag("GET", "/api/library", timeout=2)
                return
            except OSError:
                time.sleep(0.5)
        raise RuntimeError("server kwam niet op")

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait(timeout=30)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def nummer(self):
        ruis = (np.random.default_rng(1).standard_normal((48000 * 60, 2)) * 0.2).astype("float32")  # ±10 MB
        pad = os.path.join(self.tmp, "gen.flac")
        sf.write(pad, ruis, 48000, format="FLAC")
        return self.lib.add(pad, {"mode": "create", "style": "proef"})["id"]

    def speler_op_pauze(self, eid):
        speler = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
        speler.request("GET", f"/api/library/{eid}/audio")
        speler.getresponse().read(64 * 1024)
        time.sleep(0.5)
        return speler

    def test_open_in_de_speler_geeft_een_duidelijke_fout_en_geen_kopie(self):
        eid = self.nummer()
        speler = self.speler_op_pauze(eid)
        try:
            t = time.time()
            status, body = vraag("DELETE", f"/api/library/{eid}")
            self.assertEqual(status, 409, body)          # vroeger 500
            self.assertIn("still open", body)
            self.assertLess(time.time() - t, 10)
            self.assertTrue(os.path.isdir(os.path.join(self.libdir, eid)))
            self.assertFalse(os.path.exists(os.path.join(self.libdir, "_trash", eid)))  # vroeger volledige kopie
        finally:
            speler.close()

    def test_speler_loslaten_en_meteen_verwijderen_lukt(self):
        # Zoals de pagina nu doet: eerst de stroom sluiten, dan meteen Delete, zonder pauze ertussen.
        eid = self.nummer()
        self.speler_op_pauze(eid).close()
        status, body = vraag("DELETE", f"/api/library/{eid}")
        self.assertEqual(status, 200, body)
        self.assertFalse(os.path.exists(os.path.join(self.libdir, eid)))
        self.assertEqual(sorted(os.listdir(os.path.join(self.libdir, "_trash", eid))), ["audio.flac", "meta.json"])


if __name__ == "__main__":
    unittest.main()
