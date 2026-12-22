"""LRC-module L1: wanneer elk woord gezongen wordt. Zonder kaart: de rekenkunde op een aandachtsmatrix, de bestanden,
de taak "Time the lyrics" in de rij (nep-motor) en de routes van de server (er draait niets).

  venv_rocm python -m unittest tests.test_lyric_timing   (vanuit de studiomap)

De echte matrix komt uit ACE-Step (engine._lyric_doc). Dat de rekenkunde hier dezelfde woordtijden geeft als de proef
van 20 dec (proeven/lrc/dtw_varianten.py, variant "woorden_skip"), is op 21 dec nagerekend op de zes proefnummers:
313 van 313 woorden gelijk.
"""
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import numpy as np

from app import lyric_timing as lt
from app.engine import Request, TimingRequest, Version
from app.jobs import JobRunner
from app.library import Library
from tests.test_jobs import NepMotor, flac


def matrix(texts, peaks, frames=400, floor=0.0, peak=5.0):
    """Een aandachtsmatrix: overal de bodem, en per token (index) een blok beelden waar het model ernaar kijkt."""
    calc = np.full((len(texts), frames), floor, dtype=np.float32)
    for k, (a, b) in peaks.items():
        calc[k, a:b] = peak
    return calc


TEXTS = ["Hello", " world", "\n", "Good", " night", "\n"]
PEAKS = {0: (120, 150), 1: (150, 190), 3: (250, 280), 4: (280, 330)}


class RekenTest(unittest.TestCase):
    def test_intro_wordt_overgeslagen(self):
        # ACE-Steps eigen DTW moet in beeld 0 beginnen: met een intro klapte het eerste woord in op 0:00 (20 dec).
        ti, tj = lt.dtw(-matrix(TEXTS, PEAKS).astype(np.float64), None)
        self.assertEqual(tj[0], 0)
        lines = lt.align(matrix(TEXTS, PEAKS), TEXTS, 40.0)  # 400 beelden over 40 s = 0,1 s per beeld
        self.assertEqual([w["w"] for ln in lines for w in ln["words"]], ["Hello", "world", "Good", "night"])
        self.assertAlmostEqual(lines[0]["words"][0]["start"], 12.0, places=3)
        # een grens tussen twee woorden mag één beeld schuiven (hier 0,1 s; in een echt nummer 0,04 s)
        self.assertAlmostEqual(lines[0]["words"][1]["start"], 15.0, delta=0.11)
        self.assertAlmostEqual(lines[1]["end"], 32.9, delta=0.11)

    def test_alleen_woorden_sturen(self):
        # 20 dec: een regeleinde trok in de intro alle aandacht. Niet-gezongen tokens krijgen de bodemwaarde.
        texts = ["[Verse]", "\n", "Hi", ",", "\n"]
        calc = matrix(texts, {0: (0, 50), 1: (0, 100), 2: (60, 90), 3: (0, 400)}, floor=1.0)
        out = lt.words_only(calc, texts)
        self.assertTrue((out[0] == 1.0).all() and (out[1] == 1.0).all() and (out[3] == 1.0).all())
        self.assertEqual(out[2, 70], 5.0)

    def test_regel_die_niet_gezongen_wordt(self):
        # 21 dec, Careless Whisper als YuE2-cover: vanaf het tweede couplet zingt die andere woorden dan de tekst. Zo'n
        # regel heet "niet gevonden" en krijgt de tijd tussen de gevonden regels, gelijk verdeeld.
        texts = ["Hello", " world", "\n", "Not", " sung", " here", "\n", "Good", " night", "\n"]
        calc = matrix(texts, {0: (40, 60), 1: (60, 80), 7: (300, 320), 8: (320, 340)})
        lines = lt.align(calc, texts, 40.0)
        self.assertEqual([ln["found"] for ln in lines], [1.0, 0.0, 1.0])
        lost = lines[1]["words"]
        a, b = lines[0]["end"], lines[2]["start"]
        self.assertGreaterEqual(lost[0]["start"], a)
        self.assertLessEqual(lost[-1]["end"], b)
        steps = [lost[i + 1]["start"] - lost[i]["start"] for i in range(2)]
        self.assertAlmostEqual(steps[0], steps[1], places=2)  # gelijk verdeeld
        self.assertAlmostEqual(steps[0], (b - a) / 3, places=2)
        self.assertEqual(lt.lost({"lines": lines}), 1)
        self.assertEqual(lt.summary({"lines": lines})["lost"], 1)

    def test_eerste_woord_slokt_de_pauze_niet_meer_op(self):
        # Feedback 21 dec: "bijna elke line start op zo een 'bar' terwijl de zang meestal pas zit vlak voor het 2de woord"
        w = lambda t, s, e: {"w": t, "start": s, "end": e}  # noqa: E731
        lines = [{"text": "a b c", "section": "", "found": 1.0, "start": 1.3, "end": 2.5,
                  "words": [w("a", 1.3, 1.5), w("b", 1.5, 2.0), w("c", 2.0, 2.5)]},
                 {"text": "I'm gonna lose", "section": "", "found": 1.0, "start": 2.5, "end": 10.0,
                  "words": [w("I'm", 2.5, 9.0), w("gonna", 9.0, 9.5), w("lose", 9.5, 10.0)]},
                 {"text": "x y", "section": "", "found": 0.0, "start": 10.0, "end": 14.0,
                  "words": [w("x", 10.0, 12.0), w("y", 12.0, 14.0)]}]
        out = lt.first_words(lines)
        self.assertAlmostEqual(out[1]["words"][0]["start"], 9.0 - lt.FIRST_WORD * 0.5)  # gewone woordlengte 0,5 s
        self.assertEqual(out[1]["start"], out[1]["words"][0]["start"])
        self.assertEqual(out[0]["words"][0]["start"], 1.3)  # al kort genoeg: nooit vroeger dan het al was
        self.assertEqual(out[2]["words"][0]["start"], 10.0)  # niet gevonden: blijft verdeeld

    def test_netjes_geen_woord_zonder_lengte_of_overlap(self):
        # twee tokens op één beeld gaven een woord van 0 s, of een dat in het volgende doorliep
        lines = [{"text": "a b c", "section": "", "start": 1.0, "end": 2.0,
                  "words": [{"w": "a", "start": 1.0, "end": 1.0}, {"w": "b", "start": 1.0, "end": 1.5},
                            {"w": "c", "start": 1.4, "end": 2.0}]}]
        ws = lt.tidy(lines, 10.0)[0]["words"]
        for i, w in enumerate(ws):
            self.assertGreaterEqual(w["end"] - w["start"], lt.MIN_WORD / 2 - 1e-9)
            if i:
                self.assertGreaterEqual(w["start"], ws[i - 1]["start"] + lt.MIN_WORD - 1e-9)
                self.assertLessEqual(ws[i - 1]["end"], w["start"] + 1e-9)

    def test_matrix_die_niet_past(self):
        with self.assertRaises(ValueError):
            lt.align(np.zeros((3, 100)), ["a", "b"], 10.0)

    def test_tokens_van_een_gesplitst_teken(self):
        # "é" in twee byte-tokens: de tokenizer geeft eerst "�". ACE-Steps eigen decoder hield dat, "caf�";
        # hier krijgt het eerste token "" en het tweede het hele teken.
        pieces = {(1,): "caf", (1, 2): "caf�", (1, 2, 3): "café", (1, 2, 3, 4): "café ole"}
        texts = lt.decode_tokens([1, 2, 3, 4], lambda ids: pieces[tuple(ids)])
        self.assertEqual(texts, ["caf", "", "é", " ole"])


class RegelsTest(unittest.TestCase):
    def times(self, texts):
        return [(float(i), float(i) + 0.5) for i in range(len(texts))]

    def test_secties_tags_en_leestekens(self):
        texts = ["[Verse 1]", "\n", "Paper", " boats", ",", " go", "\n", "\n", "[Chorus]", "\n", "Hold", " on", "!", "\n"]
        lines = lt.to_lines(texts, self.times(texts))
        self.assertEqual([(ln["section"], ln["text"]) for ln in lines],
                         [("Verse 1", "Paper boats, go"), ("Chorus", "Hold on!")])
        self.assertEqual([w["w"] for w in lines[0]["words"]], ["Paper", "boats,", "go"])
        self.assertEqual(lines[0]["words"][1]["end"], 4.5)  # het einde van de komma: het woord loopt door tot daar
        self.assertEqual((lines[1]["start"], lines[1]["end"]), (10.0, 12.5))

    def test_half_teken_breekt_geen_woord(self):
        texts = ["caf", "", "é", " ole", "\n"]
        self.assertEqual([w["w"] for w in lt.to_lines(texts, self.times(texts))[0]["words"]], ["café", "ole"])

    def test_schrift_zonder_spaties(self):
        # Chinees: elk token een woord (de echte tokenizer maakt "我爱你", "，", "月亮"); de komma valt weg.
        texts = ["我爱你", "，", "月亮", "\n"]
        self.assertEqual([w["w"] for w in lt.to_lines(texts, self.times(texts))[0]["words"]], ["我爱你", "月亮"])
        # Koreaans zet spaties tussen woorden: daar gaat het op de spaties (21 dec: "사랑해요" werd 4 woorden)
        texts = ["사", "랑", "해요", " 오늘", "\n"]
        self.assertEqual([w["w"] for w in lt.to_lines(texts, self.times(texts))[0]["words"]], ["사랑해요", "오늘"])


DOC = lt.document([
    {"text": "Paper boats", "section": "Verse", "start": 12.0, "end": 14.31,
     "words": [{"w": "Paper", "start": 12.0, "end": 12.6}, {"w": "boats", "start": 12.6, "end": 14.31}]},
    {"text": "Hold on", "section": "Chorus", "start": 14.5, "end": 14.7,
     "words": [{"w": "Hold", "start": 14.5, "end": 14.6}, {"w": "on", "start": 14.6, "end": 14.7}]},
], 59.999, "create", model="standard", language="en", seconds=1.234)


class BestandenTest(unittest.TestCase):
    def test_lrc(self):
        out = lt.to_lrc(DOC, title="Paper Boats")
        self.assertIn("[ti:Paper Boats]", out)
        self.assertIn("[length:01:00]", out)
        self.assertIn("[00:12.00]Paper boats\n", out)
        self.assertIn("[00:14.50]Hold on\n", out)

    def test_lrc_per_woord(self):
        out = lt.to_enhanced_lrc(DOC)
        self.assertIn("[00:12.00]<00:12.00>Paper <00:12.60>boats <00:14.31>\n", out)

    def test_srt_blijft_lang_genoeg_staan_zonder_overlap(self):
        out = lt.to_srt(DOC)
        self.assertIn("1\n00:00:12,000 --> 00:00:14,310\nPaper boats\n", out)
        # 0,2 s is te kort om te lezen: langer (0,8 s), het nummer heeft daarna geen regel meer
        self.assertIn("2\n00:00:14,500 --> 00:00:15,300\nHold on\n", out)
        twee = dict(DOC, lines=[dict(DOC["lines"][0], end=12.1), DOC["lines"][1]])
        self.assertIn("00:00:12,000 --> 00:00:12,800", lt.to_srt(twee))  # niet over de volgende regel heen

    def test_klok_rondt_naar_de_volgende_minuut(self):
        self.assertEqual(lt._clock(59.999), "01:00.00")
        self.assertEqual(lt._clock(3725.5, ",", False), "01:02:05,500")

    def test_opslaan_en_lezen(self):
        d = tempfile.mkdtemp(prefix="ace_words_")
        try:
            lt.save(d, DOC)
            self.assertEqual(lt.load(d)["lines"], DOC["lines"])
            self.assertTrue(os.path.isfile(os.path.join(d, lt.AUTO_FILE)))  # L2: het origineel van het model
            self.assertIsNone(lt.load(os.path.join(d, "nergens")))
            self.assertEqual(lt.summary(DOC), {"v": 1, "how": "create", "made": DOC["made"], "lines": 2, "words": 4})
        finally:
            shutil.rmtree(d, ignore_errors=True)


class EditorTest(unittest.TestCase):
    """L2: de tijden uit de editor. De woorden zelf veranderen nooit, alleen wanneer ze gezongen worden."""

    def test_nieuwe_tijden(self):
        new = lt.apply_times(DOC, [[12.1, 12.5], [12.6, 14.0], [14.6, 14.65], [14.7, 15.2]], show_early=0.1)
        self.assertEqual([w["start"] for ln in new["lines"] for w in ln["words"]], [12.1, 12.6, 14.6, 14.7])
        self.assertEqual((new["lines"][1]["start"], new["lines"][1]["end"]), (14.6, 15.2))
        self.assertEqual(new["show_early"], 0.1)
        self.assertTrue(new["edited"])
        self.assertEqual(lt.summary(new)["edited"], new["edited"])
        self.assertEqual(DOC["lines"][0]["words"][0]["start"], 12.0)  # het origineel blijft zoals het was

    def test_met_de_hand_geplaatst_telt_als_gevonden(self):
        doc = dict(DOC, lines=[dict(DOC["lines"][0], found=0.0), dict(DOC["lines"][1], found=1.0)])
        self.assertEqual(lt.lost(doc), 1)
        times = [[12.0, 12.6], [12.6, 14.31], [14.5, 14.6], [14.6, 14.7]]
        self.assertEqual(lt.lost(lt.apply_times(doc, times)), 1)  # opslaan zonder die regel aan te raken
        new = lt.apply_times(doc, times, placed=[0])
        self.assertTrue(new["lines"][0]["placed"])
        self.assertEqual(lt.lost(new), 0)
        self.assertNotIn("lost", lt.summary(new))

    def test_geplaatst_is_de_volledige_lijst(self):
        # CODE 1.3: de editor stuurt ALLE geplaatste regels; Ctrl+Z haalt een plaatsing dus ook weg
        doc = dict(DOC, lines=[dict(DOC["lines"][0], found=0.0), dict(DOC["lines"][1], found=1.0)])
        times = [[12.0, 12.6], [12.6, 14.31], [14.5, 14.6], [14.6, 14.7]]
        placed = lt.apply_times(doc, times, placed=[0])
        self.assertEqual(lt.lost(placed), 0)
        kept = lt.apply_times(placed, times)  # een oudere pagina zonder lijst: de vlaggen blijven
        self.assertTrue(kept["lines"][0]["placed"])
        undone = lt.apply_times(placed, times, placed=[])  # geplaatst en ongedaan gemaakt
        self.assertNotIn("placed", undone["lines"][0])
        self.assertEqual(lt.lost(undone), 1)  # weer "niet gevonden": niet in de video
        self.assertEqual(lt.summary(undone)["lost"], 1)

    def test_oude_timing_niet_over_een_nieuwe(self):
        # CODE 1.2: opnieuw getimed terwijl de editor open stond; de oude tijden mogen de nieuwe niet overschrijven
        d = tempfile.mkdtemp(prefix="ace_words_made_")
        try:
            lib = Library(os.path.join(d, "library"))
            m = lib.add(flac(os.path.join(d, "s.flac"), 2.0), {"mode": "import", "title": "Song"})
            lib.save_words(m["id"], DOC)
            times = [[12.2, 12.6], [12.6, 14.31], [14.5, 14.6], [14.6, 14.7]]
            lib.edit_words(m["id"], times, made=DOC["made"])  # dezelfde timing: gewoon bewaard
            lib.save_words(m["id"], dict(DOC, made="2026-12-22T23:59:59"))  # opnieuw getimed
            with self.assertRaises(lt.TimedAgain):
                lib.edit_words(m["id"], times, made=DOC["made"])
            self.assertNotIn("edited", lib.words(m["id"]))  # de nieuwe timing bleef staan
            lib.edit_words(m["id"], times)  # zonder made: zoals vroeger
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_melding_op_de_taak(self):
        from app.backends.ace import lost_note
        doc = dict(DOC, lines=[dict(DOC["lines"][0], found=0.1), dict(DOC["lines"][1], found=0.9)])
        self.assertIn("1 of 2 lines of the lyrics were not found", lost_note([DOC, doc]))
        self.assertEqual(lost_note([DOC]), "")

    def test_wat_niet_past(self):
        goed = [[12.0, 12.6], [12.6, 14.31], [14.5, 14.6], [14.6, 14.7]]
        for slecht, woord in (([[1, 2]], "fit"), ([goed[0], goed[1], [12.5, 12.55], goed[3]], "before the word"),
                              ([goed[0], goed[1], goed[2], [14.6, 99.0]], "outside"),
                              ([[-1, 2], goed[1], goed[2], goed[3]], "outside"),
                              ([["x", 2], goed[1], goed[2], goed[3]], "not a number")):
            with self.assertRaises(ValueError) as c:
                lt.apply_times(DOC, slecht)
            self.assertIn(woord, str(c.exception))
        with self.assertRaises(ValueError):
            lt.apply_times(DOC, goed, show_early=0.9)

    def test_bibliotheek_houdt_het_origineel(self):
        d = tempfile.mkdtemp(prefix="ace_words_edit_")
        try:
            lib = Library(os.path.join(d, "library"))
            m = lib.add(flac(os.path.join(d, "s.flac"), 2.0), {"mode": "import", "title": "Song"})
            with self.assertRaises(LookupError):
                lib.edit_words(m["id"], [], None)
            lib.save_words(m["id"], DOC)
            lib.edit_words(m["id"], [[12.2, 12.6], [12.6, 14.31], [14.5, 14.6], [14.6, 14.7]], 0.12)
            self.assertEqual(lib.words(m["id"])["lines"][0]["start"], 12.2)
            self.assertTrue(lib.get(m["id"])["lyric_timing"]["edited"])
            folder = lib.path(m["id"])
            self.assertEqual(lt.load_auto(folder)["lines"][0]["start"], 12.0)  # wat het model vond
            back = lib.reset_words(m["id"])
            self.assertEqual(back["lines"][0]["start"], 12.0)
            self.assertEqual(back["show_early"], 0.12)  # de voorkeur blijft
            self.assertNotIn("edited", lib.get(m["id"])["lyric_timing"])
        finally:
            shutil.rmtree(d, ignore_errors=True)


class NepTijdMotor(NepMotor):
    """Een nep-motor die ook woorden geeft: bij het maken (Version.words) en achteraf (time_song)."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.getimed = []

    def generate(self, req, out_dir, progress=None):
        versions = super().generate(req, out_dir, progress)
        for v in versions:
            v.words = DOC if req.time_lyrics else None
        return versions

    def time_song(self, req, tmp, progress=lambda s: None):
        progress("Listening to the song")
        self.getimed.append(req.entry_id)
        return dict(DOC, how="after")


class RijTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_timing_jobs_")
        self.lib = Library(os.path.join(self.tmp, "library"))
        self.motor = NepTijdMotor()
        self.r = JobRunner(self.motor, self.lib)
        self.r.startup_done = True

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def wacht(self, job):
        eind = time.time() + 10
        while job.state in ("queued", "running") and time.time() < eind:
            time.sleep(0.05)
        return job.state

    def test_bij_het_maken_naast_het_nummer(self):
        job = self.r.submit(Request(lyrics="[Verse]\nPaper boats\n", versions=2), {"mode": "create"})
        self.assertEqual(self.wacht(job), "done", job.error)
        for entry in job.entries:
            meta = self.lib.get(entry)
            self.assertEqual(meta["lyric_timing"]["words"], 4)
            self.assertNotIn("words", meta)  # de woorden zelf staan niet in meta.json
            self.assertEqual(self.lib.words(entry)["lines"], DOC["lines"])

    def test_benchmark_zonder_timing(self):
        job = self.r.submit(Request(lyrics="Paper boats", versions=1, time_lyrics=False), {"mode": "create"})
        self.assertEqual(self.wacht(job), "done", job.error)
        self.assertNotIn("lyric_timing", self.lib.get(job.entries[0]))

    def song(self):
        return self.lib.add(flac(os.path.join(self.tmp, "s.flac"), 3.0), {"mode": "import", "title": "Song"})

    def test_achteraf(self):
        m = self.song()
        req = TimingRequest(entry_id=m["id"], audio_path=self.lib.audio_path(m["id"]), lyrics="Paper boats",
                            duration=3.0, language="en")
        job = self.r.submit(req, {"title": "Song", "mode": "timing"})
        self.assertEqual(job.kind, "timing")
        self.assertEqual(self.wacht(job), "done", job.error)
        self.assertEqual(self.motor.getimed, [m["id"]])
        self.assertEqual(job.result, {"v": 1, "how": "after", "made": DOC["made"], "lines": 2, "words": 4,
                                      "timed": m["id"]})
        self.assertEqual(job.entries, [])  # geen nieuw nummer
        self.assertEqual(self.lib.get(m["id"])["lyric_timing"]["how"], "after")
        self.assertEqual(len(self.lib.list()), 1)

    def test_taak_noemt_zijn_nummer(self):
        # 18: het tabblad van het nummer toont "Finding when every word is sung… 68 %" terwijl zijn taak wacht of loopt
        m = self.song()
        req = TimingRequest(entry_id=m["id"], audio_path=self.lib.audio_path(m["id"]), lyrics="Paper boats", duration=3.0)
        job = self.r.submit(req, {"title": "Song", "mode": "timing"})
        self.assertEqual(job.public()["song"], m["id"])
        self.assertEqual(self.wacht(job), "done", job.error)
        other = self.r.submit(Request(lyrics="", versions=1), {"mode": "create"})
        self.assertIsNone(other.public()["song"])
        self.wacht(other)

    def test_retry_vraagt_eerst_na_een_aanpassing(self):
        # CODE 3.5: Retry van een mislukte timing mag wat sindsdien met de hand werd aangepast niet zomaar vervangen
        from app.jobs import AskFirst
        m = self.song()
        self.lib.save_words(m["id"], DOC)

        def kapot(req, tmp, progress=None):
            raise RuntimeError("kapot")
        self.motor.time_song = kapot
        req = TimingRequest(entry_id=m["id"], audio_path=self.lib.audio_path(m["id"]), lyrics="Paper boats", duration=3.0)
        job = self.r.submit(req, {"title": "Song", "mode": "timing"})
        self.assertEqual(self.wacht(job), "error")
        del self.motor.time_song
        self.lib.edit_words(m["id"], [[12.2, 12.6], [12.6, 14.31], [14.5, 14.6], [14.6, 14.7]])  # met de hand
        with self.assertRaises(AskFirst) as cm:
            self.r.retry(job.id)
        self.assertEqual(str(cm.exception), lt.EDITED_BY_HAND)
        self.assertFalse(job.dismissed)  # de mislukte taak blijft staan tot de vraag beantwoord is
        again = self.r.retry(job.id, replace_edited=True)  # gevraagd en ja gezegd
        self.assertTrue(self.r._work[again.id][0].replace_edited)
        self.assertEqual(self.wacht(again), "done", again.error)
        self.assertNotIn("edited", self.lib.words(m["id"]))  # vervangen, zoals gevraagd
        # al ja gezegd bij "Time the lyrics": Retry vraagt niet opnieuw
        self.motor.time_song = kapot
        agreed = self.r.submit(TimingRequest(entry_id=m["id"], audio_path=self.lib.audio_path(m["id"]), lyrics="x",
                                             duration=3.0, replace_edited=True), {"title": "Song", "mode": "timing"})
        self.assertEqual(self.wacht(agreed), "error")
        del self.motor.time_song
        self.lib.edit_words(m["id"], [[12.2, 12.6], [12.6, 14.31], [14.5, 14.6], [14.6, 14.7]])
        self.assertEqual(self.wacht(self.r.retry(agreed.id)), "done")

    def test_nummer_weg_tijdens_het_wachten(self):
        m = self.song()
        req = TimingRequest(entry_id=m["id"], audio_path=self.lib.audio_path(m["id"]), lyrics="x", duration=3.0)
        self.motor.time_song = lambda req, tmp, progress=None: (self.lib.delete(m["id"]), DOC)[1]
        job = self.r.submit(req, {"title": "Song", "mode": "timing"})
        self.assertEqual(self.wacht(job), "error")
        self.assertIn("not in the library any more", job.error)

    def test_plan_en_leren(self):
        from app.backends.ace import AceBackend
        b = AceBackend(self.motor)
        rates = dict(self.r.timing.rates)
        req = TimingRequest(entry_id="x", audio_path="x", lyrics="x", duration=100.0, language="")
        plan = b.plan(req, rates)
        # model geladen: geen lading. Geen taalstap: de songwriter zei toch "unknown" (eindtest 21 dec)
        self.assertEqual(list(plan), ["timing"])
        self.assertAlmostEqual(plan["timing"], rates["standard:timing_after"] * 100)
        self.motor.ready = False
        self.assertEqual(list(b.plan(req, rates)), ["load", "timing"])
        make = b.plan(Request(lyrics="la la", versions=2, duration=60), rates)
        self.assertAlmostEqual(make["timing"], rates["standard:timing"] * 120)
        self.assertNotIn("timing", b.plan(Request(lyrics="", versions=2, duration=60), rates))  # instrumentaal


class RoutesTest(unittest.TestCase):
    """De server met zijn eigen tijdelijke bibliotheek (tests/__init__.py); de taken blijven in de rij staan, want de
    modellen laden in de toetsen nooit."""

    @classmethod
    def setUpClass(cls):
        from tests import TestClient
        from app import server
        cls.server = server
        cls.c = TestClient(server.app)
        cls.tmp = tempfile.mkdtemp(prefix="ace_timing_routes_")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def add(self, **meta):
        path = flac(os.path.join(self.tmp, f"{time.time_ns()}.flac"), 2.0)
        return self.server.library.add(path, dict({"mode": "import", "title": "Söng", "lyrics": ""}, **meta))

    def test_zonder_tekst_eerst_plakken(self):
        m = self.add()
        r = self.c.post(f"/api/library/{m['id']}/timing", json={})
        self.assertEqual(r.status_code, 400)
        self.assertIn("no lyrics yet", r.json()["detail"])
        with mock.patch("app.engine.profile_available", return_value=True):
            r = self.c.post(f"/api/library/{m['id']}/timing", json={"lyrics": "[Verse]\nPaper boats\n"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["kind"], "timing")
        self.assertEqual(self.server.library.get(m["id"])["lyrics"], "[Verse]\nPaper boats")  # nu de eigen tekst
        req = self.server.runner._work[r.json()["id"]][0]
        self.assertEqual((req.entry_id, req.profile), (m["id"], "standard"))
        with mock.patch("app.engine.profile_available", return_value=True):  # twee keer gedrukt: dezelfde taak
            again = self.c.post(f"/api/library/{m['id']}/timing", json={})
        self.assertEqual(again.json()["id"], r.json()["id"])
        self.server.runner.stop(r.json()["id"])

    def test_takenlijst_onder_het_slot_gelezen(self):
        # CODE 3.2: de lijst werd zonder slot gelezen; een taak die een ander verzoek op dat moment toevoegde gaf
        # "dictionary changed size during iteration" (500). Nu wacht de route op het slot van de rij.
        import threading
        m = self.add(lyrics="Paper boats")
        with mock.patch("app.engine.profile_available", return_value=True):
            first = self.c.post(f"/api/library/{m['id']}/timing", json={}).json()
            vast, los, uit = threading.Event(), threading.Event(), {}

            def houd():
                with self.server.runner._lock:
                    vast.set()
                    los.wait(5)
            t = threading.Thread(target=houd)
            t.start()
            vast.wait(5)
            t2 = threading.Thread(target=lambda: uit.update(r=self.c.post(f"/api/library/{m['id']}/timing", json={})))
            t2.start()
            t2.join(0.4)
            self.assertTrue(t2.is_alive())  # wacht op het slot (vroeger: meteen, zonder slot)
            los.set()
            t2.join(5)
            t.join(5)
        self.assertEqual(uit["r"].json()["id"], first["id"])  # twee keer gedrukt: dezelfde taak
        self.server.runner.stop(first["id"])

    def test_opslaan_met_made_en_placed(self):
        # CODE 1.2: opslaan met de "made" van een oudere timing = 409 {"detail": …}; zonder made zoals vroeger.
        # CODE 1.3: placed is de volledige lijst; niet meegestuurd = zoals het was
        m = self.add(lyrics="Paper boats\nHold on")
        base = f"/api/library/{m['id']}"
        self.server.library.save_words(m["id"], dict(DOC, lines=[dict(DOC["lines"][0], found=0.0), DOC["lines"][1]]))
        w = self.c.get(f"{base}/words").json()
        self.assertEqual((w["made"], w["words"]["made"]), (DOC["made"], DOC["made"]))
        times = [[12.3, 12.6], [12.6, 14.31], [14.5, 14.6], [14.6, 14.7]]
        r = self.c.put(f"{base}/words", json={"times": times, "made": w["made"], "placed": [0]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("lost", r.json()["summary"])
        r = self.c.put(f"{base}/words", json={"times": times})  # een oudere pagina: vlaggen blijven
        self.assertNotIn("lost", r.json()["summary"])
        r = self.c.put(f"{base}/words", json={"times": times, "placed": []})  # ongedaan gemaakt
        self.assertEqual(r.json()["summary"]["lost"], 1)
        self.server.library.save_words(m["id"], dict(DOC, made="2026-12-22T23:59:59"))  # opnieuw getimed
        r = self.c.put(f"{base}/words", json={"times": times, "made": w["made"]})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json(), {"detail": lt.TIMED_AGAIN})
        self.assertNotIn("edited", self.server.library.words(m["id"]))  # de nieuwe timing bleef staan

    def test_retry_vraagt_eerst(self):
        # CODE 3.5 via de route: 409 met dezelfde woorden als "Time the lyrics", daarna replace_edited=true
        m = self.add(lyrics="Paper boats\nHold on")
        self.server.library.save_words(m["id"], DOC)
        with mock.patch("app.engine.profile_available", return_value=True):
            job = self.c.post(f"/api/library/{m['id']}/timing", json={}).json()
        self.assertEqual(job["song"], m["id"])  # 18: het tabblad van het nummer volgt zijn taak
        self.server.runner.jobs[job["id"]].state = "error"  # mislukt
        times = [[12.3, 12.6], [12.6, 14.31], [14.5, 14.6], [14.6, 14.7]]
        self.assertEqual(self.c.put(f"/api/library/{m['id']}/words", json={"times": times}).status_code, 200)
        r = self.c.post(f"/api/jobs/{job['id']}/retry")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"], lt.EDITED_BY_HAND)
        r = self.c.post(f"/api/jobs/{job['id']}/retry?replace_edited=true")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(self.server.runner._work[r.json()["id"]][0].replace_edited)
        self.server.runner.stop(r.json()["id"])

    def test_instrumentaal_of_geen_model(self):
        m = self.add(instrumental=True, lyrics="")
        self.assertEqual(self.c.post(f"/api/library/{m['id']}/timing", json={"lyrics": "la"}).status_code, 400)
        m = self.add(lyrics="Paper boats")
        with mock.patch("app.engine.profile_available", return_value=False):
            r = self.c.post(f"/api/library/{m['id']}/timing", json={})
        self.assertEqual(r.status_code, 400)
        self.assertIn("starter pack", r.json()["detail"])
        self.assertEqual(self.c.post("/api/library/20990101-000000-00/timing", json={}).status_code, 404)

    def test_bestanden_downloaden(self):
        m = self.add(lyrics="Paper boats")
        self.assertEqual(self.c.get(f"/api/library/{m['id']}/lyrics?fmt=lrc").status_code, 404)
        self.server.library.save_words(m["id"], DOC)
        r = self.c.get(f"/api/library/{m['id']}/lyrics?fmt=elrc")
        self.assertEqual(r.status_code, 200)
        self.assertIn("<00:12.60>boats", r.text)
        self.assertIn("filename*=utf-8''S%C3%B6ng%20v1%20%28per%20word%29.lrc", r.headers["content-disposition"])
        self.assertIn("-->", self.c.get(f"/api/library/{m['id']}/lyrics?fmt=srt").text)
        self.assertEqual(json.loads(self.c.get(f"/api/library/{m['id']}/lyrics?fmt=json").text)["how"], "create")
        self.assertEqual(self.c.get(f"/api/library/{m['id']}/lyrics?fmt=exe").status_code, 400)
        listed = {e["id"]: e for e in self.c.get("/api/library").json()}
        self.assertEqual(listed[m["id"]]["lyric_timing"]["words"], 4)

    def test_editor_routes(self):
        m = self.add(lyrics="Paper boats\nHold on")
        base = f"/api/library/{m['id']}"
        self.assertEqual(self.c.get(f"{base}/words").status_code, 404)  # nog niet getimed
        self.server.library.save_words(m["id"], DOC)
        w = self.c.get(f"{base}/words").json()
        self.assertEqual((w["auto"], w["show_early_default"], len(w["words"]["lines"])), (True, lt.SHOW_EARLY, 2))
        peaks = self.c.get(f"{base}/peaks").json()
        self.assertEqual(len(peaks["peaks"]), 100)  # 2 s x 50 per seconde
        times = [[12.3, 12.6], [12.6, 14.31], [14.5, 14.6], [14.6, 14.7]]
        r = self.c.put(f"{base}/words", json={"times": times, "show_early": 0.05})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["summary"]["edited"])
        self.assertIn("[00:12.30]Paper boats", self.c.get(f"{base}/lyrics?fmt=lrc").text)
        self.assertEqual(self.c.put(f"{base}/words", json={"times": times[:2]}).status_code, 400)
        self.assertEqual(self.c.put(f"{base}/words", json={"times": times, "show_early": 3}).status_code, 422)
        # Time again after an edit by hand: the page must ask first (409), then it may (replace_edited)
        with mock.patch("app.engine.profile_available", return_value=True):
            r = self.c.post(f"{base}/timing", json={})
            self.assertEqual(r.status_code, 409)
            self.assertIn("by hand", r.json()["detail"])
            r = self.c.post(f"{base}/timing", json={"replace_edited": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.server.runner.stop(r.json()["id"])
        back = self.c.post(f"{base}/words/reset", json={}).json()["words"]
        self.assertEqual(back["lines"][0]["start"], 12.0)
        self.assertEqual(self.c.get("/api/library/20990101-000000-00/words").status_code, 404)


if __name__ == "__main__":
    unittest.main()
