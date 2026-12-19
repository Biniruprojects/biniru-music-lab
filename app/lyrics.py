"""Find the lyrics of a song on LRCLIB (17 Dec: "denk dat A beste optie is, whisper enzo zijn niet 100% correct
op zang, hadden we in binioke ondervonden").

Only when the user presses Find lyrics: the studio otherwise sends nothing to the internet. What goes out is the
artist and the title, nothing else (no file, no name of the user, a generic User-Agent). LRCLIB (lrclib.net) is a free
community database of lyrics, without a key.

Which song: the tags in the audio file (ffprobe), else its file name ("Wham! - 08 - Careless Whisper [CD][FLAC]").
Which version: the one whose length is closest to the song's own. 17 Dec: Careless Whisper is on LRCLIB at 5:01 (the
single) and at 6:32 (the album); a CD rip here is 6:34.
"""
import json
import re
import shutil
import subprocess
import urllib.parse
import urllib.request
from typing import Optional

API = "https://lrclib.net/api/search"
USER_AGENT = "Biniru Music Lab (local music studio)"
TIMEOUT = 10
NEAR = 15.0  # seconds: a version this close in length counts as the same recording
MAX_VERSIONS = 8  # different texts the page can go through ("Other version")

_NOISE = re.compile(r"\[[^\]]*\]|\{[^}]*\}|\((?:[^)]*\b(?:remaster|remastered|live|version|edit|mix|mono|stereo|"
                    r"bonus|demo|deluxe|explicit|official|audio|video|hq|hd|flac|mp3|kbps|cd)\b[^)]*)\)", re.I)
# A track number only with a mark after it ("01. ", "07) "): bands and titles start with numbers too (2 Unlimited,
# 50 Cent, 99 Luftballons). Without an artist ("03 Hotel California.mp3") two digits and a space are enough.
_TRACKNO = re.compile(r"^\s*\d{1,3}\s*[._)]\s+")
_TRACKNO_BARE = re.compile(r"^\s*\d{2,3}\s+(?=\D)")
_SYNC = re.compile(r"^\s*\[\d{1,2}:\d{2}(?:[.:]\d{1,3})?\]\s*")


def clean(text: str) -> str:
    """A title without the noise of a file name: brackets, (Remastered 2011), track numbers, underscores."""
    t = _NOISE.sub(" ", text or "")
    t = t.replace("_", " ")
    t = re.sub(r"\s+", " ", t).strip(" -–—.")
    return t


def from_name(name: str) -> tuple:
    """(artist, title) from a file name like "Wham! - 08 - Careless Whisper [CD][FLAC][820 kbps].flac"."""
    stem = re.sub(r"\.(mp3|wav|flac|m4a|ogg|opus|aiff?|wma)$", "", name or "", flags=re.I)
    parts = [clean(_TRACKNO.sub("", clean(p))) for p in re.split(r"\s+[-–—]\s+", stem)]  # "01. Dolly Parton"
    parts = [p for p in parts if p and not re.fullmatch(r"\d{1,3}", p)]  # "08" between artist and title
    if len(parts) >= 2:
        return parts[0], parts[-1]
    return ("", clean(_TRACKNO_BARE.sub("", parts[0]))) if parts else ("", "")


def from_tags(path: str) -> tuple:
    """(artist, title) from the file's own tags, ("", "") when it has none or ffprobe is missing."""
    probe = shutil.which("ffprobe")
    if not probe or not path:
        return "", ""
    try:
        out = subprocess.run([probe, "-v", "quiet", "-print_format", "json", "-show_format", path],
                             capture_output=True, text=True, timeout=15)
        tags = {k.lower(): v for k, v in (json.loads(out.stdout or "{}").get("format", {}).get("tags") or {}).items()}
    except (OSError, ValueError, subprocess.SubprocessError):
        return "", ""
    return (tags.get("artist") or tags.get("album_artist") or "").strip(), (tags.get("title") or "").strip()


def plain(item: dict) -> str:
    """The lyrics without timestamps. Some entries only have the synced (LRC) version."""
    text = item.get("plainLyrics") or ""
    if not text.strip() and item.get("syncedLyrics"):
        text = "\n".join(_SYNC.sub("", line) for line in item["syncedLyrics"].splitlines())
    return text.strip()


def _get(params: dict, opener=None) -> list:
    url = API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with (opener or urllib.request.urlopen)(req, timeout=TIMEOUT) as r:
        data = json.loads(r.read().decode("utf-8"))
    return data if isinstance(data, list) else []


def find(artist: str, title: str, duration: Optional[float] = None, opener=None) -> dict:
    """The best lyrics for this song. Tries artist + title, then both as one search, then the title alone. Returns
    {"found": bool, "lyrics", "match": {artist, title, album, duration}, "length_differs": seconds or None,
    "asked": "artist – title", "results": n}. Raises OSError when lrclib.net can not be reached."""
    title, artist = (title or "").strip(), (artist or "").strip()
    asked = f"{artist} – {title}" if artist else title
    if not title:
        return {"found": False, "asked": asked, "results": 0}
    tries = [{"track_name": title, "artist_name": artist}] if artist else []
    tries += [{"q": f"{artist} {title}".strip()}, {"track_name": title}]
    results = []
    for params in tries:
        results = [r for r in _get(params, opener) if not r.get("instrumental") and plain(r)]
        if results:
            break
    if not results:
        return {"found": False, "asked": asked, "results": 0}
    want_artist = re.sub(r"\W+", "", artist.lower())

    # How the song starts is decided by the majority, not guessed. 17 Dec: I first ranked "chorus first" versions
    # down, assuming Careless Whisper starts with "I feel so unsure"; feedback: "mijn versie start ook met Time can never
    # mend". 11 of the 16 LRCLIB versions start like that; the one with "I feel so unsure" left the opening out (its
    # first line sits at 1:52). So: the first line most people typed in first, then the fuller text (more lines).
    def first_line(r) -> str:
        return next((re.sub(r"\W+", "", l.lower()) for l in plain(r).splitlines() if l.strip()), "")

    def n_lines(r) -> int:
        return sum(1 for l in plain(r).splitlines() if l.strip())

    def off_of(r) -> float:
        return abs((r.get("duration") or 0) - duration) if duration else 0.0

    votes = {}
    for r in results:
        if off_of(r) <= NEAR:  # the versions of this recording (all of them when the length is not known)
            votes[first_line(r)] = votes.get(first_line(r), 0) + 1

    def rank(r):
        same_artist = bool(want_artist) and re.sub(r"\W+", "", (r.get("artistName") or "").lower()).startswith(want_artist[:4])
        off = off_of(r)
        return (0 if same_artist or not want_artist else 1, 0 if off <= NEAR else off, -votes.get(first_line(r), 0),
                -n_lines(r), off, 0 if r.get("syncedLyrics") else 1)

    # Every version, best first: what one person typed in may start with the chorus. 17 Dec, the 6:32 Careless
    # Whispers on LRCLIB: five begin with "Time can never mend", one with "I feel so unsure" (how the song starts).
    # The page shows the best and lets the user go through the others; texts that are the same come once.
    versions, seen = [], set()
    for r in sorted(results, key=rank):
        text = plain(r)
        key = re.sub(r"\W+", "", text.lower())
        if key in seen:
            continue
        seen.add(key)
        off = abs((r.get("duration") or 0) - duration) if duration and r.get("duration") else None
        versions.append({"lyrics": text, "artist": r.get("artistName"), "title": r.get("trackName"),
                         "album": r.get("albumName"), "duration": r.get("duration"),
                         "length_differs": round(off) if off is not None and off > NEAR else None})
        if len(versions) == MAX_VERSIONS:
            break
    best = versions[0]
    return {"found": True, "lyrics": best["lyrics"], "asked": asked, "results": len(results), "versions": versions,
            "match": {k: best[k] for k in ("artist", "title", "album", "duration")},
            "length_differs": best["length_differs"]}
