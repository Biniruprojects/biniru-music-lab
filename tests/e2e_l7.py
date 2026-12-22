"""Eindtest LRC-module L7: de looks Neon Grid, Tunnel Flight en Liquid Dream in de echte pagina (Edge, headless, met de
grafische kaart). Een studio op poort 7871 met een tijdelijke bibliotheek (kopieën van de testnummers); niets van de
echte bibliotheek wordt gebruikt.

  py -3.13 tests\\e2e_l7.py <studio-python> <studiomap> <proeven\\uit-map> <uitmap>

Controleert: de galerij (6 looks, levende plaatjes), elke nieuwe look tekent iets anders dan Plain en geeft hetzelfde beeld
na een sprong; de afgelegde weg (u_travel) groeit altijd en gaat in een drop meer dan dubbel zo snel; Liquid Dream: een
woord dat nog moet komen rimpelt, het gezongen woord breekt scherp door; Neon Grid: chroom; Tunnel Flight: bij een
paginawissel vliegt de vorige pagina groot voorbij terwijl de nieuwe klein aankomt. Renders: Neon Grid op een ACE-nummer
van 5:04 (16:9), Tunnel Flight op YuE2 Rehab (3:31, 9:16), Liquid Dream in 4K (Paper Boats) en 1:1 (YuE2 rock).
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
tmp = tempfile.mkdtemp(prefix="ace_l7_ui_")
lib = os.path.join(tmp, "library")
SONGS = [  # id, map, timing-bestand, titel
    ("20261221-000000-51", os.path.join(bron, "lrc", "paper_boats"), "dtw_woorden_skip.words.json", "Paper Boats"),
    ("20261221-000000-52", os.path.join(bron, "lang", "rehab"), "studio2.words.json", "Rehab cover"),
    ("20261221-000000-53", os.path.join(bron, "lang", "triphop"), "studio.words.json", "Trip-hop five minutes"),
    ("20261221-000000-54", os.path.join(bron, "lang", "rock_yue2"), "studio.words.json", "Rock YuE2"),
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
# a scene of the song open now with one of the looks, at 1920×1080; drop: lines 9-13 marked as [Drop]
SCENE = """(key, drop) => { const L = window.__lyricVideo, n = window.lyricEditorNow();
  const lines = n.lines.map((ln, i) => ({ ...ln, section: drop && i >= 9 && i <= 13 ? 'Drop' : ln.section }));
  const look = L.looks().find((l) => l.key === key);
  return L.makeScene({ words: n.words, lines, T: n.T, early: n.early, dur: n.dur, audio: window.__l7audio, title: 'Rehab cover', style: '' },
    { look: key, font: '', format: '16:9', made_with: true }, 1920, 1080, look); }"""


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
        open_video(B)
        at(49.2)
        names = page.locator("#lv-view .lv-look .lv-opt-label").all_inner_texts()
        check(names == ["Plain", "Kinetic Type", "Liquid Dream", "Neon Grid", "Particle Words", "Tunnel Flight"], f"galerij: {names}")
        time.sleep(1.0)
        alive = [page.evaluate(SPREAD, i) for i in range(page.locator(".lv-thumb").count())]
        check(len(alive) == 6 and min(alive) > 30, f"de plaatjes leven ({alive})")
        page.locator("#lv-view .lv-gallery").screenshot(path=os.path.join(uit, "1_galerij.png"))
        plain = page.evaluate(STAGE)
        # 2. each look draws something else; the same moment gives the same picture after a jump elsewhere
        for look in ("Neon Grid", "Tunnel Flight", "Liquid Dream"):
            pick(look)
            at(49.2)
            first = page.evaluate(STAGE)
            check(diff(plain, first) > 8, f"{look} tekent anders dan Plain (verschil {diff(plain, first):.1f})")
            at(120.0)
            at(10.0)
            at(49.2)
            again = page.evaluate(STAGE)
            check(diff(first, again) < 0.5, f"{look}: hetzelfde moment, hetzelfde beeld na een sprong ({diff(first, again):.2f})")
            page.locator(".lv-canvas").screenshot(path=os.path.join(uit, f"2_{look.replace(' ', '_')}.png"))
        # 3. the distance travelled, and a drop at light speed
        page.evaluate("async () => { window.__l7audio = await window.__lyricVideo.analyse(window.lyricEditorNow().id); }")
        tr = page.evaluate(f"""() => {{ const L = window.__lyricVideo;
          const plain = L.travelOf(({SCENE})('tunnel-flight', false)), drop = L.travelOf(({SCENE})('tunnel-flight', true));
          let up = true; for (let i = 1; i < drop.travel.length; i++) if (!(drop.travel[i] > drop.travel[i - 1])) up = false;
          const f = Math.round(58 * 30); return {{ up, plain: plain.speed[f], drop: drop.speed[f] }}; }}""")
        check(tr["up"] and tr["drop"] > 2 * tr["plain"], f"afgelegde weg groeit; drop {tr['drop']:.2f} tegen {tr['plain']:.2f} zonder")
        # 4. Liquid Dream: still to come ripples, the word being sung breaks through sharp; Neon Grid: chrome
        lq = page.evaluate(f"""() => {{ const L = window.__lyricVideo, sc = ({SCENE})('liquid-dream', false);
          const fr = L.frameOf(sc, 48.4); const w = (t) => (fr.items.find((i) => i.text === t && i.col[3] > 0.05 && !i.soft) || {{}}).warp;
          return {{ hath: w('Hathaway'), from: w('from') }}; }}""")
        check(lq["hath"] is not None and lq["hath"] < 0.05 and lq["from"] is not None and lq["from"] < 0.6,
              f"Liquid Dream: het gezongen woord is scherp ({lq})")
        lq2 = page.evaluate(f"""() => {{ const L = window.__lyricVideo, sc = ({SCENE})('liquid-dream', false);
          const fr = L.frameOf(sc, 46.0); return (fr.items.find((i) => i.text === 'Hathaway' && !i.soft) || {{}}).warp; }}""")
        check(lq2 is not None and lq2 > 0.5, f"Liquid Dream: een woord dat nog moet komen rimpelt ({lq2})")
        ng = page.evaluate(f"""() => {{ const L = window.__lyricVideo, sc = ({SCENE})('neon-grid', false);
          const fr = L.frameOf(sc, 49.2); return {{ chrome: !!fr.chrome, items: fr.items.filter((i) => i.chrome).length }}; }}""")
        check(ng["chrome"] and ng["items"] > 3, f"Neon Grid: chroomletters ({ng})")
        # 5. Tunnel Flight: at a page change the page before flies past big while the new one comes small
        fl = page.evaluate(f"""() => {{ const L = window.__lyricVideo, sc = ({SCENE})('tunnel-flight', false);
          const fr = L.frameOf(sc, 51.85); const s = (t) => Math.max(0, ...fr.items.filter((i) => i.text === t).map((i) => i.size));
          return {{ past: s('HATHAWAY'), coming: s('CLASS') }}; }}""")
        check(fl["past"] > 2 * fl["coming"] > 0, f"Tunnel Flight: de vorige pagina vliegt voorbij, de nieuwe komt aan ({fl})")
        # 6. renders
        open_video(C)
        pick("Neon Grid", "16:9", "1080p")
        secs, msg = render()
        print("   ", msg, flush=True)
        check("is ready" in msg, f"Trip-hop 5:04 (ACE) met Neon Grid, 16:9 ({secs:.0f} s)")
        f = os.path.join(lib, C, "video-neon-grid-16x9-1080p.mp4")
        if os.path.isfile(f):
            check(abs(float(probe(f)["format"]["duration"]) - DUR[C]) < 0.2, "lengte klopt")
            mbps = os.path.getsize(f) * 8 / DUR[C] / 1e6  # 22 Dec: 8 Mb/s is enough for a calm look (was 12)
            check(mbps < 9.5, f"Neon Grid krijgt 8 Mb/s ({mbps:.1f} Mb/s, {os.path.getsize(f) / 1e6:.0f} MB)")
            result["C"] = {"msg": msg, "bytes": os.path.getsize(f)}
            stills(f, "C_neon", [30, 95, 180, 290])
        open_video(B)
        pick("Tunnel Flight", "9:16", "1080p")
        secs, msg = render()
        print("   ", msg, flush=True)
        check("is ready" in msg, f"Rehab (YuE2, 3:31) met Tunnel Flight, 9:16 ({secs:.0f} s)")
        f = os.path.join(lib, B, "video-tunnel-flight-9x16-1080p.mp4")
        if os.path.isfile(f):
            pr = probe(f)
            v = next(s for s in pr["streams"] if s["codec_type"] == "video")
            check((v["width"], v["height"]) == (1080, 1920) and abs(float(pr["format"]["duration"]) - DUR[B]) < 0.2,
                  "9:16 en de lengte van het nummer")
            result["B"] = {"msg": msg, "bytes": os.path.getsize(f)}
            stills(f, "B_tunnel", [20, 51.8, 72, 180])
        open_video(A)
        pick("Liquid Dream", "16:9", "4K")
        secs, msg = render()
        print("   ", msg, flush=True)
        check("is ready" in msg, f"Paper Boats met Liquid Dream in 4K ({secs:.0f} s)")
        f = os.path.join(lib, A, "video-liquid-dream-16x9-4k.mp4")
        if os.path.isfile(f):
            pr = probe(f)
            v = next(s for s in pr["streams"] if s["codec_type"] == "video")
            check((v["width"], v["height"]) == (3840, 2160), "4K")
            mbps = os.path.getsize(f) * 8 / DUR[A] / 1e6  # 22 Dec: a busy look in 4K keeps 40 Mb/s
            check(mbps > 33, f"Liquid Dream in 4K krijgt 40 Mb/s ({mbps:.1f} Mb/s)")
            result["A"] = {"msg": msg, "bytes": os.path.getsize(f)}
            stills(f, "A_liquid", [2, 10, 22, 40])
        open_video(D)
        pick("Liquid Dream", "1:1", "1080p")
        secs, msg = render()
        print("   ", msg, flush=True)
        check("is ready" in msg, f"Rock YuE2 met Liquid Dream, 1:1 ({secs:.0f} s)")
        f = os.path.join(lib, D, "video-liquid-dream-1x1-1080p.mp4")
        if os.path.isfile(f):
            check(abs(float(probe(f)["format"]["duration"]) - DUR[D]) < 0.2, "lengte klopt")
            result["D"] = {"msg": msg, "bytes": os.path.getsize(f)}
            stills(f, "D_liquid", [30, 90, 150])
        check(not errors, f"geen fouten in de pagina ({errors[:3]})")
        b.close()
finally:
    srv.terminate()
    try:
        srv.wait(10)
    except subprocess.TimeoutExpired:
        srv.kill()
    log.close()
    with open(os.path.join(uit, "e2e_l7.json"), "w", encoding="utf-8") as fh:
        json.dump({"result": result, "fouten": fouten}, fh, indent=1, ensure_ascii=False)
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + ("ALLES GROEN" if not fouten else f"{len(fouten)} FOUT(EN)"), flush=True)
sys.exit(1 if fouten else 0)
