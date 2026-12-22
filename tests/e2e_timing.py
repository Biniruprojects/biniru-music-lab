"""Eindtest LRC-module L1 op de echte kaart: de timing bij het maken en "Time the lyrics" achteraf, via de routes van de
pagina. Start zelf een studio op een eigen poort met een EIGEN tijdelijke bibliotheek (nooit de echte), en stopt hem
weer.

  venv_rocm python tests\\e2e_timing.py <map met proefnummers> <uitmap>

<map met proefnummers>: mappen met audio.flac + meta.json (+ whisper.json, + dtw_woorden_skip.words.json), zoals
proeven/uit/lrc/ van de nacht van 20 dec. Elk nummer komt als "een nummer van vóór L1" in de tijdelijke bibliotheek.
Meet:
  1. Create met tekst (Standard, 2 versies): heeft elke versie words.json, en hoe lang duurde "Timing the lyrics"?
  2. Time the lyrics op elk proefnummer: tegen Whisper large-v3 (whisper.json) en tegen de proef (woorden_skip).
  3. Time the lyrics op de 2 nieuwe versies: achteraf tegen bij het maken.
"""
import datetime as _dt
import difflib
import json
import os
import re
import shutil
import statistics as st
import subprocess
import sys
import tempfile
import time

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
STUDIO = os.path.dirname(HERE)
PORT = 7871
BASE = f"http://127.0.0.1:{PORT}"
S = requests.Session()
S.headers["X-Music-Lab"] = "1"

LYRICS = ("[Verse]\nPaper boats on a silver stream\nCarry every half-remembered dream\nDown the alley where the "
          "streetlights hum\nWe keep on walking till the morning comes\n\n[Chorus]\nHold on, hold on, the night is young\n"
          "Every word we never said is on the tip of my tongue\nHold on, hold on, we're almost there\nSinging our names "
          "into the open air\n")


def ok(r):
    if not r.ok:
        raise SystemExit(f"{r.request.method} {r.url} -> {r.status_code} {r.text[:300]}")
    return r.json() if r.headers.get("content-type", "").startswith("application/json") else r


def wacht(job_id, label):
    stages, last, t0 = [], None, time.time()
    while True:
        j = ok(S.get(f"{BASE}/api/jobs/{job_id}"))
        if j["stage"] != last:
            stages.append((round(time.time() - t0, 1), j["stage"]))
            last = j["stage"]
            print(f"  [{label}] {stages[-1][0]:>6}s  {j['stage']}", flush=True)
        if j["state"] in ("done", "error", "stopped"):
            j["stages"] = stages
            j["took"] = round(time.time() - t0, 1)
            return j
        time.sleep(0.3)


def norm(w):
    return re.sub(r"[^\w']", "", w.lower())


def flat(doc):
    return [w for ln in doc["lines"] for w in ln["words"]]


def vergelijk(ons, ref, key="start"):
    """Mediaan en aandeel binnen 0,15 / 0,3 s van de beginnen, na koppelen op de woorden zelf."""
    a, b = [norm(w["w"]) for w in ons], [norm(w["w"]) for w in ref]
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    d = [abs(ons[i + k][key] - ref[j + k][key]) for i, j, n in sm.get_matching_blocks() for k in range(n)]
    if not d:
        return {"n": 0}
    return {"n": len(d), "van": len(ons), "med": round(st.median(d), 3), "gem": round(st.mean(d), 3),
            "p015": round(sum(x <= 0.15 for x in d) / len(d), 3), "p03": round(sum(x <= 0.3 for x in d) / len(d), 3)}


def main(bron, uit):
    os.makedirs(uit, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="ace_e2e_timing_")
    lib = os.path.join(tmp, "library")
    os.makedirs(lib)
    songs = {}
    for n, name in enumerate(sorted(os.listdir(bron))):
        d = os.path.join(bron, name)
        if not (os.path.isfile(os.path.join(d, "audio.flac")) and os.path.isfile(os.path.join(d, "meta.json"))):
            continue
        eid = f"20261221-000000-{n:02d}"
        os.makedirs(os.path.join(lib, eid))
        shutil.copy2(os.path.join(d, "audio.flac"), os.path.join(lib, eid, "audio.flac"))
        meta = json.load(open(os.path.join(d, "meta.json"), encoding="utf-8"))
        meta = dict(meta, id=eid, title=meta.get("title") or name)
        meta.pop("lyric_timing", None)
        if "duration" not in meta:
            import soundfile as sf
            meta["duration"] = round(sf.info(os.path.join(d, "audio.flac")).duration, 2)
        with open(os.path.join(lib, eid, "meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)
        songs[name] = eid
    env = dict(os.environ, MUSICLAB_LIBRARY=lib, MUSICLAB_PORT=str(PORT), PYTHONIOENCODING="utf-8")
    log = open(os.path.join(uit, "server.log"), "w", encoding="utf-8")
    srv = subprocess.Popen([sys.executable, "-m", "app.server"], cwd=STUDIO, env=env, stdout=log,
                           stderr=subprocess.STDOUT)
    report = {"started": _dt.datetime.now().isoformat(timespec="seconds"), "songs": songs}
    try:
        for _ in range(600):
            try:
                if S.get(f"{BASE}/api/status", timeout=2).json().get("ready"):
                    break
            except requests.RequestException:
                pass
            time.sleep(1)
        else:
            raise SystemExit("the studio did not get ready in 10 minutes")
        print("studio ready", flush=True)

        # 1. Create with lyrics: the timing while it is made
        job = ok(S.post(f"{BASE}/api/create", json={"style": "indie pop, warm female vocal, acoustic guitar, soft drums",
                                                     "lyrics": LYRICS, "duration": 50, "seed": 4242, "versions": 2,
                                                     "profile": "standard"}))
        j = wacht(job["id"], "create")
        assert j["state"] == "done", j
        made = []
        for eid in j["entries"]:
            m = next(e for e in ok(S.get(f"{BASE}/api/library")) if e["id"] == eid)
            doc = ok(S.get(f"{BASE}/api/library/{eid}/lyrics?fmt=json"))
            files = {fmt: ok(S.get(f"{BASE}/api/library/{eid}/lyrics?fmt={fmt}")).text for fmt in ("lrc", "elrc", "srt")}
            for fmt, text in files.items():
                with open(os.path.join(uit, f"create_{eid}.{fmt}.txt"), "w", encoding="utf-8") as f:
                    f.write(text)
            made.append({"id": eid, "summary": m.get("lyric_timing"), "seconds": doc["seconds"], "lines": len(doc["lines"]),
                         "first": flat(doc)[0], "doc": doc})
            print(f"  version {eid}: {m.get('lyric_timing')}, timing {doc['seconds']} s", flush=True)
        report["create"] = {"stages": j["stages"], "took": j["took"],
                            "versions": [{k: v for k, v in x.items() if k != "doc"} for x in made]}

        # 2. Time the lyrics on the songs from the trial night
        report["after"] = {}
        for name, eid in songs.items():
            j = wacht(ok(S.post(f"{BASE}/api/library/{eid}/timing", json={}))["id"], f"time {name}")
            row = {"state": j["state"], "error": j.get("error"), "took": j["took"], "stages": j["stages"]}
            if j["state"] == "done":
                doc = ok(S.get(f"{BASE}/api/library/{eid}/lyrics?fmt=json"))
                ours = flat(doc)
                row.update(seconds=doc["seconds"], language=doc["language"], model=doc["model"], words=len(ours),
                           first=ours[0])
                wf = os.path.join(bron, name, "whisper.json")
                if os.path.isfile(wf):
                    row["whisper"] = vergelijk(ours, json.load(open(wf, encoding="utf-8")))
                pf = os.path.join(bron, name, "dtw_woorden_skip.words.json")
                if os.path.isfile(pf):
                    row["proef"] = vergelijk(ours, flat(json.load(open(pf, encoding="utf-8"))))
            report["after"][name] = row
            print(f"  {name}: {json.dumps({k: v for k, v in row.items() if k != 'stages'}, ensure_ascii=False)}",
                  flush=True)

        # 3. The new versions again, afterwards: how close is that to the timing made while they were made?
        report["again"] = {}
        for x in made:
            j = wacht(ok(S.post(f"{BASE}/api/library/{x['id']}/timing", json={}))["id"], f"again {x['id']}")
            doc = ok(S.get(f"{BASE}/api/library/{x['id']}/lyrics?fmt=json"))
            report["again"][x["id"]] = {"took": j["took"], "seconds": doc["seconds"], "how": doc["how"],
                                        "vs_create": vergelijk(flat(doc), flat(x["doc"]))}
            print(f"  again {x['id']}: {report['again'][x['id']]}", flush=True)
    finally:
        srv.terminate()
        try:
            srv.wait(30)
        except subprocess.TimeoutExpired:
            srv.kill()
        log.close()
        with open(os.path.join(uit, "e2e_timing.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1, ensure_ascii=False)
        shutil.rmtree(tmp, ignore_errors=True)
    print("done:", os.path.join(uit, "e2e_timing.json"), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
    sys.stdout.flush()
    os._exit(0)
