"""Own sounds: LoRA and LoKr adapters (bouwplan M3). There are none in the code: they come from the loras folder and
from the "loras" list in your own settings.json.

Found in two places:
- every folder in <loras_dir> that holds a .safetensors file (label = folder name);
- the "loras" list in settings.json, for folders elsewhere on the PC: {"path", "label", "key"?, "fits"?}.
"fits" = the model families it was trained for: "2b" (Standard, Standard best, Base) or "xl". A LoRA for the 2B models
does not load on XL (other layer sizes). Default "2b": every ACE-Step LoRA so far was trained on a 2B model.
A folder can say it itself in studio.json: {"label": "...", "fits": ["xl"], "model": "xl"}. A PEFT LoRA names its base
model in adapter_config.json already; from that the studio knows the model it was trained on (6b) and its family.
"""
import json
import os
import re
from typing import Optional

from . import models
from .settings import SETTINGS

FAMILIES = ("2b", "xl")
MAIN_REPO_NAMES = ("ace-step1.5", "acestep1.5", "ace-step-1.5")  # ACE-Step's main repo = the 2B turbo model


def trained_model(base: str) -> Optional[str]:
    """The music model a sound was trained on, as a model key of the studio (6b, 16 Dec: "als je een LoRA kiest
    als sound, die automatisch naar beste model ervoor zou moeten gaan"; techno, trained on XL turbo, sounded bad on
    XL best and good on XL). From the base model a PEFT LoRA names in its adapter_config.json:
    "ACE-Step/acestep-v15-xl-sft" -> xl_best, "/root/checkpoints/acestep-v15-xl-turbo" -> xl. None = unknown."""
    name = re.split(r"[\\/]", str(base or "").strip().rstrip("/\\"))[-1].lower()
    if not name:
        return None
    for d in models.DITS:
        if name == d.folder:
            return d.key
    return "standard" if name in MAIN_REPO_NAMES else None


def _trigger(path: str, info: dict) -> Optional[str]:
    """The word a LoRA needs in the style to switch on (16 Dec: "automatisch ingevuld … niet te wissen").
    studio.json "trigger", else the maker's metadata (inference.primary_trigger_word, ryanontheinside's sidecar), else
    "Trigger word: `…`" in its README (LouisAmas)."""
    if info.get("trigger"):
        return str(info["trigger"]).strip() or None
    try:
        for name in sorted(os.listdir(path)):
            if name.endswith("metadata.json"):
                with open(os.path.join(path, name), encoding="utf-8") as f:
                    word = ((json.load(f) or {}).get("inference") or {}).get("primary_trigger_word")
                if word:
                    return str(word).strip()
        with open(os.path.join(path, "README.md"), encoding="utf-8") as f:
            m = re.search(r"trigger word[^`\n]{0,20}`([^`\n]{2,40})`", f.read(), re.I)
        return m.group(1).strip() if m else None
    except (OSError, ValueError, AttributeError):
        return None


def without_trigger(style: str, trigger: Optional[str]) -> str:
    """The style without the trigger word (as its own part between commas, or as the first word). Unchanged when it
    is not in there."""
    style = style or ""
    if not trigger:
        return style
    t = re.escape(trigger)
    out = re.sub(rf"(?:^|,)\s*{t}\s*(?=,|$)", "", style, flags=re.I)
    out = re.sub(rf"^\s*{t}\s+", "", out, flags=re.I)
    return re.sub(r"^\s*,\s*", "", out).strip() if out != style else style


def with_trigger(style: str, trigger: Optional[str]) -> str:
    """What the music model reads: "<trigger>, <style>", the makers' own caption form, never twice."""
    if not trigger:
        return style or ""
    rest = without_trigger(style, trigger).strip()
    return f"{trigger}, {rest}" if rest else trigger


def _adapter_base(path: str) -> str:
    try:
        with open(os.path.join(path, "adapter_config.json"), encoding="utf-8") as f:
            return str(json.load(f).get("base_model_name_or_path") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "sound"


def _is_adapter(path: str) -> bool:
    try:
        return os.path.isdir(path) and any(f.endswith(".safetensors") for f in os.listdir(path))
    except OSError:
        return False


def _fits(value) -> list:
    fits = [f for f in (value or []) if f in FAMILIES]
    return fits or ["2b"]


def find(settings: dict = SETTINGS) -> list:
    out, seen = [], set()

    def add(path, label, key=None, fits=None):
        path = os.path.normpath(path)
        if path.lower() in seen or not _is_adapter(path):
            return
        seen.add(path.lower())
        info = {}
        try:
            with open(os.path.join(path, "studio.json"), encoding="utf-8") as f:
                info = json.load(f)
        except (OSError, ValueError):
            pass
        label = info.get("label") or label
        # studio.json may fix the key, so its label can change without breaking the songs (and recipes) that name it
        key = key or (_slug(str(info["key"])) if info.get("key") else "") or _slug(label)
        while any(x["key"] == key for x in out):
            key += "-2"
        # The model it was trained on: said in studio.json, or read from the LoRA's own adapter_config.json. It also
        # gives the family when nothing else says it (a LoRA for XL no longer needs a studio.json for that).
        model = info.get("model") if info.get("model") in {d.key for d in models.DITS} else None
        model = model or trained_model(_adapter_base(path))
        family = next((d.family for d in models.DITS if d.key == model), None)
        out.append({"key": key, "label": label, "path": path, "model": model, "trigger": _trigger(path, info),
                    "fits": _fits(fits or info.get("fits") or ([family] if family else None))})

    for entry in settings.get("loras") or []:
        if isinstance(entry, dict) and entry.get("path"):
            add(entry["path"], entry.get("label") or os.path.basename(entry["path"]), entry.get("key"),
                entry.get("fits"))
    base = settings.get("loras_dir") or ""
    if os.path.isdir(base):
        for name in sorted(os.listdir(base)):
            if not name.startswith("."):  # M12: .downloads holds sounds that are still coming in
                add(os.path.join(base, name), name)
    return out


def by_key(key: str, settings: dict = SETTINGS):
    return next((x for x in find(settings) if x["key"] == key), None)
