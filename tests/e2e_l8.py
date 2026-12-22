"""Eindtest LRC-module L8: eigen looks en looks van de community, in de echte pagina (Edge, headless, met de grafische
kaart). Een studio op poort 7871 met een tijdelijke bibliotheek; niets van de echte bibliotheek wordt gebruikt.

  py -3.13 tests\\e2e_l8.py <studio-python> <studiomap> <proeven\\uit-map> <uitmap>

Controleert: "Add a look…" installeert een zip (de testlook Test Pulse in een map my-pulse), die komt in de galerij met
"yours", wordt gekozen en tekent; na herladen is hij er nog; dezelfde zip nog eens = eerst vragen, dan vervangen; een zip
met een pad buiten de map of met JavaScript wordt geweigerd met de reden; "Share" geeft een zip met de look; renderen
met de eigen look; "Remove" haalt hem weg en het project valt terug op Plain.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

from playwright.sync_api import sync_playwright

py, studio, bron, uit = sys.argv[1:5]
os.makedirs(uit, exist_ok=True)
tmp = tempfile.mkdtemp(prefix="ace_l8_ui_")
lib = os.path.join(tmp, "library")
EID, SRC, WF, TITLE = "20261222-000000-71", os.path.join(bron, "lrc", "paper_boats"), "dtw_woorden_skip.words.json", "Paper Boats"
d = os.path.join(lib, EID)
os.makedirs(d)
shutil.copy2(os.path.join(SRC, "audio.flac"), os.path.join(d, "audio.flac"))
meta = json.load(open(os.path.join(SRC, "meta.json"), encoding="utf-8"))
words = json.load(open(os.path.join(SRC, WF), encoding="utf-8"))
dur = float(meta.get("duration") or words.get("duration") or 50.0)
doc = {"v": 1, "how": "after", "model": "standard", "language": "en", "duration": dur, "made": "2026-12-22T12:00:00",
       "seconds": 15.0, "lines": words["lines"]}
for f in ("words.json", "words.auto.json"):
    with open(os.path.join(d, f), "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
meta.update({"id": EID, "title": TITLE, "duration": dur, "created": "2026-12-22T12:00:00", "peaks": meta.get("peaks") or [0.5] * 600,
             "lyric_timing": {"v": 1, "how": "after", "made": "2026-12-22T12:00:00", "lines": len(doc["lines"]),
                              "words": sum(len(ln["words"]) for ln in doc["lines"])}})
meta.pop("project", None)
if not meta.get("lyrics"):
    meta["lyrics"] = "\n".join(ln["text"] for ln in doc["lines"])
with open(os.path.join(d, "meta.json"), "w", encoding="utf-8") as f:
    json.dump(meta, f)

# the zips: the test look Test Pulse in a folder "my-pulse" (as Windows zips a folder), one with a path out of its folder,
# one with JavaScript
zips = os.path.join(tmp, "zips")
os.makedirs(zips)
pulse = os.path.join(studio, "tests", "fixtures", "looks", "test-pulse")
GOOD = os.path.join(zips, "my-pulse.zip")
with zipfile.ZipFile(GOOD, "w") as z:
    for n in os.listdir(pulse):
        z.write(os.path.join(pulse, n), f"my-pulse/{n}")
EVIL = os.path.join(zips, "evil.zip")
with zipfile.ZipFile(EVIL, "w") as z:
    z.writestr("look.json", open(os.path.join(pulse, "look.json"), encoding="utf-8").read())
    z.writestr("../../evil.glsl", "vec3 background(vec2 uv) { return vec3(1.0); }")
SCRIPT = os.path.join(zips, "script.zip")
with zipfile.ZipFile(SCRIPT, "w") as z:
    for n in os.listdir(pulse):
        z.write(os.path.join(pulse, n), f"sneaky/{n}")
    z.writestr("sneaky/run.js", "fetch('/api/library')")

BASE = "http://127.0.0.1:7871"
fouten = []


def check(ok, what):
    print(("OK   " if ok else "FOUT ") + what, flush=True)
    if not ok:
        fouten.append(what)


def get(path):
    return json.load(urllib.request.urlopen(BASE + path))


env = dict(os.environ, MUSICLAB_LIBRARY=lib, MUSICLAB_PORT="7871", PYTHONIOENCODING="utf-8")
env.pop("MUSICLAB_LOOKS", None)
log = open(os.path.join(uit, "server.log"), "w", encoding="utf-8")
srv = subprocess.Popen([py, "-m", "app.server"], cwd=studio, env=env, stdout=log, stderr=subprocess.STDOUT)
STAGE = """() => { const c = document.querySelector('.lv-canvas'); const g = document.createElement('canvas'); g.width = 96; g.height = 54;
  const x = g.getContext('2d'); x.drawImage(c, 0, 0, 96, 54); return Array.from(x.getImageData(0, 0, 96, 54).data); }"""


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
        ctx = b.new_context(viewport={"width": 1600, "height": 950}, accept_downloads=True)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "400" not in m.text
                and "409" not in m.text else None)  # the refused zips answer 400/409 on purpose

        def open_video():
            page.goto(BASE + "/")
            page.wait_for_selector(".card", state="attached", timeout=30000)
            try:  # after a reload the studio opens the tab that was open
                page.wait_for_selector("#lv-view .le-word", timeout=6000)
                time.sleep(1.5)
                return
            except Exception:
                pass
            page.locator(".card", has_text=TITLE).first.locator('[data-act="more"]').click()
            page.get_by_text("Make a lyric video…", exact=True).click()
            page.wait_for_selector("#lv-view .le-word", timeout=30000)
            time.sleep(1.5)

        def window():  # our own message window: its text, then OK
            page.wait_for_selector("#ask-dialog[open]", timeout=10000)
            text = page.locator("#ask-dialog").inner_text()
            page.locator("#ask-ok").click()
            time.sleep(0.6)
            return text

        def names():
            return page.locator("#lv-view .lv-look .lv-opt-label").all_inner_texts()

        open_video()
        page.evaluate("window.lyricEditorSeek(12.5)")
        time.sleep(1.0)
        plain = page.evaluate(STAGE)
        check(len(names()) == 6 and "Test Pulse" not in names(), f"galerij zonder eigen looks: {names()}")
        # 1. add a look from a zip
        page.set_input_files("#lv-view .lv-lookzip", GOOD)
        time.sleep(2.0)
        check("Test Pulse" in names(), f"de look staat in de galerij: {names()}")
        card = page.locator("#lv-view .lv-look", has_text="Test Pulse").first
        check("added by you" in card.inner_text(), "met “added by you”")
        check(get(f"/api/library/{EID}/lyricvideo")["project"]["look"] == "my-pulse", "en is gekozen voor dit project")
        check(os.path.isfile(os.path.join(lib, "_looks", "my-pulse", "look.json")), "in library\\_looks\\my-pulse")
        page.locator("#lv-view .lv-looktools").scroll_into_view_if_needed()
        page.locator("#lv-view .lv-side").screenshot(path=os.path.join(uit, "1_galerij_eigen_look.png"))
        page.evaluate("window.lyricEditorSeek(12.5)")
        time.sleep(1.2)
        mine = page.evaluate(STAGE)
        check(diff(plain, mine) > 8, f"hij tekent iets anders dan Plain (verschil {diff(plain, mine):.1f})")
        # 2. after a reload it is still there
        open_video()
        check("Test Pulse" in names(), "na herladen is hij er nog")
        # 3. the same zip again: first asked, then replaced
        page.set_input_files("#lv-view .lv-lookzip", GOOD)
        text = window()
        check("Replace your look" in text and "Test Pulse" in text, f"dezelfde look nog eens: eerst gevraagd ({text[:70]})")
        time.sleep(1.5)
        check(names().count("Test Pulse") == 1, "en vervangen, niet dubbel")
        # 4. refused zips, with the reason
        page.set_input_files("#lv-view .lv-lookzip", EVIL)
        text = window()
        check("cannot be added" in text and "leaves the look" in text, f"pad buiten de map geweigerd ({text[:90]})")
        page.set_input_files("#lv-view .lv-lookzip", SCRIPT)
        text = window()
        check("run.js" in text, f"JavaScript geweigerd ({text[:90]})")
        check(not os.path.exists(os.path.join(tmp, "evil.glsl")) and not os.path.exists(os.path.join(lib, "evil.glsl")),
              "niets buiten de map geschreven")
        check(sorted(os.listdir(os.path.join(lib, "_looks"))) == ["my-pulse"], "geen resten in library\\_looks")
        # 4b. the prompt for an AI assistant, in our own window
        page.locator("#lv-view .lv-ailook").click()
        page.wait_for_selector("#ask-dialog[open]", timeout=10000)
        title = page.locator("#ask-title").inner_text()
        prompt = page.locator("#ask-fields textarea").input_value()
        check(title == "Make a look with AI" and "LOOK.JSON" in prompt and "Add a look" in prompt,
              f"Make a look with AI: de prompt staat erin ({len(prompt)} tekens)")
        page.locator("#ask-extra").click()
        time.sleep(0.5)
        said = page.locator("#ask-text").inner_text()
        check("Copied" in said or "Ctrl+C" in said, f"Copy zegt wat er gebeurde ({said[:50]})")
        page.locator("#ask-ok").click()
        time.sleep(0.4)
        # 5. share
        with page.expect_download() as dl:
            page.locator("#lv-view .lv-sharelook").click()
        got = os.path.join(uit, "shared.zip")
        dl.value.save_as(got)
        with zipfile.ZipFile(got) as z:
            check("my-pulse/look.json" in z.namelist(), f"Share geeft de look als zip ({z.namelist()})")
        # 6. render with your own look
        t0 = time.time()
        page.locator("#lv-view .lv-go").click()
        page.wait_for_selector("#lv-view .lv-progress.done, #lv-view .lv-progress.error", timeout=600000)
        msg = page.locator("#lv-view .lv-msg").inner_text()
        print("   ", msg, flush=True)
        check("is ready" in msg and os.path.isfile(os.path.join(lib, EID, "video-my-pulse-16x9-1080p.mp4")),
              f"renderen met de eigen look ({time.time() - t0:.0f} s)")
        # 7. remove it: asked first, gone, the project back on Plain
        page.locator("#lv-view .lv-removelook").click()
        text = window()
        check("Remove the look" in text, f"verwijderen: eerst gevraagd ({text[:60]})")
        time.sleep(1.5)
        check("Test Pulse" not in names(), f"weg uit de galerij: {names()}")
        check(get(f"/api/library/{EID}/lyricvideo")["project"]["look"] == "plain", "het project valt terug op Plain")
        check(not os.path.exists(os.path.join(lib, "_looks", "my-pulse")), "de map is weg")
        check(os.path.isfile(os.path.join(lib, EID, "video-my-pulse-16x9-1080p.mp4")), "de video blijft")
        check(not errors, f"geen fouten in de pagina ({errors[:3]})")
        b.close()
finally:
    srv.terminate()
    try:
        srv.wait(10)
    except subprocess.TimeoutExpired:
        srv.kill()
    log.close()
    with open(os.path.join(uit, "e2e_l8.json"), "w", encoding="utf-8") as fh:
        json.dump({"fouten": fouten}, fh, indent=1, ensure_ascii=False)
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + ("ALLES GROEN" if not fouten else f"{len(fouten)} FOUT(EN)"), flush=True)
sys.exit(1 if fouten else 0)
