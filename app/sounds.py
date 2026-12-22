"""M12: find sounds (LoRA / LoKr) for ACE-Step 1.5 on HuggingFace and download them into the Own sounds folder.

16 Dec: "zou eig zelfde moeten werken als de modellen zelf, mss zelf met een zoekfunctie, aangezien dat er +100
waren, we kunnen ze niet allemaal listen … en veranderd ook continue".
- Search: HuggingFace lists the repos that mention ACE-Step (three spellings, about 700, metadata only); the studio keeps
  the adapters (LoRA, LoKr) made for 1.5 (not for ACE-Step v1: those do not fit) and matches your words. The list is
  kept 30 minutes.
- Before a download (plan): what in the repo is the sound (a PEFT folder with adapter_config.json, or a LoKr file), its
  size, the model it was trained on, its trigger word, its license, and whether the maker writes about copyright.
- Download: in its own process (app/sound_worker.py) into <loras_dir>/.downloads first. Only a complete sound gets its
  own folder, with a studio.json (key, label, model, fits, trigger, source, license). Stop keeps what came in; the next
  download of the same sound continues from there.
Only on a click, only public repos, no account. Decision 16 Dec: sounds with a clear license; the others show only when
asked ("Also without a license").
"""
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import defaultdict
from typing import Callable, Optional

from . import loras, models

TERMS = ("acestep", "ace-step", "ace_step")
POOL_SECONDS = 1800
MAX_RESULTS = 100
SMALL_MAX = 2_000_000          # files read before a download (adapter_config.json, README.md, metadata): small only
REPO_RE = re.compile(r"^[A-Za-z0-9][\w.-]{0,95}/[\w.-]{1,95}\Z")  # \Z: "$" also lets a final line break through
FREE_FLOOR = 2e9
DOWNLOADS = ".downloads"       # inside the Own sounds folder; loras.find skips folders that start with a dot
# Words of a repo name that say nothing about the sound itself ("acestep-1.5-xl-sft-lora-90s-trance" -> "90s trance")
NAME_NOISE = {"ace", "step", "acestep", "ace-step", "acestep1", "acestep15", "lora", "lokr", "lycoris", "peft", "xl", "sft",
              "turbo", "base", "2b", "4b", "5b", "model", "adapter", "music", "v15"}


def _now() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------- HuggingFace (replaced by the tests)
def _list_models(term: str) -> list:
    from huggingface_hub import HfApi
    out = []
    for m in HfApi().list_models(search=term, limit=2000,
                                 expand=["author", "downloads", "likes", "tags", "lastModified", "library_name",
                                         "cardData", "siblings"]):
        card = m.card_data.to_dict() if m.card_data is not None else {}
        out.append({"id": m.id, "author": m.author or m.id.split("/")[0], "downloads": m.downloads or 0,
                    "likes": m.likes or 0, "tags": list(m.tags or []), "library": m.library_name or "",
                    "updated": m.last_modified.isoformat()[:10] if m.last_modified else "",
                    "license": card.get("license"), "base": card.get("base_model"),
                    # the file names (17 Dec: "A"): only what the studio can load is shown
                    "files": [s.rfilename for s in m.siblings or []]})
    return out


def _model_info(repo: str) -> dict:
    from huggingface_hub import HfApi
    info = HfApi().model_info(repo, files_metadata=True)
    card = info.card_data.to_dict() if info.card_data is not None else {}
    return {"sha": info.sha, "files": [(s.rfilename, s.size or 0) for s in info.siblings or []],
            "tags": list(info.tags or []), "license": card.get("license"), "base": card.get("base_model"),
            "private": bool(info.private), "gated": bool(info.gated)}


def _fetch(repo: str, path: str, revision: Optional[str], folder: str) -> str:
    """One file of a repo into folder (its path inside the repo kept). Returns where it is."""
    import huggingface_hub.file_download as hf_fd
    from huggingface_hub import hf_hub_download
    hf_fd.are_symlinks_supported = lambda *a, **k: False  # Windows without developer mode (download_worker.py)
    return hf_hub_download(repo, path, revision=revision, local_dir=folder)


def _header(repo: str, path: str, revision: Optional[str]) -> dict:
    """The names and shapes in a .safetensors file on HuggingFace, from its header only (a range request of a few kB):
    {"tensors": {name: shape}, "metadata": {...}}. The weights are not downloaded."""
    from huggingface_hub import HfApi
    m = HfApi().parse_safetensors_file_metadata(repo, path, revision=revision)
    return {"tensors": {k: list(t.shape) for k, t in m.tensors.items()}, "metadata": dict(m.metadata or {})}


# ---------------------------------------------------------------- what a repo is
def _text(entry: dict) -> str:
    base = entry.get("base")
    base = " ".join(base) if isinstance(base, list) else str(base or "")
    return " ".join([entry.get("id", ""), " ".join(entry.get("tags") or []), base]).lower()


def _bases(entry: dict) -> list:
    """The base models a repo names: its card's base_model, else its base_model: tags."""
    base = entry.get("base")
    out = [base] if isinstance(base, str) else [b for b in (base or []) if isinstance(b, str)]
    for t in entry.get("tags") or []:
        if t.startswith("base_model:"):
            out.append(t.split(":")[-1])
    return out


def license_of(entry: dict) -> Optional[str]:
    lic = entry.get("license")
    lic = lic[0] if isinstance(lic, list) and lic else lic
    if not lic:
        lic = next((t.split(":", 1)[1] for t in entry.get("tags") or [] if t.startswith("license:")), None)
    lic = str(lic or "").strip().lower()
    return None if lic in ("", "other", "unknown", "none") else lic


def license_note(lic: Optional[str]) -> str:
    if not lic:
        return "The maker gives no license: it is not clear what you may do with music made with it."
    if "-nc" in lic:
        return "Non-commercial license: not for music you sell."
    if "-nd" in lic:
        return "No-derivatives license: read the maker's page before you share music made with it."
    return ""


def model_of(entry: dict) -> Optional[str]:
    for b in _bases(entry):
        key = loras.trained_model(b)
        if key:
            return key
    return None


def family_of(entry: dict, model: Optional[str] = None) -> Optional[str]:
    d = models.DIT_BY_KEY.get(model or model_of(entry) or "")
    if d:
        return d.family
    text = _text(entry)
    if re.search(r"\bxl\b|-xl|xl-|acestep-[45]b", text):
        return "xl"
    if re.search(r"acestep-2b|\b2b\b", text):
        return "2b"
    return None


def is_sound(entry: dict) -> bool:
    """A LoRA / LoKr made for ACE-Step 1.5. Not one for ACE-Step v1 (3.5B): it does not fit any 1.5 model."""
    text = _text(entry)
    # "ACE-Step-v1-chinese-rap-LoRA" is v1; "ace-step-v1-5-turbo-lora" is 1.5 (17 Dec: two v1 LoRAs got through)
    if "3.5b" in text or "v1-3" in text or re.search(r"ace[-_]?step[-_ ]?v1(?![-_. ]?5)", text):
        return False
    tags = {t.lower() for t in entry.get("tags") or []}
    adapter = (entry.get("library") == "peft" or bool(tags & {"lora", "peft", "lycoris", "lokr"})
               or any(t.startswith("base_model:adapter:") for t in tags)
               or bool(re.search(r"lora|lokr", entry.get("id", "").lower())))
    return adapter and bool(re.search(r"ace[-_]?step", text))


def label_of(repo: str) -> str:
    """A short name from the repo name: "LouisAmas/acestep-1.5-xl-sft-lora-90s-trance" -> "90s trance"."""
    name = repo.split("/")[-1]
    words = [w for w in re.split(r"[-_\s.]+", name.lower()) if w]
    keep = [w for w in words if w not in NAME_NOISE and not re.fullmatch(r"v?\d+", w)]
    label = " ".join(keep) or name
    return (label[:1].upper() + label[1:])[:40]


# ---------------------------------------------------------------- search
_pool_lock = threading.Lock()
_pool = {"at": 0.0, "items": []}


def pool(force: bool = False) -> list:
    """Every repo that mentions ACE-Step, once (three spellings), at most 30 minutes old."""
    with _pool_lock:
        if force or not _pool["items"] or time.time() - _pool["at"] > POOL_SECONDS:
            seen = {}
            for term in TERMS:
                for e in _list_models(term):
                    seen.setdefault(e["id"], e)
            _pool.update(at=time.time(), items=list(seen.values()))
        return list(_pool["items"])


def search(q: str = "", with_unlicensed: bool = False, force: bool = False, have: Optional[dict] = None) -> dict:
    """have: repo -> folder of the sounds already downloaded."""
    have = have or {}
    words = [w for w in re.split(r"\s+", (q or "").lower()) if w]
    adapters = [e for e in pool(force) if is_sound(e)]
    # 17 Dec (feedback: "A"): only what the studio can load, judged on the file names that came with the list
    units = {e["id"]: choose([(f, 0) for f in e.get("files") or []]) for e in adapters}
    sounds = [e for e in adapters if units[e["id"]]]
    found = [e for e in adapters if all(w in _text(e) + " " + e.get("author", "").lower() for w in words)]
    hits = [e for e in found if units[e["id"]]]
    licensed = [e for e in hits if license_of(e)]
    shown = hits if with_unlicensed else licensed
    shown.sort(key=lambda e: (-(e.get("downloads") or 0), e["id"].lower()))
    out = []
    for e in shown[:MAX_RESULTS]:
        model = model_of(e)
        lic = license_of(e)
        out.append({"repo": e["id"], "label": label_of(e["id"]), "author": e.get("author", ""),
                    "downloads": e.get("downloads") or 0, "likes": e.get("likes") or 0, "updated": e.get("updated", ""),
                    "license": lic, "license_note": license_note(lic), "model": model,
                    "model_label": models.DIT_BY_KEY[model].label if model else "",
                    "model_installed": bool(model) and models.dit_available(model),
                    "family": family_of(e, model), "downloaded": have.get(e["id"], ""),
                    "format": units[e["id"]]["kind"]})
    return {"results": out, "matches": len(hits), "without_license": len(hits) - len(licensed),
            "sounds": len(sounds), "not_loadable": len(found) - len(hits), "checked": len(_pool["items"])}


def downloaded(loras_dir: str) -> dict:
    """repo -> folder name, for the sounds that came from HuggingFace (their studio.json says where from)."""
    out = {}
    try:
        names = os.listdir(loras_dir)
    except OSError:
        return out
    for name in names:
        try:
            with open(os.path.join(loras_dir, name, "studio.json"), encoding="utf-8") as f:
                info = json.load(f)
        except (OSError, ValueError):
            continue
        repo = info.get("repo") or str(info.get("source") or "").replace("https://huggingface.co/", "")
        if repo:
            out[repo] = name
    return out


# ---------------------------------------------------------------- what to download
def _natural(text: str) -> list:
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", text.lower())]


# Not a sound: a whole model, a decoder, an ACE-Step v1 LoRA in diffusers' naming, pictures and samples
NOT_LORA_FILES = {"model.safetensors", "diffusion_pytorch_model.safetensors", "pytorch_lora_weights.safetensors"}
NOT_LORA_DIRS = {"vae", "dit", "transformer", "text_encoder", "unet", "samples", "images", "assets", "examples"}
SINGLE_MAX = 2e9


def choose(files: list) -> Optional[dict]:
    """The sound in a repo's file list [(path, bytes)] (bytes 0 = not known). In this order:
    - "peft": a folder with adapter_config.json + a .safetensors (that becomes adapter_model.safetensors, the name
      ACE-Step expects);
    - "lokr": a LoKr file (becomes lokr_weights.safetensors);
    - "single" (17 Dec: "B"): one LoRA file without ACE-Step's settings file: PEFT weights whose
      adapter_config.json was not uploaded, or a LoRA in ComfyUI's naming. It is converted while it downloads (convert).
    Several (training epochs, versions): the one at the top of the repo, else one called "final", else the last in
    order; a single file in a folder called lora first."""
    by_dir = defaultdict(list)
    for path, size in files:
        by_dir[os.path.dirname(path).replace("\\", "/")].append((os.path.basename(path), path, size))
    found = []
    for folder, items in by_dir.items():
        names = {n for n, _p, _s in items}
        weights = sorted((x for x in items if x[0].lower().endswith(".safetensors")), key=lambda x: _natural(x[0]))
        if "adapter_config.json" in names and weights:
            w = next((x for x in weights if x[0] == "adapter_model.safetensors"), weights[-1])
            found.append(("peft", folder, w, items))
        elif not names & {"adapter_config.json"}:
            lokr = [x for x in weights if "lokr" in x[0].lower()]
            if lokr:
                found.append(("lokr", folder, lokr[-1], items))
    if not found:
        singles = [(folder, x, items) for folder, items in by_dir.items()
                   if not set(folder.lower().split("/")) & NOT_LORA_DIRS
                   for x in items if x[0].lower().endswith(".safetensors") and x[0] not in NOT_LORA_FILES
                   and (not x[2] or x[2] <= SINGLE_MAX)]
        if not singles:
            return None
        singles.sort(key=lambda s: ("lora" in s[1][1].lower(), _natural(s[1][1])))
        folder, w, items = singles[-1]
        found = [("single", folder, w, items)] + [("single", f, x, i) for f, x, i in singles[:-1]]
        top = found[:1]
    else:
        top = [f for f in found if f[1] == ""] or [f for f in found if "final" in f[1].lower()] or \
            sorted(found, key=lambda f: _natural(f[1]))[-1:]
    kind, folder, w, items = top[0]
    take = [{"path": w[1], "size": w[2], "name": "lokr_weights.safetensors" if kind == "lokr" else
             "adapter_model.safetensors"}]
    names = {n: (p, s) for n, p, s in items}
    if kind == "peft":
        p, s = names["adapter_config.json"]
        take.append({"path": p, "size": s, "name": "adapter_config.json"})
    readme = names.get("README.md") or next(((p, s) for n, p, s in by_dir.get("", []) if n == "README.md"), None)
    if readme:
        take.append({"path": readme[0], "size": readme[1], "name": "README.md"})
    for n, p, s in items:  # ryanontheinside's trigger word lives in <name>.metadata.json
        if n.endswith("metadata.json") and s <= SMALL_MAX:
            take.append({"path": p, "size": s, "name": n})
    return {"kind": kind, "folder": folder, "file": w[1], "files": take, "versions": len(found)}


# ---------------------------------------------------------------- B: a LoRA without ACE-Step's settings file
# ACE-Step puts a sound on the music model's decoder with PEFT, so a sound's weights are called
# "base_model.model.<module in the decoder>.lora_A.weight" / ".lora_B.weight" (measured 17 Dec in three test sounds).
# Seen on HuggingFace (headers only): the same names without adapter_config.json (tarn59 super eurobeats, with the
# prefix 4x; worstplayer drumnbass; Naija rhythms), and ComfyUI's naming "diffusion_model.decoder.<module>.lora_down /
# lora_up / alpha" (mdmachine Regrind). Parts for the detokenizer or the encoder are not on the decoder: left out.
PEFT_PREFIX = "base_model.model."
NOT_DECODER = ("detokenizer.", "encoder.", "tokenizer.", "null_condition_emb")
PARTS = ((".lora_A.weight", "A"), (".lora_B.weight", "B"), (".lora_down.weight", "A"), (".lora_up.weight", "B"),
         (".alpha", "alpha"))
V1_NAMES = ("transformer_blocks.", "lyric_encoder.", "speaker_embedder")


def map_key(name: str) -> Optional[tuple]:
    """(module in the decoder, "A" | "B" | "alpha") for a tensor of a LoRA, None = not for the decoder."""
    n = name
    comfy = n.startswith("diffusion_model.")
    if comfy:
        n = n[len("diffusion_model."):]
    while n.startswith(PEFT_PREFIX):
        n = n[len(PEFT_PREFIX):]
    if n.startswith(NOT_DECODER):
        return None
    if n.startswith("decoder."):
        n = n[len("decoder."):]
    elif comfy:
        return None
    for suffix, part in PARTS:
        if n.endswith(suffix) and len(n) > len(suffix):
            return n[:-len(suffix)], part
    return None


def analyze(tensors: dict) -> dict:
    """What a LoRA file holds, from its names and shapes (the header is enough). family from the number of decoder
    layers: 24 = the 2B models, 32 = XL (measured 17 Dec in both models' own files)."""
    mods, dropped, parts = defaultdict(dict), 0, set()
    for name, shape in tensors.items():
        m = map_key(name)
        if m is None:
            dropped += 1
            # which part of the model it is for: "encoder.lyric_encoder" -> "lyric_encoder", "detokenizer"
            path = [p for p in name.removeprefix("diffusion_model.").split(".") if p not in ("encoder", "base_model",
                                                                                             "model")]
            parts.add(path[0] if path else name)
            continue
        mods[m[0]][m[1]] = shape
    complete = {k: v for k, v in mods.items() if "A" in v and "B" in v}
    layers = {int(x.group(1)) for k in complete for x in [re.match(r"layers\.(\d+)\.", k)] if x}
    count = max(layers) + 1 if layers else 0
    family = "xl" if count > 24 else "2b" if count else None
    comfy = any(".lora_down." in k or k.startswith("diffusion_model.") for k in tensors)
    return {"modules": len(complete), "dropped": dropped + sum(len(v) for k, v in mods.items() if k not in complete),
            "dropped_parts": sorted(parts)[:8], "total": len(tensors),
            "layers": count, "family": family, "format": "comfy" if comfy else "peft",
            "v1": any(k.startswith(V1_NAMES) or ("." + V1_NAMES[0]) in k for k in tensors)}


def convert(src: str, dst_dir: str, base: str = "") -> dict:
    """The LoRA file src as a PEFT folder ACE-Step loads: dst_dir/adapter_model.safetensors + adapter_config.json.
    Strength: ComfyUI's alpha per module when the file has it (no alpha there = scale 1, ComfyUI's rule); without any
    (PEFT weights whose settings file is missing) ACE-Step's own training default, alpha = 2 x rank (its trainer, and
    all three test sounds: r 64 / alpha 128, r 128 / alpha 256)."""
    from collections import Counter
    from safetensors.torch import load_file, save_file
    mods, dropped = defaultdict(dict), 0
    for name, t in load_file(src).items():
        m = map_key(name)
        if m is None:
            dropped += 1
            continue
        mods[m[0]][m[1]] = t
    out, ranks, alphas = {}, {}, {}
    for mod, parts in sorted(mods.items()):
        if "A" not in parts or "B" not in parts:
            continue
        a, b = parts["A"], parts["B"]
        if a.dim() != 2 or b.dim() != 2 or a.shape[0] != b.shape[1]:
            raise ValueError(f"{mod}: lora_A {list(a.shape)} and lora_B {list(b.shape)} do not fit together.")
        out[f"{PEFT_PREFIX}{mod}.lora_A.weight"] = a.contiguous()
        out[f"{PEFT_PREFIX}{mod}.lora_B.weight"] = b.contiguous()
        ranks[mod] = int(a.shape[0])
        if "alpha" in parts:
            alphas[mod] = float(parts["alpha"].float().item())
    if not out:
        raise ValueError("There is nothing in that file for ACE-Step's music model.")
    guessed = not alphas
    alpha_of = {m: (alphas.get(m, ranks[m]) if alphas else 2 * ranks[m]) for m in ranks}
    alpha_of = {m: int(a) if float(a).is_integer() else a for m, a in alpha_of.items()}
    r = Counter(ranks.values()).most_common(1)[0][0]
    alpha = Counter(alpha_of.values()).most_common(1)[0][0]
    config = {"peft_type": "LORA", "base_model_name_or_path": base, "r": r, "lora_alpha": alpha,
              "target_modules": sorted(ranks), "rank_pattern": {re.escape(m): k for m, k in ranks.items() if k != r},
              "alpha_pattern": {re.escape(m): a for m, a in alpha_of.items() if a != alpha}, "lora_dropout": 0.0,
              "bias": "none", "fan_in_fan_out": False, "init_lora_weights": True, "inference_mode": True,
              "use_rslora": False, "use_dora": False, "modules_to_save": None, "task_type": None}
    os.makedirs(dst_dir, exist_ok=True)
    save_file(out, os.path.join(dst_dir, "adapter_model.safetensors"), metadata={"format": "pt"})
    with open(os.path.join(dst_dir, "adapter_config.json"), "w", encoding="utf-8") as f:
        json.dump(config, f, indent=1)
    return {"modules": len(ranks), "dropped": dropped, "r": r, "alpha": alpha, "alpha_guessed": guessed}


def _free_folder(loras_dir: str, base: str) -> str:
    name = loras._slug(base)
    n = 2
    while os.path.exists(os.path.join(loras_dir, name)):
        name = f"{loras._slug(base)}-{n}"
        n += 1
    return name


def make_plan(repo: str, loras_dir: str) -> dict:
    """Everything the page shows before a download, and what the download takes. Reads the repo's file list and its
    small files (adapter_config.json, README.md, metadata): no sound is downloaded here."""
    if not REPO_RE.match(repo or ""):
        raise ValueError("That is not a HuggingFace repo name (maker/name).")
    info = _model_info(repo)
    if info.get("private") or info.get("gated"):
        raise ValueError("That repo asks for an account or permission: the studio only downloads public sounds.")
    unit = choose(info["files"])
    if unit is None:
        raise ValueError("There is no sound in that repo the studio can load (no LoRA or LoKr file for ACE-Step 1.5).")
    conv = None
    if unit["kind"] == "single":  # B: look inside first, from the file's header only
        head = _header(repo, unit["file"], info["sha"])
        conv = analyze(head["tensors"])
        if conv["v1"]:
            raise ValueError("That LoRA is for ACE-Step v1, an older model: it does not fit ACE-Step 1.5.")
        if not conv["modules"]:
            raise ValueError("That file is not a LoRA the studio can convert for ACE-Step 1.5.")
        conv["strength"] = str(head["metadata"].get("recommended_strength") or "")[:40]
    small = [f for f in unit["files"][1:] if f["size"] <= SMALL_MAX]  # [0] = the weights
    tmp = tempfile.mkdtemp(prefix="ace_sound_plan_")
    try:
        for f in small:  # fetched with their path in the repo, then side by side as the sound's folder will have them
            got = _fetch(repo, f["path"], info["sha"], os.path.join(tmp, "_repo"))
            shutil.copyfile(got, os.path.join(tmp, f["name"]))
        base = loras._adapter_base(tmp)
        trigger = loras._trigger(tmp, {})
        try:
            with open(os.path.join(tmp, "README.md"), encoding="utf-8", errors="replace") as fh:
                readme = fh.read()
        except OSError:
            readme = ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    entry = {"id": repo, "tags": info["tags"], "base": info.get("base"), "license": info.get("license")}
    model = loras.trained_model(base) or model_of(entry)
    family = family_of(entry, model)
    if conv and conv["family"]:  # the file itself says it: 24 or 32 decoder layers
        family = conv["family"]
        if model and models.DIT_BY_KEY[model].family != family:
            model = None
    lic = license_of(entry)
    warnings = [w for w in (license_note(lic),) if w]
    if re.search(r"copyright", readme, re.I):
        warnings.append("The maker's page mentions copyright: read it before you share music made with this sound.")
    if not model and not family:
        warnings.append("It does not say which ACE-Step model it was made for: try it on Standard first.")
    if conv:
        warnings.append("Made for ComfyUI: the studio converts it while it downloads." if conv["format"] == "comfy" else
                        "It came without ACE-Step's settings file: the studio makes one while it downloads, with "
                        "ACE-Step's usual strength. Too strong or too weak? Change Strength.")
        if conv["dropped"]:  # Regrind, 17 Dec: 144 of 432, for the lyric and timbre encoders, detokenizer, tokenizer
            what = ", ".join(p.replace("_", " ") for p in conv["dropped_parts"]) or "other parts"
            warnings.append(f"{conv['dropped']} of its {conv['total']} parts are for other parts of the music model "
                            f"({what}). ACE-Step puts sounds on the decoder only, so those are left out: it can work "
                            "a little differently than in ComfyUI.")
        if conv["strength"]:
            warnings.append(f"The maker recommends strength {conv['strength']}.")
    have = downloaded(loras_dir).get(repo, "")
    return {"repo": repo, "revision": info["sha"], "label": label_of(repo), "kind": unit["kind"],
            "files": unit["files"], "size": sum(f["size"] for f in unit["files"]),
            "chosen": unit["file"] if unit["kind"] == "single" else unit["folder"], "convert": conv,
            "versions": unit["versions"], "model": model,
            "model_label": models.DIT_BY_KEY[model].label if model else "",
            "model_installed": bool(model) and models.dit_available(model), "family": family, "trigger": trigger,
            "license": lic, "warnings": warnings, "downloaded": have,
            "folder": have or _free_folder(loras_dir, label_of(repo))}


def studio_json(plan: dict) -> dict:
    """What the sound's own folder says about it (app/loras.py reads it)."""
    out = {"key": loras._slug(plan["folder"]), "label": plan["label"], "source": f"https://huggingface.co/{plan['repo']}",
           "repo": plan["repo"], "revision": plan.get("revision"), "license": plan.get("license") or "none given",
           "downloaded": _now()}
    if plan.get("model"):
        out["model"] = plan["model"]
    if plan.get("family"):
        out["fits"] = [plan["family"]]
    if plan.get("trigger"):
        out["trigger"] = plan["trigger"]
    if plan.get("convert"):
        out["converted"] = {"from": plan["chosen"], "format": plan["convert"]["format"]}
    return out


def install(plan: dict, loras_dir: str, fetch: Callable = None) -> str:
    """The download itself (app/sound_worker.py runs it in its own process). Every file into .downloads/<folder>
    (half files stay there for a next try), then the sound's folder is put together next to it and only then moved to
    its real name, so the studio never sees half a sound. Returns the sound's folder."""
    fetch = fetch or _fetch
    work = os.path.join(loras_dir, DOWNLOADS, plan["folder"])
    ready = work + ".ready"
    target = os.path.join(loras_dir, plan["folder"])
    if os.path.exists(target):
        raise ValueError(f"{target} is there already: nothing was overwritten.")
    os.makedirs(work, exist_ok=True)
    got = [(fetch(plan["repo"], f["path"], plan.get("revision"), work), f["name"]) for f in plan["files"]]
    shutil.rmtree(ready, ignore_errors=True)
    os.makedirs(ready)
    for i, (path, name) in enumerate(got):
        if i == 0 and plan.get("convert"):  # B: the LoRA file becomes adapter_model.safetensors + adapter_config.json
            d = models.DIT_BY_KEY.get(plan.get("model") or "")
            convert(path, ready, base=f"ACE-Step/{d.folder}" if d else "")
        else:
            os.replace(path, os.path.join(ready, name))
    with open(os.path.join(ready, "studio.json"), "w", encoding="utf-8") as f:
        json.dump(studio_json(plan), f, ensure_ascii=False, indent=1)
    os.replace(ready, target)
    shutil.rmtree(work, ignore_errors=True)
    return target


# ---------------------------------------------------------------- downloads, one at a time
class SoundDownload:
    def __init__(self, plan: dict, loras_dir: str):
        self.plan = plan
        self.repo = plan["repo"]
        self.work = os.path.join(loras_dir, DOWNLOADS, plan["folder"])
        self.target = os.path.join(loras_dir, plan["folder"])
        self.total = plan["size"]
        self.state, self.error = "running", ""   # running, done, error, stopped
        self.proc = None
        self.stopping = False
        self.started = time.time()

    def bytes_done(self) -> int:
        if self.state == "done":
            return self.total
        done = 0
        for root, _dirs, names in os.walk(self.work):
            for n in names:
                try:
                    done += os.path.getsize(os.path.join(root, n))
                except OSError:
                    pass
        return min(done, self.total)

    def public(self) -> dict:
        done = self.bytes_done()
        took = max(time.time() - self.started, 0.1)
        return {"state": self.state, "error": self.error, "stopping": self.stopping, "folder": self.plan["folder"],
                "done_mb": round(done / 1e6, 1), "total_mb": round(self.total / 1e6, 1),
                "progress": round(done / self.total, 3) if self.total else 0,
                "mb_s": round(done / 1e6 / took, 1) if self.state == "running" else 0}


class SoundDownloads:
    def __init__(self, loras_dir: str):
        self.loras_dir = loras_dir
        self.jobs: dict = {}
        self._lock = threading.Lock()

    def view(self) -> dict:
        return {k: d.public() for k, d in self.jobs.items()}

    def running(self) -> Optional[str]:
        return next((k for k, d in self.jobs.items() if d.state == "running"), None)

    def start(self, repo: str, plan: Optional[dict] = None) -> dict:
        """plan: made here when not given (the tests give their own)."""
        with self._lock:
            busy = self.running()
            if busy:
                raise ValueError(f"{label_of(busy)} is still downloading. One sound at a time.")
            plan = plan or make_plan(repo, self.loras_dir)
            if plan["downloaded"]:
                raise ValueError(f"{plan['label']} is downloaded already (folder {plan['downloaded']}).")
            free = shutil.disk_usage(self.loras_dir).free
            if plan["size"] * 1.05 + FREE_FLOOR > free:
                raise ValueError(f"Not enough space: {plan['label']} needs {plan['size'] / 1e6:.0f} MB and there is "
                                 f"{free / 1e9:.1f} GB free on that drive.")
            d = SoundDownload(plan, self.loras_dir)
            os.makedirs(d.work, exist_ok=True)
            plan_file = d.work + ".plan.json"
            with open(plan_file, "w", encoding="utf-8") as f:
                json.dump(plan, f, ensure_ascii=False)
            d.proc = self._spawn(plan_file)
            self.jobs[repo] = d
        threading.Thread(target=self._wait, args=(d, plan_file), name="sound-download", daemon=True).start()
        return d.public()

    def _spawn(self, plan_file: str):
        return subprocess.Popen([sys.executable, "-m", "app.sound_worker", plan_file, self.loras_dir],
                                cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", env=dict(os.environ, PYTHONUTF8="1",
                                                           HF_HUB_DISABLE_PROGRESS_BARS="1"))

    def _wait(self, d: SoundDownload, plan_file: str) -> None:
        out = d.proc.stdout.read() if d.proc.stdout else ""
        d.proc.wait()
        if d.stopping:
            d.state = "stopped"  # what came in stays in .downloads: a next download continues
        elif d.proc.returncode == 0 and "[download] done" in out and os.path.isdir(d.target):
            d.state = "done"
            try:
                os.remove(plan_file)
            except OSError:
                pass
        else:
            d.state = "error"
            last = [line for line in out.splitlines() if line.strip()][-3:]
            d.error = " ".join(last)[-400:] or f"the download stopped (exit code {d.proc.returncode})"
            print(f"[music-lab] sound download {d.repo} failed:\n{out[-2000:]}", flush=True)

    def stop(self, repo: str) -> dict:
        d = self.jobs.get(repo)
        if d is None:
            raise KeyError(repo)
        if d.state == "running" and d.proc is not None:
            d.stopping = True
            d.proc.kill()
        return d.public()
