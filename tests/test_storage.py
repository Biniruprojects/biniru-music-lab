"""M9a (17 dec): opslag. Achtergebleven taakmappen, prullenbak (zien, terugzetten, leegmaken), MP3-kopieën, uploads
waar geen nummer naar wijst, dubbele nummers, en een tweede start die niets opruimt. Alles in een tijdelijke map.

  venv_rocm python -m unittest tests.test_storage   (vanuit de studiomap)
"""
import json
import os
import shutil
import socket
import tempfile
import unittest
from unittest import mock

import numpy as np
import soundfile as sf

from app import storage
from app.library import Library


def flac(path, seconds=1.0, freq=440.0, sr=48000):
    x = (0.3 * np.sin(2 * np.pi * freq * np.arange(int(seconds * sr)) / sr)).astype("float32")
    sf.write(path, np.stack([x, x], axis=1), sr, format="FLAC")
    return path


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_m9a_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.lib = Library(os.path.join(self.tmp, "library"))
        self.scores = os.path.join(self.lib.root, "_scores")
        os.makedirs(self.scores)

    def song(self, meta=None, freq=440.0):
        return self.lib.add(flac(os.path.join(self.tmp, f"s{freq}_{len(os.listdir(self.lib.root))}.flac"), freq=freq),
                            dict({"mode": "create", "style": "test"}, **(meta or {})))


class OpruimenTest(Basis):
    def test_achtergebleven_mappen(self):
        for d in (os.path.join(self.lib.root, "ace_job_abc"), os.path.join(self.scores, "read_xyz")):
            os.makedirs(d)
            with open(os.path.join(d, "x.bin"), "wb") as f:
                f.write(b"0" * 5000)
        os.makedirs(os.path.join(self.scores, "886df7d8a3e9dceb"))  # een gelezen nummer: blijft
        s = self.song()
        r = storage.clean_leftovers(self.lib, self.scores)
        self.assertEqual((r["folders"], r["bytes"]), (2, 10000))
        self.assertFalse(os.path.exists(os.path.join(self.lib.root, "ace_job_abc")))
        self.assertTrue(os.path.isdir(os.path.join(self.scores, "886df7d8a3e9dceb")))
        self.assertTrue(os.path.isdir(self.lib.path(s["id"])))   # nummers nooit

    def test_tweede_start_ruimt_niets_op(self):
        from app import server
        with socket.socket() as bezet:
            bezet.bind(("127.0.0.1", 0))
            bezet.listen(1)
            poort = bezet.getsockname()[1]
            self.assertTrue(server._port_busy(poort))
            with mock.patch.object(server, "PORT", poort), \
                    mock.patch.object(server.storage, "clean_leftovers") as opruimen, \
                    mock.patch.object(server.runner, "restore") as terugzetten, \
                    mock.patch.object(server.uvicorn, "Server") as start:
                with self.assertRaises(SystemExit) as uit:
                    server.main()
            self.assertEqual(uit.exception.code, 4)   # M11: de launcher meldt "poort bezet"
            opruimen.assert_not_called()   # de map van een lopende taak in de eerste studio blijft
            terugzetten.assert_not_called()   # CODE 9: de wachtrij van de eerste studio blijft zoals hij is
            start.assert_not_called()
        self.assertFalse(server._port_busy(poort))

    def test_gewone_start_zet_de_wachtrij_terug(self):
        """CODE 9: het terugzetten gebeurt nu in main(), na de poortcontrole; een gewone start doet het dus nog."""
        from app import server
        with socket.socket() as vrij:
            vrij.bind(("127.0.0.1", 0))
            poort = vrij.getsockname()[1]
        with mock.patch.object(server, "PORT", poort), \
                mock.patch.object(server.storage, "clean_leftovers", return_value={"folders": 0, "bytes": 0}), \
                mock.patch.object(server.storage, "clean_uploads") as uploads, \
                mock.patch.object(server.looks_mod, "clean_imports") as imports, \
                mock.patch.object(server, "_load_models"), \
                mock.patch.object(server.runner, "restore") as terugzetten, \
                mock.patch.object(server.uvicorn, "Server"), \
                mock.patch.object(server.os, "_exit") as uit:
            server.main()
        terugzetten.assert_called_once_with()
        uit.assert_called_once()
        uploads.assert_called_once_with(server.library.root)  # SEC L9: resten van een import die stopte
        imports.assert_called_once_with(server.library.root)

    def test_uploads_die_nooit_klaar_waren(self):
        # SEC L9: _upload_* van een verzoek dat halverwege stopte, bleef staan
        for name in ("_upload_ab12.zip", "_upload_cd34.part", "notities.txt"):
            with open(os.path.join(self.lib.root, name), "wb") as f:
                f.write(b"x")
        os.makedirs(os.path.join(self.lib.root, "_upload_map"))  # alleen bestanden
        s = self.song()
        self.assertEqual(storage.clean_uploads(self.lib.root), 2)
        left = set(os.listdir(self.lib.root))
        self.assertFalse({"_upload_ab12.zip", "_upload_cd34.part"} & left)
        self.assertTrue({"notities.txt", "_upload_map", s["id"]} <= left)
        self.assertEqual(storage.clean_uploads(os.path.join(self.tmp, "nergens")), 0)


class PrullenbakTest(Basis):
    def test_weggooien_zien_terugzetten(self):
        a, b = self.song({"title": "Een"}), self.song({"title": "Twee"}, freq=550)
        self.lib.delete(a["id"])
        items = storage.trash_items(self.lib)
        self.assertEqual([i["title"] for i in items], ["Een"])
        self.assertTrue(items[0]["deleted"])          # sinds 17 dec met datum
        self.assertGreater(items[0]["bytes"], 0)
        terug = storage.restore(self.lib, items[0]["name"])
        self.assertEqual(terug["id"], a["id"])
        self.assertEqual(storage.trash_items(self.lib), [])
        self.assertFalse(os.path.exists(os.path.join(self.lib.path(a["id"]), storage.DELETED_MARK)))
        self.assertEqual({e["id"] for e in self.lib.list()}, {a["id"], b["id"]})

    def test_terugzetten_botst_niet(self):
        a = self.song()
        self.lib.delete(a["id"])
        os.makedirs(os.path.join(self.lib.root, a["id"]))  # intussen bestaat er weer iets met dat id
        with self.assertRaises(FileExistsError):
            storage.restore(self.lib, a["id"])
        with self.assertRaises(KeyError):
            storage.restore(self.lib, "../library")   # nooit buiten de prullenbak

    def test_oude_map_zonder_datum(self):
        os.makedirs(os.path.join(self.lib.trash, "20261205-142257-00"))
        with open(os.path.join(self.lib.trash, "20261205-142257-00", "meta.json"), "w") as f:
            json.dump({"id": "20261205-142257-00", "title": "Oud", "created": "2026-12-05T14:22:57"}, f)
        it = storage.trash_items(self.lib)[0]
        self.assertIsNone(it["deleted"])
        self.assertEqual(it["created"], "2026-12-05T14:22:57")

    def test_leegmaken(self):
        for f in (440, 550, 660):
            self.lib.delete(self.song(freq=f)["id"])
        blijft = self.song(freq=770)
        r = storage.empty_trash(self.lib)
        self.assertEqual((r["songs"], r["left"]), (3, 0))
        self.assertGreater(r["bytes"], 0)
        self.assertEqual(os.listdir(self.lib.trash), [])
        self.assertEqual([e["id"] for e in self.lib.list()], [blijft["id"]])


class KopieenEnUploadsTest(Basis):
    def test_mp3_kopieen(self):
        s = self.song()
        with open(os.path.join(self.lib.path(s["id"]), "audio.mp3"), "wb") as f:
            f.write(b"x" * 3000)
        self.assertEqual(len(storage.mp3_copies(self.lib)), 1)
        r = storage.remove_mp3_copies(self.lib)
        self.assertEqual((r["files"], r["bytes"]), (1, 3000))
        self.assertTrue(os.path.isfile(os.path.join(self.lib.path(s["id"]), "audio.flac")))

    def test_alleen_ongebruikte_uploads(self):
        def lees(p):
            with open(p, "rb") as f:
                return f.read()
        gebruikt = self.lib.store_source("a.wav", lees(flac(os.path.join(self.tmp, "a.flac"))))
        los = self.lib.store_source("b.wav", lees(flac(os.path.join(self.tmp, "b.flac"), freq=330)))
        self.song({"mode": "remix", "remix": {"source_id": gebruikt["source_id"], "source": "a.wav"}})
        with open(os.path.join(self.lib.sources, "cut_0123456789abcdef.wav"), "wb") as f:
            f.write(b"c" * 100)
        u = storage.uploads(self.lib)
        self.assertEqual((u["count"], u["used"], u["unused"]), (2, 1, 1))
        r = storage.remove_unused_uploads(self.lib)
        self.assertEqual(r["uploads"], 1)
        namen = os.listdir(self.lib.sources)
        self.assertTrue(any(n.startswith(gebruikt["source_id"]) for n in namen))   # de gebruikte blijft
        self.assertFalse(any(n.startswith(los["source_id"]) for n in namen))
        self.assertFalse(any(n.startswith("cut_") for n in namen))                 # bijgeknipt: wordt opnieuw gemaakt
        self.assertEqual(self.lib.source(gebruikt["source_id"])["source_id"], gebruikt["source_id"])

    def test_upload_van_een_nummer_in_de_prullenbak_blijft(self):
        """Eindronde CODE 8 (19 dec): na Put back moest Compare/Recipe nog werken."""
        with open(flac(os.path.join(self.tmp, "a.flac")), "rb") as f:
            bron = self.lib.store_source("a.wav", f.read())
        remix = self.song({"mode": "remix", "remix": {"source_id": bron["source_id"], "source": "a.wav"}})
        self.lib.delete(remix["id"])
        self.assertEqual(storage.uploads(self.lib)["used"], 1)
        storage.remove_unused_uploads(self.lib)
        self.assertTrue(any(n.startswith(bron["source_id"]) for n in os.listdir(self.lib.sources)))


class DubbelTest(Basis):
    def test_zelfde_geluid(self):
        a = self.song({"title": "Origineel"})
        b = self.song({"title": "Recept opnieuw"})        # zelfde toon = zelfde bestand
        self.song({"title": "Anders"}, freq=550)
        g = storage.duplicates(self.lib)
        self.assertEqual(len(g), 1)
        self.assertEqual([x["id"] for x in g[0]], [a["id"], b["id"]])   # oudste eerst
        self.assertTrue(os.path.isfile(os.path.join(self.lib.root, storage.HASHES)))
        with mock.patch.object(storage.hashlib, "sha1", side_effect=AssertionError("opnieuw gelezen")):
            self.assertEqual(len(storage.duplicates(self.lib)), 1)        # uit de cache, niets opnieuw gelezen

    def test_overzicht(self):
        self.song()
        self.lib.delete(self.song(freq=550)["id"])
        o = storage.overview(self.lib, self.scores, None)
        self.assertEqual((o["songs"]["count"], o["trash"]["count"], o["mp3"]["count"]), (1, 1, 0))
        self.assertNotIn("models", o)
        self.assertTrue(o["free"] and o["free"][0]["bytes"] > 0)

    def test_map_grootte_volgt_geen_koppelingen(self):
        d = os.path.join(self.tmp, "m")
        os.makedirs(os.path.join(d, "echt"))
        with open(os.path.join(d, "echt", "w.bin"), "wb") as f:
            f.write(b"w" * 1000)
        if os.name == "nt":
            import subprocess
            subprocess.run(["cmd", "/c", "mklink", "/J", os.path.join(d, "link"), os.path.join(d, "echt")],
                           capture_output=True)
        self.assertEqual(storage.folder_size(d), 1000)   # de koppeling (zoals de XL-modellen) telt niet dubbel


class RoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests import TestClient
        from app import server
        cls.server = server
        cls.c = TestClient(server.app)

    def test_overzicht_en_uploads_wachten_op_de_rij(self):
        d = self.c.get("/api/storage").json()
        for k in ("songs", "mp3", "trash", "uploads", "scores", "duplicates", "free"):
            self.assertIn(k, d)
        with mock.patch.object(self.server.runner, "active", return_value=[{"id": "x"}]):
            r = self.c.post("/api/storage/uploads/clean", json={})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.c.post("/api/storage/trash/bestaat-niet/restore", json={}).status_code, 404)

    def test_oude_upload_beluisteren(self):
        # 17 dec, "Listen to the selection": ook een bron die alleen in _sources staat
        tmp = tempfile.mkdtemp(prefix="ace_bron_")
        self.addCleanup(shutil.rmtree, tmp, True)
        with open(flac(os.path.join(tmp, "x.flac")), "rb") as f:
            src = self.server.library.store_source("x.flac", f.read())
        r = self.c.get(f"/api/source/{src['source_id']}/audio")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "audio/flac")
        self.assertEqual(self.c.get("/api/source/0000000000000000/audio").status_code, 404)
        self.assertEqual(self.c.get("/api/source/..%2F..%2Fsettings/audio").status_code, 404)  # nooit buiten _sources


if __name__ == "__main__":
    unittest.main()
