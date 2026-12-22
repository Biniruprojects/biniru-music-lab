"""LRC module L5 (21 Dec 2026): the format of a look (a preset of the lyric video), and the check every look passes
before the page may use it.

A look is a folder: look.json plus its own GLSL files. The JSON only CHOOSES from layer types that are the studio's
own code (background, particles, typography, camera, post); it never holds code that runs in the page. GLSL is the one piece of a
look that is the maker's own: it runs on the graphics card, where it can read nothing but the numbers the studio gives
it (time, bass, mid, high, kick, chorus, palette, size) and write nothing but a colour. The worst a shader can do is
hang the card for a moment: the page then loses its drawing surface ("context lost"), switches the look off and says
so (web/lyric-video.js). That is why a community look will be JSON + GLSL and never JavaScript: the page can reach the
studio's own API.

Every look needs a licence that lets everyone use and share it (MIT, CC0 or CC-BY). Shadertoy shaders are mostly CC
BY-NC-SA: never copy one into a look.

The looks that come with the studio are in web/looks/<key>/. L8: your own looks and the community's are in the library
folder, library/_looks/<key>/ (they survive an update of the studio); "Add a look…" in the gallery installs one from a
zip, after the same check, and every look can be shared as a zip. MUSICLAB_LOOKS may name one more folder (the tests).
The format is described for makers in docs/LOOK-FORMAT.md.
"""
import io
import json
import os
import re
import shutil
import struct
import tempfile
import unicodedata
import uuid
import zipfile
import zlib
from typing import Optional

FORMAT = 1
LICENSES = ("MIT", "CC0-1.0", "CC-BY-4.0")
LICENSE_ALIASES = {"mit": "MIT", "cc0": "CC0-1.0", "cc0-1.0": "CC0-1.0", "cc-by": "CC-BY-4.0", "cc-by-4.0": "CC-BY-4.0",
                   "cc by 4.0": "CC-BY-4.0", "cc0 1.0": "CC0-1.0"}
# Names Windows keeps for its devices: a folder "con" or a file "nul.glsl" cannot be used like a normal one (with or
# without an extension), so a look may not have them as key or file name (SEC L5).
DEVICE = r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])"
# \Z, not $: "$" also matches before a final line break, and a name with "\n" made the file calls fail (SEC L3)
KEY_RE = re.compile(rf"^(?!{DEVICE}\Z)[a-z0-9][a-z0-9-]{{0,39}}\Z")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}\Z")
FILE_RE = re.compile(rf"^(?!{DEVICE}\.)[a-z0-9][a-z0-9_-]{{0,39}}\.glsl\Z")
MAX_JSON = 64 * 1024
MAX_GLSL = 16 * 1024
MAX_TEXT = 200
MAX_STYLE_RULES = 12
MAX_POST = 2
FONTS = ("anton", "montserrat", "nunito", "playfair")
# typography styles the page draws. L6: "justified-stack" (Kinetic Type: every row as wide as the box, so short words
# grow big) and "particle-form" (Particle Words: the words are made of the particles layer). L7: "flyby" (Tunnel Flight:
# a page comes at you out of the distance and flies past) and "liquid-break" (Liquid Dream: the words ripple under a
# liquid and break through sharp when they are sung)
STYLES = ("lines", "justified-stack", "particle-form", "flyby", "liquid-break")
POSITIONS = ("center", "low")
ENTERS = ("fade", "rise", "slam", "cut")
PALETTE_CHANGES = ("glide", "cut")
FILLS = ("flat", "chrome")  # L7: chrome = a metal gradient with a horizon (Neon Grid)
# How many bits the video gets: "normal" 8 Mb/s (4K: 26), "high" 12 (4K: 40) for a busy look (thousands of particles, a
# liquid). Measured 22 Dec: only Particle Words and Liquid Dream lost visibly at 8.
BITRATES = ("normal", "high")
# Directives a look may not use: the page writes the version and the extensions itself. #define is fine.
FORBIDDEN = re.compile(r"#\s*(version|extension|pragma|include|line)\b|\bvoid\s+main\s*\(|\buniform\b|\bout\s+vec4\b")
NEEDS = {"background": re.compile(r"\bvec3\s+background\s*\(\s*vec2\b"),
         "post": re.compile(r"\bvec3\s+post\s*\(\s*vec2\b[^)]*,\s*vec3\b")}


class LookError(ValueError):
    """What is wrong with a look, in words the maker can act on."""


def windows_name(name: str) -> bool:
    """A name Windows keeps for a device (con, nul, com1.glsl…)."""
    return bool(re.fullmatch(DEVICE + r"(\..*)?", (name or "").lower(), re.S))


def _windows_says(name: str, what: str) -> LookError:
    return LookError(f'"{name}" is a name Windows keeps for itself: give the {what} another name.')


def _visible(v: str) -> str:
    """The text without invisible characters (Unicode Cc and Cf: control codes, zero-width letters, right-to-left
    overrides), so a look cannot hide letters in its name or author (SEC L6). Line breaks and tabs become one space."""
    v = re.sub(r"\s+", " ", v)
    v = "".join(ch for ch in v if unicodedata.category(ch) not in ("Cc", "Cf"))
    return re.sub(r"\s+", " ", v).strip()


def _text(data: dict, key: str, required: bool = True, limit: int = MAX_TEXT) -> str:
    v = data.get(key)
    if v is None and not required:
        return ""
    if isinstance(v, str):
        v = _visible(v)
    if not isinstance(v, str) or not v:
        raise LookError(f'"{key}" is missing (a short text).')
    if len(v) > limit:
        raise LookError(f'"{key}" is longer than {limit} characters.')
    return v


def _num(d: dict, key: str, default: float, lo: float, hi: float) -> float:
    v = d.get(key, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise LookError(f'"{key}" must be a number.')
    if not lo <= v <= hi:
        raise LookError(f'"{key}" must be between {lo} and {hi}.')
    return float(v)


def _palette(v, where: str) -> list:
    if not isinstance(v, list) or len(v) != 4 or not all(isinstance(c, str) and COLOR_RE.match(c) for c in v):
        raise LookError(f"{where} must be 4 colours like \"#1a2b3c\": background top, background bottom, text, accent.")
    return [c.lower() for c in v]


def _palettes(data: dict, where: str) -> dict:
    if not isinstance(data, dict):
        raise LookError(f"{where} must have a \"verse\" and a \"chorus\" palette.")
    return {"verse": _palette(data.get("verse"), f"{where}.verse"),
            "chorus": _palette(data.get("chorus", data.get("verse")), f"{where}.chorus")}


def _glsl(folder: str, name, kind: str) -> str:
    if isinstance(name, str) and windows_name(name):
        raise _windows_says(name, "shader")
    if not isinstance(name, str) or not FILE_RE.match(name):
        raise LookError(f'The {kind} shader must be a file name like "{kind}.glsl" in the look\'s own folder.')
    path = os.path.join(folder, name)
    try:
        if os.path.getsize(path) > MAX_GLSL:
            raise LookError(f"{name} is larger than {MAX_GLSL // 1024} KB.")
        with open(path, encoding="utf-8") as f:
            src = f.read()
    except FileNotFoundError:
        raise LookError(f"{name} is not in the look's folder.")
    except UnicodeDecodeError:
        raise LookError(f"{name} is not plain text (UTF-8).")
    except OSError as e:  # a folder with that name, a file without read rights (CODE 3.3)
        raise LookError(f"{name} cannot be read ({e.strerror or e.__class__.__name__}).")
    bad = FORBIDDEN.search(src)
    if bad:
        raise LookError(f'{name} may not use "{bad.group(0).strip()}": the studio writes the version, the uniforms and '
                        f"main() itself (see docs/LOOK-FORMAT.md).")
    if not NEEDS[kind].search(src):
        want = "vec3 background(vec2 uv)" if kind == "background" else "vec3 post(vec2 uv, vec3 col)"
        raise LookError(f"{name} must define {want}.")
    return src


def _typography(layer: dict) -> dict:
    style = layer.get("style", "lines")
    if style not in STYLES:
        raise LookError(f'Typography style "{style}" does not exist (there is: {", ".join(STYLES)}).')
    font = layer.get("font", "montserrat")
    if font not in FONTS:
        raise LookError(f'Font "{font}" is not one of the studio\'s fonts ({", ".join(FONTS)}).')
    if layer.get("position", "center") not in POSITIONS or layer.get("enter", "rise") not in ENTERS:
        raise LookError(f'"position" is one of {", ".join(POSITIONS)}; "enter" one of {", ".join(ENTERS)}.')
    out = {"type": "typography", "style": style, "font": font, "upper": bool(layer.get("upper", False)),
           "size": _num(layer, "size", 1.0, 0.5, 1.6), "position": layer.get("position", "center"),
           "enter": layer.get("enter", "rise"), "shadow": _num(layer, "shadow", 0.0, 0, 1),
           # L6: the chorus bigger (× the size; justified-stack: the verse uses 1/x of the box), and long notes that
           # stretch the word sideways while they last (justified-stack)
           "chorus_scale": _num(layer, "chorus_scale", 1.0, 1.0, 1.4), "stretch": _num(layer, "stretch", 0.0, 0, 1),
           # L7: the fill of the letters, and how much they ripple under the liquid (liquid-break)
           "fill": layer.get("fill", "flat"), "warp": _num(layer, "warp", 0.7, 0, 1)}
    if out["fill"] not in FILLS:
        raise LookError(f'"fill" is one of {", ".join(FILLS)}.')
    for part, color, alpha in (("upcoming", 2, 0.4), ("sung", 2, 1.0), ("active", 3, 1.0)):
        p = layer.get(part, {})
        if not isinstance(p, dict):
            raise LookError(f'"{part}" must be a group of settings.')
        c = p.get("color", color)
        if isinstance(c, bool) or c not in (0, 1, 2, 3):  # true == 1 in Python, but pal[true] breaks the page (SEC L1)
            raise LookError(f'"{part}.color" is a palette place: 0, 1, 2 or 3.')
        out[part] = {"color": c, "alpha": _num(p, "alpha", alpha, 0, 1), "glow": _num(p, "glow", 0.45 if part == "active" else 0, 0, 1),
                     "scale": _num(p, "scale", 1.09 if part == "active" else 1.0, 0.5, 1.6)}
    # L6: the size the word being sung keeps while it lasts ("scale" is the short pop at its start)
    out["active"]["hold"] = _num(layer.get("active", {}), "hold", 1.0, 0.5, 1.6)
    return out


def _camera(layer: dict) -> dict:
    return {"type": "camera", "punch": _num(layer, "punch", 0, 0, 1), "breath": _num(layer, "breath", 0, 0, 1),
            "sway": _num(layer, "sway", 0, 0, 1), "tilt": _num(layer, "tilt", 0, -10, 10),
            "tilt3d": _num(layer, "tilt3d", 0, 0, 1)}  # L6: a light turn in depth that breathes on the bass


def _particles(layer: dict) -> dict:
    """L6: the particle engine of Particle Words (our own code). The look only chooses how many and how they move."""
    return {"type": "particles", "count": int(_num(layer, "count", 60000, 5000, 80000)),
            "trail": _num(layer, "trail", 0.6, 0, 1), "size": _num(layer, "size", 1.0, 0.5, 2.0),
            "dust": _num(layer, "dust", 0.5, 0, 1), "flow": _num(layer, "flow", 1.0, 0, 2),
            "burst": _num(layer, "burst", 1.0, 0, 2), "ring": bool(layer.get("ring", True))}


def check(folder: str, key: Optional[str] = None) -> dict:
    """The look in this folder, checked and complete (shaders inlined). LookError says what is wrong."""
    key = key or os.path.basename(os.path.normpath(folder))
    if windows_name(key):
        raise _windows_says(key, "look's folder")
    if not KEY_RE.match(key):
        raise LookError("The folder name must be lower case letters, digits and dashes (it becomes the look's key).")
    path = os.path.join(folder, "look.json")
    try:
        if os.path.getsize(path) > MAX_JSON:
            raise LookError(f"look.json is larger than {MAX_JSON // 1024} KB.")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        raise LookError("look.json is missing.")
    except LookError:  # too large: said as it is, not as "not valid JSON: …"
        raise
    except (UnicodeDecodeError, ValueError) as e:
        raise LookError(f"look.json is not valid JSON: {e}")
    except RecursionError:  # [[[[…]]]] thousands deep (SEC L2)
        raise LookError("look.json is nested too deeply.")
    except OSError as e:  # a folder called look.json, a file without read rights (CODE 3.3)
        raise LookError(f"look.json cannot be read ({e.strerror or e.__class__.__name__}).")
    if not isinstance(data, dict):
        raise LookError("look.json must be one JSON object.")
    if data.get("format") != FORMAT:
        raise LookError(f'"format" must be {FORMAT} (this studio reads looks of format {FORMAT}).')
    lic = str(data.get("license") or "").strip()
    lic = LICENSE_ALIASES.get(lic.lower(), lic)
    if lic not in LICENSES:
        raise LookError(f'"license" must be one of {", ".join(LICENSES)}, so everyone may use and share the look.')
    look = {"key": key, "format": FORMAT, "name": _text(data, "name", limit=40), "author": _text(data, "author", limit=60),
            "license": lic, "version": _text(data, "version", limit=20), "note": _text(data, "note", required=False),
            "palettes": _palettes(data.get("palettes"), "palettes")}
    change = data.get("palette_change", "glide")  # L6: "cut" = the palette jumps at a new section (Kinetic Type)
    if change not in PALETTE_CHANGES:
        raise LookError(f'"palette_change" is one of {", ".join(PALETTE_CHANGES)}.')
    look["palette_change"] = change
    bitrate = data.get("bitrate", "normal")
    if bitrate not in BITRATES:
        raise LookError(f'"bitrate" is one of {", ".join(BITRATES)}.')
    look["bitrate"] = bitrate
    rules = data.get("palette_by_style", [])
    if not isinstance(rules, list) or len(rules) > MAX_STYLE_RULES:
        raise LookError(f'"palette_by_style" is a list of at most {MAX_STYLE_RULES} rules.')
    look["palette_by_style"] = []
    for i, r in enumerate(rules):
        words = r.get("match") if isinstance(r, dict) else None
        if not isinstance(words, list) or not words or not all(isinstance(w, str) and 0 < len(w) <= 30 for w in words):
            raise LookError(f'palette_by_style[{i}].match must be a list of words found in a song\'s style.')
        look["palette_by_style"].append({"match": [w.lower() for w in words[:20]],
                                         **_palettes(r, f"palette_by_style[{i}]")})
    layers = data.get("layers")
    if not isinstance(layers, list) or not layers:
        raise LookError('"layers" is missing.')
    out, kinds = [], []
    for i, layer in enumerate(layers):
        t = layer.get("type") if isinstance(layer, dict) else None
        if t == "background":
            out.append({"type": t, "glsl": _glsl(folder, layer.get("shader"), "background")})
        elif t == "particles":
            out.append(_particles(layer))
        elif t == "typography":
            out.append(_typography(layer))
        elif t == "camera":
            out.append(_camera(layer))
        elif t == "post":
            out.append({"type": t, "glsl": _glsl(folder, layer.get("shader"), "post"),
                        "amount": _num(layer, "amount", 1.0, 0, 1)})
        else:
            raise LookError(f'Layer {i + 1} has type "{t}": a look has background, particles, typography, camera and '
                            "post layers.")
        kinds.append(t)
    if kinds[0] != "background" or kinds.count("background") != 1:
        raise LookError("The first layer is the background, and there is one.")
    if kinds.count("typography") != 1:
        raise LookError("A look has one typography layer.")
    if kinds.count("particles") > 1 or ("particles" in kinds and kinds.index("particles") > kinds.index("typography")):
        raise LookError("A look has at most one particles layer, between the background and the typography.")
    if kinds.count("camera") > 1 or kinds.count("post") > MAX_POST:
        raise LookError(f"A look has at most one camera and {MAX_POST} post layers.")
    first_post = kinds.index("post") if "post" in kinds else len(kinds)
    if any(k != "post" for k in kinds[first_post:]):
        raise LookError("Post layers come last.")
    typo = out[kinds.index("typography")]
    if typo["style"] == "particle-form" and "particles" not in kinds:
        raise LookError('The typography style "particle-form" makes the words from particles: add a particles layer.')
    look["layers"] = out
    return look


OWN_DIR = "_looks"  # L8: in the library folder
BUILT_IN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "looks")


def own_folder(library_root: str) -> str:
    return os.path.join(library_root, OWN_DIR)


def folders(library_root: Optional[str] = None) -> list:
    """Where looks are: the studio's own, then your own (library/_looks), then MUSICLAB_LOOKS (one more folder)."""
    from . import settings
    out = [BUILT_IN]
    if library_root:
        out.append(own_folder(library_root))
    extra = settings.env("LOOKS")
    if extra:
        out.append(extra)
    return out


def load_all(roots: Optional[list] = None, own: Optional[str] = None) -> dict:
    """Every look that passes the check (the studio's own first, Plain at the top), and the ones that did not, with
    why. A key that is there already is skipped: the studio's own looks cannot be replaced. own = the folder of your
    own looks: those are marked "own" (they can be removed)."""
    looks, skipped, seen = [], [], set()
    for root in roots if roots is not None else folders():
        try:
            names = sorted(n for n in os.listdir(root) if not n.startswith("."))  # .import-…: an import under way
        except OSError:
            continue
        for name in names:
            folder = os.path.join(root, name)
            if not os.path.isdir(folder):
                continue
            try:
                look = check(folder)
            except LookError as e:
                skipped.append({"folder": name, "why": str(e)})
                continue
            except Exception as e:  # noqa: BLE001  one bad folder never breaks the whole list (SEC L2, CODE 3.3)
                skipped.append({"folder": name, "why": f"This look could not be read: {str(e) or e.__class__.__name__}"})
                continue
            if look["key"] in seen:
                skipped.append({"folder": name, "why": f'There is already a look called "{look["key"]}".'})
                continue
            seen.add(look["key"])
            look["own"] = bool(own) and os.path.normcase(os.path.abspath(root)) == os.path.normcase(os.path.abspath(own))
            looks.append(look)
    looks.sort(key=lambda lk: (lk["key"] != "plain", 0))
    return {"looks": looks, "skipped": skipped}


# ---------------------------------------------------------------------------------------------- L8: sharing looks
MAX_ZIP = 1024 * 1024  # a look is a few small text files
MAX_FILES = 32
# Matched on the lower-cased name, and only when the name is ASCII: with re.I, [a-z] also matched ſ, ı, İ and the
# Kelvin sign, so "ſtar.glsl" was installed (SEC L4).
ZIP_NAME_RE = re.compile(rf"^(look\.json|(?!{DEVICE}\.)[a-z0-9][a-z0-9_-]{{0,39}}\.glsl|(license|licence|readme)(\.txt|\.md)?)\Z")
TEXT_RE = re.compile(r"^(license|licence|readme)(\.txt|\.md)?\Z")
# SEC M1: Python unpacks bzip2 and LZMA without a limit (a zip of 925 bytes took 1.1 GB of memory). Stored and deflate
# are what every zip tool makes by default; deflate is read in bounded steps.
PACKINGS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
MAX_RATIO = 200  # a text file packs 3-10x; far more is a file made to blow up
# What reading a damaged or crafted zip can raise besides LookError (SEC L2): never a bare "Error 500"
ZIP_ERRORS = (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, NotImplementedError, OSError, RecursionError,
              EOFError, UnicodeError, ValueError, zlib.error, struct.error)


class LookExists(LookError):
    """Your own look with this key is installed already (the page asks whether to replace it)."""


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40].strip("-")


def _shaders(doc) -> set:
    """The shader files a look.json names: only those are installed and shared (SEC L4)."""
    layers = doc.get("layers") if isinstance(doc, dict) else None
    if not isinstance(layers, list):
        return set()
    return {lay["shader"] for lay in layers if isinstance(lay, dict) and isinstance(lay.get("shader"), str)}


def _same(name: str) -> str:
    """A name as two names are compared: "Ｐｌａｉｎ " and "plain" are the same."""
    return unicodedata.normalize("NFKC", name).casefold().strip()


def studio_names() -> set:
    """The names of the studio's own looks (compared with _same)."""
    out = set()
    try:
        keys = os.listdir(BUILT_IN)
    except OSError:
        return out
    for key in keys:
        try:
            with open(os.path.join(BUILT_IN, key, "look.json"), encoding="utf-8") as f:
                name = json.load(f).get("name")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(name, str):
            out.add(_same(name))
    return out


def _name_of(folder: str, default: str) -> str:
    """The name a look shows, read from its look.json (default when it cannot be read)."""
    try:
        with open(os.path.join(folder, "look.json"), encoding="utf-8") as f:
            name = json.load(f).get("name")
    except (OSError, ValueError, RecursionError, AttributeError):
        return default
    return (_visible(name) or default) if isinstance(name, str) else default


def _read_zip(path: str) -> tuple:
    """(top folder, {file name: bytes}) of a look zip, every file checked before it is unpacked. Names are lower case."""
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, EOFError, ValueError):
        raise LookError("That is not a zip file.")
    with z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        if not infos:
            raise LookError("The zip is empty.")
        if len(infos) > MAX_FILES:
            raise LookError(f"The zip has more than {MAX_FILES} files: a look is look.json and a few .glsl files.")
        parts = []
        for i in infos:
            name = i.filename.replace("\\", "/")
            p = name.split("/")
            if name.startswith("/") or ":" in name or any(x in ("", ".", "..") for x in p):
                raise LookError(f'"{i.filename}" leaves the look\'s folder: the zip may not hold such a path.')
            parts.append(p)
        if all(len(p) == 1 for p in parts):
            top = ""
        elif all(len(p) == 2 for p in parts) and len({p[0] for p in parts}) == 1:
            top = parts[0][0]
        else:
            raise LookError("Put the look's files at the top of the zip, or in one folder.")
        files = {}
        for p, i in zip(parts, infos):
            name = p[-1].lower()
            if windows_name(name):
                raise _windows_says(p[-1], "file")
            if not p[-1].isascii() or not ZIP_NAME_RE.match(name):
                raise LookError(f'"{p[-1]}": a look holds only look.json, .glsl files and a licence or readme text.')
            if name in files:  # "look.json" and "LOOK.JSON": one file on Windows
                raise LookError(f'"{p[-1]}" is in the zip twice.')
            files[name] = i
        if "look.json" not in files:
            raise LookError("look.json is missing.")
        if sum(i.file_size for i in files.values()) > MAX_ZIP:
            raise LookError(f"The look is larger than {MAX_ZIP // 1024} KB unpacked.")
        for name, info in files.items():
            if info.flag_bits & 1:
                raise LookError(f"{name} is locked with a password: zip the look again without one.")
            if info.compress_type not in PACKINGS:
                raise LookError(f"{name} is packed in a way the studio does not read. Zip the look again with the zip "
                                "of Windows (right-click › Send to › Compressed folder).")
            if info.file_size > MAX_RATIO * max(info.compress_size, 1):
                raise LookError(f"{name} unpacks to far more than it takes in the zip: that is not a normal look.")
        data = {}
        for name, info in files.items():
            with z.open(info) as f:  # read at most what is allowed, whatever the zip says the size is
                data[name] = f.read(MAX_JSON + 1)
            if len(data[name]) > MAX_JSON:
                raise LookError(f"{name} is larger than {MAX_JSON // 1024} KB.")
    return top, data


def import_zip(path: str, library_root: str, replace: bool = False) -> dict:
    """Install a look from a zip into library/_looks/<key>/. The zip holds look.json, its .glsl files and maybe a
    licence or readme, at the top or in one folder (zipping the look's folder gives that). Nothing else: no other
    files, no path that leaves the folder, at most 1 MB unpacked, only stored or deflated files. The key is the folder's
    name (or the look's name). Only the shaders look.json names are installed. The look must pass check() before it is
    put in place; a look of the studio cannot be replaced or imitated by name; your own look with the same key only
    when replace is true (LookExists otherwise). Every failure is a LookError in plain words."""
    if os.path.getsize(path) > MAX_ZIP:
        raise LookError(f"The zip is larger than {MAX_ZIP // 1024} KB: a look is a few small text files.")
    try:
        top, data = _read_zip(path)
    except LookError:
        raise
    except ZIP_ERRORS:
        raise LookError("The studio could not read this zip (it may be damaged). Zip the look again.")
    try:
        doc = json.loads(data["look.json"].decode("utf-8"))
    except (ValueError, RecursionError):  # check() says what is wrong with it
        doc = {}
    name = (doc.get("name") if isinstance(doc, dict) else "") or ""
    key = top.lower() if KEY_RE.match(top.lower()) else _slug(str(name))
    if windows_name(key):
        raise _windows_says(key, "look")
    if not KEY_RE.match(key or ""):
        raise LookError("The look needs a name (or a folder name) of letters and digits.")
    if os.path.isdir(os.path.join(BUILT_IN, key)):
        raise LookError(f'The studio has a look called "{key}" already: give your look\'s folder another name.')
    wanted = {"look.json"} | _shaders(doc)
    own = own_folder(library_root)
    try:
        os.makedirs(own, exist_ok=True)
        tmp = tempfile.mkdtemp(prefix=".import-", dir=own)
    except OSError as e:
        raise LookError(f"The look could not be unpacked ({e.strerror or e.__class__.__name__}).")
    try:
        folder = os.path.join(tmp, key)
        try:
            os.makedirs(folder)
            for fname, blob in data.items():
                if fname in wanted or TEXT_RE.match(fname):  # a shader look.json does not name stays out
                    with open(os.path.join(folder, fname), "wb") as f:
                        f.write(blob)
        except OSError as e:
            raise LookError(f"The look could not be unpacked ({e.strerror or e.__class__.__name__}).")
        look = check(folder, key)  # LookError: what is wrong, in words the maker can act on
        if _same(look["name"]) in studio_names():  # SEC L6: "Plain" by someone else, next to the real one
            raise LookError("That name belongs to a look of the studio: give your look another name.")
        target = os.path.join(own, key)
        aside = None
        if os.path.exists(target):
            if not replace:
                raise LookExists(f"You already have the look “{_name_of(target, key)}”.")
            try:
                aside = _set_aside(target)
            except OSError:
                raise LookBusy("Your look could not be replaced: one of its files is open somewhere. Close it and "
                               "try again. Nothing was changed.")
        try:
            os.replace(folder, target)
        except OSError as e:
            if aside:  # the old look goes back where it was
                try:
                    os.replace(aside, target)
                except OSError:
                    pass  # it stays aside; clean_imports puts it back at the next start
            raise LookError(f"The look could not be put in place ({e.strerror or e.__class__.__name__}).")
        if aside:
            shutil.rmtree(aside, ignore_errors=True)  # what is left (a file open) goes at the next start
        look["own"] = True
        return look
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class LookBusy(LookError):
    """A file of the look is open somewhere (Windows will not rename or delete it): nothing was changed."""


def _set_aside(folder: str) -> str:
    """Rename a look's folder out of the way (.old-<key>-…, hidden from the list), in one step: all or nothing. Review
    22 Dec (1.1.1): replacing and removing deleted the old folder first, so a file that was open left a look half
    deleted, and a failed move lost it. On Windows a folder with an open file in it cannot be renamed: nothing changes."""
    aside = os.path.join(os.path.dirname(folder), f".old-{os.path.basename(folder)}-{uuid.uuid4().hex[:8]}")
    os.replace(folder, aside)
    return aside


def clean_imports(library_root: str) -> int:
    """At the start: imports that never finished (the studio stopped in the middle of "Add a look…", SEC L9), and old
    looks set aside (.old-…) that could not be deleted then. Their folders start with a dot, so the list never shows
    them. An old look whose place is empty (the new one never arrived) goes back. Returns how many were removed."""
    own = own_folder(library_root)
    try:
        names = os.listdir(own)
    except OSError:
        return 0
    gone = 0
    for name in names:
        path = os.path.join(own, name)
        if not os.path.isdir(path):
            continue
        if name.startswith(".old-"):
            key = name[len(".old-"):].rsplit("-", 1)[0]
            home = os.path.join(own, key)
            if KEY_RE.match(key) and not os.path.exists(home) and os.path.isfile(os.path.join(path, "look.json")):
                try:
                    os.replace(path, home)
                    continue
                except OSError:
                    pass
        if name.startswith((".import-", ".old-")):
            shutil.rmtree(path, ignore_errors=True)
            gone += not os.path.exists(path)
    return gone


def remove(library_root: str, key: str) -> None:
    """Remove one of your own looks (the studio's own cannot be removed): first set aside in one step, then deleted, so
    a file that is open leaves the look whole (LookBusy) instead of half deleted."""
    if not KEY_RE.match(key or ""):
        raise LookError("That is not a look.")
    folder = os.path.join(own_folder(library_root), key)
    if not os.path.isdir(folder):
        raise FileNotFoundError(key)
    try:
        aside = _set_aside(folder)
    except OSError:
        raise LookBusy("The look could not be removed: one of its files is open somewhere. Close it and try again.")
    shutil.rmtree(aside, ignore_errors=True)  # what is left (a file open) goes at the next start


def export_zip(key: str, library_root: Optional[str] = None) -> bytes:
    """A look as a zip to share: its folder with look.json, the shaders look.json names and a licence or readme,
    nothing else (SEC L4: no file the user never saw rides along). Any look, the studio's own too, so a maker can start
    from one."""
    if not KEY_RE.match(key or ""):
        raise FileNotFoundError(key)
    for root in folders(library_root):
        folder = os.path.join(root, key)
        if os.path.isfile(os.path.join(folder, "look.json")):
            try:
                with open(os.path.join(folder, "look.json"), encoding="utf-8") as f:
                    doc = json.load(f)
            except (OSError, ValueError, RecursionError):
                doc = {}
            names = {"look.json"} | {n for n in _shaders(doc) if FILE_RE.match(n)}
            names |= {n for n in os.listdir(folder) if n.isascii() and TEXT_RE.match(n.lower())}
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                for name in sorted(names):
                    p = os.path.join(folder, name)
                    if os.path.isfile(p):
                        z.write(p, f"{key}/{name}")
            return buf.getvalue()
    raise FileNotFoundError(key)
