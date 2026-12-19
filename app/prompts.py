"""Prompt Studio, part 1 (M6a): genre templates, your own prompts, and the history of the styles you used.

Templates: the 76 of Astral Song Lab's Prompt Vault, in app/genre_templates.json (16 Dec: "Astral Song Lab word
niet verkocht, dus alles kan gwn gebruikt worden"). Own prompts and the history are two small json files in the
library folder, next to the playlists, so they move along with the songs.
"""
import datetime as _dt
import hashlib
import json
import os
import re
import threading
import time
from typing import Callable, Optional

from . import NAME as APP, fileutil

HERE = os.path.dirname(os.path.abspath(__file__))
HISTORY_MAX = 300
NAME_MAX = 60
CATEGORY_MAX = 40
STYLE_MAX = 4000      # the same limit as the forms
IMPORT_MAX = 2000


def templates() -> list:
    """Each with an id from its category, genre and name (not from its style), so a hidden template stays hidden when
    a later version of the studio improves its text."""
    with open(os.path.join(HERE, "genre_templates.json"), encoding="utf-8") as f:
        items = json.load(f)["templates"]
    for t in items:
        t["id"] = template_id(t)
    return items


def template_id(t: dict) -> str:
    key = f"{t.get('category', '')}|{t.get('genre', '')}|{t.get('name', '')}".lower()
    return "tpl:" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]


def parts() -> dict:
    """6b: Astral Song Lab's instruments (9 groups) and lyrics tags (4 groups), in app/prompt_parts.json."""
    with open(os.path.join(HERE, "prompt_parts.json"), encoding="utf-8") as f:
        data = json.load(f)
    return {"instruments": data["instruments"], "tags": data["tags"]}


def clean_style(style) -> str:
    return re.sub(r"\s+", " ", str(style or "")).strip()[:STYLE_MAX]


def style_key(style) -> str:
    """The same style, also with other spaces or capitals, is the same prompt."""
    return hashlib.sha1(clean_style(style).lower().encode("utf-8")).hexdigest()[:10]


def _short(text, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def _now() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


class Prompts:
    def __init__(self, root: str, seed: Optional[Callable[[], list]] = None):
        """seed: gives the library songs (their meta), to start the history from when there is no history file yet."""
        self.root = root
        self.seed = seed
        os.makedirs(root, exist_ok=True)
        self._lock = threading.Lock()
        self.saved_file = os.path.join(root, "_prompts.json")
        self.history_file = os.path.join(root, "_prompt_history.json")
        self.hidden_file = os.path.join(root, "_presets_hidden.json")

    @staticmethod
    def _read(path: str) -> Optional[list]:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            return []

    # ---------------------------------------------------------------- your own prompts
    def saved(self) -> list:
        return self._read(self.saved_file) or []

    def save(self, name: str, style: str, category: str = "") -> dict:
        """A style under a name. The same style again = that prompt gets the new name and category (no doubles)."""
        style = clean_style(style)
        if not style:
            raise ValueError("Write a style first.")
        name = _short(name, NAME_MAX) or _short(" ".join(style.split()[:5]).rstrip(","), NAME_MAX)
        category = _short(category, CATEGORY_MAX)
        with self._lock:
            items = self.saved()
            key = style_key(style)
            for p in items:
                if style_key(p.get("style")) == key:
                    p.update(name=name, category=category or p.get("category", ""))
                    fileutil.write_json(self.saved_file, items)
                    return p
            p = {"id": hashlib.sha1(f"{name}|{time.time()}".encode()).hexdigest()[:10], "name": name, "style": style,
                 "category": category, "favorite": False, "created": _now()}
            items.insert(0, p)
            fileutil.write_json(self.saved_file, items)
            return p

    def update(self, prompt_id: str, changes: dict) -> dict:
        with self._lock:
            items = self.saved()
            p = next((x for x in items if x.get("id") == prompt_id), None)
            if p is None:
                raise KeyError(prompt_id)
            if "name" in changes:
                p["name"] = _short(changes["name"], NAME_MAX) or p["name"]
            if "category" in changes:
                p["category"] = _short(changes["category"], CATEGORY_MAX)
            if "favorite" in changes:
                p["favorite"] = bool(changes["favorite"])
            if "style" in changes:
                style = clean_style(changes["style"])
                if not style:
                    raise ValueError("A prompt needs a style.")
                p["style"] = style
            fileutil.write_json(self.saved_file, items)
            return p

    def delete(self, prompt_id: str) -> None:
        with self._lock:
            items = self.saved()
            left = [x for x in items if x.get("id") != prompt_id]
            if len(left) == len(items):
                raise KeyError(prompt_id)
            fileutil.write_json(self.saved_file, left)

    def import_items(self, items: list) -> dict:
        """Prompts from a file: ours (export) or a plain list of {name, style, category}. A style that is there
        already is skipped, so importing the same file twice changes nothing."""
        added = skipped = 0
        with self._lock:
            have = self.saved()
            keys = {style_key(p.get("style")) for p in have}
            for it in (items or [])[:IMPORT_MAX]:
                if isinstance(it, str):
                    it = {"style": it}
                style = clean_style(it.get("style") if isinstance(it, dict) else "")
                if not style or style_key(style) in keys:
                    skipped += 1
                    continue
                keys.add(style_key(style))
                have.append({"id": hashlib.sha1(f"{style}|{time.time()}|{added}".encode()).hexdigest()[:10],
                             "name": _short(it.get("name"), NAME_MAX) or _short(" ".join(style.split()[:5]), NAME_MAX),
                             "style": style, "category": _short(it.get("category"), CATEGORY_MAX),
                             "favorite": bool(it.get("favorite")), "created": _now()})
                added += 1
            if added:
                fileutil.write_json(self.saved_file, have)
        return {"added": added, "skipped": skipped}

    def export(self) -> dict:
        return {"app": APP, "kind": "prompts", "version": 1, "exported": _now(), "prompts": self.saved()}

    # ---------------------------------------------------------------- built-in presets taken out of the list
    # 17 Dec: "die preset lijst zou mss ook custom moeten zijn, dat je elke stijl ook kan weglaten en eigen
    # preset stijlen daar krijgt". The ids of the built-in styles (genre templates, YuE2 presets) that are hidden from
    # the preset list above the style boxes; your own prompts are in that list too, and leave it by Delete.
    def hidden(self) -> list:
        return [x for x in (self._read(self.hidden_file) or []) if isinstance(x, str)]

    def set_hidden(self, item_id: str, hide: bool) -> list:
        with self._lock:
            items = [x for x in self.hidden() if x != item_id]
            if hide:
                items.append(item_id)
            fileutil.write_json(self.hidden_file, items)
            return items

    def show_all(self) -> list:
        with self._lock:
            fileutil.write_json(self.hidden_file, [])
            return []

    # ---------------------------------------------------------------- history: every style that went into a job
    def history(self) -> list:
        """Newest first."""
        items = self._read(self.history_file)
        if items is None:
            with self._lock:
                items = self._history_items()
        return items

    def _history_items(self) -> list:
        """(lock held) The history; the first time (no file yet) started from the songs already in the library, so it
        is not empty on day one, also when the first thing that happens is a new job."""
        items = self._read(self.history_file)
        if items is None:
            items = self._seed(self.seed()) if self.seed else []
            fileutil.write_json(self.history_file, items)
        return items

    def _seed(self, metas: list) -> list:
        out = {}
        for m in sorted(metas, key=lambda m: m.get("created", "")):
            style = clean_style(m.get("style"))
            if not style or m.get("mode") == "import":
                continue
            key = style_key(style)
            old = out.pop(key, None)
            out[key] = {"id": key, "style": style, "mode": m.get("mode", ""), "profile": m.get("profile", ""),
                        "last_used": m.get("created", ""), "count": (old or {}).get("count", 0) + 1}
        return list(reversed(out.values()))[:HISTORY_MAX]

    def remember(self, style: str, mode: str, profile: str) -> None:
        style = clean_style(style)
        if not style:
            return
        key = style_key(style)
        with self._lock:
            items = self._history_items()
            old = next((x for x in items if x.get("id") == key), None)
            items = [x for x in items if x.get("id") != key]
            items.insert(0, {"id": key, "style": style, "mode": mode, "profile": profile, "last_used": _now(),
                             "count": (old or {}).get("count", 0) + 1})
            fileutil.write_json(self.history_file, items[:HISTORY_MAX])

    def forget(self, history_id: str) -> None:
        with self._lock:
            items = self._history_items()
            left = [x for x in items if x.get("id") != history_id]
            if len(left) == len(items):
                raise KeyError(history_id)
            fileutil.write_json(self.history_file, left)
