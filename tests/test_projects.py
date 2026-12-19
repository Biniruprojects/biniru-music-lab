"""M10 (17 dec): projecten. Maken, actief project, nieuwe taken en imports erin, verplaatsen, wissen zonder nummers te
verliezen, export (zonder audio / MP3 / WAV) en import, ook op een "andere pc" (een tweede bibliotheek). Zonder GPU.

  venv_rocm python -m unittest tests.test_projects   (vanuit de studiomap)
"""
import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

import soundfile as sf
from tests import TestClient

from app import projects, server
from app.library import Library
from tests.test_library import toon
from tests.test_rij import NepModel, NepVerzoek, wacht
from app.jobs import JobRunner


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_proj_")
        self.lib = Library(os.path.join(self.tmp, "library"))
        self.pr = projects.Projects(self.lib.root, self.lib)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def nummer(self, **meta):
        src = toon(os.path.join(self.tmp, "gen.flac"), seconds=2.0)
        return self.lib.add(src, dict({"mode": "create", "style": "dub, melodica", "profile": "xl"}, **meta))


class ProjectenTest(Basis):
    def test_maken_hernoemen_notities_instellingen(self):
        a = self.pr.create("  Nachtrit  ")
        self.assertEqual((a["name"], a["notes"], a["settings"]), ("Nachtrit", "", {}))
        with self.assertRaises(ValueError):
            self.pr.create("NACHTRIT")  # dezelfde naam = geweigerd
        with self.assertRaises(ValueError):
            self.pr.create("   ")
        b = self.pr.create("Album")
        with self.assertRaises(ValueError):
            self.pr.update(b["id"], {"name": "nachtrit"})
        s = {"tab": "remix", "model": "xl", "lokr": "", "lokr_scale": 7, "rommel": [1],
             "forms": {"create": {"style": "dub", "bpm": "120", "instrumental": True, "lijst": [1, 2]},
                       "remix": "geen dict", "andere": {"x": 1}}}
        p = self.pr.update(a["id"], {"notes": "refrein nog herschrijven", "settings": s})
        self.assertEqual(p["settings"], {"tab": "remix", "model": "xl", "lokr": "", "lokr_scale": 1.0,
                                         "forms": {"create": {"style": "dub", "bpm": "120", "instrumental": True}}})
        self.assertEqual([x["name"] for x in self.pr.view()["items"]], ["Album", "Nachtrit"])  # A-Z
        with self.assertRaises(KeyError):
            self.pr.update("bestaatniet", {"notes": "x"})

    def test_actief_project_en_stempel(self):
        a = self.pr.create("Nachtrit")
        self.assertEqual(self.pr.stamp(), {})
        self.pr.set_active(a["id"])
        self.assertEqual(self.pr.stamp(), {"project": a["id"]})
        with self.assertRaises(KeyError):
            self.pr.set_active("bestaatniet")
        self.assertEqual(self.pr.set_active(""), "")
        self.assertEqual(self.pr.stamp(), {})

    def test_nieuwe_taak_komt_in_het_actieve_project_retry_blijft(self):
        a = self.pr.create("Nachtrit")
        self.pr.set_active(a["id"])
        r = JobRunner(None, self.lib, backends=[NepModel()])
        r.startup_done = True
        r.stamp = self.pr.stamp
        j = r.submit(NepVerzoek("a"), {"style": "a"})
        self.assertEqual(wacht(j), "done")
        self.pr.set_active("")
        k = r.submit(NepVerzoek("b"), {"style": "b"})
        self.assertEqual(wacht(k), "done")
        per_stijl = {m["style"]: m.get("project") for m in self.lib.list()}
        self.assertEqual(per_stijl, {"a": a["id"], "b": None})
        # een taak die al een project heeft (Retry, een herstart) houdt het hare
        self.pr.set_active(a["id"])
        eigen = r.submit(NepVerzoek("c"), {"style": "c", "project": "ander"})
        self.assertEqual(wacht(eigen), "done")
        self.assertEqual({m["style"]: m.get("project") for m in self.lib.list()}["c"], "ander")

    def test_import_en_bewerking_volgen_hun_project(self):
        a = self.pr.create("Nachtrit")
        self.pr.set_active(a["id"])
        imp = self.lib.import_file(toon(os.path.join(self.tmp, "eigen.wav"), freq=330.0), "eigen.wav",
                                   extra=self.pr.stamp())
        self.assertEqual(imp["project"], a["id"])
        self.pr.set_active("")
        nog = self.lib.import_file(os.path.join(self.tmp, "eigen.wav"), "eigen.wav", extra=self.pr.stamp())
        self.assertTrue(nog["existing"])  # hetzelfde bestand = hetzelfde nummer, het blijft in zijn project
        edit = self.lib.add_edit(imp["id"], toon(os.path.join(self.tmp, "knip.flac")), {"start": 0, "end": 1})
        self.assertEqual(edit["project"], a["id"])

    def test_verplaatsen_en_wissen_houdt_de_nummers(self):
        a = self.pr.create("Nachtrit")
        m = self.nummer()
        self.assertEqual(self.pr.move(m["id"], a["id"])["project"], a["id"])
        with self.assertRaises(ValueError):
            self.pr.move(m["id"], "bestaatniet")
        n = self.nummer(style="techno")
        self.pr.move(n["id"], a["id"])
        self.pr.move(n["id"], "")
        self.assertNotIn("project", self.lib.get(n["id"]))
        self.pr.set_active(a["id"])
        self.assertEqual(self.pr.delete(a["id"]), 1)
        self.assertEqual(len(self.lib.list()), 2)  # geen nummer weg
        self.assertNotIn("project", self.lib.get(m["id"]))
        self.assertEqual(self.pr.view(), {"active": "", "items": []})
        with self.assertRaises(KeyError):
            self.pr.delete(a["id"])

    def test_kapot_bestand_is_leeg(self):
        with open(self.pr.file, "w", encoding="utf-8") as f:
            f.write("{kapot")
        self.assertEqual(self.pr.view(), {"active": "", "items": []})
        with open(self.pr.file, "w", encoding="utf-8") as f:
            json.dump({"active": "weg", "items": [{"id": "a1", "name": "A"}, "rommel"]}, f)
        self.assertEqual(self.pr.view(), {"active": "", "items": [{"id": "a1", "name": "A"}]})


class ExportImportTest(Basis):
    def maak(self):
        a = self.pr.create("Nachtrit")
        self.pr.update(a["id"], {"notes": "refrein\nnog herschrijven", "settings": {"model": "xl", "tab": "create"}})
        bron = self.nummer(title="Bron", lokr="goa_xl", hw={"power_avg": 200}, rating=4, tags=["dub"])
        remix = self.nummer(title="Remix", mode="remix", profile="xl_best", decoder="scragvae",
                            remix={"entry_id": bron["id"], "source": "Bron", "keep": 0.4, "source_id": "a" * 16})
        buiten = self.nummer(title="Buiten het project")
        cover = self.nummer(title="Cover", mode="cover", profile="yue2",
                            cover={"entry_id": buiten["id"], "source": "Buiten"}, variant_of=buiten["id"])
        for m in (bron, remix, cover):
            self.pr.move(m["id"], a["id"])
        return a, bron, remix, cover

    def exporteer(self, pid, audio):
        pad = os.path.join(self.tmp, f"export_{audio}.zip")
        naam = self.pr.export(pid, audio, pad, labels={"xl": "XL", "xl_best": "XL best", "yue2": "YuE2"})
        self.assertEqual(naam, "Nachtrit")
        return pad

    def test_export_inhoud(self):
        a, bron, remix, cover = self.maak()
        with zipfile.ZipFile(self.exporteer(a["id"], "none")) as z:
            self.assertEqual(sorted(z.namelist()), ["MODELS-NEEDED.txt", "NOTES.txt", "project.json"])
            data = json.loads(z.read("project.json"))
            nodig = z.read("MODELS-NEEDED.txt").decode()
        self.assertEqual((data["kind"], data["audio"], data["project"]["notes"]), ("project", "none", "refrein\nnog herschrijven"))
        self.assertEqual([s["meta"]["title"] for s in data["songs"]], ["Bron", "Remix", "Cover"])
        self.assertEqual(data["needs"], {"models": ["XL", "XL best", "YuE2"], "sounds": ["goa_xl"], "decoders": ["scragvae"]})
        eerste = data["songs"][0]
        self.assertIsNone(eerste["file"])
        for weg in ("peaks", "hw", "project", "duration", "id"):  # niet mee: wordt opnieuw gemeten of is van deze pc
            self.assertNotIn(weg, eerste["meta"])
        self.assertIn("XL best", nodig)
        self.assertIn("goa_xl", nodig)
        with self.assertRaises(ValueError):
            self.pr.export(a["id"], "ogg", os.path.join(self.tmp, "x.zip"))

    def test_export_mp3_en_wav(self):
        a, *_ = self.maak()
        with zipfile.ZipFile(self.exporteer(a["id"], "mp3")) as z:
            self.assertEqual(sorted(n for n in z.namelist() if n.startswith("audio/")),
                             ["audio/01 Bron.mp3", "audio/02 Remix.mp3", "audio/03 Cover.mp3"])
        pad = self.exporteer(a["id"], "wav")
        with zipfile.ZipFile(pad) as z:
            wav = z.read("audio/01 Bron.wav")
        info = sf.info(io.BytesIO(wav))
        self.assertEqual((info.format, info.samplerate, info.channels, round(info.duration, 2)), ("WAV", 48000, 2, 2.0))

    def test_versies_met_dezelfde_naam_krijgen_v1_v2(self):
        # 17 dec: "als er 2 versies zijn mag die v1 en v2 er wel achter"
        a = self.pr.create("Goa")
        for v in (1, 2):
            self.pr.move(self.nummer(title="Goa trance", version=v)["id"], a["id"])
        self.pr.move(self.nummer(title="Alleen", version=1)["id"], a["id"])
        pad = os.path.join(self.tmp, "goa.zip")
        self.pr.export(a["id"], "mp3", pad)
        with zipfile.ZipFile(pad) as z:
            self.assertEqual(sorted(n for n in z.namelist() if n.startswith("audio/")),
                             ["audio/01 Goa trance v1.mp3", "audio/02 Goa trance v2.mp3", "audio/03 Alleen.mp3"])

    def test_terug_importeren_op_een_andere_pc(self):
        a, bron, remix, cover = self.maak()
        pad = self.exporteer(a["id"], "wav")
        ander = Library(os.path.join(self.tmp, "andere_pc"))
        pr2 = projects.Projects(ander.root, ander)
        pr2.create("Nachtrit")  # die naam bestaat daar al
        r = pr2.import_zip(pad)
        self.assertEqual((r["songs"], r["without_audio"], r["project"]["name"]), (3, 0, "Nachtrit (2)"))
        p = r["project"]
        self.assertEqual((p["notes"], p["settings"]), ("refrein\nnog herschrijven", {"model": "xl", "tab": "create"}))
        nieuw = {m["title"]: m for m in ander.list()}
        self.assertEqual(sorted(nieuw), ["Bron", "Cover", "Remix"])
        self.assertTrue(all(m["project"] == p["id"] for m in nieuw.values()))
        self.assertEqual((nieuw["Bron"]["rating"], nieuw["Bron"]["tags"], nieuw["Bron"]["lokr"]), (4, ["dub"], "goa_xl"))
        self.assertNotIn("hw", nieuw["Bron"])
        # de remix wijst naar de nieuwe bron; de cover wees naar een nummer dat niet meekwam: die link valt weg
        self.assertEqual(nieuw["Remix"]["remix"]["entry_id"], nieuw["Bron"]["id"])
        self.assertEqual(nieuw["Remix"]["remix"]["source_id"], "a" * 16)
        self.assertNotIn("entry_id", nieuw["Cover"]["cover"])
        self.assertNotIn("variant_of", nieuw["Cover"])
        self.assertEqual(round(nieuw["Bron"]["duration"], 1), 2.0)

    def test_import_zonder_audio_en_rommel(self):
        a, *_ = self.maak()
        ander = Library(os.path.join(self.tmp, "andere_pc"))
        pr2 = projects.Projects(ander.root, ander)
        r = pr2.import_zip(self.exporteer(a["id"], "none"))
        self.assertEqual((r["songs"], r["without_audio"]), (0, 3))
        self.assertEqual(ander.list(), [])
        self.assertEqual(r["project"]["notes"], "refrein\nnog herschrijven")
        geen_zip = os.path.join(self.tmp, "geen.zip")
        with open(geen_zip, "wb") as f:
            f.write(b"geen zip")
        with self.assertRaises(ValueError):
            pr2.import_zip(geen_zip)
        vreemd = os.path.join(self.tmp, "vreemd.zip")
        with zipfile.ZipFile(vreemd, "w") as z:
            z.writestr("project.json", json.dumps({"kind": "playlist"}))
        with self.assertRaises(ValueError):
            pr2.import_zip(vreemd)
        # een lied dat naar een bestand buiten de zip wijst of geen audio is: overgeslagen, geteld
        raar = os.path.join(self.tmp, "raar.zip")
        with zipfile.ZipFile(raar, "w") as z:
            z.writestr("project.json", json.dumps({"kind": "project", "project": {"name": "Raar"}, "songs": [
                {"file": "../../buiten.wav", "meta": {}}, {"file": "audio/kapot.wav", "meta": {"mode": "<script>"}}]}))
            z.writestr("audio/kapot.wav", b"geen audio")
        r = pr2.import_zip(raar)
        self.assertEqual((r["songs"], r["without_audio"], r["project"]["name"]), (0, 2, "Raar"))

    def test_grenzen_van_een_zip(self):
        """Eindronde B2 (19 dec): vijf rijen die naar hetzelfde bestand wijzen maakten vijf nummers."""
        ander = Library(os.path.join(self.tmp, "andere_pc"))
        pr2 = projects.Projects(ander.root, ander)
        with open(toon(os.path.join(self.tmp, "een.flac"), seconds=2.0), "rb") as f:
            audio = f.read()
        zelfde = os.path.join(self.tmp, "zelfde.zip")
        with zipfile.ZipFile(zelfde, "w") as z:
            z.writestr("project.json", json.dumps({"kind": "project", "project": {"name": "Zelfde"},
                                                   "songs": [{"file": "audio/a.flac", "meta": {}}] * 5}))
            z.writestr("audio/a.flac", audio)
        r = pr2.import_zip(zelfde)
        self.assertEqual((r["songs"], r["without_audio"]), (1, 4))
        with mock.patch.object(projects, "SONGS_MAX", 3), self.assertRaises(ValueError) as e:
            pr2.import_zip(zelfde)
        self.assertIn("more than 3 songs", str(e.exception))
        with mock.patch.object(projects, "MAX_BYTES", 100):  # een te groot bestand in de zip: overgeslagen, geteld
            r = pr2.import_zip(zelfde)
        self.assertEqual((r["songs"], r["without_audio"]), (0, 5))

    def test_rommel_in_de_meta_van_een_zip(self):
        m = projects.clean_song({"title": "  x  " * 50, "mode": "hack", "rating": 99, "tags": "geen lijst",
                                 "remix": {"keep": 0.5, "diep": {"a": 1}}, "onbekend": 1, "style": ["lijst"]})
        self.assertEqual(m["mode"], "import")
        self.assertEqual(m["rating"], 5)
        self.assertEqual(m["tags"], [])
        self.assertEqual(m["remix"], {"keep": 0.5})
        self.assertNotIn("onbekend", m)
        self.assertNotIn("style", m)
        self.assertLessEqual(len(m["title"]), 80)


class ProjectRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(server.app)

    def tearDown(self):
        for p in self.c.get("/api/projects").json()["items"]:
            self.c.delete(f"/api/projects/{p['id']}")

    def test_routes(self):
        p = self.c.post("/api/projects", json={"name": "Nachtrit", "activate": True}).json()
        self.assertEqual(self.c.get("/api/projects").json()["active"], p["id"])
        self.assertEqual(self.c.post("/api/projects", json={"name": "nachtrit"}).status_code, 400)
        r = self.c.patch(f"/api/projects/{p['id']}", json={"notes": "n", "settings": {"tab": "cover"}})
        self.assertEqual((r.json()["notes"], r.json()["settings"]), ("n", {"tab": "cover"}))
        self.assertEqual(self.c.patch("/api/projects/bestaatniet", json={"notes": "x"}).status_code, 404)
        self.assertEqual(self.c.post("/api/projects/active", json={"id": ""}).json(), {"active": ""})
        self.assertEqual(self.c.post("/api/projects/active", json={"id": "bestaatniet"}).status_code, 404)
        self.assertEqual(self.c.get(f"/api/projects/{p['id']}/export?audio=ogg").status_code, 400)
        r = self.c.get(f"/api/projects/{p['id']}/export?audio=none")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Nachtrit.zip", r.headers["content-disposition"])
        terug = self.c.post("/api/projects/import", files={"file": ("Nachtrit.zip", r.content, "application/zip")})
        self.assertEqual(terug.json()["project"]["name"], "Nachtrit (2)")
        self.assertEqual(self.c.post("/api/projects/import", files={"file": ("x.zip", b"rommel")}).status_code, 400)
        self.assertEqual(self.c.put("/api/library/20990101-000000-00/project", json={"project": ""}).status_code, 404)
        self.assertEqual(self.c.delete(f"/api/projects/{p['id']}").json(), {"songs": 0})
        self.assertEqual(self.c.delete(f"/api/projects/{p['id']}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
