"""M12 (17 dec): klanken (LoRA / LoKr) zoeken en downloaden van HuggingFace. Zonder internet: een nep-HuggingFace
(lijst, bestandslijst, bestanden uit een eigen map). feedback: "enkel regelen dat dit werkt, geen extra sounds downloaden,
dat test ik dan wel".

  venv_rocm python -m unittest tests.test_sounds   (vanuit de studiomap)
"""
import io
import json
import os
import shutil
import struct
import tempfile
import threading
import time
import unittest

import torch
from tests import TestClient
from safetensors.torch import save_file

from app import loras, server, sounds

LOUIS = {"id": "LouisAmas/acestep-1.5-xl-sft-lora-90s-trance", "author": "LouisAmas", "downloads": 76, "likes": 3,
         "tags": ["peft", "safetensors", "acestep", "ace-step-1.5", "lora", "music", "trance", "90s",
                  "base_model:ACE-Step/acestep-v15-xl-sft", "base_model:adapter:ACE-Step/acestep-v15-xl-sft",
                  "license:mit", "region:us"],
         "library": "peft", "updated": "2026-11-09", "license": "mit", "base": "ACE-Step/acestep-v15-xl-sft"}
RYAN = {"id": "ryanontheinside/techno-acestep1.5-xl-v1", "author": "ryanontheinside", "downloads": 300, "likes": 2,
        "tags": ["peft", "acestep", "acestep-5b", "audio", "lora", "music", "techno", "region:us"], "library": "peft",
        "license": None, "base": None, "updated": "2026-10-01"}
RYAN2B = dict(RYAN, id="ryanontheinside/techno-acestep1.5-v1", downloads=250,
              tags=["peft", "acestep", "acestep-2b", "audio", "lora", "music", "techno", "region:us"])
A2600 = {"id": "2600A/ace-step-v1-5-turbo-lora-dark-cybertrance-v0-71", "author": "2600A", "downloads": 40, "likes": 1,
         "tags": ["safetensors", "license:cc-by-4.0", "region:us"], "library": "", "license": None, "base": None}
V1 = {"id": "iemand/ace-step-v1-lora-rap", "author": "iemand", "downloads": 999, "likes": 0, "library": "peft",
      "tags": ["lora", "base_model:ACE-Step/ACE-Step-v1-3.5B", "base_model:adapter:ACE-Step/ACE-Step-v1-3.5B",
               "license:apache-2.0"], "license": "apache-2.0", "base": "ACE-Step/ACE-Step-v1-3.5B"}
MAIN = {"id": "ACE-Music/Ace-Step1.5", "author": "ACE-Music", "downloads": 125140, "likes": 1026,
        "tags": ["transformers", "acestep", "license:mit"], "library": "transformers", "license": "mit", "base": None}
NC = {"id": "x/acestep-xl-lora-jazz", "author": "x", "downloads": 60, "likes": 0, "library": "peft",
      "tags": ["lora", "acestep", "jazz", "license:cc-by-nc-4.0"], "license": "cc-by-nc-4.0", "base": None}
# 17 dec (A + B): de bestandsnamen komen mee met de lijst
LOUIS["files"] = ["adapter_config.json", "adapter_model.safetensors", "README.md", "samples/t3_goa.mp3"]
RYAN["files"] = ["adapter_config.json", "techno-xl-v1.safetensors", "techno-xl-v1.metadata.json", "README.md"]
RYAN2B = dict(RYAN2B, files=["adapter_config.json", "techno-v1.safetensors", "README.md"])
A2600["files"] = ["README.md", "epoch_620/adapter/adapter_config.json", "epoch_620/adapter/adapter_model.safetensors"]
V1["files"] = ["pytorch_lora_weights.safetensors", "README.md"]
MAIN["files"] = ["acestep-v15-turbo/model.safetensors", "vae/diffusion_pytorch_model.safetensors"]
NC["files"] = ["adapter_config.json", "adapter_model.safetensors"]
REGRIND = {"id": "mdmachine/ACEStep-XL-Regrind-V1", "author": "mdmachine", "downloads": 5420, "likes": 8, "library": "",
           "tags": ["gguf", "ace-step", "audio", "vae", "lora", "regrind",
                    "base_model:adapter:ACE-Music/acestep-v15-xl-turbo", "license:cc-by-nc-sa-4.0"],
           "license": "cc-by-nc-sa-4.0", "base": ["ACE-Step/acestep-v15-xl-turbo"],
           "files": ["README.md", "dit/acestep_xl_turbo_Regrind_V1.safetensors", "dit/regrind-Q4_K_M.gguf",
                     "lora/acestep_xl_turbo_lora_LayerRegrind_V7.safetensors", "vae/acestep_1.5_vae_Regrind_V10b.safetensors"]}
EUROBEAT = {"id": "tarn59/super_eurobeats_ACE_STEP-1.5-lora", "author": "tarn59", "downloads": 1553, "likes": 9,
            "library": "", "tags": ["lora", "ace-step", "license:apache-2.0"], "license": "apache-2.0", "base": None,
            "files": ["README.md", "adapter_model.safetensors", "images/product_1037841.jpg"]}
V1RAP = {"id": "ACE-Music/ACE-Step-v1-chinese-rap-LoRA", "author": "ACE-Music", "downloads": 855, "likes": 3,
         "library": "", "tags": ["lora", "ace-step", "license:apache-2.0"], "license": "apache-2.0", "base": None,
         "files": ["pytorch_lora_weights.safetensors"]}
ZIP = {"id": "walkis/Urban_LoRA_Reggaeton_ACESTEP_1-5_TURBO", "author": "walkis", "downloads": 3, "likes": 0,
       "library": "", "tags": ["lora", "license:mit"], "license": "mit", "base": None,
       "files": ["Urban_LoRA_Reggaeton_ACESTEP_1-5_TURBO.zip"]}
POOL = [LOUIS, RYAN, RYAN2B, A2600, V1, MAIN, NC, REGRIND, EUROBEAT, V1RAP, ZIP]


class NepHF:
    """Een paar repo's als mappen; _model_info en _fetch lezen daaruit en tellen wat er opgehaald wordt."""
    def __init__(self, root):
        self.root = root
        self.opgehaald = []
        self.koppen = []
        self.info = {}

    def repo(self, repo, files, **info):
        for path, data in files.items():
            p = os.path.join(self.root, repo, path)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        self.info[repo] = dict({"sha": "abc123", "tags": [], "license": None, "base": None, "private": False,
                                "gated": False}, **info,
                               files=[(path, len(d if isinstance(d, bytes) else d.encode("utf-8")))
                                      for path, d in files.items()])

    def model_info(self, repo):
        if repo not in self.info:
            raise OSError("404")
        return self.info[repo]

    def fetch(self, repo, path, revision, folder):
        self.opgehaald.append(path)
        dst = os.path.join(folder, path)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(os.path.join(self.root, repo, path), dst)
        return dst

    def header(self, repo, path, revision):
        """Zoals HuggingFace: alleen de kop van het bestand (namen, vormen, metadata)."""
        self.koppen.append(path)
        with open(os.path.join(self.root, repo, path), "rb") as f:
            n = struct.unpack("<Q", f.read(8))[0]
            h = json.loads(f.read(n))
        meta = h.pop("__metadata__", {})
        return {"tensors": {k: v["shape"] for k, v in h.items()}, "metadata": meta}


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_sounds_")
        self.loras = os.path.join(self.tmp, "loras")
        os.makedirs(self.loras)
        self.hf = NepHF(os.path.join(self.tmp, "hf"))
        self._oud = (sounds._list_models, sounds._model_info, sounds._fetch, sounds._header)
        sounds._list_models = lambda term: [dict(e) for e in POOL]
        sounds._model_info = self.hf.model_info
        sounds._fetch = self.hf.fetch
        sounds._header = self.hf.header
        sounds._pool.update(at=0.0, items=[])

    def tearDown(self):
        sounds._list_models, sounds._model_info, sounds._fetch, sounds._header = self._oud
        sounds._pool.update(at=0.0, items=[])
        shutil.rmtree(self.tmp, ignore_errors=True)

    def louis(self):
        self.hf.repo(LOUIS["id"], {
            "adapter_config.json": json.dumps({"base_model_name_or_path": "ACE-Step/acestep-v15-xl-sft",
                                               "peft_type": "LORA"}),
            "adapter_model.safetensors": b"\0" * 5000,
            "README.md": "# 90s trance\nTrigger word: `ys_trance90s`\nTrained on recordings that are under copyright.",
            "example_prompts.json": "[]", "samples/t3_goa.mp3": b"\1" * 9000},
            tags=LOUIS["tags"], license="mit", base=LOUIS["base"])


class HerkennenTest(Basis):
    def test_wat_een_klank_is(self):
        # geen v1 (ook niet "ACE-Step-v1-chinese-rap", 17 dec), geen hoofdmodel; de zip is een adapter-repo, maar
        # zonder bestand dat de studio kan laden (dat beslist choose, bij het zoeken)
        self.assertEqual([e["id"] for e in POOL if sounds.is_sound(e)],
                         [LOUIS["id"], RYAN["id"], RYAN2B["id"], A2600["id"], NC["id"], REGRIND["id"], EUROBEAT["id"],
                          ZIP["id"]])
        self.assertEqual((sounds.model_of(LOUIS), sounds.family_of(LOUIS)), ("xl_best", "xl"))
        self.assertEqual((sounds.model_of(RYAN), sounds.family_of(RYAN)), (None, "xl"))
        self.assertEqual(sounds.family_of(RYAN2B), "2b")
        self.assertEqual([sounds.license_of(e) for e in (LOUIS, RYAN, A2600, NC)], ["mit", None, "cc-by-4.0", "cc-by-nc-4.0"])
        self.assertIn("Non-commercial", sounds.license_note("cc-by-nc-4.0"))
        self.assertIn("no license", sounds.license_note(None))
        self.assertEqual(sounds.license_note("mit"), "")

    def test_korte_naam(self):
        self.assertEqual(sounds.label_of(LOUIS["id"]), "90s trance")
        self.assertEqual(sounds.label_of(RYAN["id"]), "Techno")
        self.assertEqual(sounds.label_of(A2600["id"]), "Dark cybertrance")
        self.assertEqual(sounds.label_of("x/acestep-lora"), "Acestep-lora")  # niets over: de repo-naam


class ZoekenTest(Basis):
    def test_standaard_alleen_met_licentie(self):
        r = sounds.search("")
        self.assertEqual([x["repo"] for x in r["results"]],  # meeste downloads eerst
                         [REGRIND["id"], EUROBEAT["id"], LOUIS["id"], NC["id"], A2600["id"]])
        self.assertEqual((r["matches"], r["without_license"], r["sounds"], r["not_loadable"], r["checked"]),
                         (7, 2, 7, 1, 11))  # de zip kan de studio niet laden
        louis = r["results"][2]
        self.assertEqual((louis["label"], louis["model"], louis["model_label"], louis["family"], louis["license"],
                          louis["format"]), ("90s trance", "xl_best", "XL best (slower)", "xl", "mit", "peft"))
        self.assertEqual([x["format"] for x in r["results"][:2]], ["single", "single"])  # B: wordt omgezet

    def test_ook_zonder_licentie_en_woorden(self):
        r = sounds.search("techno", with_unlicensed=True, have={RYAN["id"]: "techno-xl"})
        self.assertEqual([(x["repo"], x["downloaded"], x["family"]) for x in r["results"]],
                         [(RYAN["id"], "techno-xl", "xl"), (RYAN2B["id"], "", "2b")])
        self.assertEqual(sounds.search("techno")["results"], [])  # zonder licentie verborgen
        self.assertEqual(len(sounds.search("louisamas trance")["results"]), 1)  # ook op de maker
        self.assertEqual(sounds.search("rap", with_unlicensed=True)["results"], [])  # de v1-LoRA's niet
        # "zoveel kan de studio niet laden" telt mee met de woorden (de zip met reggaeton)
        self.assertEqual([sounds.search(q)["not_loadable"] for q in ("reggaeton", "trance")], [1, 0])

    def test_lijst_wordt_bewaard(self):
        geteld = []
        sounds._list_models = lambda term: geteld.append(term) or [dict(LOUIS)]
        sounds.search("")
        sounds.search("trance")
        self.assertEqual(geteld, list(sounds.TERMS))  # één keer per spelling, daarna uit het geheugen
        sounds.search("", force=True)
        self.assertEqual(len(geteld), 6)


class KiezenTest(unittest.TestCase):
    def test_peft_in_de_hoofdmap(self):
        u = sounds.choose([("adapter_config.json", 1019), ("adapter_model.safetensors", 335612208), ("README.md", 3543),
                           ("example_prompts.json", 3575), ("samples/t1.mp3", 16802029)])
        self.assertEqual((u["kind"], u["folder"], u["versions"]), ("peft", "", 1))
        self.assertEqual([(f["path"], f["name"]) for f in u["files"]],
                         [("adapter_model.safetensors", "adapter_model.safetensors"),
                          ("adapter_config.json", "adapter_config.json"), ("README.md", "README.md")])

    def test_eigen_naam_wordt_adapter_model_met_metadata(self):
        u = sounds.choose([("adapter_config.json", 1014), ("deep_house-xl-v1.metadata.json", 3606),
                           ("deep_house-xl-v1.safetensors", 167839168), ("README.md", 1705)])
        self.assertEqual([(f["path"], f["name"]) for f in u["files"]],
                         [("deep_house-xl-v1.safetensors", "adapter_model.safetensors"),
                          ("adapter_config.json", "adapter_config.json"), ("README.md", "README.md"),
                          ("deep_house-xl-v1.metadata.json", "deep_house-xl-v1.metadata.json")])

    def test_in_een_submap_en_de_laatste_epoch(self):
        files = [("README.md", 10)]
        for e in (10, 100, 20):
            files += [(f"epoch_{e}/adapter/adapter_config.json", 1), (f"epoch_{e}/adapter/adapter_model.safetensors", e),
                      (f"epoch_{e}/adapter/README.md", 5)]
        u = sounds.choose(files)
        self.assertEqual((u["folder"], u["versions"], u["files"][0]["path"], u["files"][2]["path"]),
                         ("epoch_100/adapter", 3, "epoch_100/adapter/adapter_model.safetensors", "epoch_100/adapter/README.md"))
        files += [("final/adapter_config.json", 1), ("final/adapter_model.safetensors", 7)]
        self.assertEqual(sounds.choose(files)["folder"], "final")

    def test_lokr_en_niets(self):
        u = sounds.choose([("goa_lokr_e30.safetensors", 50), ("README.md", 3)])
        self.assertEqual((u["kind"], u["files"][0]["name"]), ("lokr", "lokr_weights.safetensors"))
        self.assertIsNone(sounds.choose([("model.safetensors", 9), ("README.md", 3)]))
        self.assertIsNone(sounds.choose([]))
        self.assertIsNone(sounds.choose([("pytorch_lora_weights.safetensors", 9)]))  # ACE-Step v1 (diffusers)
        self.assertIsNone(sounds.choose([("x.zip", 9)]))

    def test_los_bestand_b(self):
        # Regrind: de LoRA in lora/, niet het hele model in dit/ of de decoder in vae/
        u = sounds.choose([(f, 0) for f in REGRIND["files"]])
        self.assertEqual((u["kind"], u["file"], u["files"][0]["name"], [f["name"] for f in u["files"]]),
                         ("single", "lora/acestep_xl_turbo_lora_LayerRegrind_V7.safetensors",
                          "adapter_model.safetensors", ["adapter_model.safetensors", "README.md"]))
        # PEFT-gewichten zonder adapter_config.json
        u = sounds.choose([("adapter_model.safetensors", 176e6), ("README.md", 9), ("images/a.jpg", 9)])
        self.assertEqual((u["kind"], u["file"], u["versions"]), ("single", "adapter_model.safetensors", 1))
        # vier varianten: de laatste in volgorde, en dat staat erbij
        u = sounds.choose([("drumnbass-v2.safetensors", 1), ("drumnbass.safetensors", 1),
                           ("drumnbass_drum_solo.safetensors", 1), ("drumnbass_v3.safetensors", 1)])
        self.assertEqual((u["file"], u["versions"]), ("drumnbass_v3.safetensors", 4))
        self.assertIsNone(sounds.choose([("groot.safetensors", 9e9)]))  # 9 GB = een heel model, geen LoRA


class PlanEnInstallerenTest(Basis):
    def test_plan_leest_alleen_de_kleine_bestanden(self):
        self.louis()
        p = sounds.make_plan(LOUIS["id"], self.loras)
        self.assertEqual(sorted(self.hf.opgehaald), ["README.md", "adapter_config.json"])  # nooit de klank zelf
        self.assertEqual((p["label"], p["model"], p["family"], p["trigger"], p["license"], p["kind"], p["folder"]),
                         ("90s trance", "xl_best", "xl", "ys_trance90s", "mit", "peft", "90s-trance"))
        self.assertEqual(p["size"], 5000 + len(json.dumps({"base_model_name_or_path": "ACE-Step/acestep-v15-xl-sft",
                                                           "peft_type": "LORA"}))
                         + len("# 90s trance\nTrigger word: `ys_trance90s`\nTrained on recordings that are under copyright."))
        self.assertTrue(any("copyright" in w for w in p["warnings"]))
        self.assertEqual(p["downloaded"], "")

    def test_plan_weigert(self):
        with self.assertRaises(ValueError):
            sounds.make_plan("geen repo naam", self.loras)
        self.hf.repo("x/prive", {"adapter_config.json": "{}", "adapter_model.safetensors": b"1"}, private=True)
        with self.assertRaises(ValueError):
            sounds.make_plan("x/prive", self.loras)
        self.hf.repo("x/model", {"model.safetensors": b"1", "README.md": "hoi"})
        with self.assertRaises(ValueError):
            sounds.make_plan("x/model", self.loras)
        with self.assertRaises(OSError):  # geen internet / bestaat niet: de server maakt er 502 van
            sounds.make_plan("x/bestaatniet", self.loras)

    def test_installeren_en_de_studio_vindt_hem(self):
        self.louis()
        p = sounds.make_plan(LOUIS["id"], self.loras)
        doel = sounds.install(p, self.loras, fetch=self.hf.fetch)
        self.assertEqual(sorted(os.listdir(doel)), ["README.md", "adapter_config.json", "adapter_model.safetensors",
                                                    "studio.json"])
        self.assertEqual(os.listdir(os.path.join(self.loras, sounds.DOWNLOADS)), [])  # werkmap opgeruimd
        found = loras.find({"loras_dir": self.loras})
        self.assertEqual([(x["key"], x["label"], x["model"], x["trigger"], x["fits"]) for x in found],
                         [("90s-trance", "90s trance", "xl_best", "ys_trance90s", ["xl"])])
        with open(os.path.join(doel, "studio.json"), encoding="utf-8") as f:
            info = json.load(f)
        self.assertEqual((info["repo"], info["license"], info["source"]),
                         (LOUIS["id"], "mit", f"https://huggingface.co/{LOUIS['id']}"))
        self.assertEqual(sounds.downloaded(self.loras), {LOUIS["id"]: "90s-trance"})
        self.assertEqual(sounds.make_plan(LOUIS["id"], self.loras)["downloaded"], "90s-trance")
        with self.assertRaises(ValueError):
            sounds.install(p, self.loras, fetch=self.hf.fetch)  # nooit overschrijven

    def test_halve_download_ziet_de_studio_niet(self):
        werk = os.path.join(self.loras, sounds.DOWNLOADS, "half")
        os.makedirs(werk)
        open(os.path.join(werk, "adapter_model.safetensors"), "wb").close()
        self.assertEqual(loras.find({"loras_dir": self.loras}), [])


class Attn(torch.nn.Module):
    def __init__(self, d):
        super().__init__()
        for n in ("q_proj", "k_proj", "v_proj", "o_proj"):
            setattr(self, n, torch.nn.Linear(d, d, bias=False))


class Mlp(torch.nn.Module):
    def __init__(self, d):
        super().__init__()
        self.gate_proj = torch.nn.Linear(d, 2 * d, bias=False)
        self.up_proj = torch.nn.Linear(d, 2 * d, bias=False)
        self.down_proj = torch.nn.Linear(2 * d, d, bias=False)


class Laag(torch.nn.Module):
    def __init__(self, d):
        super().__init__()
        self.self_attn, self.cross_attn, self.mlp = Attn(d), Attn(d), Mlp(d)


class NepDecoder(torch.nn.Module):
    """Dezelfde namen als de decoder van ACE-Step (layers.N.self_attn.q_proj, …, mlp.down_proj), maar klein."""
    def __init__(self, n=2, d=8):
        super().__init__()
        self.layers = torch.nn.ModuleList(Laag(d) for _ in range(n))


def comfy_lora(n_layers, d, r, g, detok=True):
    """Zoals mdmachine's Regrind: diffusion_model.decoder.<module>.lora_down / lora_up / alpha."""
    t = {}
    for i in range(n_layers):
        b = f"diffusion_model.decoder.layers.{i}.mlp.down_proj"
        t[f"{b}.lora_down.weight"] = torch.randn(r, 2 * d, generator=g)
        t[f"{b}.lora_up.weight"] = torch.randn(d, r, generator=g)
        t[f"{b}.alpha"] = torch.tensor(float(r) / 2)  # schaal 0,5
    if detok:  # niet op de decoder: valt weg
        b = "diffusion_model.detokenizer.layers.0.mlp.up_proj"
        t.update({f"{b}.lora_down.weight": torch.randn(r, d), f"{b}.lora_up.weight": torch.randn(2 * d, r),
                  f"{b}.alpha": torch.tensor(1.0)})
    return t


class OmzettenTest(unittest.TestCase):
    """B (17 dec): een LoRA zonder ACE-Step's instellingenbestand wordt een PEFT-map die PEFT echt laadt, met de
    juiste sterkte. Nagerekend op een klein model met dezelfde namen; geen GPU, geen download."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_omzet_")
        self.g = torch.Generator().manual_seed(7)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def laad(self, map_):
        from peft import PeftModel
        model = NepDecoder()
        for p in model.parameters():
            torch.nn.init.normal_(p, generator=self.g)
        kopie = NepDecoder()
        kopie.load_state_dict(model.state_dict())
        return kopie, PeftModel.from_pretrained(model, map_).base_model.model

    def test_comfyui_met_alpha_per_module_en_een_andere_rang(self):
        d, r = 8, 4
        t = comfy_lora(2, d, r, self.g)
        # één module met rang 2 en zonder alpha: ComfyUI rekent dan met schaal 1
        t["diffusion_model.decoder.layers.0.self_attn.q_proj.lora_down.weight"] = torch.randn(2, d, generator=self.g)
        t["diffusion_model.decoder.layers.0.self_attn.q_proj.lora_up.weight"] = torch.randn(d, 2, generator=self.g)
        src = os.path.join(self.tmp, "regrind.safetensors")
        save_file(t, src)
        uit = os.path.join(self.tmp, "klank")
        info = sounds.convert(src, uit, base="ACE-Step/acestep-v15-xl-turbo")
        self.assertEqual(info, {"modules": 3, "dropped": 3, "r": 4, "alpha": 2, "alpha_guessed": False})
        with open(os.path.join(uit, "adapter_config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        self.assertEqual((cfg["peft_type"], cfg["r"], cfg["lora_alpha"], cfg["base_model_name_or_path"]),
                         ("LORA", 4, 2, "ACE-Step/acestep-v15-xl-turbo"))
        self.assertEqual(cfg["target_modules"], ["layers.0.mlp.down_proj", "layers.0.self_attn.q_proj",
                                                 "layers.1.mlp.down_proj"])
        kaal, met = self.laad(uit)  # past de rang niet, dan weigert PEFT hier
        x = torch.randn(3, 2 * d, generator=self.g)
        a = t["diffusion_model.decoder.layers.1.mlp.down_proj.lora_down.weight"]
        b = t["diffusion_model.decoder.layers.1.mlp.down_proj.lora_up.weight"]
        verwacht = kaal.layers[1].mlp.down_proj(x) + 0.5 * (x @ a.T @ b.T)  # alpha 2 / rang 4
        self.assertTrue(torch.allclose(met.layers[1].mlp.down_proj(x), verwacht, atol=1e-4))
        y = torch.randn(3, d, generator=self.g)
        qa = t["diffusion_model.decoder.layers.0.self_attn.q_proj.lora_down.weight"]
        qb = t["diffusion_model.decoder.layers.0.self_attn.q_proj.lora_up.weight"]
        verwacht = kaal.layers[0].self_attn.q_proj(y) + 1.0 * (y @ qa.T @ qb.T)  # alpha = rang 2
        self.assertTrue(torch.allclose(met.layers[0].self_attn.q_proj(y), verwacht, atol=1e-4))
        self.assertTrue(torch.equal(met.layers[1].self_attn.k_proj.weight, kaal.layers[1].self_attn.k_proj.weight))

    def test_peft_zonder_instellingen_met_vierdubbel_voorvoegsel(self):
        d, r = 8, 4
        pre = "base_model.model." * 4  # zoals tarn59's super eurobeats
        t = {}
        for i in range(2):
            for m in ("self_attn.q_proj", "cross_attn.v_proj"):
                t[f"{pre}layers.{i}.{m}.lora_A.weight"] = torch.randn(r, d, generator=self.g)
                t[f"{pre}layers.{i}.{m}.lora_B.weight"] = torch.randn(d, r, generator=self.g)
        src = os.path.join(self.tmp, "adapter_model.safetensors")
        save_file(t, src, metadata={"format": "pt"})
        uit = os.path.join(self.tmp, "klank")
        info = sounds.convert(src, uit)
        self.assertEqual(info, {"modules": 4, "dropped": 0, "r": 4, "alpha": 8, "alpha_guessed": True})  # 2 x rang
        kaal, met = self.laad(uit)
        y = torch.randn(3, d, generator=self.g)
        a, b = t[f"{pre}layers.1.cross_attn.v_proj.lora_A.weight"], t[f"{pre}layers.1.cross_attn.v_proj.lora_B.weight"]
        verwacht = kaal.layers[1].cross_attn.v_proj(y) + 2.0 * (y @ a.T @ b.T)  # ACE-Step's gewone sterkte
        self.assertTrue(torch.allclose(met.layers[1].cross_attn.v_proj(y), verwacht, atol=1e-4))

    def test_analyseren_op_de_kop(self):
        xl = {f"diffusion_model.decoder.layers.{i}.mlp.down_proj.lora_down.weight": [2, 8] for i in range(32)}
        xl.update({k.replace("lora_down", "lora_up"): [8, 2] for k in list(xl)})
        a = sounds.analyze(xl)
        self.assertEqual((a["modules"], a["layers"], a["family"], a["format"], a["v1"], a["dropped"]),
                         (32, 32, "xl", "comfy", False, 0))
        twee_b = {f"base_model.model.layers.{i}.self_attn.q_proj.lora_{p}.weight": [4, 4] for i in range(24) for p in "AB"}
        self.assertEqual((sounds.analyze(twee_b)["family"], sounds.analyze(twee_b)["format"]), ("2b", "peft"))
        v1 = {"transformer_blocks.0.attn.to_k.lora_A.weight": [16, 1024], "lyric_encoder.encoders.0.x.lora_A.weight": [1]}
        self.assertTrue(sounds.analyze(v1)["v1"])
        self.assertEqual(sounds.analyze(v1)["modules"], 0)
        self.assertIsNone(sounds.map_key("diffusion_model.detokenizer.layers.0.mlp.up_proj.alpha"))
        self.assertEqual(sounds.map_key("base_model.model.decoder.layers.3.mlp.up_proj.lora_B.weight"),
                         ("layers.3.mlp.up_proj", "B"))


class LosBestandPlanTest(Basis):
    def regrind(self, metadata=None):
        g = torch.Generator().manual_seed(3)
        t = comfy_lora(32, 4, 2, g)
        pad = os.path.join(self.tmp, "lora.safetensors")
        save_file(t, pad, metadata=metadata or {"recommended_strength": "0.25-0.50"})
        with open(pad, "rb") as f:
            data = f.read()
        self.hf.repo("mdmachine/regrind-test", {"lora/x_lora_V7.safetensors": data, "README.md": "# Regrind\nNo trigger words.",
                                                "dit/model_regrind.safetensors": b"\0" * 50},
                     tags=REGRIND["tags"], license="cc-by-nc-sa-4.0", base=["ACE-Step/acestep-v15-xl-turbo"])
        return t

    def test_plan_kijkt_in_de_kop_en_installeren_zet_om(self):
        self.regrind()
        p = sounds.make_plan("mdmachine/regrind-test", self.loras)
        self.assertEqual(self.hf.opgehaald, ["README.md"])            # alleen de README, nooit gewichten
        self.assertEqual(self.hf.koppen, ["lora/x_lora_V7.safetensors"])  # en de kop van de LoRA
        self.assertEqual((p["kind"], p["chosen"], p["family"], p["model"], p["convert"]["format"],
                          p["convert"]["dropped"], p["license"]),
                         ("single", "lora/x_lora_V7.safetensors", "xl", "xl", "comfy", 3, "cc-by-nc-sa-4.0"))
        tekst = " ".join(p["warnings"])
        for stuk in ("Non-commercial", "Made for ComfyUI", "3 of its 99 parts", "(detokenizer)",  # 32 x 3 + 3
                     "recommends strength 0.25-0.50"):
            self.assertIn(stuk, tekst)
        doel = sounds.install(p, self.loras, fetch=self.hf.fetch)
        self.assertEqual(sorted(os.listdir(doel)), ["README.md", "adapter_config.json", "adapter_model.safetensors",
                                                    "studio.json"])
        with open(os.path.join(doel, "adapter_config.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["base_model_name_or_path"], "ACE-Step/acestep-v15-xl-turbo")
        found = loras.find({"loras_dir": self.loras})
        self.assertEqual([(x["model"], x["fits"], x["trigger"]) for x in found], [("xl", ["xl"], None)])
        with open(os.path.join(doel, "studio.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["converted"], {"from": "lora/x_lora_V7.safetensors", "format": "comfy"})

    def test_v1_en_rommel_geweigerd(self):
        v1 = os.path.join(self.tmp, "v1.safetensors")
        save_file({"transformer_blocks.0.attn.to_k.lora_A.weight": torch.zeros(2, 4)}, v1)
        with open(v1, "rb") as f:
            self.hf.repo("x/oud", {"adapter_model.safetensors": f.read()})
        with self.assertRaisesRegex(ValueError, "ACE-Step v1"):
            sounds.make_plan("x/oud", self.loras)
        geen = os.path.join(self.tmp, "geen.safetensors")
        save_file({"iets.weight": torch.zeros(2)}, geen)
        with open(geen, "rb") as f:
            self.hf.repo("x/geen", {"stijl.safetensors": f.read()})
        with self.assertRaisesRegex(ValueError, "not a LoRA"):
            sounds.make_plan("x/geen", self.loras)


class NepProces:
    def __init__(self, klaar, uitvoer="[download] done\n", code=0):
        self.klaar, self.uitvoer, self.returncode = klaar, uitvoer, code
        self.stdout = self

    def read(self):
        self.klaar.wait(10)
        return self.uitvoer

    def wait(self):
        return self.returncode

    def kill(self):
        self.returncode = 1
        self.klaar.set()


class DownloadsTest(Basis):
    def test_een_tegelijk_stop_en_klaar(self):
        self.louis()
        dl = sounds.SoundDownloads(self.loras)
        klaar = threading.Event()
        dl._spawn = lambda plan_file: NepProces(klaar)
        d = dl.start(LOUIS["id"])
        self.assertEqual((d["state"], d["folder"]), ("running", "90s-trance"))
        with self.assertRaises(ValueError):
            dl.start(RYAN["id"])  # één klank tegelijk
        self.assertEqual(dl.stop(LOUIS["id"])["stopping"], True)
        time.sleep(0.2)
        self.assertEqual(dl.view()[LOUIS["id"]]["state"], "stopped")
        # opnieuw: nu loopt de "werker" echt (in dit proces) en meldt klaar
        klaar2 = threading.Event()

        def spawn(plan_file):
            with open(plan_file, encoding="utf-8") as f:
                sounds.install(json.load(f), self.loras, fetch=self.hf.fetch)
            klaar2.set()
            return NepProces(klaar2)
        dl._spawn = spawn
        dl.start(LOUIS["id"])
        time.sleep(0.2)
        v = dl.view()[LOUIS["id"]]
        self.assertEqual((v["state"], v["progress"]), ("done", 1.0))
        self.assertFalse(os.path.exists(os.path.join(self.loras, sounds.DOWNLOADS, "90s-trance.plan.json")))
        with self.assertRaises(ValueError):
            dl.start(LOUIS["id"])  # staat er al

    def test_fout_van_de_werker(self):
        self.louis()
        dl = sounds.SoundDownloads(self.loras)
        klaar = threading.Event()
        klaar.set()
        dl._spawn = lambda plan_file: NepProces(klaar, uitvoer="Traceback\nOSError: connection reset\n", code=1)
        dl.start(LOUIS["id"])
        time.sleep(0.2)
        v = dl.view()[LOUIS["id"]]
        self.assertEqual(v["state"], "error")
        self.assertIn("connection reset", v["error"])


class RoutesTest(Basis):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(server.app)

    def test_routes(self):
        r = self.c.get("/api/sounds/search?q=trance").json()
        self.assertEqual([x["repo"] for x in r["results"]], [LOUIS["id"], A2600["id"]])  # ook cybertrance
        self.assertEqual([x["repo"] for x in self.c.get("/api/sounds/search?q=90s").json()["results"]], [LOUIS["id"]])
        self.assertEqual(len(self.c.get("/api/sounds/search?all=true").json()["results"]), 7)  # + Regrind, eurobeats
        self.assertEqual(self.c.get("/api/sounds/plan?repo=geen%20repo").status_code, 400)
        self.assertEqual(self.c.get("/api/sounds/plan?repo=x/bestaatniet").status_code, 502)
        self.assertEqual(self.c.post("/api/sounds/stop", json={"repo": "x/y"}).status_code, 404)
        self.assertIn("sound_downloads", self.c.get("/api/models").json())

        def stuk(term):
            raise OSError("geen internet")
        sounds._list_models = stuk
        sounds._pool.update(at=0.0, items=[])
        r = self.c.get("/api/sounds/search")
        self.assertEqual((r.status_code, r.json()["detail"]), (502, server.HF_DOWN))


if __name__ == "__main__":
    unittest.main()
