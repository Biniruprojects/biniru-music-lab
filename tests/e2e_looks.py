"""Eindtest LRC-module L5: looks in de echte pagina (Edge, headless, met de grafische kaart). Een studio op poort 7871
met een tijdelijke bibliotheek en de testlooks van tests/fixtures/looks (MUSICLAB_LOOKS); niets van de echte
bibliotheek wordt gebruikt.

  py -3.13 tests\\e2e_looks.py <studio-python> <studiomap> <proeven\\uit-map> <uitmap>

Controleert: de galerij (Plain eerst, levende plaatjes, de look met een verkeerde licentie geweigerd met de reden), een
look die niet compileert wordt uitgezet en gemeld, Test Pulse (camera, twee nabewerkingen, palet op stijl) tekent iets
anders dan Plain, renderen met Test Pulse (ook een YuE2-nummer van 3:31 in 9:16), en een nagebootste "context lost":
de look gaat uit, het project valt terug op Plain, het voorbeeld komt terug.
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
tmp = tempfile.mkdtemp(prefix="ace_l5_ui_")
lib = os.path.join(tmp, "library")
SONGS = [
    ("20261221-000000-21", os.path.join(bron, "lrc", "paper_boats"), "dtw_woorden_skip.words.json", "Paper Boats"),
    ("20261221-000000-22", os.path.join(bron, "lang", "rehab"), "studio2.words.json", "Rehab cover"),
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
A, B = SONGS[0][0], SONGS[1][0]
TITLE = {s[0]: s[3] for s in SONGS}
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


looks_dir = os.path.join(studio, "tests", "fixtures", "looks")
env = dict(os.environ, MUSICLAB_LIBRARY=lib, MUSICLAB_PORT="7871", MUSICLAB_LOOKS=looks_dir, PYTHONIOENCODING="utf-8")
log = open(os.path.join(uit, "server.log"), "w", encoding="utf-8")
srv = subprocess.Popen([py, "-m", "app.server"], cwd=studio, env=env, stdout=log, stderr=subprocess.STDOUT)
result = {}
# a thumbnail is "alive" when its pixels differ (not one flat colour)
SPREAD = """(i) => { const c = document.querySelectorAll('.lv-thumb')[i]; const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
  let lo = 255, hi = 0; for (let k = 0; k < d.length; k += 4) { const v = d[k] + d[k + 1] + d[k + 2]; lo = Math.min(lo, v); hi = Math.max(hi, v); } return hi - lo; }"""
STAGE = """() => { const c = document.querySelector('.lv-canvas'); const g = document.createElement('canvas'); g.width = 64; g.height = 36;
  const x = g.getContext('2d'); x.drawImage(c, 0, 0, 64, 36); return Array.from(x.getImageData(0, 0, 64, 36).data); }"""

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
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "WebGL" not in m.text else None)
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

        def close_window():  # our own message window
            if page.locator("#ask-dialog[open]").count():
                text = page.locator("#ask-dialog").inner_text()
                page.locator("#ask-ok").click()
                time.sleep(0.4)
                return text
            return ""

        open_video(A)
        page.evaluate("window.lyricEditorSeek(12.5)")
        time.sleep(1.5)
        msg = close_window()
        check("Test Broken" in msg and "does not compile" in msg, f"de look die niet compileert wordt gemeld ({msg[:90]})")
        names = page.locator("#lv-view .lv-look .lv-opt-label").all_inner_texts()
        check(names[:1] == ["Plain"] and "Test Pulse" in names and "Test Broken" in names, f"galerij: {names}")
        # since 22 Dec the card stays clickable: it offers "Try again" (and Remove for your own look)
        check(page.locator("#lv-view .lv-look.bad").count() == 1 and
              "Switched off" in page.locator("#lv-view .lv-look.bad").inner_text(), "Test Broken staat uit in de galerij")
        sk = page.locator("#lv-view .lv-skipped")
        check(sk.count() == 1 and "1 look could not be used" in sk.inner_text(), "de geweigerde look staat vermeld")
        sk.locator("summary").click()
        check("license" in sk.inner_text(), "met de reden (licentie)")
        alive = [page.evaluate(SPREAD, i) for i in range(page.locator(".lv-thumb").count())]
        check(alive[0] > 30 and alive[-1] > 30, f"de plaatjes leven ({alive})")
        page.screenshot(path=os.path.join(uit, "1_galerij.png"))
        plain = page.evaluate(STAGE)
        page.locator("#lv-view .lv-look", has_text="Test Pulse").click()
        time.sleep(1.5)
        pulse = page.evaluate(STAGE)
        diff = sum(abs(x - y) for x, y in zip(plain, pulse)) / len(plain)
        check(diff > 8, f"Test Pulse tekent anders dan Plain (verschil {diff:.1f})")
        check(get(f"/api/library/{A}/lyricvideo")["project"]["look"] == "test-pulse", "de keuze is bewaard")
        pal = page.evaluate("""() => { const L = window.__lyricVideo; const lk = L.looks().find((l) => l.key === 'test-pulse');
          return L.paletteFor(lk, 'indie pop, warm female vocal').verse[3]; }""")
        check(pal == "#ffd400", f"palet op stijl: indie → de regel van de look ({pal})")
        page.screenshot(path=os.path.join(uit, "2_test_pulse.png"))

        def render(timeout=900):
            t0 = time.time()
            page.locator("#lv-view .lv-go").click()
            page.wait_for_selector("#lv-view .lv-progress.done, #lv-view .lv-progress.error", timeout=timeout * 1000)
            return time.time() - t0, page.locator("#lv-view .lv-msg").inner_text()

        secs, msg = render()
        print("   ", msg, flush=True)
        check("is ready" in msg, f"Paper Boats met Test Pulse gerenderd ({secs:.0f} s)")
        f = os.path.join(lib, A, "video-test-pulse-16x9-1080p.mp4")
        if os.path.isfile(f):
            pr = probe(f)
            check(abs(float(pr["format"]["duration"]) - 50.0) < 0.2, "lengte klopt")
            result["A"] = msg
            stills(f, "A_pulse", [3, 12, 20, 30])
        # a longer YuE2 song, 9:16
        open_video(B)
        page.locator("#lv-view .lv-look", has_text="Test Pulse").click()
        page.locator("#lv-view .lv-formats .lv-opt", has_text="9:16").first.click()
        time.sleep(1.0)
        secs, msg = render()
        print("   ", msg, flush=True)
        check("is ready" in msg, f"Rehab (YuE2, 3:31) 9:16 met Test Pulse ({secs:.0f} s)")
        f = os.path.join(lib, B, "video-test-pulse-9x16-1080p.mp4")
        if os.path.isfile(f):
            pr = probe(f)
            v = next(s for s in pr["streams"] if s["codec_type"] == "video")
            check((v["width"], v["height"]) == (1080, 1920) and abs(float(pr["format"]["duration"]) - 211.24) < 0.2,
                  "9:16 en de lengte van het nummer")
            result["B"] = msg
            stills(f, "B_pulse", [20, 60, 120, 200])
        # the card takes back the preview's drawing surface: the look goes off, Plain comes back
        # (kept: on a lost context getExtension gives null, and restoreContext is needed later)
        page.evaluate("window.__lose = document.querySelector('.lv-canvas').getContext('webgl2').getExtension('WEBGL_lose_context'); window.__lose.loseContext()")
        time.sleep(1.0)
        msg = close_window()
        check("Test Pulse" in msg and "switched it off" in msg, f"context lost wordt gemeld ({msg[:90]})")
        time.sleep(0.8)
        check(get(f"/api/library/{B}/lyricvideo")["project"]["look"] == "plain", "het project valt terug op Plain")
        check(page.locator("#lv-view .lv-look.bad").count() == 2, "Test Pulse staat nu ook uit")
        page.evaluate("window.__lose.restoreContext()")
        time.sleep(1.5)
        page.evaluate("window.lyricEditorSeek(45)")
        time.sleep(1.0)
        back = page.evaluate(STAGE)
        check(max(back) > 60, "het voorbeeld tekent weer (Plain)")
        page.screenshot(path=os.path.join(uit, "3_na_context_lost.png"))
        check(not errors, f"geen fouten in de pagina ({errors[:3]})")
        b.close()
finally:
    srv.terminate()
    try:
        srv.wait(10)
    except subprocess.TimeoutExpired:
        srv.kill()
    log.close()
    with open(os.path.join(uit, "e2e_looks.json"), "w", encoding="utf-8") as fh:
        json.dump({"result": result, "fouten": fouten}, fh, indent=1, ensure_ascii=False)
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + ("ALLES GROEN" if not fouten else f"{len(fouten)} FOUT(EN)"), flush=True)
sys.exit(1 if fouten else 0)
