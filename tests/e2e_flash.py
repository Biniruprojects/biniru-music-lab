"""Eindtest v1.2: ACE Music v1 Flash in de echte pagina (Edge, headless). Twee studio's met een tijdelijke bibliotheek en
een lege modelmap (ACE laadt dus niets, ook geen 10 GB in het geheugen):
  A (poort 7871): Flash geïnstalleerd (<flash-map>, bv. wat install_flash.py in een proefmap zette);
  B (poort 7872): Flash niet geïnstalleerd.

  py -3.13 tests\\e2e_flash.py <studio-python> <studiomap> <flash-map> <uitmap>

A: de vermelding "ACE Music" (kopbalk, onder de modelkeuze, about, Models), leesbaar en met de juiste link; Flash in
de modelkiezer met zijn velden; Remix en Cover grijs; een echte song van 20 s via Create, met de fases en het plan in de
bibliotheek. B: geen vermelding in de kop; Install toont de hele licentie met de AUP; Cancel start niets.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright

py, studio, flash_home, uit = sys.argv[1:5]
os.makedirs(uit, exist_ok=True)
fouten = []
TEKST = "[Verse]\nPaper boats on a river slow\nCounting stars from the open road\n\n[Chorus]\nOh we run into the morning light\n"


def check(ok, what):
    print(("OK   " if ok else "FOUT ") + what, flush=True)
    if not ok:
        fouten.append(what)


def server(port, home, naam):
    tmp = tempfile.mkdtemp(prefix=f"ace_flash_ui_{naam}_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MUSICLAB_", "ACE_STUDIO_"))}
    env.update(MUSICLAB_LIBRARY=os.path.join(tmp, "library"), MUSICLAB_MODELS=os.path.join(tmp, "models"),
               MUSICLAB_PORT=str(port), MUSICLAB_FLASH_HOME=home, MUSICLAB_ACE_ROOT=os.environ.get(
                   "MUSICLAB_ACE_ROOT", ""), MUSICLAB_YUE_HOME=os.path.join(tmp, "geen-yue"), PYTHONIOENCODING="utf-8")
    log = open(os.path.join(uit, f"server_{naam}.log"), "w", encoding="utf-8")
    proc = subprocess.Popen([py, "-m", "app.server"], cwd=studio, env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    for _ in range(180):
        try:
            if json.load(urllib.request.urlopen(base + "/api/status")).get("ready"):
                break
        except OSError:
            pass
        time.sleep(1)
    return proc, base


def sluit_vensters(page):
    while page.locator("#ask-dialog[open]").count():
        page.locator("#ask-cancel").click() if page.locator("#ask-cancel").is_visible() else page.keyboard.press("Escape")
        time.sleep(0.3)
    if page.locator("#models-panel:not([hidden])").count() or page.locator("#models-panel").is_visible():
        page.keyboard.press("Escape")
        time.sleep(0.3)


def credit_ok(loc, what):
    a = loc.locator("a", has_text="ACE Music").first
    ok = a.count() and a.get_attribute("href") == "https://acemusic.ai" and a.is_visible()
    size = float(a.evaluate("e => parseFloat(getComputedStyle(e).fontSize)")) if ok else 0
    check(bool(ok) and size >= 13, f"{what}: 'ACE Music' -> acemusic.ai, {size:.0f} px")


procs = []
try:
    a_proc, A = server(7871, flash_home, "A")
    procs.append(a_proc)
    b_proc, B = server(7872, os.path.join(tempfile.mkdtemp(prefix="ace_geen_flash_"), "flash"), "B")
    procs.append(b_proc)
    with sync_playwright() as p:
        br = p.chromium.launch(channel="msedge", headless=True)
        # ------------------------------------------------------------------------------------- A: Flash is there
        page = br.new_page(viewport={"width": 1600, "height": 950})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto(A + "/")
        page.wait_for_selector("#model-select option", state="attached", timeout=30000)
        time.sleep(1.5)
        page.keyboard.press("Escape")  # no ACE-Step model: the page opened Models & settings by itself
        time.sleep(0.5)
        credit_ok(page.locator("#flash-credit"), "kopbalk")
        opts = page.locator("#model-select option").all_inner_texts()
        group = page.locator("#model-select optgroup").first.get_attribute("label")
        check("ACE Music v1 Flash" in opts and group == "ACE Music", f"modelkiezer: {opts} in {group}")
        page.select_option("#model-select", "flash")
        time.sleep(0.5)
        credit_ok(page.locator("#model-credit"), "onder de modelkeuze")
        check(page.locator('[data-field="flash_note"]').is_visible(), "de Flash-uitleg staat bij de tekst")
        check(not page.locator('[data-field="songwriter"]').first.is_visible(), "geen songwriter-knoppen (alleen ACE)")
        check("Community License" in page.locator("#model-licence").inner_text(), "licentieregel bij het model")
        tabs = {t: page.locator(f'.tab[data-tab="{t}"]').get_attribute("data-need") for t in ("remix", "cover")}
        check(tabs == {"remix": "needs ACE-Step", "cover": "needs YuE2"}, f"Remix en Cover grijs: {tabs}")
        page.screenshot(path=os.path.join(uit, "A_create_flash.png"))
        # a real song of 20 s
        f = page.locator("#create-form")
        f.locator('textarea[name="style"]').fill("Upbeat indie pop, jangly electric guitars, warm female vocal")
        f.locator('input[name="title"]').fill("Flash proef")
        f.locator('textarea[name="lyrics"]').fill(TEKST)
        f.locator('input[name="auto_length"]').uncheck()
        page.evaluate("""() => { const r = document.querySelector('#create-form input[name="duration"]');
                         r.value = 20; r.dispatchEvent(new Event('input', {bubbles: true})); }""")
        t0 = time.time()
        f.locator('button[type="submit"]').first.click()
        stages, job, jid = [], None, None
        while time.time() - t0 < 900:
            if jid is None:
                q = json.load(urllib.request.urlopen(A + "/api/queue"))
                jid = next((j["id"] for j in q if j.get("title") == "Flash proef"), None)
            if jid:
                job = json.load(urllib.request.urlopen(f"{A}/api/jobs/{jid}"))
                if not stages or stages[-1] != job["stage"]:
                    stages.append(job["stage"])
                if job["state"] in ("done", "error", "stopped"):
                    break
            time.sleep(0.5)
        print("   fases:", " > ".join(stages), f"({time.time() - t0:.0f} s)", flush=True)
        check(job and job["state"] == "done", f"Flash maakte de song ({job and (job['state'], job['error'])})")
        check(stages[:1] == ["Waiting in line"] or "Loading ACE Music Flash" in stages, "fase: laden")
        check("Flash makes the song" in stages, "fase: Flash maakt de song")
        lib = json.load(urllib.request.urlopen(A + "/api/library"))
        song = next((m for m in lib if m.get("title") == "Flash proef"), None)
        check(song and song.get("profile") == "flash" and 15 <= song["duration"] <= 25,
              f"in de bibliotheek: {song and (song.get('profile'), song['duration'])}")
        check(song and "caption" in (song.get("flash_plan") or ""), "Flash' eigen plan zit in het recept")
        time.sleep(3)
        card = page.locator(".card", has_text="Flash proef").first
        check(card.count() and "ACE Music v1 Flash" in card.inner_text(), "de kaart noemt het model")
        page.screenshot(path=os.path.join(uit, "A_bibliotheek.png"))
        # Models & settings: the row with its credit, and the about section
        page.locator("#open-models").click()
        time.sleep(1.5)
        row = page.locator(".mrow", has_text="ACE Music v1 Flash").first
        check(row.count() and "Installed" in row.inner_text(), "Models: Flash staat er als geïnstalleerd")
        credit_ok(row, "Models-rij")
        page.screenshot(path=os.path.join(uit, "A_models.png"))
        page.locator('button[data-mt="settings"]').click()
        time.sleep(0.8)
        credit_ok(page.locator('section[data-mt="settings"] .credit-line').first, "about-sectie")
        check(not errors, f"geen paginafouten ({errors[:3]})")
        # ------------------------------------------------------------------------------------- B: not installed
        page = br.new_page(viewport={"width": 1600, "height": 950})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(B + "/")
        page.wait_for_selector("#model-select", state="attached", timeout=30000)
        time.sleep(2)
        check(not page.locator("#flash-credit").is_visible(), "zonder Flash: geen vermelding in de kop")
        if not page.locator("#models-panel").is_visible():
            page.locator("#open-models").click()
        time.sleep(1.5)
        row = page.locator(".mrow", has_text="ACE Music v1 Flash").first
        check(row.count() and "Install (13 GB)" in row.inner_text(), "Models: Install (13 GB)")
        credit_ok(row, "Models-rij zonder Flash")
        voor = json.load(urllib.request.urlopen(B + "/api/models"))["flash"]["install"]
        row.get_by_role("button", name="Install (13 GB)").click()
        page.wait_for_selector("#ask-dialog[open]", timeout=10000)
        title = page.locator("#ask-title").inner_text()
        text = page.locator("#ask-text").inner_text()
        licence = page.locator("#ask-fields textarea").input_value()
        check(title == "Install ACE Music v1 Flash?", f"venster: {title}")
        check("Acceptable Use Policy" in text and "accept" in text, "het venster zegt dat Install aanvaardt")
        check("Exhibit A: Acceptable Use Policy" in licence and "TimeDomain" in licence and len(licence) > 13000,
              f"de hele licentie met de AUP staat erin ({len(licence)} tekens)")
        page.screenshot(path=os.path.join(uit, "B_licentie.png"))
        page.locator("#ask-cancel").click()
        time.sleep(1.5)
        na = json.load(urllib.request.urlopen(B + "/api/models"))["flash"]["install"]
        # the status file is the studio folder's (logs\flash-install.json): it may hold an earlier install
        check(na == voor and na["state"] != "running", f"Cancel startte niets ({na['state']})")
        check(not errors, f"geen paginafouten ({errors[:3]})")
        br.close()
finally:
    for proc in procs:
        proc.terminate()
print("\nALLES GROEN" if not fouten else f"\n{len(fouten)} FOUT(EN): {fouten}", flush=True)
sys.exit(1 if fouten else 0)
