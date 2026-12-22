"""YuE2: covers (SheetSage2 reads the melody of a recording, YuE2 sings it again in a new style) and, since 16 Dec,
songs from text (YuE2 writes its own melody and chords from the style and the lyrics, cot="full" without a score).

Both live in the YuE2 folder (yue_home in settings.json) with their OWN environments and run here as subprocesses (6 Dec 2026):
ACE-Step's venv is never touched, and their versions clash (SheetSage2 wants transformers 4.45 and torch 2.8 on the
CPU, YuE2 transformers 4.57 and AMD's ROCm torch 2.9.1). Recipe and measurements: memory project_yue2_op_amd.

A cover keeps the melody (pitch, rhythm, tempo, section order). With keep_chords it also keeps the original chords
(YuE2 cot="full"); without, YuE2 writes new chords under the old melody (cot="melody", the makers' advice for a
style change). YuE2 never hears the original audio, only the score.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from typing import Callable, Optional

from .settings import SETTINGS
from .stop import Stopped

YUE_HOME = SETTINGS["yue_home"]
YUE_PY = os.path.join(YUE_HOME, "venv", "Scripts", "python.exe")
SS2_PY = os.path.join(YUE_HOME, "venv-ss2", "Scripts", "python.exe")
SS2_INFER = os.path.join(YUE_HOME, "models", "SheetSage2", "infer.py")
ABC_TOOLS = os.path.join(YUE_HOME, "YuE", "skills", "yue2-music", "scripts", "abc_tools.py")  # Apache-2.0, makers'
RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "yue_runner.py")
MAX_SECONDS = 360  # YuE2 writes at most 9000 audio tokens at 25 per second

# Presets fill the style box; the song's own tempo is added. YuE2 sings English and Mandarin only.
# 17 Dec (feedback: "die zou ik niet in de release versie willen, enkel basis voorbeelden"): French electro dub,
# psybient, goa and Belgian dance were his own taste and are now in his own My prompts; here: common genres.
PRESETS = [
    ("triphop", "Trip-hop, husky female", "English, melancholic trip-hop, breathy husky female vocal, slow half-time "
     "breakbeat, Rhodes piano, deep warm sub bass, vinyl crackle, cinematic strings, intimate and hazy"),
    ("popballad", "Pop ballad", "English, emotional pop ballad, piano and strings, soft drums, warm bass, heartfelt "
     "female vocal"),
    ("rnb", "R&B / soul", "English, smooth R&B soul, laid-back groove, warm electric piano, deep bass, tight drums, "
     "soulful male vocal with harmonies"),
    ("indierock", "Indie rock", "English, indie rock, jangly electric guitars, driving drums, melodic bass, energetic "
     "male vocal"),
    ("reggae", "Roots reggae", "English, roots reggae, one-drop drums, warm round bass, skank guitar, organ bubble, "
     "horn section, soulful male vocal"),
    ("synthwave", "Synthwave", "English, 1980s synthwave, gated reverb drums, analog synth bass, shimmering "
     "arpeggios, neon pads, dreamy male vocal"),
    ("lofi", "Lo-fi hip hop", "English, lo-fi hip hop, dusty boom bap drums, jazzy piano chords, vinyl crackle, "
     "mellow bass, soft female vocal"),
    ("folk", "Acoustic folk", "English, acoustic folk, fingerpicked guitar, warm upright bass, light percussion, "
     "intimate male vocal with harmonies"),
    ("jazz", "Jazz lounge", "English, smooth jazz lounge, brushed drums, walking upright bass, Rhodes, muted trumpet, "
     "sultry female vocal"),
    ("orchestral", "Cinematic orchestral", "English, cinematic orchestral, sweeping strings, french horns, timpani, "
     "choir, soaring female vocal"),
    ("punk", "Punk rock", "English, punk rock, distorted power chords, driving drums, energetic raw male vocal"),
    ("bossa", "Bossa nova", "English, bossa nova, nylon-string guitar, soft brushed drums, upright bass, breathy "
     "female vocal"),
    # Was a "belgian dance" prompt; without the artist's name it ended on (no artist names in a release) and
    # without its fixed 138 bpm, so the song's own tempo is added like with every other preset.
    ("eurodance", "Eurodance / 2000s trance", "English, eurodance, 2000s trance, club anthem, euphoric synth lead, "
     "driving bassline, uplifting female vocals, energetic, clean production"),
]

# One ABC token in the two-voice dialect of SheetSage2/YuE2 (same pattern as the makers' abc_tools.py).
_TOKEN = re.compile(r'"(?P<chord>[^"\n]*)"|\[K:(?P<key>[^\]\n]+)\]|'
                    r"(?P<acc>\^\^|__|\^|_|=)?(?P<note>[A-Ga-gz])(?P<oct>[,']*)(?P<duration>[0-9]*)(?P<tie>-?)")
_TAG = re.compile(r"^\s*\[[^\]\n]+\]\s*$")

ProgressFn = Callable[[str], None]


@dataclass
class ReadRequest:
    """Read the melody of a recording (SheetSage2, CPU, minutes; cached per file)."""
    audio_path: str
    source_name: str
    duration: float


@dataclass
class CoverRequest:
    """Sing a read song again in a new style (YuE2, GPU)."""
    score_id: str
    style: str
    lyrics: str
    keep_chords: bool
    seeds: list = field(default_factory=list)
    duration: float = 0.0


@dataclass
class SongRequest:
    """A new song from text (YuE2, GPU). YuE2 plans the melody and chords itself (cot="full", no score), the way its
    makers start every song (skills/yue2-music/SKILL.md, assets/prompt.json). It needs words to sing: without lyrics
    it still sings, the makers move the melody to an instrument for instrumentals (instrumental/SKILL.md)."""
    style: str
    lyrics: str
    seeds: list = field(default_factory=list)
    duration: float = 0.0              # a guess from the lyrics, only for the progress bar


def song_length_guess(lyrics: str, seconds_per_line: float) -> float:
    """Seconds of audio to expect, for the progress bar only, at most what YuE2 can write (MAX_SECONDS).
    seconds_per_line is learned (jobs rate "yue2:line_s"): it includes YuE2's own intro, breaks and outro."""
    return float(min(MAX_SECONDS, max(10.0, seconds_per_line * len(lyric_lines(lyrics)))))


def available() -> bool:
    return all(os.path.isfile(p) for p in (YUE_PY, SS2_PY, SS2_INFER, ABC_TOOLS, RUNNER))


def _env() -> dict:
    # Offline: the models are already in <yue_home>\hf; nothing needs the internet.
    return dict(os.environ, HF_HOME=os.path.join(YUE_HOME, "hf"), HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                PYTHONUTF8="1", PYTHONIOENCODING="utf-8", MIOPEN_FIND_MODE="FAST")


# ------------------------------------------------------------------------------------------------------ the score
def sections(abc: str) -> list:
    """[(name, sung notes)] per "% name" section of the Vocal voice. Tied notes count too: with them the automatic
    split matched the hand-made Green Day split exactly (6 Dec), without them one chorus line slid into the bridge."""
    out, current, voice = [], None, None
    for line in abc.splitlines():
        s = line.strip()
        if s.startswith("% "):
            current = [s[2:].strip(), 0]
            out.append(current)
        elif s.startswith("V:"):
            voice = s[2:].split()[0] if s[2:].split() else None
        elif current is not None and voice == "Vocal" and s and not re.match(r"^[A-Za-z]:", s):
            current[1] += sum(1 for m in _TOKEN.finditer(s) if m.group("note") and m.group("note") != "z")
    return [(n, c) for n, c in out]


def score_facts(abc: str) -> dict:
    q = re.search(r"^Q:\s*1/4\s*=\s*(\d+)", abc, re.M)
    k = re.search(r"^K:\s*(\S+)", abc, re.M)
    return {"bpm": int(q.group(1)) if q else None, "key": k.group(1) if k else "",
            "sections": [{"name": n, "notes": c} for n, c in sections(abc)]}


def tag_of(name: str) -> str:
    return "[" + name.title() + "]"  # as the makers' lyric_tags() (skills/yue2-music/instrumental/scripts)


# ----------------------------------------------------------------------------------------------------- the lyrics
def syllables(line: str) -> int:
    return len(re.findall(r"[aeiouy]+", line.lower())) or 1


def split_counts(notes: list, syl: list) -> list:
    """How many lines go to each sung section: lines stay in order, each section's syllables as close as possible to
    its share of the notes (least squares). Sections may stay empty."""
    k_n, l_n = len(notes), len(syl)
    if k_n == 0:
        return []
    scale = sum(syl) / max(1, sum(notes))
    target = [n * scale for n in notes]
    pre = [0]
    for s in syl:
        pre.append(pre[-1] + s)
    inf = float("inf")
    best = [[inf] * (l_n + 1) for _ in range(k_n + 1)]
    back = [[0] * (l_n + 1) for _ in range(k_n + 1)]
    best[0][0] = 0.0
    for k in range(1, k_n + 1):
        for i in range(l_n + 1):
            for j in range(i + 1):
                if best[k - 1][j] < inf:
                    c = best[k - 1][j] + (pre[i] - pre[j] - target[k - 1]) ** 2
                    if c < best[k][i]:
                        best[k][i], back[k][i] = c, j
    counts, i = [], l_n
    for k in range(k_n, 0, -1):
        j = back[k][i]
        counts.append(i - j)
        i = j
    return counts[::-1]


def lyric_lines(lyrics: str) -> list:
    """The sung lines, without the user's own [tags] and empty lines."""
    return [s.strip() for s in (lyrics or "").splitlines() if s.strip() and not _TAG.match(s)]


def fit_lyrics(abc: str, lyrics: str) -> str:
    """The lyrics laid over the score: one tag per section in the score's order (instrumental ones too, empty), the
    user's lines in their own order spread over the sung sections."""
    secs = sections(abc)
    lines = lyric_lines(lyrics)
    sung = [i for i, (_, c) in enumerate(secs) if c > 0]
    counts = split_counts([secs[i][1] for i in sung], [syllables(x) for x in lines])
    per = {i: [] for i in range(len(secs))}
    pos = 0
    for i, n in zip(sung, counts):
        per[i], pos = lines[pos:pos + n], pos + n
    return "\n\n".join(tag_of(name) + "".join("\n" + x for x in per[i]) for i, (name, _) in enumerate(secs)) + "\n"


def lyrics_fit_score(abc: str, lyrics: str) -> bool:
    tags = [t.strip() for t in (lyrics or "").splitlines() if _TAG.match(t)]
    return tags == [tag_of(n) for n, _ in sections(abc)]


def build_style(style: str, bpm: Optional[int]) -> str:
    """The song's tempo goes into the style, as the makers advise; unless the user already wrote one."""
    style = (style or "").strip().rstrip(",")
    if bpm and not re.search(r"\b\d{2,3}\s*bpm\b", style, re.I):
        style = f"{style}, {bpm} BPM" if style else f"{bpm} BPM"
    return style


# ------------------------------------------------------------------------------------------------- the subprocesses
def _run(cmd: list, progress: Optional[ProgressFn], label_of: Callable[[str], Optional[str]], timeout: int,
         stop: Optional[threading.Event] = None) -> list:
    """Run a subprocess, turn its output lines into progress labels, return all lines. Raises with the last lines.
    stop (M2): when set, the process is ended at once (YuE2 prints nothing for minutes while it writes, so waiting
    for its next line would be too late) and Stopped is raised."""
    lines, buf = [], ""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=_env(),
                            text=True, encoding="utf-8", errors="replace")
    if stop is not None:
        def watch():
            while proc.poll() is None:
                if stop.wait(0.3):
                    proc.kill()
                    return
        threading.Thread(target=watch, name="yue-stop", daemon=True).start()
    try:
        for chunk in iter(lambda: proc.stdout.read(256), ""):
            buf += chunk
            parts = re.split(r"[\r\n]", buf)
            buf = parts.pop()
            for p in parts:
                if p.strip():
                    lines.append(p)
                    label = label_of(p)
                    if label and progress:
                        progress(label)
        proc.wait(timeout=timeout)
    except BaseException:
        proc.kill()
        raise
    if buf.strip():
        lines.append(buf)
    if stop is not None and stop.is_set():
        raise Stopped()
    if proc.returncode != 0:
        raise RuntimeError("\n".join(lines[-12:]) or f"exit code {proc.returncode}")
    return lines


def score_id_of(audio_path: str) -> str:
    return hashlib.sha1(os.path.abspath(audio_path).lower().encode("utf-8")).hexdigest()[:16]


def is_read(audio_path: str, scores_root: str) -> bool:
    return os.path.isfile(os.path.join(scores_root, score_id_of(audio_path), "info.json"))


def read_song(audio_path: str, scores_root: str, source_name: str, duration: float,
              progress: Optional[ProgressFn] = None, stop: Optional[threading.Event] = None) -> dict:
    """Score of a recording, cached per audio file in <library>/_scores/<id>/ (reading takes minutes on the CPU)."""
    sid = score_id_of(audio_path)
    folder = os.path.join(scores_root, sid)
    info_path = os.path.join(folder, "info.json")
    if os.path.isfile(info_path):
        with open(info_path, encoding="utf-8") as f:
            return json.load(f)
    os.makedirs(scores_root, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="read_", dir=scores_root)
    try:
        if progress:
            progress("Reading the melody")
        _run([SS2_PY, SS2_INFER, audio_path, "--output", os.path.join(tmp, "sheetsage"), "--local-files-only"],
             progress, lambda line: None, timeout=3600, stop=stop)
        full = os.path.join(tmp, "sheetsage", "score.abc")
        if not os.path.isfile(full):
            raise RuntimeError("SheetSage2 did not write a score")
        shutil.copyfile(full, os.path.join(tmp, "score_full.abc"))
        _run([YUE_PY, ABC_TOOLS, "strip-chords", full, os.path.join(tmp, "score_melody.abc")], None,
             lambda line: None, timeout=300)
        with open(full, encoding="utf-8") as f:
            abc = f.read()
        info = dict(score_facts(abc), score_id=sid, source=source_name, duration=round(duration, 2))
        with open(os.path.join(tmp, "info.json"), "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False, indent=1)
        if os.path.isdir(folder):
            shutil.rmtree(folder, ignore_errors=True)
        os.rename(tmp, folder)
        return info
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def score_path(scores_root: str, score_id: str, keep_chords: bool) -> str:
    if not re.fullmatch(r"[0-9a-f]{16}", score_id or ""):
        raise KeyError(score_id)
    p = os.path.join(scores_root, score_id, "score_full.abc" if keep_chords else "score_melody.abc")
    if not os.path.isfile(p):
        raise KeyError(score_id)
    return p


def score_info(scores_root: str, score_id: str) -> dict:
    score_path(scores_root, score_id, False)  # validates the id
    with open(os.path.join(scores_root, score_id, "info.json"), encoding="utf-8") as f:
        return json.load(f)


_YUE_STAGES = (("Generating song", "Writing the cover"), ("Synthesizing audio", "Synthesizing"),
               ("Decoding audio", "Decoding the cover"), ("Loading model", "Loading YuE2"),
               ("Verifying model files", "Loading YuE2"))


def _yue_label(line: str) -> Optional[str]:
    if "[YuE2] Starting" not in line:
        return None
    for key, label in _YUE_STAGES:
        if key in line:
            return label
    return None


def _song_label(line: str) -> Optional[str]:
    """Same steps as a cover, but it is not a cover."""
    label = _yue_label(line)
    return {"Writing the cover": "Writing the song", "Decoding the cover": "Decoding the song"}.get(label, label)


def _render(request: dict, abc_path: Optional[str], seeds: list, out_dir: str, progress: Optional[ProgressFn],
            label_of: Callable[[str], Optional[str]], stop: Optional[threading.Event] = None) -> list:
    """One YuE2 process for all versions (the model loads once). Returns [{"path", "seed", "seconds", ...}]."""
    os.makedirs(out_dir, exist_ok=True)
    req_path = os.path.join(out_dir, "request.json")
    with open(req_path, "w", encoding="utf-8") as f:
        json.dump(request, f, ensure_ascii=False)
    if progress:
        progress("Loading YuE2")
    cmd = [YUE_PY, RUNNER, "--request", req_path, "--out", out_dir,
           "--seeds", ",".join(str(int(s)) for s in seeds), "--cache", os.path.join(YUE_HOME, "hf")]
    if abc_path:
        cmd += ["--abc", abc_path]
    lines = _run(cmd, progress, label_of, timeout=4 * 3600, stop=stop)
    done = [json.loads(x.split("[runner] done ", 1)[1]) for x in lines if "[runner] done " in x]
    if not done:
        raise RuntimeError("YuE2 made no version:\n" + "\n".join(lines[-12:]))
    return done


def make_cover(abc_path: str, style: str, lyrics: str, keep_chords: bool, seeds: list, out_dir: str,
               progress: Optional[ProgressFn] = None, stop: Optional[threading.Event] = None) -> list:
    """Sing a read song again: the score fixes the melody (and with keep_chords the chords)."""
    request = {"style": style, "lyrics": lyrics, "cot": "full" if keep_chords else "melody"}
    return _render(request, abc_path, seeds, out_dir, progress, _yue_label, stop)


def make_song(style: str, lyrics: str, seeds: list, out_dir: str, progress: Optional[ProgressFn] = None,
              stop: Optional[threading.Event] = None) -> list:
    """A new song: no score, YuE2 writes melody and chords itself first."""
    return _render({"style": style, "lyrics": lyrics, "cot": "full"}, None, seeds, out_dir, progress, _song_label,
                   stop)
