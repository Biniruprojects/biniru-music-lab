"""M7 (17 dec): de audiotools — meten (LUFS, piek, BPM, toonsoort, stilte) en bewerken (knippen, faden, luidheid).
Met signalen waarvan we het antwoord kennen; de LUFS ook tegen ffmpeg's eigen meter.

  venv_rocm python -m unittest tests.test_audiotools   (vanuit de studiomap)
IJking op echte nummers (17 dec, alleen gelezen): LUFS max 0,1 LU van ffmpeg over 30 nummers · BPM 8/9 exact, 9/9 met
dubbel/half · toonsoort 6/6 gelijk aan librosa op de muziekbedden, 6/9 gelijk aan de gevraagde toonsoort.
"""
import math
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from urllib.parse import unquote

import numpy as np
import soundfile as sf

from app import audiotools as at

SR = 48000
TMP = tempfile.mkdtemp(prefix="ace_audiotools_")


def tone(freq, seconds, amp=0.3, sr=SR):
    t = np.arange(int(seconds * sr)) / sr
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def stereo(x):
    return np.stack([x, x], axis=1)


def chord(midis, seconds, amp=0.12):
    x = sum(tone(440 * 2 ** ((m - 69) / 12), seconds, amp) for m in midis)
    # a few overtones, as real instruments have
    x += sum(tone(440 * 2 ** ((m - 69) / 12) * 2, seconds, amp * 0.4) for m in midis)
    x += sum(tone(440 * 2 ** ((m - 69) / 12) * 3, seconds, amp * 0.2) for m in midis)
    return x


def clicks(bpm, seconds, sr=SR):
    x = np.zeros(int(seconds * sr), np.float32)
    burst = (np.random.default_rng(1).standard_normal(int(0.02 * sr)) * np.exp(-np.arange(int(0.02 * sr)) / 150)).astype(np.float32)
    step = 60 / bpm
    t = 0.0
    while t < seconds - 0.03:
        i = int(t * sr)
        x[i:i + len(burst)] += 0.6 * burst
        t += step
    return x


class LuidheidTest(unittest.TestCase):
    def test_zelfde_als_ffmpeg(self):
        rng = np.random.default_rng(7)
        x = stereo(np.convolve(rng.standard_normal(SR * 6), np.ones(8) / 8, mode="same").astype(np.float32) * 0.2)
        x[:, 1] *= 0.6
        x[SR * 2:SR * 3] *= 0.1                                   # een stil stuk: de gates moeten meedoen
        pad = os.path.join(TMP, "ruis.wav")
        sf.write(pad, x, SR, subtype="FLOAT")
        uit = subprocess.run(["ffmpeg", "-nostats", "-i", pad, "-af", "ebur128", "-f", "null", "-"],
                             capture_output=True, text=True).stderr
        ff = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", uit)[-1])
        self.assertAlmostEqual(at.loudness(x, SR), ff, delta=0.2)

    def test_stilte_en_te_kort(self):
        self.assertEqual(at.loudness(np.zeros((SR, 2), np.float32), SR), float("-inf"))
        self.assertEqual(at.loudness(np.ones((100, 2), np.float32), SR), float("-inf"))

    def test_piek(self):
        self.assertAlmostEqual(at.peak_db(stereo(tone(440, 1, 0.5))), 20 * math.log10(0.5), delta=0.01)


class TempoToonTest(unittest.TestCase):
    def test_tempo_van_een_kliktrack(self):
        for bpm in (90, 120, 128, 140):
            with self.subTest(bpm=bpm):
                self.assertAlmostEqual(at.tempo(stereo(clicks(bpm, 20)), SR), bpm, delta=1.5)

    def test_geen_puls(self):
        self.assertIsNone(at.tempo(stereo(np.zeros(SR * 5, np.float32)), SR))

    def test_toonsoort(self):
        # A klein: i - iv - V (E majeur, met G#) - i  ·  D groot: I - IV - V - I
        a_mineur = np.concatenate([chord(c, 2.0) for c in ([57, 60, 64], [62, 65, 69], [64, 68, 71], [57, 60, 64])])
        d_majeur = np.concatenate([chord(c, 2.0) for c in ([62, 66, 69], [67, 71, 74], [69, 73, 76], [62, 66, 69])])
        self.assertEqual(at.key(stereo(a_mineur), SR)[0], "A minor")
        self.assertEqual(at.key(stereo(d_majeur), SR)[0], "D major")

    def test_toonsoort_niet_op_de_boventoon(self):
        """17 dec: met lineaire bakjes won de 3e boventoon (D -> A). Eén lage D-mineur-drieklank met sterke
        boventonen moet D minor blijven."""
        x = np.concatenate([chord([50, 53, 57], 3.0), chord([55, 58, 62], 1.5), chord([57, 61, 64], 1.5),
                            chord([50, 53, 57], 3.0)])
        self.assertEqual(at.key(stereo(x), SR)[0], "D minor")


class StilteTest(unittest.TestCase):
    def test_begin_einde_en_gat(self):
        x = np.concatenate([np.zeros(SR), tone(440, 3), np.zeros(2 * SR), tone(440, 2), np.zeros(SR // 2)])
        start, end, gaps = at.silences(stereo(x.astype(np.float32)), SR)
        self.assertAlmostEqual(start, 1.0, delta=0.05)
        self.assertAlmostEqual(end, 8.0, delta=0.06)
        self.assertEqual(len(gaps), 1)
        self.assertAlmostEqual(gaps[0][0], 4.0, delta=0.06)
        self.assertAlmostEqual(gaps[0][1], 6.0, delta=0.06)

    def test_korte_pauze_telt_niet(self):
        x = np.concatenate([tone(440, 2), np.zeros(SR // 2), tone(440, 2)])
        self.assertEqual(at.silences(stereo(x.astype(np.float32)), SR)[2], [])


class BewerkenTest(unittest.TestCase):
    def setUp(self):
        self.src = os.path.join(TMP, "lied.flac")
        x = np.concatenate([np.zeros(SR), tone(330, 8, 0.2), np.zeros(SR)])
        sf.write(self.src, stereo(x.astype(np.float32)), SR, format="FLAC")
        self.cache = os.path.join(TMP, "_render")

    def test_knippen_en_faden(self):
        pad, r = at.render(self.src, self.cache, start=1.0, end=7.0, fade_in=1.0, fade_out=2.0, fmt="wav")
        y, sr = sf.read(pad, always_2d=True)
        self.assertEqual(sr, SR)
        self.assertAlmostEqual(len(y) / SR, 6.0, delta=0.001)
        self.assertLess(np.abs(y[:200]).max(), 0.001)             # fade in begint bij nul
        self.assertLess(np.abs(y[-200:]).max(), 0.001)            # fade out eindigt bij nul
        self.assertGreater(np.abs(y[3 * SR:3 * SR + 2000]).max(), 0.19)   # midden onaangeroerd
        self.assertEqual((r["duration"], r["fade_in"], r["fade_out"]), (6.0, 1.0, 2.0))

    def test_luidheid_naar_doel(self):
        pad, r = at.render(self.src, self.cache, start=1.0, end=9.0, lufs=-20.0, fmt="flac")
        y, sr = sf.read(pad, always_2d=True)
        self.assertAlmostEqual(at.loudness(y, sr), -20.0, delta=0.1)
        self.assertFalse(r["limited_by_peak"])

    def test_luidheid_nooit_met_clipping(self):
        """De toon staat op ±-14,7 LUFS met een piek van -14 dBFS (een sinus: piek = 3 dB boven het gemiddelde).
        -1 LUFS halen kan alleen door boven -1 dBFS te gaan: dan stopt de versterking op -1 dBFS."""
        pad, r = at.render(self.src, self.cache, start=1.0, end=9.0, lufs=-1.0, fmt="wav")
        y, _ = sf.read(pad, always_2d=True)
        self.assertLessEqual(20 * math.log10(np.abs(y).max()), -0.99)
        self.assertTrue(r["limited_by_peak"])
        self.assertLess(r["lufs"], -1.0)

    def test_mp3_en_cache(self):
        p1, _ = at.render(self.src, self.cache, start=0.5, end=5.0, fmt="mp3")
        p2, _ = at.render(self.src, self.cache, start=0.5, end=5.0, fmt="mp3")
        self.assertEqual(p1, p2)
        self.assertTrue(p1.endswith(".mp3"))
        self.assertGreater(os.path.getsize(p1), 1000)

    def test_te_kort_en_fout_formaat(self):
        with self.assertRaises(ValueError):
            at.render(self.src, self.cache, start=2.0, end=2.2)
        with self.assertRaises(ValueError):
            at.render(self.src, self.cache, fmt="ogg")

    def test_zestien_bit_zoals_het_nummer(self):
        """17 dec: 24 bit maakte een bewerking bijna 3x zo groot als het origineel (51,8 tegen 18,9 MB), zonder
        hoorbaar verschil. Nu 16 bit; wav24 blijft apart voor muziekprogramma's."""
        p16, _ = at.render(self.src, self.cache, start=1.0, end=7.0, fade_in=1.0, fmt="flac")
        w16, _ = at.render(self.src, self.cache, start=1.0, end=7.0, fade_in=1.0, fmt="wav")
        w24, _ = at.render(self.src, self.cache, start=1.0, end=7.0, fade_in=1.0, fmt="wav24")
        self.assertEqual([sf.info(x).subtype for x in (p16, w16, w24)], ["PCM_16", "PCM_16", "PCM_24"])
        self.assertTrue(w24.endswith(".wav"))
        self.assertLess(os.path.getsize(p16), os.path.getsize(w16))
        self.assertLess(os.path.getsize(w16), os.path.getsize(w24))

    def test_onbewerkt_blijft_bit_voor_bit_gelijk(self):
        """Alleen knippen (geen fade, geen luidheid) = geen dither: de samples zijn exact die van het origineel."""
        pad, _ = at.render(self.src, self.cache, start=2.0, end=5.0, fmt="wav")
        y, _ = sf.read(pad, dtype="int16", always_2d=True)
        x, _ = sf.read(self.src, dtype="int16", always_2d=True, start=2 * SR, stop=5 * SR)
        self.assertTrue(np.array_equal(x, y))

    def test_cache_houdt_er_tien_en_is_leeg_te_maken(self):
        cache = os.path.join(TMP, "_render_tien")
        for k in range(12):
            at.render(self.src, cache, start=0.1 * k, end=5.0, fmt="flac")
        self.assertLessEqual(len(os.listdir(cache)), at.CACHE_KEEP)
        at.prune(cache, keep=0)
        self.assertEqual(os.listdir(cache), [])

    def test_analyse(self):
        a = at.analyse(self.src)
        self.assertEqual((a["duration"], a["sample_rate"], a["channels"]), (10.0, SR, 2))
        self.assertAlmostEqual(a["silence_start"], 1.0, delta=0.05)
        self.assertAlmostEqual(a["silence_end"], 1.0, delta=0.06)
        self.assertGreater(a["size_bytes"], 0)


class ServerTest(unittest.TestCase):
    """De routes, op de eigen bibliotheek van de toetsen (tests/__init__.py), nooit de echte."""

    @classmethod
    def setUpClass(cls):
        from tests import TestClient
        from app import server
        cls.server = server
        cls.c = TestClient(server.app)
        pad = os.path.join(TMP, "bron.flac")
        x = np.concatenate([np.zeros(SR), clicks(120, 10) + tone(220, 10, 0.1), np.zeros(SR * 2)])
        sf.write(pad, stereo(x.astype(np.float32)), SR, format="FLAC")
        cls.eid = server.library.add(pad, {"mode": "create", "style": "dub, melodica", "title": "Proef",
                                           "lyrics": "", "instrumental": True, "tags": ["test"]})["id"]

    def test_analyse_wordt_bewaard(self):
        a = self.c.get(f"/api/library/{self.eid}/analysis").json()
        self.assertAlmostEqual(a["bpm"], 120, delta=1.5)
        self.assertAlmostEqual(a["silence_end"], 2.0, delta=0.1)
        self.assertEqual(self.server.library.get(self.eid)["analysis"], a)
        self.assertEqual(self.c.get("/api/library/20990101-000000-00/analysis").status_code, 404)

    def test_beluisteren_en_exporteren(self):
        r = self.c.post(f"/api/library/{self.eid}/render", json={"start": 1, "end": 9, "fade_out": 2, "fmt": "mp3"})
        self.assertEqual(r.status_code, 200, r.text)
        url, rep = r.json()["url"], r.json()["report"]
        self.assertEqual((rep["duration"], rep["fade_out"]), (8.0, 2.0))
        f = self.c.get(url)
        self.assertEqual((f.status_code, f.headers["content-type"]), (200, "audio/mpeg"))
        d = self.c.get(f"{url}?dl={self.eid}")
        self.assertIn("Proef v1 (edit).mp3", unquote(d.headers["content-disposition"]))
        self.assertEqual(self.c.get("/api/render/../../x.wav").status_code, 404)
        self.assertEqual(self.c.post(f"/api/library/{self.eid}/render", json={"start": 3, "end": 3.2}).status_code, 400)
        self.assertEqual(self.c.post(f"/api/library/{self.eid}/render", json={"fmt": "ogg"}).status_code, 400)

    def test_opslaan_als_nieuw_nummer(self):
        r = self.c.post(f"/api/library/{self.eid}/edit", json={"start": 1, "end": 11, "fade_in": 0.5, "lufs": -24})
        self.assertEqual(r.status_code, 200, r.text)
        n = r.json()
        self.assertEqual((n["mode"], n["title"], n["edit"]["entry_id"], n["tags"]), ("edit", "Proef (edit)", self.eid, ["test"]))
        self.assertAlmostEqual(n["duration"], 10.0, delta=0.01)
        self.assertAlmostEqual(n["edit"]["lufs"], -24.0, delta=0.2)
        self.assertFalse(n["edit"]["limited_by_peak"])
        y, sr = sf.read(self.server.library.audio_path(n["id"]), always_2d=True)
        self.assertAlmostEqual(at.loudness(y, sr), -24.0, delta=0.2)
        self.assertEqual(sf.info(self.server.library.audio_path(n["id"])).subtype, "PCM_16")
        # luider dan de pieken toelaten: de bewerking zegt eerlijk wat er gehaald werd
        hard = self.c.post(f"/api/library/{self.eid}/render", json={"start": 1, "end": 11, "lufs": -8}).json()["report"]
        self.assertTrue(hard["limited_by_peak"])
        self.assertLess(hard["lufs"], -8.0)
        self.assertLessEqual(hard["peak_db"], -0.95)
        # het origineel is onaangeroerd, en "Compare with the original" vindt het terug
        self.assertAlmostEqual(self.server.library.get(self.eid)["duration"], 13.0, delta=0.01)
        o = self.c.post(f"/api/library/{n['id']}/original")
        self.assertEqual(o.json()["id"], self.eid)

    def test_download_wav(self):
        r = self.c.get(f"/api/library/{self.eid}/download?fmt=wav")
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "audio/wav"))
        self.assertIn("Proef v1.wav", unquote(r.headers["content-disposition"]))
        self.assertEqual(self.c.get(f"/api/library/{self.eid}/download?fmt=ogg").status_code, 400)


class PaginaTest(unittest.TestCase):
    """17 dec: na een update hield de browser een oude app.js naast een nieuwe index.html (Prompts deed niets).
    Pagina, script en stijl moeten altijd eerst bij de server nagevraagd worden."""

    def test_geen_oude_pagina_uit_de_cache(self):
        from tests import TestClient
        from app import server
        c = TestClient(server.app)
        for url in ("/", "/web/app.js", "/web/style.css"):
            r = c.get(url)
            self.assertEqual((r.status_code, r.headers.get("cache-control")), (200, "no-cache"), url)
        etag = c.get("/web/app.js").headers["etag"]
        self.assertEqual(c.get("/web/app.js", headers={"If-None-Match": etag}).status_code, 304)


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
