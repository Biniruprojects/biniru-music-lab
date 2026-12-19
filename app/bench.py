"""Bouwplan M8: one line per finished job in library/_bench.jsonl. What the job was (model, mode, length, versions), how
long each step took, and what the card did (app/hardware.py). M8a writes it and uses it for the memory warning; M8b
builds the benchmark page on it. Only the hardware monitor and this file: no model knowledge here.

Model loading ("load") is kept apart from the rest: a job that first had to load its model is a cold start, the
others are warm (review 17 Dec: otherwise whoever already had the model loaded looks faster).
"""
import datetime as _dt
import json
import os
import threading
from typing import Optional

FILE = "_bench.jsonl"
_lock = threading.Lock()

# The benchmark's fixed job (M8b). The same prompt, lyrics, seed and settings on every PC, so the numbers can be
# compared. Changing anything here makes a new version: results of different versions are never put side by side.
# The same seed does NOT give the same song on two models: compared are time, memory and energy, not the music.
# v2 (17 Dec: "B, 2 minuten"): v1 made 30 s, where the fixed work of a job weighs too much. Standard moves its
# music model and the 4B songwriter on and off the card for every job and came out at 49 s per minute against XL's
# 25; on a 3-minute song it is the other way round (proef 5: 67 s against 145 s). 8 sung lines: YuE2 sets its own
# length from the lyrics (about 12.5 s per line), so it also lands near 2 minutes.
PRESET = {
    "version": 2,
    "style": "English, pop rock, energetic female vocal, electric guitar, bass guitar, drums",
    "lyrics": "[Verse]\nLights across the city, running through the night\nEvery little heartbeat turning into light\n"
              "Windows full of stories, voices in the rain\nEvery road we follow brings us home again\n\n"
              "[Chorus]\nWe are the sound, we are the sound\nTurn it up and never come down\n"
              "We are the sound, we are the sound\nTurn it up and never come down",
    "bpm": 120, "keyscale": "C major", "seed": 42, "duration": 120, "versions": 1,
}
# The first job after the studio starts is slower: ROCm still sets things up (17 Dec: Standard rendered 30 s in
# 15.1 s as the first job and in 8.5 s as the second). So a benchmark on a studio that made nothing yet starts with
# a short job that is not counted.
WARMUP_SECONDS = 10


def path(root: str) -> str:
    return os.path.join(root, FILE)


def record(root: str, row: dict) -> None:
    """Append one job. A line that cannot be written costs only that line, never the job."""
    row = dict(row, at=_dt.datetime.now().isoformat(timespec="seconds"))
    try:
        with _lock, open(path(root), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as e:
        print(f"[music-lab] benchmark line not written: {e}", flush=True)


def rows(root: str) -> list:
    out = []
    try:
        with open(path(root), encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue  # a half line from a crash: skip it, keep the rest
    except OSError:
        pass
    return out


def last(root: str, tail_bytes: int = 65536) -> dict:
    """The newest job with a measurement, reading only the end of the file (the panel asks every second)."""
    try:
        with open(path(root), "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - tail_bytes))
            lines = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue  # also the first line, which the seek may have cut in half
        if row.get("hw"):
            return row
    return {}


def generation(row: dict) -> float:
    """Seconds the model itself worked, without loading it. Lines from before 17 Dec (M8a) have no gen_s: then the job's
    time minus its loading step."""
    if row.get("gen_s"):
        return float(row["gen_s"])
    return float(row.get("seconds") or 0) - float((row.get("steps") or {}).get("load") or 0)


def per_minute(gen_s: float, audio_s: float) -> Optional[float]:
    """Seconds of work per minute of music (lower = faster)."""
    return gen_s / (audio_s / 60.0) if gen_s and gen_s > 0 and audio_s and audio_s > 0 else None


def _median(xs: list) -> Optional[float]:
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def _r(x, nd=0):
    return None if x is None else (round(x) if nd == 0 else round(x, nd))


# A job during which the card itself had this share of its memory in use is marked "card nearly full". It says what
# was measured, not that it made the job slower: 17 Dec, a v2 run, XL at 15.47 of 15.9 GB (97 %) with the card
# only 47 % busy at 87 W came out 33 % slower than on a quieter card, XL best at 96.9 % only 7 %.
PRESSURE = 0.95


def score(row: dict) -> dict:
    """One job in the benchmark's numbers. Video memory three ways: the studio's (the model), other programs', and
    the whole card's (review 17 Dec)."""
    hw = row.get("hw") or {}
    gen = generation(row)
    spm = per_minute(gen, row.get("audio_s") or 0)
    audio_min = (row.get("audio_s") or 0) / 60.0
    total = (row.get("system") or {}).get("vram_gb")
    card, studio = hw.get("vram_card_gb"), hw.get("vram_studio_gb")
    other = hw.get("vram_others_gb")
    if other is None and card is not None and studio is not None:  # lines from before 17 Dec 12:30: from the peaks
        other = round(max(0.0, card - studio), 2)
    return {"model": row.get("model"), "mode": row.get("mode"), "audio_s": row.get("audio_s"), "gen_s": _r(gen, 1),
            "s_per_min": _r(spm, 1), "realtime": _r(60.0 / spm, 2) if spm else None,
            "start_s": _r(max(0.0, (row.get("seconds") or 0) - gen), 1) if row.get("cold") else None,
            "vram_gb": studio, "vram_other_gb": other, "vram_card_gb": card, "card_total_gb": total,
            "pressure": bool(card and total and card >= PRESSURE * total),
            "temp": hw.get("temp_hotspot", hw.get("temp_edge")), "power_avg": hw.get("power_avg"),
            "load_avg": hw.get("load_avg"),
            "wh_per_min": _r(hw["energy_wh"] / audio_min, 2) if hw.get("energy_wh") and audio_min else None}


def _max(xs: list):
    return max((x for x in xs if x is not None), default=None)


def _mean(xs: list) -> Optional[float]:
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def per_model(scores: list) -> dict:
    """The runs of one model in one benchmark: the AVERAGE with its spread (review 17 Dec: never only the fastest,
    that always shows the luckiest run), memory and temperature at their highest, the card full in any run."""
    t = [s["s_per_min"] for s in scores if s["s_per_min"] is not None]
    mean = _mean(t)
    cold = [s["start_s"] for s in scores if s["start_s"] is not None]
    return {"model": scores[0]["model"], "runs": len(scores), "times": [_r(x) for x in t],
            "s_per_min": _r(mean), "spread": _r((max(t) - min(t)) / 2, 1) if len(t) > 1 else None,
            "realtime": _r(60.0 / mean, 2) if mean else None, "start_s": cold[0] if cold else None,
            "vram_gb": _max([s["vram_gb"] for s in scores]), "vram_other_gb": _max([s["vram_other_gb"] for s in scores]),
            "vram_card_gb": _max([s["vram_card_gb"] for s in scores]),
            "card_total_gb": _max([s["card_total_gb"] for s in scores]),
            "pressure": sum(1 for s in scores if s["pressure"]), "temp": _max([s["temp"] for s in scores]),
            "wh_per_min": _r(_mean([s["wh_per_min"] for s in scores]), 2)}


def summary(rows: list, older: list = ()) -> list:
    """Per model and mode: the measured jobs (median time, highest memory and temperature, energy), plus the songs
    from before measuring (time only: memory, temperature and energy were not measured then and can not be made up).
    older = [{"model", "mode", "gen_s", "audio_s"}] (the server builds it from the library)."""
    groups = {}
    for r in rows:
        groups.setdefault((r.get("model"), r.get("mode")), ([], []))[0].append(score(r))
    for o in older:
        groups.setdefault((o.get("model"), o.get("mode")), ([], []))[1].append(per_minute(o.get("gen_s"), o.get("audio_s")))
    out = []
    for (model, mode), (m, old) in groups.items():
        spm = _median([s["s_per_min"] for s in m])
        old = [x for x in old if x]
        out.append({
            "model": model, "mode": mode, "jobs": len(m), "s_per_min": _r(spm),
            "realtime": _r(60.0 / spm, 2) if spm else None,
            "start_s": _r(_median([s["start_s"] for s in m])),
            "vram_gb": _max([s["vram_gb"] for s in m]), "vram_other_gb": _max([s["vram_other_gb"] for s in m]),
            "vram_card_gb": _max([s["vram_card_gb"] for s in m]), "card_total_gb": _max([s["card_total_gb"] for s in m]),
            "pressure": sum(1 for s in m if s["pressure"]),
            "temp": _max([s["temp"] for s in m]),
            "wh_per_min": _r(_median([s["wh_per_min"] for s in m]), 2),
            "older": len(old), "older_s_per_min": _r(_median(old))})
    return out


def latest_run(rows: list) -> dict:
    """The newest benchmark run: one score per model, with the PC it ran on."""
    runs = [r for r in rows if (r.get("benchmark") or {}).get("run")]
    if not runs:
        return {}
    last = runs[-1]["benchmark"]["run"]
    mine = [r for r in runs if r["benchmark"]["run"] == last]
    b = mine[-1]["benchmark"]
    by_model = {}
    for r in mine:  # in the order they ran
        by_model.setdefault(r.get("model"), []).append(score(r))
    return {"run": last, "version": b.get("version"),
            "duration": b.get("duration") or (30 if b.get("version") == 1 else PRESET["duration"]),  # v1 had none
            "runs": b.get("runs") or 1, "pressure_at": PRESSURE,
            "at": mine[-1].get("at"), "system": mine[-1].get("system") or {},
            "scores": [per_model(s) for s in by_model.values()]}


def vram_need(root: str, model: str, mode: str, last: int = 20) -> dict:
    """What this model needed in this mode on this PC: the studio's highest video memory per job, over the last jobs.
    The highest of them while there are few, the 90th percentile from 10 jobs on (review 17 Dec: never the average,
    a job that needs more than usual would then not be warned about). {} when it was never measured."""
    peaks = [r["hw"]["vram_studio_gb"] for r in rows(root)
             if r.get("model") == model and r.get("mode") == mode and (r.get("hw") or {}).get("vram_studio_gb")]
    peaks = peaks[-last:]
    if not peaks:
        return {}
    s = sorted(peaks)
    if len(s) >= 10:
        gb, how = s[min(len(s) - 1, int(round(0.9 * (len(s) - 1))))], "p90"
    else:
        gb, how = s[-1], "max"
    return {"gb": round(gb, 1), "jobs": len(peaks), "how": how, "max": round(s[-1], 1)}
