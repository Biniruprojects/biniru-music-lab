"""Meetlat voor de eindtest. Draait met systeem-Python 3.13 (librosa + Whisper), niet met venv_rocm.

  py -3.13 tests\\meet.py <audio> [--duur 60] [--tekst tekst.txt] [--bron bron.wav --bron-start 30]

Drempels VASTGELEGD op 5 dec 2026, vóór de eerste meting (niet bijstellen naar de uitkomst):
  - stilte:  hoogstens 5 % van de seconden onder -50 dBFS (RMS per seconde)
  - lengte:  binnen 1,0 s van de gevraagde lengte
  - zang:    Whisper (medium, Engels) herkent minstens 30 % van de unieke tekstwoorden (>= 3 letters)
  - remix:   alleen gerapporteerd: chroma-gelijkenis met het origineel, per stand van het schuifje
"""
import argparse
import json
import re
import sys

import numpy as np
import soundfile as sf

STIL_DBFS = -50.0
MAX_STIL = 0.05
MAX_LENGTE_AFWIJKING = 1.0
MIN_WOORDEN = 0.30


def stilte(data: np.ndarray, sr: int) -> float:
    mono = data.mean(axis=1) if data.ndim == 2 else data
    n = int(len(mono) // sr)
    if n == 0:
        return 1.0
    rms = np.sqrt(np.mean(mono[: n * sr].reshape(n, sr) ** 2, axis=1))
    db = 20 * np.log10(np.maximum(rms, 1e-10))
    return float(np.mean(db < STIL_DBFS))


def woorden(tekst: str) -> set:
    tekst = re.sub(r"\[[^\]]*\]", " ", tekst.lower())
    return {w for w in re.findall(r"[a-z']+", tekst) if len(w) >= 3}


def zang(pad: str, tekst: str) -> dict:
    import whisper
    model = whisper.load_model("medium", device="cpu")
    r = model.transcribe(pad, language="en", fp16=False, condition_on_previous_text=False)
    gehoord = woorden(r.get("text", ""))
    gevraagd = woorden(tekst)
    raak = gevraagd & gehoord
    return {"herkend": round(len(raak) / max(1, len(gevraagd)), 3), "woorden": sorted(raak),
            "transcript": r.get("text", "").strip()[:400]}


def chroma_gelijkenis(a: str, b: str, b_start: float, duur: float) -> float:
    import librosa
    ya, sr = librosa.load(a, sr=22050, mono=True, duration=duur)
    yb, _ = librosa.load(b, sr=22050, mono=True, offset=b_start, duration=duur)
    n = min(len(ya), len(yb))
    ca = librosa.feature.chroma_cqt(y=ya[:n], sr=sr)
    cb = librosa.feature.chroma_cqt(y=yb[:n], sr=sr)
    ca /= np.linalg.norm(ca, axis=0, keepdims=True) + 1e-9
    cb /= np.linalg.norm(cb, axis=0, keepdims=True) + 1e-9
    return round(float(np.mean(np.sum(ca * cb, axis=0))), 3)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("audio")
    ap.add_argument("--duur", type=float)
    ap.add_argument("--tekst")
    ap.add_argument("--bron")
    ap.add_argument("--bron-start", type=float, default=0.0)
    a = ap.parse_args()

    data, sr = sf.read(a.audio, dtype="float32", always_2d=True)
    lengte = len(data) / sr
    uit = {"bestand": a.audio, "lengte": round(lengte, 2), "stil": round(stilte(data, sr), 3),
           "piek": round(float(np.abs(data).max()), 3)}
    uit["stilte_ok"] = uit["stil"] <= MAX_STIL
    if a.duur:
        uit["lengte_ok"] = abs(lengte - a.duur) <= MAX_LENGTE_AFWIJKING
    if a.tekst:
        with open(a.tekst, encoding="utf-8") as f:
            z = zang(a.audio, f.read())
        uit.update({"zang": z, "zang_ok": z["herkend"] >= MIN_WOORDEN})
    if a.bron:
        uit["chroma_gelijkenis"] = chroma_gelijkenis(a.audio, a.bron, a.bron_start, lengte)
    print(json.dumps(uit, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
