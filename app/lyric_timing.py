"""When every word of a song is sung: the lyric timing behind the lyric video (LRC module L1, 21 Dec 2026).

ACE-Step can read it from its own music model: its cross-attention says which word it is looking at in each frame
(handler.get_lyric_timestamp, cross-attention + DTW). Measured 20-21 Dec on six songs (ACE and YuE2) against Whisper
large-v3 (proeven/lrc/, docs/NACHT-2026-12-21.md), and two things were repaired here:

1. A line break pulled the attention in the intro. Every token that is not sung (line breaks, punctuation, [Verse]
   lines) now gets the floor value of the matrix, so only words steer the alignment.
2. ACE's DTW must start in frame 0 and end in the last frame. With an instrumental intro the first words then sat on
   0:00, or the first word stretched over the whole intro. Here the start and the end are free: skipping a frame
   before the first word or after the last costs just under the floor value.

Result ("ACE improved", chosen 21 Dec after listening: good enough): the median word sits 0.13-0.26 s
from Whisper's, the intro no longer collapses. The error is per word, not one shift for the whole song, so the editor
(L2) is the safety net. Snapping to onsets and wav2vec2 forced alignment were tried and were not better.

This module only does arithmetic on the matrix and writes the files: app/engine.py gets the matrix from ACE-Step.
"""
import datetime as _dt
import json
import math
import os
import re
import unicodedata
from typing import Callable, Optional

import numpy as np

from . import fileutil

WORDS_FILE = "words.json"
AUTO_FILE = "words.auto.json"  # L2: the editor keeps what the model found here, words.json is the edited one
VERSION = 1
SKIP_SHARE = 0.01  # skip price = floor - 1 % of (floor - best cost): measured 20 Dec as variant "woorden_skip"
TAG = re.compile(r"^\s*\[([^\]]*)\]\s*$")
_WORD_CHAR = re.compile(r"[^\W_]")  # a letter or a digit of any script


def _is_cjk(ch: str) -> bool:
    """Chinese and Japanese are written without spaces: every token is a word of its own (the tokenizer already joins
    a few characters into one, "月亮"). Korean has spaces between its words, so it goes by the spaces."""
    if not ch:
        return False
    name = unicodedata.name(ch[0], "")
    return name.startswith(("CJK", "HIRAGANA", "KATAKANA"))


# ------------------------------------------------------------------ the tokens
def decode_tokens(token_ids: list, decode: Callable[[list], str]) -> list:
    """The text each token adds, from decoding the growing sequence. A character split over two byte tokens decodes
    as "�" until its last byte arrives: that half is left out (""), and the token that completes it gets the whole
    character. ACE-Step's own _decode_tokens_incrementally kept the "�" there, so "café" became "caf�"."""
    out, prev = [], ""
    for i in range(len(token_ids)):
        cur = decode(list(token_ids[:i + 1])).rstrip("�")
        if cur.startswith(prev):
            out.append(cur[len(prev):])
            prev = cur
        else:  # the tokenizer changed its mind about earlier text: count it from here
            out.append("")
            prev = cur
    return out


def _token_lines(texts: list) -> list:
    """Token indices per line: a line ends with the token that holds a line break."""
    lines, cur = [], []
    for k, txt in enumerate(texts):
        cur.append(k)
        if "\n" in txt:
            lines.append(cur)
            cur = []
    if cur:
        lines.append(cur)
    return lines


def words_only(calc: np.ndarray, texts: list) -> np.ndarray:
    """The rows of tokens that are not sung (line breaks, punctuation, a [Verse] line) set to the floor of the matrix,
    so only words steer the alignment (20 Dec: a line break took all the attention of the intro)."""
    c = np.array(calc, dtype=np.float64, copy=True)
    floor = float(np.median(calc))
    for line in _token_lines(texts):
        is_tag = bool(TAG.match("".join(texts[k] for k in line)))
        for k in line:
            if is_tag or not _WORD_CHAR.search(texts[k]):
                c[k, :] = floor
    return c


# ------------------------------------------------------------------ DTW with a free start and end
def _dtw_py(x: np.ndarray, skip: float, free: bool):
    """x: cost [N tokens, M frames]. free: the frames before the first and after the last token cost `skip` each."""
    n, m = x.shape
    cost = np.full((n + 1, m + 1), np.inf)
    trace = np.full((n + 1, m + 1), -1, dtype=np.int8)
    cost[0, 0] = 0.0
    if free:
        for j in range(m + 1):
            cost[0, j] = j * skip
    for j in range(1, m + 1):
        for i in range(1, n + 1):
            a, b, c = cost[i - 1, j - 1], cost[i - 1, j], cost[i, j - 1]
            if a < b and a < c:
                best, t = a, 0
            elif b < a and b < c:
                best, t = b, 1
            else:
                best, t = c, 2
            cost[i, j] = x[i - 1, j - 1] + best
            trace[i, j] = t
    i, j = n, m
    if free:
        best_j, best = m, np.inf
        for jj in range(1, m + 1):
            v = cost[n, jj] + (m - jj) * skip
            if v < best:
                best, best_j = v, jj
        j = best_j
    ti = np.empty(n + m, dtype=np.int64)
    tj = np.empty(n + m, dtype=np.int64)
    k = 0
    while i > 0 and j > 0:
        ti[k], tj[k] = i - 1, j - 1
        k += 1
        t = trace[i, j]
        if t == 0:
            i, j = i - 1, j - 1
        elif t == 1:
            i -= 1
        else:
            j -= 1
    return ti[:k][::-1].copy(), tj[:k][::-1].copy()


try:  # ACE-Step needs numba itself (its own DTW): 1000x faster than the loop in plain Python (a song: ~0.1 s)
    import numba
    _dtw = numba.njit(cache=False)(_dtw_py)
except ImportError:  # pragma: no cover  (another Python without numba: slower, same answer)
    _dtw = _dtw_py


def dtw(x: np.ndarray, skip: Optional[float] = None):
    """(token index, frame index) along the cheapest path. skip None = ACE-Step's own DTW (start in frame 0, end in
    the last frame); a number = free start and end, each skipped frame costs that much."""
    x = np.ascontiguousarray(x, dtype=np.float64)
    return _dtw(x, 0.0 if skip is None else float(skip), skip is not None)


def skip_price(calc: np.ndarray, share: float = SKIP_SHARE) -> float:
    """Just under the floor: skipping a frame is cheaper than a word on a frame where nobody sings, dearer than a word
    on a frame that looks at it."""
    x = -np.asarray(calc, dtype=np.float64)
    floor = float(np.median(x))
    return floor - share * (floor - float(x.min()))


def token_times(calc: np.ndarray, duration: float, skip: Optional[float]) -> list:
    """(start, end) in seconds per token. A token the path never visits gets the end of the one before it."""
    ti, tj = dtw(-np.asarray(calc, dtype=np.float64), skip)
    return _times(ti, tj, calc.shape[0], float(duration) / calc.shape[1])


def _times(ti, tj, n: int, spf: float) -> list:
    """A token lasts from its first frame to the END of its last one (21 Dec: ending at the start of the last frame
    gave a token of one frame no length at all, and the editor could not take hold of such a word)."""
    out, last = [], 0.0
    for k in range(n):
        frames = tj[ti == k]
        if frames.size:
            s, e = frames[0] * spf, (frames[-1] + 1) * spf
        else:
            s = e = last
        out.append((float(s), float(max(e, s))))
        last = out[-1][1]
    return out


# A line is "found" when the model looked at most of its words where the path puts them. Measured 21 Dec against
# Whisper on 7 songs (6 short ones of the trial night, and the YuE2 cover of Careless Whisper, 6 min, which sings
# other words than its lyrics from the second verse on): every line that is sung scored 0.75 or more (one 0.62),
# every line that is not sung 0.5 or less (most of them 0). A line that is not found has no real place in the song:
# its words are spread evenly over the gap between the found lines around it, and the editor marks it.
SEEN = 0.05     # a token is seen when the attention on its path rises 5 % above the floor (of the strong part)
FOUND = 0.55    # share of a line's word tokens that must be seen


def _seen(calc: np.ndarray, ti, tj) -> list:
    floor = float(np.median(calc))
    strong = calc[calc > floor]
    top = float(np.percentile(strong, 90)) if strong.size else floor + 1.0
    span = max(top - floor, 1e-9)
    out = []
    for k in range(calc.shape[0]):
        frames = tj[ti == k]
        out.append(bool(frames.size) and (float(calc[k, frames].max()) - floor) / span > SEEN)
    return out


def spread_lost(lines: list, duration: float) -> list:
    """The lines that were not found, evenly over the time between the found lines around them (a run of them at the
    start: from 0; at the end: to the end of the song). Their words then each get the same share of that time."""
    i = 0
    while i < len(lines):
        if lines[i].get("found", 1.0) >= FOUND:
            i += 1
            continue
        j = i
        while j < len(lines) and lines[j].get("found", 1.0) < FOUND:
            j += 1
        a = lines[i - 1]["end"] if i > 0 else 0.0
        b = lines[j]["start"] if j < len(lines) else float(duration)
        words = [w for ln in lines[i:j] for w in ln["words"]]
        if words and b > a:
            step = (b - a) / len(words)
            for n, w in enumerate(words):
                w["start"], w["end"] = round(a + n * step, 3), round(a + (n + 0.9) * step, 3)
            for ln in lines[i:j]:
                ln["start"], ln["end"] = ln["words"][0]["start"], ln["words"][-1]["end"]
        i = j
    return lines


# ------------------------------------------------------------------ tokens -> lines and words
def to_lines(texts: list, times: list, seen: Optional[list] = None) -> list:
    """Lines with their section ([Verse] etc.) and words. A word starts at a token that begins with a space or a line
    break (or a character of a script without spaces); a [tag] line only names the section of the lines after it.
    seen (one bool per token): the line also gets "found", the share of its word tokens the model saw there."""
    lines, section = [], ""
    for idx in _token_lines(texts):
        text = "".join(texts[k] for k in idx).strip()
        tag = TAG.match(text)
        if tag:
            section = tag.group(1).strip()
            continue
        words, cur = [], None
        for k in idx:
            txt = texts[k]
            s, e = times[k]
            if txt == "":  # half a character: the next token completes it
                continue
            if not txt.strip():
                cur = None
                continue
            core = txt.strip()
            starts = cur is None or txt[:1].isspace() or _is_cjk(core[:1]) or (cur and _is_cjk(cur["w"][-1:]))
            if starts:
                cur = {"w": core, "start": s, "end": e}
                words.append(cur)
            else:
                cur["w"] += core
                cur["end"] = e
        words = [w for w in words if not TAG.match(w["w"]) and _WORD_CHAR.search(w["w"])]
        if not words:
            continue
        for w in words:
            w["start"], w["end"] = round(w["start"], 3), round(max(w["end"], w["start"]), 3)
        line = {"text": text, "section": section, "start": words[0]["start"], "end": words[-1]["end"], "words": words}
        if seen is not None:
            sung = [seen[k] for k in idx if _WORD_CHAR.search(texts[k])]
            line["found"] = round(sum(sung) / len(sung), 2) if sung else 0.0
        lines.append(line)
    return lines


def align(calc: np.ndarray, texts: list, duration: float) -> list:
    """ACE improved: only words steer, free start and end. Returns lines (see to_lines), each with "found"; the lines
    that were not found are spread over the gaps (spread_lost)."""
    calc = np.asarray(calc, dtype=np.float64)
    if calc.ndim != 2 or calc.shape[0] != len(texts) or calc.shape[1] < 2:
        raise ValueError(f"attention matrix {calc.shape} does not fit {len(texts)} tokens")
    ti, tj = dtw(-words_only(calc, texts), skip_price(calc))
    times = _times(ti, tj, calc.shape[0], float(duration) / calc.shape[1])
    # Order: tidy words first (the usual word length is measured without overlap), then the first words, and only then
    # the lost lines: they fill the gap up to where the next found line really starts.
    lines = first_words(tidy(to_lines(texts, times, _seen(calc, ti, tj)), duration))
    return tidy(spread_lost(lines, duration), duration)


# Feedback, 21 Dec: "bijna elke line start op zo een 'bar' terwijl de zang meestal pas zit vlak voor het 2de woord". The
# first word of a line swallows the pause before it. Measured against the vocal stem (demucs, 40 line starts on the
# 6 trial songs; Whisper turned out to be no yardstick here, it swallows the pause too: its first words last 0.9 s
# against 0.5): the DTW start was 1.08 s off (20 % within 0.3 s); "the second word's start minus 0.8 x the song's
# usual word length" is 0.16 s off (85 % within 0.3 s). 0.6-1.0 all scored 70-85 %; 0.8 was best.
FIRST_WORD = 0.8


def first_words(lines: list) -> list:
    """The first word of a found line starts at most FIRST_WORD usual word lengths before the second word. It only
    ever moves later. Lines of one word, and lines that were not found, stay as they are."""
    found = [ln for ln in lines if ln.get("found", 1.0) >= FOUND]
    lengths = [w["end"] - w["start"] for ln in found for w in ln["words"][1:]]
    if not lengths:
        return lines
    usual = float(np.median(lengths))
    for ln in found:
        ws = ln["words"]
        if len(ws) < 2:
            continue
        start = ws[1]["start"] - FIRST_WORD * usual
        if start > ws[0]["start"]:
            ws[0]["start"] = round(start, 3)
            ln["start"] = ws[0]["start"]
    return lines


MIN_WORD = 0.02  # the same as the editor's (web/lyric-editor.js): it then finds nothing to correct


def tidy(lines: list, duration: float) -> list:
    """Every word starts after the one before it, lasts at least MIN_WORD and ends before the next one starts. Two
    tokens on one frame used to give a word of no length, or one that ran into the next (in the LRC and SRT too)."""
    words = [w for ln in lines for w in ln["words"]]
    for k, w in enumerate(words):
        if k and w["start"] < words[k - 1]["start"] + MIN_WORD:
            w["start"] = words[k - 1]["start"] + MIN_WORD
        w["start"] = min(max(0.0, w["start"]), float(duration))
        w["end"] = max(w["end"], w["start"] + MIN_WORD)
    for k in range(len(words) - 1):
        if words[k]["end"] > words[k + 1]["start"]:
            words[k]["end"] = max(words[k]["start"] + MIN_WORD / 2, words[k + 1]["start"])
    for w in words:
        w["start"], w["end"] = round(w["start"], 3), round(w["end"], 3)
    for ln in lines:
        ln["start"], ln["end"] = ln["words"][0]["start"], ln["words"][-1]["end"]
    return lines


def lost(doc: dict) -> int:
    """How many lines the model did not find in the song (and nobody placed by hand since)."""
    return sum(1 for ln in doc.get("lines") or [] if ln.get("found", 1.0) < FOUND and not ln.get("placed"))


def document(lines: list, duration: float, how: str, model: str = "", language: str = "", seconds: float = 0.0) -> dict:
    """What words.json holds. how: "create" (worked out while the song was made) or "after" (Time the lyrics)."""
    return {"v": VERSION, "how": how, "model": model, "language": language, "duration": round(float(duration), 3),
            "made": _dt.datetime.now().isoformat(timespec="seconds"), "seconds": round(float(seconds), 2),
            "lines": lines}


def summary(doc: dict) -> dict:
    """The few facts the library card needs (kept in meta.json; the words stay in their own file)."""
    out = {"v": doc.get("v", VERSION), "how": doc.get("how", ""), "made": doc.get("made", ""),
           "lines": len(doc.get("lines") or []), "words": sum(len(ln.get("words") or []) for ln in doc.get("lines") or [])}
    if doc.get("edited"):
        out["edited"] = doc["edited"]
    n = lost(doc)
    if n:
        out["lost"] = n
    return out


# ------------------------------------------------------------------ the editor (LRC module L2)
SHOW_EARLY = 0.07   # "Show words early", seconds: Kinetix's tip (a word on screen ~2 frames before it is sung)
MAX_EARLY = 0.5
MAX_WORDS = 5000
# Said with 409: the page asks first ("Time again" replaces what was changed by hand), the route and Retry alike
EDITED_BY_HAND = "You changed this song's timing by hand. Timing it again replaces your changes."
TIMED_AGAIN = "These lyrics were timed again since you opened them. Open the timing again to see the new one."


class TimedAgain(Exception):
    """CODE 1.2: an edit made on an older timing ("made" differs): words.json was timed again since the editor opened
    it, and the old times must not be written over the new ones. The page opens the timing again (409)."""


def apply_times(doc: dict, times: list, show_early: Optional[float] = None, placed=None) -> dict:
    """An edit from the timing editor: a new (start, end) for every word, in the order of the words, and "Show words
    early". The words themselves never change here, only when they are sung. placed: ALL the lines a person moved or
    tapped, also in earlier sessions (they stop counting as "not found"); a line not in it is not placed (CODE 1.3:
    Undo takes a placing back). None (a page from before) leaves the flags as they are. ValueError, in plain words, when
    the edit does not fit this song (another timing came in meanwhile, a word before the one before it, past the end)."""
    keep = placed is None
    placed = set() if keep else {int(i) for i in placed}
    lines = doc.get("lines") or []
    count = sum(len(ln.get("words") or []) for ln in lines)
    if not isinstance(times, list) or len(times) != count:
        raise ValueError("This edit does not fit the song's words any more (were the lyrics timed again meanwhile?). "
                         "Close the editor and open it again.")
    limit = float(doc.get("duration") or 0) + 1.0
    k, last_start, out = 0, 0.0, []
    for ln in lines:
        words = []
        for w in ln["words"]:
            pair = times[k]
            k += 1
            try:
                s, e = float(pair[0]), float(pair[1])
            except (TypeError, ValueError, IndexError):
                raise ValueError(f"The time of “{w['w']}” is not a number.")
            if not (math.isfinite(s) and math.isfinite(e)) or s < 0 or e < s or (limit > 1 and e > limit):
                raise ValueError(f"“{w['w']}” would end before it starts, or lie outside the song.")
            if s < last_start - 0.0005:
                raise ValueError(f"“{w['w']}” would start before the word before it.")
            last_start = s
            words.append(dict(w, start=round(s, 3), end=round(e, 3)))
        new_line = dict(ln, words=words, start=words[0]["start"], end=words[-1]["end"])
        if len(out) in placed:  # a person put this line where it is: it no longer counts as "not found"
            new_line["placed"] = True
        elif not keep:  # placed and then undone: "not found" again, so it stays out of the video
            new_line.pop("placed", None)
        out.append(new_line)
    new = dict(doc, lines=out, edited=_dt.datetime.now().isoformat(timespec="seconds"))
    if show_early is not None:
        se = float(show_early)
        if not (math.isfinite(se) and 0 <= se <= MAX_EARLY):
            raise ValueError(f"Show words early: between 0 and {MAX_EARLY} seconds.")
        new["show_early"] = round(se, 3)
    return new


def save_edit(folder: str, doc: dict) -> None:
    """Only words.json: words.auto.json keeps what the model found ("Back to the model's timing")."""
    fileutil.write_json(os.path.join(folder, WORDS_FILE), doc)


def load_auto(folder: str) -> Optional[dict]:
    try:
        with open(os.path.join(folder, AUTO_FILE), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and isinstance(doc.get("lines"), list) else None


# ------------------------------------------------------------------ files
def save(folder: str, doc: dict) -> None:
    """words.json (atomic), and the same as words.auto.json: what the model found, so the editor (L2) can always go
    back to it. L2 writes only words.json; timing a song again must then ask before it replaces the edited one."""
    fileutil.write_json(os.path.join(folder, WORDS_FILE), doc)
    fileutil.write_json(os.path.join(folder, AUTO_FILE), doc)


def load(folder: str) -> Optional[dict]:
    try:
        with open(os.path.join(folder, WORDS_FILE), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and isinstance(doc.get("lines"), list) else None


def _clock(t: float, sep: str = ".", hundredths: bool = True) -> str:
    """mm:ss.xx (LRC) or hh:mm:ss,mmm (SRT, hundredths=False)."""
    t = max(0.0, float(t))
    if hundredths:
        cs = int(round(t * 100))
        return f"{cs // 6000:02d}:{(cs // 100) % 60:02d}{sep}{cs % 100:02d}"
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{(ms // 60000) % 60:02d}:{(ms // 1000) % 60:02d}{sep}{ms % 1000:03d}"


def _head(title: str, artist: str, doc: dict) -> list:
    out = []
    if title:
        out.append(f"[ti:{title}]")
    if artist:
        out.append(f"[ar:{artist}]")
    if doc.get("duration"):
        d = int(round(doc["duration"]))
        out.append(f"[length:{d // 60:02d}:{d % 60:02d}]")
    out.append("[re:Biniru Music Lab]")
    return out


def to_lrc(doc: dict, title: str = "", artist: str = "") -> str:
    """One time per line: what most music players show."""
    rows = _head(title, artist, doc)
    rows += [f"[{_clock(ln['start'])}]{' '.join(w['w'] for w in ln['words'])}" for ln in doc.get("lines") or []]
    return "\n".join(rows) + "\n"


def to_enhanced_lrc(doc: dict, title: str = "", artist: str = "") -> str:
    """A time per word (<mm:ss.xx>), the karaoke form. The line ends with the end of its last word."""
    rows = _head(title, artist, doc)
    for ln in doc.get("lines") or []:
        words = " ".join(f"<{_clock(w['start'])}>{w['w']}" for w in ln["words"])
        rows.append(f"[{_clock(ln['start'])}]{words} <{_clock(ln['end'])}>")
    return "\n".join(rows) + "\n"


SRT_MIN_SECONDS = 0.8  # a subtitle shorter than this flashes by: it stays up longer if the next line allows it


def to_srt(doc: dict) -> str:
    """Subtitles, one block per line, for video editors and YouTube."""
    lines = doc.get("lines") or []
    blocks = []
    for i, ln in enumerate(lines):
        start, end = float(ln["start"]), float(ln["end"])
        nxt = float(lines[i + 1]["start"]) if i + 1 < len(lines) else None
        end = max(end, start + SRT_MIN_SECONDS)
        if nxt is not None:
            end = min(end, max(nxt - 0.01, start + 0.01))
        text = " ".join(w["w"] for w in ln["words"])
        blocks.append(f"{i + 1}\n{_clock(start, ',', False)} --> {_clock(end, ',', False)}\n{text}\n")
    return "\n".join(blocks)


FORMATS = {"lrc": ("lrc", "text/plain"), "elrc": ("lrc", "text/plain"), "srt": ("srt", "application/x-subrip"),
           "json": ("json", "application/json")}


def render(doc: dict, fmt: str, title: str = "", artist: str = "") -> str:
    if fmt == "lrc":
        return to_lrc(doc, title, artist)
    if fmt == "elrc":
        return to_enhanced_lrc(doc, title, artist)
    if fmt == "srt":
        return to_srt(doc)
    if fmt == "json":
        return json.dumps(doc, ensure_ascii=False, indent=1)
    raise ValueError(f"unknown format {fmt}")
