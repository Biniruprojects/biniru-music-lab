"""Eindtest LRC-module L6: de looks Particle Words en Kinetic Type in de echte pagina (Edge, headless, met de grafische
kaart). Een studio op poort 7871 met een tijdelijke bibliotheek (kopieën van de testnummers); niets van de echte
bibliotheek wordt gebruikt.

  py -3.13 tests\\e2e_presets.py <studio-python> <studiomap> <proeven\\uit-map> <uitmap>

Controleert: de galerij (Plain, Kinetic Type, Particle Words, levende plaatjes), elke look tekent iets anders dan Plain,
hetzelfde moment geeft hetzelfde beeld, ook na een sprong elders heen (de deeltjes houden niets bij tussen beelden),
Kinetic Type: het refrein springt naar het eigen palet, een lange noot rekt het woord uit; en renderen: Particle Words
op een ACE-nummer van 5:04 (16:9) en op YuE2 Rehab (3:31, 9:16), Kinetic Type in 4K (Paper Boats) en 1:1 (YuE2 rock).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright

py, studio, bron, uit = sys.argv[1:5]
os.makedirs(uit, exist_ok=True)
tmp = tempfile.mkdtemp(prefix="ace_l6_ui_")
lib = os.path.join(tmp, "library")
SONGS = [  # id, map, timing-bestand, titel
    ("20261221-000000-31", os.path.join(bron, "lrc", "paper_boats"), "dtw_woorden_skip.words.json", "Paper Boats"),
    ("20261221-000000-32", os.path.join(bron, "lang", "rehab"), "studio2.words.json", "Rehab cover"),
    ("20261221-000000-33", os.path.join(bron, "lang", "triphop"), "studio.words.json", "Trip-hop five minutes"),
    ("20261221-000000-34", os.path.join(bron, "lang", "rock_yue2"), "studio.words.json", "Rock YuE2"),
]
for eid, src, wf, title in SONGS:
    d = os.path.join(lib, eid)
    os.makedirs(d)
    shutil.copy2(os.path.join(src, "audio.flac"), os.path.join(d, "audio.flac"))
    meta = json.load(open(os.path.join(src, "meta.json"), encoding="utf-8"))
    words = json.load(open(os.path.join(src, wf), encoding="utf-8"))
    dur = float(meta.get("duration") or words.get("duration") or 50.0)
    doc = {"v": 1, "how": "after", "model": "standard", "language": "en", "duration": dur, "made": "2026-12-21T12:00:00",
           "seconds": 15.0, "lines": words["lines"]}
    for f in ("words.json", "words.auto.json"):
        with open(os.path.join(d, f), "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
    meta.update({"id": eid, "title": title, "duration": dur, "created": "2026-12-21T12:00:00",
                 "peaks": meta.get("peaks") or [0.5] * 600,
                 "lyric_timing": {"v": 1, "how": "after", "made": "2026-12-21T12:00:00", "lines": len(doc["lines"]),
                                  "words": sum(len(ln["words"]) for ln in doc["lines"])}})
    meta.pop("project", None)
    if not meta.get("lyrics"):
        meta["lyrics"] = "\n".join(ln["text"] for ln in doc["lines"])
    with open(os.path.join(d, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f)
A, B, C, D = (s[0] for s in SONGS)
TITLE = {s[0]: s[3] for s in SONGS}
DUR = {s[0]: json.load(open(os.path.join(lib, s[0], "meta.json"), encoding="utf-8"))["duration"] for s in SONGS}
BASE = "http://127.0.0.1:7871"
fouten = []


def check(ok, what):
    print(("OK   " if ok else "FOUT ") + what, flush=True)
    if not ok:
        fouten.append(what)


def get(path):
    return json.load(urllib.request.urlopen(BASE + path))


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,codec_type,width,height:format=duration",
                          "-of", "json", path], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def stills(path, name, times):
    for t in times:
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1",
                        "-vf", "scale='min(960,iw)':-2", os.path.join(uit, f"{name}_{int(t):03d}s.png")], check=True)


env = dict(os.environ, MUSICLAB_LIBRARY=lib, MUSICLAB_PORT="7871", PYTHONIOENCODING="utf-8")
env.pop("MUSICLAB_LOOKS", None)
log = open(os.path.join(uit, "server.log"), "w", encoding="utf-8")
srv = subprocess.Popen([py, "-m", "app.server"], cwd=studio, env=env, stdout=log, stderr=subprocess.STDOUT)
result = {}
SPREAD = """(i) => { const c = document.querySelectorAll('.lv-thumb')[i]; const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
  let lo = 255, hi = 0; for (let k = 0; k < d.length; k += 4) { const v = d[k] + d[k + 1] + d[k + 2]; lo = Math.min(lo, v); hi = Math.max(hi, v); } return hi - lo; }"""
STAGE = """() => { const c = document.querySelector('.lv-canvas'); const g = document.createElement('canvas'); g.width = 96; g.height = 54;
  const x = g.getContext('2d'); x.drawImage(c, 0, 0, 96, 54); return Array.from(x.getImageData(0, 0, 96, 54).data); }"""
MEAN = """() => { const c = document.querySelector('.lv-canvas'); const g = document.createElement('canvas'); g.width = 32; g.height = 32;
  const x = g.getContext('2d'); x.drawImage(c, 0, 0, 32, 32); const d = x.getImageData(0, 0, 32, 32).data; const m = [0, 0, 0];
  for (let k = 0; k < d.length; k += 4) { m[0] += d[k]; m[1] += d[k + 1]; m[2] += d[k + 2]; } return m.map((v) => v / 1024); }"""


def diff(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


try:
    for _ in range(180):
        try:
            if get("/api/status").get("ready"):
                break
        except OSError:
            pass
        time.sleep(1)
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True,
                              args=["--autoplay-policy=no-user-gesture-required", "--enable-gpu", "--ignore-gpu-blocklist",
                                    "--use-angle=d3d11"])
        page = b.new_page(viewport={"width": 1600, "height": 950})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto(BASE + "/")
        page.wait_for_selector(".card", timeout=30000)
        time.sleep(1.0)

        def open_video(eid):
            if page.locator("#lv-tabs").is_visible():
                page.locator("#lv-tabs .lv-tab", has_text="Library").first.click()
            page.locator(".card", has_text=TITLE[eid]).first.locator('[data-act="more"]').click()
            page.get_by_text("Make a lyric video…", exact=True).click()
            page.wait_for_selector("#lv-view .le-word", timeout=30000)
            time.sleep(1.5)

        def pick(look, fmt=None, size=None):
            page.locator("#lv-view .lv-look", has_text=look).first.click()
            if fmt:
                page.locator("#lv-view .lv-formats .lv-opt", has_text=fmt).first.click()
            if size:
                page.locator("#lv-view .lv-sizes .lv-opt", has_text=size).first.click()
            time.sleep(1.2)

        def at(t):
            page.evaluate(f"window.lyricEditorSeek({t})")
            time.sleep(0.7)

        def render(timeout=1200):
            t0 = time.time()
            page.locator("#lv-view .lv-go").click()
            page.wait_for_selector("#lv-view .lv-progress.done, #lv-view .lv-progress.error", timeout=timeout * 1000)
            return time.time() - t0, page.locator("#lv-view .lv-msg").inner_text()

        # 1. the gallery
        open_video(A)
        at(12.5)
        names = page.locator("#lv-view .lv-look .lv-opt-label").all_inner_texts()
        # (L7 adds three more looks: here only that Plain is first and the two of L6 are there)
        check(names[:1] == ["Plain"] and "Kinetic Type" in names and "Particle Words" in names, f"galerij: {names}")
        time.sleep(1.0)
        alive = [page.evaluate(SPREAD, i) for i in range(page.locator(".lv-thumb").count())]
        check(len(alive) == len(names) and min(alive) > 30, f"de plaatjes leven ({alive})")
        page.locator("#lv-view .lv-gallery").screenshot(path=os.path.join(uit, "1_galerij.png"))
        plain = page.evaluate(STAGE)
        # 2. each look draws something else; the same moment gives the same picture, also after a jump elsewhere
        for look in ("Particle Words", "Kinetic Type"):
            pick(look)
            at(12.5)
            first = page.evaluate(STAGE)
            check(diff(plain, first) > 8, f"{look} tekent anders dan Plain (verschil {diff(plain, first):.1f})")
            at(31.0)
            at(5.0)
            at(12.5)
            again = page.evaluate(STAGE)
            check(diff(first, again) < 0.5, f"{look}: hetzelfde moment, hetzelfde beeld na een sprong ({diff(first, again):.2f})")
            page.locator(".lv-canvas").screenshot(path=os.path.join(uit, f"2_{look.replace(' ', '_')}.png"))
        # 3. Kinetic Type: the chorus jumps to its own palette; a long note stretches the word
        open_video(B)
        pick("Kinetic Type")
        at(49.2)
        verse = page.evaluate(MEAN)
        at(72.0)
        chorus = page.evaluate(MEAN)
        # verse: dark with light letters; chorus: yellow (the letters raise the verse's mean, so compare the two)
        check(chorus[0] - verse[0] > 60 and chorus[2] < 60, f"refrein in het eigen palet (couplet {verse}, refrein {chorus})")
        sx = page.evaluate("""() => { const L = window.__lyricVideo, n = window.lyricEditorNow();
          const look = L.looks().find((l) => l.key === 'kinetic-type');
          const sc = L.makeScene({ words: n.words, lines: n.lines, T: n.T, early: n.early, dur: n.dur, audio: null, title: '', style: '' },
            { look: 'kinetic-type', font: '', format: '16:9', made_with: true }, 1920, 1080, look);
          const w = (t) => { const it = L.frameOf(sc, t).items.find((i) => i.text === 'HATHAWAY'); return it ? (it.sx || 1) : 0; };
          return [w(48.05), w(49.6), w(51.0)]; }""")
        check(sx[0] < 1.02 and sx[1] > 1.15 and sx[2] < 1.02, f"lange noot: HATHAWAY rekt uit en komt terug ({sx})")
        # 4. renders
        open_video(C)
        pick("Particle Words", "16:9", "1080p")
        secs, msg = render()
        print("   ", msg, flush=True)
        check("is ready" in msg, f"Trip-hop 5:04 (ACE) met Particle Words, 16:9 ({secs:.0f} s)")
        f = os.path.join(lib, C, "video-particle-words-16x9-1080p.mp4")
        if os.path.isfile(f):
            check(abs(float(probe(f)["format"]["duration"]) - DUR[C]) < 0.2, "lengte klopt")
            mbps = os.path.getsize(f) * 8 / DUR[C] / 1e6  # 22 Dec: a busy look gets 12 Mb/s
            check(mbps > 10.5, f"Particle Words krijgt 12 Mb/s ({mbps:.1f} Mb/s)")
            result["C"] = {"msg": msg, "bytes": os.path.getsize(f)}
            stills(f, "C_particle", [30, 95, 180, 290])
        open_video(B)
        pick("Particle Words", "9:16", "1080p")
        secs, msg = render()
        print("   ", msg, flush=True)
        check("is ready" in msg, f"Rehab (YuE2, 3:31) met Particle Words, 9:16 ({secs:.0f} s)")
        f = os.path.join(lib, B, "video-particle-words-9x16-1080p.mp4")
        if os.path.isfile(f):
            pr = probe(f)
            v = next(s for s in pr["streams"] if s["codec_type"] == "video")
            check((v["width"], v["height"]) == (1080, 1920) and abs(float(pr["format"]["duration"]) - DUR[B]) < 0.2,
                  "9:16 en de lengte van het nummer")
            result["B"] = {"msg": msg, "bytes": os.path.getsize(f)}
            stills(f, "B_particle", [20, 72, 102, 180])
        open_video(A)
        pick("Kinetic Type", "16:9", "4K")
        secs, msg = render()
        print("   ", msg, flush=True)
        check("is ready" in msg, f"Paper Boats met Kinetic Type in 4K ({secs:.0f} s)")
        f = os.path.join(lib, A, "video-kinetic-type-16x9-4k.mp4")
        if os.path.isfile(f):
            pr = probe(f)
            v = next(s for s in pr["streams"] if s["codec_type"] == "video")
            check((v["width"], v["height"]) == (3840, 2160), "4K")
            mbps = os.path.getsize(f) * 8 / DUR[A] / 1e6  # 22 Dec: a calm look in 4K gets 26 Mb/s (was 40)
            check(mbps < 30, f"Kinetic Type in 4K krijgt 26 Mb/s ({mbps:.1f} Mb/s)")
            result["A"] = {"msg": msg, "bytes": os.path.getsize(f)}
            stills(f, "A_kinetic", [2, 10, 22, 40])
        open_video(D)
        pick("Kinetic Type", "1:1", "1080p")
        secs, msg = render()
        print("   ", msg, flush=True)
        check("is ready" in msg, f"Rock YuE2 met Kinetic Type, 1:1 ({secs:.0f} s)")
        f = os.path.join(lib, D, "video-kinetic-type-1x1-1080p.mp4")
        if os.path.isfile(f):
            check(abs(float(probe(f)["format"]["duration"]) - DUR[D]) < 0.2, "lengte klopt")
            result["D"] = {"msg": msg, "bytes": os.path.getsize(f)}
            stills(f, "D_kinetic", [30, 90, 150])
        check(not errors, f"geen fouten in de pagina ({errors[:3]})")
        b.close()
finally:
    srv.terminate()
    try:
        srv.wait(10)
    except subprocess.TimeoutExpired:
        srv.kill()
    log.close()
    with open(os.path.join(uit, "e2e_presets.json"), "w", encoding="utf-8") as fh:
        json.dump({"result": result, "fouten": fouten}, fh, indent=1, ensure_ascii=False)
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + ("ALLES GROEN" if not fouten else f"{len(fouten)} FOUT(EN)"), flush=True)
sys.exit(1 if fouten else 0)
