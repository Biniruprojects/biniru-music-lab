"""M10 projects: one idea (a track, a series of tracks) with its songs, its settings and its notes.

library/_projects.json = {"active": "<id or empty>", "items": [{id, name, notes, created, settings}]}.
- A song is in a project through "project" in its own meta.json, so it moves along with the song folder.
- The active project is kept here, by the server: every new job and every new import goes into it (JobRunner.stamp).
- settings = what the page had on screen in that project (model, sound, tab and the three forms). 17 Dec (A):
  switching to a project puts its settings back by itself.
- Deleting a project never deletes a song: its songs are then in no project.
- Export: a zip with project.json (settings, notes, every song's recipe), NOTES.txt, MODELS-NEEDED.txt and the audio
  (none, MP3 or WAV). Import (17 Dec: B) makes a new project of such a zip, here or on another PC.
"""
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile
from typing import Optional

import soundfile as sf

from . import NAME as APP, fileutil
from .library import MAX_BYTES, MAX_TITLE, Library, _ffmpeg, clean_tags, safe_name

NAME_MAX = 60
NOTES_MAX = 20000
TEXT_MAX = 20000          # one form field (lyrics can be long)
FIELDS_MAX = 80           # fields per form
PROJECT_JSON_MAX = 20 << 20
SONGS_MAX = 1000  # B2: songs in one imported project
AUDIO_FORMATS = ("none", "mp3", "wav")
MODES = ("create", "remix", "cover")
# What a song's recipe is made of. Not exported: what the other PC measures again (peaks, duration, analysis), what is
# about this PC only (hw: the graphics card here; batch: a job id) and its place here (id, project).
SONG_KEYS = ("title", "style", "lyrics", "mode", "genre", "tags", "rating", "favorite", "instrumental", "language",
             "bpm", "keyscale", "seed", "version", "profile", "decoder", "lokr", "lokr_scale", "trigger", "use_lm",
             "rewrite_style", "duration_req", "remix", "cover", "edit", "lm", "variant_of", "source_name",
             "source_sha", "gen_seconds", "created")
SONG_MODES = ("create", "remix", "cover", "import", "edit")


def _now() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


def _short(text, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def _scalar(v):
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, str):
        return v[:TEXT_MAX]
    raise TypeError


def clean_settings(s) -> dict:
    """Only what the page puts in: a few names, the sound's strength and per form its fields as plain values."""
    if not isinstance(s, dict):
        return {}
    out = {k: s[k][:80] for k in ("tab", "model", "decoder", "lokr") if isinstance(s.get(k), str)}
    if isinstance(s.get("lokr_scale"), (int, float)) and not isinstance(s.get("lokr_scale"), bool):
        out["lokr_scale"] = max(0.0, min(1.0, float(s["lokr_scale"])))
    forms = s.get("forms")
    if isinstance(forms, dict):
        out["forms"] = {}
        for mode in MODES:
            f = forms.get(mode)
            if not isinstance(f, dict):
                continue
            clean = {}
            for k, v in list(f.items())[:FIELDS_MAX]:
                try:
                    clean[str(k)[:40]] = _scalar(v)
                except TypeError:
                    continue
            out["forms"][mode] = clean
    return out


def clean_song(meta) -> dict:
    """A song's recipe from a zip (maybe from someone else): known fields, plain values, nothing nested deeper."""
    out = {}
    for k in SONG_KEYS:
        if k not in (meta or {}):
            continue
        v = meta[k]
        if k == "tags":
            out[k] = clean_tags(v if isinstance(v, list) else [])
        elif isinstance(v, dict):
            sub = {}
            for kk, vv in list(v.items())[:40]:
                try:
                    sub[str(kk)[:40]] = _scalar(vv)
                except TypeError:
                    continue
            out[k] = sub
        else:
            try:
                out[k] = _scalar(v)
            except TypeError:
                continue
    if out.get("mode") not in SONG_MODES:
        out["mode"] = "import"
    out["title"] = _short(out.get("title"), MAX_TITLE) or "Imported"
    try:
        out["rating"] = max(0, min(5, int(out.get("rating") or 0)))
    except (TypeError, ValueError):
        out["rating"] = 0
    return out


class Projects:
    def __init__(self, root: str, library: Library):
        self.root = root
        self.library = library
        self.file = os.path.join(root, "_projects.json")
        self._lock = threading.RLock()

    # ---------------------------------------------------------------- the file
    def _read(self) -> dict:
        try:
            with open(self.file, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        items = [p for p in data.get("items", []) if isinstance(p, dict) and p.get("id")]
        active = data.get("active") if any(p["id"] == data.get("active") for p in items) else ""
        return {"active": active, "items": items}

    def _write(self, data: dict) -> None:
        fileutil.write_json(self.file, data)

    def view(self) -> dict:
        data = self._read()
        data["items"].sort(key=lambda p: p.get("name", "").lower())
        return data

    def get(self, project_id: str) -> dict:
        for p in self._read()["items"]:
            if p["id"] == project_id:
                return p
        raise KeyError(project_id)

    def exists(self, project_id: str) -> bool:
        return any(p["id"] == project_id for p in self._read()["items"])

    @staticmethod
    def _name(name) -> str:
        name = _short(name, NAME_MAX)
        if not name:
            raise ValueError("Give the project a name.")
        return name

    def _free_name(self, items: list, name: str) -> str:
        taken = {p.get("name", "").lower() for p in items}
        if name.lower() not in taken:
            return name
        n = 2
        while f"{name} ({n})".lower() in taken:
            n += 1
        return f"{name} ({n})"

    # ---------------------------------------------------------------- make, change, delete
    def create(self, name: str, notes: str = "", settings: Optional[dict] = None, unique: bool = False) -> dict:
        """unique=False: the same name twice is refused. True (an import): "Name (2)"."""
        name = self._name(name)
        with self._lock:
            data = self._read()
            if unique:
                name = self._free_name(data["items"], name)
            elif any(p.get("name", "").lower() == name.lower() for p in data["items"]):
                raise ValueError(f"There is a project called “{name}” already.")
            p = {"id": hashlib.sha1(f"{name}|{time.time()}".encode()).hexdigest()[:10], "name": name,
                 "notes": str(notes or "")[:NOTES_MAX], "created": _now(), "settings": clean_settings(settings)}
            data["items"].append(p)
            self._write(data)
            return p

    def update(self, project_id: str, changes: dict) -> dict:
        with self._lock:
            data = self._read()
            p = next((x for x in data["items"] if x["id"] == project_id), None)
            if p is None:
                raise KeyError(project_id)
            if "name" in changes:
                name = self._name(changes["name"])
                if any(x is not p and x.get("name", "").lower() == name.lower() for x in data["items"]):
                    raise ValueError(f"There is a project called “{name}” already.")
                p["name"] = name
            if "notes" in changes:
                p["notes"] = str(changes["notes"] or "")[:NOTES_MAX]
            if "settings" in changes:
                p["settings"] = clean_settings(changes["settings"])
            self._write(data)
            return p

    def delete(self, project_id: str) -> int:
        """The project goes; its songs stay in the library, in no project. Returns how many songs that were."""
        with self._lock:
            data = self._read()
            left = [p for p in data["items"] if p["id"] != project_id]
            if len(left) == len(data["items"]):
                raise KeyError(project_id)
            data["items"] = left
            if data["active"] == project_id:
                data["active"] = ""
            self._write(data)
        n = 0
        for m in self.library.list():
            if m.get("project") == project_id:
                self.library.update(m["id"], {"project": ""})
                n += 1
        return n

    # ---------------------------------------------------------------- the active project
    def active(self) -> str:
        return self._read()["active"]

    def set_active(self, project_id: str) -> str:
        with self._lock:
            data = self._read()
            if project_id and not any(p["id"] == project_id for p in data["items"]):
                raise KeyError(project_id)
            data["active"] = project_id or ""
            self._write(data)
            return data["active"]

    def stamp(self) -> dict:
        """For JobRunner.stamp and new imports: the active project, or nothing."""
        active = self.active()
        return {"project": active} if active else {}

    def move(self, entry_id: str, project_id: str) -> dict:
        """A song into a project ("" = into none)."""
        if project_id and not self.exists(project_id):
            raise ValueError("That project is not there any more.")
        return self.library.update(entry_id, {"project": project_id})

    # ---------------------------------------------------------------- export
    def export(self, project_id: str, audio: str, zip_path: str, labels: Optional[dict] = None) -> str:
        """The zip (see the top of this file). audio: none, mp3 or wav. labels: model key -> name, for
        MODELS-NEEDED.txt. Returns the project's name."""
        if audio not in AUDIO_FORMATS:
            raise ValueError("audio must be none, mp3 or wav")
        p = self.get(project_id)
        labels = labels or {}
        songs = sorted((m for m in self.library.list() if m.get("project") == project_id), key=lambda m: m["id"])
        rows, models_needed, sounds, decoders = [], {}, set(), set()
        # 17 Dec: versions with the same name ("02 Goa…", "03 Goa…") get v1, v2 behind them
        titles = [safe_name(m.get("title") or "song") for m in songs]
        twice = {t for t in titles if titles.count(t) > 1}
        s = p.get("settings") or {}
        if s.get("model"):
            models_needed[s["model"]] = labels.get(s["model"], s["model"])
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for n, m in enumerate(songs, 1):
                if m.get("profile"):
                    models_needed[m["profile"]] = labels.get(m["profile"], m["profile"])
                if m.get("lokr"):
                    sounds.add(m["lokr"])
                if m.get("decoder") and m["decoder"] != "official":
                    decoders.add(m["decoder"])
                name = None
                if audio != "none":
                    title = titles[n - 1]
                    if title in twice:
                        title = f"{title} v{m.get('version') or 1}"
                    name = f"audio/{n:02d} {title}.{audio}"
                    self._write_audio(z, m["id"], audio, name)
                rows.append({"file": name, "id": m["id"], "meta": {k: m[k] for k in SONG_KEYS if k in m}})
            needs = {"models": sorted(models_needed.values()), "sounds": sorted(sounds), "decoders": sorted(decoders)}
            z.writestr("project.json", json.dumps(
                {"app": APP, "kind": "project", "version": 1, "exported": _now(), "audio": audio,
                 "project": {"name": p["name"], "notes": p.get("notes", ""), "settings": s},
                 "needs": needs, "songs": rows}, ensure_ascii=False, indent=1))
            if p.get("notes"):
                z.writestr("NOTES.txt", p["notes"].replace("\n", "\r\n"))
            z.writestr("MODELS-NEEDED.txt", self._needs_text(p["name"], needs, len(rows), audio))
        return p["name"]

    def _write_audio(self, z: zipfile.ZipFile, entry_id: str, audio: str, name: str) -> None:
        if audio == "mp3":
            z.write(self.library.mp3_path(entry_id), name, compress_type=zipfile.ZIP_STORED)
            return
        src = self.library.audio_path(entry_id)
        codec = "pcm_s16le" if sf.info(src).subtype in ("PCM_16", "PCM_S8", "PCM_U8") else "pcm_s24le"
        fd, tmp = tempfile.mkstemp(prefix="_export_", suffix=".wav", dir=self.library.root)
        os.close(fd)
        try:
            subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-i", src, "-c:a", codec, tmp], check=True,
                           capture_output=True)
            z.write(tmp, name, compress_type=zipfile.ZIP_STORED)
        finally:
            os.remove(tmp)

    @staticmethod
    def _needs_text(name: str, needs: dict, n: int, audio: str) -> str:
        lines = [f"{APP} project: {name}", f"{n} song{'s' if n != 1 else ''}"
                 + ("" if audio != "none" else " (no audio in this zip: the recipes are in project.json)"), "",
                 f"To make these songs again in {APP} you need:",
                 "Models: " + (", ".join(needs["models"]) or "none")]
        if needs["sounds"]:
            lines.append("Own sounds (LoRA): " + ", ".join(needs["sounds"]))
        if needs["decoders"]:
            lines.append("Decoders: " + ", ".join(needs["decoders"]))
        lines += ["", f"Import this zip in {APP}: Projects… > Import project."]
        return "\r\n".join(lines) + "\r\n"

    # ---------------------------------------------------------------- import
    def import_zip(self, zip_path: str) -> dict:
        """A new project from an exported zip. Songs come in with their recipes and are in the new project; songs
        without audio in the zip cannot be songs here (a song is its audio) and are counted, not made."""
        try:
            z = zipfile.ZipFile(zip_path)
        except (zipfile.BadZipFile, OSError):
            raise ValueError("That is not a zip file.")
        with z:
            names = set(z.namelist())
            info = z.getinfo("project.json") if "project.json" in names else None
            if info is None or info.file_size > PROJECT_JSON_MAX:
                raise ValueError(f"That zip is not a {APP} project (no project.json in it).")
            try:
                data = json.loads(z.read("project.json").decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise ValueError("The project.json in that zip can not be read.")
            if not isinstance(data, dict) or data.get("kind") != "project" or not isinstance(data.get("project"), dict):
                raise ValueError(f"That zip is not a {APP} project.")
            head = data["project"]
            p = self.create(_short(head.get("name"), NAME_MAX) or "Imported project", str(head.get("notes") or ""),
                            head.get("settings"), unique=True)
            rows = [r for r in (data.get("songs") or []) if isinstance(r, dict)]
            # Final review B2 (19 Dec): many rows could point at one file in the zip, and each copy became a song,
            # so a small zip could make thousands of songs. Now: at most SONGS_MAX rows, each file once, each file at
            # most library.MAX_BYTES (as the zip says; Python reads no more than that).
            if len(rows) > SONGS_MAX:
                raise ValueError(f"That project has more than {SONGS_MAX} songs: import it in parts.")
            new_ids, made, without, used = {}, [], 0, set()
            for r in rows:
                name = r.get("file")
                if not isinstance(name, str) or name not in names or name in used \
                        or z.getinfo(name).file_size > MAX_BYTES:
                    without += 1
                    continue
                used.add(name)
                meta = clean_song(r.get("meta") if isinstance(r.get("meta"), dict) else {})
                fd, tmp = tempfile.mkstemp(prefix="_upload_", suffix=os.path.splitext(name)[1][:5],
                                           dir=self.library.root)
                try:
                    with os.fdopen(fd, "wb") as out, z.open(name) as src:
                        shutil.copyfileobj(src, out)
                    entry = self.library.add_audio(tmp, os.path.basename(name), dict(meta, project=p["id"]))
                except ValueError:
                    without += 1
                    continue
                finally:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                if isinstance(r.get("id"), str):
                    new_ids[r["id"]] = entry["id"]
                made.append(entry)
        # Links between songs of the zip (a remix of a song that came along) point at the new songs; a link to a song
        # that did not come along is dropped, it would point at an unrelated song here. source_id stays: it is the
        # content of the file, the same on every PC.
        for entry in made:
            for key in ("remix", "cover", "edit"):
                link = entry.get(key)
                if isinstance(link, dict) and link.get("entry_id"):
                    link = dict(link)
                    new = new_ids.get(link.pop("entry_id"))
                    if new:
                        link["entry_id"] = new
                    self.library.remember(entry["id"], key, link)
            if entry.get("variant_of"):
                new = new_ids.get(entry["variant_of"])
                if new:
                    self.library.remember(entry["id"], "variant_of", new)
                else:
                    self.library.forget(entry["id"], "variant_of")
        return {"project": p, "songs": len(made), "without_audio": without}
