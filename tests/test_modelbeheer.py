"""M3 (16 dec): instellingen, modelcatalogus, eigen sounds, downloaden. Zonder GPU en zonder internet: een tijdelijke
modelmap en een nagebootst downloadproces.

  venv_rocm python -m unittest tests.test_modelbeheer   (vanuit de studiomap)
"""

import json
import os
import shutil
import tempfile
import threading
import time
import unittest

TMP = tempfile.mkdtemp(prefix="ace_modelbeheer_")
os.environ.setdefault("MUSICLAB_LIBRARY", os.path.join(TMP, "library"))  # vóór de import van de server

from tests import TestClient  # noqa: E402

from app import downloads, loras, models, server, settings  # noqa: E402
from app.backends.ace import AceBackend  # noqa: E402
from app.jobs import DEFAULT_RATES, Job, Timing  # noqa: E402

GEWICHT = "model.safetensors"


def maak_model(root, naam, bestand=GEWICHT):
    os.makedirs(os.path.join(root, naam), exist_ok=True)
    with open(os.path.join(root, naam, bestand), "wb") as f:
        f.write(b"x" * 10)


class TijdelijkeModelmap(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_mm_")
        self.ckpt = os.path.join(self.tmp, "checkpoints")
        os.makedirs(self.ckpt)
        self._oud = models.CHECKPOINTS
        models.CHECKPOINTS = self.ckpt

    def tearDown(self):
        models.CHECKPOINTS = self._oud
        shutil.rmtree(self.tmp, ignore_errors=True)

    def startpakket(self):
        for deel in models.STARTER_PARTS:
            maak_model(self.ckpt, deel)


class InstellingenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_inst_")
        self._oud = settings.FILE
        settings.FILE = os.path.join(self.tmp, "settings.json")
        self._env = os.environ.pop("MUSICLAB_YUE_HOME", None)

    def tearDown(self):
        settings.FILE = self._oud
        if self._env is not None:
            os.environ["MUSICLAB_YUE_HOME"] = self._env
        os.environ.pop("MUSICLAB_YUE_HOME", None) if self._env is None else None
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_standaard_dan_bestand_dan_omgeving(self):
        self.assertEqual(settings.load()["yue_home"], settings.DEFAULTS["yue_home"])
        yue = os.path.join(self.tmp, "yue")
        os.makedirs(yue)
        settings.save({"yue_home": yue})
        self.assertEqual(settings.load()["yue_home"], yue)
        os.environ["MUSICLAB_YUE_HOME"] = r"E:\andere"
        try:
            self.assertEqual(settings.load()["yue_home"], r"E:\andere")
            self.assertIn("yue_home", settings.overridden())
        finally:
            del os.environ["MUSICLAB_YUE_HOME"]

    def test_bewaren_alleen_paden_en_laat_de_rest_staan(self):
        with open(settings.FILE, "w", encoding="utf-8") as f:
            json.dump({"loras": [{"path": "x"}]}, f)
        bib = os.path.join(self.tmp, "bib")  # bestaat nog niet, de map erboven wel: de studio maakt hem
        settings.save({"library": bib, "port": 1, "loras": [], "yue_home": "   "})
        data = settings.file_values()
        self.assertEqual(data["library"], bib)
        self.assertNotIn("port", data)                 # niet via de pagina te zetten
        self.assertEqual(data["loras"], [{"path": "x"}])  # de eigen LoKr-lijst blijft
        self.assertNotIn("yue_home", data)             # leeg = niet veranderen

    def test_paden_worden_gecontroleerd(self):
        """Eindronde A2 (19 dec): met & in ace_root voerde het startbestand een commando uit; een netwerkpad kwam
        vooraan in Pythons importpad. Een geweigerd pad = niets bewaard, met een zin over waarom."""
        ace = os.path.join(self.tmp, "ACE-Step-1.5")
        os.makedirs(ace)
        fout = {
            "ace_root": [r"relatief\pad", r"\\server\deel\ace", ace, os.path.join(self.tmp, "x & calc")],
            "yue_home": [os.path.join(self.tmp, "bestaat-niet")],
            "library": [os.path.join(self.tmp, "a", "b", "c"), "C:\\bib!"],
        }
        for key, paden in fout.items():
            for pad in paden:
                with self.assertRaises(ValueError, msg=pad) as e:
                    settings.save({key: pad})
                self.assertIn(key, e.exception.args[0])
        self.assertEqual(settings.file_values(), {})  # niets geschreven
        self.assertIn("acestep", settings.check("ace_root", ace))
        self.assertIn("&", settings.check("library", os.path.join(self.tmp, "Music & AI")))
        os.makedirs(os.path.join(ace, "acestep"))
        settings.save({"ace_root": ace, "library": os.path.join(self.tmp, "bib")})
        self.assertEqual(settings.file_values()["ace_root"], ace)
        # een pad dat al bewaard is, wordt niet opnieuw gekeurd (een oude map met & erin blijft gewoon werken)
        with open(settings.FILE, "w", encoding="utf-8") as f:
            json.dump({"library": "D:\\Music & AI"}, f)
        settings.save({"library": "D:\\Music & AI", "ace_root": ace})
        self.assertEqual(settings.file_values()["ace_root"], ace)


class CatalogusTest(TijdelijkeModelmap):
    def test_elke_download_is_vastgepind(self):
        """Eindronde L3 (19 dec): een vaste versie per repo, geen 'wat er vandaag op main staat'."""
        for item in models.CATALOG:
            self.assertRegex(item.revision, r"^[0-9a-f]{40}$", item.key)

    def test_niets_geinstalleerd(self):
        self.assertFalse(models.starter_ok())
        self.assertFalse(any(models.dit_available(d.key) for d in models.DITS))

    def test_xl_zonder_startpakket_telt_niet(self):
        """Anders downloadt ACE-Step bij het laden zelf ~10 GB (init_service_downloads.py:31)."""
        maak_model(self.ckpt, "acestep-v15-xl-turbo")
        self.assertTrue(models.installed("xl"))
        self.assertFalse(models.dit_available("xl"))
        self.startpakket()
        self.assertTrue(models.dit_available("xl"))
        self.assertTrue(models.dit_available("standard"))

    def test_map_zonder_gewichten_of_met_marker_telt_niet(self):
        self.startpakket()
        maak_model(self.ckpt, "acestep-v15-sft", "config.json")  # alleen een config: half binnen
        self.assertFalse(models.dit_available("sft"))
        maak_model(self.ckpt, "acestep-v15-sft")
        self.assertTrue(models.dit_available("sft"))
        open(models.downloading_marker("sft"), "w").close()  # download loopt nog / brak af
        self.assertFalse(models.dit_available("sft"))
        self.assertTrue(next(s for s in models.status() if s["key"] == "sft")["broken_off"])

    def test_songwriter_valt_terug_op_wat_er_is(self):
        self.startpakket()  # heeft alleen de 1.7B
        std = models.DIT_BY_KEY["standard"]
        self.assertEqual(models.songwriter_for(std, ram_gb=32), "acestep-5Hz-lm-1.7B")
        maak_model(self.ckpt, "acestep-5Hz-lm-4B")
        self.assertEqual(models.songwriter_for(std, ram_gb=32), "acestep-5Hz-lm-4B")
        self.assertEqual(models.songwriter_for(models.DIT_BY_KEY["xl"], ram_gb=32), "acestep-5Hz-lm-1.7B")  # gemeten

    def test_weinig_geheugen_neemt_de_kleinere_songwriter(self):
        """21 dec, gemeten: met de 4B houdt de studio ±20 GB RAM in gebruik, met de 1.7B ±13 GB. Onder 24 GB RAM de
        1.7B; de 4B alleen als er niets anders is."""
        from unittest import mock
        self.startpakket()
        maak_model(self.ckpt, "acestep-5Hz-lm-4B")
        std = models.DIT_BY_KEY["standard"]
        self.assertEqual(models.songwriter_for(std, ram_gb=15.9), "acestep-5Hz-lm-1.7B")
        self.assertEqual(models.songwriter_for(std, ram_gb=31.1), "acestep-5Hz-lm-4B")
        with mock.patch.object(models, "pc_ram_gb", return_value=15.9):
            self.assertEqual(models.songwriter_for(std), "acestep-5Hz-lm-1.7B")
            self.assertIn("uses the 1.7B", next(s for s in models.status() if s["key"] == "lm_4b")["what"])
        with mock.patch.object(models, "pc_ram_gb", return_value=None):  # niet te lezen: zoals vroeger
            self.assertEqual(models.songwriter_for(std), "acestep-5Hz-lm-4B")
            self.assertNotIn("uses the 1.7B", next(s for s in models.status() if s["key"] == "lm_4b")["what"])


class SoundsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_loras_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_map_en_instellingen(self):
        d = os.path.join(self.tmp, "loras")
        maak_model(d, "Dub Sound", "adapter.safetensors")
        maak_model(d, "leeg", "notes.txt")  # geen adapter
        maak_model(d, "XL ding", "lokr_weights.safetensors")
        with open(os.path.join(d, "XL ding", "studio.json"), "w", encoding="utf-8") as f:
            json.dump({"label": "Mijn XL-sound", "fits": ["xl"]}, f)
        elders = os.path.join(self.tmp, "elders")
        maak_model(elders, "goa", "lokr_weights.safetensors")
        s = {"loras_dir": d, "loras": [{"key": "goa-sound", "label": "Goa", "path": os.path.join(elders, "goa")},
                                        {"path": os.path.join(self.tmp, "bestaat-niet")}]}
        gevonden = {x["key"]: x for x in loras.find(s)}
        self.assertEqual(set(gevonden), {"goa-sound", "dub-sound", "mijn-xl-sound"})
        self.assertEqual(gevonden["goa-sound"]["fits"], ["2b"])  # standaard: 2B
        self.assertEqual(gevonden["mijn-xl-sound"]["fits"], ["xl"])
        self.assertEqual(loras.by_key("dub-sound", s)["label"], "Dub Sound")
        self.assertIsNone(loras.by_key("leeg", s))

    def test_getraind_model_uit_de_naam_van_het_basismodel(self):
        # 6b (16 dec): techno op XL turbo getraind klonk slecht op XL best -> de studio moet het juiste model weten
        self.assertEqual(loras.trained_model("ACE-Step/acestep-v15-xl-sft"), "xl_best")
        self.assertEqual(loras.trained_model("/root/checkpoints/acestep-v15-xl-turbo"), "xl")
        self.assertEqual(loras.trained_model("C:\\ckpt\\acestep-v15-sft\\"), "sft")
        self.assertEqual(loras.trained_model("ACE-Step/Ace-Step1.5"), "standard")
        for onbekend in ("", None, "iets/anders", "ACE-Step/ACE-Step-v1-3.5B"):
            self.assertIsNone(loras.trained_model(onbekend))

    def test_model_en_familie_uit_adapter_config(self):
        d = os.path.join(self.tmp, "loras")

        def lora(naam, base, studio=None):
            maak_model(d, naam, "adapter_model.safetensors")
            with open(os.path.join(d, naam, "adapter_config.json"), "w", encoding="utf-8") as f:
                json.dump({"peft_type": "LORA", "base_model_name_or_path": base}, f)
            if studio:
                with open(os.path.join(d, naam, "studio.json"), "w", encoding="utf-8") as f:
                    json.dump(studio, f)
        lora("techno", "/root/checkpoints/acestep-v15-xl-turbo")
        lora("trance", "ACE-Step/acestep-v15-xl-sft", {"label": "Trance", "model": "xl"})  # studio.json wint
        lora("raar", "iets/onbekends")
        maak_model(d, "goa", "lokr_weights.safetensors")  # een LoKr zonder adapter_config
        g = {x["key"]: x for x in loras.find({"loras_dir": d})}
        self.assertEqual((g["techno"]["model"], g["techno"]["fits"]), ("xl", ["xl"]))  # geen studio.json meer nodig
        self.assertEqual((g["trance"]["model"], g["trance"]["fits"]), ("xl", ["xl"]))
        self.assertEqual((g["raar"]["model"], g["raar"]["fits"]), (None, ["2b"]))
        self.assertEqual((g["goa"]["model"], g["goa"]["fits"]), (None, ["2b"]))

    def test_triggerwoord_uit_studio_json_metadata_of_readme(self):
        d = os.path.join(self.tmp, "loras")
        maak_model(d, "eigen", "adapter_model.safetensors")
        with open(os.path.join(d, "eigen", "studio.json"), "w", encoding="utf-8") as f:
            json.dump({"trigger": "mijn_klank"}, f)
        maak_model(d, "ryan", "adapter_model.safetensors")
        with open(os.path.join(d, "ryan", "techno-xl-v1.metadata.json"), "w", encoding="utf-8") as f:
            json.dump({"inference": {"primary_trigger_word": "roti-t3kn0"}}, f)
        maak_model(d, "louis", "adapter_model.safetensors")
        with open(os.path.join(d, "louis", "README.md"), "w", encoding="utf-8") as f:
            f.write("# 90s Trance\n\nTrigger word: **`ys_trance90s`** (put it first in the caption).\n")
        maak_model(d, "zonder", "lokr_weights.safetensors")
        g = {x["key"]: x["trigger"] for x in loras.find({"loras_dir": d})}
        self.assertEqual(g, {"eigen": "mijn_klank", "ryan": "roti-t3kn0", "louis": "ys_trance90s", "zonder": None})

    def test_vaste_sleutel_in_studio_json(self):
        # de naam mag korter worden zonder dat oude nummers hun klank kwijt zijn
        d = os.path.join(self.tmp, "loras")
        maak_model(d, "techno-xl", "adapter_model.safetensors")
        with open(os.path.join(d, "techno-xl", "studio.json"), "w", encoding="utf-8") as f:
            json.dump({"label": "Techno", "key": "techno-xl-trigger-roti-t3kn0"}, f)
        (x,) = loras.find({"loras_dir": d})
        self.assertEqual((x["key"], x["label"]), ("techno-xl-trigger-roti-t3kn0", "Techno"))

    def test_triggerwoord_vooraan_en_nooit_dubbel(self):
        w, z = loras.with_trigger, loras.without_trigger
        self.assertEqual(w("driving techno", "roti-t3kn0"), "roti-t3kn0, driving techno")
        self.assertEqual(w("roti-t3kn0, driving techno", "roti-t3kn0"), "roti-t3kn0, driving techno")
        self.assertEqual(w("driving, ROTI-T3KN0, techno", "roti-t3kn0"), "roti-t3kn0, driving, techno")
        self.assertEqual(w("roti-t3kn0 driving techno", "roti-t3kn0"), "roti-t3kn0, driving techno")
        self.assertEqual(w("", "roti-t3kn0"), "roti-t3kn0")
        self.assertEqual(w("dub", None), "dub")
        self.assertEqual(z("roti-t3kn0, driving techno", "roti-t3kn0"), "driving techno")
        self.assertEqual(z("techno,  dark", "roti-t3kn0"), "techno,  dark")  # niets te doen = onaangeroerd
        self.assertEqual(z("roti-t3kn0x, dark", "roti-t3kn0"), "roti-t3kn0x, dark")  # een ander woord blijft


class NepProces:
    """Plaats van het downloadproces. downloads.py leest eerst stdout tot het einde en wacht dan: hier blokkeert die
    read() tot de toets het proces laat eindigen (vrij) of tot kill(). Pas dan verschijnt de modelmap."""

    def __init__(self, maak, klaar=True):
        self.maak, self.klaar, self.gedood = maak, klaar, False
        self.returncode = None
        self.vrij = threading.Event()
        proces = self

        class Uitvoer:
            def read(self):
                proces.vrij.wait(5)
                if proces.gedood:
                    proces.returncode = 1
                    return ""
                if proces.klaar:
                    proces.maak()
                proces.returncode = 0 if proces.klaar else 1
                return "[download] done\n" if proces.klaar else "Error: 404\n"

        self.stdout = Uitvoer()

    def wait(self):
        return self.returncode

    def kill(self):
        self.gedood = True
        self.vrij.set()


class DownloadTest(TijdelijkeModelmap):
    def setUp(self):
        super().setUp()
        self._popen, self._vrij = downloads.subprocess.Popen, downloads._free_bytes
        downloads._free_bytes = lambda p: 100e9
        self.procs = []

    def tearDown(self):
        downloads.subprocess.Popen, downloads._free_bytes = self._popen, self._vrij
        super().tearDown()

    def nep_popen(self, klaar=True):
        def popen(cmd, **kw):
            self.assertEqual(cmd[1:3], ["-m", "app.download_worker"])
            p = NepProces(lambda: maak_model(self.ckpt, "acestep-5Hz-lm-0.6B"), klaar)
            self.procs.append(p)
            return p
        downloads.subprocess.Popen = popen

    def wacht(self, dl, key):
        eind = time.time() + 5
        while dl.jobs[key].state == "running" and time.time() < eind:
            time.sleep(0.02)
        return dl.jobs[key].state

    def test_download_klaar_haalt_de_marker_weg(self):
        self.nep_popen()
        gemeld = []
        dl = downloads.Downloads(on_done=gemeld.append)
        info = dl.start("lm_06b", files=[("model.safetensors", 10)])
        self.assertEqual((info["state"], info["total_gb"]), ("running", 0.0))
        self.assertTrue(os.path.exists(models.downloading_marker("lm_06b")))
        self.assertFalse(models.installed("lm_06b"))  # tijdens de download: nooit "geïnstalleerd"
        self.procs[0].vrij.set()
        self.assertEqual(self.wacht(dl, "lm_06b"), "done")
        self.assertTrue(models.installed("lm_06b"))
        self.assertEqual(gemeld, ["lm_06b"])
        with self.assertRaises(ValueError):
            dl.start("lm_06b", files=[])  # al geïnstalleerd

    def test_stop_laat_de_marker_staan(self):
        self.nep_popen()
        dl = downloads.Downloads()
        dl.start("lm_06b", files=[("model.safetensors", 10)])
        dl.stop("lm_06b")
        self.assertEqual(self.wacht(dl, "lm_06b"), "stopped")
        self.assertTrue(os.path.exists(models.downloading_marker("lm_06b")))
        self.assertFalse(models.installed("lm_06b"))

    def test_mislukt(self):
        self.nep_popen(klaar=False)
        dl = downloads.Downloads()
        dl.start("lm_06b", files=[("model.safetensors", 10)])
        self.procs[0].vrij.set()
        self.assertEqual(self.wacht(dl, "lm_06b"), "error")
        self.assertIn("404", dl.jobs["lm_06b"].error)

    def test_een_tegelijk_en_genoeg_ruimte(self):
        self.nep_popen()
        dl = downloads.Downloads()
        dl.start("lm_06b", files=[("model.safetensors", 10)])
        with self.assertRaises(ValueError) as e:
            dl.start("scragvae", files=[("x", 10)])
        self.assertIn("One at a time", str(e.exception))
        dl.stop("lm_06b")
        self.wacht(dl, "lm_06b")
        downloads._free_bytes = lambda p: 5e9
        with self.assertRaises(ValueError) as e:
            dl.start("xl", files=[("model-1.safetensors", int(20e9))])
        self.assertIn("Not enough space", str(e.exception))
        self.assertFalse(os.path.exists(models.downloading_marker("xl")))

    def test_voortgang_telt_halve_bestanden_mee(self):
        self.nep_popen()
        dl = downloads.Downloads()
        dl.start("lm_06b", files=[("model.safetensors", 100), ("config.json", 100)])
        d = dl.jobs["lm_06b"]
        cache = os.path.join(d.target, ".cache", "huggingface", "download")
        os.makedirs(cache, exist_ok=True)
        with open(os.path.join(cache, "abc.incomplete"), "wb") as f:
            f.write(b"x" * 50)
        self.assertEqual(d.bytes_done(), 50)
        self.assertEqual(d.public()["progress"], 0.25)
        dl.stop("lm_06b")
        self.wacht(dl, "lm_06b")


class TijdenTest(unittest.TestCase):
    def test_nieuw_model_rekent_met_het_dichtstbijzijnde(self):
        r = dict(DEFAULT_RATES)
        self.assertEqual(AceBackend.rate(r, "standard", "codes"), r["standard:codes"])
        self.assertEqual(AceBackend.rate(r, "sft", "render_create"), r["xl_best:render_create"])  # 50 stappen
        self.assertEqual(AceBackend.rate(r, "xl_base", "render_remix"), r["xl_best:render_remix"])
        r["sft:render_create"] = 0.9
        self.assertEqual(AceBackend.rate(r, "sft", "render_create"), 0.9)  # na de eerste taak: het eigen tempo

    def test_tijden_leren_en_onthouden_ook_nieuwe_modellen(self):
        tmp = tempfile.mkdtemp(prefix="ace_tijd_")
        try:
            t = Timing(os.path.join(tmp, "_timing.json"))
            t.learn("sft:render_create", 0.9)
            self.assertEqual(Timing(os.path.join(tmp, "_timing.json")).rates["sft:render_create"], 0.9)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class EchteBibliotheekTest(unittest.TestCase):
    def test_toetsen_raken_de_echte_bibliotheek_niet(self):
        """16 dec: een toets zette een echte cover-taak in de echte wachtrij (zie tests/__init__.py)."""
        echt = os.path.normcase(os.path.abspath(os.path.join(settings.STUDIO, "library")))
        eigen = os.path.normcase(os.path.abspath(settings.file_values().get("library") or echt))
        for pad in (server.LIBRARY_DIR, server.runner.queue_file, server.runner.scores_root):
            pad = os.path.normcase(os.path.abspath(pad))
            self.assertFalse(pad.startswith(echt) or pad.startswith(eigen), pad)


class RoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(server.app)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)

    def test_modellen_systeem_instellingen(self):
        m = self.c.get("/api/models").json()
        self.assertEqual({i["key"] for i in m["items"]}, set(models.ITEMS))
        rijen = self.c.get("/api/system").json()
        self.assertTrue(any(r["name"] == "Graphics card" for r in rijen))
        s = self.c.get("/api/settings").json()
        self.assertEqual([p["key"] for p in s["paths"]], list(settings.EDITABLE))
        self.assertEqual(self.c.post("/api/models/bestaatniet/download").status_code, 404)
        self.assertEqual(self.c.post("/api/models/bestaatniet/stop").status_code, 404)

    def test_instellingen_bewaren_gaat_naar_het_bestand(self):
        tmp = tempfile.mkdtemp(prefix="ace_inst_route_")
        oud = settings.FILE
        settings.FILE = os.path.join(tmp, "settings.json")
        try:
            bib = os.path.join(tmp, "mijn bib")
            r = self.c.post("/api/settings", json={"library": bib}).json()
            self.assertTrue(r["restart"])
            self.assertEqual(settings.file_values()["library"], bib)
            r = self.c.post("/api/settings", json={"ace_root": "x & calc", "library": os.path.join(tmp, "andere")})
            self.assertEqual(r.status_code, 400)
            self.assertIn("Not saved. ACE-Step 1.5 folder: Use a full folder path", r.json()["detail"])
            self.assertEqual(settings.file_values()["library"], bib)  # ook de goede map niet: alles of niets
        finally:
            settings.FILE = oud
            shutil.rmtree(tmp, ignore_errors=True)

    def test_importeren_playlist_en_export_via_de_routes(self):
        import io
        import zipfile
        import numpy as np
        import soundfile as sf
        buf = io.BytesIO()
        sf.write(buf, (0.2 * np.sin(np.arange(48000) / 10)).astype("float32"), 48000, format="WAV")
        r = self.c.post("/api/library/import", files=[("files", ("Eigen track.wav", buf.getvalue(), "audio/wav")),
                                                      ("files", ("tekst.mp3", b"geen audio", "audio/mpeg"))]).json()
        self.assertEqual((len(r["imported"]), len(r["errors"])), (1, 1))
        song = r["imported"][0]
        p = self.c.post("/api/playlists", json={"name": "Proef"}).json()
        self.assertEqual(self.c.post(f"/api/playlists/{p['id']}/add", json={"entry_ids": [song]}).json()["items"],
                         [song])
        self.assertEqual(self.c.patch(f"/api/playlists/{p['id']}", json={"name": "Proef 2"}).json()["name"], "Proef 2")
        z = self.c.get(f"/api/playlists/{p['id']}/export")
        self.assertEqual(z.status_code, 200)
        self.assertIn("Proef%202.zip", z.headers.get("content-disposition", ""))  # RFC 5987, browsers decode it
        with zipfile.ZipFile(io.BytesIO(z.content)) as f:
            self.assertEqual(f.namelist(), ["01 Eigen track.mp3", "playlist.m3u8"])
        self.assertEqual([n for n in os.listdir(server.library.root) if n.startswith(("_export_", "_upload_"))], [])
        self.assertEqual(self.c.delete(f"/api/playlists/{p['id']}").status_code, 200)
        self.assertEqual(self.c.get("/api/playlists/bestaatniet/export").status_code, 404)

    def test_upload_in_cover_of_remix_blijft_in_de_bibliotheek(self):
        """16 dec: een nummer in de Cover-tab was weg na afsluiten. Nu een 'Imported' nummer, één keer."""
        import io
        import numpy as np
        import soundfile as sf
        buf = io.BytesIO()
        sf.write(buf, (0.2 * np.sin(np.arange(48000 * 6) / 7)).astype("float32"), 48000, format="WAV")
        a = self.c.post("/api/source", files={"file": ("Jolene.wav", buf.getvalue(), "audio/wav")}).json()
        b = self.c.post("/api/source", files={"file": ("Jolene kopie.wav", buf.getvalue(), "audio/wav")}).json()
        self.assertTrue(a["entry_id"])
        self.assertEqual((b["entry_id"], b["existing"]), (a["entry_id"], True))
        bib = {m["id"]: m for m in self.c.get("/api/library").json()}
        self.assertEqual((bib[a["entry_id"]]["mode"], bib[a["entry_id"]]["title"]), ("import", "Jolene"))

    def test_remix_versies_maal_batch(self):
        """16 dec: batch 2 gaf 4 nummers (2 versies per taak, niet te kiezen). Versions 1 x batch 2 = 2."""
        import io
        import numpy as np
        import soundfile as sf
        modellen = [m["key"] for m in self.c.get("/api/status").json()["models"] if m["backend"] == "ace"]
        if not modellen:
            self.skipTest("geen ACE-model geïnstalleerd")
        buf = io.BytesIO()
        sf.write(buf, (0.2 * np.sin(np.arange(48000 * 6) / 5)).astype("float32"), 48000, format="WAV")
        bron = self.c.post("/api/source", files={"file": ("bron.wav", buf.getvalue(), "audio/wav")}).json()
        gevangen = []
        oud = server.runner.submit
        server.runner.submit = lambda req, meta: (gevangen.append(req), Job(id=f"t{len(gevangen)}", kind="remix"))[1]
        try:
            r = self.c.post("/api/remix", json={"profile": modellen[0], "entry_id": bron["entry_id"], "style": "dub",
                                                "versions": 1, "batch": 2, "seed": 3})
            self.assertEqual(r.status_code, 200, r.text)
        finally:
            server.runner.submit = oud
        self.assertEqual([(q.versions, q.seed) for q in gevangen], [(1, 3), (1, 4)])

    def test_sound_voor_xl_past_niet_op_standard(self):
        oud = loras.find
        loras.find = lambda settings=None: [{"key": "xl-sound", "label": "XL sound", "path": TMP, "fits": ["xl"]}]
        try:
            modellen = {x["key"]: x for x in self.c.get("/api/status").json()["models"]}
            if "standard" not in modellen:
                self.skipTest("Standard niet geïnstalleerd")
            r = self.c.post("/api/create", json={"profile": "standard", "style": "dub", "lokr": "xl-sound"})
            self.assertEqual(r.status_code, 400)
            self.assertIn("does not fit", r.json()["detail"])
        finally:
            loras.find = oud


if __name__ == "__main__":
    unittest.main()
