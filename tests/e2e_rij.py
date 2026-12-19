"""Eindtest M2 (16 dec) via de HTTP-routes van de pagina. De server moet draaien.

  venv_rocm python tests\\e2e_rij.py stop          stoppen op 4 plekken + uit de rij halen + opnieuw + daarna nog gezond
  venv_rocm python tests\\e2e_rij.py herstart-voor  zet 2 taken klaar; daarna de server stoppen en opnieuw starten
  venv_rocm python tests\\e2e_rij.py herstart-na    kijkt of ze terug zijn en afgewerkt worden

Gemeten per stop: hoe lang tussen de druk op Stop en de toestand "stopped".
"""
import json
import os
import sys
import time

import requests

requests = requests.Session()  # like the page: the studio refuses changes without this header
requests.headers["X-Music-Lab"] = "1"

BASE = os.environ.get("MUSICLAB_URL", "http://127.0.0.1:7870")
HIER = os.path.dirname(os.path.abspath(__file__))
STAAT = os.path.join(HIER, "..", "proeven", "uit", "e2e_rij.json")
TEKST = "[Verse]\nNeon fades along the lane\nFootsteps keep the time of rain\n\n[Chorus]\nLet the day come into view\n"


def ok(r):
    if not r.ok:
        raise SystemExit(f"{r.request.method} {r.url} -> {r.status_code} {r.text[:300]}")
    return r.json()


def post(pad, body=None):
    return ok(requests.post(BASE + pad, json=body or {}))


def job(jid):
    return ok(requests.get(f"{BASE}/api/jobs/{jid}"))


def wacht_tot(jid, voorwaarde, max_s=600):
    t0 = time.time()
    while time.time() - t0 < max_s:
        j = job(jid)
        if voorwaarde(j):
            return j
        if j["state"] in ("done", "error", "stopped"):
            return j
        time.sleep(0.3)
    raise SystemExit(f"{jid}: tijd om, nog {j['state']} / {j['stage']}")


def stop_bij(jid, fase, naam):
    j = wacht_tot(jid, lambda j: j["state"] == "running" and j["stage"] == fase)
    if j["state"] != "running":
        print(f"!! {naam}: kwam niet in '{fase}' ({j['state']}, {j['stage']}, {j['error'][:120]})")
        return None
    t0 = time.time()
    post(f"/api/jobs/{jid}/stop")
    j = wacht_tot(jid, lambda j: j["state"] != "running", 120)
    dt = time.time() - t0
    print(f"{naam}: Stop tijdens '{fase}' -> {j['state']} na {dt:.1f} s")
    return dt if j["state"] == "stopped" else None


def ace(**kw):
    body = {"profile": "standard", "style": "warm downtempo, rhodes piano, soft brushed drums", "lyrics": "",
            "instrumental": True, "versions": 1}
    body.update(kw)
    return post("/api/create", body)


def stop_test():
    uit = {}
    # 1. ACE songwriter: de lange wacht ("Writing audio codes")
    a = ace(lyrics=TEKST, instrumental=False, duration=180, use_lm=True)
    uit["ace_songwriter"] = stop_bij(a["id"], "Writing audio codes", "1 ACE songwriter")
    # 2. ACE muziekmodel: diffusie zonder songwriter, lang stuk
    b = ace(duration=240, use_lm=False)
    uit["ace_diffusie"] = stop_bij(b["id"], "Generating", "2 ACE muziekmodel")
    # 3. YuE2 schrijft de song
    c = post("/api/create", {"profile": "yue2", "style": "English, warm piano pop", "lyrics": TEKST, "versions": 1})
    uit["yue2"] = stop_bij(c["id"], "Writing the song", "3 YuE2")
    # 4. uit de rij halen: batch van 2, de tweede wacht
    d = ace(duration=60, use_lm=False, batch=2, seed=100)
    eerste, tweede = d["batch"]
    j2 = job(tweede)
    print(f"4 batch: 2 taken ({eerste}, {tweede}); tweede staat op {j2['state']}")
    post(f"/api/jobs/{tweede}/stop")
    print(f"4 uit de rij: {job(tweede)['state']} / {job(tweede)['stage']}")
    j1 = wacht_tot(eerste, lambda j: False, 300)
    print(f"4 eerste van de batch: {j1['state']}")
    # 5. opnieuw proberen: de gestopte YuE2-taak
    r = post(f"/api/jobs/{c['id']}/retry")
    print(f"5 Retry: nieuwe taak {r['id']} ({r['state']})")
    uit["yue2_retry"] = stop_bij(r["id"], "Writing the song", "5 YuE2 na Retry")
    # 6. na al dat stoppen: werkt ACE nog gewoon?
    e = ace(duration=30, use_lm=False, seed=41)
    je = wacht_tot(e["id"], lambda j: False, 300)
    print(f"6 ACE na de stops: {je['state']} in {je['elapsed']:.0f} s {je['error'][:200]}")
    uit["gezond_na_stops"] = je["state"] == "done"
    q = ok(requests.get(BASE + "/api/queue"))
    print("rij nu:", [(x["kind"], x["state"]) for x in q])
    print(json.dumps(uit))


def herstart_voor():
    a = ace(duration=200, use_lm=False, seed=7)  # loopt nog als de server stopt
    wacht_tot(a["id"], lambda j: j["state"] == "running", 300)
    b = ace(duration=30, use_lm=False, seed=8)  # wacht in de rij
    os.makedirs(os.path.dirname(STAAT), exist_ok=True)
    with open(STAAT, "w", encoding="utf-8") as f:
        json.dump({"lopend": a["id"], "wachtend": b["id"]}, f)
    print(f"klaargezet: lopend {a['id']}, wachtend {b['id']}. Stop nu de server en start hem opnieuw.")


def herstart_na():
    with open(STAAT, encoding="utf-8") as f:
        s = json.load(f)
    q = ok(requests.get(BASE + "/api/queue"))
    print("rij na herstart:", [(x["id"], x["state"], x.get("place")) for x in q])
    for naam in ("lopend", "wachtend"):
        j = wacht_tot(s[naam], lambda j: False, 600)
        print(f"{naam} {s[naam]}: {j['state']} {j['error'][:200]}")


if __name__ == "__main__":
    {"stop": stop_test, "herstart-voor": herstart_voor, "herstart-na": herstart_na}[sys.argv[1]]()
