"""Motor zonder GPU: wat de motor aan ACE-Step doorgeeft.

  venv_rocm python -m unittest tests.test_engine   (vanuit de studiomap)
"""
import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace

import numpy as np
import soundfile as sf

from app import engine as engine_mod
from app.engine import Engine, Request


class LegeTekstTest(unittest.TestCase):
    """Punt 7 (review 5 dec): een leeg tekstvak gaf het model "" door, iets wat het nooit zag in training
    (daar was tekstloos altijd [Instrumental]). 6 dec: bij Create = instrumentaal, bij Remix blijft leeg leeg."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_engine_test_")
        self.bron = os.path.join(self.tmp, "bron.wav")
        sf.write(self.bron, np.zeros((48000, 2), dtype="float32"), 48000)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_create_lege_tekst_wordt_instrumentaal(self):
        for leeg in ("", "   \n  "):
            p = Engine()._params(Request(mode="create", style="dub", lyrics=leeg))
            self.assertEqual(p.lyrics, "[Instrumental]")
            self.assertTrue(p.instrumental)

    def test_create_met_tekst_blijft_zang(self):
        p = Engine()._params(Request(mode="create", style="dub", lyrics="[Verse]\nla la"))
        self.assertEqual(p.lyrics, "[Verse]\nla la")
        self.assertFalse(p.instrumental)

    def test_remix_lege_tekst_blijft_leeg(self):
        p = Engine()._params(Request(mode="remix", style="dub", lyrics="", source_path=self.bron,
                                     remix_method="morph"))
        self.assertEqual(p.lyrics, "")
        self.assertFalse(p.instrumental)

    def test_vinkje_instrumental_wint_altijd(self):
        for mode in ("create", "remix"):
            p = Engine()._params(Request(mode=mode, style="dub", lyrics="la la", instrumental=True,
                                         source_path=self.bron, remix_method="morph"))
            self.assertEqual(p.lyrics, "[Instrumental]")


class NepDiT:
    """Bootst ACE-Step's handler na: load_lora zet een adapter op de decoder (een LoKr krijgt _lycoris_net, een
    gewone PEFT-LoRA niet), unload_lora haalt hem eraf."""

    def __init__(self, lokr: bool, laden_lukt: bool = True):
        import torch
        self.lokr, self.laden_lukt = lokr, laden_lukt
        self.model = SimpleNamespace(decoder=torch.nn.Linear(2, 2))
        self.geladen, self.schaal, self.log = None, None, []

    def load_lora(self, path):
        import torch
        self.log.append(("load", path))
        if not self.laden_lukt:
            return "❌ Adapter name already in use"
        self.geladen = path
        if self.lokr:
            self.model.decoder._lycoris_net = torch.nn.Linear(2, 2)
        return "✅ LoRA loaded"

    def unload_lora(self):
        self.log.append(("unload", self.geladen))
        self.geladen = None
        if hasattr(self.model.decoder, "_lycoris_net"):
            del self.model.decoder._lycoris_net
        return "✅ unloaded"

    def set_lora_scale(self, s):
        self.schaal = s
        return "✅"


class KlankLadenTest(unittest.TestCase):
    """16 dec: drie gewone (PEFT-)LoRA's gaven alle drie "'AceStepDiTModel' object has no attribute '_lycoris_net'".
    set_lokr was op 26 okt gebouwd voor een goa-LoKr en verplaatste altijd het LyCORIS-net. Erger: ACE-Step had de
    LoRA dan al geladen terwijl de motor dacht van niet, dus een volgend nummer zonder klank kreeg hem stil mee."""

    def motor(self, dit):
        e = Engine()
        e.dit = dit
        return e

    def test_gewone_lora_laadt(self):
        dit = NepDiT(lokr=False)
        e = self.motor(dit)
        e.set_lokr("C:/loras/deep-house-xl", 0.8)
        self.assertEqual((e.lokr_path, dit.geladen, dit.schaal), (os.path.normpath("C:/loras/deep-house-xl"),
                                                                  os.path.normpath("C:/loras/deep-house-xl"), 0.8))

    def test_lokr_blijft_werken(self):
        dit = NepDiT(lokr=True)
        e = self.motor(dit)
        e.set_lokr("C:/loras/goa", 1.0)
        self.assertEqual(e.lokr_path, os.path.normpath("C:/loras/goa"))

    def test_volgende_zonder_klank_haalt_hem_eraf(self):
        dit = NepDiT(lokr=False)
        e = self.motor(dit)
        e.set_lokr("C:/loras/techno-xl", 1.0)
        e.set_lokr(None)
        self.assertIsNone(dit.geladen)
        self.assertIsNone(e.lokr_path)

    def test_fout_na_het_laden_laat_niets_achter(self):
        dit = NepDiT(lokr=True)
        e = self.motor(dit)
        laden = dit.load_lora
        import torch

        class KapotNet(torch.nn.Module):
            def to(self, *a, **kw):
                raise ZeroDivisionError("verplaatsen faalt")

        def laden_dan_kapot(path):  # het laden lukt, het verplaatsen daarna niet
            msg = laden(path)
            dit.model.decoder._lycoris_net = KapotNet()
            return msg
        dit.load_lora = laden_dan_kapot
        with self.assertRaises(ZeroDivisionError):
            e.set_lokr("C:/loras/goa", 1.0)
        self.assertEqual(dit.log[-1][0], "unload")  # ACE-Step's kant weer leeg
        self.assertIsNone(e.lokr_path)

    def test_laden_mislukt(self):
        e = self.motor(NepDiT(lokr=False, laden_lukt=False))
        with self.assertRaises(RuntimeError) as ctx:
            e.set_lokr("C:/loras/x", 1.0)
        self.assertIn("did not load", str(ctx.exception))
        self.assertIsNone(e.lokr_path)


class PeftDiT:
    """Een echte PEFT-LoRA op een klein model, en unload_lora zoals ACE-Step het doet (6d467e4 en upstream 16 dec):
    get_base_model() + de reservekopie terug met strict=False."""

    def __init__(self):
        import torch

        class Blok(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.q_proj = torch.nn.Linear(8, 8)
                self.o_proj = torch.nn.Linear(8, 8)

            def forward(self, x):
                return self.o_proj(torch.relu(self.q_proj(x)))

        torch.manual_seed(0)
        self.model = SimpleNamespace(decoder=Blok())
        self.backup = None

    def load_lora(self, path):
        from peft import LoraConfig, get_peft_model
        self.backup = {k: v.clone() for k, v in self.model.decoder.state_dict().items()}
        self.model.decoder = get_peft_model(self.model.decoder, LoraConfig(r=4, target_modules=["q_proj", "o_proj"],
                                                                           init_lora_weights=False))
        return "✅ LoRA loaded"

    def unload_lora(self):
        from peft import PeftModel
        if isinstance(self.model.decoder, PeftModel):
            self.model.decoder = self.model.decoder.get_base_model()
        self.model.decoder.load_state_dict(self.backup, strict=False)
        return "✅ LoRA unloaded, using base model"

    def set_lora_scale(self, s):
        return "✅"


class LoraEchtUitladenTest(unittest.TestCase):
    """16 dec, gemeten op XL: het nummer na de deep house-LoRA, zonder klank, was bit-identiek aan dat met de LoRA.
    ACE-Step's get_base_model() laat PEFT's LoRA-lagen in het model zitten."""

    def test_na_uitladen_weer_precies_het_basismodel(self):
        import torch
        dit = PeftDiT()
        e = Engine()
        e.dit = dit
        x = torch.randn(3, 8)
        voor = dit.model.decoder(x).detach()
        e.set_lokr("C:/loras/deep-house-xl", 1.0)
        self.assertFalse(torch.allclose(voor, dit.model.decoder(x).detach()))  # de LoRA doet iets
        e.set_lokr(None)
        self.assertTrue(torch.equal(voor, dit.model.decoder(x).detach()))
        self.assertIsNone(e.lokr_path)

    def test_zo_deed_ace_step_het(self):  # de fout zelf, zodat deze toets zegt waarom de omweg nodig is
        import torch
        dit = PeftDiT()
        x = torch.randn(3, 8)
        voor = dit.model.decoder(x).detach()
        dit.load_lora("x")
        dit.unload_lora()
        self.assertFalse(torch.equal(voor, dit.model.decoder(x).detach()))


class MorphOpDeKaartTest(unittest.TestCase):
    """16 dec: morph-remix op Standard faalde met "mat2 is on cpu": ACE-Step rekent na zijn eigen laadblok nog met het
    model, dat met offload_dit dan al op de CPU staat. Tijdens de morph blijft het model nu op de kaart."""

    class NepHandler:
        def __init__(self, offload_dit):
            self.offload_to_cpu, self.offload_dit_to_cpu = True, offload_dit
            self.model, self.naar, self.vrij = object(), [], 0

        def _recursive_to_device(self, model, device, dtype=None):
            self.naar.append(device)

        def _release_system_memory(self):
            self.vrij += 1

    def test_model_blijft_op_de_kaart_tijdens_morph_en_gaat_daarna_weg(self):
        gezien = []
        w = engine_mod.keep_dit_on_card_during(lambda h, **kw: gezien.append(h.offload_dit_to_cpu) or "uit")
        h = self.NepHandler(offload_dit=True)
        self.assertEqual(w(h, payload={}), "uit")
        self.assertEqual(gezien, [False])          # tijdens: 'persistent', nooit naar de CPU
        self.assertTrue(h.offload_dit_to_cpu)      # daarna: weer zoals ingesteld
        self.assertEqual((h.naar, h.vrij), (["cpu"], 1))

    def test_ook_na_een_fout_terug_zoals_het_was(self):
        def faalt(h, **kw):
            raise RuntimeError("stuk")
        h = self.NepHandler(offload_dit=True)
        with self.assertRaises(RuntimeError):
            engine_mod.keep_dit_on_card_during(faalt)(h)
        self.assertTrue(h.offload_dit_to_cpu)
        self.assertEqual(h.naar, ["cpu"])

    def test_zonder_offload_verandert_er_niets(self):
        h = self.NepHandler(offload_dit=False)  # XL: het model blijft toch al op de kaart
        engine_mod.keep_dit_on_card_during(lambda h, **kw: None)(h)
        self.assertEqual((h.naar, h.vrij, h.offload_dit_to_cpu), ([], 0, False))

    def test_ace_step_gebruikt_de_herstelde_versie(self):
        from acestep.core.generation.handler import service_generate_flow_edit as fe
        self.assertTrue(getattr(fe.dispatch_flow_edit_overlay, "_ace_studio", False))


class SongwriterGeheugenTest(unittest.TestCase):
    """21 dec, gemeten: de 4B-songwriter laadde in float32 en maakte bij elke terugkeer van de kaart nieuwe RAM-tensors
    (de oude bleven bij het proces): 27,8 GB privé, nog 1,4 GB vrij op de pc. Nu: meteen bfloat16, en één vaste
    RAM-kopie. Getoetst met een minimodel (4x4) op de kaart; zonder kaart overgeslagen (het "meta"-apparaat kan hier
    niet de kaart spelen: torch weigert daar .data =)."""

    def setUp(self):
        import torch
        if not torch.cuda.is_available():
            self.skipTest("geen grafische kaart")

    def handler(self, offload=True):
        import torch

        class Klein(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.lin = torch.nn.Linear(4, 4)
                self.register_buffer("teller", torch.arange(3))           # geen kommagetal: blijft int
                self.register_buffer("freq", torch.ones(2), persistent=False)

        return SimpleNamespace(llm=Klein(), offload_to_cpu=offload, llm_backend="pt", device="cuda",
                               dtype=torch.float16)

    def adressen(self, m):
        return [t.data_ptr() for t in list(m.parameters()) + list(m.buffers())]

    def test_naar_de_kaart_en_terug_naar_dezelfde_ram_kopie(self):
        import torch
        h = self.handler()
        voor = self.adressen(h.llm)
        for _ in range(2):  # twee nummers met songwriter
            with engine_mod.songwriter_on_card(h):
                self.assertEqual(h.llm.lin.weight.device.type, "cuda")
                self.assertEqual(h.llm.lin.weight.dtype, torch.float16)   # zoals ACE-Step's .to(dtype)
                self.assertEqual(h.llm.freq.dtype, torch.float16)
                self.assertEqual(h.llm.teller.dtype, torch.int64)
            self.assertEqual(self.adressen(h.llm), voor)                 # niets nieuws gemaakt in het RAM
            self.assertEqual(h.llm.lin.weight.device.type, "cpu")

    def test_al_op_de_kaart_of_geen_offload_verandert_niets(self):
        h = self.handler(offload=False)
        voor = self.adressen(h.llm)
        with engine_mod.songwriter_on_card(h):
            self.assertEqual(h.llm.lin.weight.device.type, "cpu")
        self.assertEqual(self.adressen(h.llm), voor)
        h = self.handler()
        with engine_mod.songwriter_on_card(h):
            with engine_mod.songwriter_on_card(h):                      # binnenste blok: staat er al
                self.assertEqual(h.llm.lin.weight.device.type, "cuda")
            self.assertEqual(h.llm.lin.weight.device.type, "cuda")
        self.assertEqual(h.llm.lin.weight.device.type, "cpu")

    def test_songwriter_laadt_meteen_in_bfloat16(self):
        import torch
        from unittest import mock
        gezien = []
        nep = SimpleNamespace(from_pretrained=lambda *a, **k: gezien.append(k) or "model")
        with mock.patch.object(engine_mod, "_ORIG_AUTO_LM", nep), mock.patch("torch.cuda.is_available", return_value=True):
            self.assertEqual(engine_mod._SongwriterInBf16.from_pretrained("pad", trust_remote_code=True), "model")
            engine_mod._SongwriterInBf16.from_pretrained("pad", torch_dtype=torch.float32)  # wie zelf kiest, houdt dat
        self.assertEqual(gezien[0]["torch_dtype"], torch.bfloat16)
        self.assertEqual(gezien[1]["torch_dtype"], torch.float32)

    def test_ace_step_gebruikt_de_herstelde_versies(self):
        import acestep.llm_inference as li
        self.assertIs(li.AutoModelForCausalLM, engine_mod._SongwriterInBf16)
        self.assertIs(li.LLMHandler._load_model_context, engine_mod.songwriter_on_card)


class SamplingTest(unittest.TestCase):
    """7 dec: SFT/base stonden op shift 3,0 (een turbo-waarde); ACE's docs geven 1,0. Op 1,0 klonk een "degelijke
    4/4 kick, wat percussie" waar 3,0 "niets van synths" gaf."""

    def test_sft_en_base_op_shift_1_met_cfg(self):
        for dit in ("acestep-v15-xl-sft", "acestep-v15-base"):
            s = engine_mod.sampling_for(dit)
            self.assertEqual(s["shift"], 1.0, dit)
            self.assertEqual(s["inference_steps"], 50, dit)
            self.assertEqual(s["guidance_scale"], 7.0, dit)

    def test_turbo_ongewijzigd(self):
        for dit in ("acestep-v15-turbo", "acestep-v15-xl-turbo"):
            s = engine_mod.sampling_for(dit)
            self.assertEqual(s["shift"], engine_mod.TURBO_SHIFT, dit)
            self.assertNotIn("guidance_scale", s)


class NepSongwriter:
    """Plaats van ACE-Step's LLMHandler: antwoordt zoals parse_lm_output, dus met de sleutel "language"."""
    llm_initialized = True

    def __init__(self, taal="nl", fout=None):
        self.taal, self.fout, self.aanroepen = taal, fout, []

    def generate_with_stop_condition(self, **kw):
        self.aanroepen.append(kw)
        if self.fout:
            raise self.fout
        return {"success": True, "metadata": {"language": self.taal, "bpm": 120}}


class TaalTest(unittest.TestCase):
    """Punt 3 (review 5 dec + 6 dec): het muziekmodel kreeg altijd taal "unknown". Bij remix en Create zonder
    Songwriter draait de Songwriter niet; bij Create MET Songwriter raakt ACE-Step zijn eigen uitkomst kwijt
    (bewaart "language", leest "vocal_language", inference.py:807)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_taal_test_")
        self._oud = engine_mod.generate_music

    def tearDown(self):
        engine_mod.generate_music = self._oud
        shutil.rmtree(self.tmp, ignore_errors=True)

    def motor(self, **kw):
        e = Engine()
        e.llm = NepSongwriter(**kw)
        return e

    def test_herkent_de_taal_met_een_korte_tekstpas(self):
        e = self.motor(taal="nl")
        self.assertEqual(e.detect_language(Request(mode="remix", style="dub", lyrics="Zie ginds komt de stoomboot")),
                         "nl")
        kw = e.llm.aanroepen[0]
        self.assertEqual(kw["infer_type"], "dit")   # alleen fase 1, geen audiocodes
        self.assertEqual(kw["temperature"], 0.0)    # zelfde tekst = zelfde taal, de seed blijft het nummer vastleggen
        self.assertFalse(kw["use_cot_caption"])     # de stijl wordt niet herschreven
        self.assertTrue(kw["use_cot_language"])
        self.assertTrue(kw["use_cot_metas"])        # zonder dit slaat ACE-Step fase 1 helemaal over

    def test_onbekende_of_kapotte_uitkomst_wordt_unknown(self):
        self.assertEqual(self.motor(taal="klingon").detect_language(Request(lyrics="x")), "unknown")
        self.assertEqual(self.motor(fout=RuntimeError("out of memory")).detect_language(Request(lyrics="x")),
                         "unknown")
        self.assertEqual(Engine().detect_language(Request(lyrics="x")), "unknown")  # geen songwriter geladen

    def test_taal_gaat_naar_het_muziekmodel(self):
        p = Engine()._params(Request(mode="create", style="dub", lyrics="la"), language="nl")
        self.assertEqual(p.vocal_language, "nl")

    def test_wanneer_herkennen(self):
        from app.engine import needs_language
        self.assertTrue(needs_language(Request(mode="create", lyrics="la")))
        self.assertTrue(needs_language(Request(mode="remix", lyrics="la")))
        self.assertFalse(needs_language(Request(mode="create", lyrics="")))  # wordt instrumentaal
        self.assertFalse(needs_language(Request(mode="create", lyrics="la", instrumental=True)))
        self.assertFalse(needs_language(Request(mode="remix", lyrics="")))   # niets om te herkennen

    def _nep_generate_music(self, gezien):
        def nep(dit, llm, params, config, save_dir, progress):
            gezien.append(params.vocal_language)
            pad = os.path.join(save_dir, f"v{len(gezien)}.flac")
            sf.write(pad, np.zeros((4800, 2), dtype="float32"), 48000, format="FLAC")
            return SimpleNamespace(success=True, audios=[{"path": pad, "params": {"seed": 1}}], extra_outputs={},
                                   error=None, status_message="")
        return nep

    def test_generate_geeft_de_taal_mee_en_bewaart_ze(self):
        gezien = []
        engine_mod.generate_music = self._nep_generate_music(gezien)
        e = self.motor(taal="tl")
        e.ready, e.dit = True, object()
        versies = e.generate(Request(mode="create", style="opm", lyrics="Mahal kita", versions=1), self.tmp)
        self.assertEqual(gezien, ["tl"])
        self.assertEqual(versies[0].language, "tl")
        self.assertEqual(len(e.llm.aanroepen), 1)

    def test_instrumentaal_slaat_de_taalstap_over(self):
        gezien = []
        engine_mod.generate_music = self._nep_generate_music(gezien)
        e = self.motor(taal="nl")
        e.ready, e.dit = True, object()
        e.generate(Request(mode="create", style="dub", lyrics="", versions=1), self.tmp)
        self.assertEqual(gezien, ["unknown"])
        self.assertEqual(e.llm.aanroepen, [])


if __name__ == "__main__":
    unittest.main()
