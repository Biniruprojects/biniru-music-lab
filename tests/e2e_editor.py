"""Eindtest LRC-module L2: de timing-editor in de echte pagina (Edge, headless, geluid aan zonder klik).
Start een studio op poort 7871 (of MUSICLAB_E2E_PORT) met een tijdelijke bibliotheek (één getimed nummer, regel 7
"niet gevonden"), en stopt hem weer. Niets van de echte bibliotheek wordt gebruikt.

  py -3.13 tests\\e2e_editor.py <studio-python> <studiomap> <proefnummer-map> <uitmap>

<proefnummer-map>: audio.flac + dtw_woorden_skip.words.json (proeven/uit/lrc/paper_boats van 20 dec). Py 3.13 met
Playwright. Controleert: pijltjes, Ctrl+Shift+→ (alleen het begin), slepen, Ctrl+Z (aanhoudend drukken = één stap),
meetikken (elk woord op de speeltijd van zijn tik), Light words up early, terug naar het model, en dat "Time the
lyrics again" na handwerk eerst vraagt. 21 dec: alles groen.
Eindronde v1.1 (22 dec): de korte toetsenregel + All keys…, "N lines are not in the video ›", tooltips op de woorden,
toetsen op een knop blijven bij de knop (venster en tabblad), Ctrl+Z zet een per ongeluk geplaatste regel terug op
"niet gevonden", 409 (opnieuw getimed) = melding + de nieuwe timing, Open the lyric video, opslaan bij het sluiten
van de pagina (keepalive), en twee close() tegelijk.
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
tmp = tempfile.mkdtemp(prefix="ace_l2_ui_")
lib = os.path.join(tmp, "library")
EID = "20261221-000000-02"
d = os.path.join(lib, EID)
os.makedirs(d)
shutil.copy2(os.path.join(bron, "audio.flac"), os.path.join(d, "audio.flac"))
words = json.load(open(os.path.join(bron, "dtw_woorden_skip.words.json"), encoding="utf-8"))
doc = {"v": 1, "how": "after", "model": "standard", "language": "en", "duration": 50.0, "made": "2026-12-21T12:00:00",
       "seconds": 15.0, "lines": words["lines"]}
LOST = 6  # line 7: the model "did not hear it" (found under lyric_timing.FOUND), as in a YuE2 cover
doc["lines"][LOST]["found"] = 0.2
for f in ("words.json", "words.auto.json"):
    with open(os.path.join(d, f), "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
meta = {"id": EID, "mode": "create", "title": "Paper Boats", "lyrics": "[Verse]\nPaper boats", "style": "indie pop",
        "duration": 50.0, "instrumental": False, "created": "2026-12-21T12:00:00", "peaks": [0.5] * 600,
        "lyric_timing": {"v": 1, "how": "after", "made": "2026-12-21T12:00:00", "lines": len(doc["lines"]), "words": 59}}
with open(os.path.join(d, "meta.json"), "w", encoding="utf-8") as f:
    json.dump(meta, f)
PORT = os.environ.get("MUSICLAB_E2E_PORT", "7871")
BASE = f"http://127.0.0.1:{PORT}"


def get(path):
    return json.load(urllib.request.urlopen(BASE + path))


def starts():
    return [w["start"] for ln in get(f"/api/library/{EID}/words")["words"]["lines"] for w in ln["words"]]


def ends():
    return [w["end"] for ln in get(f"/api/library/{EID}/words")["words"]["lines"] for w in ln["words"]]


env = dict(os.environ, MUSICLAB_LIBRARY=lib, MUSICLAB_PORT=PORT, PYTHONIOENCODING="utf-8")
log = open(os.path.join(uit, "ui_server.log"), "w", encoding="utf-8")
srv = subprocess.Popen([py, "-m", "app.server"], cwd=studio, env=env, stdout=log, stderr=subprocess.STDOUT)
fouten = []


def check(ok, what):
    print(("OK   " if ok else "FOUT ") + what, flush=True)
    if not ok:
        fouten.append(what)


try:
    for _ in range(120):
        try:
            urllib.request.urlopen(BASE + "/api/status", timeout=2)
            break
        except OSError:
            time.sleep(1)
    s0, e0 = starts(), ends()
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True, args=["--autoplay-policy=no-user-gesture-required"])
        page = b.new_page(viewport={"width": 1500, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        puts = []  # the bodies of every PUT /words, in order (also the faked and the keepalive ones)
        page.on("request", lambda r: puts.append(r.post_data) if r.method == "PUT" and r.url.endswith(f"/{EID}/words") else None)
        # waiting while Playwright handles its events (requests, routes); time.sleep holds them back until the next call
        wait = lambda s: page.wait_for_timeout(s * 1000)  # noqa: E731
        page.goto(BASE + "/")
        page.wait_for_selector(".card", timeout=30000)
        time.sleep(1.0)
        page.locator(".card").first.locator('[data-act="more"]').click()
        page.get_by_text("Edit the lyric timing…").click()
        page.wait_for_selector("#lyric-editor .le-word", timeout=15000)
        time.sleep(0.8)
        page.screenshot(path=os.path.join(uit, "1_editor.png"))
        check(page.locator("#lyric-editor .le-word").count() == 59, "59 woordblokken op de tijdlijn")
        check(page.locator("#lyric-editor .le-lines li").count() == len(doc["lines"]), "alle regels in de lijst")
        # the window opens with no button focused: else Space pressed that button instead of playing
        check(page.evaluate("() => document.activeElement === document.body"), "venster open: geen knop met de focus")

        # A. the key line: three basics + All keys… (the whole list in the same place, and back); "saved" in the status
        keys = page.locator("#lyric-editor .le-keys")
        more = page.locator("#lyric-editor .le-more")
        check(keys.inner_text().startswith("Drag a word to move it · Double-click to hear it · Space: play / pause")
              and "Ctrl+" not in keys.inner_text() and more.inner_text() == "All keys…", f"toetsenregel kort: {keys.inner_text()!r}")
        check(page.locator("#lyric-editor .le-status").inner_text() == "As the model found it · saved", "status: · saved")
        more.click()
        check("Ctrl+← → move only its start" in keys.inner_text() and more.inner_text() == "Fewer keys", "All keys… toont alles")
        page.screenshot(path=os.path.join(uit, "1b_alle_toetsen.png"))
        more.click()
        check("Ctrl+" not in keys.inner_text() and more.inner_text() == "All keys…", "Fewer keys: weer kort")

        # B. lines that are not in the video: a button that chooses the first one; the tooltip says what to do
        lost = page.locator("#lyric-editor .le-lost")
        check(lost.is_visible() and lost.inner_text() == "1 line is not in the video ›", f"knop niet-gevonden: {lost.inner_text()!r}")
        tip = lost.get_attribute("title") or ""
        check("did not hear it in the song" in tip and "tap it along (T) or drag its words" in tip, f"tooltip: {tip!r}")
        lost.click()
        check(page.locator("#lyric-editor .le-lines li.sel").get_attribute("data-li") == str(LOST), "de knop kiest regel 7")
        check("lost" in (page.locator(f'#lyric-editor .le-lines li[data-li="{LOST}"]').get_attribute("class") or ""),
              "regel 7 staat als niet gevonden in de lijst")

        # C. every word block has the whole word as its tooltip (short blocks cut it off)
        check(page.locator('#lyric-editor .le-word[data-k="0"]').get_attribute("title") == doc["lines"][0]["words"][0]["w"],
              "tooltip met het hele woord")

        # D. keys in the window: a focused button keeps Space; Tab moves the focus unless a word is chosen
        more.focus()
        page.keyboard.press(" ")
        time.sleep(0.3)
        check(more.inner_text() == "Fewer keys" and page.locator("#lyric-editor .le-transport .play").inner_text() == "▶",
              "Space op een knop drukt die knop in en speelt niet")
        page.keyboard.press(" ")
        page.locator("#lyric-editor .le-head h2").click()  # the focus on nothing, Tab starts from the head
        page.keyboard.press("Tab")
        check(page.evaluate("() => document.activeElement !== document.body")
              and page.locator("#lyric-editor .le-word.sel").count() == 0, "Tab zonder gekozen woord: de focus gaat verder")
        page.locator('#lyric-editor .le-word[data-k="4"]').click()
        page.keyboard.press("Tab")
        check(page.locator("#lyric-editor .le-word.sel").get_attribute("data-k") == "5", "Tab met een gekozen woord: het volgende")
        page.keyboard.press("Shift+Tab")
        check(page.locator("#lyric-editor .le-word.sel").get_attribute("data-k") == "4", "Shift+Tab: het vorige woord")
        page.keyboard.press("Escape")
        check(page.locator("#lyric-editor").is_visible() and page.locator("#lyric-editor .le-word.sel").count() == 0,
              "Esc: niets meer gekozen, het venster blijft open")

        # 1. a word, → five times = +50 ms
        blk = page.locator('#lyric-editor .le-word[data-k="2"]')
        blk.click()
        for _ in range(5):
            page.keyboard.press("ArrowRight")
        time.sleep(1.4)
        s1 = starts()
        check(abs(s1[2] - (s0[2] + 0.05)) < 0.002, f"→ x5 verschuift woord 3 met 50 ms ({s0[2]} → {s1[2]})")
        check(page.locator("#lyric-editor .le-status").inner_text() == "Saved", "status Saved")

        # 2. Ctrl+→ on the first word of line 2: only its start moves
        first2 = len(doc["lines"][0]["words"])
        page.locator(f'#lyric-editor .le-word[data-k="{first2}"]').click()
        for _ in range(3):
            page.keyboard.press("Shift+Control+ArrowRight")
        time.sleep(1.4)
        s2, e2 = starts(), ends()
        check(abs(s2[first2] - min(s0[first2] + 0.3, e0[first2] - 0.02)) < 0.002 and abs(e2[first2] - e0[first2]) < 0.002,
              f"Ctrl+Shift+→ x3: alleen het begin van het eerste woord van regel 2 ({s0[first2]} → {s2[first2]}, einde {e2[first2]})")

        # 3. drag a word 60 px to the right (zoom 120 px/s = +0.5 s), unless a neighbour stops it
        k = 10
        box = page.locator(f'#lyric-editor .le-word[data-k="{k}"]').bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] / 2 + 30, box["y"] + box["height"] / 2, steps=4)
        page.mouse.move(box["x"] + box["width"] / 2 + 60, box["y"] + box["height"] / 2, steps=4)
        page.mouse.up()
        time.sleep(1.4)
        s3 = starts()
        expect = min(s0[k] + 0.5, s0[k + 1] - 0.02)
        check(abs(s3[k] - expect) < 0.01, f"slepen: woord 11 {s0[k]} → {s3[k]} (verwacht {expect:.3f})")
        page.screenshot(path=os.path.join(uit, "2_na_slepen.png"))

        # 4. undo three times = back to the start (5x →, 3x Ctrl+Shift+→ and the drag are three steps)
        for _ in range(3):
            page.keyboard.press("Control+z")
        time.sleep(1.4)
        s4 = starts()
        check(max(abs(a - b) for a, b in zip(s4, s0)) < 0.002, "3x Ctrl+Z: weer zoals het was")
        # the library's own player did not start along (Space / keys stay in the editor)
        check(page.evaluate("() => document.querySelector('#player').paused"), "de speler van de bibliotheek speelt niet mee")

        # 5. tap along from line 1: Space x4 with 0.5 s between
        page.locator("#lyric-editor .le-lines li").first.click()
        page.keyboard.press("t")
        time.sleep(0.3)
        check(page.locator("#lyric-editor .le-tapbar").is_visible(), "tikbalk zichtbaar")
        page.screenshot(path=os.path.join(uit, "3_tikken.png"))
        playing = page.evaluate("() => document.querySelector('#lyric-editor .le-time').textContent")
        clock = "() => { const t = document.querySelector('#lyric-editor .le-time').textContent.split(' / ')[0].split(':');" \
                " return Number(t[0]) * 60 + Number(t[1]); }"
        for _ in range(40):  # wait until the song really plays
            if page.evaluate(clock) > 0.8:
                break
            time.sleep(0.1)
        heard = []
        for _ in range(4):
            heard.append(page.evaluate(clock))
            page.keyboard.press(" ")
            time.sleep(0.5)
        page.keyboard.press("Escape")
        time.sleep(1.4)
        s5 = starts()
        diff = [round(s5[i] - heard[i], 2) for i in range(4)]
        check(all(-0.05 <= x <= 0.12 for x in diff), f"tikken: elk woord op de speeltijd van zijn tik ({s5[:4]} tegen {heard}, verschil {diff})")
        check(page.locator("#lyric-editor .le-tapbar").is_hidden(), "Esc stopt het tikken")
        check(all(s5[i] <= s5[i + 1] for i in range(len(s5) - 1)), "na het tikken lopen alle beginnen op")
        print("tijd tijdens tikken:", playing)

        # 6. Light words up early: written with a dot (a number box showed "0,07" on a Dutch PC), a comma is read too
        early = page.locator("#lyric-editor .le-early input")
        check("Light words up early" in page.locator("#lyric-editor .le-early").inner_text() and early.input_value() == "0.07",
              f"Light words up early 0.07 met een punt ({early.input_value()!r})")
        early.fill("0.12")
        early.press("Enter")
        early.dispatch_event("change")
        time.sleep(1.4)
        check(get(f"/api/library/{EID}/words")["words"].get("show_early") == 0.12, "Light words up early 0.12 bewaard")
        early.fill("0,2")
        early.press("Enter")
        time.sleep(1.4)
        check(early.input_value() == "0.20" and get(f"/api/library/{EID}/words")["words"].get("show_early") == 0.2,
              f"een komma mag ook: 0,2 → {early.input_value()!r}")

        # 7. back to the model's timing (our own window, then the times of the model)
        page.get_by_text("Back to the model's timing").first.click()
        time.sleep(0.4)
        page.screenshot(path=os.path.join(uit, "4_terug_vraag.png"))
        page.locator("#ask-ok").click()
        time.sleep(1.2)
        s7 = starts()
        check(max(abs(a - b) for a, b in zip(s7, s0)) < 0.002, "terug naar de timing van het model")

        # E. → on a word of the line that was not found places it; Ctrl+Z makes it "not found" again (also in the save)
        k6 = sum(len(ln["words"]) for ln in doc["lines"][:LOST])
        row6 = page.locator(f'#lyric-editor .le-lines li[data-li="{LOST}"]')
        lost.click()
        page.locator(f'#lyric-editor .le-word[data-k="{k6}"]').click()
        page.keyboard.press("ArrowRight")
        wait(1.4)
        check("lost" not in (row6.get_attribute("class") or "") and lost.is_hidden(), "→ op een woord van regel 7: geplaatst")
        check(LOST in json.loads(puts[-1])["placed"], f"bewaard met placed {json.loads(puts[-1])['placed']}")
        page.keyboard.press("Control+z")
        wait(1.4)
        check("lost" in (row6.get_attribute("class") or "") and lost.is_visible(), "Ctrl+Z: regel 7 weer niet gevonden")
        check(LOST not in json.loads(puts[-1])["placed"], f"bewaard zonder regel 7 in placed {json.loads(puts[-1])['placed']}")
        page.keyboard.press("Control+y")
        wait(0.2)
        check("lost" not in (row6.get_attribute("class") or ""), "Ctrl+Y: weer geplaatst")
        page.keyboard.press("Control+z")
        wait(1.4)
        check("lost" in (row6.get_attribute("class") or ""), "nog eens Ctrl+Z: weer niet gevonden")

        # F. timed again while the window is open: the server answers 409 (faked here: the backend part comes apart).
        #    Our own window with the server's words, then the editor opens again with the new timing and its "made".
        check(json.loads(puts[-1]).get("made") == doc["made"], f"PUT stuurt made mee ({json.loads(puts[-1]).get('made')})")
        MADE2 = "2026-12-22T09:00:00"
        shift = lambda x: round(x + 0.25, 3)
        doc2 = dict(doc, made=MADE2, lines=[dict(ln, start=shift(ln["start"]), end=shift(ln["end"]),
                                                 words=[dict(w, start=shift(w["start"]), end=shift(w["end"])) for w in ln["words"]])
                                         for ln in doc["lines"]])
        with open(os.path.join(d, "words.json"), "w", encoding="utf-8") as fh:
            json.dump(doc2, fh)
        MSG = "The lyrics of this song were timed again while the editor was open. Your last change was not saved."
        WORDS_URL = f"**/api/library/{EID}/words"

        def fake_409(route, request):
            if request.method == "PUT":
                route.fulfill(status=409, content_type="application/json", body=json.dumps({"detail": MSG}))
            else:
                route.continue_()
        page.route(WORDS_URL, fake_409)
        page.locator('#lyric-editor .le-word[data-k="2"]').click()
        page.keyboard.press("ArrowRight")
        try:
            page.wait_for_selector("#ask-dialog[open]", timeout=5000)
        except Exception:  # noqa: BLE001
            pass
        wait(0.3)
        check(page.locator("#ask-dialog").is_visible() and page.locator("#ask-title").inner_text() == "The lyrics were timed again"
              and page.locator("#ask-text").inner_text() == MSG, "409: ons eigen venster met de woorden van de server")
        page.screenshot(path=os.path.join(uit, "6_opnieuw_getimed.png"))
        page.unroute(WORDS_URL)
        page.locator("#ask-ok").click()
        try:
            page.wait_for_function("() => { const t = document.querySelector('#lyric-editor[open] .le-lines li .le-t');"
                                   " return t && t.textContent === '0:00.25'; }", timeout=10000)
            check(True, "409: de editor opent opnieuw, met de nieuwe timing")
        except Exception as ex:  # noqa: BLE001
            check(False, f"409: de editor opent opnieuw, met de nieuwe timing ({ex})")
        wait(0.5)
        page.locator('#lyric-editor .le-word[data-k="2"]').click()
        page.keyboard.press("ArrowRight")
        wait(1.4)
        check(json.loads(puts[-1]).get("made") == MADE2 and page.locator("#lyric-editor .le-status").inner_text() == "Saved",
              f"daarna gaat de nieuwe made mee en is het bewaard ({json.loads(puts[-1]).get('made')})")
        check(abs(starts()[2] - (shift(s0[2]) + 0.01)) < 0.002, "de nieuwe timing + de nieuwe wijziging staan op de server")

        # 8. close; ⋯ › Time the lyrics again asks first (edited earlier? reset removed "edited": no question)
        page.locator("#lyric-editor .le-tools .chip", has_text="Close").click()
        time.sleep(1.0)
        check(page.locator("#lyric-editor").count() == 0 or not page.locator("#lyric-editor").is_visible(), "Close sluit het venster")
        # edit again so it is "by hand", then Time again must ask
        urllib.request.urlopen(urllib.request.Request(
            f"{BASE}/api/library/{EID}/words", method="PUT", headers={"X-Music-Lab": "1", "Content-Type": "application/json"},
            data=json.dumps({"times": [[s, e] for s, e in zip(s0, e0)]}).encode()))
        page.reload()
        page.wait_for_selector(".card", timeout=30000)
        time.sleep(1.0)
        page.locator(".card").first.locator('[data-act="more"]').click()
        page.get_by_text("Time the lyrics again").click()
        time.sleep(0.8)
        page.screenshot(path=os.path.join(uit, "5_opnieuw_vraag.png"))
        check("by hand" in page.locator("#ask-text").inner_text(), "Time again na handwerk vraagt eerst")
        page.locator("#ask-cancel").click()

        # G. "Open the lyric video" in the window: it closes and the song's tab opens, with the editor in it
        page.locator(".card").first.locator('[data-act="more"]').click()
        page.get_by_text("Edit the lyric timing…").click()
        page.wait_for_selector("#lyric-editor .le-word", timeout=15000)
        page.locator("#lyric-editor .le-tools .chip", has_text="Open the lyric video").click()
        page.wait_for_selector("#lv-view .le-word", timeout=30000)
        time.sleep(2.0)
        check(not page.locator("#lyric-editor").is_visible(), "Open the lyric video: het venster is dicht")
        check(page.locator("#lv-view .le-word").count() == 59, "Open the lyric video: de editor staat in het tabblad")
        made = page.evaluate("() => (window.lyricEditorNow() || {}).made")
        check(made == MADE2, f"lyricEditorNow().made = {made}")
        page.screenshot(path=os.path.join(uit, "7_tabblad.png"))

        # H. keys in the tab: a focused button (a look, All keys…) keeps its keys; from the page they are the editor's
        playing = lambda: page.evaluate("() => window.lyricEditorNow().playing")  # noqa: E731
        chosen = lambda: page.evaluate("() => window.lyricEditorNow().sel.word")  # noqa: E731
        tmore = page.locator("#lv-view .le-more")
        tmore.focus()
        page.keyboard.press(" ")
        time.sleep(0.4)
        check(not playing() and tmore.inner_text() == "Fewer keys", "tabblad: Space op een knop drukt die knop in, speelt niet")
        page.keyboard.press(" ")
        page.locator("#lv-view .lv-look").first.focus()
        page.keyboard.press("t")
        page.keyboard.press("p")
        time.sleep(0.3)
        check(page.locator("#lv-view .le-tapbar").is_hidden() and not playing(), "tabblad: T en P op een look doen niets")
        page.evaluate("() => document.activeElement.blur()")
        page.keyboard.press(" ")
        time.sleep(0.6)
        was = playing()
        page.keyboard.press(" ")
        time.sleep(0.3)
        check(was and not playing(), "tabblad: Space op de pagina speelt en pauzeert")
        page.keyboard.press("Tab")
        check(page.evaluate("() => document.activeElement !== document.body") and chosen() is None,
              "tabblad: Tab zonder gekozen woord verplaatst de focus")
        page.locator('#lv-view .le-word[data-k="3"]').click()
        page.keyboard.press("Tab")
        check(chosen() == 4, f"tabblad: Tab met een gekozen woord = het volgende ({chosen()})")

        # I. the page closes within 700 ms of a change: the change is still saved (pagehide + keepalive)
        before = starts()[4]
        for _ in range(3):
            page.keyboard.press("ArrowRight")
        page.reload()
        time.sleep(1.5)
        after = starts()[4]
        check(abs(after - (before + 0.03)) < 0.002, f"pagina dicht binnen 700 ms: toch bewaard ({before} → {after})")

        # J. two close() at once (two quick tab switches): the one that waited for its save leaves the new editor alone
        page.wait_for_selector("#lv-view .le-word", timeout=30000)
        time.sleep(1.5)
        page.locator('#lv-view .le-word[data-k="3"]').click()
        page.keyboard.press("ArrowRight")

        def slow_put(route, request):  # the save takes a while: the second close() and the new mount go first
            if request.method == "PUT":
                time.sleep(1.0)
            route.continue_()
        page.route(WORDS_URL, slow_put)
        r = page.evaluate("""async ([id, title]) => {
          const host = document.querySelector('#lv-view .lv-editor'), list = document.querySelector('#lv-view .lv-lines');
          const a = window.unmountLyricEditor(), b = window.unmountLyricEditor();
          const rb = await b;
          const mounted = window.mountLyricEditor(host, { id, title }, { listHost: list, position: 0 });
          const ra = await a;
          const rm = await mounted;
          return { ra, rb, rm, alive: !!window.lyricEditorNow(), blocks: host.querySelectorAll('.le-word').length };
        }""", [EID, "Paper Boats"])
        page.unroute(WORDS_URL)
        check(r["ra"] and r["rb"] and r["rm"] and r["alive"] and r["blocks"] == 59, f"twee close() tegelijk: de nieuwe editor blijft {r}")
        check(not errors, f"geen paginafouten {errors}")
        b.close()
finally:
    srv.terminate()
    try:
        srv.wait(30)
    except subprocess.TimeoutExpired:
        srv.kill()
    log.close()
    shutil.rmtree(tmp, ignore_errors=True)
print("FOUTEN:", fouten if fouten else "geen")
