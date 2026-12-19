"""Eindtest modelkeuze (5 dec): wisselen tussen Standard / XL / XL best (+ ScragVAE) via de echte routes.

  set MUSICLAB_TEST_SONG=<een mp3 van jezelf>
  venv_rocm python tests\\e2e_modellen.py <uitmap>      (server moet draaien)

Kijkt naar: 2 versies per taak, de fase "Loading model" bij een wissel, tijd per taak, het weigeren van een
eigen klank voor Standard bij XL, en of Standard na de XL-ronde even snel is als ervoor (geheugen vrijgegeven).
"""
import json
import os
import shutil
import sys
import time

import requests

requests = requests.Session()  # like the page: the studio refuses changes without this header
requests.headers["X-Music-Lab"] = "1"

BASE = "http://127.0.0.1:7870"
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRON = os.environ.get("MUSICLAB_TEST_SONG", "")  # een eigen mp3 om te remixen (wordt alleen gelezen)
REGGAE = ("roots reggae, heavy dub version, one drop drum pattern, rimshot snare, offbeat skank guitar chops, deep round "
          "bassline, organ bubble, melodica lead, spring reverb, tape echo delays, warm analog 1970s Kingston studio sound")
TEKST = "[Verse]\nA rubber duck in a marble hall\nCounts the echoes off the wall\n\n[Chorus]\nSpin the tuba, ring the bell\nDial-up choir, wish us well\n"


def ok(r):
    if not r.ok:
        raise SystemExit(f"{r.request.method} {r.url} -> {r.status_code} {r.text[:300]}")
    return r.json()


def taak(label, path, body, out, verslag):
    job = ok(requests.post(BASE + path, json=body))
    fases, last, t0 = [], None, time.time()
    while job["state"] not in ("done", "error"):
        time.sleep(0.5)
        job = ok(requests.get(f"{BASE}/api/jobs/{job['id']}"))
        if job["stage"] != last:
            last = job["stage"]
            fases.append((round(time.time() - t0, 1), last, round(job["progress"], 2), job.get("eta")))
    files = []
    for eid in job["entries"]:
        dst = os.path.join(out, f"{label}_{eid}.flac")
        shutil.copyfile(os.path.join(HERE, "library", eid, "audio.flac"), dst)
        files.append(dst)
    verslag[label] = {"state": job["state"], "error": job["error"], "note": job.get("note"), "seconden": job["elapsed"],
                      "versies": len(files), "fases": fases, "bestanden": files}
    print(f"{label}: {job['state']} {job['elapsed']} s, {len(files)} versies, fases: {[f[1] for f in fases]}", flush=True)
    return job


def main():
    out = os.path.abspath(sys.argv[1])
    os.makedirs(out, exist_ok=True)
    while not ok(requests.get(BASE + "/api/status"))["ready"]:
        time.sleep(2)
    st = ok(requests.get(BASE + "/api/status"))
    print("modellen:", [m["key"] for m in st["models"]], "geladen:", st["model"], flush=True)
    assert [m["key"] for m in st["models"]] == ["standard", "xl", "xl_best"], st["models"]
    verslag = {"status": {k: st[k] for k in ("models", "model", "decoders")}}

    klank = os.environ.get("MUSICLAB_TEST_SOUND", "")  # een eigen geluid voor de Standard-modellen (2B), optioneel
    if klank:
        r = requests.post(BASE + "/api/create", json={"style": REGGAE, "instrumental": True, "duration": 30,
                                                      "profile": "xl", "lokr": klank})
        assert r.status_code == 400 and "Standard" in r.text, r.text
        print("Standard-geluid bij XL netjes geweigerd", flush=True)
    assert requests.post(BASE + "/api/create", json={"style": "x", "profile": "nope"}).status_code == 400

    with open(BRON, "rb") as f:
        src = ok(requests.post(BASE + "/api/source", files={"file": (os.path.basename(BRON), f, "audio/mpeg")}))
    create = {"style": REGGAE + ", male vocals", "lyrics": TEKST, "duration": 60}
    taak("1_standard", "/api/create", dict(create, profile="standard"), out, verslag)
    taak("2_xl", "/api/create", dict(create, profile="xl"), out, verslag)
    taak("3_xl_best_remix", "/api/remix", {"source_id": src["source_id"], "start": 30, "end": 90, "keep": 0.15,
                                           "style": REGGAE, "profile": "xl_best"}, out, verslag)
    taak("4_xl_scragvae", "/api/create", dict(create, profile="xl", decoder="scragvae"), out, verslag)
    taak("5_standard_terug", "/api/create", dict(create, profile="standard"), out, verslag)
    with open(os.path.join(out, "tekst.txt"), "w", encoding="utf-8") as f:
        f.write(TEKST)
    with open(os.path.join(out, "verslag.json"), "w", encoding="utf-8") as f:
        json.dump(verslag, f, indent=1, ensure_ascii=False)
    fout = [k for k, v in verslag.items() if isinstance(v, dict) and v.get("versies") not in (None, 2)]
    if fout:
        raise SystemExit(f"NIET OK: {fout}")
    print("EINDTEST MODELLEN OK", flush=True)


if __name__ == "__main__":
    main()
