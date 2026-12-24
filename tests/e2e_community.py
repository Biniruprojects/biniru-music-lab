"""Eindtest v1.2: community-looks in de echte pagina (Edge, headless). Een studio op poort 7871 met een tijdelijke
bibliotheek (één nummer) en een lege modelmap (ACE laadt niets); "GitHub" is een lokale webserver op de looks-repo
zelf, zodat de studio precies de index.json en de zips leest die de tools van die repo bouwden.

  py -3.13 tests\\e2e_community.py <studio-python> <studiomap> <proeven\\uit-map> <looks-repo> <uitmap>

Controleert: Browse toont de looks van de lijst, Add zet er een in de galerij ("from the community", zonder Share with
the community), een eigen look krijgt Share with the community…, en dat venster opent de juiste formulierlink.
"""
import functools
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile

from playwright.sync_api import sync_playwright

py, studio, bron, repo, uit = sys.argv[1:6]
os.makedirs(uit, exist_ok=True)
tmp = tempfile.mkdtemp(prefix="ace_community_ui_")
lib = os.path.join(tmp, "library")
EID, SRC = "20261223-000000-31", os.path.join(bron, "lrc", "paper_boats")
d = os.path.join(lib, EID)
os.makedirs(d)
shutil.copy2(os.path.join(SRC, "audio.flac"), os.path.join(d, "audio.flac"))
meta = json.load(open(os.path.join(SRC, "meta.json"), encoding="utf-8"))
words = json.load(open(os.path.join(SRC, "dtw_woorden_skip.words.json"), encoding="utf-8"))
dur = float(meta.get("duration") or words.get("duration") or 50.0)
doc = {"v": 1, "how": "after", "model": "standard", "language": "en", "duration": dur, "made": "2026-12-23T09:00:00",
       "seconds": 15.0, "lines": words["lines"]}
for f in ("words.json", "words.auto.json"):
    json.dump(doc, open(os.path.join(d, f), "w", encoding="utf-8"))
meta.update({"id": EID, "title": "Paper Boats", "duration": dur, "created": "2026-12-23T09:00:00",
             "peaks": meta.get("peaks") or [0.5] * 600,
             "lyric_timing": {"v": 1, "how": "after", "made": "2026-12-23T09:00:00", "lines": len(doc["lines"]),
                              "words": sum(len(ln["words"]) for ln in doc["lines"])}})
meta.pop("project", None)
meta["lyrics"] = meta.get("lyrics") or "\n".join(ln["text"] for ln in doc["lines"])
json.dump(meta, open(os.path.join(d, "meta.json"), "w", encoding="utf-8"))
mine = os.path.join(tmp, "mine-test.zip")
with zipfile.ZipFile(mine, "w", zipfile.ZIP_DEFLATED) as z:
    look = json.load(open(os.path.join(repo, "looks", "paper-dahlia", "look.json"), encoding="utf-8"))
    look.update(name="Mine Test", author="Zoë & Co")
    z.writestr("mine-test/look.json", json.dumps(look))
    for n in ("dahlia.glsl", "paper-print.glsl", "LICENSE.txt"):
        z.write(os.path.join(repo, "looks", "paper-dahlia", n), f"mine-test/{n}")

fouten = []


def check(ok, what):
    print(("OK   " if ok else "FOUT ") + what, flush=True)
    if not ok:
        fouten.append(what)


http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
gh = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(http.server.SimpleHTTPRequestHandler,
                                                                         directory=repo))
threading.Thread(target=gh.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:7871"
env = {k: v for k, v in os.environ.items() if not k.startswith(("MUSICLAB_", "ACE_STUDIO_"))}
env.update(MUSICLAB_LIBRARY=lib, MUSICLAB_MODELS=os.path.join(tmp, "models"), MUSICLAB_PORT="7871",
           MUSICLAB_COMMUNITY_URL=f"http://127.0.0.1:{gh.server_address[1]}/", MUSICLAB_ACE_ROOT=os.environ.get(
               "MUSICLAB_ACE_ROOT", ""), MUSICLAB_YUE_HOME=os.path.join(tmp, "geen-yue"),
           MUSICLAB_FLASH_HOME=os.path.join(tmp, "geen-flash"), PYTHONIOENCODING="utf-8")
log = open(os.path.join(uit, "server.log"), "w", encoding="utf-8")
srv = subprocess.Popen([py, "-m", "app.server"], cwd=studio, env=env, stdout=log, stderr=subprocess.STDOUT)
try:
    for _ in range(180):
        try:
            if json.load(urllib.request.urlopen(BASE + "/api/status")).get("ready"):
                break
        except OSError:
            pass
        time.sleep(1)
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True,
                              args=["--enable-gpu", "--ignore-gpu-blocklist", "--use-angle=d3d11"])
        page = b.new_page(viewport={"width": 1600, "height": 950})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "WebGL" not in m.text else None)
        page.goto(BASE + "/")
        page.wait_for_selector(".card", state="attached", timeout=30000)
        time.sleep(1.5)
        if not page.locator(".card").first.is_visible():  # no ACE-Step model: the page opened Models & settings
            page.locator("#models-panel").get_by_role("button", name="Close").first.click()
        page.wait_for_selector(".card", timeout=10000)
        time.sleep(0.4)
        page.locator(".card", has_text="Paper Boats").first.locator('[data-act="more"]').click()
        page.get_by_text("Make a lyric video…", exact=True).click()
        page.wait_for_selector("#lv-view .lv-browselooks", timeout=30000)
        time.sleep(1.0)
        # ---------------------------------------------------------------- Browse + Add
        page.locator("#lv-view .lv-browselooks").click()
        page.wait_for_selector("dialog.lv-community .lv-com-card", timeout=20000)
        cards = page.locator("dialog.lv-community .lv-com-card strong").all_inner_texts()
        check(sorted(cards) == ["Paper Dahlia", "Pick Highway"], f"Browse toont de lijst van de repo: {cards}")
        check("2 looks from the community" in page.locator("dialog.lv-community .lv-com-intro").inner_text(),
              "de uitleg telt ze")
        page.screenshot(path=os.path.join(uit, "browse.png"))
        card = page.locator("dialog.lv-community .lv-com-card", has_text="Paper Dahlia")
        card.get_by_role("button", name="Add").click()
        page.wait_for_function("() => [...document.querySelectorAll('dialog.lv-community .lv-com-card')]"
                               ".some(c => c.textContent.includes('Paper Dahlia') && c.textContent.includes('✓ Added'))",
                               timeout=20000)
        check(True, "Add: de kaart zegt ✓ Added")
        page.locator("dialog.lv-community").get_by_role("button", name="Close").click()
        time.sleep(1.5)
        names = page.locator("#lv-view .lv-look .lv-opt-label").all_inner_texts()
        check("Paper Dahlia" in names, f"Paper Dahlia staat in de galerij: {names}")
        by = page.locator("#lv-view .lv-lookabout .lv-look-by").inner_text()
        check("from the community" in by, f"gekozen en gemerkt: {by}")
        check(page.locator("#lv-view .lv-communityshare").count() == 0, "een community-look krijgt geen Share-knop")
        page.screenshot(path=os.path.join(uit, "toegevoegd.png"))
        # ---------------------------------------------------------------- Share a look of your own
        page.locator("#lv-view .lv-lookzip").set_input_files(mine)
        page.wait_for_function("() => document.querySelector('#lv-view .lv-lookabout .lv-look-by')"
                               ".textContent.includes('Mine Test')", timeout=20000)
        page.evaluate("() => { window.__opened = []; window.open = (u) => { window.__opened.push(u); return null; }; }")
        page.locator("#lv-view .lv-communityshare").click()
        page.wait_for_selector("#ask-dialog[open]", timeout=10000)
        title = page.locator("#ask-title").inner_text()
        text = page.locator("#ask-text").inner_text()
        check(title == "Share “Mine Test” with the community", f"venster: {title}")
        check("free GitHub account" in text and "Save the zip" in text, "het venster legt de 3 stappen uit")
        page.screenshot(path=os.path.join(uit, "delen.png"))
        page.locator("#ask-ok").click()
        time.sleep(0.5)
        opened = page.evaluate("() => window.__opened")
        url = opened[0] if opened else ""
        check(url.startswith("https://github.com/Biniruprojects/biniru-music-lab-looks/issues/new?template=look.yml")
              and "name=Mine%20Test" in url and "author=Zo%C3%AB%20%26%20Co" in url and "license=MIT" in url,
              f"Open GitHub opent het formulier, ingevuld: {url[:160]}")
        check("⚠" not in text, "een vrije naam: geen waarschuwing")
        # ---------------------------------------------------------------- Share: a name that is taken (23 dec)
        taken_zip = os.path.join(tmp, "my-highway.zip")
        with zipfile.ZipFile(taken_zip, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("my-highway/look.json", json.dumps(dict(look, name="pick HIGHWAY")))
            for n in ("dahlia.glsl", "paper-print.glsl", "LICENSE.txt"):
                z.write(os.path.join(repo, "looks", "paper-dahlia", n), f"my-highway/{n}")
        page.locator("#lv-view .lv-lookzip").set_input_files(taken_zip)
        page.wait_for_function("() => document.querySelector('#lv-view .lv-lookabout .lv-look-by')"
                               ".textContent.includes('pick HIGHWAY')", timeout=20000)
        page.locator("#lv-view .lv-communityshare").click()
        page.wait_for_selector("#ask-dialog[open]", timeout=10000)
        text = page.locator("#ask-text").inner_text()
        check(text.startswith("⚠") and "“Pick Highway”" in text and "folder pick-highway" in text,
              f"een bezette naam: het venster zegt het bovenaan: {text[:110]}")
        page.screenshot(path=os.path.join(uit, "delen-bezet.png"))
        page.locator("#ask-cancel").click()
        # ---------------------------------------------------------------- 1.2.1: a new look waits while the card works
        # (audit 23 dec): /api/queue says a song is being made (nothing runs on the card for real); a look from the
        # community that never drew here may not draw now, and draws by itself once the line is free.
        busy = [{"id": "nep-1", "kind": "create", "state": "running", "title": "A song", "song": None, "progress": 0.3,
                 "stage": "Making the song", "stopping": False, "entries": [], "error": None, "note": None,
                 "elapsed": 12.0, "eta": 30, "late": False, "result": None}]
        page.route("**/api/queue", lambda route: route.fulfill(status=200, content_type="application/json",
                                                                body=json.dumps(busy)))
        page.evaluate("() => { pollQueue(); }")  # started, not waited for: it runs as long as the line is busy
        page.wait_for_function("() => (state.queue || []).some((j) => j.state === 'running')", timeout=10000)
        page.locator("#lv-view .lv-browselooks").click()
        page.wait_for_selector("dialog.lv-community .lv-com-card", timeout=20000)
        page.locator("dialog.lv-community .lv-com-card", has_text="Pick Highway").get_by_role("button", name="Add").click()
        page.wait_for_function("() => [...document.querySelectorAll('dialog.lv-community .lv-com-card')]"
                               ".some(c => c.textContent.includes('Pick Highway') && c.textContent.includes('✓ Added'))",
                               timeout=20000)
        page.locator("dialog.lv-community").get_by_role("button", name="Close").click()
        time.sleep(1.5)
        check(page.locator("#lv-view .lv-wait").is_visible(), "een nieuwe look wacht terwijl de kaart een nummer maakt")
        page.screenshot(path=os.path.join(uit, "wacht-op-de-kaart.png"))
        page.unroute("**/api/queue")
        page.wait_for_function("() => document.querySelector('#lv-view .lv-wait').hidden", timeout=20000)
        time.sleep(1.0)
        check(page.evaluate("() => JSON.parse(localStorage.getItem('lv.probed') || '[]').includes('pick-highway')"),
              "kaart vrij: de look tekent vanzelf (en is onthouden)")
        page.screenshot(path=os.path.join(uit, "na-de-kaart.png"))
        check(not errors, f"geen paginafouten ({errors[:3]})")
        b.close()
finally:
    srv.terminate()
    gh.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)
print("\nALLES GROEN" if not fouten else f"\n{len(fouten)} FOUT(EN): {fouten}", flush=True)
sys.exit(1 if fouten else 0)
