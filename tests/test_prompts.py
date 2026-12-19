"""M6a (16 dec): genre-sjablonen, eigen prompts en de geschiedenis. Zonder GPU.

  venv_rocm python -m unittest tests.test_prompts   (vanuit de studiomap)
"""
import json
import os
import shutil
import tempfile
import unittest

from tests import TestClient

from app import prompts, server
from app.jobs import Job


class SjablonenTest(unittest.TestCase):
    def test_77_sjablonen_uit_astral_song_lab(self):
        t = prompts.templates()
        self.assertEqual(len(t), 77)  # 76 uit Astral Song Lab; 17 dec: Trance & Psy herschikt (−3 psy, +4 trance)
        self.assertEqual(len({x["category"] for x in t}), 11)
        self.assertTrue(all(x["style"] and x["genre"] and x["name"] for x in t))
        goa = next(x for x in t if x["genre"] == "Goa Trance")
        self.assertIn("acid 303 lead", goa["style"])
        # 17 dec: "psy toestanden mogen er wel bij maar dat zijn geen genres die de meeste mensen gaan gebruiken"
        trance = [x["genre"] for x in t if x["category"] == "Trance & Psy"]
        self.assertEqual(sum(1 for g in trance if "Psy" in g or "Goa" in g), 2)
        self.assertEqual(len(trance), 7)
        self.assertEqual(next(x for x in t if x["genre"] == "Psybient")["category"], "Ambient & Cinematic")
        # geen artiestennamen in een release (17 dec: "pat krimson style" in een preset, "Klaus Schulze" hier)
        for naam in ("schulze", "krimson"):
            self.assertFalse(any(naam in x["style"].lower() for x in t), naam)

    def test_elk_sjabloon_een_vast_id(self):
        # presetlijst (17 dec): verbergen gaat op id; een betere stijltekst in een latere versie houdt hem verborgen
        t = prompts.templates()
        self.assertEqual(len({x["id"] for x in t}), 77)
        self.assertTrue(all(x["id"].startswith("tpl:") for x in t))
        self.assertEqual([x["id"] for x in prompts.templates()], [x["id"] for x in t])
        anders = dict(t[0], style="iets heel anders")
        self.assertEqual(prompts.template_id(anders), t[0]["id"])

    def test_instrumenten_en_tags_uit_astral_song_lab(self):
        p = prompts.parts()
        self.assertEqual((len(p["instruments"]), sum(map(len, p["instruments"].values()))), (9, 122))
        self.assertEqual((len(p["tags"]), sum(map(len, p["tags"].values()))), (4, 29))
        self.assertIn("303 acid bass", p["instruments"]["Electronic"])
        self.assertIn("[Chorus]", p["tags"]["Structural Tags"])


class PromptsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_prompts_")
        self.metas = []
        self.p = prompts.Prompts(self.tmp, seed=lambda: self.metas)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_bewaren_zonder_dubbels(self):
        a = self.p.save("Nachtrit", "dub,  melodica ,  warm bass", "Mijn dub")
        self.assertEqual((a["name"], a["style"], a["category"]), ("Nachtrit", "dub, melodica , warm bass", "Mijn dub"))
        b = self.p.save("Andere naam", "DUB, melodica , warm bass")  # zelfde stijl: geen tweede
        self.assertEqual((b["id"], b["name"], b["category"]), (a["id"], "Andere naam", "Mijn dub"))
        self.assertEqual(len(self.p.saved()), 1)
        zonder_naam = self.p.save("", "psybient, slow, deep pads, field recordings, 90 BPM")
        self.assertEqual(zonder_naam["name"], "psybient, slow, deep pads, field")
        with self.assertRaises(ValueError):
            self.p.save("leeg", "   ")

    def test_aanpassen_en_wissen(self):
        a = self.p.save("x", "dub")
        self.assertTrue(self.p.update(a["id"], {"favorite": True, "category": "  Dub  "})["favorite"])
        self.assertEqual(self.p.saved()[0]["category"], "Dub")
        with self.assertRaises(ValueError):
            self.p.update(a["id"], {"style": " "})
        self.p.delete(a["id"])
        self.assertEqual(self.p.saved(), [])
        with self.assertRaises(KeyError):
            self.p.delete(a["id"])
        with self.assertRaises(KeyError):
            self.p.update("bestaatniet", {"name": "y"})

    def test_exporteren_en_importeren(self):
        self.p.save("Een", "dub", "A")
        self.p.update(self.p.saved()[0]["id"], {"favorite": True})
        export = self.p.export()
        ander = prompts.Prompts(os.path.join(self.tmp, "ander"))
        self.assertEqual(ander.import_items(export["prompts"]), {"added": 1, "skipped": 0})
        self.assertEqual(ander.import_items(export["prompts"]), {"added": 0, "skipped": 1})  # 2x = niets nieuw
        self.assertEqual(ander.saved()[0]["name"], "Een")
        self.assertTrue(ander.saved()[0]["favorite"])
        # een gewone lijst teksten of rommel mag ook
        self.assertEqual(ander.import_items(["techno, 132 BPM", {"style": ""}, 5, {"name": "x"}]),
                         {"added": 1, "skipped": 3})

    def test_verbergen_en_terughalen(self):
        self.assertEqual(self.p.hidden(), [])  # nog geen bestand
        self.p.set_hidden("tpl:a", True)
        self.p.set_hidden("yue2:punk", True)
        self.assertEqual(self.p.set_hidden("tpl:a", True), ["yue2:punk", "tpl:a"])  # 2x = 1x
        self.assertEqual(prompts.Prompts(self.tmp).hidden(), ["yue2:punk", "tpl:a"])  # bewaard
        self.assertEqual(self.p.set_hidden("yue2:punk", False), ["tpl:a"])
        self.assertEqual(self.p.set_hidden("bestaatniet", False), ["tpl:a"])
        self.assertEqual(self.p.show_all(), [])
        self.assertEqual(self.p.hidden(), [])
        with open(self.p.hidden_file, "w", encoding="utf-8") as f:
            f.write("{kapot")
        self.assertEqual(self.p.hidden(), [])  # een kapot bestand = niets verborgen, geen fout

    def test_geschiedenis_start_uit_de_bibliotheek(self):
        self.metas[:] = [{"style": "dub", "mode": "create", "profile": "standard", "created": "2026-12-01T10:00:00"},
                         {"style": "trip-hop", "mode": "cover", "profile": "yue2", "created": "2026-12-02T10:00:00"},
                         {"style": "Dub", "mode": "remix", "profile": "xl", "created": "2026-12-03T10:00:00"},
                         {"style": "", "mode": "import", "created": "2026-12-04T10:00:00"}]
        h = self.p.history()
        self.assertEqual([(x["style"], x["count"], x["mode"]) for x in h], [("Dub", 2, "remix"), ("trip-hop", 1, "cover")])
        self.metas.clear()  # het bestand bestaat nu: niet opnieuw vanuit de bibliotheek
        self.assertEqual(len(self.p.history()), 2)

    def test_eerste_taak_voor_de_geschiedenis_ooit_geopend_was(self):
        self.metas[:] = [{"style": "dub", "mode": "create", "profile": "standard", "created": "2026-12-01T10:00:00"}]
        self.p.remember("techno", "create", "standard")
        self.assertEqual([x["style"] for x in self.p.history()], ["techno", "dub"])

    def test_onthouden_vooraan_en_tellen(self):
        self.p.remember("dub", "create", "standard")
        self.p.remember("techno", "create", "standard")
        self.p.remember("  DUB ", "remix", "xl")
        h = self.p.history()
        self.assertEqual([(x["style"], x["count"], x["mode"]) for x in h], [("DUB", 2, "remix"), ("techno", 1, "create")])
        self.p.remember("", "create", "standard")
        self.assertEqual(len(self.p.history()), 2)
        self.p.forget(h[1]["id"])
        self.assertEqual([x["style"] for x in self.p.history()], ["DUB"])
        with self.assertRaises(KeyError):
            self.p.forget("bestaatniet")

    def test_geschiedenis_heeft_een_plafond(self):
        for i in range(prompts.HISTORY_MAX + 5):
            self.p.remember(f"stijl {i}", "create", "standard")
        h = self.p.history()
        self.assertEqual((len(h), h[0]["style"]), (prompts.HISTORY_MAX, f"stijl {prompts.HISTORY_MAX + 4}"))


class Vanger:
    def __call__(self, req, meta):
        return Job(id="t1", kind="create")


class PromptRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(server.app)

    def setUp(self):
        self._oud = server.runner.submit
        server.runner.submit = Vanger()

    def tearDown(self):
        server.runner.submit = self._oud

    def test_routes(self):
        alles = self.c.get("/api/prompts").json()
        self.assertEqual(len(alles["templates"]), 77)
        p = self.c.post("/api/prompts", json={"name": "Mijn dub", "style": "dub, melodica"}).json()
        self.assertEqual(self.c.patch(f"/api/prompts/{p['id']}", json={"favorite": True}).json()["favorite"], True)
        self.assertEqual(self.c.post("/api/prompts", json={"style": " "}).status_code, 400)
        r = self.c.get("/api/prompts/export")
        self.assertIn("attachment", r.headers["content-disposition"])
        self.assertEqual(json.loads(r.content)["prompts"][0]["name"], "Mijn dub")
        self.assertEqual(self.c.post("/api/prompts/import", json={"items": ["techno, 132 BPM"]}).json()["added"], 1)
        self.assertEqual(self.c.delete(f"/api/prompts/{p['id']}").status_code, 200)
        self.assertEqual(self.c.delete(f"/api/prompts/{p['id']}").status_code, 404)

    def test_presets_verbergen(self):
        alles = self.c.get("/api/prompts").json()
        tpl = alles["templates"][0]["id"]
        yue = self.c.get("/api/status").json()["cover"]["presets"][0]
        self.assertEqual(yue["id"], f"yue2:{yue['key']}")
        self.assertEqual(self.c.post("/api/presets/hidden", json={"id": tpl}).json()["hidden"], [tpl])
        self.assertEqual(self.c.post("/api/presets/hidden", json={"id": yue["id"]}).json()["hidden"], [tpl, yue["id"]])
        self.assertEqual(self.c.get("/api/prompts").json()["hidden"], [tpl, yue["id"]])
        self.assertEqual(self.c.post("/api/presets/hidden", json={"id": tpl, "hidden": False}).json()["hidden"], [yue["id"]])
        # alleen ingebouwde stijlen: een eigen prompt verlaat de lijst met Delete
        self.assertEqual(self.c.post("/api/presets/hidden", json={"id": "tpl:bestaatniet"}).status_code, 404)
        self.assertEqual(self.c.delete("/api/presets/hidden").json(), {"hidden": []})
        self.assertEqual(self.c.get("/api/prompts").json()["hidden"], [])

    def test_een_taak_komt_in_de_geschiedenis(self):
        keys = [m["key"] for m in self.c.get("/api/status").json()["models"] if m["backend"] == "ace"]
        if not keys:
            self.skipTest("geen ACE-model geïnstalleerd")
        r = self.c.post("/api/create", json={"profile": keys[0], "style": "minimal dub techno, 118 BPM"})
        self.assertEqual(r.status_code, 200, r.text)
        h = self.c.get("/api/prompts").json()["history"]
        self.assertEqual((h[0]["style"], h[0]["mode"], h[0]["profile"]), ("minimal dub techno, 118 BPM", "create", keys[0]))
        self.assertEqual(self.c.delete(f"/api/prompts/history/{h[0]['id']}").status_code, 200)
        # een geweigerde aanvraag komt er niet in
        self.c.post("/api/create", json={"profile": keys[0], "style": "", "lyrics": ""})
        self.assertNotIn("", [x["style"] for x in self.c.get("/api/prompts").json()["history"]])


if __name__ == "__main__":
    unittest.main()
