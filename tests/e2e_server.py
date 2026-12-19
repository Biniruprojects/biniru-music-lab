"""Eindtest via dezelfde HTTP-routes die de pagina gebruikt. De server moet draaien (Start-BiniruMusicLab.bat).

  set MUSICLAB_TEST_SONG=<een mp3 van jezelf>
  venv_rocm python tests\\e2e_server.py <uitmap>

Maakt: (1) een nummer met tekst, (2) een zotte instrumental, (3) een remix van een echt bestand, (4) "Remix this" op
een eigen nummer. Schrijft per stap de taakverloop (welke fases de balk liet zien) en de bestanden naar <uitmap>.
De metingen zelf (stilte, lengte, zang, gelijkenis) doet tests/meet.py daarna met Python 3.13.
"""
import json
import os
import shutil
import sys
import time

import requests

requests = requests.Session()  # like the page: the studio refuses changes without this header
requests.headers["X-Music-Lab"] = "1"

BASE = os.environ.get("MUSICLAB_URL", "http://127.0.0.1:7870")
BRON = os.environ.get("MUSICLAB_TEST_SONG", "")  # een eigen mp3 om te remixen (wordt alleen gelezen)
STYLE = ("experimental instrumental, detuned toy piano, tuba, church bells, dial-up modem noises, a slow groove that "
         "somehow feels frantic")
LYRICS = """[Verse]
A rubber duck in a marble hall
Counts the echoes off the wall
Every quack a little louder
Every floor a little prouder

[Chorus]
Spin the tuba, ring the bell
Fax the pigs that all is well
Spin the tuba, ring the bell
Dial-up choir, wish us well
"""


def ok(r):
    if not r.ok:
        raise SystemExit(f"{r.request.method} {r.url} -> {r.status_code} {r.text[:300]}")
    return r.json() if r.headers.get("content-type", "").startswith("application/json") else r


def wacht_op_taak(job, label):
    stages, last = [], None
    t0 = time.time()
    while True:
        j = ok(requests.get(f"{BASE}/api/jobs/{job['id']}"))
        if j["stage"] != last:
            stages.append({"t": round(time.time() - t0, 1), "stage": j["stage"], "progress": round(j["progress"], 2)})
            last = j["stage"]
            print(f"  [{label}] {stages[-1]['t']:>6}s  {j['stage']}  {j['progress']:.2f}", flush=True)
        if j["state"] in ("done", "error"):
            return j, stages
        time.sleep(0.5)


def main():
    out = os.path.abspath(sys.argv[1])
    os.makedirs(out, exist_ok=True)
    verslag = {}

    # pagina + bestanden
    for path in ("/", "/web/app.js", "/web/style.css"):
        r = requests.get(BASE + path)
        assert r.status_code == 200 and len(r.content) > 500, path
    print("pagina ok", flush=True)

    t0 = time.time()
    while not ok(requests.get(f"{BASE}/api/status"))["ready"]:
        if time.time() - t0 > 600:
            raise SystemExit("modellen na 10 min nog niet klaar")
        time.sleep(2)
    status = ok(requests.get(f"{BASE}/api/status"))
    verslag["status"] = status
    print("klaar:", status, flush=True)

    b = ok(requests.post(f"{BASE}/api/budget", json={"style": STYLE}))
    b_long = ok(requests.post(f"{BASE}/api/budget", json={"style": (STYLE + ", ") * 5}))
    verslag["budget"] = {"kort": b, "lang": b_long}
    assert b["fits"] and not b_long["fits"] and b_long["cut_char"] > 0

    # fouten netjes geweigerd
    assert requests.post(f"{BASE}/api/create", json={"style": "", "lyrics": ""}).status_code == 400
    assert requests.post(f"{BASE}/api/remix", json={"style": "x"}).status_code == 400
    assert requests.get(f"{BASE}/api/library/../../x/audio").status_code == 404
    assert requests.get(f"{BASE}/api/library/20000101-000000-00/audio").status_code == 404

    def taak(label, path, body):
        job = ok(requests.post(f"{BASE}{path}", json=body))
        j, stages = wacht_op_taak(job, label)
        verslag[label] = {"job": j, "fases": stages, "body": body}
        if j["state"] != "done":
            print(f"{label} MISLUKT: {j['error']}", flush=True)
            return []
        files = []
        for eid in j["entries"]:
            src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "library", eid, "audio.flac")
            dst = os.path.join(out, f"{label}_{eid}.flac")
            shutil.copyfile(src, dst)
            files.append(dst)
        verslag[label]["bestanden"] = files
        print(f"{label}: {j['elapsed']} s, {len(files)} versies", flush=True)
        if len(files) != 2:
            verslag.setdefault("te_weinig_versies", []).append(label)
            print(f"  !! {label}: {len(files)} versies in plaats van 2 ({j.get('note')})", flush=True)
        return j["entries"]

    e1 = taak("1_tekst", "/api/create", {"style": STYLE + ", male lead vocals", "lyrics": LYRICS, "duration": 60})
    with open(os.path.join(out, "tekst.txt"), "w", encoding="utf-8") as f:
        f.write(LYRICS)
    taak("2_instrumental", "/api/create", {"style": STYLE, "instrumental": True, "duration": 90})

    with open(BRON, "rb") as f:
        src = ok(requests.post(f"{BASE}/api/source", files={"file": (os.path.basename(BRON), f, "audio/mpeg")}))
    verslag["bron"] = {k: v for k, v in src.items() if k != "peaks"}
    assert abs(src["duration"] - 193.5) < 1.0, src["duration"]
    taak("3_remix", "/api/remix", {"source_id": src["source_id"], "start": 30, "end": 90, "keep": 0.5,
                                   "style": "pig choir, dial-up internet, obese tuba played underwater, church bell"})
    if e1:
        taak("4_remix_this", "/api/remix", {"entry_id": e1[0], "keep": 0.5,
                                            "style": "1990s goa trance, 145 bpm, acid 303, male vocals"})

    # bibliotheek-acties
    lib = ok(requests.get(f"{BASE}/api/library"))
    first = lib[0]
    assert ok(requests.post(f"{BASE}/api/library/{first['id']}/favorite", json={"favorite": True}))["favorite"]
    mp3 = ok(requests.get(f"{BASE}/api/library/{first['id']}/download", params={"fmt": "mp3"}))
    flac = ok(requests.get(f"{BASE}/api/library/{first['id']}/download", params={"fmt": "flac"}))
    assert mp3.headers["content-type"] == "audio/mpeg" and len(mp3.content) > 100_000
    assert flac.headers["content-type"] == "audio/flac" and len(flac.content) > 100_000
    verslag["download"] = {"mp3_bytes": len(mp3.content), "flac_bytes": len(flac.content),
                           "mp3_naam": mp3.headers.get("content-disposition")}
    print("bibliotheek ok:", len(lib), "nummers", flush=True)

    with open(os.path.join(out, "verslag.json"), "w", encoding="utf-8") as f:
        json.dump(verslag, f, indent=1, ensure_ascii=False)
    if verslag.get("te_weinig_versies"):
        raise SystemExit(f"TE WEINIG VERSIES bij {verslag['te_weinig_versies']}")
    print("EINDTEST OK", flush=True)


if __name__ == "__main__":
    main()
