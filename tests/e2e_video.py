"""Eindtest LRC-module L3 + L4: het tabblad Lyric Video en renderen, in de echte pagina (Edge, headless, met de
grafische kaart). Start een studio op poort 7871 met een tijdelijke bibliotheek (kopieën van proefnummers), en stopt
hem weer. Niets van de echte bibliotheek wordt gebruikt.

  py -3.13 tests\\e2e_video.py <studio-python> <studiomap> <proeven\\uit-map> <uitmap>

<proeven\\uit-map>: lang\\{triphop,rehab,rock_yue2} (audio.flac, meta.json, studio.words.json) en lrc\\paper_boats
(audio.flac, meta.json, dtw_woorden_skip.words.json). Lange nummers en YuE2 zitten erbij (les van 21 dec).
Controleert: tabbladen (openen, wisselen, sluiten, terug na herladen), de editor in het tabblad, de drie formaten en
4K (ffprobe: H.264 + AAC, juiste maat en lengte), de kaartbewaking met een echte "Time the lyrics"-taak (de taak wacht
op de video, de video wacht op de taak), en geen fouten in de pagina.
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
tmp = tempfile.mkdtemp(prefix="ace_l3_ui_")
lib = os.path.join(tmp, "library")
SONGS = [  # id, map, timing-bestand, titel
    ("20261221-000000-11", os.path.join(bron, "lang", "triphop"), "studio.words.json", "Trip-hop five minutes"),
    # studio2: the timing of 21 Dec afternoon, with 3 lines the model did not find (24-26, not sung in this cover)
    ("20261221-000000-12", os.path.join(bron, "lang", "rehab"), "studio2.words.json", "Rehab cover"),
    ("20261221-000000-13", os.path.join(bron, "lang", "rock_yue2"), "studio.words.json", "Rock YuE2"),
    ("20261221-000000-14", os.path.join(bron, "lrc", "paper_boats"), "dtw_woorden_skip.words.json", "Paper Boats"),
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
                 "peaks": meta.get("peaks") or [0.5] * 600, "project": None,
                 "lyric_timing": {"v": 1, "how": "after", "made": "2026-12-21T12:00:00", "lines": len(doc["lines"]),
                                  "words": sum(len(ln["words"]) for ln in doc["lines"])}})
    meta.pop("project")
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


def post(path, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-Music-Lab": "1"})
    return json.load(urllib.request.urlopen(req))


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "stream=codec_name,codec_type,width,height,avg_frame_rate:format=duration,size", "-of", "json",
                          path], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def stills(path, name, times):
    for t in times:
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{t:.2f}", "-i", path,
                        "-frames:v", "1", "-vf", "scale='min(960,iw)':-2", os.path.join(uit, f"{name}_{int(t):03d}s.png")],
                       check=True)


env = dict(os.environ, MUSICLAB_LIBRARY=lib, MUSICLAB_PORT="7871", PYTHONIOENCODING="utf-8")
log = open(os.path.join(uit, "server.log"), "w", encoding="utf-8")
srv = subprocess.Popen([py, "-m", "app.server"], cwd=studio, env=env, stdout=log, stderr=subprocess.STDOUT)
result = {}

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
            card = page.locator(".card", has_text=TITLE[eid]).first
            card.locator('[data-act="more"]').click()
            page.get_by_text("Make a lyric video…", exact=True).click()
            page.wait_for_selector("#lv-view .le-word", timeout=30000)
            page.wait_for_function("() => document.querySelector('.lv-canvas').width > 10", timeout=10000)
            time.sleep(1.0)

        def seek(t):
            page.evaluate(f"window.lyricEditorSeek({t})")
            time.sleep(0.4)

        def pick(group, label):
            page.locator(f"#lv-view .{group} .lv-opt", has_text=label).first.click()
            time.sleep(0.6)

        # 1. the tab of A (ACE, 5:04)
        open_video(A)
        check(page.locator("#lv-tabs .lv-tab").count() == 2, "tabbladen: Library + Lyric video — A")
        check("Trip-hop" in page.locator("#lv-tabs .lv-tab.active").inner_text(), "het tabblad van A is actief")
        check(page.locator("#lv-view .le-lines li").count() == 33, "de 33 regels staan naast het voorbeeld")
        check(page.locator(".layout").is_hidden(), "de studio zelf is verborgen achter het tabblad")
        seek(60.0)
        page.screenshot(path=os.path.join(uit, "1_tab_16x9.png"))
        page.locator("#lv-view .lv-safe-switch input").check()
        pick("lv-formats", "9:16")
        seek(61.0)
        page.screenshot(path=os.path.join(uit, "2_tab_9x16_safe.png"))
        pick("lv-formats", "1:1")
        pick("lv-fonts", "Anton")
        seek(62.0)
        page.screenshot(path=os.path.join(uit, "3_tab_1x1_anton.png"))
        pick("lv-fonts", "Playfair")
        seek(95.0)
        page.screenshot(path=os.path.join(uit, "4_tab_1x1_playfair.png"))
        pick("lv-fonts", "Montserrat")
        pick("lv-formats", "16:9")
        time.sleep(1.0)
        proj = get(f"/api/library/{A}/lyricvideo")["project"]
        check((proj["format"], proj["font"]) == ("16:9", ""), f"het project bewaarde zichzelf ({proj['format']}, '{proj['font']}')")

        # 2. a second tab (YuE2 cover), back to A: the position stays
        open_video(B)
        check(page.locator("#lv-tabs .lv-tab").count() == 3, "drie tabbladen")
        page.locator("#lv-view .lv-formats .lv-opt", has_text="9:16").first.click()
        time.sleep(0.6)
        seek(40.0)
        page.locator("#lv-tabs .lv-tab-name", has_text=TITLE[A]).click()
        page.wait_for_function(f"() => window.lyricEditorNow() && window.lyricEditorNow().id === '{A}'", timeout=15000)
        pos = page.evaluate("window.lyricEditorNow().t")
        check(abs(pos - 95.0) < 0.6, f"terug naar A: waar je stond ({pos:.2f} s)")
        tabs = get("/api/lyricvideo/tabs")
        check(tabs == {"open": [A, B], "active": A}, f"open tabbladen bewaard op de server ({tabs})")

        # 3. render D in 16:9 4K (50 s): the whole road, timed
        open_video(D)
        pick("lv-sizes", "4K")

        def render(eid, timeout=900):
            t0 = time.time()
            page.locator("#lv-view .lv-go").click()
            page.wait_for_selector("#lv-view .lv-progress.done, #lv-view .lv-progress.error", timeout=timeout * 1000)
            msg = page.locator("#lv-view .lv-msg").inner_text()
            return time.time() - t0, msg

        secs, msg = render(D)
        print("   ", msg, flush=True)
        check("is ready" in msg, f"D 4K klaar in {secs:.0f} s")
        f = os.path.join(lib, D, "video-plain-16x9-4k.mp4")
        if os.path.isfile(f):
            pr = probe(f)
            v = next(s for s in pr["streams"] if s["codec_type"] == "video")
            a = [s for s in pr["streams"] if s["codec_type"] == "audio"]
            check((v["codec_name"], v["width"], v["height"]) == ("h264", 3840, 2160), f"4K: h264 3840×2160 ({v})")
            check(a and a[0]["codec_name"] == "aac", "met geluid (AAC)")
            check(abs(float(pr["format"]["duration"]) - DUR[D]) < 0.2, f"lengte = het nummer ({pr['format']['duration']} / {DUR[D]})")
            result["D_4k"] = {"seconds": round(secs, 1), "mb": round(int(pr["format"]["size"]) / 1e6, 1), "msg": msg}
            stills(f, "D_4k", [2, 12, 30, DUR[D] - 0.6])
        else:
            check(False, "D 4K: geen mp4")

        # 4. render B (YuE2 cover, 3:31) in 9:16 while a real job waits for the card: "Time the lyrics" of C
        page.locator("#lv-tabs .lv-tab-name", has_text=TITLE[B]).click()
        page.wait_for_function(f"() => window.lyricEditorNow() && window.lyricEditorNow().id === '{B}'", timeout=15000)
        time.sleep(0.8)
        # lines the model did not find (not sung in this cover) stay out of the video
        note = page.locator("#lv-view .lv-lostnote")
        check(note.is_visible() and note.inner_text().startswith("3 of 38 lines are not in the video"),
              f"het tabblad meldt de weggelaten regels ({note.inner_text()[:40] if note.is_visible() else 'niet zichtbaar'})")
        SCENE = """(t) => { const L = window.__lyricVideo, n = window.lyricEditorNow();
          const sc = L.makeScene({ words: n.words, lines: n.lines, T: n.T, early: n.early, dur: n.dur, audio: null,
            title: "x" }, { look: "plain", font: "", format: "9:16", made_with: true }, 1080, 1920);
          return { lines: [...new Set(sc.layout.pages.map((p) => p.line))], items: L.frameOf(sc, t).items.map((i) => i.text) }; }"""
        s = page.evaluate(SCENE, 145.5)
        check(not {24, 25, 26} & set(s["lines"]) and len(s["lines"]) == 35, f"regels 24-26 niet in de video ({len(s['lines'])} regels)")
        check(s["items"] == [], f"op 2:25,5 geen tekst in beeld ({s['items'][:4]})")
        page.locator("#lv-view .lv-go").click()
        page.wait_for_function("() => /% ·/.test(document.querySelector('#lv-view .lv-msg').textContent)", timeout=60000)
        job = post(f"/api/library/{C}/timing", {"replace_edited": True})
        time.sleep(1.5)
        q = [j for j in get("/api/queue") if j["id"] == job["id"]]
        check(q and q[0]["state"] == "queued" and "lyric video" in q[0]["stage"],
              f"de taak wacht op de video ({q[0]['state'] if q else '?'}: {q[0]['stage'] if q else '?'})")
        check("%" in page.locator("#lv-tabs .lv-tab.active").inner_text(), "het tabblad toont de voortgang")
        page.wait_for_selector("#lv-view .lv-progress.done, #lv-view .lv-progress.error", timeout=900000)
        msg = page.locator("#lv-view .lv-msg").inner_text()
        print("   ", msg, flush=True)
        check("is ready" in msg, "B 9:16 klaar")
        f = os.path.join(lib, B, "video-plain-9x16-1080p.mp4")
        if os.path.isfile(f):
            pr = probe(f)
            v = next(s for s in pr["streams"] if s["codec_type"] == "video")
            check((v["width"], v["height"]) == (1080, 1920), f"9:16 = 1080×1920 ({v['width']}×{v['height']})")
            check(abs(float(pr["format"]["duration"]) - DUR[B]) < 0.2, f"lengte = het nummer ({pr['format']['duration']} / {DUR[B]})")
            result["B_9x16"] = {"mb": round(int(pr["format"]["size"]) / 1e6, 1), "msg": msg}
            stills(f, "B_9x16", [20, 45, 90, 144.2, 145.5, 150, DUR[B] - 0.6])
        # the job runs now; a render asked for meanwhile waits for it
        for _ in range(40):
            q = [j for j in get("/api/queue") if j["id"] == job["id"]]
            if q and q[0]["state"] != "queued":
                break
            time.sleep(0.5)
        check(q and q[0]["state"] == "running", f"na de video loopt de taak ({q[0]['state'] if q else '?'})")
        page.locator("#lv-tabs .lv-tab-name", has_text=TITLE[A]).click()
        page.wait_for_function(f"() => window.lyricEditorNow() && window.lyricEditorNow().id === '{A}'", timeout=15000)
        time.sleep(0.8)
        page.locator("#lv-view .lv-go").click()
        time.sleep(2.5)
        waiting = page.locator("#lv-view .lv-msg").inner_text()
        running_now = [j for j in get("/api/queue") if j["id"] == job["id"] and j["state"] == "running"]
        if running_now:
            check("Waiting for" in waiting, f"de video wacht op de taak ({waiting})")
        else:
            print("    (de taak was al klaar: wachten niet gezien)", flush=True)
        # 5. A (ACE, 5:04) in 16:9 1080p, after the job
        page.wait_for_selector("#lv-view .lv-progress.done, #lv-view .lv-progress.error", timeout=1200000)
        msg = page.locator("#lv-view .lv-msg").inner_text()
        print("   ", msg, flush=True)
        check("is ready" in msg, "A 16:9 klaar (na de taak)")
        f = os.path.join(lib, A, "video-plain-16x9-1080p.mp4")
        if os.path.isfile(f):
            pr = probe(f)
            v = next(s for s in pr["streams"] if s["codec_type"] == "video")
            check((v["width"], v["height"]) == (1920, 1080), "16:9 = 1920×1080")
            check(abs(float(pr["format"]["duration"]) - DUR[A]) < 0.2, f"lengte = het nummer ({pr['format']['duration']} / {DUR[A]})")
            result["A_16x9"] = {"mb": round(int(pr["format"]["size"]) / 1e6, 1), "msg": msg}
            stills(f, "A_16x9", [10, 45, 60, 120, 200, DUR[A] - 0.6])
        jq = get(f"/api/jobs/{job['id']}")
        check(jq["state"] == "done", f"de timing-taak van C is klaar ({jq['state']} {jq.get('error', '')})")

        # 6. C (YuE2 rock 3:04) in 1:1, with "Made with" off
        open_video(C)
        pick("lv-formats", "1:1")
        page.locator("#lv-view .lv-made input").uncheck()
        time.sleep(0.6)
        page.locator("#lv-view .lv-go").click()
        page.wait_for_selector("#lv-view .lv-progress.done, #lv-view .lv-progress.error", timeout=900000)
        msg = page.locator("#lv-view .lv-msg").inner_text()
        print("   ", msg, flush=True)
        check("is ready" in msg, "C 1:1 klaar")
        f = os.path.join(lib, C, "video-plain-1x1-1080p.mp4")
        if os.path.isfile(f):
            pr = probe(f)
            v = next(s for s in pr["streams"] if s["codec_type"] == "video")
            check((v["width"], v["height"]) == (1080, 1080), "1:1 = 1080×1080")
            result["C_1x1"] = {"mb": round(int(pr["format"]["size"]) / 1e6, 1), "msg": msg}
            stills(f, "C_1x1", [15, 60, DUR[C] - 0.6])
        page.screenshot(path=os.path.join(uit, "5_na_renders.png"))
        check(page.locator("#lv-view .lv-vlist li").count() == 1, "de video staat in de lijst van het nummer")

        # placing a left-out line by hand brings it back in the video (B, line 24: choose its first word, press →)
        page.locator("#lv-tabs .lv-tab-name", has_text=TITLE[B]).click()
        page.wait_for_function(f"() => window.lyricEditorNow() && window.lyricEditorNow().id === '{B}'", timeout=15000)
        time.sleep(0.8)
        k24 = page.evaluate("window.lyricEditorNow().lines[24].first")
        page.evaluate(f"window.lyricEditorSeek(window.lyricEditorNow().T[{k24}][0])")
        page.locator(f'#lv-view .le-word[data-k="{k24}"]').click()
        page.keyboard.press("ArrowRight")
        time.sleep(1.5)
        s = page.evaluate(SCENE, 145.5)
        check(24 in s["lines"] and page.locator("#lv-view .lv-lostnote").inner_text().startswith("2 of 38"),
              f"een geplaatste regel komt terug in de video ({len(s['lines'])} regels)")
        page.locator("#lv-tabs .lv-tab-name", has_text=TITLE[C]).click()
        page.wait_for_function(f"() => window.lyricEditorNow() && window.lyricEditorNow().id === '{C}'", timeout=15000)
        time.sleep(0.8)
        # 7. reload = a restart for the page: the same tabs come back
        page.reload()
        page.wait_for_selector("#lv-view .le-word", timeout=30000)
        time.sleep(1.0)
        names = page.locator("#lv-tabs .lv-tab").all_inner_texts()
        check(len(names) == 5 and "Rock YuE2" in page.locator("#lv-tabs .lv-tab.active").inner_text(),
              f"na herladen dezelfde tabbladen, C actief ({len(names)})")
        page.screenshot(path=os.path.join(uit, "6_na_herladen.png"))
        # Download ▾ on the library card offers the video
        page.locator("#lv-tabs .lv-tab", has_text="Library").first.click()
        time.sleep(0.5)
        page.locator(".card", has_text=TITLE[C]).first.locator('[data-act="download"]').click()
        check(page.get_by_text("Lyric video 1:1 1080p (MP4)").count() == 1, "Download ▾ biedt de video aan")
        page.keyboard.press("Escape")
        # close a tab
        page.locator("#lv-tabs .lv-tab", has_text=TITLE[D]).locator(".lv-tab-x").click()
        time.sleep(0.8)
        check(page.locator("#lv-tabs .lv-tab").count() == 4, "een tabblad sluiten")
        check(not errors, f"geen fouten in de pagina ({errors[:3]})")
        b.close()
finally:
    srv.terminate()
    try:
        srv.wait(10)
    except subprocess.TimeoutExpired:
        srv.kill()
    log.close()
    with open(os.path.join(uit, "e2e_video.json"), "w", encoding="utf-8") as fh:
        json.dump({"result": result, "fouten": fouten}, fh, indent=1, ensure_ascii=False)
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + ("ALLES GROEN" if not fouten else f"{len(fouten)} FOUT(EN)"), flush=True)
sys.exit(1 if fouten else 0)
