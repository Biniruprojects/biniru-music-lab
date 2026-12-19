"""Audio tools (bouwplan M7, 17 Dec 2026): measure a song and make an edited copy of it.

Measure: length, sample rate, channels, file size, loudness (LUFS, ITU-R BS.1770-4), sample peak, tempo (BPM),
key, and silences. Edit: trim, fade in/out, bring to a loudness, and write WAV, FLAC or MP3.

Everything here is our own code on numpy + scipy (+ ffmpeg for MP3): librosa and pyloudnorm are not in the studio's
Python, and the ACE-Step folder is never touched. Tempo and key are ESTIMATES (shown with "≈"); the tests check them
against known signals and the loudness against ffmpeg's own meter.
"""
import hashlib
import math
import os
import shutil
import subprocess
import time
import uuid
from typing import Optional

import numpy as np
import soundfile as sf
from scipy import signal

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
# Krumhansl-Kessler key profiles (the same method as the explainer channel's keur_bed.py)
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
ANALYSIS_VERSION = 1
PEAK_CEILING_DB = -1.0          # normalising never pushes the sample peak above this
SILENCE_DB = -50.0              # quieter than this (RMS over 50 ms) counts as silence
MIN_GAP = 1.5                   # a silence inside the song is reported from this many seconds
FORMATS = ("wav", "wav24", "flac", "mp3")
EXT = {"wav": "wav", "wav24": "wav", "flac": "flac", "mp3": "mp3"}
# 17 Dec (feedback: "als ik dit 5 keer na elkaar doe en elke keer word er een file gemaakt?"): the render cache keeps at
# most 10 files, none older than a day, and is emptied when the studio starts.
CACHE_KEEP = 10
CACHE_AGE_S = 86400


def _ffmpeg() -> str:
    return shutil.which("ffmpeg") or "ffmpeg"


def read(path: str, start: float = 0.0, end: Optional[float] = None):
    """(samples × channels float32, sample rate) of [start, end) in seconds."""
    info = sf.info(path)
    sr = info.samplerate
    a = max(0, int(round(start * sr)))
    b = info.frames if end is None else min(info.frames, int(round(end * sr)))
    x, _ = sf.read(path, dtype="float32", always_2d=True, start=a, stop=max(a, b))
    return x, sr


# ---------------------------------------------------------------------------------------------- loudness (BS.1770-4)
def _k_filters(sr: int):
    """The two K-weighting stages (high shelf +4 dB around 1.5 kHz, high pass at 38 Hz) for any sample rate."""
    g, q, fc = 4.0, 1 / math.sqrt(2), 1500.0
    a = 10 ** (g / 40)
    w0 = 2 * math.pi * fc / sr
    al = math.sin(w0) / (2 * q)
    c, s = math.cos(w0), 2 * math.sqrt(a) * al
    shelf = (np.array([a * ((a + 1) + (a - 1) * c + s), -2 * a * ((a - 1) + (a + 1) * c), a * ((a + 1) + (a - 1) * c - s)]),
             np.array([(a + 1) - (a - 1) * c + s, 2 * ((a - 1) - (a + 1) * c), (a + 1) - (a - 1) * c - s]))
    q, fc = 0.5, 38.0
    w0 = 2 * math.pi * fc / sr
    al = math.sin(w0) / (2 * q)
    c = math.cos(w0)
    hp = (np.array([(1 + c) / 2, -(1 + c), (1 + c) / 2]), np.array([1 + al, -2 * c, 1 - al]))
    return shelf, hp


def loudness(x: np.ndarray, sr: int) -> float:
    """Integrated loudness in LUFS (BS.1770-4: K-weighting, 400 ms blocks with 75 % overlap, gates at -70 LUFS and
    10 LU below the ungated mean). -inf for silence or anything shorter than one block."""
    (b1, a1), (b2, a2) = _k_filters(sr)
    y = signal.lfilter(b2, a2, signal.lfilter(b1, a1, x.astype(np.float64), axis=0), axis=0)
    block, step = int(round(0.4 * sr)), int(round(0.1 * sr))
    if len(y) < block:
        return float("-inf")
    sq = np.concatenate([np.zeros((1, y.shape[1])), np.cumsum(y * y, axis=0)])
    starts = np.arange(0, len(y) - block + 1, step)
    z = (sq[starts + block] - sq[starts]) / block               # mean square per block and channel
    power = z.sum(axis=1)                                       # channel weight 1 for left/right (and mono)
    with np.errstate(divide="ignore"):
        lk = -0.691 + 10 * np.log10(power)
    keep = lk > -70.0
    if not keep.any():
        return float("-inf")
    rel = -0.691 + 10 * math.log10(power[keep].mean()) - 10.0
    keep &= lk > rel
    return float(-0.691 + 10 * math.log10(power[keep].mean()))


def peak_db(x: np.ndarray) -> float:
    p = float(np.abs(x).max()) if x.size else 0.0
    return 20 * math.log10(p) if p > 0 else float("-inf")


# ---------------------------------------------------------------------------------------------- tempo and key
def _mono22(x: np.ndarray, sr: int):
    mono = x.mean(axis=1)
    if sr != 22050:
        g = math.gcd(sr, 22050)
        mono = signal.resample_poly(mono, 22050 // g, sr // g)
    return mono.astype(np.float32), 22050


def _stft_mag(y: np.ndarray, n_fft: int, hop: int) -> np.ndarray:
    if len(y) < n_fft:
        y = np.pad(y, (0, n_fft - len(y)))
    frames = np.lib.stride_tricks.sliding_window_view(y, n_fft)[::hop]
    return np.abs(np.fft.rfft(frames * np.hanning(n_fft), axis=1))      # frames × bins


def tempo(x: np.ndarray, sr: int) -> Optional[float]:
    """Beats per minute, estimated: spectral-flux onset strength, autocorrelated over 60-200 BPM with a soft
    preference around 120 (where most music sits). None when there is no pulse to speak of."""
    y, r = _mono22(x, sr)
    hop = 256
    mag = _stft_mag(y, 1024, hop)
    log = np.log1p(100 * mag)
    flux = np.maximum(0, np.diff(log, axis=0)).sum(axis=1)
    if flux.size < 64 or flux.std() == 0:
        return None
    flux = flux - np.convolve(flux, np.ones(16) / 16, mode="same")   # local average out
    flux = np.maximum(flux, 0)
    flux -= flux.mean()
    fps = r / hop
    ac = np.correlate(flux, flux, mode="full")[len(flux) - 1:]
    if ac[0] <= 0:
        return None
    ac = ac / ac[0]
    lags = np.arange(len(ac))
    lo, hi = int(fps * 60 / 200), int(fps * 60 / 60) + 1
    if hi >= len(ac):
        return None
    bpm_of = lambda lag: 60 * fps / lag
    cand = lags[lo:hi]
    weight = np.exp(-0.5 * (np.log2(bpm_of(cand) / 120.0) / 0.9) ** 2)
    score = ac[lo:hi] * weight
    i = int(np.argmax(score))
    if ac[lo + i] < 0.05:
        return None
    # parabolic interpolation around the peak for a fractional lag
    k = lo + i
    if 1 <= k < len(ac) - 1:
        y0, y1, y2 = ac[k - 1], ac[k], ac[k + 1]
        d = 0.5 * (y0 - y2) / (y0 - 2 * y1 + y2) if (y0 - 2 * y1 + y2) != 0 else 0.0
        k = k + max(-0.5, min(0.5, d))
    return round(float(bpm_of(k)), 1)


def key(x: np.ndarray, sr: int):
    """("A minor", confidence 0..1) estimated from a pitch-class profile (Krumhansl-Kessler). Confidence = how far
    the best key stands above the second best; low means: do not trust it."""
    y, r = _mono22(x, sr)
    n_fft, hop = 8192, 4096
    mag = _stft_mag(y, n_fft, hop)                                   # frames × bins
    freqs = np.fft.rfftfreq(n_fft, 1 / r)
    # One value PER SEMITONE (the mean of its bins), not the sum of all bins: with linear bins a high note has many
    # more bins than a low one, so the overtones won and the key came out a fifth too high (17 Dec: D minor beds
    # measured as A minor; the 3rd harmonic of D is an A).
    with np.errstate(divide="ignore"):
        midi = 69 + 12 * np.log2(np.maximum(freqs, 1e-9) / 440.0)
    notes = np.arange(36, 91)                                        # C2 .. F#6
    w = (np.abs(midi[:, None] - notes[None, :]) < 0.5).astype(np.float64)
    w /= np.maximum(w.sum(axis=0), 1)
    fold = np.zeros((len(notes), 12))
    fold[np.arange(len(notes)), notes % 12] = 1
    per_frame = mag @ w @ fold                                       # frames × 12
    # Every frame counts the same (like librosa's chroma, norm = max per frame): loud drum frames must not outweigh
    # the quiet chord frames. Near-silent frames are left out.
    top = per_frame.max(axis=1)
    keep = top > 1e-3 * (top.max() if top.size else 0)
    if not keep.any():
        return None, 0.0
    chroma = (per_frame[keep] / top[keep, None]).mean(axis=0)
    if chroma.sum() == 0:
        return None, 0.0
    scores = []
    for tonic in range(12):
        rolled = np.roll(chroma, -tonic)
        scores.append((float(np.corrcoef(rolled, MAJOR)[0, 1]), f"{NOTE_NAMES[tonic]} major"))
        scores.append((float(np.corrcoef(rolled, MINOR)[0, 1]), f"{NOTE_NAMES[tonic]} minor"))
    scores.sort(reverse=True)
    return scores[0][1], round(max(0.0, scores[0][0] - scores[1][0]) * 5, 2)


# ---------------------------------------------------------------------------------------------- silence
def silences(x: np.ndarray, sr: int, threshold_db: float = SILENCE_DB, min_gap: float = MIN_GAP):
    """(content_start, content_end, [(start, end) of silences inside the song ≥ min_gap]) in seconds."""
    hop = int(0.025 * sr)
    win = int(0.05 * sr)
    if len(x) < win:
        return 0.0, len(x) / sr, []
    p = (x.astype(np.float64) ** 2).mean(axis=1)
    c = np.concatenate([[0.0], np.cumsum(p)])
    starts = np.arange(0, len(p) - win + 1, hop)
    with np.errstate(divide="ignore"):
        db = 10 * np.log10((c[starts + win] - c[starts]) / win)
    loud = db > threshold_db
    if not loud.any():
        return 0.0, 0.0, []
    first, last = int(np.argmax(loud)), len(loud) - 1 - int(np.argmax(loud[::-1]))
    content_start = starts[first] / sr
    content_end = min(len(x), starts[last] + win) / sr
    gaps, run = [], None
    for i in range(first, last + 1):
        if not loud[i] and run is None:
            run = i
        elif loud[i] and run is not None:
            a, b = starts[run] / sr + 0.025, starts[i] / sr + 0.025
            if b - a >= min_gap:
                gaps.append((round(a, 2), round(b, 2)))
            run = None
    return round(content_start, 2), round(content_end, 2), gaps


# ---------------------------------------------------------------------------------------------- measure a file
def analyse(path: str) -> dict:
    info = sf.info(path)
    x, sr = read(path)
    cs, ce, gaps = silences(x, sr)
    k, conf = key(x, sr)
    return {"v": ANALYSIS_VERSION, "duration": round(info.duration, 2), "sample_rate": sr, "channels": info.channels,
            "size_bytes": os.path.getsize(path), "format": info.format,
            "lufs": _round(loudness(x, sr)), "peak_db": _round(peak_db(x)),
            "bpm": tempo(x, sr), "key": k, "key_confidence": conf,
            "content_start": cs, "content_end": ce, "silence_start": cs,
            "silence_end": round(info.duration - ce, 2), "gaps": gaps}


def _round(v: float, d: int = 1):
    return None if not math.isfinite(v) else round(v, d)


# ---------------------------------------------------------------------------------------------- edit
def fade_curve(n: int) -> np.ndarray:
    """0 -> 1 over n samples, smooth at both ends (raised cosine)."""
    return (0.5 - 0.5 * np.cos(np.linspace(0, np.pi, n))).astype(np.float32) if n > 0 else np.ones(0, np.float32)


def edit(x: np.ndarray, sr: int, fade_in: float = 0.0, fade_out: float = 0.0, lufs: Optional[float] = None):
    """Fades and loudness on samples that are already trimmed. Returns (samples, report). The loudness is never
    bought with clipping: when the target would push the sample peak above -1 dBFS, the gain stops there and the
    report says what was reached."""
    y = x.astype(np.float32, copy=True)
    n = len(y)
    fi = min(n, int(round(max(0.0, fade_in) * sr)))
    fo = min(n - fi, int(round(max(0.0, fade_out) * sr)))
    if fi:
        y[:fi] *= fade_curve(fi)[:, None]
    if fo:
        y[n - fo:] *= fade_curve(fo)[::-1][:, None]
    report = {"duration": round(n / sr, 2), "fade_in": round(fi / sr, 2), "fade_out": round(fo / sr, 2)}
    before = loudness(y, sr)
    report["lufs_before"] = _round(before)
    if lufs is not None and math.isfinite(before):
        gain = float(lufs) - before
        room = PEAK_CEILING_DB - peak_db(y)
        limited = gain > room
        gain = min(gain, room)
        y *= np.float32(10 ** (gain / 20))
        report.update(lufs_target=float(lufs), gain_db=round(gain, 2), limited_by_peak=bool(limited))
    report["lufs"] = _round(loudness(y, sr))
    report["peak_db"] = _round(peak_db(y))
    return y, report


def dither16(y: np.ndarray) -> np.ndarray:
    """TPDF dither (±1 LSB, triangular) before 16-bit: a fade or a gain change on 16-bit audio otherwise leaves
    quantisation distortion in the quiet tails. Fixed seed, so the same edit gives the same file."""
    rng = np.random.default_rng(0)
    lsb = 1.0 / 32768
    return y + ((rng.random(y.shape) - rng.random(y.shape)) * lsb).astype(np.float32)


def write(y: np.ndarray, sr: int, dst: str, fmt: str, changed: bool = True) -> None:
    """WAV and FLAC in 16 bit, like the songs themselves (17 Dec: 24 bit made an edit almost three times the size of
    the original, 51.8 MB instead of 18.9 for 3 minutes, without anything to hear); "wav24" = 24-bit WAV for music
    programs. 16 bit gets dither only when the samples were changed (fades, loudness): an untouched part of a 16-bit
    song stays bit for bit the same. MP3 at 320 kb/s via ffmpeg."""
    if fmt not in FORMATS:
        raise ValueError(f"unknown format {fmt!r}")
    own = uuid.uuid4().hex[:8]  # B6: two requests for the same edit each write a file of their own
    tmp = f"{dst}.{own}.tmp"
    try:
        if fmt in ("wav", "flac"):
            sf.write(tmp, dither16(y) if changed else y, sr, format=fmt.upper(), subtype="PCM_16")
        elif fmt == "wav24":
            sf.write(tmp, y, sr, format="WAV", subtype="PCM_24")
        else:
            wav = f"{dst}.{own}.tmp.wav"
            sf.write(wav, y, sr, format="WAV", subtype="PCM_24")
            try:
                subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-i", wav, "-codec:a", "libmp3lame", "-b:a",
                                "320k", "-f", "mp3", tmp], check=True, capture_output=True)
            finally:
                if os.path.exists(wav):
                    os.remove(wav)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def render(src: str, cache_dir: str, start: float = 0.0, end: Optional[float] = None, fade_in: float = 0.0,
           fade_out: float = 0.0, lufs: Optional[float] = None, fmt: str = "wav"):
    """An edited copy of src in cache_dir (the same settings twice = the same file, made once).
    Returns (path, report)."""
    if fmt not in FORMATS:
        raise ValueError(f"unknown format {fmt!r}")
    info = sf.info(src)
    start = max(0.0, float(start or 0.0))
    end = info.duration if end is None else min(info.duration, float(end))
    if end - start < 0.5:
        raise ValueError("The part to keep must be at least half a second long.")
    os.makedirs(cache_dir, exist_ok=True)
    stamp = os.path.getmtime(src)
    key_ = f"{os.path.abspath(src)}|{stamp}|{start:.3f}|{end:.3f}|{fade_in:.2f}|{fade_out:.2f}|{lufs}|{fmt}"
    name = hashlib.sha1(key_.encode()).hexdigest()[:16] + "." + EXT[fmt]
    dst = os.path.join(cache_dir, name)
    x, sr = read(src, start, end)
    y, report = edit(x, sr, fade_in, fade_out, lufs)
    changed = report["fade_in"] > 0 or report["fade_out"] > 0 or lufs is not None
    report.update(start=round(start, 2), end=round(end, 2), file=name, format=fmt)
    if os.path.isfile(dst):
        os.utime(dst)                    # asked for again: counts as new for the clean-up
    else:
        write(y, sr, dst, fmt, changed)
    report["size_bytes"] = os.path.getsize(dst)
    prune(cache_dir)
    return dst, report


def prune(cache_dir: str, keep: int = CACHE_KEEP, max_age_s: float = CACHE_AGE_S) -> None:
    """The render cache only holds what was asked for lately: at most `keep` files, none older than a day.
    keep=0 empties it (the server does that at every start)."""
    try:
        # B6: a file that is still being written has ".tmp" somewhere in its name (also "x.mp3.1a2b.tmp.wav"); at the
        # start (keep=0) nothing is being written, so then those go too
        files = sorted((os.path.join(cache_dir, f) for f in os.listdir(cache_dir) if keep == 0 or ".tmp" not in f),
                       key=os.path.getmtime, reverse=True)
    except OSError:
        return
    now = time.time()
    for i, f in enumerate(files):
        try:
            if i >= keep or now - os.path.getmtime(f) > max_age_s:
                os.remove(f)
        except OSError:
            pass
