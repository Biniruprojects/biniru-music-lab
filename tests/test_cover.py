"""Cover-tab zonder GPU en zonder YuE2/SheetSage2 (die worden vervangen).

  venv_rocm python -m unittest tests.test_cover   (vanuit de studiomap)
"""
import json
import os
import shutil
import tempfile
import time
import unittest

import numpy as np
import soundfile as sf

from app import cover
from app.engine import Request, Version
from app.jobs import JobRunner
from app.library import Library

# Eigen mini-partituur in het tweestemmige dialect van SheetSage2/YuE2 (geen bestaand nummer).
ABC = """X:1
T:
M:4/4
L:1/16
Q:1/4=92
V: Vocal clef=treble name="Vocal Melody" snm="Vocal"
V: Ins clef=treble name="Ins Melody" snm="Inst."
K:G
% intro
V: Vocal
Z4|
V: Ins
G4A4B4c4|
% verse
V: Vocal
"G"G4-G4A4B4|"C"c4B4A4G4|E4D4z8|
V: Ins
z16|
% chorus
V: Vocal
"D"d4c4B4A4|G16|
V: Ins
z16|
% outro
V: Vocal
Z2|
V: Ins
G16|
"""


def flac(path, seconds):
    sf.write(path, np.zeros((int(48000 * seconds), 2), dtype="float32"), 48000, format="FLAC")
    return path


class PartituurTest(unittest.TestCase):
    def test_delen_en_zangnoten(self):
        # akkoordsymbolen ("G") en rusten tellen niet; de vastgebonden G4-G4 telt twee keer (zie sections()).
        self.assertEqual(cover.sections(ABC), [("intro", 0), ("verse", 10), ("chorus", 5), ("outro", 0)])
        f = cover.score_facts(ABC)
        self.assertEqual((f["bpm"], f["key"]), (92, "G"))

    def test_verdeling_green_day_zoals_met_de_hand(self):
        # Alleen getallen (6 dec): zangnoten per deel en lettergrepen per regel van een echte tekst.
        noten = [108, 51, 27, 30, 17, 8, 17, 28]
        syl = [8, 8, 9, 9, 8, 9, 8, 5, 7, 7, 6, 8, 9, 8, 8, 9, 6, 8, 9, 8, 5, 7, 7, 6, 8, 9, 8, 8, 9, 9, 8, 9, 9, 9]
        self.assertEqual(cover.split_counts(noten, syl), [13, 6, 4, 3, 2, 1, 2, 3])

    def test_tekst_volgt_de_partituur(self):
        eigen = "[Verse 1]\nthe sun goes down again\nwe walk along the line\n\n[Chorus]\nhold on hold on\n"
        uit = cover.fit_lyrics(ABC, eigen)
        self.assertEqual([r for r in uit.splitlines() if r.startswith("[")],
                         ["[Intro]", "[Verse]", "[Chorus]", "[Outro]"])
        self.assertTrue(cover.lyrics_fit_score(ABC, uit))
        self.assertFalse(cover.lyrics_fit_score(ABC, eigen))
        self.assertEqual(cover.lyric_lines(uit), cover.lyric_lines(eigen))  # zelfde regels, zelfde volgorde
        self.assertTrue(uit.startswith("[Intro]\n\n[Verse]\n"))  # instrumentaal deel blijft leeg

    def test_zonder_tekst_alleen_kopjes(self):
        self.assertEqual(cover.fit_lyrics(ABC, ""), "[Intro]\n\n[Verse]\n\n[Chorus]\n\n[Outro]\n")

    def test_stijl_krijgt_het_tempo_van_het_nummer(self):
        self.assertEqual(cover.build_style("English, trip-hop, ", 106), "English, trip-hop, 106 BPM")
        self.assertEqual(cover.build_style("English, dub, 90 bpm", 106), "English, dub, 90 bpm")
        self.assertTrue(all(s.startswith("English, ") for _, _, s in cover.PRESETS))  # YuE2: Engels/Mandarijn
        eigen = "English, eurodance, club anthem, 138 bpm, euphoric synth lead"  # een stijl met een eigen tempo
        self.assertEqual(cover.build_style(eigen, 70), eigen)                    # houdt dat tempo

    def test_presets_zonder_persoonlijke_smaak_of_artiesten(self):
        # 17 dec: "enkel basis voorbeelden" in de release
        keys = [k for k, _, _ in cover.PRESETS]
        for weg in ("frenchdub", "psybient", "goa", "belgiandance"):
            self.assertNotIn(weg, keys)
        self.assertEqual(len(keys), 13)
        self.assertFalse(any("krimson" in s.lower() or " style" in s.lower() for _, _, s in cover.PRESETS))

    def test_voortgang_van_yue2(self):
        self.assertEqual(cover._yue_label("[YuE2] Starting Generating song: 0 tokens"), "Writing the cover")
        self.assertIsNone(cover._yue_label("[YuE2] Completed Generating song: 7200 tokens"))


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


class CoverTakenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_cover_test_")
        self.lib = Library(os.path.join(self.tmp, "library"))
        self.motor = NepMotor()
        self.r = JobRunner(self.motor, self.lib)
        self.r.startup_done = True
        self._oud = (cover.read_song, cover.make_cover)
        self.gelezen, self.gemaakt = [], []

        def nep_lees(audio, root, naam, duur, progress=None, stop=None):
            self.gelezen.append(audio)
            os.makedirs(os.path.join(root, "a" * 16), exist_ok=True)
            for f in ("score_melody.abc", "score_full.abc"):
                open(os.path.join(root, "a" * 16, f), "w", encoding="utf-8").write(ABC)
            info = dict(cover.score_facts(ABC), score_id="a" * 16, source=naam, duration=duur)
            json.dump(info, open(os.path.join(root, "a" * 16, "info.json"), "w", encoding="utf-8"))
            return info

        def nep_maak(abc_pad, stijl, tekst, akkoorden, seeds, uit, progress=None, stop=None):
            self.gemaakt.append((os.path.basename(abc_pad), stijl, akkoorden, list(seeds), self.motor.ready))
            return [{"path": flac(os.path.join(uit, f"v{i}.flac"), 3.0), "seed": s, "seconds": 1.0}
                    for i, s in enumerate(seeds)]

        cover.read_song, cover.make_cover = nep_lees, nep_maak

    def tearDown(self):
        cover.read_song, cover.make_cover = self._oud
        shutil.rmtree(self.tmp, ignore_errors=True)

    def wacht(self, job):
        eind = time.time() + 10
        while job.state in ("queued", "running") and time.time() < eind:
            time.sleep(0.05)
        return job.state

    def test_lezen_dan_cover_dan_weer_ace(self):
        lees = self.r.submit(cover.ReadRequest("x.wav", "Song.mp3", 30.0), {})
        self.assertEqual(self.wacht(lees), "done", lees.error)
        self.assertEqual(lees.kind, "read")
        self.assertEqual(lees.public()["result"]["score_id"], "a" * 16)

        job = self.r.submit(cover.CoverRequest("a" * 16, "English, dub, 92 BPM", "[Intro]\n", True, [7, 8], 30.0),
                            {"mode": "cover", "style": "English, dub, 92 BPM"})
        self.assertEqual(self.wacht(job), "done", job.error)
        self.assertEqual(self.motor.vrijgemaakt, 1)
        # de kaart was vrij vóór YuE2 begon; met akkoorden = de volledige partituur
        self.assertEqual(self.gemaakt, [("score_full.abc", "English, dub, 92 BPM", True, [7, 8], False)])
        modes = [m["mode"] for m in self.lib.list()]
        self.assertEqual(modes, ["cover", "cover"])
        self.assertEqual(sorted(m["seed"] for m in self.lib.list()), [7, 8])

        # een gewone ACE-taak daarna laadt de modellen zelf opnieuw
        ace = self.r.submit(Request(mode="create", style="x", lyrics=""), {"mode": "create"})
        self.assertEqual(self.wacht(ace), "done", ace.error)
        self.assertEqual(self.motor.wissels, ["standard"])

    def test_cover_werkt_ook_als_ace_niet_laadde(self):
        self.r.loading_error = "out of memory"
        lees = self.r.submit(cover.ReadRequest("x.wav", "Song.mp3", 30.0), {})
        self.assertEqual(self.wacht(lees), "done", lees.error)


if __name__ == "__main__":
    unittest.main()
