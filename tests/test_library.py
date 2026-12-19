"""Bibliotheek + taakteksten, zonder GPU.

  venv_rocm python -m unittest tests.test_library   (vanuit de studiomap)
"""
import os
import shutil
import subprocess
import tempfile
import unittest

import numpy as np
import soundfile as sf

import time
from unittest import mock

from app import library as library_mod
from app.jobs import Job, Timing, friendly_stage
from app.library import Library, _ffmpeg


def toon(path, seconds=3.0, sr=48000, freq=440.0):
    t = np.arange(int(seconds * sr)) / sr
    x = 0.5 * np.sin(2 * np.pi * freq * t).astype("float32")
    sf.write(path, np.stack([x, x], axis=1), sr)
    return path


class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_lib_test_")
        self.lib = Library(os.path.join(self.tmp, "library"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _add(self, **meta):
        src = toon(os.path.join(self.tmp, "gen.flac"))
        return self.lib.add(src, dict({"mode": "create", "style": "pig choir, dial-up internet, obese tuba"}, **meta))

    def test_add_list_get(self):
        m = self._add()
        self.assertEqual(m["duration"], 3.0)
        self.assertEqual(len(m["peaks"]), 600)
        self.assertAlmostEqual(max(m["peaks"]), 0.5, places=2)
        self.assertEqual(m["title"], "pig choir dial-up internet obese")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "gen.flac")))  # moved into the library
        self.assertEqual([x["id"] for x in self.lib.list()], [m["id"]])
        self.assertEqual(self.lib.get(m["id"])["style"], m["style"])

    def test_two_entries_same_second_get_distinct_ids(self):
        a, b = self._add(), self._add()
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(len(self.lib.list()), 2)

    def test_favorite_and_delete_to_trash(self):
        m = self._add()
        self.assertTrue(self.lib.set_favorite(m["id"], True)["favorite"])
        self.assertTrue(self.lib.get(m["id"])["favorite"])
        self.lib.delete(m["id"])
        self.assertEqual(self.lib.list(), [])
        self.assertTrue(os.path.isfile(os.path.join(self.lib.trash, m["id"], "audio.flac")))

    # ---------------------------------------------------------------- M4a: naam, sterren, tags, genre, collecties
    def test_naam_sterren_tags_genre(self):
        m = self._add()
        self.assertEqual((m["rating"], m["tags"]), (0, []))
        self.assertEqual(m["genre"], "pig choir")
        n = self.lib.update(m["id"], {"title": "  Varkenskoor   live ", "rating": 9, "tags": ["Goa", "goa", " dub ", ""],
                                      "genre": "psybient"})
        self.assertEqual((n["title"], n["rating"], n["tags"], n["genre"]), ("Varkenskoor live", 5, ["Goa", "dub"],
                                                                            "psybient"))
        self.assertEqual(self.lib.get(m["id"])["tags"], ["Goa", "dub"])  # bewaard
        self.assertEqual(self.lib.update(m["id"], {"rating": 0})["title"], "Varkenskoor live")  # rest blijft
        with self.assertRaises(ValueError):
            self.lib.update(m["id"], {"title": "   "})

    def test_oude_nummers_krijgen_de_velden_zonder_te_schrijven(self):
        m = self._add()
        pad = os.path.join(self.lib.path(m["id"]), "meta.json")
        import json
        with open(pad, encoding="utf-8") as f:
            ruw = json.load(f)
        for k in ("genre", "rating", "tags"):
            ruw.pop(k)
        with open(pad, "w", encoding="utf-8") as f:
            json.dump(ruw, f)
        tijd = os.path.getmtime(pad)
        self.assertEqual(self.lib.list()[0]["genre"], "pig choir")
        self.assertEqual(os.path.getmtime(pad), tijd)

    def test_genre_gok(self):
        from app.library import guess_genre
        self.assertEqual(guess_genre("English, melancholic trip-hop, breathy husky female vocal"), "melancholic trip-hop")
        self.assertEqual(guess_genre("1990s goa trance, 145 bpm"), "1990s goa trance")
        self.assertEqual(guess_genre("English, 92 BPM"), "")
        self.assertEqual(guess_genre(""), "")

    def test_titels_zonder_taalwoord_en_schone_bestandsnamen(self):
        """UX-review 18 Dec: four songs were all "English belgian dance eurodance 2000s"; an imported file kept
        "[CD][FLAC][820 kbps]" and its track number."""
        from app.library import clean_name, title_from_style
        self.assertEqual(title_from_style("English, belgian dance, eurodance, 2000s trance", "create"),
                         "belgian dance eurodance 2000s trance")
        self.assertEqual(title_from_style("Mandarin English pop ballad", "create"), "pop ballad")
        self.assertEqual(title_from_style("English", "remix"), "Remix")
        self.assertEqual(clean_name("Wham! - 08 - Careless Whisper [CD][FLAC][820 kbps]"), "Wham! - Careless Whisper")
        self.assertEqual(clean_name("03. Piano Man"), "Piano Man")
        self.assertEqual(clean_name("Dolly_Parton - Jolene"), "Dolly Parton - Jolene")
        self.assertEqual(clean_name("In Da Club"), "In Da Club")
        self.assertEqual(clean_name("[2005]"), "[2005]")  # nothing left: keep the name as it was

    def test_titel_uit_het_formulier_gaat_in_de_meta(self):
        """18 Dec: a name before it is made. tests/__init__.py points the library at a temporary folder."""
        from app import server
        self.assertEqual(server._variant(server.CreateBody(style="English, pop", title="  Night   drive ")),
                         {"title": "Night drive"})
        self.assertEqual(server._variant(server.CreateBody(style="x")), {})
        self.assertEqual(server._variant(server.CoverBody(score_id="s", title="Mine", variant_of="abc")),
                         {"variant_of": "abc", "title": "Mine"})

    def test_slimme_collecties(self):
        a = self.lib.save_collection("Beste", {"rating": 4, "onzin": 1, "tag": ""})
        self.assertEqual(a["filters"], {"rating": 4})
        self.lib.save_collection("Alle YuE2", {"model": "yue2"})
        b = self.lib.save_collection("beste", {"rating": 5})  # zelfde naam = aanpassen
        self.assertEqual([c["name"] for c in self.lib.collections()], ["Alle YuE2", "beste"])
        self.assertEqual(b["id"], a["id"])
        self.lib.delete_collection(a["id"])
        self.assertEqual([c["name"] for c in self.lib.collections()], ["Alle YuE2"])
        with self.assertRaises(KeyError):
            self.lib.delete_collection("bestaatniet")
        with self.assertRaises(ValueError):
            self.lib.save_collection("  ", {})

    # ---------------------------------------------------------------- M4b: playlists, export, import
    def test_playlists(self):
        a, b, c = self._add(), self._add(), self._add()
        p = self.lib.create_playlist("  Nacht  mix ")
        self.assertEqual((p["name"], p["items"]), ("Nacht mix", []))
        self.lib.add_to_playlist(p["id"], [b["id"], a["id"]])
        self.assertEqual(self.lib.add_to_playlist(p["id"], [a["id"], c["id"]])["items"], [b["id"], a["id"], c["id"]])
        q = self.lib.update_playlist(p["id"], name="Ochtend", items=[c["id"], b["id"], c["id"]])  # dubbel = één keer
        self.assertEqual((q["name"], q["items"]), ("Ochtend", [c["id"], b["id"]]))
        with self.assertRaises(ValueError):
            self.lib.add_to_playlist(p["id"], ["20990101-000000-00"])
        self.lib.delete(b["id"])  # een gewist nummer valt eruit, en komt terug als je het terugzet
        self.assertEqual(self.lib.playlist(p["id"])["items"], [c["id"]])
        os.rename(os.path.join(self.lib.trash, b["id"]), os.path.join(self.lib.root, b["id"]))
        self.assertEqual(self.lib.playlist(p["id"])["items"], [c["id"], b["id"]])
        self.lib.delete_playlist(p["id"])
        self.assertEqual(self.lib.playlists(), [])
        with self.assertRaises(KeyError):
            self.lib.playlist(p["id"])

    def test_export_zip_met_mp3_en_m3u8(self):
        import zipfile
        a, b = self._add(), self._add()
        self.lib.update(a["id"], {"title": 'Eerste: "lied"'})
        p = self.lib.create_playlist("Export")
        self.lib.add_to_playlist(p["id"], [a["id"], b["id"]])
        z = os.path.join(self.tmp, "uit.zip")
        self.assertEqual(self.lib.export_playlist(p["id"], z), "Export")
        with zipfile.ZipFile(z) as f:
            namen = f.namelist()
            m3u = f.read("playlist.m3u8").decode("utf-8")
        self.assertEqual(namen, ["01 Eerste lied.mp3", f"02 {b['title']}.mp3", "playlist.m3u8"])
        self.assertIn("#EXTINF:3,Eerste: \"lied\"", m3u)
        self.assertIn("01 Eerste lied.mp3", m3u)

    def test_import(self):
        src = os.path.join(self.tmp, "Mijn eigen track.wav")
        toon(src, seconds=2.0)
        m = self.lib.import_file(src, "Mijn eigen track.wav")
        self.assertEqual((m["mode"], m["title"], m["source_name"]), ("import", "Mijn eigen track", "Mijn eigen track.wav"))
        self.assertTrue(os.path.isfile(src))  # het origineel blijft staan
        self.assertAlmostEqual(m["duration"], 2.0, places=1)
        self.assertTrue(self.lib.audio_path(m["id"]).endswith("audio.flac"))
        kapot = os.path.join(self.tmp, "geen-audio.mp3")
        with open(kapot, "w") as f:
            f.write("dit is tekst")
        with self.assertRaises(ValueError):
            self.lib.import_file(kapot, "geen-audio.mp3")
        self.assertEqual(len(self.lib.list()), 1)
        # zelfde inhoud nog eens (ook onder een andere naam) = hetzelfde nummer, geen dubbel (16 dec)
        kopie = os.path.join(self.tmp, "andere naam.wav")
        shutil.copyfile(src, kopie)
        n = self.lib.import_file(kopie, "andere naam.wav")
        self.assertEqual((n["id"], n.get("existing")), (m["id"], True))
        self.assertEqual(len(self.lib.list()), 1)

    def test_origineel_van_cover_en_remix(self):
        # M5 "Compare with the original": een remix van een bibliotheeknummer geeft dat nummer terug
        bron = self._add(mode="import", title="Piano Man", style="")
        remix = self._add(mode="remix", remix={"source": "Piano Man", "entry_id": bron["id"], "source_id": None})
        self.assertEqual(self.lib.original(remix["id"])["id"], bron["id"])
        # een oudere cover wijst naar een upload in _sources: die wordt één keer bewaard als Imported
        with open(toon(os.path.join(self.tmp, "up.wav"), freq=330.0), "rb") as f:
            up = self.lib.store_source("Sun Is Shining.mp3", f.read())
        cover = self._add(mode="cover", cover={"source": "Sun Is Shining.mp3", "source_id": up["source_id"],
                                               "entry_id": None})
        eerste = self.lib.original(cover["id"])
        self.assertEqual((eerste["mode"], eerste["title"], eerste["source_sha"]),
                         ("import", "Sun Is Shining", up["source_id"]))
        tweede = self.lib.original(cover["id"])
        self.assertEqual((tweede["id"], tweede.get("existing")), (eerste["id"], True))
        self.assertEqual(len([m for m in self.lib.list() if m["mode"] == "import"]), 2)
        # bron gewist en geen upload: niets; geen cover of remix: niets; onbekend: KeyError
        self.lib.delete(bron["id"])
        self.assertIsNone(self.lib.original(remix["id"]))
        self.assertIsNone(self.lib.original(self._add()["id"]))
        with self.assertRaises(KeyError):
            self.lib.original("20990101-000000-00")

    def test_delete_while_open_leaves_no_copy(self):
        # 6 dec nagebootst: de speler hield audio.flac open, shutil.move viel terug op kopiëren -> het nummer stond
        # in de bibliotheek EN als volledige kopie in _trash. Nu: duidelijke fout, niets gekopieerd.
        from app.library import InUseError
        m = self._add()
        with open(self.lib.audio_path(m["id"]), "rb"):
            with self.assertRaises(InUseError):
                self.lib.delete(m["id"], attempts=2, wait=0.05)
            self.assertEqual([x["id"] for x in self.lib.list()], [m["id"]])
            self.assertFalse(os.path.exists(os.path.join(self.lib.trash, m["id"])))
        self.lib.delete(m["id"])
        # geen geneste kopie; "_deleted" = sinds M9a de datum van het weggooien
        self.assertEqual(sorted(os.listdir(os.path.join(self.lib.trash, m["id"]))),
                         ["_deleted", "audio.flac", "meta.json"])

    def test_delete_waits_until_the_player_lets_go(self):
        import threading
        m = self._add()
        f = open(self.lib.audio_path(m["id"]), "rb")
        threading.Timer(0.3, f.close).start()  # de server laat los zodra de browser de stroom sluit
        self.lib.delete(m["id"], attempts=20, wait=0.1)
        self.assertEqual(self.lib.list(), [])

    def test_delete_never_nests_in_the_trash(self):
        # Na een mislukte poging stond er al een _trash/<id>; de volgende poging belandde in _trash/<id>/<id>.
        m = self._add()
        os.makedirs(os.path.join(self.lib.trash, m["id"]))
        self.lib.delete(m["id"])
        self.assertFalse(os.path.exists(os.path.join(self.lib.trash, m["id"], m["id"])))
        self.assertTrue(os.path.isfile(os.path.join(self.lib.trash, m["id"] + "-2", "audio.flac")))

    def test_bad_ids_are_refused(self):
        for bad in ("..", "../x", "_trash", "20261205-120000-00/../../x", ""):
            with self.assertRaises(KeyError):
                self.lib.path(bad)

    def test_mp3_export(self):
        m = self._add()
        mp3 = self.lib.mp3_path(m["id"])
        self.assertTrue(mp3.endswith("audio.mp3") and os.path.getsize(mp3) > 1000)
        self.assertAlmostEqual(sf.info(mp3).duration, 3.0, delta=0.1)

    def test_store_source_mp3_and_m4a(self):
        wav = toon(os.path.join(self.tmp, "song.wav"), seconds=8)
        for ext, args in ((".mp3", ["-codec:a", "libmp3lame"]), (".m4a", ["-codec:a", "aac"])):
            out = os.path.join(self.tmp, "song" + ext)
            subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-i", wav, *args, out], check=True)
            with open(out, "rb") as f:
                meta = self.lib.store_source("My Song" + ext, f.read())
            self.assertEqual(meta["name"], "My Song" + ext)
            self.assertTrue(os.path.isfile(meta["path"]))
            sf.info(meta["path"])  # the engine reads with soundfile; m4a must have become wav
            self.assertAlmostEqual(meta["duration"], 8.0, delta=0.15)
            self.assertEqual(self.lib.source(meta["source_id"])["path"], meta["path"])

    def test_cut(self):
        wav = toon(os.path.join(self.tmp, "long.wav"), seconds=20)
        self.assertEqual(self.lib.cut(wav, None, None), wav)
        part = self.lib.cut(wav, 5, 15)
        self.assertAlmostEqual(sf.info(part).duration, 10.0, delta=0.01)
        with self.assertRaises(ValueError):
            self.lib.cut(wav, 5, 7)


class GrenzenTest(unittest.TestCase):
    """Eindronde B2 + L1 (19 dec): audio van buiten heeft grenzen, en alleen audio-bestandsnamen gaan naar ffmpeg."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_grens_")
        self.lib = Library(os.path.join(self.tmp, "library"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_peaks_in_blokken_gelijk_aan_alles_ineens(self):
        sr = 48000
        t = np.arange(int(7.3 * sr)) / sr
        x = (0.8 * np.sin(2 * np.pi * 3 * t) * np.sin(2 * np.pi * 440 * t)).astype("float32")
        pad = os.path.join(self.tmp, "golf.flac")
        sf.write(pad, np.stack([x, 0.5 * x], axis=1), sr)
        data, _ = sf.read(pad, dtype="float32", always_2d=True)
        mono = np.abs(data).max(axis=1)
        edges = np.linspace(0, mono.size, 601).astype(int)
        oud = [round(min(1.0, float(mono[a:b].max())), 3) if b > a else 0.0 for a, b in zip(edges[:-1], edges[1:])]
        self.assertEqual(library_mod.peaks(pad), oud)

    def test_geen_playlist_naar_ffmpeg(self):
        pad = os.path.join(self.tmp, "x.m3u8")
        with open(pad, "w", encoding="utf-8") as f:
            f.write("#EXTM3U\n#EXTINF:1,\nC:/Windows/Media/tada.wav\n")
        with self.assertRaises(ValueError) as e:
            self.lib.import_file(pad, "x.m3u8")
        self.assertIn("not an audio file this studio takes", str(e.exception))
        with open(pad, "rb") as f:
            with self.assertRaises(ValueError):
                self.lib.store_source("x.m3u8", f.read())
        self.assertEqual(self.lib.list(), [])

    def test_te_lang_wordt_geweigerd_niet_geknipt(self):
        pad = toon(os.path.join(self.tmp, "lang.flac"), seconds=4.0)
        with mock.patch.object(library_mod, "MAX_SECONDS", 2):
            with self.assertRaises(ValueError) as e:
                self.lib.import_file(pad, "lang.flac")
            self.assertIn("longer than", str(e.exception))
            mp3 = os.path.join(self.tmp, "lang.mp3")
            subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-i", pad, mp3], check=True)
            with open(mp3, "rb") as f:
                with self.assertRaises(ValueError):  # mp3: via ffmpeg naar wav, ook dan geweigerd
                    self.lib.store_source("lang.mp3", f.read())
        self.assertEqual(self.lib.list(), [])
        self.assertEqual([n for n in os.listdir(self.lib.sources) if not n.startswith("_")], [])  # niets blijft liggen
        self.assertEqual(self.lib.import_file(pad, "lang.flac")["duration"], 4.0)  # onder de grens: gewoon

    def test_te_groot(self):
        pad = toon(os.path.join(self.tmp, "groot.flac"), seconds=2.0)
        with mock.patch.object(library_mod, "MAX_BYTES", 1000):
            with self.assertRaises(ValueError) as e:
                self.lib.import_file(pad, "groot.flac")
        self.assertIn("larger than", str(e.exception))


class StageTest(unittest.TestCase):
    def test_ace_step_texts(self):
        self.assertEqual(friendly_stage("Phase 1: Generating CoT metadata (once for all items)..."), "Planning the song")
        self.assertEqual(friendly_stage("Phase 2: Generating audio codes for 2 items..."), "Writing audio codes")
        self.assertEqual(friendly_stage("Generating music (batch size: 2)..."), "Generating")
        self.assertEqual(friendly_stage("Decoding audio..."), "Decoding audio")
        self.assertEqual(friendly_stage("Preparing audio data..."), "Saving")
        self.assertEqual(friendly_stage("something new"), "Working")


class TimeBarTest(unittest.TestCase):
    """The bar follows measured time, so it keeps moving while the songwriter writes codes."""

    def _job(self):
        j = Job(id="x", kind="create", state="running", started=time.time())
        j.plan = {"plan": 10.0, "codes": 100.0, "render": 20.0}
        return j

    def test_moves_during_the_silent_codes_step(self):
        j = self._job()
        j.enter("Planning the song")
        j.seg_started -= 5
        p1, _ = j.estimate()
        self.assertAlmostEqual(p1, 5 / 130, places=2)
        j.enter("Writing audio codes")
        j.seg_done["plan"] = 10.0
        j.seg_started = time.time() - 50
        p2, left = j.estimate()
        self.assertAlmostEqual(p2, 60 / 130, places=2)
        self.assertAlmostEqual(left, 70, delta=1)
        j.seg_started = time.time() - 90
        p3, _ = j.estimate()
        self.assertGreater(p3, p2)

    def test_overrun_never_goes_backwards_or_to_100(self):
        j = self._job()
        j.enter("Writing audio codes")
        j.seg_done["plan"] = 10.0
        j.seg_started = time.time() - 300  # 3x slower than expected
        p, left = j.estimate()
        self.assertLess(p, 0.99)
        self.assertGreaterEqual(left, 20)
        j.enter("Generating")
        p2, _ = j.estimate()
        self.assertGreaterEqual(p2, p)

    def test_says_when_a_step_runs_late(self):
        # Punt 8 (review 5 dec): bij uitloop bleef de rest op een vaste ondergrens staan ("about 1:09 left").
        j = self._job()
        j.enter("Writing audio codes")
        j.seg_started = time.time() - 50   # 100 s verwacht
        self.assertFalse(j.public()["late"])
        j.seg_started = time.time() - 150
        self.assertTrue(j.public()["late"])
        j.state = "done"
        self.assertFalse(j.public()["late"])

    def test_timing_learns_and_persists(self):
        tmp = tempfile.mkdtemp()
        try:
            path = os.path.join(tmp, "_timing.json")
            t = Timing(path)
            before = t.rates["xl:codes"]
            t.learn("xl:codes", before * 2)
            self.assertAlmostEqual(Timing(path).rates["xl:codes"], before * 1.5, places=3)
            self.assertEqual(Timing(path).rates["standard:codes"], t.rates["standard:codes"])  # per model
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
