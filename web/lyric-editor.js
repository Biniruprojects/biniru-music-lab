"use strict";
// LRC module L2 (21 Dec 2026): the timing editor. When every word of a song is sung comes from the music model (L1,
// app/lyric_timing.py) and is close, not perfect: the error is per word, so no single shift can repair it (the
// slider of 20 Dec failed on exactly that). Here a person repairs the words that are off:
//   - drag a word on the timeline, or its left / right edge (only its start / end);
//   - choose a word and press ← → (10 ms, Shift 100 ms; Ctrl moves only its start);
//   - choose a line (↑ ↓ or click it) and ← → moves the whole line;
//   - tap along: the song plays from a line and every Space is the next word (how Binioke did it), slower if wanted.
// Measured 21 Dec: the first word of a line is the weak spot (a third of them 0.6-2.5 s early), so a line's first
// word and its start are the easiest to reach. Everything is saved by itself; words.auto.json keeps what the model
// found ("Back to the model's timing"). "Light words up early" is a preference for the preview and the video (L3), not
// a repair. L3 puts this editor in the Lyric Video tab: it builds itself in any container (openLyricEditor = a window).
// Uses the page's own helpers from app.js: $, api, OWN, openAsk, askConfirm, showError, esc, player, loadLibrary.

(() => {
  const STEP = 0.01;        // ← →
  const BIG_STEP = 0.1;     // Shift + ← →
  const MIN_WORD = 0.02;    // the shortest a word can be, seconds
  const PREROLL = 2.0;      // tapping and playing a line start this much earlier
  const SAVE_AFTER = 700;   // ms after the last change
  const EDGE_PX = 6;        // a word's edge on the timeline, for dragging its start or end
  const ZOOMS = [30, 50, 80, 120, 180, 260, 400];  // pixels per second

  let ed = null;  // the open editor

  const fmtClock = (t) => {
    t = Math.max(0, t || 0);
    const m = Math.floor(t / 60);
    return `${m}:${(t - m * 60).toFixed(2).padStart(5, "0")}`;
  };
  const make = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  // A focused control keeps its own keys: Space presses the button, Tab goes on from it (UX review: Space on Render
  // played the song, and Tab never reached the looks).
  const CONTROL = "button, a[href], input, select, textarea, summary, [contenteditable]:not([contenteditable='false']), "
    + "[role=button], [role=link], [role=checkbox], [role=radio], [role=switch], [role=tab], [role=menuitem], "
    + "[role=option], [role=slider], [role=spinbutton], [role=combobox], [role=listbox], [role=textbox]";
  // After a mouse click our own buttons give the keys back to the editor (a key press on them keeps the focus there)
  const letGo = (e) => { if (e && e.detail && e.currentTarget && e.currentTarget.blur) e.currentTarget.blur(); };

  // ------------------------------------------------------------------ open and close
  async function openLyricEditor(m) {
    // the tab's editor makes room (the tab mounts it again when it is shown again)
    if (ed && (!ed.embedded || !(await close()))) return;
    let data, peaks;
    try {
      [data, peaks] = await Promise.all([api(`/api/library/${m.id}/words`), api(`/api/library/${m.id}/peaks`)]);
    } catch (e) { showError(e.message); return; }
    if (typeof player !== "undefined" && !player.paused) player.pause();
    const old = $("#lyric-editor");
    if (old) old.remove();  // a fresh window every time: no key handler of an earlier one stays behind
    const dlg = make("dialog", "lyric-editor");
    dlg.id = "lyric-editor";
    document.body.appendChild(dlg);
    build(dlg, m, data, peaks);
    dlg.oncancel = (e) => { e.preventDefault(); escape(); };  // Esc: stop tapping first, then close
    dlg.showModal();
    // showModal focuses the first button; then Space would press it. The keys go to the editor until Tab is used.
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
    layout();
    render();
  }
  window.openLyricEditor = openLyricEditor;

  // L3: the same editor inside the Lyric Video tab. host gets the tools, the transport and the timeline; listHost the
  // lines; the tab's video preview takes the place of the karaoke lines (it reads lyricEditorNow() every frame).
  // One editor at a time: switching tabs unmounts it (it saves first) and mounts it for the other song.
  async function mountLyricEditor(host, m, { listHost = null, position = 0 } = {}) {
    if (ed && !(await unmountLyricEditor())) return false;
    if (window.closeLyricEditorWindow) await window.closeLyricEditorWindow();
    let data, peaks;
    try {
      [data, peaks] = await Promise.all([api(`/api/library/${m.id}/words`), api(`/api/library/${m.id}/peaks`)]);
    } catch (e) { showError(e.message); return false; }
    host.textContent = "";
    if (listHost) listHost.textContent = "";
    build(host, m, data, peaks, { listHost });
    ed.audio.currentTime = Math.max(0, Math.min(position || 0, ed.dur));
    layout();
    render();
    return true;
  }
  // false = the last change could not be saved and the person chose to stay
  async function unmountLyricEditor() {
    return close();
  }
  window.mountLyricEditor = mountLyricEditor;
  window.unmountLyricEditor = unmountLyricEditor;
  window.closeLyricEditorWindow = async () => (ed && !ed.embedded ? close() : true);
  // What the video preview draws: the time, whether it plays, and the times as they are now (also while dragging).
  // made: when the timing this editor holds was made (words.made); another one = the lyrics were timed again since.
  window.lyricEditorNow = () => (ed && ed.embedded ? {
    id: ed.m.id, t: ed.audio.currentTime || 0, playing: !ed.audio.paused, T: ed.T, words: ed.words, lines: ed.lines,
    early: ed.early, ver: ed.ver, dur: ed.dur, sel: ed.sel, made: ed.made,
  } : null);
  window.lyricEditorSeek = (t) => {
    if (!ed || !ed.embedded) return;
    ed.audio.currentTime = Math.max(0, Math.min(t, ed.dur));
    const x = ed.audio.currentTime * px();  // the timeline and the lines follow (they only did while playing)
    const view = ed.scroll.clientWidth;
    if (x < ed.scroll.scrollLeft || x > ed.scroll.scrollLeft + view * 0.85) ed.scroll.scrollLeft = Math.max(0, x - view * 0.3);
    render();
    const row = ed.list.children[lineAt(ed.audio.currentTime)];
    if (row) row.scrollIntoView({ block: "nearest" });
  };
  window.lyricEditorToggle = () => { if (ed && ed.embedded) togglePlay(); };
  window.lyricEditorPause = () => { if (ed && !ed.audio.paused) ed.audio.pause(); };

  // Two quick tab switches can run two close() calls at once: the one that waited for its save stops when the other
  // already closed this editor (ed !== me), so it never tears down the editor that was mounted after it.
  async function close() {
    const me = ed;
    if (!me) return true;
    stopTap();
    me.audio.pause();
    if (me.timer || me.dirty) {
      me.closing = true;
      const ok = await saveNow();
      if (ed !== me) return true;
      me.closing = false;
      if (!ok) {
        const anyway = await askConfirm("Close without saving?", `The last change was not saved: ${me.error}`,
          { ok: "Close anyway", danger: true });
        if (ed !== me) return true;
        if (!anyway) return false;
      }
    }
    cancelAnimationFrame(me.raf);
    window.removeEventListener("resize", me.onResize);
    document.removeEventListener("keydown", me.onKey, true);
    if (me.resizeObs) me.resizeObs.disconnect();
    me.audio.removeAttribute("src");
    me.audio.load();
    if (me.embedded) {
      me.host.textContent = "";
      if (me.listHost) me.listHost.textContent = "";
    } else me.dlg.close();
    ed = null;
    if (typeof loadLibrary === "function") loadLibrary();  // the card shows "edited", and Time again asks first
    return true;
  }

  // true = Esc did something here (in the tab, Esc never closes: the tab has its own ×)
  function escape() {
    if (!ed) return false;
    if (ed.tap) { stopTap(); return true; }
    if (ed.stopAt != null && !ed.audio.paused) { ed.audio.pause(); return true; }
    if (ed.sel.word != null || ed.sel.line != null) { ed.sel = { word: null, line: null }; render(); return true; }
    if (ed.embedded) return false;
    close();
    return true;
  }

  // ------------------------------------------------------------------ the data: words in order, times beside them
  // lost: the model did not find this line in the song (21 Dec: a YuE2 cover that sings other words) and nobody
  // placed it by hand yet. Its words were spread evenly over the gap; the editor marks it.
  // placed: the lines placed by hand earlier; they are sent along with every save, so the list is always complete.
  function load(doc, foundMin = 0.55) {
    const words = [];
    const lines = [];
    const times = [];
    const placed = new Set();
    (doc.lines || []).forEach((ln, li) => {
      const first = words.length;
      ln.words.forEach((w) => { words.push({ w: w.w, line: li }); times.push([w.start, w.end]); });
      lines.push({ text: ln.text, section: ln.section || "", first, last: words.length - 1,
        lost: ln.found != null && ln.found < foundMin && !ln.placed });
      if (ln.placed) placed.add(li);
    });
    return { words, lines, times, placed };
  }
  function placedLine(li) {  // a person moved or tapped this line: it is no longer "not found"
    if (li == null || li < 0) return;
    ed.placed.add(li);
    if (ed.lines[li] && ed.lines[li].lost) { ed.lines[li].lost = false; markLost(); }
  }
  // The lines the model did not find: in the list, on the timeline, and in the head how many, as a way to the first.
  // The same words as the tab's note under Render ("found" sounded as if the lyrics were wrong).
  function markLost() {
    const n = ed.lines.filter((ln) => ln.lost).length;
    ed.lostNote.textContent = n === 1 ? "1 line is not in the video ›" : `${n} lines are not in the video ›`;
    ed.lostNote.title = n === 1
      ? `1 of ${ed.lines.length} lines is not in the video: the music model did not hear it in the song. `
        + "Want it in? Choose it, then tap it along (T) or drag its words."
      : `${n} of ${ed.lines.length} lines are not in the video: the music model did not hear them in the song. `
        + "Want one in? Choose it, then tap it along (T) or drag its words.";
    ed.lostNote.hidden = !n;
    [...ed.list.children].forEach((row, li) => row.classList.toggle("lost", !!ed.lines[li].lost));
    ed.blocks.forEach((b, k) => b.classList.toggle("lost", !!ed.lines[ed.words[k].line].lost));
  }
  function showFirstLost() {
    const li = ed.lines.findIndex((ln) => ln.lost);
    if (li < 0) return;
    selectLine(li, true);
    const row = ed.list.children[li];
    if (row) row.scrollIntoView({ block: "nearest" });
  }
  const copyTimes = (t) => t.map((p) => [p[0], p[1]]);
  // What Undo and Redo bring back: the times AND which lines count as placed. A line that was not found and got one
  // accidental nudge is "not found" again after Ctrl+Z (else it came into the video at made-up times).
  const snap = () => ({ T: copyTimes(ed.T), placed: new Set(ed.placed), lost: ed.lines.map((ln) => ln.lost) });
  function restore(s) {
    ed.T = s.T;
    ed.placed = s.placed;
    s.lost.forEach((v, li) => { ed.lines[li].lost = v; });  // the same line objects: the tab reads them every frame
    markLost();
  }

  // Starts never go back, a word lasts at least MIN_WORD and ends before the next one starts (the server checks
  // the first; the video needs all three).
  function normalize(T, dur) {
    for (let k = 0; k < T.length; k++) {
      if (k > 0 && T[k][0] < T[k - 1][0] + MIN_WORD) T[k][0] = T[k - 1][0] + MIN_WORD;
      T[k][0] = Math.min(Math.max(0, T[k][0]), dur);
      if (T[k][1] < T[k][0] + MIN_WORD) T[k][1] = T[k][0] + MIN_WORD;
    }
    for (let k = 0; k < T.length - 1; k++) {
      if (T[k][1] > T[k + 1][0]) T[k][1] = Math.max(T[k][0] + MIN_WORD / 2, T[k + 1][0]);
    }
    for (const p of T) { p[0] = Math.round(p[0] * 1000) / 1000; p[1] = Math.round(Math.min(p[1], dur + 1) * 1000) / 1000; }
  }

  // ------------------------------------------------------------------ edits (all through change(): undo + save)
  // merge: presses of the same key on the same word (or line) shortly after each other are ONE step for Undo
  // (21 Dec test: five presses of → needed five Ctrl+Z). line: the line this places by hand (after the snapshot).
  function change(fn, merge = null, line = null) {
    const now = performance.now();
    const same = merge && ed.lastMerge && ed.lastMerge.key === merge && now - ed.lastMerge.t < 1500;
    if (!same) {
      ed.undo.push(snap());
      if (ed.undo.length > 300) ed.undo.shift();
      ed.redo = [];
    }
    ed.lastMerge = merge ? { key: merge, t: now } : null;
    if (line != null) placedLine(line);
    fn(ed.T);
    normalize(ed.T, ed.dur);
    moved();
  }
  function moved() {  // the times changed: place the words again, save in a moment
    ed.ver++;
    scheduleSave();
    render();
  }

  // Move word k by dt: start and end together, never past the word before or after it.
  function moveWord(T, k, dt, base = T) {
    const [s, e] = base[k];
    const lo = k > 0 ? base[k - 1][0] + MIN_WORD : 0;
    const hi = k < T.length - 1 ? base[k + 1][0] - MIN_WORD : ed.dur - MIN_WORD;
    const ns = Math.min(Math.max(s + dt, lo), Math.max(lo, hi));
    T[k] = [ns, ns + (e - s)];
    if (k > 0 && T[k - 1][1] > ns) T[k - 1][1] = Math.max(T[k - 1][0] + MIN_WORD, ns);
  }
  // Only the start of word k (its end stays): the repair for a first word that swallowed the pause before it.
  function moveStart(T, k, dt, base = T) {
    const [s, e] = base[k];
    const lo = k > 0 ? base[k - 1][0] + MIN_WORD : 0;
    const ns = Math.min(Math.max(s + dt, lo), e - MIN_WORD);
    T[k] = [ns, e];
    if (k > 0 && T[k - 1][1] > ns) T[k - 1][1] = Math.max(T[k - 1][0] + MIN_WORD, ns);
  }
  function moveEnd(T, k, dt, base = T) {
    const [s, e] = base[k];
    const hi = k < T.length - 1 ? base[k + 1][0] : ed.dur;
    T[k] = [s, Math.min(Math.max(e + dt, s + MIN_WORD), hi)];
  }
  // A whole line: all its words by dt, between the lines around it.
  function moveLine(T, li, dt, base = T) {
    const { first, last } = ed.lines[li];
    const lo = first > 0 ? base[first - 1][0] + MIN_WORD : 0;
    const hi = last < T.length - 1 ? base[last + 1][0] - MIN_WORD : ed.dur - MIN_WORD;
    const d = Math.min(Math.max(dt, lo - base[first][0]), hi - base[last][0]);
    for (let k = first; k <= last; k++) T[k] = [base[k][0] + d, base[k][1] + d];
    if (first > 0 && T[first - 1][1] > T[first][0]) T[first - 1][1] = Math.max(T[first - 1][0] + MIN_WORD, T[first][0]);
  }

  function undo() {
    if (!ed.undo.length) return;
    ed.redo.push(snap());
    restore(ed.undo.pop());
    ed.lastMerge = null;
    moved();
  }
  function redo() {
    if (!ed.redo.length) return;
    ed.undo.push(snap());
    restore(ed.redo.pop());
    ed.lastMerge = null;
    moved();
  }

  async function backToModel() {
    if (!(await askConfirm("Back to the model's timing?",
      "Every change you made by hand to this song's timing is replaced by what the music model found. Undo can still bring your changes back while this window is open.",
      { ok: "Back to the model's timing" }))) return;
    const me = ed;
    if (!me) return;
    try {
      await saveNow();
      if (ed !== me || me.stale) return;  // timed again meanwhile: the new timing opens instead
      const r = await api(`/api/library/${ed.m.id}/words/reset`, { json: {} });
      if (ed !== me) return;
      const fresh = load(r.words, ed.foundMin);
      if (fresh.times.length !== ed.T.length) { showError("The model's timing has other words. Close the editor and open it again."); return; }
      ed.undo.push(snap());
      ed.redo = [];
      ed.T = fresh.times;
      ed.made = r.words.made || ed.made;  // words.json is the model's file now: its "made" is what the server compares
      ed.placed = fresh.placed;
      ed.lines.forEach((ln, li) => { ln.lost = fresh.lines[li].lost; });
      markLost();
      ed.ver++;
      ed.dirty = false;
      setStatus("Back to the model's timing");
      render();
    } catch (e) { showError(e.message); }
  }

  // ------------------------------------------------------------------ saving (by itself, like the lyric video project)
  function setStatus(text, bad = false) {
    ed.status.textContent = text;
    ed.status.classList.toggle("bad", bad);
  }
  function scheduleSave() {
    if (ed.stale) return;  // timed again: this timing is not saved any more
    ed.dirty = true;
    setStatus("Changed…");
    clearTimeout(ed.timer);
    ed.timer = setTimeout(saveNow, SAVE_AFTER);
  }
  // What PUT /words needs, and no more (a keepalive body may be 64 KB at most). made: the timing this editor opened
  // with; the server answers 409 when the lyrics were timed again since.
  function saveBody(e) {
    const T = copyTimes(e.T);
    normalize(T, e.dur);  // while tapping, words after the tapped one can still lie before it
    const body = { times: T, show_early: e.early, placed: [...e.placed] };
    if (e.made) body.made = e.made;
    return body;
  }
  async function saveNow() {
    const me = ed;
    if (!me) return true;
    clearTimeout(me.timer);
    me.timer = null;
    if (!me.dirty || me.stale) return true;
    const body = saveBody(me);
    me.dirty = false;
    me.saving = true;
    setStatus("Saving…");
    try {
      await api(`/api/library/${me.m.id}/words`, { method: "PUT", json: body });
      if (ed === me && !me.dirty) setStatus("Saved");
      return true;
    } catch (e) {
      if (e.status === 409) { timedAgain(me, e.message); return true; }  // nothing here is worth saving any more
      me.dirty = true;
      me.error = e.message;
      if (ed === me) setStatus(`Not saved: ${e.message}`, true);
      return false;
    } finally {
      me.saving = false;
    }
  }
  // Closing or reloading the page within SAVE_AFTER of a change (or during a save, which the page would cut off):
  // the change goes at once, with keepalive, which outlives the page. Over 64 KB (some 3,500 words) it cannot.
  window.addEventListener("pagehide", () => {
    const me = ed;
    if (!me || me.stale || !(me.timer || me.dirty || me.saving)) return;
    clearTimeout(me.timer);
    me.timer = null;
    me.dirty = false;
    try {
      fetch(`/api/library/${me.m.id}/words`, { method: "PUT", keepalive: true,
        headers: { ...OWN, "Content-Type": "application/json" }, body: JSON.stringify(saveBody(me)) }).catch(() => {});
    } catch (_) { /* too big for keepalive: nothing more can be done while the page goes */ }
  });

  // 409 from PUT: the lyrics were timed again while this editor was open ("Time the lyrics again" finished). What it
  // holds is the old timing, and it must never be written over the new one. Say so (the server's words), then open
  // the new timing in the same place: the window again, or the tab's editor at the same moment of the song.
  async function timedAgain(me, msg) {
    if (me.stale) return;
    me.stale = true;
    me.dirty = false;
    clearTimeout(me.timer);
    me.timer = null;
    if (ed === me) {
      stopTap();
      me.audio.pause();
      setStatus("Timed again: this change was not saved", true);
    }
    await openAsk({ title: "The lyrics were timed again",
      text: msg || "This song's lyrics were timed again while the editor was open, so the last change was not saved.",
      ok: "Open the new timing", cancel: null });
    if (ed !== me || me.closing) return;
    const { m, embedded, host, listHost } = me;
    const position = me.audio.currentTime || 0;
    if (!(await close())) return;
    if (!embedded) await openLyricEditor(m);
    else if (host.isConnected) await mountLyricEditor(host, m, { listHost, position });
  }

  // ------------------------------------------------------------------ playing and tapping
  function playFrom(t, stopAt = null) {
    ed.audio.currentTime = Math.max(0, Math.min(t, ed.dur));
    ed.stopAt = stopAt;
    ed.audio.play().catch(() => {});
  }
  function playSelection() {
    const { word, line } = ed.sel;
    if (word != null) playFrom(ed.T[word][0] - 0.5, ed.T[word][1] + 0.4);
    else if (line != null) {
      const { first, last } = ed.lines[line];
      playFrom(ed.T[first][0] - 0.8, ed.T[last][1] + 0.5);
    }
  }
  function togglePlay() {
    if (ed.audio.paused) { ed.stopAt = null; ed.audio.play().catch(() => {}); } else ed.audio.pause();
  }

  function lineAt(t) {
    let li = 0;
    for (let i = 0; i < ed.lines.length; i++) if (ed.T[ed.lines[i].first][0] <= t) li = i;
    return li;
  }

  function startTap() {
    const li = ed.sel.line != null ? ed.sel.line : ed.sel.word != null ? ed.words[ed.sel.word].line : lineAt(ed.audio.currentTime);
    stopTap();
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();  // Space = tap, not a button
    ed.undo.push(snap());  // before the first tap places the line: one Ctrl+Z undoes all of it
    ed.redo = [];
    ed.lastMerge = null;
    ed.tap = { next: ed.lines[li].first, last: null };
    ed.sel = { word: null, line: li };
    ed.tapBar.hidden = false;
    playFrom(ed.T[ed.lines[li].first][0] - PREROLL);
    render();
  }
  // Every tap is the start of the next word. The word before it then ends there, when it was tapped too (singing goes
  // on); a word that was not tapped only gets shorter if it would run into this one.
  function tap() {
    const k = ed.tap.next;
    if (k >= ed.T.length) { stopTap(); return; }
    const T = ed.T;
    const lo = k > 0 ? T[k - 1][0] + MIN_WORD : 0;
    const t = Math.max(ed.audio.currentTime, lo);
    const len = T[k][1] - T[k][0];
    T[k] = [t, t + len];
    if (k > 0) {
      if (ed.tap.last === k - 1) T[k - 1][1] = Math.max(T[k - 1][0] + MIN_WORD, t);
      else if (T[k - 1][1] > t) T[k - 1][1] = Math.max(T[k - 1][0] + MIN_WORD, t);
    }
    ed.tap.last = k;
    ed.tap.next = k + 1;
    placedLine(ed.words[k].line);
    if (ed.tap.next >= T.length) stopTap(); else moved();
  }
  function stopTap() {
    if (!ed || !ed.tap) return;
    ed.tap = null;
    ed.tapBar.hidden = true;
    ed.audio.pause();
    normalize(ed.T, ed.dur);  // a tapped word may now sit past words that were not tapped: they move along
    moved();
  }

  // ------------------------------------------------------------------ building the window
  // root: the window (a <dialog>), or in the Lyric Video tab a plain element (embedded: no karaoke lines, no Close)
  function build(root, m, data, peaks, { listHost = null } = {}) {
    const doc = data.words;
    const { words, lines, times, placed } = load(doc, data.found_min);
    const dur = Number(data.duration) || doc.duration || (times.length ? times[times.length - 1][1] + 2 : 60);
    const embedded = root.tagName !== "DIALOG";
    ed = {
      m, dlg: embedded ? null : root, host: embedded ? root : null, listHost, embedded,
      words, lines, T: times, dur, peaks: peaks.peaks || [], pps: peaks.per_second || 50,
      early: doc.show_early != null ? doc.show_early : data.show_early_default,
      sel: { word: null, line: null }, undo: [], redo: [], tap: null, stopAt: null, dirty: false, timer: null,
      error: "", zoom: 3, drag: null, raf: 0, lastLine: -1, ver: 0, drawnKey: "", placed,
      foundMin: data.found_min, made: doc.made || "", saving: false, closing: false, stale: false,
    };
    ed.audio = new Audio(`/api/library/${m.id}/audio`);
    ed.audio.preload = "auto";
    const dlg = root;

    const head = make("div", "le-head");
    head.appendChild(make("h2", "", embedded ? "Timing" : `Lyric timing · ${m.title || "Song"}`));
    // "· saved": there is no Save button, every change is kept by itself (it was the last item of the key line)
    ed.status = make("span", "le-status", doc.edited ? "Changed by hand · saved" : "As the model found it · saved");
    ed.status.title = "Every change is saved by itself.";
    head.appendChild(ed.status);
    ed.lostNote = make("button", "le-lost");  // text and tooltip: markLost()
    ed.lostNote.type = "button";
    ed.lostNote.addEventListener("click", (e) => { letGo(e); showFirstLost(); });
    head.appendChild(ed.lostNote);
    const tools = make("div", "le-tools");
    const chip = (label, fn, title = "") => {
      const b = make("button", "chip", label);
      b.type = "button";
      if (title) b.title = title;
      b.addEventListener("click", (e) => { letGo(e); fn(e); });
      tools.appendChild(b);
      return b;
    };
    ed.undoBtn = chip("Undo", undo, "Ctrl+Z");
    ed.redoBtn = chip("Redo", redo, "Ctrl+Y");
    const early = make("label", "le-early");
    early.title = "Each word lights up this much before it is sung, in this preview and in the lyric video. "
      + "It changes nothing in the timing itself, nor in the LRC and SRT files.";
    early.append("Light words up early ");
    // A text box, not a number box: that one shows "0,07" on a PC set to Dutch, in an English page (UX review S2).
    // Written with a dot, read with a dot or a comma; ↑ ↓ step 0.01 as the number box did; 0 to 0.5 s.
    const earlyIn = make("input");
    earlyIn.type = "text";
    earlyIn.lang = "en";
    earlyIn.inputMode = "decimal";
    earlyIn.autocomplete = "off";
    earlyIn.spellcheck = false;
    const fmtEarly = (v) => v.toFixed(2);
    const readEarly = () => {
      const v = Number(earlyIn.value.trim().replace(",", "."));
      return Number.isFinite(v) && earlyIn.value.trim() !== "" ? v : ed.early;  // unreadable: what it was
    };
    const setEarly = (v) => {
      v = Math.round(Math.min(0.5, Math.max(0, v)) * 100) / 100;
      earlyIn.value = fmtEarly(v);
      if (v === ed.early) return;
      ed.early = v;
      scheduleSave();
      render();
    };
    earlyIn.value = fmtEarly(ed.early);
    earlyIn.addEventListener("change", () => {
      setEarly(readEarly());
      earlyIn.blur();  // Space plays again, it does not type in the box
    });
    earlyIn.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); earlyIn.blur(); return; }  // blur = change
      if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
      e.preventDefault();
      setEarly(readEarly() + (e.key === "ArrowUp" ? 0.01 : -0.01));
    });
    early.append(earlyIn, " s");
    tools.appendChild(early);
    if (data.auto) chip("Back to the model's timing", backToModel);
    if (!embedded) {
      // The window is no dead end for someone who came to make a video (UX review S13): it saves and closes first
      if (typeof window.openLyricVideo === "function") {
        chip("Open the lyric video", async () => { if (await close()) window.openLyricVideo(m); });
      }
      chip("Close", close);
    }
    head.appendChild(tools);

    const main = make("div", "le-main");
    ed.stage = make("div", "le-stage");
    ed.stage.addEventListener("click", (e) => {
      const w = e.target.closest("[data-k]");
      if (w) select(Number(w.dataset.k));
    });
    ed.list = make("ol", "le-lines");
    lines.forEach((ln, li) => {
      const row = make("li");
      row.dataset.li = String(li);
      if (ln.section && (li === 0 || lines[li - 1].section !== ln.section)) row.appendChild(make("span", "le-sec", ln.section));
      row.appendChild(make("span", "le-t"));
      row.appendChild(make("span", "le-txt", ln.text));
      row.addEventListener("click", () => selectLine(li, true));
      row.addEventListener("dblclick", () => { selectLine(li, false); playSelection(); });
      ed.list.appendChild(row);
    });
    main.append(ed.stage, ed.list);

    const transport = make("div", "le-transport");
    ed.playBtn = make("button", "play", "▶");
    ed.playBtn.type = "button";
    ed.playBtn.setAttribute("aria-label", "Play");
    ed.playBtn.addEventListener("click", (e) => { letGo(e); togglePlay(); });
    ed.time = make("span", "le-time");
    const speed = make("select");
    speed.title = "Slower is easier for tapping along; the times stay right.";
    for (const [v, label] of [["1", "1×"], ["0.75", "0.75×"], ["0.5", "0.5×"]]) {
      const o = make("option", "", label);
      o.value = v;
      speed.appendChild(o);
    }
    speed.addEventListener("change", () => { ed.audio.playbackRate = Number(speed.value); speed.blur(); });
    const tapBtn = make("button", "chip", "Tap along from the chosen line (T)");
    tapBtn.type = "button";
    tapBtn.addEventListener("click", startTap);
    const zoom = make("label", "le-zoom", "Zoom ");
    const zoomIn = make("input");
    zoomIn.type = "range";
    zoomIn.min = "0";
    zoomIn.max = String(ZOOMS.length - 1);
    zoomIn.value = String(ed.zoom);
    zoomIn.addEventListener("input", () => setZoom(Number(zoomIn.value)));
    ed.zoomIn = zoomIn;
    zoom.appendChild(zoomIn);
    transport.append(ed.playBtn, ed.time, speed, tapBtn, zoom);

    ed.tapBar = make("div", "le-tapbar");
    ed.tapBar.hidden = true;
    const big = make("button", "le-tapbtn", "TAP");
    big.type = "button";
    big.addEventListener("pointerdown", (e) => { e.preventDefault(); if (ed.tap) tap(); });
    const stop = make("button", "chip", "Stop tapping (Esc)");
    stop.type = "button";
    stop.addEventListener("click", (e) => { letGo(e); stopTap(); });
    ed.tapBar.append(make("span", "", "Tapping along: press Space (or TAP) the moment each word starts. The lit word is the next one."), big, stop);

    const tl = make("div", "le-timeline");
    ed.scroll = make("div", "le-scroll");
    ed.inner = make("div", "le-inner");
    ed.canvas = make("canvas", "le-wave");
    ed.track = make("div", "le-words");
    ed.head = make("div", "le-playhead");
    ed.blocks = words.map((w, k) => {
      const b = make("div", `le-word${lines[w.line] && w.line % 2 ? " odd" : ""}`, w.w);
      b.dataset.k = String(k);
      b.title = w.w;  // a short word's block cuts it off at a low zoom ("th", "mak")
      ed.track.appendChild(b);
      return b;
    });
    ed.track.appendChild(ed.head);
    ed.inner.append(ed.canvas, ed.track);
    ed.scroll.appendChild(ed.inner);
    tl.appendChild(ed.scroll);
    ed.scroll.addEventListener("scroll", drawWave);
    ed.track.addEventListener("pointerdown", pointerDown);
    ed.track.addEventListener("pointermove", hover);
    ed.track.addEventListener("dblclick", (e) => {
      const b = e.target.closest(".le-word");
      if (b) { select(Number(b.dataset.k)); playSelection(); }
    });
    ed.scroll.addEventListener("wheel", (e) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      setZoom(ed.zoom + (e.deltaY < 0 ? 1 : -1), e.clientX);
    }, { passive: false });

    // The three basics; the full list in the same place on request (UX review: 11 items in two lines on a first visit)
    const KEYS_FEW = "Drag a word to move it · Double-click to hear it · Space: play / pause · ";
    const KEYS_ALL = "Click a word to choose it, double-click to hear it · ← → move it 10 ms (Shift: 100 ms) · "
      + "Ctrl+← → move only its start · drag a word, or its left or right edge · ↑ ↓ choose a line, then ← → move the "
      + "whole line · Tab: the next word (once a word is chosen) · P: play the chosen word or line · T: tap along · "
      + "Space: play / pause · Ctrl+Z: undo · ";
    const keys = make("p", "hint le-keys");
    const keysText = make("span", "", KEYS_FEW);
    const keysMore = make("button", "le-more", "All keys…");
    keysMore.type = "button";
    keysMore.setAttribute("aria-expanded", "false");
    keysMore.addEventListener("click", (e) => {
      letGo(e);
      const all = keysMore.getAttribute("aria-expanded") !== "true";
      keysText.textContent = all ? KEYS_ALL : KEYS_FEW;
      keysMore.textContent = all ? "Fewer keys" : "All keys…";
      keysMore.setAttribute("aria-expanded", String(all));
    });
    keys.append(keysText, keysMore);
    if (embedded) {  // the video preview stands where the karaoke lines were; the lines go where the tab wants them
      if (listHost) listHost.appendChild(ed.list);
      dlg.append(head, transport, ed.tapBar, tl, keys);
      ed.resizeObs = new ResizeObserver(() => { if (ed) { layout(); render(); } });
      ed.resizeObs.observe(ed.scroll);
    } else dlg.append(head, main, transport, ed.tapBar, tl, keys);
    markLost();

    ed.audio.addEventListener("play", () => { ed.playBtn.textContent = "❚❚"; loop(); });
    ed.audio.addEventListener("pause", () => { ed.playBtn.textContent = "▶"; ed.stopAt = null; render(); });
    ed.audio.addEventListener("ended", () => { if (ed && ed.tap) stopTap(); });
    // On the document and before the page's own keys: after a click on a button (blurred) the keys go to the page,
    // whose Space starts the library's player (21 Dec test: the first tap went there).
    ed.onKey = onKey;
    document.addEventListener("keydown", ed.onKey, true);
    ed.onResize = () => { layout(); render(); };
    window.addEventListener("resize", ed.onResize);
  }

  // ------------------------------------------------------------------ choosing
  function select(k) {
    ed.sel = { word: k, line: null };
    reveal(k);
    render();
  }
  function selectLine(li, seek) {
    ed.sel = { word: null, line: li };
    if (seek && ed.audio.paused) ed.audio.currentTime = Math.max(0, ed.T[ed.lines[li].first][0] - 0.5);
    reveal(ed.lines[li].first);
    render();
  }
  function reveal(k) {  // the word in view on the timeline
    const x = ed.T[k][0] * px();
    const view = ed.scroll.clientWidth;
    if (x < ed.scroll.scrollLeft + 40 || x > ed.scroll.scrollLeft + view - 80) ed.scroll.scrollLeft = Math.max(0, x - view * 0.3);
  }

  // ------------------------------------------------------------------ keys
  function onKey(e) {
    if (!ed) return;
    if (ed.embedded) {
      // in the tab: only while the tab is in view and no window (ours or another) is open over it
      if (!ed.host.isConnected || ed.host.offsetParent === null || $("dialog[open]")) return;
    } else if (!ed.dlg.open) return;
    const ask = $("#ask-dialog");
    if (ask && ask.open) return;  // our own question window on top: its keys are its own
    if (e.key === "Escape") {  // the window: its cancel event handles it (escape()); the tab: here
      if (ed.embedded && escape()) { e.preventDefault(); e.stopPropagation(); }
      return;
    }
    // Only from the page itself, the timeline, the lines or the preview: a focused button, link, box or menu keeps
    // Space, Enter, Tab and the letters (in the tab and in the window alike).
    if (e.target && e.target.closest && e.target.closest(CONTROL)) return;
    if (handleKey(e)) { e.preventDefault(); e.stopPropagation(); }
  }
  // Tab is "the next word" only with a word chosen and the focus on the timeline or nowhere; else it moves the focus
  function onTimeline(t) {
    return !t || t === document.body || t === document.documentElement || t === ed.dlg || ed.scroll.contains(t);
  }
  // true = the key was ours
  function handleKey(e) {
    const k = e.key;
    if (k === " ") {
      if (ed.tap) tap(); else togglePlay();
      return true;
    }
    if (ed.tap) {
      if (k === "Enter") { tap(); return true; }
      return false;  // while tapping, only Space / Enter / Esc
    }
    const ctrl = e.ctrlKey || e.metaKey;
    if (ctrl && (k === "z" || k === "Z")) { if (e.shiftKey) redo(); else undo(); return true; }
    if (ctrl && (k === "y" || k === "Y")) { redo(); return true; }
    if (k === "ArrowLeft" || k === "ArrowRight") {
      const dt = (k === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? BIG_STEP : STEP);
      if (ed.sel.word != null) {
        change((T) => (ctrl ? moveStart : moveWord)(T, ed.sel.word, dt), `${ctrl ? "s" : "w"}${ed.sel.word}`,
          ed.words[ed.sel.word].line);
      } else if (ed.sel.line != null) {
        change((T) => moveLine(T, ed.sel.line, dt), `l${ed.sel.line}`, ed.sel.line);
      }
      return true;
    }
    if (k === "ArrowUp" || k === "ArrowDown") {
      const cur = ed.sel.line != null ? ed.sel.line : ed.sel.word != null ? ed.words[ed.sel.word].line : lineAt(ed.audio.currentTime) - (k === "ArrowDown" ? 1 : 0);
      selectLine(Math.min(ed.lines.length - 1, Math.max(0, cur + (k === "ArrowDown" ? 1 : -1))), true);
      return true;
    }
    if (k === "Tab") {
      if (ed.sel.word == null || !onTimeline(e.target)) return false;
      select(Math.min(ed.words.length - 1, Math.max(0, ed.sel.word + (e.shiftKey ? -1 : 1))));
      return true;
    }
    if (k === "p" || k === "P" || k === "Enter") { playSelection(); return true; }
    if (k === "t" || k === "T") { startTap(); return true; }
    if (k === "+" || k === "=") { setZoom(ed.zoom + 1); return true; }
    if (k === "-") { setZoom(ed.zoom - 1); return true; }
    return false;
  }

  // ------------------------------------------------------------------ the timeline: drag a word or its edges
  const px = () => ZOOMS[ed.zoom];
  function setZoom(z, clientX = null) {
    z = Math.max(0, Math.min(ZOOMS.length - 1, z));
    if (z === ed.zoom) return;
    const rect = ed.scroll.getBoundingClientRect();
    const anchorX = clientX == null ? rect.width / 2 : clientX - rect.left;
    const t = (ed.scroll.scrollLeft + anchorX) / px();
    ed.zoom = z;
    ed.zoomIn.value = String(z);
    layout();
    ed.scroll.scrollLeft = Math.max(0, t * px() - anchorX);
    render();
  }
  function edgeOf(b, e) {
    const r = b.getBoundingClientRect();
    if (r.width > EDGE_PX * 3) {
      if (e.clientX - r.left < EDGE_PX) return "start";
      if (r.right - e.clientX < EDGE_PX) return "end";
    }
    return "move";
  }
  function hover(e) {
    if (ed.drag) return;
    const b = e.target.closest(".le-word");
    ed.track.style.cursor = !b ? "pointer" : edgeOf(b, e) === "move" ? "grab" : "ew-resize";
  }
  function pointerDown(e) {
    if (e.button !== 0 || ed.tap) return;
    const b = e.target.closest(".le-word");
    if (!b) {  // the empty timeline: go there
      const r = ed.track.getBoundingClientRect();
      ed.audio.currentTime = Math.max(0, Math.min(ed.dur, (e.clientX - r.left) / px()));
      render();
      return;
    }
    const k = Number(b.dataset.k);
    ed.sel = { word: k, line: null };
    ed.drag = { k, mode: edgeOf(b, e), x0: e.clientX, base: copyTimes(ed.T), moved: false };
    ed.track.setPointerCapture(e.pointerId);
    const move = (ev) => {
      const d = ed.drag;
      const dt = (ev.clientX - d.x0) / px();
      if (!d.moved && Math.abs(ev.clientX - d.x0) < 3) return;
      d.moved = true;
      const T = copyTimes(d.base);
      ({ move: moveWord, start: moveStart, end: moveEnd })[d.mode](T, d.k, dt, d.base);
      ed.T = T;
      ed.ver++;
      render();
    };
    const up = () => {
      ed.track.removeEventListener("pointermove", move);
      ed.track.removeEventListener("pointerup", up);
      ed.track.removeEventListener("pointercancel", up);
      const d = ed.drag;
      ed.drag = null;
      if (d.moved) {
        const after = ed.T;
        ed.T = d.base;
        change((T) => { for (let i = 0; i < T.length; i++) T[i] = after[i]; }, null, ed.words[d.k].line);
      } else render();
    };
    ed.track.addEventListener("pointermove", move);
    ed.track.addEventListener("pointerup", up);
    ed.track.addEventListener("pointercancel", up);
    render();
  }

  // ------------------------------------------------------------------ drawing
  function layout() {
    const w = Math.ceil(ed.dur * px()) + 40;
    ed.inner.style.width = `${w}px`;
    ed.track.style.width = `${w}px`;
    drawWave();
  }
  function drawWave() {
    if (!ed) return;
    const c = ed.canvas;
    const dpr = window.devicePixelRatio || 1;
    const w = ed.scroll.clientWidth;
    const h = c.clientHeight || 120;
    c.style.width = `${w}px`;
    c.width = Math.round(w * dpr);
    c.height = Math.round(h * dpr);
    const g = c.getContext("2d");
    g.scale(dpr, dpr);
    const css = getComputedStyle(document.documentElement);
    g.fillStyle = css.getPropertyValue("--wave").trim() || "#4a5063";
    const left = ed.scroll.scrollLeft;
    const P = ed.peaks;
    for (let x = 0; x < w; x++) {
      const t0 = (left + x) / px();
      const t1 = (left + x + 1) / px();
      let i0 = Math.floor(t0 * ed.pps);
      const i1 = Math.max(i0 + 1, Math.floor(t1 * ed.pps));
      let v = 0;
      for (; i0 < i1 && i0 < P.length; i0++) v = Math.max(v, P[i0] || 0);
      const bh = v * h * 0.9;
      if (bh > 0.5) g.fillRect(x, (h - bh) / 2, 1, bh);
    }
    // where each line starts
    g.fillStyle = css.getPropertyValue("--line").trim() || "#2b2f3a";
    for (const ln of ed.lines) {
      const x = ed.T[ln.first][0] * px() - left;
      if (x >= 0 && x < w) g.fillRect(Math.round(x), 0, 1, h);
    }
  }

  function render() {
    if (!ed) return;
    const t = ed.audio.currentTime || 0;
    const shown = t + (ed.audio.paused ? 0 : ed.early);  // playing: a word lights up "early"; paused: where you are
    const P = px();
    // the timeline: the words are only placed again when their times or the zoom changed (not on every frame)
    const selLine = ed.sel.line;
    const key = `${ed.ver}:${ed.zoom}`;
    const place = key !== ed.drawnKey;
    ed.drawnKey = key;
    ed.blocks.forEach((b, k) => {
      const [s, e] = ed.T[k];
      if (place) {
        b.style.left = `${s * P}px`;
        b.style.width = `${Math.max(2, (e - s) * P - 1)}px`;
      }
      b.classList.toggle("sel", ed.sel.word === k);
      b.classList.toggle("in-line", selLine != null && ed.words[k].line === selLine);
      b.classList.toggle("next", !!ed.tap && ed.tap.next === k);
      b.classList.toggle("now", !ed.audio.paused && s <= shown && shown < e);
    });
    ed.head.style.left = `${t * P}px`;
    drawWave();
    // the lines on the right
    const cur = lineAt(shown);
    [...ed.list.children].forEach((row, li) => {
      $(".le-t", row).textContent = fmtClock(ed.T[ed.lines[li].first][0]);
      row.classList.toggle("now", li === cur);
      row.classList.toggle("sel", li === selLine || (ed.sel.word != null && ed.words[ed.sel.word].line === li));
    });
    if (cur !== ed.lastLine && !ed.audio.paused) {
      ed.lastLine = cur;
      const row = ed.list.children[cur];
      if (row) row.scrollIntoView({ block: "nearest" });
    }
    // the karaoke preview: the line before, the line now (big), the line after
    const focus = ed.tap ? ed.words[Math.min(ed.tap.next, ed.words.length - 1)].line
      : ed.audio.paused && ed.sel.word != null ? ed.words[ed.sel.word].line
        : ed.audio.paused && selLine != null ? selLine : cur;
    const lineHtml = (li, cls) => {
      if (li < 0 || li >= ed.lines.length) return `<div class="${cls}">&nbsp;</div>`;
      const { first, last, section } = ed.lines[li];
      let html = "";
      for (let k = first; k <= last; k++) {
        const [s, e] = ed.T[k];
        const c = [s <= shown ? "sung" : "", s <= shown && shown < e ? "now" : "", ed.sel.word === k ? "sel" : "",
          ed.tap && ed.tap.next === k ? "next" : ""].filter(Boolean).join(" ");
        html += `<span data-k="${k}" class="${c}">${esc(ed.words[k].w)}</span> `;
      }
      const sec = cls === "cur" && section ? `<span class="le-sec">${esc(section)}</span>` : "";
      const lost = cls === "cur" && ed.lines[li].lost ? `<span class="le-lost-tag">not in the video</span>` : "";
      return `<div class="${cls}">${sec}${lost}${html}</div>`;
    };
    if (!ed.embedded) ed.stage.innerHTML = lineHtml(focus - 1, "prev") + lineHtml(focus, "cur") + lineHtml(focus + 1, "nextline");
    ed.time.textContent = `${fmtClock(t)} / ${fmtClock(ed.dur)}`;
    ed.undoBtn.disabled = !ed.undo.length;
    ed.redoBtn.disabled = !ed.redo.length;
  }

  function loop() {
    if (!ed) return;
    cancelAnimationFrame(ed.raf);
    const step = () => {
      if (!ed || ed.audio.paused) return;
      const t = ed.audio.currentTime;
      if (ed.stopAt != null && t >= ed.stopAt) { ed.audio.pause(); return; }
      const x = t * px();
      const view = ed.scroll.clientWidth;
      if (!ed.drag && (x < ed.scroll.scrollLeft || x > ed.scroll.scrollLeft + view * 0.85)) ed.scroll.scrollLeft = Math.max(0, x - view * 0.2);
      render();
      ed.raf = requestAnimationFrame(step);
    };
    ed.raf = requestAnimationFrame(step);
  }
})();
