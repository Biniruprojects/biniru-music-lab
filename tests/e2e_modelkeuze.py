"""Eindtest M1 (16 dec): via dezelfde HTTP-routes als de pagina. De server moet draaien (Start-BiniruMusicLab.bat).

  venv_rocm python tests\\e2e_modelkeuze.py

(1) ACE Standard Create, 1 versie van 30 s, zonder songwriter (de ACE-aansluiting na de ombouw);
(2) YuE2 Create: een nieuwe song uit tekst (nieuw), 1 versie;
(3) weer ACE Standard: laadt zijn modellen zelf opnieuw nadat YuE2 de kaart kreeg.
Per stap: de fases die de balk toonde, de duur, en wat er in de bibliotheek kwam.
"""
import os
import time

import requests

requests = requests.Session()  # like the page: the studio refuses changes without this header
requests.headers["X-Music-Lab"] = "1"

BASE = os.environ.get("MUSICLAB_URL", "http://127.0.0.1:7870")
TEKST = """[Verse]
Neon fades along the lane
Footsteps keep the time of rain
Fold the night and leave it here
Morning has a sky to clear

[Chorus]
Let the day come into view
Every road begins with you
Hold a little room for light
We will sing beyond the night
"""


def ok(r):
    if not r.ok:
        raise SystemExit(f"{r.request.method} {r.url} -> {r.status_code} {r.text[:300]}")
    return r.json()


def volg(job, naam):
    t0, fases = time.time(), []
    while True:
        j = ok(requests.get(f"{BASE}/api/jobs/{job['id']}"))
        if not fases or fases[-1] != j["stage"]:
            fases.append(j["stage"])
        if j["state"] in ("done", "error"):
            break
        time.sleep(1)
    print(f"\n== {naam}: {j['state']} in {time.time() - t0:.0f} s")
    print("   fases:", " > ".join(fases))
    if j["error"] or j["note"]:
        print("   melding:", j["error"] or j["note"])
    bib = {m["id"]: m for m in ok(requests.get(f"{BASE}/api/library"))}
    for e in j["entries"]:
        m = bib[e]
        print(f"   {e}: {m['duration']:.1f} s · model {m.get('profile')} · seed {m.get('seed')} · {m['title']}")
    return j


def main():
    ok(requests.get(f"{BASE}/api/status"))
    a = volg(ok(requests.post(f"{BASE}/api/create", json={
        "profile": "standard", "style": "warm downtempo, rhodes piano, soft brushed drums", "lyrics": "",
        "instrumental": True, "duration": 30, "use_lm": False, "versions": 1, "seed": 41})), "1 ACE Standard Create")
    b = volg(ok(requests.post(f"{BASE}/api/create", json={
        "profile": "yue2", "style": "English, melancholic trip-hop, breathy husky female vocal, slow half-time "
        "breakbeat, Rhodes piano, deep warm sub bass", "lyrics": TEKST, "bpm": 86, "versions": 1, "seed": 831001})),
        "2 YuE2 Create (nieuw)")
    c = volg(ok(requests.post(f"{BASE}/api/create", json={
        "profile": "standard", "style": "warm downtempo, rhodes piano, soft brushed drums", "lyrics": "",
        "instrumental": True, "duration": 30, "use_lm": False, "versions": 1, "seed": 42})),
        "3 ACE Standard na YuE2")
    fout = [x for x in (a, b, c) if x["state"] != "done"]
    print("\nALLES GOED" if not fout else f"\n{len(fout)} STAP(PEN) MISLUKT")


if __name__ == "__main__":
    main()
