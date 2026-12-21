"""Which models exist, which are on this PC, and what each one needs (bouwplan M3). No torch: the page can list the
models while nothing is loaded, and before anything is downloaded.

Everything lives in <models_root>/checkpoints, ACE-Step's own layout. ACE-Step downloads its "main model" by itself
the moment one of its four parts is missing (turbo, vae, text encoder, songwriter 1.7B; init_service_downloads.py:31),
silently and ~10 GB. So an ACE-Step model only counts as installed when that starter pack is complete too.
"""
import os
from dataclasses import dataclass, field
from typing import Optional

from .settings import SETTINGS

MODELS_ROOT = SETTINGS["models_root"]
CHECKPOINTS = os.path.join(MODELS_ROOT, "checkpoints")
MAIN_REPO = "ACE-Step/Ace-Step1.5"
STARTER_PARTS = ("acestep-v15-turbo", "vae", "Qwen3-Embedding-0.6B", "acestep-5Hz-lm-1.7B")  # = ACE-Step's own list
WEIGHT_FILES = ("model.safetensors", "model.safetensors.index.json", "pytorch_model.bin",  # = _contains_model_weights
                "pytorch_model.bin.index.json", "diffusion_pytorch_model.safetensors",
                "diffusion_pytorch_model.safetensors.index.json", "diffusion_pytorch_model.bin",
                "diffusion_pytorch_model.bin.index.json")


@dataclass
class Item:
    """One thing that can be downloaded (a repo, or a part of one)."""
    key: str
    group: str                      # starter, music, songwriter, decoder
    label: str
    what: str                       # one sentence for the page
    folders: tuple                  # folders under checkpoints/ that must hold weights
    repo: str
    local: str = ""                 # download into checkpoints/<local>; "" = into checkpoints/ itself (the main repo)
    patterns: Optional[list] = None
    size_gb: float = 0.0            # download size, read from HuggingFace on 16 Dec 2026 (all MIT)
    vram: str = ""
    license: str = "MIT"
    revision: str = ""              # the version on HuggingFace (a commit): see REVISIONS


@dataclass
class Dit:
    """A music model the model chooser can offer. Settings measured on the 16 GB RX 9070 where `measured`."""
    key: str                        # profile key, also stored in the library ("profile")
    folder: str
    label: str
    family: str                     # "2b" or "xl": which LoRA/LoKr sounds fit, and whose time rates to start from
    hint: str
    lm: str                         # preferred songwriter; a smaller one is used when it is not there
    offload_dit: bool
    offload_lm: bool = True
    max_batch: int = 2
    measured: bool = True
    item: str = ""                  # catalog item that downloads it


# Proef 5 (5 Dec): standard = both models leave the card in turn -> 180 s song in 67 s (was 240 s with the music model
# parked on the card). XL (9 GB) stays on the card, the small 1.7B songwriter moves (<1 s) -> 180 s in 145 s, VRAM
# 15.6 GB. XL with the 4B songwriter: every swap of the two big models cost 24-31 s -> not offered.
# max_batch 1 on XL: "Insufficient free VRAM: need ~4.7 GB, only 4.6 GB available" (5 Dec, XL best 252 s).
DITS = [
    Dit("standard", "acestep-v15-turbo", "Standard (fast)", "2b",
        "Fastest. Sounds made for the Standard models work here.", "acestep-5Hz-lm-4B", True, item="starter"),
    Dit("sft", "acestep-v15-sft", "Standard best (slower)", "2b",
        "Standard in 50 steps instead of 8: more detail, about 6x slower. Not measured on this card yet.",
        "acestep-5Hz-lm-4B", True, measured=False, item="sft"),
    Dit("base", "acestep-v15-base", "Base", "2b",
        "The untuned Standard model, the base for training your own sound. Slow (50 steps). Not measured on this card yet.",
        "acestep-5Hz-lm-4B", True, measured=False, item="base"),
    # UX-review 18 Dec: the hint said "takes about twice as long"; the studio's own benchmark (2 min of music, RX 9070)
    # gave XL 15-20 s per minute of music against Standard 16-17 s, plus 36-38 s to load XL.
    Dit("xl", "acestep-v15-xl-turbo", "XL", "xl",
        "Bigger model, fuller production. Loading it takes about 40 s; after that it is about as fast as Standard on "
        "a 16 GB card.", "acestep-5Hz-lm-1.7B", False, max_batch=1,
        item="xl"),
    Dit("xl_best", "acestep-v15-xl-sft", "XL best (slower)", "xl",
        "Highest quality, slowest. A remix of a whole song takes about 8 minutes per version; XL does it in 1.5.",
        "acestep-5Hz-lm-1.7B", False, max_batch=1, item="xl_best"),
    Dit("xl_base", "acestep-v15-xl-base", "XL base", "xl",
        "The untuned XL model. Slow. Not measured on this card yet.", "acestep-5Hz-lm-1.7B", False, max_batch=1,
        measured=False, item="xl_base"),
]
SONGWRITERS = ("acestep-5Hz-lm-4B", "acestep-5Hz-lm-1.7B", "acestep-5Hz-lm-0.6B")  # best first

CATALOG = [
    Item("starter", "starter", "ACE-Step 1.5 starter pack",
         "Needed by every ACE-Step model. Holds Standard (fast), the audio decoder, the text encoder and the 1.7B "
         "songwriter.",
         STARTER_PARTS, MAIN_REPO, size_gb=10.1, vram="about 6 GB"),
    # UX-review 18 Dec: the same names as in the model chooser (they were "Standard best (2B SFT)", "XL (4B turbo)"
    # here and "Standard best (slower)", "XL" there); the technical name moved into the sentence. Base models: their own
    # group, they are meant for training.
    Item("sft", "music", "Standard best (slower)", "More detail than Standard, slower (2B SFT, 50 steps).", ("acestep-v15-sft",),
         "ACE-Step/acestep-v15-sft", "acestep-v15-sft", size_gb=4.8, vram="about 6 GB"),
    Item("base", "training", "Base", "The untuned 2B model: the starting point to train your own sound.",
         ("acestep-v15-base",),
         "ACE-Step/acestep-v15-base", "acestep-v15-base", size_gb=4.8, vram="about 6 GB"),
    Item("xl", "music", "XL", "Fuller production than Standard (4B turbo, 8 steps).", ("acestep-v15-xl-turbo",),
         "ACE-Step/acestep-v15-xl-turbo", "acestep-v15-xl-turbo", size_gb=20.0, vram="about 15 GB"),
    Item("xl_best", "music", "XL best (slower)", "The highest quality, the slowest (4B SFT, 50 steps).", ("acestep-v15-xl-sft",),
         "ACE-Step/acestep-v15-xl-sft", "acestep-v15-xl-sft", size_gb=20.0, vram="about 15 GB"),
    Item("xl_base", "training", "XL base", "The untuned XL model: the starting point to train your own sound.",
         ("acestep-v15-xl-base",),
         "ACE-Step/acestep-v15-xl-base", "acestep-v15-xl-base", size_gb=20.0, vram="about 15 GB"),
    Item("lm_4b", "songwriter", "Songwriter 4B",
         "Plans the song and writes its audio codes: the best one, used by the Standard models.", ("acestep-5Hz-lm-4B",),
         "ACE-Step/acestep-5Hz-lm-4B", "acestep-5Hz-lm-4B", size_gb=8.4, vram="about 8 GB while it writes"),
    Item("lm_06b", "songwriter", "Songwriter 0.6B", "The smallest songwriter, for cards with little memory.",
         ("acestep-5Hz-lm-0.6B",), "ACE-Step/acestep-5Hz-lm-0.6B", "acestep-5Hz-lm-0.6B", size_gb=1.4,
         vram="about 1.5 GB"),
    Item("scragvae", "decoder", "ScragVAE decoder", "Another audio decoder: a different sound from the same model.",
         ("scragvae",), "scragnog/Ace-Step-1.5-ScragVAE", "scragvae",
         patterns=["config.json", "diffusion_pytorch_model.safetensors", "README.md"], size_gb=0.7),
]
# Final review L3 (19 Dec 2026): every download is pinned to one version of its repo, the one checked that day (all of
# them unchanged since Feb-Apr 2026). ACE-Step loads these models with trust_remote_code, so code that a repo gets
# later would otherwise run on this PC unseen. A newer version = a new line here, after a look at what changed.
REVISIONS = {
    MAIN_REPO: "19671f406d603126926c1b7e2adc169acbcade22",
    "ACE-Step/acestep-v15-sft": "c410d249e71ea9385a7b586865e65b1473e1098d",
    "ACE-Step/acestep-v15-base": "e432212fec32b8965a14ffa57ae653438d6abd14",
    "ACE-Step/acestep-v15-xl-turbo": "d4a0b288b83ebb7e25a8c0b32c573c22e134e8ee",
    "ACE-Step/acestep-v15-xl-sft": "d06de46b4622f781cf07f4a013a67d591ca52819",
    "ACE-Step/acestep-v15-xl-base": "220c1166efbdd9583eafcb12eb160594bbfcb241",
    "ACE-Step/acestep-5Hz-lm-4B": "0a3ec94b557aea7d508da38b31cfe7341f6ff737",
    "ACE-Step/acestep-5Hz-lm-0.6B": "148d8ea0225bdab342ee1ae3a354275ccd60ca80",
    "scragnog/Ace-Step-1.5-ScragVAE": "0547ba36ff72b94ca3db3fa9194a59899ca37e5c",
}
for _item in CATALOG:
    _item.revision = REVISIONS[_item.repo]
ITEMS = {i.key: i for i in CATALOG}
DIT_BY_KEY = {d.key: d for d in DITS}


def downloading_marker(key: str) -> str:
    """Present while a download runs (and left behind when one broke off): the folders may hold half a model."""
    return os.path.join(CHECKPOINTS, f".downloading-{key}")


def has_weights(folder: str) -> bool:
    path = os.path.join(CHECKPOINTS, folder)
    return os.path.isdir(path) and any(os.path.exists(os.path.join(path, f)) for f in WEIGHT_FILES)


def installed(key: str) -> bool:
    item = ITEMS[key]
    return not os.path.exists(downloading_marker(key)) and all(has_weights(f) for f in item.folders)


def starter_ok() -> bool:
    return installed("starter")


def dit_available(key: str) -> bool:
    d = DIT_BY_KEY.get(key)
    return bool(d) and starter_ok() and installed(d.item)


# 21 Dec 2026, measured through the studio (Standard, 10 songs): with the 4B songwriter the studio holds about 20 GB
# of the PC's memory in use, with the 1.7B about 13 GB. On a PC with 16 GB Windows would move parts to the disk and
# everything gets slow. Below this much memory the studio takes the smaller songwriter.
BIG_SONGWRITER_RAM_GB = 24


def pc_ram_gb() -> Optional[float]:
    """The PC's memory in GB, or None when it cannot be read (then nothing changes)."""
    try:
        from . import hardware
        mem = hardware.memory()
    except Exception:  # noqa: BLE001
        return None
    return mem[0] if mem else None


def small_memory(ram_gb: Optional[float] = None) -> bool:
    ram = pc_ram_gb() if ram_gb is None else ram_gb
    return ram is not None and ram < BIG_SONGWRITER_RAM_GB


def songwriter_for(dit: Dit, ram_gb: Optional[float] = None) -> str:
    """The preferred songwriter when it is there, otherwise the best one that is. On a PC with less than
    BIG_SONGWRITER_RAM_GB of memory the 4B is the last choice: memory before quality."""
    order = [dit.lm] + [s for s in SONGWRITERS if s != dit.lm]
    if small_memory(ram_gb) and order[0] == SONGWRITERS[0]:
        order = order[1:] + order[:1]
    for name in order:
        if has_weights(name):
            return name
    return dit.lm


def folder_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def status() -> list:
    """Every catalog item with what is on disk. Sizes on disk follow junctions (a starter pack can live in the
    ACE-Step folder and is linked into the studio's checkpoints)."""
    out = []
    small = small_memory()
    for i in CATALOG:
        present = [f for f in i.folders if has_weights(f)]
        what = i.what
        if small and i.folders == (SONGWRITERS[0],):  # say why the 4B is not used on this PC
            what += (f" This PC has less than {BIG_SONGWRITER_RAM_GB} GB of memory, so the studio uses the 1.7B "
                     "instead: the 4B would make Windows move memory to the disk.")
        out.append({"key": i.key, "group": i.group, "label": i.label, "what": what, "repo": i.repo,
                    "license": i.license, "vram": i.vram, "size_gb": i.size_gb,
                    "installed": installed(i.key), "partial": bool(present) and not installed(i.key),
                    "broken_off": os.path.exists(downloading_marker(i.key)),
                    "disk_gb": round(sum(folder_size(os.path.join(CHECKPOINTS, f)) for f in present) / 1e9, 2)})
    return out
