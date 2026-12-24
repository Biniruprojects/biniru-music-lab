"""Community looks (v1.2, docs/PLAN-COMMUNITY-LOOKS.md): looks other people made, from the repository
github.com/Biniruprojects/biniru-music-lab-looks, which keeps them with a list (index.json) of every look, its zip and
the zip's sha256.

The page only ever talks to this server (its CSP: connect-src and img-src 'self'). This server goes to GitHub only
when someone clicks Browse community looks…, Add, or Share with the community… (for the list: is the name free?), and
installs a look exactly like "Add a look… (.zip)": the same
check (app/looks.py), after the zip's size and sha256 matched the list. Sharing goes the other way through the
browser: the studio makes the zip and a link to the repository's form with the name, maker and licence filled in. No
key, no account and no service of ours in the studio.

library/_community/ holds what came from there: installed.json (which of your looks came from the community, which
version) and previews/ (the pictures, kept so the window opens fast the next time).
"""
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

from . import fileutil, looks, settings

REPO = "Biniruprojects/biniru-music-lab-looks"
REPO_URL = f"https://github.com/{REPO}"
BASE = settings.env("COMMUNITY_URL") or f"https://raw.githubusercontent.com/{REPO}/main/"  # tests: a local server
FORM = settings.env("COMMUNITY_FORM") or f"{REPO_URL}/issues/new"
CACHE_S = 600            # the list is asked again after 10 minutes
MAX_INDEX = 1024 * 1024  # a list of a few thousand looks
MAX_PREVIEW = 3 * 1024 * 1024
MAX_URL = 8000           # GitHub answers 414 above about this
PATH_RE = re.compile(r"^[a-z0-9][a-z0-9/._-]{0,200}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
IMAGES = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"))
TIMEOUT = 20
UNREACHABLE = ("The community looks could not be reached (GitHub). Check the internet connection, or try again "
               "later.")


class CommunityError(Exception):
    """In plain words, for the page."""


_lock = threading.Lock()
_cache = {"at": 0.0, "looks": None}


def folder(library_root: str) -> str:
    return os.path.join(library_root, "_community")


def _get(url: str, limit: int, opener=None) -> bytes:
    opener = opener or urllib.request.urlopen
    req = urllib.request.Request(url, headers={"User-Agent": "BiniruMusicLab"})
    try:
        with opener(req, timeout=TIMEOUT) as r:
            data = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        raise CommunityError(f"{UNREACHABLE} (error {e.code})") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise CommunityError(UNREACHABLE) from e
    if len(data) > limit:
        raise CommunityError("The community list sent something far too large: nothing was used.")
    return data


def _url(path: str) -> str:
    """A file of the repository. Only plain relative paths from the list: nothing can point elsewhere."""
    if not PATH_RE.match(path or "") or ".." in path or "//" in path:
        raise CommunityError("The community list names a file in a way the studio does not accept.")
    return urllib.parse.urljoin(BASE, path)


def _entry(raw) -> Optional[dict]:
    """One look of the list, checked field by field; None = left out (a list from a newer repository may hold more)."""
    if not isinstance(raw, dict):
        return None
    key = str(raw.get("key") or "")
    sha = str(raw.get("sha256") or "")
    size = raw.get("size")
    lic = str(raw.get("license") or "")
    if not looks.KEY_RE.match(key) or not SHA_RE.match(sha) or not isinstance(size, int) or not 0 < size <= looks.MAX_ZIP:
        return None
    if lic not in looks.LICENSES:
        return None
    # 1.2.1 (review L4): without invisible characters (right-to-left overrides, zero-width letters), as the studio does
    # for every look (SEC L6): the Browse window cannot show a name that reads differently from what it is
    text = lambda k, n: looks._visible(str(raw.get(k) or ""))[:n].strip()  # noqa: E731
    preview = str(raw.get("preview") or "")
    return {"key": key, "name": text("name", 40) or key, "author": text("author", 60), "license": lic,
            "version": text("version", 20), "note": text("note", 300), "zip": str(raw.get("zip") or ""),
            "sha256": sha, "size": size, "preview": preview if PATH_RE.match(preview) and ".." not in preview else "",
            "added": text("added", 10)}


def index(force: bool = False, opener=None) -> list:
    """The looks of the list (kept 10 minutes)."""
    with _lock:
        if not force and _cache["looks"] is not None and time.time() - _cache["at"] < CACHE_S:
            return _cache["looks"]
    try:
        data = json.loads(_get(_url("index.json"), MAX_INDEX, opener).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise CommunityError("The community list could not be read. Try again later.") from e
    if not isinstance(data, dict) or not isinstance(data.get("looks"), list):
        raise CommunityError("The community list could not be read. Try again later.")
    out = [e for e in (_entry(x) for x in data["looks"]) if e]
    with _lock:
        _cache.update(at=time.time(), looks=out)
    return out


def installed(library_root: str) -> dict:
    """{key: {"version", "sha256"}} of the looks you added from the community (and still have)."""
    try:
        with open(os.path.join(folder(library_root), "installed.json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    own = looks.own_folder(library_root)
    return {k: v for k, v in data.items() if isinstance(v, dict) and os.path.isdir(os.path.join(own, k))} \
        if isinstance(data, dict) else {}


def forget(library_root: str, key: str) -> None:
    """A look is no longer the community's (1.2.1, review L1/C3): removed, or replaced by a zip of your own. Without
    this your own look of that name kept "from the community", could not be shared, and Update overwrote it unasked."""
    record = installed(library_root)
    if key in record:
        del record[key]
        fileutil.write_json(os.path.join(folder(library_root), "installed.json"), record)


def _version(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4])


def listing(library_root: str, force: bool = False, opener=None) -> dict:
    """What the Browse window shows: every look of the list, and per look whether you have it and whether the list has
    a newer version."""
    mine = installed(library_root)
    own = looks.own_folder(library_root)
    out = []
    for e in index(force, opener):
        have = mine.get(e["key"])
        taken = os.path.isdir(os.path.join(own, e["key"])) and not have  # a look of your own with that name
        out.append(dict({k: v for k, v in e.items() if k not in ("zip", "sha256")},
                        added_here=bool(have), update=bool(have) and _version(e["version"]) > _version(have["version"]),
                        taken=taken, preview=bool(e["preview"])))
    return {"looks": out, "repo": REPO_URL}


def _find(key: str, opener=None) -> dict:
    e = next((x for x in index(opener=opener) if x["key"] == key), None)
    if e is None:
        raise CommunityError("That look is not in the community list (any more).")
    return e


def name_taken(key: str, name: str, opener=None) -> str:
    """Before sharing: is there a community look with this folder or this name already? The answer for the Share
    window, or "" when both are free. The list Browse fetched is used while it is fresh (10 minutes). When GitHub cannot
    be reached: "", and the repository's own check says it after the form is sent."""
    try:
        entries = index(opener=opener)
    except CommunityError:
        return ""
    same = looks._same(name or "")
    e = next((x for x in entries if x["key"] == key or looks._same(x["name"]) == same), None)
    if e is None:
        return ""
    by = f" by {e['author']}" if e["author"] else ""
    return (f"There is a community look “{e['name']}”{by} already (folder {e['key']}). Is it yours? Then this is a new "
            "version: give it a higher version in look.json and write that folder name in the form’s field “Update of "
            "your own look”. If not, give your look a name of its own first (ask the assistant that made it for a new "
            "name and folder, then add the new zip), or the check will refuse it.")


def preview(key: str, library_root: str, opener=None) -> tuple:
    """(bytes, media type) of a look's picture, from GitHub once, then from library/_community/previews."""
    e = _find(key, opener)
    if not e["preview"]:
        raise CommunityError("This look has no picture.")
    cache = os.path.join(folder(library_root), "previews")
    path = os.path.join(cache, f"{key}-{e['sha256'][:12]}.img")
    if os.path.isfile(path):
        with open(path, "rb") as f:
            data = f.read()
    else:
        data = _get(_url(e["preview"]), MAX_PREVIEW, opener)
    kind = next((t for magic, t in IMAGES if data.startswith(magic)), None)
    if kind is None and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        kind = "image/webp"
    if kind is None:
        raise CommunityError("The picture of this look is not an image.")
    if not os.path.isfile(path):
        try:  # 1.2.1 (review C7): keeping it is a help; a full disk or a file in use is no reason to show no picture
            os.makedirs(cache, exist_ok=True)
            with open(path + ".tmp", "wb") as f:
                f.write(data)
            os.replace(path + ".tmp", path)
        except OSError:
            pass
    return data, kind


def install(key: str, library_root: str, replace: bool = False, opener=None) -> dict:
    """Add a community look: the zip from the list, its size and sha256 checked, then the same import and check as
    "Add a look… (.zip)". looks.LookExists (409 on the page) when you have a look with that name already."""
    e = _find(key, opener)
    if not e["zip"]:
        raise CommunityError("The community list has no zip for this look.")
    data = _get(_url(e["zip"]), looks.MAX_ZIP, opener)
    if len(data) != e["size"] or hashlib.sha256(data).hexdigest() != e["sha256"]:
        raise CommunityError("The zip of this look is not the one the community list names: nothing was added. Try "
                             "again later.")
    fd, tmp = tempfile.mkstemp(prefix="_community_", suffix=".zip", dir=library_root)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        # 1.2.1 (review M1/C2): the zip's folder decides the key, and the list must agree BEFORE anything of yours is
        # touched. It was checked after the import: with Replace (or Update) your own look of that folder name was
        # replaced, then removed, while the page said "nothing was added". A first import into an empty folder says it.
        scratch = tempfile.mkdtemp(prefix="community_check_")
        try:
            in_zip = looks.import_zip(tmp, scratch)["key"]
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        if in_zip != key:
            raise CommunityError("The zip of this look has another name than the list says: nothing was added.")
        look = looks.import_zip(tmp, library_root, replace=replace)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    record = installed(library_root)
    record[key] = {"version": e["version"], "sha256": e["sha256"], "added": time.strftime("%Y-%m-%d")}
    os.makedirs(folder(library_root), exist_ok=True)
    fileutil.write_json(os.path.join(folder(library_root), "installed.json"), record)
    return look


def share_link(look: dict) -> str:
    """The repository's form for this look, with its name, maker and licence filled in (GitHub fills form fields
    from the link by their id; the zip itself the user drags in)."""
    params = {"template": "look.yml", "title": f"Look: {look['name']}", "name": look["name"],
              "author": look.get("author") or ""}
    if look.get("license") in looks.LICENSES:
        params["license"] = look["license"]
    url = f"{FORM}?{urllib.parse.urlencode(params, quote_via=urllib.parse.quote)}"
    if len(url) > MAX_URL:
        raise CommunityError("The look's name and maker are too long for the form's link.")
    return url
