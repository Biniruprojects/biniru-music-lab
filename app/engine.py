"""The music engine: ACE-Step 1.5 used as a library, one model set in memory.

Route proven on 26 Oct 2026 in a ComfyUI test workflow. Nothing in the ACE-Step folder is changed.
"""
from . import rocm_env  # noqa: F401  (must come before torch/acestep)

import contextlib
import gc
import os
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np
import soundfile as sf
import torch
from acestep.constants import DEFAULT_DIT_INSTRUCTION, SFT_GEN_PROMPT, VALID_LANGUAGES
from acestep.handler import AceStepHandler
from acestep.inference import GenerationConfig, GenerationParams, generate_music
from acestep.llm_inference import LLMHandler

from . import lyric_timing, models
from .stop import Stopped

ACE_ROOT = rocm_env.ACE_ROOT


@contextlib.contextmanager
def dit_stays_on_card(handler):
    """For the time of this block the music model stays on the card once it is there (the "persistent" branch of
    ACE-Step's _load_model_context, which never offloads); afterwards it leaves the card as before. Used by the morph
    repair below, and by the lyric timing: two versions would otherwise move the 2B model to the card and back twice."""
    if not (getattr(handler, "offload_to_cpu", False) and getattr(handler, "offload_dit_to_cpu", False)):
        yield
        return
    handler.offload_dit_to_cpu = False
    try:
        yield
    finally:
        handler.offload_dit_to_cpu = True
        handler._recursive_to_device(handler.model, "cpu")
        handler._release_system_memory()


def keep_dit_on_card_during(orig):
    """ACE-Step bug, found 16 Dec: dispatch_flow_edit_overlay (the morph remix) calls model.prepare_condition AFTER its
    own _load_model_context("model") block (service_generate_flow_edit.py:169). With offload_dit_to_cpu the music model
    is back on the CPU by then: "mat2 is on cpu, different from other tensors on cuda:0". Every morph remix on Standard
    (offload_dit since 5 Dec) failed that way. The ACE-Step folder is never edited, so: during the morph the music model
    stays on the card (dit_stays_on_card)."""
    if getattr(orig, "_ace_studio", False):
        return orig

    def wrapped(handler, *args, **kwargs):
        with dit_stays_on_card(handler):
            return orig(handler, *args, **kwargs)

    wrapped._ace_studio = True
    return wrapped


try:  # the module ACE-Step imports the morph from at call time (service_generate_execute.py:152)
    from acestep.core.generation.handler import service_generate_flow_edit as _flow_edit
    _flow_edit.dispatch_flow_edit_overlay = keep_dit_on_card_during(_flow_edit.dispatch_flow_edit_overlay)
except ImportError:  # another ACE-Step version without flow-edit: nothing to repair
    pass


# ---------------------------------------------------------------- memory (RAM) of the songwriter, 21 Dec
# Measured 21 Dec (Standard: 2B turbo + 4B songwriter, both offloaded): the models take 14 GB, the process held 27.8 GB
# private / 22.9 GB in use, and this 31 GB PC had 0.9 GB left. Two causes in ACE-Step's songwriter (llm_inference.py),
# both repaired here without touching the ACE-Step folder:
# 1. from_pretrained without a dtype loads the 4B in float32 (15.6 GB) and only then converts it to bfloat16 (7.8 GB):
#    loading took 20.7 s and the float32 copy stayed with the process (+7 GB).
# 2. Every song with the songwriter moves it to the card and back; model.to("cpu") makes NEW 7.8 GB tensors each time,
#    and torch's allocator on Windows does not hand the old ones back (ACE-Step PR #1368 shows the same for the DiT).
_ORIG_AUTO_LM = None
_ORIG_LM_CONTEXT = LLMHandler._load_model_context


class _SongwriterInBf16:
    """Stands in for transformers' AutoModelForCausalLM inside acestep.llm_inference: the songwriter is loaded straight
    in bfloat16 on a graphics card (where ACE-Step converts it to bfloat16 anyway), never via a float32 copy."""

    @staticmethod
    def from_pretrained(*args, **kwargs):
        if torch.cuda.is_available():
            kwargs.setdefault("torch_dtype", torch.bfloat16)
        return _ORIG_AUTO_LM.from_pretrained(*args, **kwargs)


@contextlib.contextmanager
def songwriter_on_card(handler):
    """ACE-Step's LLMHandler._load_model_context, but the songwriter keeps ONE copy in RAM: on the way to the card its
    tensors are copied (the RAM copy stays), on the way back they point at that same RAM copy again (nothing new is
    made). On the card the floating-point tensors get the handler's dtype, as ACE-Step's model.to(device).to(dtype)."""
    model = getattr(handler, "llm", None)
    if not handler.offload_to_cpu or handler.llm_backend in ("vllm", "mlx") or model is None:
        yield
        return
    try:
        current = next(model.parameters()).device.type
    except StopIteration:
        current = None
    if current == str(handler.device).split(":")[0]:  # an outer block already put it on the card
        yield
        return
    tensors = list(model.named_parameters()) + list(model.named_buffers())
    ram = getattr(model, "_music_lab_ram", None)
    if ram is None or set(ram) != {n for n, _ in tensors}:
        ram = {n: t.data for n, t in tensors}
        model._music_lab_ram = ram
    for n, t in tensors:
        src = ram[n]
        t.data = src.to(handler.device, dtype=handler.dtype if src.is_floating_point() else src.dtype)
    try:
        yield
    finally:
        for n, t in tensors:
            t.data = ram[n]
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()


try:
    import acestep.llm_inference as _llm_inference
    if _llm_inference.AutoModelForCausalLM is not _SongwriterInBf16:  # imported twice: wrap once
        _ORIG_AUTO_LM = _llm_inference.AutoModelForCausalLM
        _llm_inference.AutoModelForCausalLM = _SongwriterInBf16
    LLMHandler._load_model_context = songwriter_on_card
except (ImportError, AttributeError):  # another ACE-Step version: it keeps its own way
    pass
TEXT_TOKEN_LIMIT = 256  # conditioning_text.py truncates the DiT text prompt here (instruction + caption + metas)
TURBO_STEPS = 8
TURBO_SHIFT = 3.0  # not auto-corrected for turbo; the docs say set it yourself

# Remix methods. "keep" is the one slider in the page, 0 = only the new style, 1 = the original.
# Measured 5 Dec on In Da Club 30-90 s (proeven/): melody = chroma, sound = MFCC similarity with the original;
# an unrelated song scores melody 0.77 / sound 0.0.
#   morph:       keep 0 -> .76/.14, .25 -> .86/.38, .5 -> .95/.56, .75 -> .96/.68, 1 -> .96/.73   (smooth: default)
#   cover_noise: strength .05 -> .86/.22, .15 -> .94/.54, .25 -> .96/.64, .5 -> .98/.83         (stays closer)
#   cover:       .25/.5/.75 -> .78-.79 / .02-.12: the slider does nothing measurable, so not offered in the page.
REMIX_METHODS = ("morph", "cover_noise", "cover")
PAGE_REMIX_METHODS = ("morph", "cover_noise")
COVER_NOISE_MAX = 0.5  # keep 1.0 -> strength .5; above that it is the original with a coat of paint


@dataclass
class Request:
    mode: str = "create"               # "create" or "remix"
    style: str = ""
    lyrics: str = ""
    instrumental: bool = False
    duration: Optional[float] = None   # seconds; None = let the model choose
    bpm: Optional[int] = None
    keyscale: str = ""
    seed: Optional[int] = None         # None = random
    versions: int = 2
    use_lm: bool = True                # the 5Hz "songwriter" plans the song (only for create)
    rewrite_style: bool = False        # let the LM rewrite the style prompt (off: keeps the absurd prompt intact)
    source_path: Optional[str] = None  # remix only
    remix_method: str = "cover"
    keep: float = 0.5                  # remix only
    source_caption: str = ""           # remix "morph" only: what the original sounds like
    lokr: Optional[str] = None         # path of a LoKr checkpoint dir, None = none
    lokr_scale: float = 1.0
    profile: str = "standard"          # key in PROFILES (model choice in the page)
    decoder: str = "official"          # key in DECODERS
    time_lyrics: bool = True           # LRC module L1: work out when every word is sung (off for the benchmark)


@dataclass
class TimingRequest:
    """"Time the lyrics" of a song that is already in the library (LRC module L1): imports, YuE2 songs, songs from
    before L1. The ACE-Step music model listens to the song itself; nothing new is made."""
    entry_id: str
    audio_path: str
    lyrics: str
    title: str = ""
    style: str = ""
    language: str = ""
    bpm: Optional[int] = None
    keyscale: str = ""
    timesignature: str = ""
    duration: float = 0.0
    profile: str = "standard"          # the model to load when none is loaded; a loaded one is used as it is
    # CODE 3.5: the person agreed to replace timing changed by hand. Retry asks again when it did not and the timing
    # was changed by hand since.
    replace_edited: bool = False


def wants_instrumental(mode: str, instrumental: bool, lyrics: str) -> bool:
    """Create: an empty lyrics box means instrumental (6 Dec). The model never saw empty lyrics in training:
    songs without words were always labelled [Instrumental] (training/dataset_builder_modules/metadata.py), and
    ACE-Step's own server treats empty as instrumental too. Remix keeps an empty box empty: there the sung lyrics of
    the original are what matter."""
    return bool(instrumental) or (mode == "create" and not (lyrics or "").strip())


def needs_language(req: "Request") -> bool:
    """Only sung lyrics have a language to find."""
    return not wants_instrumental(req.mode, req.instrumental, req.lyrics) and bool((req.lyrics or "").strip())


@dataclass
class Version:
    path: str
    seed: Optional[int]
    seconds: float
    lm: dict = field(default_factory=dict)
    language: str = ""                 # the vocal language handed to the music model
    words: Optional[dict] = None       # LRC module L1: the lyric timing (app/lyric_timing.document), None = none


ProgressFn = Callable[[float, str], None]


MODELS_ROOT = models.MODELS_ROOT  # settings.json "models_root" (M3); the models live in its checkpoints folder


def sampling_for(dit_config: str) -> dict:
    """Turbo models are distilled to 8 steps without CFG; sft/base need ~50 steps with CFG (README model zoo).
    Shift: 3.0 is the turbo value; sft/base default to 1.0 (docs/en/INFERENCE.md:353,376). 7 Dec, XL best goa
    on shift 1.0: "klinkt al een heel stuk beter, degelijke 4/4 kick, wat percussie" (on 3.0, 6 Dec: no synths)."""
    if "turbo" in dit_config:
        return {"inference_steps": TURBO_STEPS, "shift": TURBO_SHIFT}
    return {"inference_steps": 50, "shift": 1.0, "guidance_scale": 7.0}


SCRAGVAE_PATH = os.path.join(models.CHECKPOINTS, "scragvae")

# The model choice in the page: every music model of the catalog (app/models.py, with the measured set-ups). All of
# them live in one checkpoints folder, so ACE-Step finds the shared VAE, text encoder and songwriters next to them.
PROFILES = {d.key: {"label": d.label, "dit": d.folder, "root": MODELS_ROOT, "lm": d.lm, "offload_dit": d.offload_dit,
                    "offload_lm": d.offload_lm, "family": d.family, "max_batch": d.max_batch} for d in models.DITS}
DECODERS = {"official": None, "scragvae": SCRAGVAE_PATH}


def profile_available(key: str) -> bool:
    """Installed completely, starter pack included: otherwise ACE-Step would download ~10 GB by itself on loading."""
    return models.dit_available(key)


class Engine:
    def __init__(self, dit_config: str = "acestep-v15-turbo", lm_model: str = "acestep-5Hz-lm-4B",
                 project_root: Optional[str] = None, vae: Optional[str] = None, offload_dit: bool = False,
                 offload_lm: bool = True):
        """project_root: folder whose `checkpoints` holds the models. Default = the studio's models folder (settings
        "models_root"), where every model lives side by side with the shared VAE, text encoder and songwriters. On
        the test PC the first ones are junctions into the ACE-Step install. vae: None = official, or an absolute path."""
        self.dit_config = dit_config
        self.lm_model = lm_model
        self.project_root = project_root or MODELS_ROOT
        self.vae = vae
        self.offload_dit = offload_dit
        self.offload_lm = offload_lm
        self.sampling = sampling_for(dit_config)
        self.dit: Optional[AceStepHandler] = None
        self.llm: Optional[LLMHandler] = None
        self.lokr_path: Optional[str] = None
        self.lokr_scale: float = 1.0
        self.allow_lm_batch = False  # both versions' audio codes in one LM pass (measured in proef 3)
        self.profile: Optional[str] = None
        self.decoder = "official"
        self.max_batch = 2
        self.ready = False
        # The Stop button (M2): the job runner sets this for the time of one job. Checked before every songwriter
        # token and every step of the music model, see _watch_llm / _watch_dit.
        self.should_stop: Optional[Callable[[], bool]] = None

    # ---------------------------------------------------------------- stop
    def check_stop(self) -> None:
        f = self.should_stop
        if f is not None and f():
            raise Stopped()

    def _watch_llm(self, llm) -> None:
        """Stop between two tokens of the songwriter: both of ACE-Step's own decoding loops call _forward_pass once per
        token (llm_inference.py:2567 and :2681). Writing audio codes is the long wait (minutes on XL best, 6 Dec)."""
        orig = getattr(llm, "_forward_pass", None)
        if orig is None or getattr(orig, "_ace_studio", False):
            return

        def forward(*args, **kwargs):
            self.check_stop()
            return orig(*args, **kwargs)

        forward._ace_studio = True
        llm._forward_pass = forward

    def _watch_dit(self, dit) -> None:
        """Stop between two steps of the music model: its decoder runs once per diffusion step (8 on turbo, 50 on
        XL best). It runs in ACE-Step's own thread; the error comes back through generate_music's result."""
        decoder = getattr(getattr(dit, "model", None), "decoder", None)
        if decoder is not None:
            def before_step(_module, _inputs):
                self.check_stop()

            decoder.register_forward_pre_hook(before_step)
        # With offload_dit (Standard) every model first moves to the card. Measured 16 Dec: a Stop during "Generating"
        # took 16.8 s, of which 8.9 s moving the music model onto the card and 3.7 s back, before the first step could
        # stop it. A move cannot be interrupted, so check right BEFORE each one: ACE-Step moves every model (vae,
        # text_encoder, model) through this one context.
        orig_ctx = getattr(dit, "_load_model_context", None)
        if orig_ctx is None or getattr(orig_ctx, "_ace_studio", False):
            return

        @contextlib.contextmanager
        def load_ctx(name):
            self.check_stop()
            with orig_ctx(name):
                yield

        load_ctx._ace_studio = True
        dit._load_model_context = load_ctx

    # ---------------------------------------------------------------- loading
    def load(self, log: Callable[[str], None] = print) -> None:
        t0 = time.time()
        self.load_dit(log)
        self.load_lm(log)
        self.ready = True
        log(f"Models ready in {time.time() - t0:.0f} s")

    def use_profile(self, key: str, decoder: str = "official", log: Callable[[str], None] = print) -> bool:
        """Switch to a page profile; reloads only what changes. Returns True when something was (re)loaded."""
        if key not in PROFILES:
            raise ValueError(f"unknown model {key}")
        if decoder not in DECODERS:
            raise ValueError(f"unknown decoder {decoder}")
        if not profile_available(key):
            raise RuntimeError(f"model {PROFILES[key]['label']} is not downloaded")
        p = PROFILES[key]
        want_dit = (p["dit"], p["root"], DECODERS[decoder], p["offload_dit"])
        # The preferred songwriter, or the best one that is installed (the starter pack only has the 1.7B).
        want_lm = (models.songwriter_for(models.DIT_BY_KEY[key]), p["offload_lm"])
        have_dit = (self.dit_config, self.project_root, self.vae, self.offload_dit) if self.dit is not None else None
        have_lm = (self.lm_model, self.offload_lm) if self.llm is not None else None
        # Only "nothing to do" when the models are also READY: after a switch that failed half-way the names can
        # match while the engine is unusable (review 5 Dec).
        if self.ready and want_dit == have_dit and want_lm == have_lm:
            self.profile, self.decoder = key, decoder
            return False
        self.ready = False
        self.profile = None  # nothing usable is loaded until this switch is done; a failed switch leaves it None
        t0 = time.time()
        if want_lm != have_lm and self.llm is not None:
            self.llm.unload()
            self.llm = None
        if want_dit != have_dit and self.dit is not None:
            self.dit = None  # drop every reference, then give the memory back before the next model arrives
            self.lokr_path = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        self.dit_config, self.project_root, self.vae, self.offload_dit = want_dit
        self.lm_model, self.offload_lm = want_lm
        self.sampling = sampling_for(self.dit_config)
        self.max_batch = p.get("max_batch", 2)
        if self.dit is None:
            self.load_dit(log)
        if self.llm is None:
            self.load_lm(log)
        self.profile, self.decoder = key, decoder
        self.ready = True
        log(f"Model {p['label']} ({decoder} decoder) ready in {time.time() - t0:.0f} s")
        return True

    def release_gpu(self) -> None:
        """Give the whole card to another model (YuE2 covers, 6 Dec). Everything is unloaded; the next ACE job loads
        again on its own (not ready -> jobs._needs_switch), ~30-45 s. On XL the 9 GB music model otherwise stays on
        the 16 GB card, and YuE2 needs 8.4 GB for a 4:48 cover."""
        if self.llm is not None:
            self.llm.unload()
            self.llm = None
        self.dit = None
        self.lokr_path = None
        self.ready = False
        self.profile = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    def load_dit(self, log: Callable[[str], None] = print) -> None:
        log(f"Loading music model ({self.dit_config})...")
        # Built in a local variable and only kept when it loaded: a load that crashes half-way (e.g. out of memory)
        # used to stay in self.dit, and the next switch then thought it was loaded and skipped it (review 5 Dec).
        dit = AceStepHandler()
        # offload_dit: the music model leaves the GPU while the songwriter writes. offload_to_cpu alone moved the VAE and
        # text encoder but skipped the DiT itself (init_service_offload_context.py:19), so XL (9 GB) + LM (8 GB) overflowed
        # the 16 GB card and the songwriter slowed from ~30 s to 80+ s (5 Dec).
        # offload_to_cpu is now always on: the VAE and text encoder (~1.5 GB) only sit on the card while they work.
        # That also makes ACE-Step skip its pre-flight estimate, which refused XL best above ~4 min (5 Dec).
        # Whether the big music model itself moves is offload_dit (per profile).
        msg, ok = dit.initialize_service(project_root=self.project_root, config_path=self.dit_config,
                                         device="auto", offload_to_cpu=True,
                                         offload_dit_to_cpu=self.offload_dit, vae_checkpoint=self.vae)
        if not ok:
            raise RuntimeError(f"music model did not load: {msg}")
        self._watch_dit(dit)
        # Final review B6 (19 Dec): /api/budget counts with a tokenizer of its own. A fast tokenizer changes its own
        # settings on every call (cut at 256 or 2048 tokens), and two threads doing that at once fail with "Already
        # borrowed": a style typed while a job was at "Preparing" could make that job fail. Copied here, while no job
        # can use this model yet.
        import copy
        try:
            self.budget_tokenizer = copy.deepcopy(dit.text_tokenizer)
        except Exception:  # noqa: BLE001  not copyable: the budget shares the model's own, as before
            self.budget_tokenizer = None
        self.dit = dit

    def load_lm(self, log: Callable[[str], None] = print) -> None:
        log(f"Loading songwriter model ({self.lm_model})...")
        llm = LLMHandler()  # local until loaded, same reason as load_dit
        # offload_to_cpu: the 4B songwriter only sits on the GPU while it writes. Kept on the GPU (5 Dec eindtest) it left
        # 2.3 GB free and ACE-Step's VRAM guard cut every 90 s song and every remix to ONE version, after the songwriter
        # had already spent 4 minutes writing codes for two.
        msg, ok = llm.initialize(checkpoint_dir=models.CHECKPOINTS, lm_model_path=self.lm_model,
                                 backend="pt", device="auto", offload_to_cpu=self.offload_lm, dtype=None)
        if not ok:
            raise RuntimeError(f"songwriter model did not load: {msg}")
        self._watch_llm(llm)
        self.llm = llm

    # ---------------------------------------------------------------- style budget
    def style_budget(self, style: str, bpm: Optional[int] = None, keyscale: str = "",
                     duration: Optional[float] = None) -> dict:
        """How much of the style prompt the music model actually reads.

        The DiT sees "instruction, caption, metas" cut at 256 tokens, so a long caption silently pushes BPM, key and
        length out. We count with the model's own tokenizer and the model's own metas format.
        """
        dit = self.dit  # local ref: a model switch in the worker thread may drop self.dit meanwhile
        if dit is None or not self.ready:
            raise RuntimeError("models are not loaded yet")
        tok = getattr(self, "budget_tokenizer", None) or dit.text_tokenizer
        metas = dit._dict_to_meta_string({"bpm": bpm or "N/A", "keyscale": keyscale or "N/A",
                                          "timesignature": "N/A", "duration": int(duration or 600)})
        instruction = dit._format_instruction(DEFAULT_DIT_INSTRUCTION)
        fixed = len(tok(SFT_GEN_PROMPT.format(instruction, "", metas)).input_ids)
        budget = TEXT_TOKEN_LIMIT - fixed
        enc = tok(style, add_special_tokens=False, return_offsets_mapping=True)
        n = len(enc.input_ids)
        cut_char = None
        if n > budget:
            cut_char = enc.offset_mapping[budget - 1][1] if budget > 0 else 0
        return {"tokens": n, "budget": budget, "fits": n <= budget, "cut_char": cut_char}

    # ---------------------------------------------------------------- LoKr / LoRA ("Sound")
    def _unload_sound(self) -> str:
        """Take the sound off the music model, really.

        ACE-Step's unload_lora (ours 6d467e4, and still upstream 16 Dec) takes a PEFT LoRA off with get_base_model(),
        but PEFT leaves its LoRA layers inside that model, and restoring the backup then misses ("Missing keys ...
        Unexpected keys"). Measured 16 Dec on XL: the song after the deep house LoRA, without any sound chosen, was
        bit-identical to the one with it. PEFT's own unload() takes the layers out; ACE-Step then restores its backup
        of the base weights as for a plain decoder (and resets its bookkeeping). A LoKr goes through LyCORIS' restore()
        in ACE-Step and needs nothing here."""
        try:
            from peft import PeftModel
        except ImportError:
            PeftModel = None
        decoder = self.dit.model.decoder
        if PeftModel is not None and isinstance(decoder, PeftModel):
            self.dit.model.decoder = decoder.base_model.unload()
        return self.dit.unload_lora()

    def set_lokr(self, path: Optional[str], scale: float = 1.0) -> str:
        path = os.path.normpath(path) if path else None
        if path != self.lokr_path:
            if self.lokr_path:
                self._unload_sound()
                self.lokr_path = None
            if path:
                msg = self.dit.load_lora(path)
                if not msg.startswith("✅"):
                    raise RuntimeError(f"The sound did not load: {msg}")
                try:
                    # LyCORIS builds the LoKr modules on the CPU and ACE-Step never moves them (26 Oct: one CPU core
                    # busy for 40 min). Put the adapter on the decoder's device and dtype. Only a LoKr has that net:
                    # a plain (PEFT) LoRA is moved by ACE-Step itself. 16 Dec: this line assumed a LoKr, and the three
                    # LoRAs of a genre test failed on it.
                    decoder = self.dit.model.decoder
                    lycoris = getattr(decoder, "_lycoris_net", None)
                    if lycoris is not None:
                        ref = next(decoder.parameters())
                        lycoris.to(device=ref.device, dtype=ref.dtype)
                except Exception:
                    # ACE-Step has the adapter by now: take it off again, or the next song without a sound would
                    # still get it (the motor would think nothing is loaded).
                    self._unload_sound()
                    raise
                self.lokr_path = path
        if self.lokr_path:
            self.dit.set_lora_scale(float(scale))
            self.lokr_scale = float(scale)
        return f"LoKr: {self.lokr_path or 'none'} @ {self.lokr_scale}"

    # ---------------------------------------------------------------- language
    def detect_language(self, req: Request) -> str:
        """The language of the lyrics, from the songwriter's own first step (text only, no audio codes).

        The music model always got "unknown" (review 5-6 Dec). In remix and in Create without the songwriter the
        songwriter does not run; in Create WITH it, ACE-Step loses what it found: parse_lm_output stores "language"
        and inference.py:807 reads "vocal_language". So we ask for it ourselves and hand it over.
        Greedy (temperature 0): the same lyrics always give the same language, so a seed still fixes the song.
        The style is not rewritten here (use_cot_caption off). Any trouble = "unknown", never a failed job."""
        llm = self.llm
        if llm is None or not getattr(llm, "llm_initialized", False):
            return "unknown"
        try:
            # use_cot_metas must stay on: without it ACE-Step skips this whole step (llm_inference.py:1367).
            res = llm.generate_with_stop_condition(caption=req.style or "", lyrics=req.lyrics or "", infer_type="dit",
                                                   temperature=0.0, use_cot_metas=True, use_cot_caption=False,
                                                   use_cot_language=True)
        except Exception as e:
            print(f"[music-lab] language detection failed, using 'unknown': {e}", flush=True)
            return "unknown"
        lang = str(((res or {}).get("metadata") or {}).get("language") or "").strip().lower()
        return lang if lang in VALID_LANGUAGES else "unknown"

    # ---------------------------------------------------------------- generation
    def _params(self, req: Request, language: str = "unknown") -> GenerationParams:
        instrumental = wants_instrumental(req.mode, req.instrumental, req.lyrics)
        lyrics = "[Instrumental]" if instrumental else (req.lyrics or "")
        common = dict(caption=req.style, lyrics=lyrics, instrumental=instrumental, vocal_language=language,
                      bpm=req.bpm, keyscale=req.keyscale or "",
                      duration=float(req.duration) if req.duration else -1.0, seed=-1, **self.sampling)
        if req.mode == "create":
            # Songwriter off = no LM at all. With only thinking=False the LM still picked BPM, key and time signature
            # (5 Dec: 143, 44 and 136 BPM for a style that says "145 bpm", once in 2/4).
            return GenerationParams(task_type="text2music", thinking=req.use_lm,
                                    use_cot_caption=req.use_lm and req.rewrite_style,
                                    use_cot_metas=req.use_lm, use_cot_language=req.use_lm, **common)
        if req.mode != "remix":
            raise ValueError(f"unknown mode {req.mode}")
        if not req.source_path or not os.path.isfile(req.source_path):
            raise ValueError("remix needs a source file")
        keep = min(1.0, max(0.0, float(req.keep)))
        p = GenerationParams(task_type="cover", src_audio=req.source_path, thinking=False, use_cot_caption=False,
                             use_cot_metas=False, use_cot_language=False, **common)
        if req.remix_method == "cover":
            p.audio_cover_strength = keep           # share of the 8 steps that listen to the original
        elif req.remix_method == "cover_noise":
            p.audio_cover_strength = 1.0
            p.cover_noise_strength = keep * COVER_NOISE_MAX  # start from the original's own sound, img2img-style
        elif req.remix_method == "morph":
            p.flow_edit_morph = True
            p.flow_edit_source_caption = req.source_caption or "the original song"
            p.flow_edit_source_lyrics = ""
            p.flow_edit_n_min = 0.0
            # Proef 2 (5 dec): a LONGER edit window keeps MORE of the original (n_max .25 -> melody .85 / sound .37;
            # .75 -> .95 / .69). So keep maps straight onto n_max; 1 - keep was backwards.
            p.flow_edit_n_max = keep
        else:
            raise ValueError(f"unknown remix method {req.remix_method}")
        return p

    def generate(self, req: Request, out_dir: str, progress: Optional[ProgressFn] = None) -> list[Version]:
        if not self.ready:
            raise RuntimeError("models are not loaded yet")
        os.makedirs(out_dir, exist_ok=True)
        # Which sound fits which model is checked by the server (app/loras.py "fits"); a sound that does not fit
        # anyway fails in set_lokr ("The sound did not load"), before anything is made.
        self.set_lokr(req.lokr, req.lokr_scale)
        n = max(1, int(req.versions))
        all_seeds = None if req.seed is None else [(int(req.seed) + i) % 2**32 for i in range(n)]  # A4: < 2**32

        def _progress(value=0.0, desc=None, *args, **kwargs):
            if progress is None:
                return
            if desc is None and args:
                desc = args[0]
            try:
                progress(float(value), str(desc or ""))
            except Exception:
                pass

        language = "unknown"
        if needs_language(req):
            _progress(0.0, "Detecting the language")
            language = self.detect_language(req)  # a Stop in here becomes "unknown"; caught on the next line
        self.check_stop()

        # ACE-Step's VRAM guard can quietly make fewer versions than asked (5 Dec: XL best remix, 4.1 GB free ->
        # 1 of 2). Then we make the rest in extra rounds with the next seeds, instead of handing back one version.
        versions: list[Version] = []
        t0 = time.time()
        timing_s = 0.0
        for _round in range(n):
            todo = min(n - len(versions), self.max_batch)
            if todo <= 0:
                break
            seeds = None if all_seeds is None else all_seeds[len(versions):len(versions) + todo]
            # Open (5 Dec): on XL best the 2nd render in one process is 3-4x slower (65 -> 187/264 s) and the 2nd LM pass
            # too (62 -> 103 s). empty_cache() between renders did NOT help (tested), so it is not a fragmented cache.
            if seeds is not None:
                # ACE-Step seeds the audio codes and the music model, but not the songwriter's first step (BPM, key,
                # length are sampled unseeded), so the same seed gave a different song every time (5 Dec).
                torch.manual_seed(seeds[0])
                if torch.cuda.is_available():
                    torch.cuda.manual_seed_all(seeds[0])
            config = GenerationConfig(batch_size=todo, use_random_seed=seeds is None, seeds=seeds,
                                      audio_format="flac", allow_lm_batch=self.allow_lm_batch)
            result = generate_music(self.dit, self.llm, self._params(req, language), config, save_dir=out_dir,
                                    progress=_progress)
            # ACE-Step turns our Stopped into an error result (or, stopped in VAE decoding, a finished one): a Stop
            # always wins, and nothing made after it is kept.
            self.check_stop()
            if not result.success or not result.audios:
                if versions:
                    break  # keep what we have; the job reports the shortfall
                raise RuntimeError(result.error or result.status_message or "generation failed")
            lm = (result.extra_outputs or {}).get("lm_metadata") or {}
            lm = {k: v for k, v in lm.items() if isinstance(v, (str, int, float, bool)) or v is None}
            new = [Version(path=a["path"], seed=(a.get("params") or {}).get("seed"), seconds=0.0, lm=lm,
                           language=language)
                   for a in result.audios[:todo]]
            if req.time_lyrics and needs_language(req):
                t_timing = time.time()
                self._time_versions(new, result.extra_outputs, _progress)
                timing_s += time.time() - t_timing
            versions += new
        took = time.time() - t0 - timing_s  # the generation itself, as before L1 (the benchmark compares on it)
        for v in versions:
            v.seconds = took
        return versions

    # ---------------------------------------------------------------- lyric timing (LRC module L1)
    def _time_versions(self, new: list, ex: Optional[dict], progress) -> None:
        """While the song is made: ACE-Step hands back the latent and the conditioning of every version, so one extra
        step of the music model gives its attention per word (+1.5-3.8 s per version, measured 20 Dec). A timing that
        fails never costs the song: it is made, and "Time the lyrics" can try again later."""
        if not ex or ex.get("pred_latents") is None or ex.get("lyric_token_idss") is None:
            print("[music-lab] no lyric timing: ACE-Step kept no latents (its save-memory mode is on)", flush=True)
            return
        progress(0.99, "Timing the lyrics")
        with dit_stays_on_card(self.dit):
            for i, v in enumerate(new):
                self.check_stop()
                try:
                    v.words = self._lyric_doc(ex, i, sf.info(v.path).duration, "create")
                except Stopped:
                    raise
                except Exception as e:  # noqa: BLE001
                    print(f"[music-lab] lyric timing of one version failed, the song is kept: {e}", flush=True)
        self.check_stop()

    def _lyric_doc(self, ex: dict, index: int, duration: float, how: str) -> dict:
        """The timing of version `index` from generate_music's extra_outputs (lyric_timing.align does the rest)."""
        dit = self.dit
        t0 = time.time()
        ids = ex["lyric_token_idss"][index:index + 1]
        language = header_language(dit.text_tokenizer, ids)
        with attention_matrix() as got:
            res = dit.get_lyric_timestamp(
                pred_latent=ex["pred_latents"][index:index + 1],
                encoder_hidden_states=ex["encoder_hidden_states"][index:index + 1],
                encoder_attention_mask=ex["encoder_attention_mask"][index:index + 1],
                context_latents=ex["context_latents"][index:index + 1], lyric_token_ids=ids,
                total_duration_seconds=float(duration), vocal_language=language,
                inference_steps=int(self.sampling["inference_steps"]), seed=42)
        if not res.get("success"):
            raise RuntimeError(res.get("error") or "ACE-Step found no timing")
        if "calc" not in got:
            raise RuntimeError("ACE-Step did not hand over its attention matrix (another ACE-Step version?)")
        texts = lyric_timing.decode_tokens(got["tokens"],
                                           lambda t: dit.text_tokenizer.decode(t, skip_special_tokens=False))
        lines = lyric_timing.align(got["calc"], texts, duration)
        return lyric_timing.document(lines, duration, how, model=self.profile or self.dit_config, language=language,
                                     seconds=time.time() - t0)

    def time_song(self, req: "TimingRequest", tmp: str, progress: Callable[[str], None] = lambda _s: None) -> dict:
        """"Time the lyrics" afterwards (proef 20 Dec, "achteraf t2m"): the conditioning comes from the lyrics and the
        style as for a new song, the latent from the song itself (the audio decoder in reverse). ACE-Step has no public
        function that only builds the conditioning, so it makes a song of ONE step (thrown away) and hands back its
        conditioning; its own latent is then replaced by the real one."""
        if not self.ready:
            raise RuntimeError("models are not loaded yet")
        self.set_lokr(None)  # measured on the plain model; the next song puts its own sound back
        dit = self.dit
        t0 = time.time()
        duration = sf.info(req.audio_path).duration
        # The song's own language, else "unknown". Not asked of the songwriter (21 Dec): it answered "unknown" for
        # English lyrics anyway (also in Create), took 5-10 s, and Midnight Diner timed with "unknown" gave the same
        # words as the trial with "en" (98 % within 0.15 s).
        language = (req.language or "").strip().lower()
        if language not in VALID_LANGUAGES:
            language = "unknown"
        self.check_stop()
        progress("Listening to the song")
        wav = dit.process_src_audio(req.audio_path)
        if wav is None:
            raise RuntimeError("ACE-Step could not read the audio of this song")
        torch.manual_seed(0)  # ACE-Step's audio encoder samples from the global random generator
        with dit._load_model_context("vae"):
            real = dit._encode_audio_to_latents(wav.to(dit.device)).unsqueeze(0).float().cpu()  # [1, frames, dim]
        del wav
        self.check_stop()
        progress("Reading the lyrics")
        params = GenerationParams(task_type="text2music", caption=req.style or "", lyrics=req.lyrics,
                                  instrumental=False, vocal_language=language, duration=float(duration),
                                  bpm=req.bpm, keyscale=req.keyscale or "", timesignature=req.timesignature or "",
                                  inference_steps=1, shift=self.sampling.get("shift", 1.0), seed=1, thinking=False,
                                  use_cot_caption=False, use_cot_metas=False, use_cot_language=False)
        config = GenerationConfig(batch_size=1, use_random_seed=False, seeds=[1], audio_format="flac")
        with dit_stays_on_card(dit):
            result = generate_music(dit, None, params, config, save_dir=tmp)
            self.check_stop()
            ex = dict(result.extra_outputs or {}) if result.success else {}
            if ex.get("context_latents") is None or ex.get("lyric_token_idss") is None:
                raise RuntimeError(result.error or "ACE-Step kept no conditioning (its save-memory mode is on)")
            n = ex["context_latents"].shape[1]
            lat = real[:, :n]
            if lat.shape[1] < n:  # a frame or two short: repeat the last one
                lat = torch.cat([lat, lat[:, -1:].repeat(1, n - lat.shape[1], 1)], 1)
            ex["pred_latents"] = lat.to(ex["pred_latents"].dtype if ex.get("pred_latents") is not None else lat.dtype)
            progress("Timing the lyrics")
            doc = self._lyric_doc(ex, 0, duration, "after")
        doc["seconds"] = round(time.time() - t0, 2)
        return doc


_LANGUAGE_HEAD = re.compile(r"^# Languages\n(.*?)\n\n# Lyric\n", re.S)


def header_language(tokenizer, ids) -> str:
    """The language ACE-Step really wrote above the lyrics (it can come from the songwriter's metas instead of what we
    handed over): get_lyric_timestamp needs the same one to know where the lyrics start."""
    seq = ids[0].tolist() if hasattr(ids, "tolist") else list(ids[0])
    m = _LANGUAGE_HEAD.match(tokenizer.decode(seq[:48], skip_special_tokens=False))
    return m.group(1) if m else "unknown"


@contextlib.contextmanager
def attention_matrix():
    """What ACE-Step's own DTW gets (the cleaned-up attention per token and frame), caught on its way in. ACE-Step's
    own timing is still made (and thrown away): its DTW cannot start after an intro (see app/lyric_timing.py)."""
    from acestep.core.scoring import dit_alignment
    got = {}
    cls = dit_alignment.MusicStampsAligner
    orig = cls.get_timestamps_and_lrc

    def catch(self, calc_matrix, lyrics_tokens, total_duration_seconds):
        got.update(calc=np.asarray(calc_matrix, dtype=np.float32), tokens=list(lyrics_tokens))
        return orig(self, calc_matrix, lyrics_tokens, total_duration_seconds)

    cls.get_timestamps_and_lrc = catch
    try:
        yield got
    finally:
        cls.get_timestamps_and_lrc = orig
