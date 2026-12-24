"""Eindtest 1.2.1 (de keuzes U1, U2, U5, U7, U12 van de review) in de echte pagina (Edge, headless). Een studio op poort 7871
met een tijdelijke bibliotheek (één nummer), een lege modelmap (geen ACE-Step) en een nep-Flash (alleen de bestanden
die flash.available() nakijkt): de toestand van iemand die alleen Flash heeft. Ook de motormap is tijdelijk.

  py -3.13 tests\\e2e_121.py <studio-python> <studiomap> <proeven\\uit-map> <uitmap>

U2: geen oranje pil en geen Models-paneel bij de start; Remix heeft een knop naar het starter pack.
U7: de lengteschuif gaat tot 10:00 bij Flash en tot 8:00 bij ACE-Step (een nep-kaart), een te lange lengte schuift terug.
U1: in Models staat Flash direct onder de muziekmodellen, met waarom, en "Needed first for ACE-Step".
U5: het einde van een installatie (gelukt en mislukt) geeft een venster, ook met het paneel dicht.
U12: Browse/Add/Make with AI staan in beeld zonder te scrollen, op 1600×950 en 1366×768.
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
tmp = tempfile.mkdtemp(prefix="ace_121_ui_")
lib = os.path.join(tmp, "library")
EID, SRC = "20261223-000000-41", os.path.join(bron, "lrc", "paper_boats")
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
# two looks of your own, so the gallery is as full as with someone who added some (U12 is about what is in view)
for key in ("paper-dahlia", "pick-highway"):
    shutil.copytree(os.path.join(studio, "web", "looks", "plain"), os.path.join(lib, "_looks", f"eigen-{key}"))
    lj = os.path.join(lib, "_looks", f"eigen-{key}", "look.json")
    look = json.load(open(lj, encoding="utf-8"))
    look.update(name=f"Own {key.split('-')[1].title()}")
    json.dump(look, open(lj, "w", encoding="utf-8"))
# a pretend Flash: what flash.available() looks at, in a folder of its own (not the engine folder)
nep_flash = os.path.join(tmp, "flash")
os.makedirs(os.path.join(nep_flash, "venv", "Scripts"))
open(os.path.join(nep_flash, "venv", "Scripts", "python.exe"), "w").close()
for part in ("lm", "dit", "decoder"):
    os.makedirs(os.path.join(nep_flash, "models", part))
    open(os.path.join(nep_flash, "models", part, "config.json"), "w").write("{}")

fouten = []


def check(ok, what):
    print(("OK   " if ok else "FOUT ") + what, flush=True)
    if not ok:
        fouten.append(what)


BASE = "http://127.0.0.1:7871"
env = {k: v for k, v in os.environ.items() if not k.startswith(("MUSICLAB_", "ACE_STUDIO_"))}
env.update(MUSICLAB_LIBRARY=lib, MUSICLAB_MODELS=os.path.join(tmp, "models"), MUSICLAB_PORT="7871",
           MUSICLAB_ACE_ROOT="", MUSICLAB_YUE_HOME=os.path.join(tmp, "geen-yue"), MUSICLAB_FLASH_HOME=nep_flash,
           MUSICLAB_ENGINE_DIR=os.path.join(tmp, "engine"), PYTHONIOENCODING="utf-8")
log = open(os.path.join(uit, "server.log"), "w", encoding="utf-8")
srv = subprocess.Popen([py, "-m", "app.server"], cwd=studio, env=env, stdout=log, stderr=subprocess.STDOUT)


def flash_models(route, install, available):
    """/api/models as the server gives it, with Flash's install in the given state."""
    r = json.load(urllib.request.urlopen(BASE + "/api/models"))
    r["flash"]["install"] = install
    r["flash"]["available"] = available
    route.fulfill(status=200, content_type="application/json", body=json.dumps(r))


def open_page(b, w, h):
    page = b.new_context(viewport={"width": w, "height": h}).new_page()  # its own storage: no tab from before
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "WebGL" not in m.text else None)
    page.goto(BASE + "/")
    page.wait_for_selector(".card", state="attached", timeout=30000)
    time.sleep(2.0)
    return page


errors = []
try:
    for _ in range(180):
        try:
            if json.load(urllib.request.urlopen(BASE + "/api/status")).get("ready"):
                break
        except OSError:
            pass
        time.sleep(1)
    s = json.load(urllib.request.urlopen(BASE + "/api/status"))
    check(not s["ace_installed"] and s["flash"]["available"] and [m["key"] for m in s["models"]] == ["flash"],
          f"toestand: alleen Flash ({[m['key'] for m in s['models']]}, ace={s['ace_installed']})")
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True,
                              args=["--enable-gpu", "--ignore-gpu-blocklist", "--use-angle=d3d11"])
        page = open_page(b, 1600, 950)
        # ---------------------------------------------------------------- U2
        pill = page.locator("#model-status")
        check(pill.inner_text() == "Ready · runs on this PC only" and "warn" not in (pill.get_attribute("class") or ""),
              f"U2: de pil is gewoon klaar: {pill.inner_text()!r}")
        check("Remix needs an ACE-Step model" in (pill.get_attribute("title") or ""), "U2: de tooltip noemt Remix")
        check(page.locator("#models-panel").is_hidden(), "U2: Models & settings gaat niet vanzelf open")
        check(page.locator(".card", has_text="Paper Boats").first.is_visible(), "U2: de bibliotheek staat in beeld")
        page.screenshot(path=os.path.join(uit, "u2_start.png"))
        page.locator('.tab[data-tab="remix"]').click()
        time.sleep(0.4)
        btn = page.locator("#mode-off-use")
        why = page.locator("#mode-off-why").inner_text()
        check(btn.is_visible() and btn.inner_text() == "Download the starter pack",
              f"U2: Remix heeft een knop: {btn.inner_text() if btn.is_visible() else 'geen'}")
        check("starter pack (10.1 GB)" in why, f"U2: Remix zegt waarom: {why}")
        page.screenshot(path=os.path.join(uit, "u2_remix.png"))
        btn.click()
        page.wait_for_selector("#models-panel:not([hidden])", timeout=5000)
        intro = page.locator("#models-intro").inner_text()
        check(intro.startswith("Remix needs ACE-Step"), f"U2: het paneel zegt waarvoor: {intro[:60]}")
        # ---------------------------------------------------------------- U1 (the panel is open now)
        page.wait_for_selector("#model-rows .mgroup", timeout=10000)
        groups = page.locator("#model-rows .mgroup").all_inner_texts()
        check("NEEDED FIRST FOR ACE-STEP" in [g.upper() for g in groups], f"U1: kop van het starter pack: {groups}")
        up = [g.upper() for g in groups]
        check("ACE MUSIC" in up and "MUSIC MODELS" in up and up.index("ACE MUSIC") == up.index("MUSIC MODELS") + 1,
              f"U1: Flash direct onder de muziekmodellen: {groups}")
        row = page.locator("#model-rows .mrow", has_text="ACE Music v1 Flash").first.inner_text()
        check("top model" in row and "without the starter pack" in row and "made by" in row,
              f"U1: de Flash-rij zegt waarom (en de vermelding blijft): {row[:150]!r}")
        page.screenshot(path=os.path.join(uit, "u1_models.png"))
        page.locator("#models-panel").get_by_role("button", name="Close").first.click()
        page.locator('.tab[data-tab="create"]').click()
        time.sleep(0.3)
        # ---------------------------------------------------------------- U7
        page.select_option("#model-select", "flash")
        time.sleep(0.3)
        f = page.locator("#create-form")
        f.locator('input[name="auto_length"]').uncheck()
        mx = page.evaluate("() => document.querySelector('#create-form input[name=duration]').max")
        check(mx == "600", f"U7: bij Flash gaat de schuif tot 10:00 (max={mx})")
        page.evaluate("""() => { const r = document.querySelector('#create-form input[name="duration"]');
                         r.value = 600; r.dispatchEvent(new Event('input', {bubbles: true})); }""")
        out = page.locator('#create-form output[data-for="duration"]').inner_text()
        check(out == "10:00", f"U7: de schuif toont 10:00: {out}")
        page.screenshot(path=os.path.join(uit, "u7_flash.png"))
        # ACE-Step as well (a pretend card in the status): the slider goes back to 8:00
        fake = json.loads(json.dumps(next(m for m in s["models"] if m["key"] == "flash")))
        fake.update(key="standard", backend="ace", label="Standard (fast)", group="ACE-Step", default_versions=2)
        fake["modes"]["create"]["max_seconds"] = 480
        page.evaluate("(card) => { state.status.models.push(card); fillModels(true); }", fake)
        page.select_option("#model-select", "standard")
        time.sleep(0.3)
        mx = page.evaluate("() => document.querySelector('#create-form input[name=duration]').max")
        out = page.locator('#create-form output[data-for="duration"]').inner_text()
        check(mx == "480" and out == "8:00", f"U7: bij ACE-Step tot 8:00, 10:00 schoof terug (max={mx}, toont {out})")
        page.select_option("#model-select", "flash")
        time.sleep(0.3)
        mx = page.evaluate("() => document.querySelector('#create-form input[name=duration]').max")
        check(mx == "600", f"U7: terug naar Flash: weer tot 10:00 (max={mx})")
        page.close()
        # ---------------------------------------------------------------- U5: done, with the panel closed
        page = open_page(b, 1600, 950)
        calls = {"n": 0}
        running = {"state": "running", "step": 6, "steps": 7, "label": "Test song"}

        def done_route(route):
            calls["n"] += 1
            flash_models(route, running if calls["n"] <= 2 else {"state": "done", "installed": True}, calls["n"] > 2)
        page.route("**/api/models", done_route)
        check(page.locator("#models-panel").is_hidden(), "U5: het paneel is dicht")
        page.evaluate("() => { pollModels(); }")
        page.wait_for_function("() => document.querySelector('#model-status').textContent.startsWith('Installing')",
                               timeout=10000)
        check(True, "U5: de pil toont de installatie")
        page.wait_for_selector("#ask-dialog[open]", timeout=20000)
        title = page.locator("#ask-title").inner_text()
        check(title == "ACE Music v1 Flash is installed", f"U5: venster na de installatie: {title}")
        check(page.locator("#ask-ok").inner_text() == "Use it now", "U5: met de knop Use it now")
        page.screenshot(path=os.path.join(uit, "u5_klaar.png"))
        page.locator("#ask-ok").click()
        time.sleep(0.3)
        check(page.locator("#model-select").input_value() == "flash", "U5: Use it now kiest Flash")
        page.unroute("**/api/models")
        page.close()
        # ---------------------------------------------------------------- U5: failed
        page = open_page(b, 1600, 950)
        calls["n"] = 0

        def fail_route(route):
            calls["n"] += 1
            flash_models(route, running if calls["n"] <= 2 else
                         {"state": "error", "error": "The test song failed: HIP out of memory."}, True)
        page.route("**/api/models", fail_route)
        page.evaluate("() => { pollModels(); }")
        page.wait_for_selector("#ask-dialog[open]", timeout=20000)
        title = page.locator("#ask-title").inner_text()
        text = page.locator("#ask-text").inner_text()
        check(title == "The ACE Music v1 Flash install stopped" and "HIP out of memory" in text
              and "Continue install" in text, f"U5: venster bij een fout: {title} / {text[:80]}")
        page.screenshot(path=os.path.join(uit, "u5_fout.png"))
        page.locator("#ask-ok").click()
        page.wait_for_selector("#models-panel:not([hidden])", timeout=5000)
        check(True, "U5: Open Models opent het paneel")
        page.unroute("**/api/models")
        page.close()
        # ---------------------------------------------------------------- U12, on two screen sizes
        for w, h in ((1600, 950), (1366, 768)):
            page = open_page(b, w, h)
            page.screenshot(path=os.path.join(uit, f"u12_start_{w}x{h}.png"))
            if not page.locator("#lv-view .lv-browselooks").is_visible():  # the studio keeps an open video tab itself
                page.locator(".card", has_text="Paper Boats").first.locator('[data-act="more"]').click()
                page.get_by_text("Make a lyric video…", exact=True).click()
            page.wait_for_selector("#lv-view .lv-browselooks", timeout=30000)
            time.sleep(1.5)
            side_top = page.evaluate("() => document.querySelector('#lv-view .lv-side').scrollTop")
            for cls, name in (("lv-browselooks", "Browse"), ("lv-addlook", "Add"), ("lv-ailook", "Make with AI")):
                box = page.locator(f"#lv-view .{cls}").bounding_box()
                check(box and side_top == 0 and box["y"] >= 0 and box["y"] + box["height"] <= h,
                      f"U12 {w}×{h}: {name} in beeld zonder scrollen (y={box and round(box['y'])}, onder={h})")
            page.screenshot(path=os.path.join(uit, f"u12_{w}x{h}.png"))
            page.close()
        check(not errors, f"geen paginafouten ({errors[:3]})")
        b.close()
finally:
    srv.terminate()
    shutil.rmtree(tmp, ignore_errors=True)
print("\nALLES GROEN" if not fouten else f"\n{len(fouten)} FOUT(EN): {fouten}", flush=True)
sys.exit(1 if fouten else 0)
