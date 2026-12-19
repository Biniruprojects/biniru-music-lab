"""Klank-gelijkenis met het origineel: MFCC 1-19 per frame, gemiddelde cosinus. Python 3.13 + librosa.
Hoog = klinkt hetzelfde (klankkleur), laag = andere instrumenten/stijl. Aanvulling op chroma (melodie/harmonie).

  py -3.13 tests\klank.py <bron> <clip> [<clip> ...]
"""
import json
import sys

import librosa
import numpy as np


def mfcc(path, duur=60.0):
    y, sr = librosa.load(path, sr=22050, mono=True, duration=duur)
    m = librosa.feature.mfcc(y=y, sr=sr, n_mfcc=20)[1:]
    m = m - m.mean(axis=1, keepdims=True)
    return m / (np.linalg.norm(m, axis=0, keepdims=True) + 1e-9)


bron = mfcc(sys.argv[1])
for clip in sys.argv[2:]:
    c = mfcc(clip)
    n = min(bron.shape[1], c.shape[1])
    print(json.dumps({"clip": clip.replace("\\", "/").split("/")[-1],
                      "klank_gelijkenis": round(float(np.mean(np.sum(bron[:, :n] * c[:, :n], axis=0))), 3)}))
