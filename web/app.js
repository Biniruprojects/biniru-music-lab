"use strict";
// Biniru Music Lab page. Talks only to the local server (same origin). No outside requests, no tracking.

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const state = {
  library: [],
  queue: [],                // /api/queue: running, waiting, finished-but-not-closed
  fresh: new Set(),         // entry ids made in this visit
  playing: null,            // entry id
  remixSource: null,        // {source_id | entry_id, name, duration, peaks}
  status: null,
  compare: [],              // M5: up to 4 entry ids, in the order A B C D
  pendingMore: [],          // M5: {orig, jobs: Set, entries: []} of "More like this", compared when all are done
};

// ------------------------------------------------------------------ helpers
const fmtTime = (s) => {
  s = Math.max(0, Math.round(s || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};

// The server refuses any change that does not carry this header: other websites cannot add it (19 Dec, safety)
const OWN = { "X-Music-Lab": "1" };

async function api(path, opts = {}) {
  const init = { ...opts, headers: { ...OWN, ...(opts.headers || {}) } };
  if (opts.json !== undefined) {
    init.method = init.method || "POST";
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(opts.json);
  }
  const res = await fetch(path, init);
  let data = null;
  try { data = await res.json(); } catch (_) { /* empty body */ }
  if (!res.ok) {
    const d = data && data.detail;
    const msg = typeof d === "string" ? d : Array.isArray(d) ? d.map((x) => x.msg).join("; ") : `Error ${res.status}`;
    const err = new Error(msg);
    err.status = res.status;  // L2: 409 = "you changed this timing by hand, replace it?"
    throw err;
  }
  return data;
}

function drawWave(canvas, peaks, progress = 0) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth || 300;
  const h = canvas.clientHeight || 44;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, w, h);
  const css = getComputedStyle(document.documentElement);
  const off = css.getPropertyValue("--wave").trim();
  const on = css.getPropertyValue("--wave-on").trim();
  const n = Math.max(1, Math.floor(w / 3));
  const p = peaks && peaks.length ? peaks : [0];
  for (let i = 0; i < n; i++) {
    const a = Math.floor((i / n) * p.length);
    const b = Math.max(a + 1, Math.floor(((i + 1) / n) * p.length));
    let v = 0;
    for (let k = a; k < b && k < p.length; k++) v = Math.max(v, p[k]);
    const bh = Math.max(2, v * (h - 4));
    ctx.fillStyle = i / n < progress ? on : off;
    ctx.fillRect(i * 3, (h - bh) / 2, 2, bh);
  }
}

// ------------------------------------------------------------------ tabs (= modes)
let activeMode = "create";
function showTab(name) {
  activeMode = name;
  $$(".tab").forEach((t) => { t.classList.toggle("active", t.dataset.tab === name); t.setAttribute("aria-selected", String(t.dataset.tab === name)); });
  syncMode();
  document.dispatchEvent(new CustomEvent("ace:tab", { detail: name }));  // an open Prompts panel follows the tab
  checkFit();  // M8a: the memory warning is per model AND mode
}
$$(".tab").forEach((t) => t.addEventListener("click", () => showTab(t.dataset.tab)));

// ------------------------------------------------------------------ style budget (how much the model reads)
function wireBudget(form) {
  const ta = form.elements.style;
  const out = $("[data-budget]", form);
  let timer = null;
  const run = async () => {
    if (!ta.value.trim()) { out.textContent = ""; out.className = "budget"; return; }
    const trigger = soundTrigger();  // the model reads the sound's trigger word too, in front (6b)
    const style = trigger ? `${trigger}, ${ta.value}` : ta.value;
    if (out.hidden) return;  // the chosen model does not read ACE-Step's 256 tokens (YuE2)
    try {
      const r = await api("/api/budget", { json: { style, bpm: num(form.elements.bpm), keyscale: val(form.elements.keyscale),
        duration: form.elements.duration && !form.elements.duration.disabled ? Number(form.elements.duration.value) : null } });
      if (!r.ready) { out.textContent = "Counting starts when the models are loaded."; out.className = "budget"; return; }
      if (r.fits) {
        out.textContent = `Fits: the model reads all of it (${r.tokens} of ${r.budget} tokens).`;
        out.className = "budget fits";
      } else {
        const tail = style.slice(r.cut_char).trim();
        const words = tail.split(/\s+/).slice(0, 6).join(" ");
        out.textContent = `Too long: the model stops reading at “…${words}”. ${r.tokens - r.budget} tokens over; BPM, key and length are lost too.`;
        out.className = "budget over";
      }
    } catch (e) { out.textContent = ""; }
  };
  ta.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(run, 350); });
  return run;
}
const val = (el) => (el ? el.value.trim() : "");
const batchOf = (f) => Math.min(20, Math.max(1, Math.round(Number(f.batch && f.batch.value) || 1)));
// "= 4 songs" next to Batch: 16 Dec, batch 2 on Remix gave 4 songs (2 versions per job) and that surprised the user.
function updateBatchTotal(form) {
  const out = form.querySelector(".batch-total");
  if (!out) return;
  const n = batchOf(form.elements) * (Number(form.elements.versions && form.elements.versions.value) || 1);
  out.textContent = `= ${n} song${n > 1 ? "s" : ""}`;
  // UX-review 18 Dec: the button said "Create" and made 2 songs; now it says how many
  const big = form.querySelector("button.big[data-label]");
  if (big) big.textContent = `${big.dataset.label} · ${n} song${n > 1 ? "s" : ""}`;
}
// ------------------------------------------------------------------ our own small window
// 18 Dec: "alles wat ingetypt moet worden gebeurt in de app zelf, geen kaders die openkomen" and "een foutmelding
// mag nog altijd wel een popup venster blijven maar in onze stijl". It replaces the browser's prompt(), confirm() and
// showError() ("127.0.0.1:7870 says…"). One at a time: a second one waits until the first is closed.
const askDialog = $("#ask-dialog");
let askChain = Promise.resolve();
// A field with multiline: true is a text box (L1: lyrics to paste). extra: one more button, { label, run(fields, say) },
// that can fill the fields (fields = name -> the input) and say something in the window (L1: Find on LRCLIB).
function openAsk({ title = "", text = "", fields = [], ok = "OK", cancel = "Cancel", danger = false, copy = null, error = false,
  extra = null, link = null }) {
  const run = () => new Promise((resolve) => {
    $("#ask-title").textContent = title;
    $("#ask-title").hidden = !title;
    const say = (msg) => { $("#ask-text").textContent = msg || ""; $("#ask-text").hidden = !msg; };
    say(text);
    askDialog.classList.toggle("error", error);
    const box = $("#ask-fields");
    box.innerHTML = "";
    const inputs = fields.map((f) => {
      const lab = document.createElement("label");
      lab.className = "field";
      lab.innerHTML = f.multiline ? `<span class="label"></span><textarea rows="${f.rows || 10}" spellcheck="false"></textarea>`
        : `<span class="label"></span><input type="text" autocomplete="off" spellcheck="false">`;
      $(".label", lab).textContent = f.label || "";
      $(".label", lab).hidden = !f.label;
      const inp = $(f.multiline ? "textarea" : "input", lab);
      inp.value = f.value || "";
      if (f.placeholder) inp.placeholder = f.placeholder;
      box.appendChild(lab);
      return { f, inp };
    });
    if (link) {  // 1.2.1: { href, label }, opens in a new tab (Flash: ACE Music's newest licence)
      const p = document.createElement("p");
      p.className = "ask-link";
      const a = document.createElement("a");
      a.href = link.href;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = link.label;
      p.appendChild(a);
      box.appendChild(p);
    }
    let area = null;
    if (copy != null) {
      area = document.createElement("textarea");
      area.readOnly = true;
      area.rows = 8;
      area.value = copy;
      box.appendChild(area);
    }
    const okBtn = $("#ask-ok");
    const noBtn = $("#ask-cancel");
    okBtn.textContent = ok;
    okBtn.classList.toggle("danger", danger);
    noBtn.textContent = cancel || "";
    noBtn.hidden = cancel === null;
    const needed = inputs.filter((x) => x.f.required);
    const check = () => { okBtn.disabled = needed.some((x) => !x.inp.value.trim()); };
    inputs.forEach((x) => x.inp.addEventListener("input", check));
    check();
    const old = $("#ask-extra");
    if (old) old.remove();
    // extra.primary: the extra button is the main action (review 22 Dec: in "Make a look with AI" Copy is, not Close)
    okBtn.classList.toggle("ask-ok", !(extra && extra.primary));
    if (extra) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = extra.primary ? "chip ask-ok" : "chip";
      b.id = "ask-extra";
      b.textContent = extra.label;
      noBtn.before(b);
      b.onclick = async () => {
        b.disabled = true;
        try { await extra.run(Object.fromEntries(inputs.map((x) => [x.f.name, x.inp])), say); }
        finally { b.disabled = false; check(); }
      };
    }
    const answer = () => (fields.length ? Object.fromEntries(inputs.map((x) => [x.f.name, x.inp.value.trim()])) : true);
    const nothing = fields.length ? null : cancel === null;  // closing a message = read; closing a question = no
    let done = false;
    const finish = (value) => {
      if (done) return;
      done = true;
      askDialog.close();
      resolve(value);
    };
    $("#ask-form").onsubmit = (e) => { e.preventDefault(); if (!okBtn.disabled) finish(answer()); };
    noBtn.onclick = () => finish(nothing);
    askDialog.oncancel = (e) => { e.preventDefault(); finish(nothing); };  // Esc
    askDialog.showModal();
    const first = inputs.length ? inputs[0].inp : (extra && extra.primary && $("#ask-extra")) || area || okBtn;
    first.focus();
    if (first.select) first.select();
    if (area) area.scrollTop = 0;  // selected, but shown from its start (it opened scrolled to the end)
  });
  const p = askChain.then(run);
  askChain = p.catch(() => {});
  return p;
}
// A name: the text, or null when cancelled. Empty is refused unless allowEmpty.
async function askText(title, value = "", { label = "", ok = "OK", allowEmpty = false, placeholder = "" } = {}) {
  const r = await openAsk({ title, fields: [{ name: "v", label, value, placeholder, required: !allowEmpty }], ok });
  return r ? r.v : null;
}
// A yes/no question: true or false
// cancelLabel: when "Cancel" could be read as "cancel the thing" (review 22 Dec: "Stop the render?" [Cancel])
const askConfirm = (title, text = "", { ok = "OK", danger = false, cancelLabel = "Cancel" } = {}) =>
  openAsk({ title, text, ok, danger, cancel: cancelLabel });
const showError = (msg) => openAsk({ title: "Something went wrong", text: String(msg || "An unknown error."), cancel: null,
  error: true });
const showNote = (msg, title = "") => openAsk({ title, text: String(msg), cancel: null });
// When the clipboard refuses: the text to copy by hand (it was window.prompt("Copy this:"))
const showCopy = (text) => openAsk({ title: "Copy this",
  text: "Copying to the clipboard did not work. Select the text below and press Ctrl+C.", copy: text, ok: "Close",
  cancel: null });

// UX-review 18 Dec: an error sits right above the button now, and the cursor goes to what is missing
function formError(form, msg, field) {
  $("[data-error]", form).textContent = msg;
  if (field && typeof field.focus === "function") field.focus();
}
function updateBatchTotals() { document.querySelectorAll("form").forEach(updateBatchTotal); }
document.addEventListener("input", (e) => { if (e.target.form && /^(batch|versions)$/.test(e.target.name)) updateBatchTotal(e.target.form); });
document.addEventListener("change", (e) => { if (e.target.form && /^(batch|versions)$/.test(e.target.name)) updateBatchTotal(e.target.form); });
// A song dropped in Remix or Cover is also kept in the library (16 Dec): use that library song as the source, so it
// is still there after a restart and shows up under Imported.
function keptSource(data) {
  if (data.entry_id) {
    if (!data.existing) state.fresh.add(data.entry_id);
    loadLibrary();
    return { entry_id: data.entry_id, name: data.title || data.name, duration: data.duration, peaks: data.peaks };
  }
  return { source_id: data.source_id, name: data.name, duration: data.duration, peaks: data.peaks };
}
const num = (el) => { if (!el || el.value === "") return null; const n = Number(el.value); return Number.isFinite(n) ? n : null; };
// From / To (17 Dec: "moet ik gaan rekenen hoeveel seconden 6m34 is"): "6:00", "1:02:03" or seconds.
// "" = null (the start / the end); something unreadable = NaN, which the form reports.
function parseClock(text) {
  const s = String(text ?? "").trim().replace(",", ".");
  if (!s) return null;
  if (!/^\d+(\.\d+)?$|^\d+(:\d{1,2}(\.\d+)?){1,2}$/.test(s)) return NaN;
  return s.split(":").reduce((acc, part) => acc * 60 + Number(part), 0);
}
const timeOf = (el) => parseClock(el && el.value);

// ------------------------------------------------------------------ model choice: first the model, then the mode
// Every model says per mode whether it can do it, why not, which model can, and which form fields it uses
// (/api/status "models", from app/backends). The page only shows that; it knows nothing about ACE-Step or YuE2.
const modelSelect = $("#model-select");
const decoderSelect = $("#decoder-select");
const store = {
  get(k) { try { return localStorage.getItem(k); } catch (_) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (_) { /* private window: just don't remember */ } },
};
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

// A small menu under a button (Download, New from this, Compare). Closes on a choice, a click elsewhere, Esc, scrolling.
let menuOpen = null;
function closeMenu() { if (menuOpen) { menuOpen.remove(); menuOpen = null; } }
function openMenu(btn, items) {
  const again = menuOpen && menuOpen.owner === btn;
  closeMenu();
  if (again) return;  // a second click on the same button closes it
  const menu = document.createElement("div");
  menu.className = "menu";
  menu.owner = btn;
  for (const it of items) {
    if (it.sep) {  // a line between groups, never first or last
      if (menu.lastChild && menu.lastChild.tagName !== "HR" && it !== items[items.length - 1]) menu.appendChild(document.createElement("hr"));
      continue;
    }
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = it.label;
    if (it.danger) b.className = "danger";
    b.disabled = !!it.disabled;
    b.addEventListener("click", () => { closeMenu(); it.run(); });
    menu.appendChild(b);
  }
  document.body.appendChild(menu);
  menuOpen = menu;
  placeMenu();
  menu.querySelector("button:not(:disabled)")?.focus({ preventScroll: true });
}
// Under its button (above when there is no room). Scrolling moves it along; out of sight = closed. Closing on every
// scroll was too eager: a scroll that was still under way when the menu opened closed it at once (found in the test).
function placeMenu() {
  if (!menuOpen) return;
  const r = menuOpen.owner.getBoundingClientRect();
  if (!menuOpen.owner.isConnected || r.bottom < 0 || r.top > window.innerHeight) { closeMenu(); return; }
  const below = r.bottom + 4 + menuOpen.offsetHeight < window.innerHeight;
  menuOpen.style.top = `${below ? r.bottom + 4 : r.top - 4 - menuOpen.offsetHeight}px`;
  menuOpen.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - menuOpen.offsetWidth - 8))}px`;
}
document.addEventListener("pointerdown", (e) => { if (menuOpen && !menuOpen.contains(e.target) && e.target !== menuOpen.owner) closeMenu(); }, true);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeMenu(); });
document.addEventListener("scroll", placeMenu, true);
window.addEventListener("resize", closeMenu);
const models = () => (state.status && state.status.models) || [];
const cardOfModel = (key) => models().find((m) => m.key === key);
function fillModels(keep = false) {
  const current = modelSelect.value;
  const groups = [...new Set(models().map((m) => m.group))];
  modelSelect.innerHTML = groups.map((g) => `<optgroup label="${esc(g)}">` +
    models().filter((m) => m.group === g).map((m) => `<option value="${esc(m.key)}">${esc(m.label)}</option>`).join("") +
    `</optgroup>`).join("") || `<option value="" disabled selected>No model yet</option>`;
  const saved = store.get("ace.model");
  const loaded = state.status.model;
  modelSelect.value = keep && cardOfModel(current) ? current : cardOfModel(saved) ? saved : cardOfModel(loaded) ? loaded
    : (models()[0] || {}).key || "";
  // ScragVAE only when it is installed (M3: it can be downloaded from Models & settings)
  const decs = state.status.decoders || ["official"];
  [...decoderSelect.options].forEach((o) => { o.hidden = !decs.includes(o.value); });
  if (!decs.includes(decoderSelect.value)) decoderSelect.value = "official";
  const savedDec = store.get("ace.decoder");
  if (savedDec && [...decoderSelect.options].some((o) => o.value === savedDec)) decoderSelect.value = savedDec;
  lastBackend = null;
  syncModel();
}
function currentModel() {
  return cardOfModel(modelSelect.value) || { key: "", backend: "", label: "", hint: "", license: "", lokr: false, modes: {} };
}
let lastBackend = null;
function syncModel() {
  const card = currentModel();
  const ace = card.backend === "ace";
  $("#model-hint").textContent = (card.hint || "") +
    (ace && state.status && state.status.model && state.status.model !== card.key
      ? " Switching loads the model first (about a minute)." : "");
  $("#model-licence").textContent = card.license ? `License: ${card.license}` : "";
  $("#model-credit").hidden = card.backend !== "flash";  // v1.2: ACE Music's credit where Flash makes music
  // ScragVAE is a decoder for ACE-Step only. UX-review 18 Dec: without ScragVAE installed the list had one choice
  // ("Standard") and still took the best spot of the column: then it is not shown.
  $("#decoder-field").hidden = !ace || ((state.status && state.status.decoders) || ["official"]).length < 2;
  // Own sounds: those made for this model's family (2B or XL) fit (M3, app/loras.py "fits"); 6b: see syncSounds
  syncSounds(card);
  if (card.backend !== lastBackend) {  // each kind of model has its own sensible number of versions
    createForm.elements.versions.value = String(card.default_versions || 2);
    updateBatchTotal(createForm);
    lastBackend = card.backend;
    fillPresets();  // and its own built-in styles in Create's preset list
  }
  syncMode();
}
// The active tab: the form when the model can do it, otherwise why not plus a button to a model that can.
// Final review A5 (19 Dec): on a fresh install the Model list was empty, yet "Create · 2 songs" was active and answered
// "unknown or missing model standard". Without any model every tab says so, with one button to the starter pack.
const NO_MODEL = { ok: false, why: "No music model is installed yet. Download the starter pack first (10.1 GB, once): it has everything Create and Remix need.", use: null };
function syncMode() {
  const none = !models().length && !!state.status;
  const card = none ? { modes: { create: NO_MODEL, remix: NO_MODEL, cover: NO_MODEL } } : currentModel();
  $$(".tab").forEach((t) => {
    const m = (card.modes || {})[t.dataset.tab];
    const ok = !m || m.ok;
    t.classList.toggle("off", !ok);
    t.title = ok ? "" : m.why;
    if (ok) delete t.dataset.need;
    else t.dataset.need = m === NO_MODEL ? "no model yet" : m.use === "yue2" ? "needs YuE2" : m.use ? "needs ACE-Step" : "not here";
  });
  const mode = (card.modes || {})[activeMode];
  const ok = !mode || mode.ok;
  $$(".tabpane").forEach((p) => p.classList.toggle("active", ok && p.dataset.pane === activeMode));
  const box = $("#mode-off");
  box.hidden = ok;
  if (!ok) {
    const other = cardOfModel(mode.use);
    // Final review B7 (19 Dec): without YuE2 Cover said "That needs YuE2" and nothing more: a dead end
    const noYue = !other && mode.use === "yue2";
    // U2 (1.2.1): with only Flash, Remix said "use ACE-Step for that" without a button (the same dead end as B7)
    const noAce = !other && !none && !!mode.use && mode.use !== "yue2";
    $("#mode-off-why").textContent = mode.why + (noYue ? " YuE2 is not installed yet: install it under Models & settings › Models." :
      noAce ? " ACE-Step is not installed yet: it comes with the starter pack (10.1 GB)." : "");
    const btn = $("#mode-off-use");
    btn.hidden = !other && !none && !noYue && !noAce;
    btn.dataset.model = other ? other.key : "";
    btn.dataset.need = noYue ? "yue2" : "ace";
    if (other) btn.textContent = `Use ${other.group === other.label ? other.label : `${other.group} ${other.label}`}`;
    else if (none || noAce) btn.textContent = "Download the starter pack";
    else if (noYue) btn.textContent = "How to add YuE2";
  }
  applyFields(createForm, (card.modes && card.modes.create && card.modes.create.fields) || []);
  // U7 (1.2.1): the Length slider goes as far as the chosen model can, like Remix and Cover follow the model: Flash
  // 10:00, ACE-Step 8:00. A longer length moves back to the end of the slider (the browser does that itself).
  const dur = createForm.elements.duration;
  const longest = String(((card.modes || {}).create || {}).max_seconds || 480);
  if (dur.max !== longest) { dur.max = longest; dur.dispatchEvent(new Event("input")); }
}
function applyFields(form, fields) {
  const want = new Set(fields);
  $$("[data-field]", form).forEach((el) => { el.hidden = !want.has(el.dataset.field); });
  // A hidden Instrumental switch must not keep the lyrics box locked (YuE2 always sings).
  form.elements.lyrics.disabled = want.has("instrumental") && form.elements.instrumental.checked;
}
function chooseModel(key) {
  if (!cardOfModel(key)) return;
  modelSelect.value = key;
  store.set("ace.model", key);
  syncModel();
}
$("#mode-off-use").addEventListener("click", (e) => {
  const key = e.currentTarget.dataset.model;
  if (key) chooseModel(key);
  else if (e.currentTarget.dataset.need !== "yue2") openModels(`${models().length ? "Remix needs ACE-Step: download the starter pack below (10.1 GB)." : "Download the starter pack below to start making music."} You can close this panel: the download goes on, and the top right shows how far it is.`, "models");
  else openModels("Cover and YuE2 songs need YuE2 and SheetSage2: click Install at YuE2 below (15 GB). Installed it yourself somewhere else? Fill in its folder under Settings › Paths, then Restart.", "models");
});
modelSelect.addEventListener("change", () => { store.set("ace.model", modelSelect.value); syncModel(); createBudget(); checkFit(); });
decoderSelect.addEventListener("change", () => store.set("ace.decoder", decoderSelect.value));
const modelChoice = () => ({ profile: modelSelect.value || "standard", decoder: decoderSelect.value || "official" });

// ------------------------------------------------------------------ Sound (LoRA/LoKr): one choice, at the top
// 16 Dec: it sat at the bottom of More options, twice (Create and Remix); it belongs next to the model.
const soundBox = $("#sound-box");
function fillLokr() {
  const choices = (state.status && state.status.lokr) || [];
  const keep = soundSelect() ? soundSelect().value : "";
  if (!choices.length) { soundBox.innerHTML = ""; return; }
  // The model a sound was trained on (6b, from its own adapter_config.json): shown in its name when the name does
  // not say it already, and chosen by itself when the sound is picked.
  const name = (c) => {
    const m = c.model ? shortModel(c.model) : "";
    return m && !c.label.toLowerCase().includes(m.toLowerCase()) ? `${c.label} (${m})` : c.label;
  };
  soundBox.innerHTML = `
    <div class="grid2">
      <label class="field"><span class="label">Sound</span>
        <select name="lokr" title="A sound (LoRA/LoKr) trained for a genre or style. None = the model's own sound"><option value="">None</option>${choices.map((c) => `<option value="${esc(c.key)}" data-fits="${esc((c.fits || ["2b"]).join(","))}" data-model="${esc(c.model || "")}" data-trigger="${esc(c.trigger || "")}">${esc(name(c))}</option>`).join("")}</select></label>
      <label class="field"><span class="label">Strength</span>
        <div class="range-row"><input type="range" name="lokr_scale" min="0" max="1" step="0.05" value="1"><output>100%</output></div></label>
    </div>
    <span class="hint lokr-note"></span>`;
  const r = $("input[name=lokr_scale]", soundBox);
  r.addEventListener("input", () => { r.nextElementSibling.textContent = `${Math.round(r.value * 100)}%`; });
  $("select[name=lokr]", soundBox).addEventListener("change", (e) => pickSound(e.target));
  if (keep && [...soundSelect().options].some((o) => o.value === keep)) soundSelect().value = keep;
}
const soundSelect = () => $("select[name=lokr]", soundBox);
const soundScale = () => $("input[name=lokr_scale]", soundBox);
// What a make-route gets: the chosen sound when the model can use one, otherwise none.
function soundChoice() {
  const s = soundSelect();
  return s && !s.disabled && s.value ? { lokr: s.value, lokr_scale: Number(soundScale().value) } : { lokr: null, lokr_scale: 1 };
}
const soundTrigger = () => { const s = soundSelect(); const o = s && !s.disabled && s.selectedOptions[0]; return (o && o.dataset.trigger) || ""; };
// The trigger word of the chosen sound: always in front of the style, put there by the server, so it can not be deleted
// or forgotten (16 Dec). The form shows it as a fixed part above the style box and keeps it out of the text.
const escRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
function withoutTrigger(style, trigger) {
  if (!trigger) return style;
  const t = escRe(trigger);
  const out = style.replace(new RegExp(`(?:^|,)\\s*${t}\\s*(?=,|$)`, "gi"), "").replace(new RegExp(`^\\s*${t}\\s+`, "i"), "");
  return out === style ? style : out.replace(/^\s*,\s*/, "").trim();
}
function syncTrigger() {
  const t = soundTrigger();
  [createForm, remixForm].forEach((form) => {
    const lock = $(".trigger-lock", form);
    lock.hidden = !t;
    if (t) {
      lock.innerHTML = `🔒 <code></code> <span>is put in front of the style by itself: this sound needs it to switch on.</span>`;
      $("code", lock).textContent = t;
      const ta = form.elements.style;
      const clean = withoutTrigger(ta.value, t);
      if (clean !== ta.value) ta.value = clean;
    }
  });
}
const shortModel = (key) => modelLabel(key).replace(/\s*\(.*\)\s*$/, "");  // "XL best (slower)" -> "XL best"
// A sound was picked: go to the model it was trained on (16 Dec: techno, trained on XL, sounded bad on XL best
// and good on XL).
function pickSound(sel) {
  const o = sel.selectedOptions[0];
  const want = o && o.dataset.model;
  const note = $(".lokr-note", soundBox);
  if (want && want !== modelSelect.value && cardOfModel(want)) {
    chooseModel(want);
    note.textContent = `“${o.textContent}” was trained on ${shortModel(want)}: the model is set to ${shortModel(want)}.`;
  } else syncSounds(currentModel());
  syncStrength();
  syncTrigger();
  createBudget();
  remixBudget();
}
// After a model change: a sound that does not fit goes off; one that fits but was trained on another model stays, with
// a warning. Sounds whose own model is installed stay choosable on any model (picking one switches the model).
function syncSounds(card) {
  const s = soundSelect();
  soundBox.hidden = !s || !card.lokr;  // YuE2 takes no sound: then the row is not there at all
  if (!s) { syncTrigger(); return; }
  [...s.options].forEach((o) => {
    if (!o.value) return;
    const fits = (o.dataset.fits || "").split(",").includes(card.family);
    o.disabled = !fits && !(o.dataset.model && cardOfModel(o.dataset.model));
  });
  const o = s.selectedOptions[0];
  const note = $(".lokr-note", soundBox);
  note.textContent = "";
  if (o && o.value && !(o.dataset.fits || "").split(",").includes(card.family)) {
    note.textContent = `“${o.textContent}” does not fit ${shortModel(card.key)}: the sound is off.`;
    s.value = "";
  } else if (o && o.value && o.dataset.model && o.dataset.model !== card.key) {
    note.textContent = `“${o.textContent}” was trained on ${shortModel(o.dataset.model)}; on ${shortModel(card.key)} it may sound worse.`;
  }
  s.disabled = !card.lokr;
  syncStrength();
  syncTrigger();
}
// UX-review 18 Dec: Strength stood at 100 % and could be moved while no sound was chosen
function syncStrength() {
  const s = soundSelect();
  const r = soundScale();
  if (!s || !r) return;
  r.disabled = !s.value;
  r.closest(".field").classList.toggle("off", !s.value);
}

// ------------------------------------------------------------------ Create form
const createForm = $("#create-form");
const createBudget = wireBudget(createForm);
{
  const auto = createForm.elements.auto_length;
  const dur = createForm.elements.duration;
  const out = $("output[data-for=duration]", createForm);
  // UX-review 18 Dec: with Auto on, the slider looked usable and "Auto" stood there twice; now it shows when Auto is off
  const sync = () => {
    dur.disabled = auto.checked;
    out.textContent = auto.checked ? "Auto" : fmtTime(dur.value);
    dur.closest(".range-row").hidden = auto.checked;
  };
  auto.addEventListener("change", sync);
  dur.addEventListener("input", sync);
  sync();
  createForm.elements.instrumental.addEventListener("change", () => {
    createForm.elements.lyrics.disabled = createForm.elements.instrumental.checked;
  });
}
// "Rewrite my style" is a step of the songwriter: with the songwriter off the box did nothing (review 5 Dec).
// Greyed out and off while the songwriter is off; the choice comes back when the songwriter is switched on again.
const rewriteBox = createForm.elements.rewrite_style;
let rewriteWanted = rewriteBox.checked;
function syncRewrite() {
  const on = createForm.elements.use_lm.checked;
  rewriteBox.disabled = !on;
  rewriteBox.checked = on && rewriteWanted;
}
rewriteBox.addEventListener("change", () => { rewriteWanted = rewriteBox.checked; });
createForm.elements.use_lm.addEventListener("change", syncRewrite);
syncRewrite();

createForm.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = createForm.elements;
  const err = $("[data-error]", createForm);
  err.textContent = "";
  // Only what the chosen model uses: a field that is hidden for it is not sent (an old tick on Instrumental, say).
  const uses = new Set(((currentModel().modes || {}).create || {}).fields || []);
  const instrumental = uses.has("instrumental") && f.instrumental.checked;
  const body = {
    style: f.style.value, lyrics: instrumental ? "" : f.lyrics.value, instrumental, title: val(f.title),
    duration: uses.has("length") && !f.auto_length.checked ? Number(f.duration.value) : null,
    bpm: uses.has("bpm") ? num(f.bpm) : null, keyscale: uses.has("key") ? val(f.keyscale) : "",
    seed: num(f.seed), versions: Number(f.versions.value) || 2, batch: uses.has("batch") ? batchOf(f) : 1,
    use_lm: f.use_lm.checked, rewrite_style: f.rewrite_style.checked,
    ...(uses.has("lokr") ? soundChoice() : { lokr: null, lokr_scale: 1 }),
    ...modelChoice(),
  };
  if (uses.has("lyrics_needed") && !body.lyrics.trim()) {
    formError(createForm, "YuE2 needs lyrics to sing. For music without singing, choose an ACE-Step model.", f.lyrics);
    return;
  }
  if (!body.style.trim() && !(body.lyrics.trim() && !body.instrumental)) { formError(createForm, "Write a style first.", f.style); return; }
  try {
    const job = await api("/api/create", { json: body });
    trackJob(job);
  } catch (e) { err.textContent = e.message; }
});

// ------------------------------------------------------------------ choosing a part of a song (Remix and Cover)
// 17 Dec: "zou het niet handiger zijn dat je een deel van de track kan selecteren, bvb alles tussen 2 lijnen,
// die dan laat zien hoeveel tijd van de track gekozen is". Two lines on the song's wave; From / To follow them (and
// the other way round); under the wave how long the part is, and for Cover whether it fits YuE2. "Listen to the
// selection" plays just that part. Clicking the wave no longer opens the file chooser ("choose another song" does).
const preview = new Audio();  // one for both forms; the main player and this one never play at the same time
preview.preload = "auto";     // "none" never loaded at all, so it waited forever (browser test 17 Dec)
let previewOf = null;         // the range that is playing
function stopPreview() {
  if (!previewOf) return;
  const r = previewOf;
  previewOf = null;
  preview.pause();
  r.listen.textContent = "▶ Listen to the selection";
  r.draw();
}
preview.addEventListener("timeupdate", () => {
  if (!previewOf) return;
  const end = previewOf.part().end;
  if (preview.currentTime >= end - 0.05) stopPreview();
  else previewOf.draw();
});
preview.addEventListener("ended", stopPreview);

function wireRange(zone, form, opts) {
  const canvas = $(".src-wave", zone);
  const sel = $(".src-sel", zone);
  const f = form.elements;
  const r = { listen: $(".src-listen", zone), drag: null };
  const src = () => opts.getSrc();
  const dur = () => (src() && src().duration) || 0;
  const maxLen = () => (opts.maxLen ? opts.maxLen() : 0);
  // the part as the fields say it ("" = start / end of the song), always inside the song
  r.part = () => {
    const d = dur();
    let start = parseClock(f.start.value);
    let end = parseClock(f.end.value);
    start = Number.isFinite(start) ? Math.min(Math.max(0, start), d) : 0;
    end = Number.isFinite(end) && end > 0 ? Math.min(end, d) : d;
    return { start, end: Math.max(end, start) };
  };
  const setFields = (start, end) => {
    const d = dur();
    f.start.value = start > 0.5 ? fmtTime(start) : "";
    f.end.value = end < d - 0.5 ? fmtTime(end) : "";
  };
  r.draw = () => {
    const s = src();
    if (!s) return;
    drawWave(canvas, s.peaks || [], 0);
    const d = dur();
    if (!d) return;
    const ctx = canvas.getContext("2d");  // drawWave left it scaled to CSS pixels
    const w = canvas.clientWidth || 300, h = canvas.clientHeight || 56;
    const css = getComputedStyle(document.documentElement);
    const { start, end } = r.part();
    const x = (t) => (t / d) * w;
    ctx.globalAlpha = 0.72;
    ctx.fillStyle = css.getPropertyValue("--panel").trim();
    ctx.fillRect(0, 0, x(start), h);
    ctx.fillRect(x(end), 0, w - x(end), h);
    ctx.globalAlpha = 1;
    ctx.fillStyle = css.getPropertyValue("--accent").trim();
    for (const t of [start, end]) {
      const px = Math.min(Math.max(x(t), 1), w - 1);
      ctx.fillRect(px - 1, 0, 2, h);
      ctx.fillRect(px - 4, 0, 8, 5);
      ctx.fillRect(px - 4, h - 5, 8, 5);
    }
    if (previewOf === r) {
      ctx.fillStyle = css.getPropertyValue("--text").trim();
      ctx.fillRect(x(preview.currentTime) - 0.5, 0, 1, h);
    }
    // under the wave: the part and its length; for Cover whether YuE2 takes it
    const len = end - start;
    const max = maxLen();
    let text = `${fmtTime(start)} → ${fmtTime(end)} · ${fmtTime(len)} chosen`;
    let cls = "";
    if (max && len > max + 0.5) { text += ` · ${fmtTime(len - max)} too long for YuE2 (max ${fmtTime(max)})`; cls = "bad"; }
    else if (max) { text += ` · fits YuE2 (max ${fmtTime(max)})`; cls = "ok"; }
    if (opts.minLen && len < opts.minLen) { text += ` · at least ${opts.minLen} seconds`; cls = "bad"; }
    sel.textContent = text;
    sel.className = `src-sel ${cls}`;
  };
  // fields -> lines (also after a recipe or "Cover this" filled them)
  r.fromFields = () => r.draw();
  // a new song in the box: draw it; a song longer than YuE2 takes starts as its first part that fits
  r.show = () => {
    stopPreview();
    requestAnimationFrame(() => {
      const max = maxLen();
      if (max && dur() > max && !f.start.value && !f.end.value) f.end.value = fmtTime(max);
      r.draw();
    });
  };
  // dragging: the line nearest to the pointer follows it, in whole seconds
  const timeAt = (e) => {
    const rect = canvas.getBoundingClientRect();
    return Math.round(Math.min(Math.max(0, (e.clientX - rect.left) / rect.width), 1) * dur());
  };
  canvas.style.touchAction = "none";
  canvas.addEventListener("pointerdown", (e) => {
    if (!src() || !dur()) return;
    e.preventDefault();
    e.stopPropagation();
    const t = timeAt(e);
    const { start, end } = r.part();
    r.drag = Math.abs(t - start) <= Math.abs(t - end) ? "start" : "end";
    canvas.setPointerCapture(e.pointerId);
    move(e);
  });
  const move = (e) => {
    const t = timeAt(e);
    const { start, end } = r.part();
    if (r.drag === "start") setFields(Math.min(t, end - 1), end);
    else setFields(start, Math.max(t, start + 1));
    r.draw();
  };
  canvas.addEventListener("pointermove", (e) => { if (r.drag) move(e); });
  const finish = () => {
    if (!r.drag) return;
    r.drag = null;
    f.start.dispatchEvent(new Event("change", { bubbles: true }));  // Cover: another part = read again
  };
  canvas.addEventListener("pointerup", finish);
  canvas.addEventListener("pointercancel", finish);
  canvas.addEventListener("click", (e) => e.stopPropagation());  // never the file chooser
  for (const el of [f.start, f.end]) el.addEventListener("input", r.fromFields);
  r.listen.addEventListener("click", (e) => {
    e.stopPropagation();
    if (previewOf === r) { stopPreview(); return; }
    const s = src();
    if (!s) return;
    const url = s.entry_id ? `/api/library/${s.entry_id}/audio` : s.source_id ? `/api/source/${s.source_id}/audio` : "";
    if (!url) return;
    stopPreview();
    player.pause();
    if (!preview.src.endsWith(url)) { preview.src = url; preview.load(); }
    const { start } = r.part();
    previewOf = r;
    r.listen.textContent = "■ Stop";
    // J9 (final review): Stop pressed before the audio had loaded used to start it all the same
    const go = () => { if (previewOf !== r) return; preview.currentTime = start; preview.play().catch(() => stopPreview()); };
    if (preview.readyState >= 1) go(); else preview.addEventListener("loadedmetadata", go, { once: true });
  });
  window.addEventListener("resize", () => { if (src()) r.draw(); });
  return r;
}

// ------------------------------------------------------------------ Remix form
const remixForm = $("#remix-form");
const remixBudget = wireBudget(remixForm);
const dz = $("#dropzone");
const fileInput = $("#file-input");
const remixRange = wireRange(dz, remixForm, { getSrc: () => state.remixSource, minLen: 5 });
{
  const keep = remixForm.elements.keep;
  const out = $("output[data-for=keep]", remixForm);
  keep.addEventListener("input", () => { out.textContent = `${Math.round(keep.value * 100)}%`; });
  remixForm.elements.method.addEventListener("change", syncMorph);
  remixForm.elements.instrumental.addEventListener("change", () => {
    remixForm.elements.lyrics.disabled = remixForm.elements.instrumental.checked;
  });
}
function syncMorph() {
  $(".morph-only", remixForm).hidden = remixForm.elements.method.value !== "morph";
}
function fillMethods() {
  const sel = remixForm.elements.method;
  // "same tune" promised what was measured not to happen (16 Dec: morph did not keep the sung melody); review 18 Dec
  const names = { morph: "Morph (the song gets a new sound)", cover_noise: "Stay close to the original", cover: "Loose cover" };
  const methods = (state.status && state.status.remix_methods) || ["morph"];
  sel.innerHTML = methods.map((m) => `<option value="${m}">${names[m] || m}</option>`).join("");
  sel.value = (state.status && state.status.remix_method) || methods[0];
  syncMorph();
}

function setRemixSource(src) {
  state.remixSource = src;
  $(".drop-empty", dz).hidden = !!src;
  $(".drop-full", dz).hidden = !src;
  if (!src) { stopPreview(); return; }
  $(".src-name", dz).textContent = `${src.name} · ${fmtTime(src.duration)}`;
  remixRange.show();  // the two lines; From / To may be filled right after this (recipe), drawn after that
  $(".lyr-find", remixForm).hidden = true;
}

async function uploadFile(file) {
  const err = $("[data-error]", remixForm);
  err.textContent = "";
  $(".drop-empty strong", dz).textContent = "Reading…";
  try {
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch("/api/source", { method: "POST", body: fd, headers: OWN });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Upload failed");
    setRemixSource(keptSource(data));
  } catch (e) {
    err.textContent = e.message;
  } finally {
    $(".drop-empty strong", dz).textContent = "Drop a song here";
  }
}
// With a song in the box only "choose another song" opens the file chooser (the wave is for choosing a part).
const wantsPicker = (e, has) => !has || !!e.target.closest(".src-pick");
dz.addEventListener("click", (e) => { if (wantsPicker(e, state.remixSource)) fileInput.click(); });
dz.addEventListener("keydown", (e) => {
  if ((e.key === "Enter" || e.key === " ") && (e.target === dz || e.target.closest(".src-pick"))) { e.preventDefault(); fileInput.click(); }
});
fileInput.addEventListener("change", () => { if (fileInput.files[0]) uploadFile(fileInput.files[0]); fileInput.value = ""; });
["dragenter", "dragover"].forEach((t) => dz.addEventListener(t, (e) => { e.preventDefault(); dz.classList.add("hover"); }));
["dragleave", "drop"].forEach((t) => dz.addEventListener(t, (e) => { e.preventDefault(); dz.classList.remove("hover"); }));
dz.addEventListener("drop", (e) => { const f = e.dataTransfer.files[0]; if (f) uploadFile(f); });

remixForm.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = remixForm.elements;
  const err = $("[data-error]", remixForm);
  err.textContent = "";
  const src = state.remixSource;
  if (!src) { formError(remixForm, "Choose a song to remix first.", $("#dropzone")); return; }
  if (Number.isNaN(timeOf(f.start)) || Number.isNaN(timeOf(f.end))) {
    formError(remixForm, "From and To: write a time like 1:30, or seconds like 90.", Number.isNaN(timeOf(f.start)) ? f.start : f.end); return;
  }
  const body = {
    source_id: src.source_id || null, entry_id: src.entry_id || null, title: val(f.title),
    start: timeOf(f.start), end: timeOf(f.end), keep: Number(f.keep.value), method: f.method.value,
    style: f.style.value, lyrics: f.instrumental.checked ? "" : f.lyrics.value, instrumental: f.instrumental.checked,
    seed: num(f.seed), source_caption: val(f.source_caption), batch: batchOf(f), versions: Number(f.versions.value) || 2,
    ...soundChoice(),
    ...modelChoice(),
  };
  try {
    const job = await api("/api/remix", { json: body });
    trackJob(job);
  } catch (e) { err.textContent = e.message; }
});

// ------------------------------------------------------------------ Cover form (YuE2 keeps the melody, 6 Dec)
const coverForm = $("#cover-form");
const cdz = $("#cover-dropzone");
const coverFile = $("#cover-file-input");
const coverInfo = $("#cover-score-info");
const COVER_HINT = coverInfo.textContent;
const coverPresets = () => (state.status && state.status.cover && state.status.cover.presets) || [];
const coverRange = wireRange(cdz, coverForm, {
  getSrc: () => state.coverSource, minLen: 5,
  maxLen: () => (state.status && state.status.cover && state.status.cover.max_seconds) || 360,
});

function coverNeedsReading() {  // another song or another part = another score
  state.coverScore = null;
  state.coverReadKey = "";
  state.coverReadJob = "";  // B3: a reading that is still under way belongs to the song or part before
  coverInfo.textContent = COVER_HINT;
}
// UX-review 18 Dec, Cover in fewer steps: reading starts by itself when a song is chosen that fits YuE2 as a whole (a
// longer one: first choose the part with the two lines, then Read the song); the lyrics are fitted by themselves after
// Find lyrics, when the reading is done, or at Create cover. "Fit lyrics to the song" stays, to see it first.
const coverMax = () => (state.status && state.status.cover && state.status.cover.max_seconds) || 360;
async function fitCoverLyrics() {
  const ta = coverForm.elements.lyrics;
  if (!state.coverScore || !ta.value.trim()) return false;
  try {
    const r = await api("/api/cover/fit", { json: { score_id: state.coverScore.score_id, lyrics: ta.value } });
    ta.value = r.lyrics;
    return true;
  } catch (e) { formError(coverForm, e.message); return false; }
}
function setCoverSource(src, read = true) {
  state.coverSource = src;
  coverNeedsReading();
  $(".drop-empty", cdz).hidden = !!src;
  $(".drop-full", cdz).hidden = !src;
  if (!src) { stopPreview(); return; }
  $(".src-name", cdz).textContent = `${src.name} · ${fmtTime(src.duration)}`;
  coverRange.show();  // longer than YuE2 takes: the lines start on the first part that fits
  $(".lyr-find", coverForm).hidden = true;  // a found text belonged to the song before
  if ((src.duration || 0) <= coverMax()) { if (read) readCoverSong(); }
  else coverInfo.textContent = `Longer than YuE2 takes (${fmtTime(coverMax())}): drag the two lines to the part you want, then press Read the song.`;
}
async function uploadCoverFile(file) {
  const err = $("[data-error]", coverForm);
  err.textContent = "";
  $(".drop-empty strong", cdz).textContent = "Reading…";
  try {
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch("/api/source", { method: "POST", body: fd, headers: OWN });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Upload failed");
    setCoverSource(keptSource(data));
  } catch (e) {
    err.textContent = e.message;
  } finally {
    $(".drop-empty strong", cdz).textContent = "Drop a song here";
  }
}
cdz.addEventListener("click", (e) => { if (wantsPicker(e, state.coverSource)) coverFile.click(); });
cdz.addEventListener("keydown", (e) => {
  if ((e.key === "Enter" || e.key === " ") && (e.target === cdz || e.target.closest(".src-pick"))) { e.preventDefault(); coverFile.click(); }
});
coverFile.addEventListener("change", () => { if (coverFile.files[0]) uploadCoverFile(coverFile.files[0]); coverFile.value = ""; });
["dragenter", "dragover"].forEach((t) => cdz.addEventListener(t, (e) => { e.preventDefault(); cdz.classList.add("hover"); }));
["dragleave", "drop"].forEach((t) => cdz.addEventListener(t, (e) => { e.preventDefault(); cdz.classList.remove("hover"); }));
cdz.addEventListener("drop", (e) => { const f = e.dataTransfer.files[0]; if (f) uploadCoverFile(f); });
["start", "end"].forEach((n) => coverForm.elements[n].addEventListener("change", coverNeedsReading));

function coverSourceBody() {
  const f = coverForm.elements;
  const src = state.coverSource || {};
  const start = timeOf(f.start), end = timeOf(f.end);
  if (Number.isNaN(start) || Number.isNaN(end)) throw new Error("From and To: write a time like 1:30, or seconds like 90.");
  return { source_id: src.source_id || null, entry_id: src.entry_id || null, start, end };
}
function onScoreRead(score) {
  state.coverScore = score;
  const sung = score.sections.filter((s) => s.notes > 0).length;
  coverInfo.textContent = `Read: ${score.key || "?"} · ${score.bpm || "?"} BPM · ${score.sections.length} parts, ${sung} with singing.`;
  fitCoverLyrics();  // lyrics that were there already follow the parts now
}
async function readCoverSong() {
  const err = $("[data-error]", coverForm);
  err.textContent = "";
  if (!state.coverSource) { formError(coverForm, "Choose a song first.", $("#cover-dropzone")); return; }
  try {
    const body = coverSourceBody();
    const key = JSON.stringify(body);
    if (state.coverReadKey === key) return;  // this part is being read already (or was read)
    state.coverReadKey = key;
    const r = await api("/api/cover/read", { json: body });
    if (state.coverReadKey !== key) return;  // another song or part was chosen while this was asked
    if (r.score) onScoreRead(r.score);
    else {
      state.coverReadJob = r.job.id;  // B3: only THIS reading may land in the form
      coverInfo.textContent = "Reading the melody… (the bar on the right shows how long)";
      trackJob(r.job);
    }
  } catch (e) { state.coverReadKey = ""; err.textContent = e.message; }
}
$("#cover-read").addEventListener("click", readCoverSong);

// ------------------------------------------------------------------ Find lyrics (17 Dec: option A, LRCLIB)
// Only on a click: the studio then sends the artist and the title to lrclib.net, nothing else. The guess comes from the
// file's tags or name; when it is wrong, type artist and title and search again.
function wireFindLyrics(form, getSrc) {
  const box = $(".lyr-find", form);
  const msg = $(".lyr-msg", box);
  const again = $(".lyr-again", box);
  const artistIn = $(".lyr-artist", box);
  const titleIn = $(".lyr-title", box);
  const ta = form.elements.lyrics;
  const other = $("[data-other-version]", box);
  let versions = [];
  let at = 0;
  const say = (text, bad = false) => { box.hidden = false; msg.textContent = text; msg.classList.toggle("bad", bad); };
  const ours = () => versions.some((v) => v.lyrics.trim() === ta.value.trim());  // the box holds a found text
  function show(i) {
    at = i;
    const v = versions[i];
    if (form.elements.instrumental && form.elements.instrumental.checked) {
      form.elements.instrumental.checked = false;
      form.elements.instrumental.dispatchEvent(new Event("change", { bubbles: true }));
    }
    ta.value = v.lyrics;
    ta.dispatchEvent(new Event("input", { bubbles: true }));
    const first = (v.lyrics.split("\n").find((l) => l.trim()) || "").trim();
    say(`Found on LRCLIB: ${v.artist} – ${v.title}` + (v.album ? ` (${v.album}${v.duration ? `, ${fmtTime(v.duration)}` : ""})` : "") +
      `, starts with “${first}”.` +
      (v.length_differs ? ` ⚠ That version is ${fmtTime(v.length_differs)} longer or shorter than your file: check that it is the same recording.` : "") +
      (versions.length > 1 ? ` Version ${i + 1} of ${versions.length}: people typed this song in differently (some begin with the chorus).` : "") +
      (form === coverForm && !state.coverScore ? " They follow the parts of the song once it has been read." : ""));
    other.hidden = versions.length < 2;
    if (form === coverForm) fitCoverLyrics();  // 18 Dec: no separate Fit step any more
  }
  async function run(typed) {
    const src = getSrc();
    again.hidden = true;
    other.hidden = true;
    if (!src) { say("Choose a song first.", true); return; }
    say("Looking on lrclib.net…");
    let r;
    try {
      r = await api("/api/lyrics/find", { json: { source_id: src.source_id || null, entry_id: src.entry_id || null,
        ...(typed ? { artist: artistIn.value, title: titleIn.value } : {}) } });
    } catch (e) { say(e.message, true); return; }
    artistIn.value = r.artist || "";
    titleIn.value = r.title || "";
    again.hidden = false;
    if (!r.found) {
      say(`No lyrics found for “${r.asked || "?"}”. Correct the artist or the title and search again:`, true);
      return;
    }
    const own = ta.value.trim() && !ours() && r.lyrics.trim() !== ta.value.trim();
    versions = r.versions && r.versions.length ? r.versions : [{ lyrics: r.lyrics, ...(r.match || {}), length_differs: r.length_differs }];
    if (own && !(await askConfirm("Replace your lyrics?", "The box holds lyrics of your own. Put the ones found on LRCLIB in their place?", { ok: "Replace" }))) {
      say("Kept your own lyrics.");
      versions = [];
      return;
    }
    show(0);
  }
  other.addEventListener("click", () => { if (versions.length) show((at + 1) % versions.length); });
  $("[data-find-lyrics]", form).addEventListener("click", () => run(false));
  $("[data-find-again]", form).addEventListener("click", () => run(true));
  for (const el of [artistIn, titleIn]) {  // Enter here searches again, it must not start the job
    el.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); run(true); } });
  }
}
wireFindLyrics(coverForm, () => state.coverSource);
wireFindLyrics(remixForm, () => state.remixSource);
$("#cover-fit").addEventListener("click", async () => {
  const err = $("[data-error]", coverForm);
  err.textContent = "";
  if (!state.coverScore) { formError(coverForm, "Read the song first.", $("#cover-read")); return; }
  await fitCoverLyrics();
});
// ------------------------------------------------------------------ the preset list above every style box
// 17 Dec: "als model yue2 geselecteerd is kan je bij style kiezen welke style je wilt, als ace geselecteerd is
// gaat dat via prompts alleen, mss moeten die preset stijlen daar ook, die preset lijst zou mss ook custom moeten zijn,
// dat je elke stijl ook kan weglaten en eigen preset stijlen daar krijgt". One list above each style box (Create, Remix,
// Cover), for every model: your own prompts first (per category, favorites on top), then the model's built-in styles
// (YuE2: its 13 presets, which start with the language it needs; ACE-Step: the genre templates). "Save this style"
// puts a style in it; a built-in style leaves it with Hide in Prompts ("Edit this list…" at the bottom opens that).
const EDIT_LIST = "edit";
const forYue = (form) => form === coverForm || (form === createForm && currentModel().backend === "yue2");
function presetGroups(form) {
  const d = pr.data || { saved: [], templates: [], hidden: [] };
  const hidden = new Set(d.hidden || []);
  const mine = new Map([["My styles", []]]);  // the ones without a category first, then the categories A-Z
  const cats = [...new Set(d.saved.map((p) => p.category).filter(Boolean))].sort((a, b) => a.localeCompare(b));
  cats.forEach((c) => mine.set(`My styles · ${c}`, []));
  [...d.saved.filter((p) => p.favorite), ...d.saved.filter((p) => !p.favorite)].forEach((p) => {
    mine.get(p.category ? `My styles · ${p.category}` : "My styles")
      .push({ value: `s:${p.id}`, label: `${p.favorite ? "♥ " : ""}${p.name}`, style: p.style });
  });
  const groups = [...mine].map(([label, items]) => ({ label, items }));
  if (forYue(form)) {
    groups.push({ label: YUE_CAT, items: coverPresets().filter((p) => !hidden.has(p.id))
      .map((p) => ({ value: p.id, label: p.label, style: p.style })) });
  } else {
    const byCat = new Map();
    d.templates.filter((t) => !hidden.has(t.id)).forEach((t) => {
      if (!byCat.has(t.category)) byCat.set(t.category, []);
      byCat.get(t.category).push({ value: t.id, label: `${t.genre} · ${t.name}`, style: t.style });
    });
    byCat.forEach((items, label) => groups.push({ label, items }));
  }
  return groups.filter((g) => g.items.length);
}
function fillPresets() {
  for (const form of [createForm, remixForm, coverForm]) {
    const sel = form.elements.preset;
    const styles = new Map();
    sel.innerHTML = `<option value="">Choose a style…</option>` + presetGroups(form).map((g) =>
      `<optgroup label="${esc(g.label)}">${g.items.map((it) => {
        styles.set(it.value, it.style);
        return `<option value="${esc(it.value)}">${esc(it.label)}</option>`;
      }).join("")}</optgroup>`).join("") + `<option value="${EDIT_LIST}">Edit this list…</option>`;
    sel._styles = styles;
    syncPreset(form);
  }
  if (state.status && state.status.cover && !state.status.cover.available) {
    coverInfo.textContent = "Covers need YuE2 and SheetSage2: install them under Models & settings › Models.";
  }
}
// The list shows the preset that is in the style box now, and "Choose a preset…" once the text is your own.
function syncPreset(form) {
  const sel = form.elements.preset;
  const now = form.elements.style.value;
  sel.value = [...(sel._styles || [])].find(([, style]) => sameStyle(style, now))?.[0] || "";
}
// Your own prompts and the hidden ones come with /api/prompts; quietly, the lists work without them.
async function loadPresetData() {
  try { pr.data = await api("/api/prompts"); } catch (_) { return; }
  fillPresets();
}
$$(".preset-pick").forEach((sel) => sel.addEventListener("change", () => {
  const form = sel.form;
  if (sel.value === EDIT_LIST) { syncPreset(form); openPrompts(form, "templates"); return; }
  const style = sel._styles && sel._styles.get(sel.value);
  if (!style) return;
  form.elements.style.value = style;
  const note = $(".cleanup-note", form);
  if (note) note.textContent = "";
  if (form !== coverForm) syncTrigger();
  if (form === createForm) createBudget(); else if (form === remixForm) remixBudget();
}));
coverForm.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = coverForm.elements;
  const err = $("[data-error]", coverForm);
  err.textContent = "";
  if (!state.coverScore) {
    formError(coverForm, !state.coverSource ? "Choose a song first." : state.coverReadKey
      ? "The song is still being read (the bar on the right). Press Create cover again when it is done."
      : "Press Read the song first.", state.coverSource ? $("#cover-read") : $("#cover-dropzone"));
    return;
  }
  try {
    const body = {
      score_id: state.coverScore.score_id, style: f.style.value, lyrics: f.lyrics.value, keep_chords: f.keep_chords.checked,
      title: val(f.title),
      seed: num(f.seed), versions: Number(f.versions.value) || 1, batch: batchOf(f), ...coverSourceBody(),
    };
    try { trackJob(await api("/api/cover", { json: body })); }
    catch (e) {  // lyrics that do not follow the parts yet: fit them and send once more
      if (!/Fit lyrics to the song/.test(e.message) || !(await fitCoverLyrics())) throw e;
      trackJob(await api("/api/cover", { json: { ...body, lyrics: f.lyrics.value } }));
    }
  } catch (e) { err.textContent = e.message; }
});
// The source of a recipe (Remix or Cover): the library song when it is there, else the old upload. null = gone (16 Dec:
// the Jolene that a remix was made from had been deleted; filling in a song that is not there only fails at Remix).
function recipeSource(b, name, duration, lost) {
  const e = b.entry_id && state.library.find((x) => x.id === b.entry_id);
  if (e) return { entry_id: e.id, name: e.title, duration: e.duration, peaks: e.peaks };
  if (b.source_id) return { source_id: b.source_id, name, duration, peaks: [] };
  lost.push(`the song it was made from (${name || "unknown"}) is not in the library any more, so choose a song again`);
  return null;
}
async function fillCoverRecipe(m, b, lost) {
  const f = coverForm.elements;
  const src = recipeSource(b, (m.cover || {}).source || "", m.duration, lost);
  // Final review B3 (19 Dec): the song was set (and its reading started) before From/To, so a reading of the wrong
  // part ran too, and its result could land in the form. Now the part first, then one reading with that part.
  f.start.value = b.start ?? "";
  f.end.value = b.end ?? "";
  setCoverSource(src, false);
  chooseModel("yue2");  // covers are made by YuE2 (the only model that can, for now)
  f.style.value = b.style || "";
  syncPreset(coverForm);
  f.lyrics.value = b.lyrics || "";
  f.keep_chords.checked = !!b.keep_chords;
  f.seed.value = b.seed ?? "";
  f.versions.value = String(b.versions || 1);
  f.batch.value = 1;
  updateBatchTotal(coverForm);
  showTab("cover");
  if (src) await readCoverSong();  // read before = straight back
}

// ------------------------------------------------------------------ the line (M2): every job of the studio
// The page asks the server for the whole line (/api/queue) instead of following its own jobs: so it also shows jobs
// from another tab, and the ones that came back after a restart.
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const finishedSeen = new Set();  // done jobs already handled (library reloaded)
// UX-review 18 Dec: the line of jobs is at the top of the library column; a panel in that place (Prompts, Models &
// settings, Graphics card, Projects) hid a new job, so pressing Create seemed to do nothing. It closes now.
function trackJob(_job) {
  if (!prPanel.hidden) closePrompts();
  if (!hwPanel.hidden) closeHw();
  if (!modelsPanel.hidden) closeModels();
  if (!pjPanel.hidden) closeSide(pjPanel);
  pollQueue();
}
// Final review B4 (19 Dec): the page reacts to a job when it sees it "done", and a done job stays in /api/queue for only
// 10 s. A browser runs the timers of a tab in the background about once a minute, so that moment was missed: new songs
// did not appear and Cover kept saying "still being read". Now the library is loaded again when the line goes quiet
// and when the tab comes back, and a reading under way is asked for by its own id.
let wasBusy = false;
function readDone(j) {
  if (j.id !== state.coverReadJob || !j.result || !j.result.score_id) return;  // B3: an older reading: not for this form
  state.coverReadJob = "";
  onScoreRead(j.result);
}
async function catchUp() {
  try {
    await loadLibrary();
    if (state.coverReadJob) {
      const j = await api(`/api/jobs/${state.coverReadJob}`);
      if (j.state === "done") readDone(j);
      else if (j.state === "error" || j.state === "stopped") { state.coverReadKey = ""; state.coverReadJob = ""; }
    }
  } catch (e) { /* server restarting: the next round tries again */ }
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") { catchUp(); pollQueue(); }
});
let polling = false;
async function pollQueue() {
  if (polling) return;
  polling = true;
  try {
    for (;;) {
      let q;
      try { q = await api("/api/queue"); } catch (e) { await sleep(2000); continue; }  // server restarting
      state.queue = q;
      renderJobs();
      watchLine(q);  // M9b: a sound / notification when the whole line is done
      for (const j of q) {
        if (j.state === "error" || j.state === "stopped") morePart(j, []);
        if (j.kind === "read" && (j.state === "error" || j.state === "stopped") && j.id === state.coverReadJob) {
          state.coverReadKey = "";  // Read again works
          state.coverReadJob = "";
        }
        if (j.state !== "done" || finishedSeen.has(j.id)) continue;
        try {
          if (j.kind === "read") readDone(j);
          j.entries.forEach((e) => state.fresh.add(e));
          await loadLibrary();
          morePart(j, j.entries);
          await refreshStatus();  // the loaded model may have changed
          syncModel();
          finishedSeen.add(j.id);  // B4: only once it is handled; a failure is tried again on the next round
        } catch (e) { continue; }
        if (!j.note) setTimeout(() => jobAction(j.id, "dismiss"), 2500);
      }
      const busy = q.some((j) => j.state === "queued" || j.state === "running");
      if (wasBusy && !busy) await catchUp();  // B4: the line went quiet; a finish this tab missed is picked up here
      wasBusy = busy;
      if (!busy && !q.some((j) => j.state === "done" && !j.note)) break;
      await sleep(700);
    }
  } finally { polling = false; }
}
async function jobAction(id, act) {
  let ok = true;
  try {
    await api(`/api/jobs/${id}/${act}`, { json: {} });
  } catch (e) {
    // Retry of a timing job after the timing was changed by hand: the same question as "Time the lyrics" (review 22 Dec)
    if (act === "retry" && e.status === 409) {
      if (await askConfirm("Time the lyrics again?", `${e.message} What the model finds now takes their place.`,
        { ok: "Time again", danger: true })) {
        try { await api(`/api/jobs/${id}/retry?replace_edited=true`, { json: {} }); } catch (e2) { ok = false; showError(e2.message); }
      } else ok = false;
    } else { ok = false; showError(e.message); }
  }
  pollQueue();
  const q = await api("/api/queue").catch(() => null);
  if (q) { state.queue = q; renderJobs(); }
  return ok;
}
const KIND = { remix: "Remix", create: "Create", read: "Reading the song", cover: "Cover", timing: "Timing the lyrics" };
const jobName = (j) => `${KIND[j.kind] || "Job"}${j.title ? `: ${j.title}` : ""}`;
// 18 Dec (benchmark with 2 runs, 6 jobs pushed the library down): "mss moet enkel de actieve zichtbaar zijn, en
// uitklapbaar om de wachtrij te zien". The running job in full; the waiting ones behind one line that opens (and is
// remembered), in a box of its own that scrolls; failed and stopped ones stay in view (they want Retry or Close).
// Built again only when the line itself changes: a button rebuilt every 0.7 s loses clicks (the sound list, 17 Dec).
let jobsShape = "";
function renderJobs() {
  const box = $("#jobs");
  const q = state.queue || [];
  const open = store.get("ace.queueOpen") === "1";
  const waiting = q.filter((j) => j.state === "queued");
  const shape = JSON.stringify([open, q.map((j) => [j.id, j.state, !!j.stopping, j.place || 0, j.error || "", j.note || "",
    !!liveText(j.live)])]);
  if (shape === jobsShape) {  // only the numbers of the running job moved
    q.filter((j) => j.state === "running").forEach((j) => { const el = $(`.jobcard[data-id="${j.id}"]`, box); if (el) fillRunning(el, j); });
    paintPill();
    if (window.lyricVideoJobsChanged) window.lyricVideoJobsChanged();  // a song's timing, in its lyric video tab
    return;
  }
  jobsShape = shape;
  const keep = $(".waitlist", box) ? $(".waitlist", box).scrollTop : 0;
  box.innerHTML = "";
  for (const j of q.filter((x) => x.state === "running")) box.appendChild(jobCard(j));
  if (waiting.length) {
    const row = document.createElement("div");
    row.className = "jobcard waitrow";
    row.innerHTML = `<div class="row"><button type="button" class="wait-toggle"></button><span class="buttons"></span></div>`;
    const t = $(".wait-toggle", row);
    const next = waiting.find((j) => j.place === 1) || waiting[0];
    t.textContent = `${open ? "▾" : "▸"} ${waiting.length} waiting · next: ${jobName(next)}`;
    t.setAttribute("aria-expanded", String(open));
    t.title = open ? "Hide the waiting jobs" : "Show the waiting jobs";
    t.addEventListener("click", () => { store.set("ace.queueOpen", open ? "0" : "1"); renderJobs(); });
    if (open && waiting.length > 1) {
      const all = document.createElement("button");
      all.type = "button";
      all.className = "chip danger";
      all.textContent = "Remove all waiting";
      all.addEventListener("click", async () => {
        const n = waiting.length;
        if (!(await askConfirm(`Remove all ${n} waiting jobs?`, "A job that is running goes on.", { ok: "Remove all", danger: true }))) return;
        all.disabled = true;
        for (const j of waiting) { try { await api(`/api/jobs/${j.id}/stop`, { json: {} }); } catch (_) { /* gone already */ } }
        pollQueue();
      });
      $(".buttons", row).append(all);
    }
    box.appendChild(row);
    if (open) {
      const list = document.createElement("div");
      list.className = "waitlist";
      for (const j of waiting) list.appendChild(jobCard(j));
      box.appendChild(list);
      list.scrollTop = keep;
    }
  }
  for (const j of q.filter((x) => x.state !== "running" && x.state !== "queued")) box.appendChild(jobCard(j));
  paintPill();
  if (window.lyricVideoJobsChanged) window.lyricVideoJobsChanged();
}
// The numbers of a running job, in its own card (no new buttons)
function fillRunning(el, j) {
  const pct = Math.round((j.progress || 0) * 100);
  $(".stage", el).textContent = `${jobName(j)} · ${j.stage}${j.stopping ? "" : ` · ${pct}%`}`;
  const bar = $(".bar > div", el);
  if (bar) bar.style.width = `${pct}%`;
  // When a step runs late the estimate only has its floor left, so say that instead of a frozen countdown.
  const rest = j.stopping ? " · stops at the next step it can"
    : j.late ? " · taking longer than expected" : j.eta != null ? ` · about ${fmtTime(j.eta)} left` : "";
  if ($(".time", el)) $(".time", el).textContent = `${fmtTime(j.elapsed)}${rest}`;
  const live = liveText(j.live);  // M8a: what the card does while it works
  if (live && $(".live", el)) $(".live", el).textContent = live;
}
function jobCard(j) {
  const el = document.createElement("div");
  el.className = `jobcard ${j.state}`;
  el.dataset.id = j.id;
  const what = jobName(j);
  const button = (label, act, cls = "chip") => {
    const b = document.createElement("button");
    b.className = cls;
    b.textContent = label;
    // J11 (final review): a Retry or Close that failed left its button grey for good
    b.addEventListener("click", async () => { b.disabled = true; if (!(await jobAction(j.id, act))) b.disabled = false; });
    return b;
  };
  el.innerHTML = `<div class="row"><span class="stage"></span><span class="buttons"></span></div>`;
  const stage = $(".stage", el);
  const buttons = $(".buttons", el);
  if (j.state === "queued") {
    stage.textContent = `${what} · waiting${j.place ? `, ${j.place === 1 ? "next" : `number ${j.place}`} in line` : ""}`;
    buttons.append(button("Remove", "stop"));
  } else if (j.state === "running") {
    const stop = button(j.stopping ? "Stopping…" : "Stop", "stop", "chip danger");
    stop.disabled = j.stopping;
    buttons.append(stop);
    el.insertAdjacentHTML("beforeend", `<div class="bar"><div></div></div><div class="time"></div>`);
    if (liveText(j.live)) el.insertAdjacentHTML("beforeend", `<div class="live" title="Graphics card, live"></div>`);
    fillRunning(el, j);
  } else {
    const head = { error: "failed", stopped: "stopped", done: "done" }[j.state] || j.state;
    stage.textContent = `${what} · ${head}`;
    if (j.state === "error" || j.state === "stopped") buttons.append(button("Retry", "retry"));
    if (j.state !== "done" || j.note) buttons.append(button("Close", "dismiss"));
    const msg = j.error || j.note || (j.state === "stopped" ? j.stage : "");
    if (msg) { const p = document.createElement("div"); p.className = "msg"; p.textContent = msg; el.appendChild(p); }
  }
  return el;
}

// ------------------------------------------------------------------ library
async function loadLibrary() {
  state.library = await api("/api/library");
  fillFilterOptions();
  if (state.compare.length) renderCompareBar();  // a deleted song drops out of Compare
  renderLibrary();
  if (window.lyricVideoLibraryChanged) window.lyricVideoLibraryChanged();  // L3: tab titles, timing done, songs gone
}

// Filters (M4a). Kept between visits; "Save as collection" stores them under a name on the server.
const FILTER_SELECTS = ["model", "mode", "rating", "tag", "length", "since", "bpm_min", "bpm_max", "sort"];
state.filters = (() => { try { return JSON.parse(store.get("ace.libfilters") || "{}") || {}; } catch (_) { return {}; } })();
state.collections = [];
state.collection = "";
state.projects = { active: "", items: [] };  // M10, from /api/projects
state.libScope = "project";                  // with a project chosen: "project" = only its songs, "all" = every song
const scopeProject = () => (!state.playlist && state.libScope === "project" ? state.projects.active : "");
const bpmOf = (m) => m.bpm || (m.lm && m.lm.bpm) || (m.cover && m.cover.bpm) || null;
const modelLabel = (k) => (cardOfModel(k) || {}).label || ((state.status || {}).model_labels || {})[k] || k || "";
function setFilter(key, value) {
  if (value === "" || value === false || value == null) delete state.filters[key]; else state.filters[key] = value;
  store.set("ace.libfilters", JSON.stringify(state.filters));
  state.collection = "";
  syncFilterUI();
  renderLibrary();
}
function visibleEntries() {
  const f = state.filters;
  const words = (f.search || "").toLowerCase().split(/\s+/).filter(Boolean);
  const since = f.since === "1" ? new Date().setHours(0, 0, 0, 0) : f.since ? Date.now() - Number(f.since) * 864e5 : 0;
  const lengthOk = (d) => !f.length || (f.length === "short" ? d < 60 : f.length === "mid" ? d >= 60 && d < 180
    : f.length === "long" ? d >= 180 && d < 300 : d >= 300);
  // In a playlist: its songs in its own order (the filters still narrow it down, the sort does not apply)
  const scope = scopeProject();
  let list = (state.playlist ? playlistEntries() : state.library).filter((m) => {
    if (scope && m.project !== scope) return false;
    if (f.fav && !m.favorite) return false;
    if (f.model && m.profile !== f.model) return false;
    if (f.mode && m.mode !== f.mode) return false;
    if (f.rating && (m.rating || 0) < Number(f.rating)) return false;
    if (f.tag && !(m.tags || []).some((t) => t.toLowerCase() === f.tag.toLowerCase())) return false;
    if (!lengthOk(m.duration || 0)) return false;
    if (since && !(Date.parse(m.created || "") >= since)) return false;
    const bpm = bpmOf(m);
    if (f.bpm_min && !(bpm >= Number(f.bpm_min))) return false;
    if (f.bpm_max && !(bpm <= Number(f.bpm_max))) return false;
    if (words.length) {
      const hay = `${m.title} ${m.style} ${m.lyrics} ${(m.tags || []).join(" ")} ${m.genre || ""} ${modelLabel(m.profile)}`.toLowerCase();
      if (!words.every((w) => hay.includes(w))) return false;
    }
    return true;
  });
  const order = { old: (a, b) => a.id.localeCompare(b.id), rating: (a, b) => (b.rating || 0) - (a.rating || 0) || b.id.localeCompare(a.id),
    long: (a, b) => (b.duration || 0) - (a.duration || 0), title: (a, b) => (a.title || "").localeCompare(b.title || "") }[f.sort];
  return order && !state.playlist ? [...list].sort(order) : list;
}
function fillFilterOptions() {
  const fill = (sel, values, label) => {
    const keep = state.filters[sel.dataset.f] || "";
    sel.innerHTML = `<option value="">${sel.dataset.f === "tag" ? "Any" : "All"}</option>` +
      values.map((v) => `<option value="${esc(v)}">${esc(label(v))}</option>`).join("");
    if (keep && !values.includes(keep)) sel.insertAdjacentHTML("beforeend", `<option value="${esc(keep)}">${esc(label(keep))}</option>`);
    sel.value = keep;
  };
  fill($("#lib-filters [data-f=model]"), [...new Set(state.library.map((m) => m.profile).filter(Boolean))], modelLabel);
  const tags = new Map();
  state.library.forEach((m) => (m.tags || []).forEach((t) => tags.set(t.toLowerCase(), tags.get(t.toLowerCase()) || t)));
  fill($("#lib-filters [data-f=tag]"), [...tags.values()].sort((a, b) => a.localeCompare(b)), (t) => t);
}
function syncFilterUI() {
  const f = state.filters;
  FILTER_SELECTS.forEach((k) => { const el = $(`#lib-filters [data-f=${k}]`); if (el && el.value !== (f[k] || "")) el.value = f[k] || ""; });
  if ($("#lib-search").value !== (f.search || "")) $("#lib-search").value = f.search || "";
  const n = FILTER_SELECTS.filter((k) => f[k] && k !== "sort").length;
  $("#lib-filters-toggle").textContent = n ? `Filters (${n})` : "Filters";
  $("#lib-filters-toggle").classList.toggle("active", !$("#lib-filters").hidden);
  $("#lib-collection").value = state.collection;
  $("#lib-delete-collection").hidden = !state.collection;
}
// A name, info or the audio tools are open: a re-render would throw that away. J7 (final review): one flag for all of
// them, so closing one editor re-rendered the library and lost what was typed in another. Now each one counts.
const editingNow = new Set();
let libraryPending = false;
// An empty library (a fresh install): a first song, filled in the Create form, ready for its button. YuE2 needs the
// language in front of the style and lyrics to sing; ACE-Step reads both too.
function fillExample() {
  showTab("create");
  const f = createForm.elements;
  f.title.value = "My first song";
  f.style.value = "English, upbeat indie pop, bright guitars, warm female vocal, 120 BPM";
  if (f.instrumental.checked) { f.instrumental.checked = false; f.instrumental.dispatchEvent(new Event("change", { bubbles: true })); }
  f.lyrics.value = "[Verse]\nMorning light on the kitchen floor\nCoffee steam and an open door\n\n" +
    "[Chorus]\nWe are only getting started\nTurn it up and sing along\nWe are only getting started\nAll night long";
  ["style", "lyrics", "title"].forEach((n) => f[n].dispatchEvent(new Event("input", { bubbles: true })));
  const big = $("button.big", createForm);
  big.focus();
  big.classList.add("nudge");
  setTimeout(() => big.classList.remove("nudge"), 2400);
}
function emptyResultText() {
  const f = state.filters;
  const others = FILTER_SELECTS.some((k) => f[k] && k !== "sort");
  if (f.search && !others && !f.fav) return `No song matches “${f.search}”.`;
  if (f.fav && !others && !f.search) return "No favorites yet: click the ♡ on a song.";
  return "No song matches these filters.";
}
function renderLibrary() {
  if (editingNow.size) { libraryPending = true; return; }
  closeMenu();  // its button is about to be replaced
  const box = $("#library");
  const list = visibleEntries();
  box.innerHTML = "";
  const total = state.library.length;
  $("#lib-empty").hidden = list.length > 0;
  const scope = scopeProject();
  const inList = state.playlist ? playlistEntries().length : scope ? songsIn(scope) : total;
  const empty = $("#lib-empty");
  empty.textContent = !total ? "Nothing here yet. Make something on the left."
    : state.playlist && !inList ? "This playlist is empty. Drag songs onto its name, or use Add to playlist."
    : scope && !inList ? "Nothing in this project yet. What you make now goes into it. A song that is already here: ⋯ › Move to project…"
    : emptyResultText();
  // UX-review 18 Dec: the first visit is the moment to help; the library's tools wait until there is a song
  $(".lib-tools").hidden = !total;  // search and filters; Import audio… stays (a fresh install may start with that)
  $("#pl-play").hidden = !total;
  if (!total) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip active";
    b.textContent = "Try an example song";
    b.addEventListener("click", fillExample);
    empty.append(" ", b);
  }
  // UX-review 18 Dec: with only a search word it said "these filters", and there was no way back but deleting the word
  const f = state.filters;
  if (total && inList && !list.length && (f.search || f.fav || FILTER_SELECTS.some((k) => f[k] && k !== "sort"))) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip";
    b.textContent = f.search && !f.fav && !FILTER_SELECTS.some((k) => f[k] && k !== "sort") ? "Clear the search" : "Show all songs";
    b.addEventListener("click", () => {
      state.filters = f.sort ? { sort: f.sort } : {};
      store.set("ace.libfilters", JSON.stringify(state.filters));
      state.collection = "";
      syncFilterUI();
      renderLibrary();
    });
    empty.append(" ", b);
  }
  renderScope();
  const songs = (n) => `${n} song${n === 1 ? "" : "s"}`;
  $("#lib-count").textContent = list.length !== inList ? `${list.length} of ${songs(inList)}` : inList ? songs(inList) : "";
  renderPlaylists();
  const tpl = $("#card-tpl");
  for (const m of list) {
    const card = tpl.content.firstElementChild.cloneNode(true);
    card.dataset.id = m.id;
    if (state.fresh.has(m.id)) card.classList.add("new");
    if (state.playing === m.id) card.classList.add("playing");
    const title = $(".title", card);
    title.textContent = m.title || "Untitled";
    title.addEventListener("click", () => renameInline(m, title));
    $(".badge", card).textContent = badgeOf(m);
    wireDrag(card, m);
    const cmpBtn = $('[data-act="compare"]', card);
    const inCmp = state.compare.indexOf(m.id);
    // 18 Dec: Compare lives in the ⋯ menu; while the song is chosen this button says so, a click takes it out again
    cmpBtn.hidden = inCmp < 0;
    cmpBtn.textContent = inCmp >= 0 ? `✓ Compare ${"ABCD"[inCmp]}` : "";
    $("[data-use]", card).addEventListener("click", () => useRecipe(m));
    $("[data-use]", card).hidden = m.mode === "edit";  // an edit was cut from a song, not made from settings
    const when = (m.created || "").replace("T", " ").slice(0, 16);
    const pj = m.project && m.project !== scope ? projectOf(m.project) : null;  // M10: in which project, when that is news
    $(".meta", card).textContent = [fmtTime(m.duration), modelLabel(m.profile), when, pj ? `in ${pj.name}` : ""].filter(Boolean).join(" · ");
    const star = $(".star", card);
    star.textContent = m.favorite ? "♥" : "♡";
    star.classList.toggle("on", !!m.favorite);
    star.setAttribute("aria-pressed", String(!!m.favorite));
    star.addEventListener("click", () => toggleFav(m));
    $$(".stars button", card).forEach((b) => {
      const r = Number(b.dataset.r);
      b.classList.toggle("on", r <= (m.rating || 0));
      b.title = `${r} star${r > 1 ? "s" : ""}${r === m.rating ? " (click again to clear)" : ""}`;
      b.setAttribute("aria-pressed", String(r === m.rating));
      b.addEventListener("click", () => patchEntry(m, { rating: r === m.rating ? 0 : r }));
    });
    $(".stars", card).setAttribute("aria-label", `Rating: ${m.rating || 0} of 5 stars`);
    $(".genre", card).textContent = m.genre || "";
    const chips = $(".tagchips", card);
    (m.tags || []).forEach((t) => {
      const s = document.createElement("span");
      s.textContent = t;
      s.title = "Show only this tag";
      s.addEventListener("click", () => { $("#lib-filters").hidden = false; setFilter("tag", t); });
      chips.appendChild(s);
    });
    const edit = $(".editrow", card);
    edit.addEventListener("submit", (ev) => {
      ev.preventDefault();
      editingNow.delete(`info:${m.id}`);
      patchEntry(m, { title: edit.elements.title.value, genre: edit.elements.genre.value,
        tags: edit.elements.tags.value.split(",").map((t) => t.trim()).filter(Boolean) });
    });
    $("[data-cancel]", edit).addEventListener("click", () => { edit.hidden = true; editingNow.delete(`info:${m.id}`); flushLibrary(); });
    $(".play", card).textContent = state.playing === m.id && !player.paused ? "❚❚" : "▶";
    $(".play", card).setAttribute("aria-label", `${state.playing === m.id && !player.paused ? "Pause" : "Play"} ${m.title || ""}`);
    $(".play", card).addEventListener("click", () => togglePlay(m));
    const wave = $(".wave", card);
    wave.addEventListener("click", (e) => seek(m, e));
    $(".prompt", card).textContent = promptText(m);
    $$(".actions button", card).forEach((b) => b.addEventListener("click", () => action(b.dataset.act, m, card, b)));
    box.appendChild(card);
    requestAnimationFrame(() => drawWave(wave, m.peaks, state.playing === m.id ? progressOf() : 0));
  }
}
function promptText(m) {
  const lines = [`Style: ${m.style || "(none)"}`];
  if (m.instrumental) lines.push("Instrumental");
  else if (m.lyrics) lines.push(`Lyrics:\n${m.lyrics}`);
  if (m.mode === "remix" && m.remix) lines.push(`Remix of: ${m.remix.source} · keep ${Math.round(m.remix.keep * 100)}% · ${m.remix.method}`);
  if (m.mode === "cover" && m.cover) lines.push(`Cover of: ${m.cover.source} · ${m.cover.keep_chords ? "melody + original chords" : "melody, new chords"} · YuE2`);
  if (m.mode === "edit" && m.edit) {
    const e = m.edit;
    lines.push([`Edit of: ${e.source}`, `${fmtT(e.start)}–${fmtT(e.end)}`,
      e.fade_in || e.fade_out ? `fades ${e.fade_in} s / ${e.fade_out} s` : null,
      e.lufs_target != null ? `loudness ${db1(e.lufs)} LUFS${e.limited_by_peak ? ` (${db1(e.lufs_target)} asked, limited by the peak)` : ""}` : null]
      .filter(Boolean).join(" · "));
  }
  if (m.variant_of) {
    const o = state.library.find((x) => x.id === m.variant_of);
    lines.push(`More like: ${o ? o.title : "a song that was deleted"}`);
  }
  const lm = m.lm || {};
  const facts = [m.bpm ? `BPM ${m.bpm}` : lm.bpm ? `BPM ${lm.bpm} (chosen by AI)` : null,
    m.keyscale ? `Key ${m.keyscale}` : lm.keyscale ? `Key ${lm.keyscale} (chosen by AI)` : null,
    m.language && m.language !== "unknown" ? `Language ${m.language}` : null,
    m.profile ? `Model ${(cardOfModel(m.profile) || {}).label || m.profile}${m.decoder && m.decoder !== "official" ? ` + ${m.decoder}` : ""}` : null,
    m.seed != null ? `Seed ${m.seed}` : null,
    m.lokr ? `Sound ${m.lokr} ${Math.round((m.lokr_scale || 1) * 100)}%${m.trigger ? ` (trigger “${m.trigger}” in front)` : ""}` : null,
    m.gen_seconds ? `Made in ${Math.round(m.gen_seconds)} s` : null].filter(Boolean);
  if (facts.length) lines.push(facts.join(" · "));
  const card = hwJobText(m.hw);  // M8a: measured while it was made (songs from before 17 Dec have none)
  if (card) lines.push(`Graphics card: ${card}`);
  return lines.join("\n\n");
}
async function patchEntry(m, changes) {
  try {
    const n = await api(`/api/library/${m.id}`, { method: "PATCH", json: changes });
    Object.assign(m, n);
  } catch (e) { showError(e.message); }
  fillFilterOptions();
  renderLibrary();
}
function toggleFav(m) { return patchEntry(m, { favorite: !m.favorite }); }
function flushLibrary() { if (libraryPending) { libraryPending = false; renderLibrary(); } }
function renameInline(m, span) {
  const input = document.createElement("input");
  input.className = "title-edit";
  input.value = m.title || "";
  input.maxLength = 80;
  editingNow.add(`name:${m.id}`);
  span.replaceWith(input);
  input.focus();
  input.select();
  let done = false;
  const finish = (save) => {
    if (done) return;
    done = true;
    editingNow.delete(`name:${m.id}`);
    if (save && input.value.trim() && input.value.trim() !== m.title) patchEntry(m, { title: input.value });
    else { input.replaceWith(span); flushLibrary(); }
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") finish(true); if (e.key === "Escape") finish(false); });
  input.addEventListener("blur", () => finish(true));
}
function action(act, m, card, btn) {
  if (act === "download") {
    const get = (fmt) => () => download(`/api/library/${m.id}/download?fmt=${fmt}`);
    const words = (fmt) => () => download(`/api/library/${m.id}/lyrics?fmt=${fmt}`);
    return openMenu(btn, [{ label: "MP3 (smaller, plays everywhere)", run: get("mp3") },
      { label: "FLAC (lossless, as it was made)", run: get("flac") },
      { label: "WAV (uncompressed, for editing programs)", run: get("wav") },
      ...(m.lyric_timing ? [{ sep: true },  // LRC module L1: only when the words are timed
        { label: "Lyrics, timed per line (LRC, for music players)", run: words("lrc") },
        { label: "Lyrics, timed per word (LRC, for karaoke)", run: words("elrc") },
        { label: "Subtitles (SRT, for video editors)", run: words("srt") }] : []),
      ...((m.videos || []).length ? [{ sep: true }, ...m.videos.map((v) => ({  // L3: the lyric videos made of it
        label: `Lyric video ${v.format} ${v.resolution === "4k" ? "4K" : v.resolution} (MP4)`,
        run: () => download(`/api/library/${m.id}/video/${v.file}?dl=1`) }))] : []),
      // review 22 Dec: someone looking for "a video file" looks here, not in ⋯
      ...(m.instrumental ? [] : [{ sep: true }, { label: "Make a lyric video (MP4)…", run: () => openLyricVideo(m) }])]);
  }
  if (act === "recipe") { const p = $(".recipe-panel", card); p.hidden = !p.hidden; return; }
  if (act === "new") {
    return openMenu(btn, [
      ...(m.mode === "import" || m.mode === "edit" ? [] : [{ label: "More like this… (new seeds or another model)", run: () => askMore(m, card) }]),
      { label: "Remix this", run: () => remixThis(m) },
      { label: "Cover this (YuE2 keeps the melody)", run: () => coverThis(m) }]);
  }
  if (act === "compare") return toggleCompare(m);  // the "✓ Compare A" button: shown only when it is in Compare
  // UX-review 18 Dec: 7 equal buttons on every card (364 for 52 songs) and Delete looked like Download. Visible now:
  // New from this, Download and ⋯; the rest is in this menu, Delete last and in red.
  if (act === "more") {
    const s = m.remix || m.cover || m.edit;
    const orig = s && originalOf(m);
    const name = orig ? orig.title : ((s && s.source) || "").replace(/\.[a-z0-9]{2,4}$/i, "");
    const p = state.playlist && currentPlaylist();
    return openMenu(btn, [
      m.mode === "import" ? null : { label: "Recipe (every setting of this song)", run: () => action("recipe", m, card, btn) },
      { label: state.compare.includes(m.id) ? "Take out of Compare" : "Add to Compare", run: () => toggleCompare(m) },
      !s ? null : s.entry_id || s.source_id ? { label: `Compare with the original (${name})`, run: () => compareWithOriginal(m) }
        : { label: "Compare with the original: not known for this song", disabled: true },
      { sep: true },
      { label: "Add to playlist…", run: () => askPlaylist(m, card) },
      p ? { label: `Remove from “${p.name}”`, run: () => action("unlist", m, card, btn) } : null,
      { label: "Move to project…", run: () => askProject(m, btn) },
      { sep: true },
      { label: "Name, genre and tags", run: () => editInfo(m, card) },
      { label: "Trim, fade and loudness… (makes a copy)", run: () => openTools(m, card) },
      m.instrumental ? null : { sep: true },  // review 22 Dec: the lyric items as their own group
      m.instrumental ? null : { label: "Make a lyric video…", run: () => openLyricVideo(m) },  // L3: its own tab
      m.lyric_timing ? { label: "Edit the lyric timing…", run: () => openLyricEditor(m) } : null,  // L2
      m.instrumental ? null : { label: m.lyric_timing ? "Time the lyrics again"
        : (m.lyrics || "").trim() ? "Time the lyrics" : "Time the lyrics…", run: () => timeLyrics(m) },
      { sep: true },
      { label: "Delete…", danger: true, run: () => deleteEntry(m) },
    ].filter(Boolean));
  }
  if (act === "playlist") return askPlaylist(m, card);
  if (act === "unlist") {
    const p = currentPlaylist();
    return p ? setPlaylistItems(p, p.items.filter((id) => id !== m.id)) : undefined;
  }
  if (act === "edit") {
    return openMenu(btn, [{ label: "Name, genre and tags", run: () => editInfo(m, card) },
      { label: "Trim, fade and loudness… (makes a copy)", run: () => openTools(m, card) },
      { label: "Move to project…", run: () => askProject(m, btn) }]);
  }
  if (act === "delete") return deleteEntry(m);
}
// ------------------------------------------------------------------ LRC module L1: when every word is sung
// New ACE-Step songs get it while they are made. This times a song that is already here (an import, a YuE2 song, a
// song from before): a job in the line, then Download offers .lrc and .srt. The lyric video (L3) starts from it.
async function timeLyrics(m) {
  let lyrics = null;
  if (!(m.lyrics || "").trim()) {
    const r = await openAsk({
      title: `Time the lyrics of “${m.title || "this song"}”`,
      text: "This song has no lyrics yet. Paste them below, one sung line per line ([Verse] and [Chorus] lines are fine), or find them on LRCLIB.",
      fields: [{ name: "lyrics", multiline: true, rows: 12, required: true, placeholder: "[Verse]\nThe first line you hear…" }],
      ok: "Time the lyrics",
      extra: {
        label: "Find on LRCLIB",
        run: async (f, say) => {
          say("Looking on lrclib.net…");
          try {
            const found = await api("/api/lyrics/find", { json: { entry_id: m.id } });
            if (!found.found) { say(`No lyrics found for “${found.asked || m.title}”. Paste them yourself.`); return; }
            f.lyrics.value = found.lyrics;
            say(`Found: ${[found.artist, found.title].filter(Boolean).join(" – ")}. Check them, then press Time the lyrics.`);
          } catch (e) { say(e.message); }
        },
      },
    });
    if (!r) return;
    lyrics = r.lyrics;
  }
  const body = lyrics == null ? {} : { lyrics };
  try {
    await api(`/api/library/${m.id}/timing`, { json: body });
    pollQueue();
  } catch (e) {
    if (e.status !== 409) { showError(e.message); return; }
    // L2: the timing was changed by hand in the editor
    if (!(await askConfirm("Time the lyrics again?", `${e.message} What the model finds now takes their place.`,
      { ok: "Time again", danger: true }))) return;
    try {
      await api(`/api/library/${m.id}/timing`, { json: { ...body, replace_edited: true } });
      pollQueue();
    } catch (e2) { showError(e2.message); }
  }
}
function editInfo(m, card) {
  const f = $(".editrow", card);
  f.hidden = !f.hidden;
  if (f.hidden) editingNow.delete(`info:${m.id}`); else editingNow.add(`info:${m.id}`);
  if (!f.hidden) {
    f.elements.title.value = m.title || "";
    f.elements.genre.value = m.genre || "";
    f.elements.tags.value = (m.tags || []).join(", ");
    f.elements.tags.focus();
  } else flushLibrary();
}

// ------------------------------------------------------------------ audio tools (M7)
// Measure a song (length, size, loudness, peak, tempo, key, silences) and make an edited copy: the part to keep,
// fades, a loudness. Listen and Export change nothing; "Save as a new song" adds the copy to the library.
const fmtT = (s) => { s = Math.max(0, s || 0); const mm = Math.floor(s / 60); return `${mm}:${(s - mm * 60).toFixed(1).padStart(4, "0")}`; };
function parseT(v) {
  const parts = String(v || "").trim().replace(/,/g, ".").split(":");
  let s = 0;
  for (const p of parts) s = s * 60 + parseFloat(p);
  return Number.isFinite(s) ? s : NaN;
}
const mb = (b) => `${(b / 1e6).toFixed(1)} MB`;
const db1 = (v) => (v == null ? "?" : `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(1)}`);
let toolsAudio = null;
function stopToolsAudio() {
  if (!toolsAudio) return;
  toolsAudio.pause();
  if (toolsAudio._btn) toolsAudio._btn.textContent = "▶ Listen to the result";
  toolsAudio = null;
}
function toolsBody(t, fmt) {
  const p = t.panel;
  const body = { start: t.start, end: t.end, fade_in: +p.querySelector("[name=fade_in]").value,
    fade_out: +p.querySelector("[name=fade_out]").value, fmt };
  const lufs = p.querySelector("[name=lufs]").value;
  if (lufs !== "") body.lufs = +lufs;              // "" = As it is
  return body;
}
// The size only for an export (17 Dec: "WAV 51.8 MB" under Listen looked as if something big was kept)
function toolsReport(t, r, exported = false) {
  const parts = [`${fmtT(r.duration)} long`];
  if (r.fade_in || r.fade_out) parts.push(`fades ${r.fade_in} s / ${r.fade_out} s`);
  if (r.lufs_target != null) {
    parts.push(r.limited_by_peak
      ? `${db1(r.lufs)} LUFS reached (${db1(r.lufs_target)} asked: any louder and the peak would go over −1 dBFS)`
      : `${db1(r.lufs)} LUFS`);
  } else parts.push(`${db1(r.lufs)} LUFS`);
  parts.push(`peak ${db1(r.peak_db)} dBFS`);
  if (exported && r.size_bytes) parts.push(`exported: ${r.format === "wav24" ? "WAV 24-bit" : r.format.toUpperCase()} ${mb(r.size_bytes)}`);
  $(".tools-report", t.panel).textContent = parts.join(" · ");
}
function drawTools(t) {
  const c = $(".tools-wave", t.panel);
  drawWave(c, t.m.peaks, 0);
  const ctx = c.getContext("2d");  // drawWave left it scaled to CSS pixels: J5, c.width put the lines 1.25-1.5x too far
  const w = c.clientWidth || c.width, h = c.clientHeight || c.height, d = t.m.duration || 1;
  const x0 = (t.start / d) * w, x1 = (t.end / d) * w;
  ctx.fillStyle = "rgba(0, 0, 0, 0.6)";
  ctx.fillRect(0, 0, x0, h);
  ctx.fillRect(x1, 0, w - x1, h);
  const accent = getComputedStyle(document.body).getPropertyValue("--accent").trim() || "#f5a623";
  ctx.strokeStyle = accent;
  ctx.lineWidth = Math.max(2, w / 600);
  [x0, x1].forEach((x) => { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke(); });
  const fi = (+t.panel.querySelector("[name=fade_in]").value / d) * w;
  const fo = (+t.panel.querySelector("[name=fade_out]").value / d) * w;
  ctx.setLineDash([4, 4]);
  if (fi) { ctx.beginPath(); ctx.moveTo(x0, h); ctx.lineTo(Math.min(x1, x0 + fi), 0); ctx.stroke(); }
  if (fo) { ctx.beginPath(); ctx.moveTo(Math.max(x0, x1 - fo), 0); ctx.lineTo(x1, h); ctx.stroke(); }
  ctx.setLineDash([]);
  t.panel.querySelector("[name=start]").value = fmtT(t.start);
  t.panel.querySelector("[name=end]").value = fmtT(t.end);
}
function setRange(t, start, end) {
  const d = t.m.duration || 0;
  t.start = Math.max(0, Math.min(start, d - 0.5));
  t.end = Math.max(t.start + 0.5, Math.min(end, d));
  stopToolsAudio();
  $(".tools-report", t.panel).textContent = "";
  drawTools(t);
}
function analysisText(m, a) {
  const lm = m.lm || {};
  const askedBpm = m.bpm || lm.bpm;
  const askedKey = m.keyscale || lm.keyscale;
  const bits = [fmtT(a.duration), `${(a.sample_rate / 1000).toFixed(1).replace(/\.0$/, "")} kHz ${a.channels === 2 ? "stereo" : a.channels === 1 ? "mono" : `${a.channels} channels`}`,
    `${a.format || "FLAC"} ${mb(a.size_bytes)}`];
  bits.push(a.bpm ? `≈ ${Math.round(a.bpm)} BPM${askedBpm ? ` (asked ${askedBpm})` : ""}` : "no clear beat");
  if (a.key) bits.push(`≈ ${a.key}${a.key_confidence < 0.15 ? " (uncertain)" : ""}${askedKey ? ` (asked ${askedKey})` : ""}`);
  bits.push(`${db1(a.lufs)} LUFS`, `peak ${db1(a.peak_db)} dBFS`);
  const quiet = [];
  if (a.silence_start >= 0.1) quiet.push(`${a.silence_start.toFixed(1)} s at the start`);
  if (a.silence_end >= 0.1) quiet.push(`${a.silence_end.toFixed(1)} s at the end`);
  (a.gaps || []).forEach(([s, e]) => quiet.push(`${fmtT(s)}–${fmtT(e)}`));
  if (quiet.length) bits.push(`silence: ${quiet.join(", ")}`);
  return bits.join(" · ");
}
// Say in the list itself which loudness this song cannot reach (17 Dec: −9 asked, −12.9 came out, because the song
// already had its peak at −1 dBFS). Louder than "lufs + (−1 − peak)" needs a limiter. For the whole song; a trimmed
// part can differ a little, and the report after Listen says exactly what came out.
function markLoudness(p, a) {
  const sel = p.querySelector("[name=lufs]");
  const max = a.lufs != null && a.peak_db != null ? a.lufs + (-1 - a.peak_db) : null;
  [...sel.options].forEach((o) => {
    o.dataset.label = o.dataset.label || o.textContent;
    if (o.value === "") o.textContent = a.lufs != null ? `As it is (${db1(a.lufs)} LUFS)` : o.dataset.label;
    else o.textContent = max != null && +o.value > max + 0.05
      ? `${o.dataset.label} — max ≈ ${db1(max)} without a limiter` : o.dataset.label;
  });
}
async function openTools(m, card) {
  const p = $(".tools-panel", card);
  if (!p.hidden) return closeTools(card);
  editingNow.add(`tools:${m.id}`);
  p.hidden = false;
  const t = { m, panel: p, start: 0, end: m.duration || 0, a: null };
  card._tools = t;
  requestAnimationFrame(() => drawTools(t));
  const info = $(".tools-info", p);
  info.textContent = "Measuring…";
  try {
    t.a = await api(`/api/library/${m.id}/analysis`);
    info.textContent = analysisText(m, t.a);
    markLoudness(p, t.a);
    info.title = "≈ = an estimate. Tempo can come out half or double; key detection is often a fifth off on songs "
      + "with drums or a strong dominant chord. Loudness (LUFS) is measured the standard way (ITU-R BS.1770).";
  } catch (e) { info.textContent = `Could not measure this song: ${e.message}`; }
  if (p.dataset.wired) return;
  p.dataset.wired = "1";
  const c = $(".tools-wave", p);
  const timeAt = (e) => { const r = c.getBoundingClientRect(); return ((e.clientX - r.left) / r.width) * (card._tools.m.duration || 0); };
  let drag = null;
  c.addEventListener("pointerdown", (e) => {
    const tt = card._tools;
    const x = timeAt(e);
    drag = Math.abs(x - tt.start) <= Math.abs(x - tt.end) ? "start" : "end";
    c.setPointerCapture(e.pointerId);
    setRange(tt, drag === "start" ? x : tt.start, drag === "end" ? x : tt.end);
  });
  c.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const tt = card._tools;
    const x = timeAt(e);
    setRange(tt, drag === "start" ? x : tt.start, drag === "end" ? x : tt.end);
  });
  c.addEventListener("pointerup", () => { drag = null; });
  ["start", "end"].forEach((n) => p.querySelector(`[name=${n}]`).addEventListener("change", (e) => {
    const tt = card._tools;
    const v = parseT(e.target.value);
    if (Number.isNaN(v)) { drawTools(tt); return; }
    setRange(tt, n === "start" ? v : tt.start, n === "end" ? v : tt.end);
  }));
  ["fade_in", "fade_out"].forEach((n) => p.querySelector(`[name=${n}]`).addEventListener("input", (e) => {
    e.target.nextElementSibling.textContent = `${e.target.value} s`;
    stopToolsAudio();
    drawTools(card._tools);
  }));
  p.querySelector("[name=lufs]").addEventListener("change", () => { stopToolsAudio(); $(".tools-report", p).textContent = ""; });
  p.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-t]");
    if (!b) return;
    const tt = card._tools;
    const what = b.dataset.t;
    if (what === "close") return closeTools(card);
    if (what === "all") return setRange(tt, 0, tt.m.duration);
    if (what === "trim") {
      if (!tt.a) return;
      return setRange(tt, Math.max(0, tt.a.content_start - 0.05), Math.min(tt.m.duration, tt.a.content_end + 0.05));
    }
    if (what === "listen") {
      if (toolsAudio && toolsAudio._btn === b) return stopToolsAudio();
      if (b.dataset.busy) return;  // J8: still being made; a second click started a second player nothing could stop
      stopToolsAudio();
      b.textContent = "Making it…";
      b.dataset.busy = "1";
      try {
        // FLAC 16-bit: lossless, the same size as the song itself (WAV 24-bit was almost three times bigger)
        const r = await api(`/api/library/${tt.m.id}/render`, { json: toolsBody(tt, "flac") });
        toolsReport(tt, r.report);
        if (!player.paused) player.pause();
        toolsAudio = new Audio(r.url);
        toolsAudio._btn = b;
        toolsAudio.addEventListener("ended", stopToolsAudio);
        await toolsAudio.play();
        b.textContent = "■ Stop";
      } catch (err) { b.textContent = "▶ Listen to the result"; showError(err.message); }
      finally { delete b.dataset.busy; }
      return;
    }
    if (what === "export") {
      const exp = (fmt) => async () => {
        try {
          const r = await api(`/api/library/${tt.m.id}/render`, { json: toolsBody(tt, fmt) });
          toolsReport(tt, r.report, true);
          download(`${r.url}?dl=${encodeURIComponent(tt.m.id)}`);
        } catch (err) { showError(err.message); }
      };
      return openMenu(b, [{ label: "WAV (16-bit, like the song)", run: exp("wav") },
        { label: "WAV (24-bit, for music programs)", run: exp("wav24") },
        { label: "FLAC (16-bit, lossless, smaller)", run: exp("flac") }, { label: "MP3 (320 kb/s)", run: exp("mp3") }]);
    }
    if (what === "save") {
      stopToolsAudio();
      b.disabled = true;
      try {
        const n = await api(`/api/library/${tt.m.id}/edit`, { json: toolsBody(tt, "flac") });
        state.fresh.add(n.id);
        closeTools(card);
        await loadLibrary();
      } catch (err) { showError(err.message); }
      b.disabled = false;
    }
  });
}
function closeTools(card) {
  stopToolsAudio();
  $(".tools-panel", card).hidden = true;
  if (card._tools) editingNow.delete(`tools:${card._tools.m.id}`);
  flushLibrary();
}
// UX-review 18 Dec: Esc closed every panel but this one (it stayed open behind Compare)
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || $("dialog[open]")) return;
  const p = $(".tools-panel:not([hidden])");
  if (p && p.closest(".card")) closeTools(p.closest(".card"));
});
// ------------------------------------------------------------------ recipe (M5): every setting back in one click
// The server rebuilds the request that made the song (app/recipe.py), so this form and "More like this" never disagree.
async function useRecipe(m) {
  let r;
  try { r = await api(`/api/library/${m.id}/recipe`); } catch (e) { showError(e.message); return; }
  const b = r.body;
  const lost = [];
  if (r.mode === "cover") {
    await fillCoverRecipe(m, b, lost);
  } else {
    if (cardOfModel(b.profile)) chooseModel(b.profile);
    else lost.push(`the model ${modelLabel(b.profile)} is not installed any more, so the one chosen above is used`);
    if ([...decoderSelect.options].some((o) => o.value === b.decoder && !o.hidden)) decoderSelect.value = b.decoder;
    const form = r.mode === "remix" ? remixForm : createForm;
    const f = form.elements;
    if (r.mode === "remix") {
      setRemixSource(recipeSource(b, (m.remix || {}).source || "", 0, lost));
      f.start.value = b.start ?? "";
      f.end.value = b.end ?? "";
      f.keep.value = b.keep ?? 0.5;
      f.keep.dispatchEvent(new Event("input"));
      if (b.method && [...f.method.options].some((o) => o.value === b.method)) { f.method.value = b.method; syncMorph(); }
      f.source_caption.value = b.source_caption || "";
    } else {
      f.auto_length.checked = !b.duration;
      if (b.duration) f.duration.value = b.duration;
      if (b.duration > Number(f.duration.max)) lost.push(`this model makes at most ${fmtTime(f.duration.max)}, so the length is ${fmtTime(f.duration.max)} instead of ${fmtTime(b.duration)}`);
      f.auto_length.dispatchEvent(new Event("change"));
      f.bpm.value = b.bpm ?? "";
      f.keyscale.value = b.keyscale || "";
      f.use_lm.checked = b.use_lm !== false;
      rewriteWanted = !!b.rewrite_style;
      syncRewrite();
    }
    f.style.value = b.style || "";
    syncPreset(form);
    f.lyrics.value = b.lyrics || "";
    f.instrumental.checked = !!b.instrumental;
    f.lyrics.disabled = !!b.instrumental;
    f.seed.value = b.seed ?? "";
    f.versions.value = String(b.versions || 1);  // after chooseModel: a new kind of model resets Versions
    f.batch.value = 1;
    updateBatchTotal(form);
    const s = soundSelect();
    if (s) {
      const fits = [...s.options].some((o) => o.value === (b.lokr || "") && !o.disabled);
      s.value = fits ? b.lokr || "" : "";
      if (b.lokr && !fits) lost.push(`the sound ${b.lokr} is not there any more or does not fit this model`);
      soundScale().value = b.lokr_scale ?? 1;
      soundScale().dispatchEvent(new Event("input"));
      syncSounds(currentModel());  // the same notes as when the sound is picked by hand, and the trigger word
    } else if (b.lokr) lost.push(`the sound ${b.lokr} is not there any more`);
    showTab(r.mode);
    (r.mode === "remix" ? remixBudget : createBudget)();
  }
  showRecipeNote(r, lost);
}
// Honest about seeds (bouwplan M5): only say "the same again" where it was measured. 16 Dec, the recipe of version 2
// made again on a test copy: ACE-Step Standard Create (2 versions, songwriter on), Standard Remix morph (2 versions) and
// YuE2 Create all identical to the last sample (difference 0.000000). A YuE2 cover was not measured.
// v1.2, 22 Dec: ACE Music v1 Flash Create, seed 77 twice in one process and again in a new process: identical (0.0).
function showRecipeNote(r, lost) {
  const form = { create: createForm, remix: remixForm, cover: coverForm }[r.mode];
  const note = $(".recipe-note", form);
  const b = r.body;
  const n = b.versions || 1;
  let text = `Recipe of “${r.title}” is back in the form.`;
  if (b.seed == null) text += " This song has no seed saved, so it comes out different.";
  else if (lost.length) text += ` Seed ${b.seed}.`;  // something is missing: it cannot come out the same
  else if (r.mode === "cover") text += ` Seed ${b.seed}. Whether a cover comes out the same again with the same seed has not been checked yet.`;
  else text += ` With seed ${b.seed} and ${n} version${n > 1 ? "s" : ""} it makes the same ${n > 1 ? `${n} songs` : "song"} again. Change something, or clear the seed for new ones.`;
  if (lost.length) text += ` Note: ${lost.join("; ")}.`;
  $("span", note).textContent = text;
  note.hidden = false;
}
$$(".recipe-note button").forEach((b) => b.addEventListener("click", () => { b.parentElement.hidden = true; }));
document.addEventListener("submit", (e) => { const n = $(".recipe-note", e.target); if (n) n.hidden = true; }, true);

function remixThis(m) {
  const f = remixForm.elements;
  setRemixSource({ entry_id: m.id, name: m.title, duration: m.duration, peaks: m.peaks });
  f.start.value = "";
  f.end.value = "";
  f.style.value = m.style || "";
  syncPreset(remixForm);
  f.lyrics.value = m.lyrics || "";
  f.instrumental.checked = !!m.instrumental;
  f.lyrics.disabled = !!m.instrumental;
  showTab("remix");
  remixBudget();
}
async function deleteEntry(m) {
  if (!(await askConfirm("Delete this song?", `“${m.title}” goes to the trash. You can put it back under Models & settings › Storage › Trash.`, { ok: "Delete", danger: true }))) return;
  releaseSong(m.id);
  try {
    await api(`/api/library/${m.id}`, { method: "DELETE" });
  } catch (e) {
    showError(`Could not delete “${m.title}”: ${e.message}`);  // used to fail without a word (review 6 Dec)
  }
  await loadLibrary();
}
// Pausing keeps the download open, and while it is open the server holds the file and Windows refuses to move it
// (reproduced 6 Dec). Dropping the source closes the download, so the server lets go of the file.
function releasePlayer() {
  player.pause();
  player.removeAttribute("src");
  player.load();
  state.playing = null;
}
// J4 (final review): Delete only let go of the main player; "Listen to the selection" still held the song open, and
// Windows then refused to move it ("still open in a player, maybe in another tab").
function releaseSong(id) {
  if (state.playing === id) releasePlayer();
  if ((preview.getAttribute("src") || "").includes(`/api/library/${id}/`)) {
    stopPreview();
    preview.removeAttribute("src");
    preview.load();
  }
}
// J10 (final review): downloads went through location.href, so an error left the studio for a page of raw JSON. Now
// the server is asked first; an error is shown here, and only a good answer becomes a download.
async function download(url) {
  try {
    const res = await fetch(url);
    if (!res.ok) {
      let msg = `Error ${res.status}`;
      try { msg = (await res.json()).detail || msg; } catch (_) { /* not JSON */ }
      throw new Error(msg);
    }
    if (res.body) res.body.cancel();  // the file itself comes with the link below (the server has it ready now)
    const a = document.createElement("a");
    a.href = url;
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
  } catch (e) { showError(`The download did not work: ${e.message}`); }
}
$("#lib-search").addEventListener("input", (e) => setFilter("search", e.target.value.trim()));
$("#lib-filters-toggle").addEventListener("click", () => { $("#lib-filters").hidden = !$("#lib-filters").hidden; syncFilterUI(); });
$$("#lib-filters [data-f]").forEach((el) => el.addEventListener("change", () => setFilter(el.dataset.f, el.value.trim())));
$("#lib-clear").addEventListener("click", () => {
  state.filters = {};
  store.set("ace.libfilters", "{}");
  state.collection = "";
  syncFilterUI();
  renderLibrary();
});

// Smart collections (M4a): a set of filters with a name, kept on the server
async function loadCollections() {
  try { state.collections = await api("/api/collections"); } catch (_) { state.collections = []; }
  $("#lib-collection").innerHTML = `<option value="">None</option>` +
    state.collections.map((c) => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join("");
  syncFilterUI();
}
$("#lib-collection").addEventListener("change", (e) => {
  const c = state.collections.find((x) => x.id === e.target.value);
  state.filters = c ? { ...c.filters } : {};
  store.set("ace.libfilters", JSON.stringify(state.filters));
  state.collection = c ? c.id : "";
  if (c) $("#lib-filters").hidden = false;
  fillFilterOptions();
  syncFilterUI();
  renderLibrary();
});
$("#lib-save-collection").addEventListener("click", async () => {
  const now = state.collections.find((x) => x.id === state.collection);
  const name = await askText("Save these filters", now ? now.name : "", { label: "Name (the same name again replaces that saved filter)", ok: "Save" });
  if (!name || !name.trim()) return;
  try {
    const c = await api("/api/collections", { json: { name, filters: state.filters } });
    await loadCollections();
    state.collection = c.id;
    syncFilterUI();
  } catch (e) { showError(e.message); }
});
$("#lib-delete-collection").addEventListener("click", async () => {
  const c = state.collections.find((x) => x.id === state.collection);
  if (!c || !(await askConfirm("Delete this saved filter?", `“${c.name}”: only the saved filter goes, the songs stay.`, { ok: "Delete", danger: true }))) return;
  try { await api(`/api/collections/${c.id}`, { method: "DELETE" }); } catch (e) { showError(e.message); }
  state.collection = "";
  await loadCollections();
});

// ------------------------------------------------------------------ playlists (M4b)
state.playlists = [];
state.playlist = store.get("ace.playlist") || "";  // the playlist shown, "" = all songs
const currentPlaylist = () => state.playlists.find((p) => p.id === state.playlist);
function playlistEntries() {
  const p = currentPlaylist();
  const byId = new Map(state.library.map((m) => [m.id, m]));
  return p ? p.items.map((id) => byId.get(id)).filter(Boolean) : [];
}
async function loadPlaylists() {
  try { state.playlists = await api("/api/playlists"); } catch (_) { state.playlists = []; }
  if (state.playlist && !currentPlaylist()) choosePlaylist("");
  renderLibrary();
}
function choosePlaylist(id) {
  state.playlist = id;
  store.set("ace.playlist", id);
  renderLibrary();
}
const DRAG = "text/x-ace-song";
function renderPlaylists() {
  const bar = $("#playlists");
  bar.innerHTML = "";
  // UX-review 18 Dec: "♥ Favorites" is a chip in this row (it was an on/off button next to the search, with an "All"
  // beside it while "All songs" sat here); a playlist shows all its songs, so choosing one switches Favorites off.
  const fav = !!state.filters.fav;
  const chip = (label, id, count, isFav = false) => {
    const b = document.createElement("button");
    b.type = "button";
    const on = isFav ? !state.playlist && fav : state.playlist === id && !(id === "" && fav);
    b.className = `chip${on ? " active" : ""}`;
    b.textContent = label;
    if (count != null) b.insertAdjacentHTML("beforeend", `<span class="count">${count}</span>`);
    b.addEventListener("click", () => {
      if (state.filters.fav !== isFav || (isFav && state.playlist)) { state.playlist = ""; store.set("ace.playlist", ""); setFilter("fav", isFav); }
      if (!isFav) choosePlaylist(id);
    });
    if (id) {  // drop a song on a playlist = add it
      b.addEventListener("dragover", (e) => { if (e.dataTransfer.types.includes(DRAG)) { e.preventDefault(); b.classList.add("drop"); } });
      b.addEventListener("dragleave", () => b.classList.remove("drop"));
      b.addEventListener("drop", (e) => {
        e.preventDefault();
        b.classList.remove("drop");
        const song = e.dataTransfer.getData(DRAG);
        if (song) addToPlaylist(id, [song]);
      });
    }
    bar.appendChild(b);
  };
  chip("All songs", "", null);
  chip("♥ Favorites", "", state.library.filter((m) => m.favorite).length, true);
  state.playlists.forEach((p) => chip(p.name, p.id, p.items.length));
  const add = document.createElement("button");
  add.type = "button";
  add.className = "chip";
  add.textContent = "+ New playlist";
  add.addEventListener("click", () => newPlaylist());
  bar.appendChild(add);
  const p = currentPlaylist();
  $("#pl-own").hidden = !p;
  if (p) $("#pl-export").href = `/api/playlists/${p.id}/export`;
  $("#pl-play").textContent = p ? "▶ Play playlist" : "▶ Play all";
}
async function newPlaylist(songs = []) {
  const name = await askText("New playlist", "", { label: "Name", ok: "Create" });
  if (!name || !name.trim()) return null;
  try {
    const p = await api("/api/playlists", { json: { name } });
    if (songs.length) await api(`/api/playlists/${p.id}/add`, { json: { entry_ids: songs } });
    await loadPlaylists();
    return p;
  } catch (e) { showError(e.message); return null; }
}
async function addToPlaylist(id, songs) {
  try { await api(`/api/playlists/${id}/add`, { json: { entry_ids: songs } }); } catch (e) { showError(e.message); }
  await loadPlaylists();
}
async function setPlaylistItems(p, items) {
  try { await api(`/api/playlists/${p.id}`, { method: "PATCH", json: { items } }); } catch (e) { showError(e.message); }
  await loadPlaylists();
}
function askPlaylist(m, card) {  // the click route for "Add to playlist" (dragging works too)
  const old = $(".addpl", card);
  if (old) { old.remove(); return; }
  const row = document.createElement("div");
  row.className = "addpl";
  row.innerHTML = `<select><option value="">Choose a playlist…</option>${state.playlists.map((p) =>
    `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("")}<option value="+">+ New playlist…</option></select>`;
  $(".actions", card).after(row);
  $("select", row).addEventListener("change", async (e) => {
    const v = e.target.value;
    row.remove();
    if (v === "+") await newPlaylist([m.id]);
    else if (v) await addToPlaylist(v, [m.id]);
  });
}
function wireDrag(card, m) {
  card.draggable = true;
  card.addEventListener("dragstart", (e) => {
    if (editingNow.size) { e.preventDefault(); return; }
    e.dataTransfer.setData(DRAG, m.id);
    e.dataTransfer.effectAllowed = "copyMove";
    card.classList.add("dragging");
  });
  card.addEventListener("dragend", () => card.classList.remove("dragging"));
  if (!state.playlist) return;
  // inside a playlist: drop on a song = put the dragged song before it
  card.addEventListener("dragover", (e) => { if (e.dataTransfer.types.includes(DRAG)) { e.preventDefault(); card.classList.add("drop-before"); } });
  card.addEventListener("dragleave", () => card.classList.remove("drop-before"));
  card.addEventListener("drop", (e) => {
    e.preventDefault();
    card.classList.remove("drop-before");
    const p = currentPlaylist();
    const song = e.dataTransfer.getData(DRAG);
    if (!p || !song || song === m.id) return;
    const items = p.items.filter((id) => id !== song);
    items.splice(items.indexOf(m.id), 0, song);
    setPlaylistItems(p, items);
  });
}
$("#pl-rename").addEventListener("click", async () => {
  const p = currentPlaylist();
  const name = p && await askText("Rename playlist", p.name, { label: "Name", ok: "Rename" });
  if (!name || !name.trim()) return;
  try { await api(`/api/playlists/${p.id}`, { method: "PATCH", json: { name } }); } catch (e) { showError(e.message); }
  await loadPlaylists();
});
$("#pl-delete").addEventListener("click", async () => {
  const p = currentPlaylist();
  if (!p || !(await askConfirm("Delete this playlist?", `“${p.name}”: the songs stay in the library.`, { ok: "Delete", danger: true }))) return;
  try { await api(`/api/playlists/${p.id}`, { method: "DELETE" }); } catch (e) { showError(e.message); }
  choosePlaylist("");
  await loadPlaylists();
});
$("#pl-export").addEventListener("click", (e) => {
  const p = currentPlaylist();
  if (!p || !p.items.length) { e.preventDefault(); showNote("This playlist is empty."); return; }
  e.currentTarget.textContent = "Export (zip) · converting to MP3…";
  setTimeout(() => { $("#pl-export").textContent = "Export (zip)"; }, 4000);
});

// "Cover this": any song of the library (also an imported one) as the source of a YuE2 cover
function coverThis(m) {
  setCoverSource({ entry_id: m.id, name: m.title, duration: m.duration, peaks: m.peaks });
  coverForm.elements.start.value = "";
  coverForm.elements.end.value = "";
  chooseModel("yue2");
  showTab("cover");
}

// Play all: the songs as they are shown (a playlist in its own order), one after the other
state.playQueue = [];
$("#pl-play").addEventListener("click", () => {
  const list = visibleEntries();
  if (!list.length) return;
  state.playQueue = list.map((m) => m.id);
  if (state.playing) releasePlayer();
  togglePlay(list[0]);
});

// Import your own audio: the button, or drop files anywhere on the library
async function importFiles(files) {
  files = [...files].filter((f) => f.size > 0);
  if (!files.length) return;
  const btn = $("#lib-import");
  btn.disabled = true;
  btn.textContent = `Importing ${files.length} file${files.length > 1 ? "s" : ""}…`;
  try {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    const res = await fetch("/api/library/import", { method: "POST", body: fd, headers: OWN });
    const r = await res.json();
    if (!res.ok) throw new Error(r.detail || "Import failed");
    r.imported.forEach((id) => state.fresh.add(id));
    await loadLibrary();
    if (state.playlist && r.imported.length) await addToPlaylist(state.playlist, r.imported);
    if (r.errors.length) showError(`Not imported:\n${r.errors.join("\n")}`);
  } catch (e) { showError(e.message); } finally {
    btn.disabled = false;
    btn.textContent = "Import audio…";
  }
}
$("#lib-import").addEventListener("click", () => $("#lib-import-input").click());
$("#lib-import-input").addEventListener("change", (e) => { importFiles(e.target.files); e.target.value = ""; });
{
  const panel = $(".panel.lib");
  const isFiles = (e) => e.dataTransfer && e.dataTransfer.types.includes("Files") && !e.dataTransfer.types.includes(DRAG);
  panel.addEventListener("dragover", (e) => { if (isFiles(e)) { e.preventDefault(); panel.classList.add("drop-files"); } });
  panel.addEventListener("dragleave", (e) => { if (e.target === panel) panel.classList.remove("drop-files"); });
  panel.addEventListener("drop", (e) => {
    panel.classList.remove("drop-files");
    if (!isFiles(e)) return;
    e.preventDefault();
    importFiles(e.dataTransfer.files);
  });
}

// ------------------------------------------------------------------ player
const player = $("#player");
player.addEventListener("play", stopPreview);  // the library's player wins from "Listen to the selection"
const progressOf = () => (player.duration ? player.currentTime / player.duration : 0);
function cardOf(id) { return $(`.card[data-id="${id}"]`); }
function togglePlay(m) {
  stopToolsAudio();  // M7: an edit that is being listened to stops when a song is played
  if (state.playing === m.id) {
    if (player.paused) player.play(); else player.pause();
    return;
  }
  const prev = state.playing && cardOf(state.playing);
  if (prev) { prev.classList.remove("playing"); $(".play", prev).textContent = "▶"; const p = state.library.find((x) => x.id === state.playing); if (p) drawWave($(".wave", prev), p.peaks, 0); }
  state.playing = m.id;
  player.src = `/api/library/${m.id}/audio`;
  player.play();
}
function seek(m, e) {
  const rect = e.currentTarget.getBoundingClientRect();
  const frac = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));
  if (state.playing !== m.id) {
    togglePlay(m);
    player.addEventListener("loadedmetadata", () => { player.currentTime = frac * player.duration; }, { once: true });
  } else if (player.duration) {
    player.currentTime = frac * player.duration;
  }
}
function paintPlaying() {
  const card = state.playing && cardOf(state.playing);
  if (!card) return;
  const m = state.library.find((x) => x.id === state.playing);
  card.classList.add("playing");
  $(".play", card).textContent = player.paused ? "▶" : "❚❚";
  $(".play", card).setAttribute("aria-label", `${player.paused ? "Play" : "Pause"} ${(m && m.title) || ""}`);
  if (m) drawWave($(".wave", card), m.peaks, progressOf());
}
["play", "pause", "timeupdate", "ended"].forEach((t) => player.addEventListener(t, paintPlaying));
// Play all (M4b): at the end of a song go on with the next one of the list it was started from
player.addEventListener("ended", () => {
  const i = state.playQueue.indexOf(state.playing);
  const next = i >= 0 ? state.library.find((m) => m.id === state.playQueue[i + 1]) : null;
  if (next) togglePlay(next); else state.playQueue = [];
});
window.addEventListener("resize", () => renderLibrary());

// ------------------------------------------------------------------ the player bar (UX-review 18 Dec)
// Playing only changed the song's own card: once it was scrolled away nothing showed what played or how to stop it.
// Previous / next go through the list it was started from (Play all), else through what the library shows.
const pb = { seeking: false };
player.volume = Math.min(1, Math.max(0, Number(store.get("ace.volume") || 1)));
$("#pb-vol").value = player.volume;
const playingSong = () => state.playing && state.library.find((x) => x.id === state.playing);
const playOrder = () => (state.playQueue.length ? state.playQueue : visibleEntries().map((m) => m.id));
function stepSong(d) {
  const ids = playOrder();
  const m = state.library.find((x) => x.id === ids[ids.indexOf(state.playing) + d]);
  if (m) togglePlay(m);
}
function paintBar() {
  const m = playingSong();
  $("#playbar").hidden = !m;
  if (!m) return;
  $("#pb-play").textContent = player.paused ? "▶" : "❚❚";
  $("#pb-play").setAttribute("aria-label", player.paused ? "Play" : "Pause");
  $("#pb-title").textContent = nameOf(m);
  const dur = player.duration || m.duration || 0;
  $("#pb-time").textContent = `${fmtTime(player.currentTime || 0)} / ${fmtTime(dur)}`;
  if (!pb.seeking) $("#pb-seek").value = dur ? Math.round(((player.currentTime || 0) / dur) * 1000) : 0;
  const ids = playOrder();
  const i = ids.indexOf(m.id);
  $("#pb-prev").disabled = i <= 0;
  $("#pb-next").disabled = i < 0 || i >= ids.length - 1;
}
["play", "pause", "timeupdate", "ended", "loadedmetadata", "emptied"].forEach((t) => player.addEventListener(t, paintBar));
$("#pb-play").addEventListener("click", () => { const m = playingSong(); if (m) togglePlay(m); });
$("#pb-prev").addEventListener("click", () => stepSong(-1));
$("#pb-next").addEventListener("click", () => stepSong(1));
$("#pb-seek").addEventListener("input", (e) => {
  pb.seeking = true;
  if (player.duration) player.currentTime = (Number(e.target.value) / 1000) * player.duration;
});
$("#pb-seek").addEventListener("change", () => { pb.seeking = false; });
$("#pb-vol").addEventListener("input", (e) => {
  player.volume = Number(e.target.value);
  store.set("ace.volume", String(player.volume));
});
$("#pb-title").addEventListener("click", () => {  // to the song's card: a panel in the library's place closes first
  if (!prPanel.hidden) closePrompts();
  if (!hwPanel.hidden) closeHw();
  if (!modelsPanel.hidden) closeModels();
  if (!pjPanel.hidden) closeSide(pjPanel);
  const card = cardOf(state.playing);
  if (card) { card.scrollIntoView({ block: "center", behavior: "smooth" }); return; }
  showNote("This song is not in the list right now (a filter, a playlist or a project hides it).");
});

// ------------------------------------------------------------------ more like this (M5)
// The song's recipe again with new seeds, on its own model or another one that can do the same mode. When they are all
// done, the original and the new ones are chosen to compare (up to 4).
function askMore(m, card) {
  const old = $(".morerow", card);
  if (old) { old.remove(); return; }
  const others = m.mode === "cover" ? [] : models().filter((c) => c.key !== m.profile && ((c.modes || {})[m.mode] || {}).ok);
  const row = document.createElement("div");
  row.className = "addpl morerow";
  row.innerHTML = `Make <select name="count">${[1, 2, 3, 4, 5, 6, 7, 8].map((n) =>
    `<option${n === 3 ? " selected" : ""}>${n}</option>`).join("")}</select> more on
    <select name="profile"><option value="">the same model (${esc(modelLabel(m.profile))})</option>${others.map((c) => {
      const mute = c.backend === "yue2" && m.instrumental;  // YuE2 needs words to sing
      return `<option value="${esc(c.key)}"${mute ? " disabled" : ""}>${esc(c.group === c.label ? c.label : `${c.group} ${c.label}`)}${mute ? " (needs lyrics)" : ""}</option>`;
    }).join("")}</select>
    <button type="button" class="chip">Make</button><button type="button" class="chip" data-cancel>Cancel</button>
    <span class="dim">New seeds, the rest stays the same.</span>`;
  $(".actions", card).after(row);
  $("[data-cancel]", row).addEventListener("click", () => row.remove());
  $("button:not([data-cancel])", row).addEventListener("click", async (e) => {
    e.currentTarget.disabled = true;
    try {
      const r = await api(`/api/library/${m.id}/more`, { json: { count: Number($("[name=count]", row).value),
        profile: $("[name=profile]", row).value || null } });
      state.pendingMore.push({ orig: m.id, jobs: new Set(r.jobs), entries: [] });
      row.remove();
      if (r.note) showNote(r.note);
      pollQueue();
    } catch (err) {
      $(".dim", row).textContent = err.message;
      $(".dim", row).classList.add("bad");
      e.currentTarget.disabled = false;
    }
  });
}
// A job of "More like this" ended (done: its songs; failed or stopped: none). When its whole group has ended, the
// original and the new songs are put in Compare.
function morePart(job, entries) {
  for (const p of state.pendingMore) {
    if (!p.jobs.delete(job.id)) continue;
    p.entries.push(...entries);
    if (p.jobs.size) continue;
    state.pendingMore = state.pendingMore.filter((x) => x !== p);
    if (!p.entries.length) continue;
    const keep = state.library.some((x) => x.id === p.orig) ? [p.orig] : [];
    state.compare = [...keep, ...p.entries].slice(0, CMP_MAX);
    const extra = keep.length + p.entries.length - state.compare.length;
    renderCompareBar(`The new songs are ready next to the original${extra ? ` (the first ${state.compare.length}; ${extra} more in the library)` : ""}.`);
    renderLibrary();
  }
}

// ------------------------------------------------------------------ compare (M5): A/B up to 4, in sync
// All chosen songs play at the same time from the same second; only one is heard. Switching = muting one and unmuting
// the other, so it never stops or jumps. The clock is the song you hear; the others follow it when they drift.
const CMP_MAX = 4;
const LETTERS = "ABCD";
const cmpDialog = $("#compare-dialog");
const cmp = { songs: [], els: [], active: 0, playing: false, longest: null, timer: null };
function toggleCompare(m) {
  const i = state.compare.indexOf(m.id);
  if (i >= 0) state.compare.splice(i, 1);
  else if (state.compare.length >= CMP_MAX) { renderCompareBar(`Up to ${CMP_MAX} songs at a time: take one out first.`); return; }
  else state.compare.push(m.id);
  renderCompareBar();
  renderLibrary();
}
// The little label after a song's name (v1, v2, Remix 50%, …). UX-review 18 Dec: also in Compare, where two versions
// of one song had the same name and A and B could not be told apart.
function badgeOf(m) {
  return m.mode === "remix" ? `Remix ${Math.round((m.remix && m.remix.keep || 0) * 100)}%`
    : m.mode === "cover" ? `Cover v${m.version || 1}` : m.mode === "import" ? "Imported" : m.mode === "edit" ? "Edit"
    : `v${m.version || 1}`;
}
const nameOf = (m) => `${m.title || "Untitled"} (${badgeOf(m)})`;
function renderCompareBar(msg = "") {
  state.compare = state.compare.filter((id) => state.library.some((m) => m.id === id));  // deleted ones drop out
  const songs = state.compare.map((id) => state.library.find((m) => m.id === id));
  $("#compare-bar").hidden = !songs.length;
  $("#cmp-text").textContent = msg || (songs.length === 1 ? `Compare: ${nameOf(songs[0])}. Choose 1 to 3 more songs.`
    : `Compare: ${songs.map((m, i) => `${LETTERS[i]} ${nameOf(m)}`).join(" · ")}`);
  $("#cmp-open").disabled = songs.length < 2;
  $("#cmp-open").textContent = songs.length > 1 ? `Compare ${songs.length}` : "Compare";
}
$("#cmp-clear").addEventListener("click", () => { state.compare = []; renderCompareBar(); renderLibrary(); });

// The song a cover or remix was made from, when it is in the library already: the library song itself, or the imported
// copy of an older upload (its source_sha is the upload's source_id). Only for the menu's label.
function originalOf(m) {
  const s = m.remix || m.cover || m.edit;
  if (!s) return null;
  return state.library.find((x) => x.id === s.entry_id)
    || (s.source_id && state.library.find((x) => x.source_sha === s.source_id)) || null;
}
// The strongest use of Compare: the original and the cover/remix at the same second (a morph keeps the timing exactly,
// YuE2 keeps melody and tempo). One click: straight into the window. The server finds the original; an old upload
// (all covers before 16 Dec) is kept in the library as Imported on the way, once.
async function compareWithOriginal(m) {
  let orig;
  try { orig = await api(`/api/library/${m.id}/original`, { json: {} }); } catch (e) { showError(e.message); return; }
  if (!state.library.some((x) => x.id === orig.id)) {
    state.fresh.add(orig.id);
    await loadLibrary();
  }
  state.compare = [orig.id, m.id];
  renderCompareBar();
  renderLibrary();
  openCompare();
}
// Are these songs versions of one song? Each song gets a few keys; two songs that share a key belong together: the
// same job, one made from the other (More like this, cover, remix), the same source, or the same style and lyrics.
function relationKeys(m) {
  const s = m.remix || m.cover || {};
  return [`id:${m.id}`, m.variant_of && `id:${m.variant_of}`, s.entry_id && `id:${s.entry_id}`, m.batch && `job:${m.batch}`,
    s.source_id && `src:${s.source_id}`, m.source_sha && `src:${m.source_sha}`, m.cover && `score:${m.cover.score_id}`,
    m.mode !== "import" && (m.style || m.lyrics) && `text:${m.style}|${m.lyrics}`].filter(Boolean);
}
function allRelated(songs) {  // every song is a version of at least one of the others
  const keys = songs.map((m) => new Set(relationKeys(m)));
  return keys.every((k, i) => keys.some((o, j) => j !== i && [...k].some((x) => o.has(x))));
}
$("#cmp-open").addEventListener("click", openCompare);
$("#cmp-close").addEventListener("click", () => cmpDialog.close());

const songLength = (i) => cmp.songs[i].duration || cmp.els[i].duration || 0;
function cmpClock() {  // the song you hear, or the longest when that one has ended
  const a = cmp.els[cmp.active];
  return a.currentTime < songLength(cmp.active) - 0.05 ? a : cmp.longest;
}
function openCompare() {
  const songs = state.compare.map((id) => state.library.find((m) => m.id === id)).filter(Boolean);
  if (songs.length < 2) return;
  if (state.playing && !player.paused) player.pause();
  state.playQueue = [];
  cmp.songs = songs;
  cmp.active = 0;
  cmp.playing = false;
  cmp.els = songs.map((m, i) => {
    const a = new Audio(`/api/library/${m.id}/audio`);
    a.preload = "auto";
    a.muted = i !== 0;
    return a;
  });
  const longest = songs.reduce((best, m, i) => ((m.duration || 0) > (songs[best].duration || 0) ? i : best), 0);
  cmp.longest = cmp.els[longest];
  cmp.longest.addEventListener("ended", () => cmpPlay(false));
  renderCompareRows();
  renderDiff();
  $("#cmp-unrelated").hidden = allRelated(songs);  // allowed, but say what the same second means here
  cmpDialog.showModal();
  cmp.timer = setInterval(cmpTick, 100);
  cmpTick();
}
cmpDialog.addEventListener("close", () => {  // Close, Esc: stop and let go of the files (Windows keeps them locked)
  clearInterval(cmp.timer);
  cmp.els.forEach((a) => { a.pause(); a.removeAttribute("src"); a.load(); });
  cmp.els = [];
  cmp.songs = [];
  renderLibrary();
});
function cmpPlay(on) {
  cmp.playing = on;
  const t = cmpClock().currentTime;
  cmp.els.forEach((a, i) => { if (on && t < songLength(i) - 0.05) a.play().catch(() => {}); else a.pause(); });
  if (!on && cmp.longest.ended) cmp.els.forEach((a) => { a.currentTime = 0; });  // at the end: back to the start
  $("#cmp-play").textContent = on ? "❚❚" : "▶";
}
function cmpSeek(t) {
  t = Math.max(0, Math.min(t, Math.max(...cmp.els.map((_, i) => songLength(i))) - 0.1));
  cmp.els.forEach((a, i) => { a.currentTime = Math.min(t, songLength(i)); });
  if (cmp.playing) cmpPlay(true);
  cmpTick();
}
function cmpSwitch(k) {
  if (k < 0 || k >= cmp.els.length || k === cmp.active) return;
  const t = cmpClock().currentTime;
  const b = cmp.els[k];
  if (t < songLength(k) - 0.05) {
    if (Math.abs(b.currentTime - t) > 0.04) b.currentTime = t;
    if (cmp.playing && b.paused) b.play().catch(() => {});
  }
  b.muted = false;
  cmp.els[cmp.active].muted = true;
  cmp.active = k;
  $$(".cmp-row", cmpDialog).forEach((r, i) => r.classList.toggle("active", i === k));
}
function cmpTick() {
  if (!cmp.els.length) return;
  const clock = cmpClock();
  const t = clock.currentTime;
  if (cmp.playing) {  // the muted ones follow the clock; you never hear them being corrected
    cmp.els.forEach((a, i) => {
      if (a === clock) return;
      if (t < songLength(i) - 0.05) {
        if (Math.abs(a.currentTime - t) > 0.12) a.currentTime = t;
        if (a.paused) a.play().catch(() => {});
      } else if (!a.paused) a.pause();
    });
  }
  $("#cmp-time").textContent = `${fmtTime(t)} / ${fmtTime(Math.max(...cmp.songs.map((m) => m.duration || 0)))}`;
  $$(".cmp-row", cmpDialog).forEach((row, i) => {
    drawWave($("canvas", row), cmp.songs[i].peaks, Math.min(1, t / (songLength(i) || 1)));
    $(".cmp-end", row).hidden = t < songLength(i) - 0.05;
  });
}
$("#cmp-play").addEventListener("click", () => cmpPlay(!cmp.playing));
cmpDialog.addEventListener("keydown", (e) => {
  if (e.target.matches("input, select, textarea")) return;
  if (/^[1-4]$/.test(e.key)) { cmpSwitch(Number(e.key) - 1); e.preventDefault(); }
  else if (e.key === " ") { cmpPlay(!cmp.playing); e.preventDefault(); }
  else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
    cmpSeek(cmpClock().currentTime + (e.key === "ArrowLeft" ? -5 : 5));
    e.preventDefault();
  }
});
cmpDialog.addEventListener("keyup", (e) => { if (e.key === " ") e.preventDefault(); });  // no second toggle by a button

function renderCompareRows() {
  const box = $("#cmp-rows");
  box.innerHTML = "";
  const max = Math.max(...cmp.songs.map((m) => m.duration || 0)) || 1;
  cmp.songs.forEach((m, i) => {
    const row = document.createElement("div");
    row.className = `cmp-row${i === cmp.active ? " active" : ""}`;
    row.innerHTML = `<button type="button" class="cmp-key" title="Hear this one (key ${i + 1})">${LETTERS[i]}</button>
      <div class="cmp-body">
        <div class="cmp-top"><span class="title"></span><span class="badge"></span><span class="meta"></span>
          <span class="stars" aria-label="Stars">${[1, 2, 3, 4, 5].map((r) => `<button type="button" data-r="${r}" aria-label="${r} star${r > 1 ? "s" : ""}">★</button>`).join("")}</span>
          <button type="button" class="chip cmp-best" title="Mark this one as a favorite (♥)"></button></div>
        <div class="cmp-wave"><canvas height="48"></canvas><span class="cmp-end" hidden>ended</span></div>
      </div>`;
    $(".title", row).textContent = m.title || "Untitled";
    $(".badge", row).textContent = badgeOf(m);
    $(".meta", row).textContent = [fmtTime(m.duration), modelLabel(m.profile)].filter(Boolean).join(" · ");
    const canvas = $("canvas", row);
    canvas.style.width = `${Math.max(4, ((m.duration || 0) / max) * 100)}%`;  // the same second sits at the same place
    canvas.addEventListener("click", (e) => {
      const rect = canvas.getBoundingClientRect();
      cmpSwitch(i);
      cmpSeek(((e.clientX - rect.left) / rect.width) * songLength(i));
    });
    row.addEventListener("click", (e) => { if (!e.target.closest("button, canvas")) cmpSwitch(i); });
    $(".cmp-key", row).addEventListener("click", () => cmpSwitch(i));
    $$(".stars button", row).forEach((b) => b.addEventListener("click", async () => {
      const r = Number(b.dataset.r);
      await patchEntry(m, { rating: r === m.rating ? 0 : r });
      paintCompareMarks();
    }));
    $(".cmp-best", row).addEventListener("click", async () => { await patchEntry(m, { favorite: !m.favorite }); paintCompareMarks(); });
    box.appendChild(row);
  });
  paintCompareMarks();
}
function paintCompareMarks() {
  $$(".cmp-row", cmpDialog).forEach((row, i) => {
    const m = cmp.songs[i];
    $$(".stars button", row).forEach((b) => b.classList.toggle("on", Number(b.dataset.r) <= (m.rating || 0)));
    const best = $(".cmp-best", row);
    best.textContent = m.favorite ? "♥ Favorite" : "♡ Favorite";
    best.classList.toggle("active", !!m.favorite);
  });
}

// What is different: every setting per song; the ones that differ in a table, the rest in one line.
function settingsOf(m) {
  const lm = m.lm || {};
  const pct = (x) => `${Math.round((x || 0) * 100)}%`;
  const lines = (m.lyrics || "").split("\n").filter((l) => l.trim() && !/^\s*\[.*\]\s*$/.test(l));
  return [
    ["Model", (modelLabel(m.profile) || "—") + (m.decoder && m.decoder !== "official" ? ` + ${m.decoder}` : "")],
    ["Made with", { create: "Create", remix: "Remix", cover: "Cover", import: "Imported" }[m.mode] || m.mode],
    ["Length", fmtTime(m.duration)],
    ["Style", m.style || "—"],
    ["Lyrics", m.instrumental ? "Instrumental" : lines.length ? `“${lines[0].slice(0, 40)}…” (${lines.length} lines)` : "—", m.lyrics || ""],
    ["Seed", m.seed ?? "—"],
    ["BPM", m.bpm || (lm.bpm ? `${lm.bpm} (chosen by AI)` : "—")],
    ["Key", m.keyscale || (lm.keyscale ? `${lm.keyscale} (chosen by AI)` : m.cover && m.cover.key) || "—"],
    ["Songwriter", m.mode === "create" && m.profile !== "yue2" ? (m.use_lm === false ? "off" : "on") : "—"],
    ["Sound", m.lokr ? `${m.lokr} ${pct(m.lokr_scale ?? 1)}` : "—"],
    ["Remix", m.remix ? `${m.remix.source} · keep ${pct(m.remix.keep)} · ${m.remix.method}` : "—"],
    ["Cover", m.cover ? `${m.cover.source} · ${m.cover.keep_chords ? "original chords" : "new chords"}` : "—"],
    ["Made in", m.gen_seconds ? `${Math.round(m.gen_seconds)} s` : "—"],
  ].map(([label, show, key]) => ({ label, show: String(show), key: key ?? String(show) }));
}
function renderDiff() {
  const all = cmp.songs.map(settingsOf);
  const table = $("#cmp-diff");
  table.innerHTML = `<tr><th></th>${cmp.songs.map((m, i) => `<th>${LETTERS[i]} ${esc(nameOf(m))}</th>`).join("")}</tr>`;
  const same = [];
  all[0].forEach((row, k) => {
    const cells = all.map((s) => s[k]);
    if (cells.every((c) => c.key === cells[0].key)) {
      if (row.show !== "—" && row.label !== "Style" && row.label !== "Lyrics") same.push(`${row.label} ${row.show}`);
      else if (row.show !== "—") same.push(`${row.label}: the same`);
      return;
    }
    const tr = document.createElement("tr");
    tr.innerHTML = `<td class="dim">${esc(row.label)}</td>` + cells.map((c) => `<td><div class="clamp" title="${esc(c.show)}">${esc(c.show)}</div></td>`).join("");
    table.appendChild(tr);
  });
  $("#cmp-same").textContent = same.length ? `The same for all: ${same.join(" · ")}` : "";
}

// ------------------------------------------------------------------ prompts (M6a)
// One panel for the three style boxes: Astral Song Lab's 76 genre templates, your own prompts, and the styles of the
// jobs you made (the server keeps that history). Use = into the style box it was opened from; Combine = added to it.
// 17 Dec: the panel takes the place of the library instead of being a window over the whole page, so the form
// on the left stays usable (click in the lyrics to put the cursor where a tag goes). Close = the library comes back.
const prPanel = $("#prompts-panel");
const libPanel = $(".panel.lib");
const pr = { data: null, tab: store.get("ace.promptTab") || "templates", cat: "", target: null, showHidden: false };
const FORM_OF_MODE = { create: createForm, remix: remixForm, cover: coverForm };
const promptsOpen = () => !prPanel.hidden;
// One panel at a time in the library's place: Prompts (M6a), Graphics card (M8a), Models & settings (17 Dec:
// "we hadden prompts en amd paneel al in het rechter kader gezet, mss moeten we dat met model en settings ook maar
// doen"). Close = the library comes back.
function sidePanels() { return [prPanel, hwPanel, modelsPanel, pjPanel]; }  // M10: + Project
function showSide(panel) {
  for (const p of sidePanels()) if (p !== panel) p.hidden = true;
  libPanel.hidden = true;
  panel.hidden = false;
  panel.scrollTop = 0;
  if (window.matchMedia("(max-width: 900px)").matches) panel.scrollIntoView({ block: "start" });  // one column
  syncSideButtons();
}
function closeSide(panel) {
  panel.hidden = true;
  libPanel.hidden = false;
  requestAnimationFrame(redrawWaves);
  syncSideButtons();
}
function syncSideButtons() {  // the header buttons show which panel is open
  $("#hw-chip").classList.toggle("active", !hwPanel.hidden);
  $("#open-models").classList.toggle("active", !modelsPanel.hidden);
  $("#open-project").classList.toggle("active", !pjPanel.hidden);
}
function showPrompts() { showSide(prPanel); }
function closePrompts() { closeSide(prPanel); }
// 17 Dec (feedback: "pas na klikken komt de waveform"): when a job finished while Prompts or the Graphics card panel had
// the library's place, the cards were drawn in a hidden column: width 0, so 300 px stretched over the whole card, until
// a click drew that one again. When the library comes back, every wave is drawn again at its real width.
function redrawWaves() {
  for (const m of state.library) {
    const card = cardOf(m.id);
    if (card) drawWave($(".wave", card), m.peaks, state.playing === m.id ? progressOf() : 0);
  }
}
// Which form the panel works for: the one it was opened from, and when you switch tabs, the new one.
function promptsFor(form) {
  pr.target = form;
  // 6b, presets per model: for YuE2 (Create with YuE2, and Cover) its 13 own presets come first; they start with the
  // language, which YuE2 needs.
  pr.yue = form === coverForm || (form === createForm && currentModel().backend === "yue2");
  pr.cat = pr.yue && pr.tab === "templates" ? YUE_CAT : "";
  $("#pr-for").textContent = `· for ${MODE_NAMES[Object.keys(FORM_OF_MODE).find((m) => FORM_OF_MODE[m] === form)] || ""}`;
}
document.addEventListener("ace:tab", (e) => {
  if (!promptsOpen() || !FORM_OF_MODE[e.detail] || FORM_OF_MODE[e.detail] === pr.target) return;
  promptsFor(FORM_OF_MODE[e.detail]);
  renderPrompts();
});
prPanel.addEventListener("keydown", (e) => { if (e.key === "Escape") closePrompts(); });
const MODE_NAMES = { create: "Create", remix: "Remix", cover: "Cover" };
const sameStyle = (a, b) => (a || "").replace(/\s+/g, " ").trim().toLowerCase() === (b || "").replace(/\s+/g, " ").trim().toLowerCase();
const firstWords = (s) => (s || "").split(/\s+/).slice(0, 5).join(" ").replace(/,$/, "");

async function reloadPrompts() {
  try { pr.data = await api("/api/prompts"); } catch (e) { showError(e.message); return false; }
  fillPresets();  // a saved, edited, deleted or hidden style changes the preset lists too
  renderPrompts();
  return true;
}
async function openPrompts(form, tab) {
  if (tab) { pr.tab = tab; store.set("ace.promptTab", tab); }
  promptsFor(form);
  $("#pr-search").value = "";
  if (!(await reloadPrompts())) return;
  showPrompts();
  $("#pr-search").focus({ preventScroll: true });
}
$$("[data-prompts]").forEach((b) => b.addEventListener("click", () => openPrompts(b.closest("form"))));
$("#pr-close").addEventListener("click", closePrompts);
const YUE_CAT = "YuE2 presets";
// [data-pr]: the Graphics card panel's tabs (Now, Benchmark) share the .pr-tabs look. Without it, clicking Benchmark
// set the Prompts tab to "undefined" and no tab was lit any more (UX-review 18 Dec).
$$(".pr-tabs .chip[data-pr]").forEach((b) => b.addEventListener("click", () => {
  pr.tab = b.dataset.pr;
  pr.cat = pr.yue && pr.tab === "templates" ? YUE_CAT : "";
  store.set("ace.promptTab", pr.tab);
  renderPrompts();
}));
$("#pr-search").addEventListener("input", renderPrompts);

function useStyle(style) {
  const form = pr.target;
  const ta = form.elements.style;
  const now = ta.value.trim().replace(/,\s*$/, "");
  ta.value = $("#pr-combine").checked && now ? `${now}, ${style}` : style;
  closePrompts();
  if (form !== coverForm) syncTrigger();  // a style from History may hold the trigger word: it is in front already
  if (form === createForm) createBudget();
  else if (form === remixForm) remixBudget();
  syncPreset(form);
  ta.focus();
}
function renderPrompts() {
  const d = pr.data;
  if (!d) return;
  if (!$(`.pr-tabs .chip[data-pr="${pr.tab}"]`)) pr.tab = "templates";  // an old broken value from before the fix
  $$(".pr-tabs .chip[data-pr]").forEach((b) => b.classList.toggle("active", b.dataset.pr === pr.tab));
  $("#pr-saved-tools").hidden = pr.tab !== "saved";
  const words = $("#pr-search").value.toLowerCase().split(/\s+/).filter(Boolean);
  const hit = (...xs) => { const hay = xs.join(" ").toLowerCase(); return words.every((w) => hay.includes(w)); };
  let items = [];
  let chips = [];
  let nHidden = 0;
  if (pr.tab === "instruments" || pr.tab === "tags") return renderParts(words);
  if (pr.tab === "templates") {
    const presets = pr.yue ? coverPresets().map((p) => ({ id: p.id, category: YUE_CAT, genre: p.label, name: "", style: p.style })) : [];
    const all = [...presets, ...d.templates];
    chips = ["", ...new Set(all.map((t) => t.category))];
    // the preset list (17 Dec): Hide takes a built-in style out of it; hidden ones only show with "Hidden (n)" on
    const hidden = new Set(d.hidden || []);
    nHidden = all.filter((t) => hidden.has(t.id)).length;
    if (!nHidden) pr.showHidden = false;
    items = all.filter((t) => (!pr.cat || t.category === pr.cat) && (pr.showHidden || !hidden.has(t.id)) && hit(t.genre, t.name, t.style, t.category))
      .map((t) => ({ kind: "template", title: t.name ? `${t.genre} · ${t.name}` : t.genre, sub: t.category, style: t.style, t, hidden: hidden.has(t.id) }));
    $("#pr-hint").textContent = `${items.length} of ${all.length} genre styles${nHidden ? `, ${nHidden} hidden` : ""}. Use puts one in the style box; with Combine on, it is added to what is there.`
      + " Hide takes a template out of the preset list above the style box; your own prompts are in that list too."
      + (pr.yue ? " YuE2 wants the language first (English or Mandarin): its own styles have it, the genre styles (from Astral Song Lab) do not." : " The genre styles come from Astral Song Lab.");
  } else if (pr.tab === "saved") {
    chips = ["", "♥", ...[...new Set(d.saved.map((p) => p.category).filter(Boolean))].sort((a, b) => a.localeCompare(b))];
    items = d.saved.filter((p) => (!pr.cat || (pr.cat === "♥" ? p.favorite : p.category === pr.cat)) && hit(p.name, p.style, p.category))
      .map((p) => ({ kind: "saved", title: p.name, sub: p.category, style: p.style, p }));
    $("#pr-hint").textContent = d.saved.length ? `${items.length} of ${d.saved.length} prompts. Export makes a file you can import again, here or on another PC.`
      : "Nothing saved yet. Press “Save this style” under a style box, or Save on a genre template or in History.";
  } else {
    items = d.history.filter((h) => hit(h.style, h.mode, modelLabel(h.profile)))
      .map((h) => ({ kind: "history", title: "", style: h.style, h,
        sub: [MODE_NAMES[h.mode] || h.mode, modelLabel(h.profile), `${h.count}×`, `last ${(h.last_used || "").replace("T", " ").slice(0, 16)}`].filter(Boolean).join(" · ") }));
    $("#pr-hint").textContent = d.history.length ? "Every style that went into a job, the last one first. The same style twice counts up instead of standing there twice."
      : "Nothing here yet: every style you make something with comes here by itself.";
  }
  const catBox = $("#pr-cats");
  catBox.innerHTML = "";
  chips.forEach((c) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `chip${pr.cat === c ? " active" : ""}`;
    b.textContent = c === "" ? "All" : c === "♥" ? "♥ Favorites" : c;
    b.addEventListener("click", () => { pr.cat = c; renderPrompts(); });
    catBox.appendChild(b);
  });
  if (nHidden) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `chip pr-hidden-chip${pr.showHidden ? " active" : ""}`;
    b.textContent = `Hidden (${nHidden})`;
    b.title = "Show the styles you took out of the style list, to put them back";
    b.addEventListener("click", () => { pr.showHidden = !pr.showHidden; renderPrompts(); });
    catBox.appendChild(b);
    if (pr.showHidden) {
      const all = document.createElement("button");
      all.type = "button";
      all.className = "chip";
      all.textContent = "Put all back";
      all.addEventListener("click", () => prCall("/api/presets/hidden", { method: "DELETE" }));
      catBox.appendChild(all);
    }
  }
  const list = $("#pr-list");
  list.innerHTML = "";
  for (const it of items) {
    const row = document.createElement("div");
    row.className = `pr-item${it.hidden ? " pr-hidden" : ""}`;
    row.innerHTML = `<div class="pr-head"><strong></strong><span class="dim"></span><span class="pr-actions"></span></div><div class="pr-style"></div>`;
    $("strong", row).textContent = it.title;
    $(".dim", row).textContent = it.sub || "";
    $(".pr-style", row).textContent = it.style;
    const acts = $(".pr-actions", row);
    const btn = (label, fn, cls = "chip") => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = cls;
      b.textContent = label;
      b.addEventListener("click", fn);
      acts.appendChild(b);
      return b;
    };
    btn("Use", () => useStyle(it.style), "chip active");
    if (it.kind === "saved") {
      btn(it.p.favorite ? "♥" : "♡", () => prPatch(it.p, { favorite: !it.p.favorite })).title = "Favorite";
      btn("Edit", () => prEdit(it.p));
      btn("Delete", () => prDelete(it.p), "chip danger");
    } else {
      const saved = d.saved.some((p) => sameStyle(p.style, it.style));
      const b = btn(saved ? "✓ Saved" : "Save", () => prSaveFrom(it));
      b.disabled = saved;
      b.title = saved ? "Already in My styles" : "Keep it in My styles";
      if (it.kind === "history") btn("Remove", () => prForget(it.h), "chip danger").title = "Take it out of the history";
      if (it.kind === "template") {
        const h = btn(it.hidden ? "Put back" : "Hide", () => prCall("/api/presets/hidden", { json: { id: it.t.id, hidden: !it.hidden } }));
        h.title = it.hidden ? "Put it back in the preset list above the style box" : "Take it out of the preset list above the style box";
      }
    }
    list.appendChild(row);
  }
}
// 6b: Astral Song Lab's instruments (added to the end of the style) and lyrics tags (put in the lyrics where the cursor
// is). The panel stays open, so several can be added.
function renderParts(words) {
  const groups = pr.tab === "instruments" ? pr.data.instruments : pr.data.tags;
  const catBox = $("#pr-cats");
  catBox.innerHTML = "";
  ["", ...Object.keys(groups)].forEach((c) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `chip${pr.cat === c ? " active" : ""}`;
    b.textContent = c || "All";
    b.addEventListener("click", () => { pr.cat = c; renderPrompts(); });
    catBox.appendChild(b);
  });
  const list = $("#pr-list");
  list.innerHTML = "";
  const form = pr.target;
  if (pr.tab === "tags" && form === coverForm) {
    $("#pr-hint").textContent = "The lyrics of a cover follow the parts of the song: use “Fit lyrics to the song” in the Cover form instead.";
    return;
  }
  $("#pr-hint").textContent = pr.tab === "instruments"
    ? "Click to add an instrument to the end of the style. The list stays open, so you can add several. ✓ = already in the style."
    : "Click in the lyrics on the left to put the cursor, then click a tag here: it goes where the cursor is. "
      + "Section tags like [Verse] and [Chorus] shape the song. "
      + "The other tags come from Suno: whether ACE-Step or YuE2 follow them has not been measured.";
  const inStyle = () => new Set(form.elements.style.value.split(",").map((t) => t.trim().toLowerCase()));
  for (const [cat, items] of Object.entries(groups)) {
    if (pr.cat && pr.cat !== cat) continue;
    const shown = items.filter((x) => words.every((w) => `${x} ${cat}`.toLowerCase().includes(w)));
    if (!shown.length) continue;
    const group = document.createElement("div");
    group.className = "pr-group";
    group.innerHTML = `<div class="mgroup"></div><div class="pr-chips"></div>`;
    $(".mgroup", group).textContent = cat;
    for (const x of shown) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip";
      const mark = () => { const on = pr.tab === "instruments" && inStyle().has(x.toLowerCase()); b.classList.toggle("added", on); b.textContent = on ? `✓ ${x}` : x; };
      mark();
      b.addEventListener("click", () => {
        if (pr.tab === "instruments") {
          if (inStyle().has(x.toLowerCase())) return;
          const now = form.elements.style.value.trim().replace(/,\s*$/, "");
          form.elements.style.value = now ? `${now}, ${x}` : x;
          if (form === createForm) createBudget(); else if (form === remixForm) remixBudget();
          syncPreset(form);
          mark();
        } else insertTag(form.elements.lyrics, x);
      });
      $(".pr-chips", group).appendChild(b);
    }
    list.appendChild(group);
  }
}
function insertTag(ta, tag) {
  const at = ta.selectionStart ?? ta.value.length;
  const before = ta.value.slice(0, at);
  const after = ta.value.slice(at);
  const lead = before && !before.endsWith("\n") ? "\n" : "";
  // cursor at the end of a line: the line break is already there (17 Dec: gave an empty line under the tag)
  const trail = after.startsWith("\n") ? "" : "\n";
  ta.value = `${before}${lead}${tag}${trail}${after}`;
  const pos = before.length + lead.length + tag.length + 1;
  ta.setSelectionRange(pos, pos);  // the next tag goes after this one
}
async function prCall(path, opts) {
  try { await api(path, opts); } catch (e) { showError(e.message); }
  await reloadPrompts();
}
async function prSaveFrom(it) {
  const name = await askText("Save to My styles", it.t ? (it.t.name ? `${it.t.genre} · ${it.t.name}` : it.t.genre) : firstWords(it.style),
    { label: "Name", ok: "Save" });
  if (name === null) return;
  return prCall("/api/prompts", { json: { name, style: it.style, category: it.t ? it.t.category : "" } });
}
const prPatch = (p, changes) => prCall(`/api/prompts/${p.id}`, { method: "PATCH", json: changes });
// one window with both fields (it was two browser boxes in a row)
async function prEdit(p) {
  const r = await openAsk({ title: "Edit prompt", ok: "Save", fields: [{ name: "name", label: "Name", value: p.name, required: true },
    { name: "category", label: "Category (empty = none)", value: p.category || "" }] });
  if (!r) return;
  return prPatch(p, { name: r.name, category: r.category });
}
async function prDelete(p) {
  if (!(await askConfirm("Delete this prompt?", `“${p.name}”`, { ok: "Delete", danger: true }))) return;
  return prCall(`/api/prompts/${p.id}`, { method: "DELETE" });
}
const prForget = (h) => prCall(`/api/prompts/history/${h.id}`, { method: "DELETE" });
$("#pr-import").addEventListener("click", () => $("#pr-import-input").click());
$("#pr-import-input").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  let items;
  try {
    const data = JSON.parse(await file.text());
    items = Array.isArray(data) ? data : data.prompts;
    if (!Array.isArray(items)) throw new Error("no list of prompts in it");
  } catch (err) { showError(`Could not read ${file.name}: ${err.message}`); return; }
  try {
    const r = await api("/api/prompts/import", { json: { items } });
    showNote(`${r.added} prompt${r.added === 1 ? "" : "s"} added${r.skipped ? `, ${r.skipped} skipped (already there or empty)` : ""}.`);
  } catch (err) { showError(err.message); }
  await reloadPrompts();
});
// ------------------------------------------------------------------ Clean up (M6b)
// Astral Song Lab's cleanupStyle, adapted for this studio. Seen in the 6a test: goa + dubstep with Combine gave two BPMs
// plus "no lyrics" and "no vocals". It only removes what clashes or repeats, and says exactly what it took out.
const NEG = /^(?:no|without|avoid)\s+(.+)$/i;
const NEG_CLASHES = {  // "no X" clashes with any of these words elsewhere in the style (Astral Song Lab's list)
  drums: ["drums", "drum", "percussion", "beat", "beats", "amen", "break", "808"],
  percussion: ["drums", "drum", "percussion", "beat", "beats", "amen", "break", "808"],
  vocals: ["vocal", "vocals", "singing", "choir", "chops", "sung", "sing", "spoken", "whispered", "male", "female", "autotuned", "falsetto"],
  lyrics: ["vocal", "vocals", "singing", "choir", "sung", "sing", "spoken", "lyrics", "whispered", "male", "female"],
  melody: ["melody", "melodic", "melodies", "lead", "hook"],
  synth: ["synth", "synths", "synthesizer", "supersaw", "303", "808", "moog", "juno"],
  bass: ["bass", "sub", "808", "reese"],
  guitar: ["guitar", "strum", "riff"],
};
const BPM_TOKEN = /^(\d{2,3})\s*bpm$/i;
// mode: create = a BPM in the text goes to the BPM field (ACE-Step and YuE2 both read that field); cover = the song's
// own tempo is added by the studio, so a BPM in the text goes; remix = no BPM field, the first one stays.
function cleanStyle(text, mode, bpmField) {
  let tokens = text.split(",").map((t) => t.trim()).filter(Boolean);
  const removed = [];
  let bpm = null;
  const seen = new Set();
  tokens = tokens.filter((t) => {
    const k = t.toLowerCase();
    if (seen.has(k)) { removed.push(`“${t}” (twice)`); return false; }
    seen.add(k);
    return true;
  });
  const positive = new Set();
  tokens.forEach((t) => { if (!NEG.test(t)) t.toLowerCase().split(/[\s-]+/).forEach((w) => positive.add(w)); });
  tokens = tokens.filter((t) => {
    const m = t.match(NEG);
    if (!m) return true;
    const target = m[1].trim().toLowerCase();
    const hit = (NEG_CLASHES[target] || target.split(/[\s-]+/)).find((w) => positive.has(w));
    if (!hit) return true;
    removed.push(`“${t}” (the style also asks for “${hit}”)`);
    return false;
  });
  let firstBpm = true;
  tokens = tokens.filter((t) => {
    const m = t.match(BPM_TOKEN);
    if (!m) return true;
    if (mode === "cover") { removed.push(`“${t}” (a cover keeps the song's own tempo)`); return false; }
    if (!firstBpm) { removed.push(`“${t}” (a second BPM)`); return false; }
    firstBpm = false;
    if (mode !== "create") return true;
    if (bpmField == null) { bpm = Number(m[1]); return false; }
    if (bpmField !== Number(m[1])) removed.push(`“${t}” (the BPM field says ${bpmField})`);
    return false;
  });
  // Two voices that say who sings (a male vocal and a female vocal): the first one stays, as Astral Song Lab did.
  let voice = false;
  tokens = tokens.filter((t) => {
    if (NEG.test(t) || !/\b(male|female|man|woman|boy|girl)\b/i.test(t) || !/\bvocals?\b/i.test(t)) return true;
    if (!voice) { voice = true; return true; }
    removed.push(`“${t}” (a second singing voice)`);
    return false;
  });
  return { style: tokens.join(", "), removed, bpm };
}
$$("[data-cleanup]").forEach((b) => b.addEventListener("click", () => {
  const form = b.closest("form");
  const mode = form === createForm ? "create" : form === remixForm ? "remix" : "cover";
  const before = { style: form.elements.style.value, bpm: mode === "create" ? form.elements.bpm.value : null };
  const r = cleanStyle(before.style, mode, mode === "create" ? num(form.elements.bpm) : null);
  form.elements.style.value = r.style;
  if (r.bpm != null) form.elements.bpm.value = r.bpm;
  const said = [...r.removed.length ? [`Removed ${r.removed.join(", ")}`] : [],
    ...r.bpm != null ? [`${r.bpm} BPM moved to the BPM field`] : []];
  const note = $(".cleanup-note", form);
  note.textContent = said.length ? `${said.join(". ")}. ` : "Nothing to clean up.";
  if (said.length) {  // a duet with a male AND a female voice is a choice, not a clash: one click puts it all back
    const undo = document.createElement("button");
    undo.type = "button";
    undo.className = "linkish";
    undo.textContent = "Undo";
    undo.addEventListener("click", () => {
      form.elements.style.value = before.style;
      if (before.bpm != null) form.elements.bpm.value = before.bpm;
      note.textContent = "";
      if (form === createForm) createBudget(); else if (form === remixForm) remixBudget();
      syncPreset(form);
    });
    note.appendChild(undo);
  }
  if (form === createForm) createBudget(); else if (form === remixForm) remixBudget();
  syncPreset(form);
}));
// the note is about the style as it was then: gone once the style is typed in again; the preset list follows the text
document.addEventListener("input", (e) => {
  if (e.target.name !== "style" || !e.target.form) return;
  const n = $(".cleanup-note", e.target.form);
  if (n) n.textContent = "";
  if (e.target.form.elements.preset) syncPreset(e.target.form);
});

// "Save this style" under each style box
$$("[data-save-style]").forEach((b) => b.addEventListener("click", async () => {
  const form = b.closest("form");
  const err = $("[data-error]", form);
  const style = form.elements.style.value.trim();
  if (!style) { err.textContent = "Write a style first."; return; }
  const name = await askText("Save this style", firstWords(style), { label: "Name (it goes into My styles)", ok: "Save" });
  if (name === null) return;
  try {
    await api("/api/prompts", { json: { name, style } });
    b.textContent = "Saved ✓";
    setTimeout(() => { b.textContent = "Save this style"; }, 2000);
  } catch (e) { err.textContent = e.message; return; }
  await loadPresetData();  // it is in the preset list now, under My prompts, and the list shows it
}));

// ------------------------------------------------------------------ Models & settings (M3)
// 17 Dec: a panel in the library's place, no longer a window over the page (showSide / closeSide).
const modelsPanel = $("#models-panel");
// U1 (1.2.1): "Needed first" read as needed for everything, while Flash installs without it
const GROUPS = { starter: "Needed first for ACE-Step", music: "Music models", training: "For training your own sound",
  songwriter: "Songwriters", decoder: "Decoders" };
const PATH_LABELS = { ace_root: "ACE-Step 1.5 folder", yue_home: "YuE2 folder", models_root: "Models folder",
  loras_dir: "Own sounds folder", library: "Library (your songs)" };
let modelsPolling = false;
// one decimal, ".0" left out: the button said "Download (10 GB)" under a notice that said 10.1 GB (review 18 Dec)
const gb = (x) => `${Number(x || 0).toFixed(1).replace(/\.0$/, "")} GB`;

// UX-review 18 Dec: four tabs instead of one long scroll; the last one is remembered, a fresh install opens Models
function modelsTab(tab) {
  const t = ["models", "sounds", "storage", "settings"].includes(tab) ? tab : "models";
  store.set("ace.modelsTab", t);
  $$("#models-panel section[data-mt]").forEach((sec) => { sec.hidden = sec.dataset.mt !== t; });
  $$(".mp-tabs .chip").forEach((b) => b.classList.toggle("active", b.dataset.mt === t));
  modelsPanel.scrollTop = 0;
}
$$(".mp-tabs .chip").forEach((b) => b.addEventListener("click", () => modelsTab(b.dataset.mt)));
function openModels(intro = "", tab = "") {
  $("#models-intro").hidden = !intro;
  $("#models-intro").textContent = intro;
  modelsTab(tab || (intro ? "models" : store.get("ace.modelsTab")));
  if (modelsPanel.hidden) showSide(modelsPanel);
  loadSystem();
  loadPaths();
  pollModels();
  loadStorage();
}

// ------------------------------------------------------------------ storage (M9a)
// Songs, MP3 copies, trash, uploads, melody readings, models and free space, plus songs that are the very same audio.
// Every removal asks first and says how much; only the trash can be undone ("Put back").
const fmtBytes = (b) => (b == null ? "–" : b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : b >= 1e6 ? `${Math.round(b / 1e6)} MB`
  : `${Math.max(1, Math.round(b / 1e3))} KB`);
const fmtDay = (iso) => (iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : "");
let storageData = null;

async function loadStorage() {
  try { storageData = await api("/api/storage"); } catch (e) { $("#st-msg").textContent = e.message; return; }
  renderStorage();
}
async function storageAction(path, ask, done) {
  if (ask && !(await askConfirm("Are you sure?", ask, { ok: "Yes", danger: true }))) return;
  try {
    const r = await api(path, { json: {} });
    $("#st-msg").textContent = done(r);
  } catch (e) { $("#st-msg").textContent = e.message; }
  await loadStorage();
}
function renderStorage() {
  const s = storageData;
  const t = $("#st-rows");
  t.innerHTML = "";
  const row = (label, text, ...buttons) => {
    const tr = document.createElement("tr");
    tr.innerHTML = "<th></th><td><span></span></td>";
    $("th", tr).textContent = label;
    $("span", tr).textContent = text;
    for (const [name, fn, cls] of buttons) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = `chip ${cls || ""}`;
      b.textContent = name;
      b.addEventListener("click", fn);
      $("td", tr).append(" ", b);
    }
    t.appendChild(tr);
  };
  row("Songs", `${s.songs.count} · ${fmtBytes(s.songs.bytes)}`);
  const copies = (n) => `${n} MP3 ${n === 1 ? "copy" : "copies"}`;
  row("MP3 copies", s.mp3.count ? `${s.mp3.count} · ${fmtBytes(s.mp3.bytes)} · made again when you download MP3` : "none",
    ...(s.mp3.count ? [["Remove", () => storageAction("/api/storage/mp3/remove",
      `Remove ${copies(s.mp3.count)} (${fmtBytes(s.mp3.bytes)})? The songs stay; an MP3 is made again when you download one.`,
      (r) => `Removed ${copies(r.files)}, ${fmtBytes(r.bytes)} free.`)]] : []));
  const trashOpen = !$("#st-trash").hidden;
  row("Trash", s.trash.count ? `${s.trash.count} ${s.trash.count === 1 ? "song" : "songs"} · ${fmtBytes(s.trash.bytes)}` : "empty",
    ...(s.trash.count ? [[trashOpen ? "Hide" : "Show", () => { $("#st-trash").hidden = !$("#st-trash").hidden; renderStorage(); }],
      ["Empty trash", () => storageAction("/api/storage/trash/empty",
        `Delete ${s.trash.count} songs in the trash (${fmtBytes(s.trash.bytes)}) for good? This can not be undone.`,
        (r) => `Deleted ${r.songs} songs for good, ${fmtBytes(r.bytes)} free.` +
          (r.left ? ` ${r.left} could not be removed (still open?).` : "")), "danger"]] : []));
  const u = s.uploads;
  row("Uploads", u.count ? `${u.count} · ${fmtBytes(u.bytes)} · ${u.used} used by a song (Remix or Cover)` : "none",
    ...(u.unused_bytes ? [[`Remove unused (${fmtBytes(u.unused_bytes)})`, () => storageAction("/api/storage/uploads/clean",
      `Remove ${u.unused} uploads that no song points to, and trimmed copies (${fmtBytes(u.unused_bytes)})? ` +
      "Your own files on the PC are not touched; these are the studio's copies.",
      (r) => `Removed ${r.uploads} uploads (${r.files} files), ${fmtBytes(r.bytes)} free.`)]] : []));
  row("Melody readings (Cover)", `${fmtBytes(s.scores.bytes)} · kept so a song is read only once for Cover`);
  if (s.models) row("Models", `${fmtBytes(s.models.bytes)} in ${s.models.path}`);
  for (const f of s.free) row(`Free on ${f.drive}`, fmtBytes(f.bytes));
  // trash list
  const tl = $("#st-trash-list");
  tl.innerHTML = "";
  for (const it of s.trash.items) {
    const li = document.createElement("li");
    li.innerHTML = `<span class="st-what"></span> <button type="button" class="chip">Put back</button>`;
    $(".st-what", li).textContent = [it.title, MODE_NAMES[it.mode] || it.mode, it.duration ? fmtTime(it.duration) : "",
      it.deleted ? `deleted ${fmtDay(it.deleted)}` : it.created ? `made ${fmtDay(it.created)}` : "", fmtBytes(it.bytes)]
      .filter(Boolean).join(" · ");
    $("button", li).addEventListener("click", async () => {
      await storageAction(`/api/storage/trash/${encodeURIComponent(it.name)}/restore`, null,
        () => `"${it.title}" is back in the library.`);
      loadLibrary();
    });
    tl.appendChild(li);
  }
  if (!s.trash.count) $("#st-trash").hidden = true;
  // duplicates
  const dl = $("#st-dupe-list");
  dl.innerHTML = "";
  $("#st-dupes").hidden = !s.duplicates.length;
  for (const group of s.duplicates) {
    group.forEach((e, i) => {
      const li = document.createElement("li");
      li.className = i ? "st-copy" : "st-first";
      li.innerHTML = `<span class="st-what"></span>`;
      $(".st-what", li).textContent = `${e.title} · ${MODE_NAMES[e.mode] || e.mode || ""} · made ${fmtDay(e.created)} ` +
        `${e.created ? e.created.slice(11, 16) : ""}`;
      if (i) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "chip";
        b.textContent = "Delete this copy";
        b.addEventListener("click", async () => {
          releaseSong(e.id);
          try { await api(`/api/library/${e.id}`, { method: "DELETE" }); } catch (err) { $("#st-msg").textContent = err.message; return; }
          $("#st-msg").textContent = `"${e.title}" moved to the trash.`;
          await loadLibrary();
          loadStorage();
        });
        li.append(" ", b);
      }
      dl.appendChild(li);
    });
  }
}
function closeModels() { closeSide(modelsPanel); }
$("#open-models").addEventListener("click", () => (modelsPanel.hidden ? openModels() : closeModels()));
$("#close-models").addEventListener("click", closeModels);
modelsPanel.addEventListener("keydown", (e) => {  // Esc closes, like the window did (but not from inside a path field)
  if (e.key === "Escape" && !e.target.closest("input, select, textarea")) closeModels();
});
$("#refresh-loras").addEventListener("click", async () => { await pollModels(true); await refreshStatus(); fillLokr(); syncModel(); });

async function loadSystem() {
  try {
    const rows = await api("/api/system");
    $("#system-rows").innerHTML = "";
    for (const r of rows) {
      const li = document.createElement("li");
      const cls = r.ok === true ? "ok" : r.ok === false ? "bad" : "warn";
      li.innerHTML = `<span class="mark ${cls}">${r.ok === true ? "✓" : r.ok === false ? "✗" : "!"}</span><strong></strong> <span class="dim"></span>`;
      $("strong", li).textContent = r.name;
      $(".dim", li).textContent = r.detail;
      if (r.fix) { const f = document.createElement("span"); f.className = "fix"; f.textContent = r.fix; li.appendChild(f); }
      $("#system-rows").appendChild(li);
    }
    const bad = rows.filter((r) => r.ok === false).length, warn = rows.filter((r) => r.ok !== true && r.ok !== false).length;
    $("#pc-sum").textContent = bad ? `${bad} problem${bad > 1 ? "s" : ""}: see below` : warn ? `all needed parts work · ${warn} note${warn > 1 ? "s" : ""}` : "all fine";
    if (bad) $("#pc-checks").open = true;  // S6: folded away, unless something is wrong
  } catch (e) { $("#system-rows").innerHTML = `<li class="dim">${esc(e.message)}</li>`; $("#pc-checks").open = true; }
}

function modelRow(m, starterOk) {
  const row = document.createElement("div");
  row.className = "mrow";
  row.innerHTML = `<div class="mname"></div><div class="mwhat"></div><div class="mfacts"></div><div class="mside"></div>`;
  $(".mname", row).textContent = m.label;
  $(".mwhat", row).textContent = m.what;
  $(".mfacts", row).textContent = [`${gb(m.size_gb)} download`, m.vram && `video memory ${m.vram}`, `license ${m.license.toUpperCase()}`]
    .filter(Boolean).join(" · ");
  const side = $(".mside", row);
  const d = m.download;
  const btn = (label, fn, cls = "chip") => { const b = document.createElement("button"); b.type = "button"; b.className = cls; b.textContent = label; b.addEventListener("click", fn); side.appendChild(b); return b; };
  const state = (text, cls = "") => { const s = document.createElement("div"); s.className = `mstate ${cls}`; s.textContent = text; side.appendChild(s); };
  if (d && d.state === "running") {
    side.insertAdjacentHTML("beforeend", `<div class="bar"><div style="width:${Math.round(d.progress * 100)}%"></div></div>`);
    state(`${d.done_gb} of ${d.total_gb} GB${d.mb_s ? ` · ${d.mb_s} MB/s` : ""}${d.eta ? ` · about ${fmtTime(d.eta)} left` : ""}`);
    const b = btn(d.stopping ? "Stopping…" : "Stop", () => modelAction(m.key, "stop"), "chip danger");
    b.disabled = d.stopping;
  } else if (m.installed) {
    state(`✓ Installed${m.disk_gb ? ` · ${gb(m.disk_gb)} on disk` : ""}`, "ok");
  } else {
    if (d && d.state === "error") state(d.error, "bad");
    if (m.broken_off) state(d && d.state === "stopped" ? "Stopped. What came in is kept." : "A download of this stopped halfway.");
    const needsStarter = m.group !== "starter" && !starterOk;
    if (needsStarter) state("Needs the starter pack first.");
    // UX-review 18 Dec: this button worked anyway, so a beginner could fetch 20 GB of XL and still make nothing
    const b = btn(m.broken_off ? "Continue download" : `Download (${gb(m.size_gb)})`, () => modelAction(m.key, "download"));
    if (needsStarter) { b.disabled = true; b.title = "Download the starter pack first: no ACE-Step model works without it."; }
  }
  // UX-review 18 Dec: which one to get for THIS card (the video memory the Graphics card panel reads)
  const card = hw.data && hw.data.info && hw.data.info.vram_gb;
  const need = Number(((m.vram || "").match(/about (\d+(?:\.\d+)?) GB/) || [])[1]);
  if (card && need && m.group === "music" && !m.installed) {
    const fits = card >= need;
    const note = document.createElement("div");
    note.className = `mfit ${fits ? "ok" : "bad"}`;
    note.textContent = fits
      ? (m.key === "xl" ? `Recommended for your ${gb(card)} card` : `Fits your ${gb(card)} card`)
      : `Needs about ${gb(need)} of video memory; your card has ${gb(card)}`;
    $(".mfacts", row).after(note);
  }
  return row;
}

// 19 Dec: YuE2 + SheetSage2 installed from here (install\\install_yue2.py), because "aangezien dat we heel de ui
// gebouwd hebben voor ace en yue2, vind ik wel dat die er alle 2 in zouden moeten". Before: by hand, from the README.
const YUE_LICENCE = "The code is Apache-2.0. The weights of YuE2, SheetSage2 and MERT are CC BY-NC 4.0: non-commercial. "
  + "The makers of YuE2 add a permission for individual creators: you may publish and sell what you make with it. "
  + "Companies need a licence from them. The full text is MODEL_LICENSE in the YuE repository "
  + "(github.com/multimodal-art-projection/YuE).";
const yueRunning = (r) => !!(r && r.yue2_install && r.yue2_install.state === "running");
function yueRow(yue, inst) {
  const row = modelRow({ key: "yue2", label: "YuE2 + SheetSage2", license: "Apache-2.0 / CC BY-NC 4.0",
    what: "Create from lyrics (English or Mandarin) and Cover: the melody of a song, sung again in a new style.",
    size_gb: 0, installed: yue.available, group: "yue2" }, true);
  $(".mfacts", row).textContent = yue.available ? `Folder: ${yue.home} · weights are non-commercial (CC BY-NC 4.0)`
    : "15 GB download · 15 GB on disk (up to 27 GB with your own ACE-Step) · weights are non-commercial (CC BY-NC 4.0)";
  if (yue.available) return row;
  const side = $(".mside", row);
  side.innerHTML = "";
  const note = (text, cls = "") => {
    const d = document.createElement("div"); d.className = `mstate ${cls}`; d.textContent = text; side.appendChild(d);
  };
  const btn = (label, fn, cls = "chip") => {
    const b = document.createElement("button"); b.type = "button"; b.className = cls; b.textContent = label;
    b.addEventListener("click", fn); side.appendChild(b); return b;
  };
  if (inst.state === "running") {
    if (inst.total) {
      side.insertAdjacentHTML("beforeend", `<div class="bar"><div style="width:${Math.round(inst.done / inst.total * 100)}%"></div></div>`);
    }
    note(`Step ${inst.step || 0} of ${inst.steps || 8}: ${inst.label || "starting"}` + (inst.total
      ? ` · ${gb(inst.done / 1e9)} of ${gb(inst.total / 1e9)}${inst.mb_s ? ` · ${inst.mb_s} MB/s` : ""}`
        + `${inst.eta ? ` · about ${fmtTime(inst.eta)} left` : ""}` : ""));
    const b = btn(inst.stopping ? "Stopping…" : "Stop", yueStop, "chip danger");
    b.disabled = !!inst.stopping;
  } else if (inst.installed) {
    note("✓ Installed. Restart Biniru Music Lab to use it.", "ok");
    btn("Restart now", () => stopStudio("restart"));
  } else {
    if (inst.state === "error") note(inst.error || "The installation stopped.", "bad");
    if (inst.state === "stopped") note("Stopped. What came in is kept.");
    btn(["error", "stopped"].includes(inst.state) ? "Continue install" : "Install (15 GB)", yueInstall);
  }
  return row;
}
async function yueInstall() {
  const ok = await askConfirm("Install YuE2 and SheetSage2?",
    "About 15 GB to download and 15 GB on disk, in the music engine folder (AppData\\Local\\BiniruMusicLab); up to "
    + "27 GB when ACE-Step was not installed by Biniru Music Lab. It "
    + "takes a while. You can close this panel meanwhile. Songs you add wait in line until it is done: its last step "
    + "tests YuE2 on the graphics card.\n\n" + YUE_LICENCE
    + "\n\nBy clicking Install you accept these licences.", { ok: "Install" });
  if (!ok) return;
  try { await api("/api/yue2/install", { json: {} }); } catch (e) { showError(e.message); }
  await pollModels(true);
  pollModels();
}
async function yueStop() {
  try { await api("/api/yue2/install/stop", { json: {} }); } catch (e) { showError(e.message); }
  await pollModels(true);
}

// v1.2 (22 Dec): ACE Music v1 Flash, installed from here like YuE2 (install\\install_flash.py). ACE Music's permission
// (21 Dec) asks that users accept their Community License and Acceptable Use Policy before the weights come in: the
// whole text is shown first, and Install is the acceptance.
const flashRunning = (r) => !!(r && r.flash && r.flash.install && r.flash.install.state === "running");
function flashRow(fl) {
  const inst = fl.install || {};
  const row = modelRow({ key: "flash", label: "ACE Music v1 Flash", license: "Community License",
    // U1 (1.2.1): why you would pick it. "Top model" = ACE Music v1 itself (their model card); no claim that it sings
    // other languages better: ACE-Step 1.5 says 50+ languages, Flash 30.
    what: "ACE Music's top model, ACE Music v1, in the edition made to run on your own PC. Create: songs from a style, sung in 30 languages or instrumental, up to 10 minutes. Works without the starter pack.",
    size_gb: 0, installed: fl.available, group: "flash" }, true);
  const facts = $(".mfacts", row);
  facts.textContent = fl.available ? `Folder: ${fl.home} · ACE Music v1 Flash Community License · made by `
    : "13 GB download · 16 GB on disk · AMD Radeon RX 7000 or RX 9000 (tested on the RX 9070) · made by ";
  facts.insertAdjacentHTML("beforeend", `<span class="credit"><a href="${esc(fl.credit_url)}" target="_blank" rel="noopener noreferrer">${esc(fl.credit)}</a></span>`);
  if (fl.available && inst.state !== "running") return row;  // never "✓ Installed" while the pill says installing
  const side = $(".mside", row);
  side.innerHTML = "";
  const note = (text, cls = "") => {
    const d = document.createElement("div"); d.className = `mstate ${cls}`; d.textContent = text; side.appendChild(d);
  };
  const btn = (label, fn, cls = "chip") => {
    const b = document.createElement("button"); b.type = "button"; b.className = cls; b.textContent = label;
    b.addEventListener("click", fn); side.appendChild(b); return b;
  };
  if (inst.state === "running") {
    if (inst.total) {
      side.insertAdjacentHTML("beforeend", `<div class="bar"><div style="width:${Math.round(inst.done / inst.total * 100)}%"></div></div>`);
    }
    note(`Step ${inst.step || 0} of ${inst.steps || 7}: ${inst.label || "starting"}` + (inst.total
      ? ` · ${gb(inst.done / 1e9)} of ${gb(inst.total / 1e9)}${inst.mb_s ? ` · ${inst.mb_s} MB/s` : ""}`
        + `${inst.eta ? ` · about ${fmtTime(inst.eta)} left` : ""}` : ""));
    const b = btn(inst.stopping ? "Stopping…" : "Stop", flashStop, "chip danger");
    b.disabled = !!inst.stopping;
  } else if (inst.installed) {
    note("✓ Installed. Restart Biniru Music Lab to use it.", "ok");
    btn("Restart now", () => stopStudio("restart"));
  } else {
    if (inst.state === "error") note(inst.error || "The installation stopped.", "bad");
    if (inst.state === "stopped") note("Stopped. What came in is kept.");
    btn(["error", "stopped"].includes(inst.state) ? "Continue install" : "Install (13 GB)", flashInstall);
  }
  return row;
}
async function flashInstall() {
  let licence;
  try { licence = await api("/api/flash/license"); } catch (e) { showError(e.message); return; }
  const ok = await openAsk({
    title: "Install ACE Music v1 Flash?",
    text: "ACE Music v1 Flash is a song model made by ACE Music (acemusic.ai). They allow it in Biniru Music Lab "
      + "because Biniru Music Lab is free and makes everything on your own PC.\n\n"
      + "About 13 GB to download and 16 GB on disk (24 GB free while it installs), in the music engine folder "
      + "(AppData\\Local\\BiniruMusicLab). The weights come straight from ACE Music's own page on Hugging Face. The "
      + "last step makes a short test song: the first time, that takes a few minutes. You can close this panel "
      + "meanwhile. Songs you add wait in line until it is done: the test song needs the whole graphics card.\n\n"
      + "The weights come with the ACE Music v1 Flash Community License and its Acceptable Use Policy (Exhibit A), "
      + "below. In short: you may use the songs you make, also commercially; not to train other AI models; not to "
      + "imitate a real singer without their consent. Above USD 500,000 revenue a year you need a licence from ACE "
      + "Music.\n\nBy clicking Install you accept the Community License and the Acceptable Use Policy below. ACE Music "
      + "may update them: the newest version is always on their Hugging Face page.",
    link: licence.latest ? { href: licence.latest, label: "The newest licence, on ACE Music's Hugging Face page" } : null,
    copy: licence.text, ok: "Install", cancel: "Cancel" });
  if (!ok) return;
  try { await api("/api/flash/install", { json: {} }); } catch (e) { showError(e.message); }
  await pollModels(true);
  pollModels();
}
async function flashStop() {
  try { await api("/api/flash/install/stop", { json: {} }); } catch (e) { showError(e.message); }
  await pollModels(true);
}

let lastModels = null;
// U5 (1.2.1): the end of an install, done or failed, happened in silence: the window says "close this panel and go on
// making music", and then the pill only went back to its usual text. Now the studio says it, in its own window, with
// the chime and the Windows notification when those are on (like a finished line). Stopped by the user: nothing.
function installEnded(which, inst, available) {
  const name = which === "flash" ? "ACE Music v1 Flash" : "YuE2";
  if (inst.state === "stopped") return;
  const failed = inst.state === "error";
  let ask;
  if (failed) {
    ask = { title: `The ${name} install stopped`, ok: "Open Models", cancel: "Close", error: true,
      text: `${inst.error || "Something went wrong."}\n\nModels & settings › Models shows where it stopped. Click Continue install there: it goes on from that point.` };
  } else if (available && which === "flash") {
    ask = { title: `${name} is installed`, ok: "Use it now", cancel: "Later",
      text: "You can make songs with it now: it is in the Model list (top left)." };
  } else if (available) {
    ask = { title: `${name} is installed`, ok: "OK", cancel: null,
      text: "Cover a song works now, and YuE2 is in the Model list (top left)." };
  } else {
    ask = { title: `${name} is installed`, ok: "Restart now", cancel: "Later",
      text: "Restart Biniru Music Lab to use it." };
  }
  if (pageSet.sound) chime();
  if (pageSet.notify && "Notification" in window && Notification.permission === "granted" &&
      (document.hidden || !document.hasFocus())) {
    try {
      const n = new Notification(`Biniru Music Lab: ${ask.title}`, { body: ask.text.split("\n")[0], tag: `ace-install-${which}` });
      n.onclick = () => { window.focus(); n.close(); };
    } catch (_) { /* a notification that fails is not worth an error */ }
  }
  openAsk(ask).then((yes) => {
    if (!yes) return;
    if (failed) openModels("", "models");
    else if (ask.ok === "Use it now") chooseModel("flash");
    else if (ask.ok === "Restart now") stopStudio("restart");
  });
}
// Final review A6 (19 Dec): this stopped when the panel closed, so a download that ended later never reached the Model
// list (empty until a reload) nor the Sound list. Now it follows every download to its end, panel open or not; with
// the panel closed only the top-right pill shows it. J6: a one-off call no longer clears the flag of the running loop
// (each Download or Stop click started one more loop).
async function pollModels(once = false) {
  if (modelsPolling && !once) return;
  if (!once) modelsPolling = true;
  try {
    for (;;) {
      const r = await api("/api/models");
      const wasRunning = lastModels && lastModels.items.some((i) => i.download && i.download.state === "running");
      const wasSound = lastModels && soundRunning(lastModels);
      const wasYue = yueRunning(lastModels);
      const wasFlash = flashRunning(lastModels);
      lastModels = r;
      if (!modelsPanel.hidden || once) renderModels(r);
      paintPill();
      const running = r.items.some((i) => i.download && i.download.state === "running");
      if (wasRunning && !running) {  // a download ended: the model chooser may have a new model
        const before = models().length;
        await refreshStatus();
        fillModels(true);
        loadSystem();
        if (!before && models().length) {
          $("#models-intro").hidden = false;
          $("#models-intro").textContent = "The starter pack is installed: you can make music now. Close this panel to start.";
        }
      }
      if (wasSound && !soundRunning(r)) {  // M12: a sound came in: it is in the Sound list now
        await refreshStatus();
        fillLokr();
        syncModel();
      }
      if ((wasYue && !yueRunning(r)) || (wasFlash && !flashRunning(r))) {  // an install ended: Restart now, or why not
        await refreshStatus();
        // Flash in the engine folder needs no restart (its folder is known from the start): straight into the Model list
        if (wasFlash) fillModels(true);
        if (!modelsPanel.hidden) renderModels(r);
        if (wasFlash && !flashRunning(r)) installEnded("flash", r.flash.install || {}, !!(state.status.flash || {}).available);
        if (wasYue && !yueRunning(r)) installEnded("yue2", r.yue2_install || {}, !!(state.status.cover || {}).available);
      }
      if (once || !(running || soundRunning(r) || yueRunning(r) || flashRunning(r))) break;
      await sleep(modelsPanel.hidden ? 3000 : 1000);
    }
  } catch (e) { /* server restarting */ } finally { if (!once) modelsPolling = false; }
}
function renderModels(r) {
  $("#models-folder").textContent = r.checkpoints;
  $("#loras-folder").textContent = r.loras_dir;
  const box = $("#model-rows");
  box.innerHTML = "";
  const starterOk = r.items.some((i) => i.key === "starter" && i.installed);
  for (const [g, title] of Object.entries(GROUPS)) {
    const items = r.items.filter((i) => i.group === g);
    if (!items.length) continue;
    box.insertAdjacentHTML("beforeend", `<div class="mgroup">${esc(title)}</div>`);
    items.forEach((m) => box.appendChild(modelRow(m, starterOk)));
    if (g === "music" && r.flash) {  // U1 (1.2.1): Flash is a music model too, not something under YuE2 at the bottom
      box.insertAdjacentHTML("beforeend", `<div class="mgroup">ACE Music</div>`);
      box.appendChild(flashRow(r.flash));
    }
  }
  const yue = state.status && state.status.cover;
  if (yue) {
    box.insertAdjacentHTML("beforeend", `<div class="mgroup">YuE2</div>`);
    box.appendChild(yueRow(yue, r.yue2_install || {}));
  }
  const lr = $("#lora-rows");
  lr.innerHTML = r.loras.length ? "" : `<li class="dim">None found yet.</li>`;
  for (const s of r.loras) {
    const li = document.createElement("li");
    li.innerHTML = `<span class="mark ok">♪</span><strong></strong> <span class="dim"></span>`;
    $("strong", li).textContent = s.label;
    $(".dim", li).textContent = `fits ${s.fits.map((f) => f.toUpperCase()).join(" / ")} models · ${s.path}`;
    lr.appendChild(li);
  }
  updateSoundStates();  // M12: the download states of the search results (only what changed)
}

// ------------------------------------------------------------------ M12: sounds from HuggingFace
// 16 Dec: "zou eig zelfde moeten werken als de modellen zelf, mss zelf met een zoekfunctie, aangezien dat er +100
// waren … en veranderd ook continue". Search (only on a click), look at what a download takes, download one at a time
// with Stop / Continue, like the models. Decision 16 Dec: sounds with a clear license first.
const snd = { data: null };
const soundRunning = (r) => Object.values((r && r.sound_downloads) || {}).some((d) => d.state === "running");
const FAMILY_NAMES = { xl: "the XL models", "2b": "the Standard models" };
$("#snd-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const hint = $("#snd-hint");
  hint.textContent = "Asking huggingface.co…";
  try {
    const q = encodeURIComponent($("#snd-q").value.trim());
    snd.data = await api(`/api/sounds/search?q=${q}&all=${$("#snd-all").checked}`);
  } catch (err) { hint.textContent = err.message; return; }
  const d = snd.data;
  const all = $("#snd-all").checked;
  const shown = d.results.length;
  const total = all ? d.matches : d.matches - d.without_license;
  hint.textContent = snd.summary = `${total} sound${total === 1 ? "" : "s"}${all ? "" : " with a license"} for ACE-Step 1.5`
    + (total > shown ? ` (the first ${shown} are shown: add a word to find the rest)` : "")
    + (d.without_license && !all ? `; ${d.without_license} more without one (switch on “Also without a license”)` : "")
    + `. Checked ${d.checked} repos on huggingface.co; the most downloaded first.`
    + (d.not_loadable ? ` ${d.not_loadable} more are in a form the studio can not load (a zip, or no LoRA file).` : "");
  renderSoundResults();
});
$("#snd-all").addEventListener("change", () => { if (snd.data) $("#snd-form").requestSubmit(); });
function renderSoundResults() {
  const box = $("#snd-results");
  if (!snd.data) { box.innerHTML = ""; return; }
  const dls = (lastModels && lastModels.sound_downloads) || {};
  box.innerHTML = "";
  for (const s of snd.data.results) {
    const row = document.createElement("div");
    row.className = "mrow";
    row.innerHTML = `<div class="mname"></div><div class="mwhat">by <span></span> · <a target="_blank" rel="noopener"></a></div><div class="mfacts"></div><div class="mside"></div>`;
    $(".mname", row).textContent = s.label;
    $(".mwhat span", row).textContent = s.author;
    const a = $(".mwhat a", row);
    a.href = `https://huggingface.co/${s.repo}`;
    a.textContent = s.repo;
    const made = s.model ? `${s.model_label}${s.model_installed ? "" : " (not installed here)"}` : FAMILY_NAMES[s.family] || "a model its page does not name (Download… looks inside)";
    $(".mfacts", row).textContent = [`made for ${made}`, `license ${s.license ? s.license.toUpperCase() : "none given"}`,
      `${s.downloads} downloads`, s.updated && `updated ${s.updated}`,
      s.format === "single" && "converted for ACE-Step when downloaded"].filter(Boolean).join(" · ");
    if (s.license_note) {
      row.insertAdjacentHTML("beforeend", `<div class="mwarn"></div>`);
      $(".mwarn", row).textContent = s.license_note;
    }
    row._sound = s;
    fillSoundSide(row, dls[s.repo]);
    box.appendChild(row);
  }
}
// 17 Dec: "ik klikte op de 2de download en dat melding scherm kwam pas open als de 1ste download klaar was".
// During a download the whole list was built again every second, so a click that fell between pressing and letting go
// landed on a button that was gone. Now only what changed is touched: the bar and the numbers of the sound that is
// coming in; every other button stays where it is.
function updateSoundStates() {
  const dls = (lastModels && lastModels.sound_downloads) || {};
  $$("#snd-results .mrow").forEach((row) => { if (row._sound) fillSoundSide(row, dls[row._sound.repo]); });
}
function fillSoundSide(row, d) {
  const s = row._sound;
  const side = $(".mside", row);
  const state = d && d.state === "running" ? "running" : s.downloaded || (d && d.state === "done") ? "done"
    : d ? d.state : "";
  const sig = `${state}|${d && d.stopping}|${d && d.error}`;
  if (state === "running" && row._sig === sig) {  // the same state: only the bar and the numbers move
    $(".bar > div", side).style.width = `${Math.round(d.progress * 100)}%`;
    $(".mstate", side).textContent = `${d.done_mb} of ${d.total_mb} MB${d.mb_s ? ` · ${d.mb_s} MB/s` : ""}`;
    return;
  }
  if (row._sig === sig) return;  // nothing changed: leave the buttons alone
  row._sig = sig;
  side.innerHTML = "";
  const btn = (label, fn, cls = "chip") => { const b = document.createElement("button"); b.type = "button"; b.className = cls; b.textContent = label; b.addEventListener("click", fn); side.appendChild(b); return b; };
  const say = (text, cls = "") => { const t = document.createElement("div"); t.className = `mstate ${cls}`; t.textContent = text; side.appendChild(t); };
  if (state === "running") {
    side.insertAdjacentHTML("beforeend", `<div class="bar"><div style="width:${Math.round(d.progress * 100)}%"></div></div>`);
    say(`${d.done_mb} of ${d.total_mb} MB${d.mb_s ? ` · ${d.mb_s} MB/s` : ""}`);
    btn(d.stopping ? "Stopping…" : "Stop", () => soundAction("stop", s), "chip danger").disabled = d.stopping;
  } else if (state === "done") {
    say(`✓ Downloaded · in Sound as “${s.label}”`, "ok");
  } else {
    if (state === "error") say(d.error, "bad");
    if (state === "stopped") say("Stopped. What came in is kept.");
    btn(state === "stopped" ? "Continue download" : state === "error" ? "Try again" : "Download…", () => downloadSound(s));
  }
}
async function downloadSound(s) {
  const hint = $("#snd-hint");
  // one sound at a time: say it at once, not after the question (the server refuses a second one anyway)
  const busy = Object.entries((lastModels && lastModels.sound_downloads) || {}).find(([, d]) => d.state === "running");
  if (busy && busy[0] !== s.repo) {
    const other = (snd.data && snd.data.results.find((x) => x.repo === busy[0])) || { label: busy[0] };
    hint.textContent = `“${other.label}” is still downloading: one sound at a time. Press Download… on “${s.label}” again when it is done.`;
    return;
  }
  hint.textContent = `Looking at what ${s.repo} holds…`;
  let p;
  try { p = await api(`/api/sounds/plan?repo=${encodeURIComponent(s.repo)}`); } catch (e) { hint.textContent = e.message; return; }
  hint.textContent = snd.summary || "";  // the search's own line again
  const made = p.model ? `${p.model_label}${p.model_installed ? " (installed)" : " (not installed here: download that model too)"}`
    : FAMILY_NAMES[p.family] || "not said";
  const lines = [`Download the sound “${p.label}”?`, "", `From: ${p.repo}`, `Size: ${Math.max(1, Math.round(p.size / 1e6))} MB`,
    `Made for: ${made}`,
    p.trigger ? `Trigger word: ${p.trigger} (put in front of the style by itself)` : "Trigger word: none found",
    `License: ${p.license ? p.license.toUpperCase() : "none given"}`];
  if (p.versions > 1) lines.push(`This repo holds ${p.versions} versions: the studio takes the one in “${p.chosen || "the top folder"}”.`);
  if (p.warnings.length) lines.push("", ...p.warnings.map((w) => `⚠ ${w}`));
  if (!(await askConfirm(lines[0], lines.slice(2).join("\n"), { ok: "Download" }))) return;
  await soundAction("download", s);
}
async function soundAction(act, s) {
  try { await api(`/api/sounds/${act}`, { json: { repo: s.repo } }); } catch (e) { $("#snd-hint").textContent = e.message; }
  await pollModels(true);
  pollModels();
}
async function modelAction(key, act) {
  try { await api(`/api/models/${key}/${act}`, { json: {} }); } catch (e) { showError(e.message); }
  await pollModels(true);
  pollModels();
}

async function loadPaths() {
  try {
    const s = await api("/api/settings");
    const form = $("#paths-form");
    form.innerHTML = "";
    for (const p of s.paths) {
      const row = document.createElement("div");
      row.className = "pathrow";
      row.innerHTML = `<label class="label"></label><input type="text"><div class="pstate"></div>`;
      $("label", row).textContent = PATH_LABELS[p.key] || p.key;
      const inp = $("input", row);
      inp.name = p.key;
      inp.value = p.saved || "";
      inp.disabled = p.locked;
      $(".pstate", row).textContent = p.locked ? "Set by an environment variable." :
        `${p.exists ? "✓ folder exists" : "✗ folder not found"}${p.now !== p.saved ? " · changed: used after a restart" : ""}`;
      form.appendChild(row);
    }
    const save = document.createElement("button");
    save.type = "submit";
    save.className = "chip";
    save.textContent = "Save paths";
    form.appendChild(save);
    $("#paths-msg").textContent = `Saved in ${s.file}.`;
  } catch (e) { $("#paths-msg").textContent = e.message; }
}
$("#paths-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const body = {};
  $$("#paths-form input").forEach((i) => { if (!i.disabled) body[i.name] = i.value; });
  try {
    await api("/api/settings", { json: body });
    await loadPaths();
    $("#paths-msg").textContent = "Saved. Restart the studio to use the new paths (Restart, at the top of Settings).";
  } catch (e) { $("#paths-msg").textContent = e.message; }
});

// ------------------------------------------------------------------ graphics card (M8a)
// The header chip says what the card does now. Its panel takes the library's place (like Prompts): the last 3 minutes,
// who holds the video memory, what the last job used and what this PC is. Above each Create/Remix/Cover button a line
// warns when the model needed more video memory here before than is free now. All of it comes from app/hardware.py;
// what a PC has no source for is "not available", never a guess.
const hwPanel = $("#hw-panel");
const hw = { data: null, timer: null, tiles: null };
const shortGpu = (n) => (n || "").replace(/\((TM|R)\)/g, "").replace(/^(AMD|NVIDIA|Intel)\s+(Radeon|GeForce|Arc)?\s*/i, "").trim() || n;
const gb1 = (x) => `${Number(x).toFixed(1)} GB`;
const tempOf = (s) => (s.temp_hotspot != null ? s.temp_hotspot : s.temp_edge);

function liveText(s) {
  if (!s) return "";
  return [s.load != null && `GPU ${Math.round(s.load)} %`, tempOf(s) != null && `${tempOf(s)} °C`,
    s.power != null && `${s.power} W`, s.vram_used != null && `${gb1(s.vram_used)} video memory`].filter(Boolean).join(" · ");
}
function hwJobText(h) {
  if (!h || !Object.keys(h).length) return "";
  return [h.vram_studio_gb != null && `up to ${gb1(h.vram_studio_gb)} video memory`,
    h.temp_hotspot != null ? `up to ${h.temp_hotspot} °C (hotspot)` : h.temp_edge != null && `up to ${h.temp_edge} °C`,
    h.load_avg != null && `${h.load_avg} % busy on average`,
    h.power_avg != null && `${h.power_avg} W on average`,
    h.energy_wh != null && `${h.energy_wh} Wh (estimated, the card only)`].filter(Boolean).join(" · ");
}

function renderHwChip(d) {
  const chip = $("#hw-chip");
  const s = d.live || {};
  const total = d.info && d.info.vram_gb;
  const parts = [shortGpu(d.info && d.info.gpu) || "Graphics card"];
  if (state.queue.some((j) => j.state === "running") && s.load != null) parts.push(`${Math.round(s.load)} %`);
  if (tempOf(s) != null) parts.push(`${tempOf(s)} °C`);
  if (s.vram_used != null && total) parts.push(`${s.vram_used.toFixed(1)}/${total.toFixed(0)} GB`);
  chip.textContent = parts.join(" · ");
  chip.classList.toggle("active", !hwPanel.hidden);
}

// One tile per reading. lo/hi = the graph's range; hi may depend on what was seen (power, fan, clock).
function hwTiles(d) {
  const total = (d.info && d.info.vram_gb) || 16;
  const ram = (d.info && d.info.ram_gb) || 16;
  return [
    { key: "load", label: "Load", fmt: (v) => `${Math.round(v)} %`, lo: 0, hi: () => 100 },
    { key: "temp_hotspot", alt: "temp_edge", label: "Temperature", fmt: (v) => `${v} °C`, lo: 25, hi: () => 100,
      sub: (s) => [s.temp_hotspot != null && "hotspot", s.temp_edge != null && s.temp_hotspot != null && `edge ${s.temp_edge} °C`,
        s.temp_mem != null && `memory ${s.temp_mem} °C`].filter(Boolean).join(" · ") },
    { key: "power", label: "Power (the card)", fmt: (v) => `${v} W`, lo: 0, hi: (vals) => Math.max(100, ...vals) },
    { key: "vram_used", label: "Video memory", fmt: (v) => `${v.toFixed(1)} / ${total.toFixed(1)} GB`, lo: 0, hi: () => total,
      sub: (s) => (s.vram_studio != null ? `this studio ${gb1(s.vram_studio)}` : "") },
    { key: "fan_rpm", label: "Fan", fmt: (v) => (v === 0 ? "still (0 rpm)" : `${v} rpm`), lo: 0, hi: (vals) => Math.max(1000, ...vals) },
    { key: "clock", label: "Clock", fmt: (v) => `${v} MHz`, lo: 0, hi: (vals) => Math.max(1000, ...vals) },
    { key: "cpu", label: "Processor", fmt: (v) => `${Math.round(v)} %`, lo: 0, hi: () => 100 },
    { key: "ram_used", label: "Memory (RAM)", fmt: (v) => `${v.toFixed(1)} / ${ram.toFixed(0)} GB`, lo: 0, hi: () => ram },
  ];
}

function spark(canvas, pts, lo, hi, now) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth || 140;
  const h = canvas.clientHeight || 30;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, w, h);
  const span = 180;  // seconds, like the server keeps
  const x = (t) => ((t - (now - span)) / span) * w;
  const y = (v) => h - 2 - ((Math.min(hi, Math.max(lo, v)) - lo) / Math.max(1e-6, hi - lo)) * (h - 4);
  const css = getComputedStyle(document.documentElement);
  const color = css.getPropertyValue("--wave-on").trim();
  // UX-review 18 Dec (+ dataviz): a hairline at the bottom of the scale over the whole 3 minutes, so the part without
  // readings reads as "no reading yet", and a dot on the newest value
  ctx.strokeStyle = css.getPropertyValue("--line").trim();
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(0, h - 1.5);
  ctx.lineTo(w, h - 1.5);
  ctx.stroke();
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.lineJoin = "round";
  ctx.beginPath();
  let prev = null;
  for (const [t, v] of pts) {
    // a gap (nobody was looking) stays a gap. Was > 3 s: with the panel closed the page asks every 3 s plus the time of
    // the request, so nearly every step counted as a gap and the lines were dashes.
    if (prev === null || t - prev > 10) ctx.moveTo(x(t), y(v));
    else ctx.lineTo(x(t), y(v));
    prev = t;
  }
  ctx.stroke();
  if (pts.length) {
    const [t, v] = pts[pts.length - 1];
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(Math.min(w - 3, x(t)), y(v), 3, 0, Math.PI * 2);
    ctx.fill();
  }
}

function renderHwPanel(d) {
  const info = d.info || {};
  $("#hw-name").textContent = info.gpu ? `· ${info.gpu}` : "";
  const hist = d.history || [];
  const now = hist.length ? hist[hist.length - 1].t : Date.now() / 1000;
  const s = d.live || {};
  const box = $("#hw-tiles");
  if (!hw.tiles) {
    box.innerHTML = "";
    hw.tiles = hwTiles(d).map((def) => {
      const el = document.createElement("div");
      el.className = "hw-tile";
      el.innerHTML = `<span class="hw-l"></span><span class="hw-v"></span><span class="hw-s"></span><canvas class="hw-spark"></canvas>`;
      $(".hw-l", el).textContent = def.label;
      box.appendChild(el);
      return { def, el };
    });
  }
  for (const { def, el } of hw.tiles) {
    const key = s[def.key] != null ? def.key : def.alt && s[def.alt] != null ? def.alt : null;
    const v = $(".hw-v", el);
    if (key === null) {
      // UX-review 18 Dec: the Windows counters work, but they show the studio's card only once the studio holds memory
      // on it (a model loaded): say that instead of "not available"
      v.textContent = def.key === "vram_used" && (d.sources || {}).pdh ? "once a model is loaded" : "not available";
      v.classList.add("dim");
      $(".hw-s", el).textContent = "";
      $(".hw-spark", el).hidden = true;
      continue;
    }
    v.classList.remove("dim");
    v.textContent = def.fmt(s[key]);
    $(".hw-s", el).textContent = def.sub ? def.sub(s) : "";
    const pts = hist.filter((r) => r[key] != null).map((r) => [r.t, r[key]]);
    const canvas = $(".hw-spark", el);
    canvas.hidden = false;
    spark(canvas, pts, def.lo, def.hi(pts.map((p) => p[1])), now);
    const vals = pts.map((p) => p[1]);
    canvas.title = vals.length ? `Last 3 minutes: lowest ${def.fmt(Math.min(...vals))}, highest ${def.fmt(Math.max(...vals))}` : "";
  }
  renderHwMemory(d.vram || {}, d.sources || {});
  renderHwLast(d.last_job || {});
  renderHwInfo(info, d.sources || {});
}

function renderHwMemory(v, sources = {}) {
  const bar = $("#hw-bar");
  const users = $("#hw-users");
  if (v.total_gb == null || v.used_gb == null) {
    bar.innerHTML = "";
    bar.hidden = true;
    // UX-review 18 Dec: it said "this PC has no Windows GPU counters" also when they work: the studio finds its card in
    // those counters by the memory it holds there, so before a model is loaded there is nothing to show yet
    users.innerHTML = sources.pdh
      ? `<li class="dim">Shows once a model is loaded: the studio finds its card by the memory it holds there.</li>`
      : `<li class="dim">Not available: this PC has no Windows GPU counters.</li>`;
    return;
  }
  bar.hidden = false;
  const studio = v.studio_gb || 0;
  const others = v.others_gb || 0;
  const free = Math.max(0, v.total_gb - studio - others);
  const pct = (x) => `${(100 * x / v.total_gb).toFixed(1)}%`;
  bar.innerHTML = `<span class="hw-seg studio"></span><span class="hw-seg others"></span>`;
  $(".hw-seg.studio", bar).style.width = pct(studio);
  $(".hw-seg.others", bar).style.width = pct(others);
  bar.title = `This studio ${gb1(studio)} · other programs ${gb1(others)} · free ${gb1(free)}`;
  users.innerHTML = "";
  const row = (cls, name, gbv, liCls = "") => {
    const li = document.createElement("li");
    li.className = liCls;
    li.innerHTML = `<span class="dot ${cls}"></span><span class="n"></span><span class="g"></span>`;
    $(".n", li).textContent = name;
    $(".g", li).textContent = gbv;
    users.appendChild(li);
  };
  row("studio", "This studio (with YuE2 when it runs)", gb1(studio));
  row("others", "Other programs, together", gb1(others));
  for (const o of v.others || []) row("", `${o.name}${o.count > 1 ? ` (${o.count} processes)` : ""}`, gb1(o.gb), "sub");
  row("free", "Free", gb1(free));
  const note = document.createElement("li");
  note.className = "dim hw-note";
  note.textContent = "Per program, memory that programs share is counted with each of them, so those lines can add up to more than the total. The bar uses the card's own total.";
  users.appendChild(note);
}

function renderHwLast(r) {
  const p = $("#hw-last");
  if (!r.hw) { p.textContent = "No job measured yet: the next song you make is measured from start to end."; p.classList.add("dim"); return; }
  p.classList.remove("dim");
  const model = (cardOfModel(r.model) || {}).label || r.model || "";
  const load = r.steps && r.steps.load;
  const head = [`${MODE_NAMES[r.mode] || r.mode || "Job"} · ${model}`,
    `${fmtTime(r.seconds)} for ${fmtTime(r.audio_s)} of music${r.versions > 1 ? ` (${r.versions} versions)` : ""}`,
    r.cold ? `cold start: loading the model took ${Math.round(load || 0)} s of it` : "model was already loaded"].join(" · ");
  p.textContent = `${head}\n${hwJobText(r.hw)}`;
}

function renderHwInfo(i, src) {
  const rows = [["Graphics card", i.gpu], ["Architecture", i.arch], ["Video memory", i.vram_gb != null && `${i.vram_gb} GB`],
    ["Driver", i.driver], ["Runtime", i.runtime], ["PyTorch", i.torch],
    ["Processor", i.cpu && `${i.cpu}${i.threads ? ` (${i.threads} threads)` : ""}`], ["Memory", i.ram_gb && `${i.ram_gb} GB`],
    ["System", i.os], ["Python", i.python]];
  const t = $("#hw-info");
  t.innerHTML = "";
  for (const [k, v] of rows) {
    const tr = document.createElement("tr");
    tr.innerHTML = "<th></th><td></td>";
    $("th", tr).textContent = k;
    $("td", tr).textContent = v || "not available";
    if (!v) $("td", tr).className = "dim";
    t.appendChild(tr);
  }
  const read = [src.adl && "AMD driver (ADL)", src.pdh && "Windows GPU counters", src.torch && "PyTorch"].filter(Boolean);
  $("#hw-sources").textContent = `Read from: ${read.join(" · ") || "nothing on this PC"}.` +
    ((src.problems || []).length ? ` Not available: ${src.problems.join("; ")}.` : "");
}

async function hwPoll() {
  clearTimeout(hw.timer);
  const open = !hwPanel.hidden;
  if (!document.hidden) {
    try {
      const nowTab = open && bm.tab !== "bench";
      const d = await api(`/api/hardware${nowTab ? "?full=1" : ""}`);
      hw.data = d;
      renderHwChip(d);
      if (!hwPanel.hidden && d.history && bm.tab !== "bench") renderHwPanel(d);
      if (!hwPanel.hidden && bm.tab === "bench") renderBenchStatus();  // M8b: how far the benchmark is
    } catch (_) { /* the server is restarting: try again */ }
  }
  hw.timer = setTimeout(hwPoll, !hwPanel.hidden ? 1000 : 3000);
}
function showHw() {
  showSide(hwPanel);
  hwTab(bm.tab);  // the tab it was on last time (M8b)
  hwPoll();
}
function closeHw() {
  closeSide(hwPanel);
  if (hw.data) renderHwChip(hw.data);
}
$("#hw-chip").addEventListener("click", () => (hwPanel.hidden ? showHw() : closeHw()));
$("#hw-close").addEventListener("click", closeHw);
hwPanel.addEventListener("keydown", (e) => { if (e.key === "Escape") closeHw(); });
window.addEventListener("resize", () => { hw.tiles && hw.data && hw.data.history && renderHwPanel(hw.data); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) { hwPoll(); checkFit(); } });
$("#hw-copy").addEventListener("click", async () => {
  const text = hw.data && hw.data.text;
  if (!text) return;
  try { await navigator.clipboard.writeText(text); $("#hw-copied").textContent = "Copied. Paste it where you need it."; }
  catch (_) { showCopy(text); }
});

// Before a job: did this model, in this mode, need more video memory here before than is free now?
let fitSeq = 0;
async function checkFit() {
  if (!window.aceHwReady) return;  // called by showTab, which can run before this part of the page is set up
  const form = FORM_OF_MODE[activeMode];
  const p = form && $("[data-vram-warn]", form);
  $$("[data-vram-warn]").forEach((x) => { if (x !== p) x.hidden = true; });
  if (!p || !modelSelect.value) { if (p) p.hidden = true; return; }
  const seq = ++fitSeq;
  let f;
  try { f = await api(`/api/hardware/fit?model=${encodeURIComponent(modelSelect.value)}&mode=${encodeURIComponent(activeMode)}`); }
  catch (_) { return; }
  if (seq !== fitSeq) return;  // the model or tab changed while this was on its way
  if (f.fits !== false) { p.hidden = true; return; }
  const name = currentModel().label || modelSelect.value;
  if (f.need.how === "estimate") {
    p.textContent = `⚠ ${name} needs about ${f.need.gb} GB of video memory and this card has ${f.total_gb} GB. A smaller model will run better.`;
  } else {
    // Only name programs whose closing makes enough room. 17 Dec, browser test: "Close AMD Software first" for 0.2 GB
    // when 0.7 GB was missing. Windows and the AMD driver's own app are never something to close.
    const short = f.need.gb - f.free_gb;
    const closable = (f.others || []).filter((o) => !/^(Windows|AMD Software)/.test(o.name));
    const pick = [];
    let room = 0;
    for (const o of closable) { if (room >= short || pick.length === 2) break; pick.push(o); room += o.gb; }
    const largest = (f.others || []).slice(0, 2).map((o) => o.name).join(", ");
    p.textContent = `⚠ Not enough free video memory for ${name}. Here it used up to ${gb1(f.need.gb)} ` +
      `(${f.need.jobs} ${f.need.jobs === 1 ? "job" : "jobs"} measured); ${gb1(f.free_gb)} is free now. ` +
      `Other programs hold ${gb1(f.others_gb)}${largest ? ` (largest: ${largest})` : ""}. ` +
      (pick.length && room >= short
        ? `Close ${pick.map((o) => `${o.name} (about ${gb1(o.gb)})`).join(" and ")} first, or the job may run slowly or fail.`
        : "The job may run slowly or fail.");
  }
  p.hidden = false;
}
window.aceHwReady = true;
setInterval(() => { if (!document.hidden) checkFit(); }, 10000);

// ------------------------------------------------------------------ benchmark (M8b)
// The panel's second tab. One fixed job per model (the server's bench.PRESET: same prompt, lyrics, seed, 30 s), in the
// normal line so Stop works; the songs are not kept. The score card is drawn here as a picture to share yourself.
const bm = { data: null, tab: store.get("ace.hwTab") || "now", seen: new Set() };
const benchJobs = () => (state.queue || []).filter((j) => (j.title || "").startsWith("Benchmark · "));
// store keeps text only: the list goes in as JSON (17 Dec, real run: a plain array came back as "xl,xl_best" and
// new Set() of that is a set of letters, so every model ran again)
const skipped = () => { try { return new Set(JSON.parse(store.get("ace.benchSkip") || "[]")); } catch (_) { return new Set(); } };
const fmtX = (v) => (v == null ? "–" : `${v.toFixed(2)}×`);
const durText = (s) => (s >= 60 && s % 60 === 0 ? `${s / 60} min` : `${s} s`);

function hwTab(name) {
  bm.tab = name;
  store.set("ace.hwTab", name);
  $$(".hw-tabs [data-hw]").forEach((b) => b.classList.toggle("active", b.dataset.hw === name));
  $("#hw-now").hidden = name !== "now";
  $("#hw-bench").hidden = name !== "bench";
  if (name === "bench") loadBench();
  else if (hw.data && hw.data.history) renderHwPanel(hw.data);  // the graphs need their width back
}
$$(".hw-tabs [data-hw]").forEach((b) => b.addEventListener("click", () => hwTab(b.dataset.hw)));
$("#bench-runs").value = store.get("ace.benchRuns") || "2";
$("#bench-runs").addEventListener("change", () => { store.set("ace.benchRuns", $("#bench-runs").value); benchEstimate(); });

async function loadBench() {
  try { bm.data = await api("/api/bench"); } catch (e) { $("#bench-est").textContent = e.message; return; }
  renderBench();
}
function benchLabel(key) { return (bm.data && bm.data.labels[key]) || key || ""; }

function renderBench() {
  const d = bm.data;
  if (!d) return;
  const p = d.preset;
  $("#bench-what").textContent = `Makes ${durText(p.duration)} of music with every model you tick: always the same ` +
    `prompt, lyrics, seed and settings (benchmark v${p.version}), so the numbers can be compared with other PCs. ` +
    "The songs are not kept. Close other programs that use the graphics card first." +
    (d.warmup_s ? " The studio made nothing since it started, so it first makes a few seconds that are not counted: " +
      "the first job after a start is slower." : "");
  const box = $("#bench-models");
  box.innerHTML = "";
  const skip = skipped();
  for (const m of d.models) {
    const l = document.createElement("label");
    l.className = "switch";
    l.innerHTML = `<input type="checkbox"><span></span>`;
    $("input", l).checked = !skip.has(m.key);
    $("input", l).dataset.key = m.key;
    $("span", l).textContent = `${m.label} · about ${fmtTime(m.estimate_s)}`;
    $("input", l).addEventListener("change", () => {
      const s = skipped();
      if ($("input", l).checked) s.delete(m.key); else s.add(m.key);
      store.set("ace.benchSkip", JSON.stringify([...s]));
      benchEstimate();
    });
    box.appendChild(l);
  }
  if (!d.models.length) box.innerHTML = `<p class="dim">No model that can Create is installed yet.</p>`;
  benchEstimate();
  renderBenchStatus();
  renderBenchCard(d.run);
  renderBenchTable(d.summary);
}
function benchChosen() { return $$("#bench-models input:checked").map((i) => i.dataset.key); }
function benchEstimate() {
  const keys = new Set(benchChosen());
  const chosen = (bm.data ? bm.data.models : []).filter((m) => keys.has(m.key));
  // the warm-up only runs for a model inside the studio (YuE2 starts a process of its own every job)
  const warm = bm.data && bm.data.warmup_s && chosen.some((m) => m.backend !== "yue2") ? bm.data.warmup_s : 0;
  const runs = Number($("#bench-runs").value) || 1;  // only the first run of a model loads it
  const time = (m) => m.estimate_s + (runs - 1) * (m.run_s || m.estimate_s);
  const total = chosen.reduce((a, m) => a + time(m), 0) + warm;
  for (const m of bm.data ? bm.data.models : []) {  // each model's own time, for the runs chosen
    const span = $(`#bench-models input[data-key="${m.key}"] + span`);
    if (span) span.textContent = `${m.label} · about ${fmtTime(time(m))}`;
  }
  $("#bench-est").textContent = keys.size ? `${keys.size} ${keys.size === 1 ? "model" : "models"}, about ${fmtTime(total)} in all` +
    (warm ? ` (with about ${fmtTime(warm)} of warming up)` : "") : "Tick at least one model.";
}

function renderBenchStatus() {
  const jobs = benchJobs();
  const active = jobs.filter((j) => j.state === "queued" || j.state === "running");
  const st = $("#bench-status");
  const run = $("#bench-run");
  run.textContent = active.length ? "Stop benchmark" : "Run benchmark";
  run.classList.toggle("danger", active.length > 0);
  if (!jobs.length) { st.hidden = true; return; }
  st.hidden = false;
  st.textContent = jobs.map((j) => {
    const name = j.title.replace("Benchmark · ", "");
    if (j.state === "running") return `${name}: ${j.stage}${j.stopping ? "" : ` · ${Math.round((j.progress || 0) * 100)} %`}`;
    if (j.state === "queued") return `${name}: waiting`;
    if (j.state === "done") return `${name}: done`;
    return `${name}: ${j.state === "error" ? `failed (${j.error})` : "stopped"}`;
  }).join("\n");
  // a benchmark job that just finished: fetch the new numbers
  for (const j of jobs) {
    if (j.state === "done" && !bm.seen.has(j.id)) { bm.seen.add(j.id); loadBench(); }
  }
}

$("#bench-run").addEventListener("click", async () => {
  const active = benchJobs().filter((j) => j.state === "queued" || j.state === "running");
  if (active.length) { for (const j of active) await jobAction(j.id, "stop"); return; }
  const models = benchChosen();
  if (!models.length) return;
  try { await api("/api/bench/run", { json: { models, runs: Number($("#bench-runs").value) || 2 } }); }
  catch (e) { showError(e.message); return; }
  pollQueue();
  setTimeout(renderBenchStatus, 800);
});

// The score card: a picture of 1200 x 675 (fits most posts), drawn from the newest run.
function renderBenchCard(run) {
  const has = run && run.scores && run.scores.length;
  $("#bench-card-empty").hidden = !!has;
  $("#bench-card").hidden = !has;
  $("#bench-card-tools").hidden = !has;
  if (!has) return;
  const c = $("#bench-card");
  const ctx = c.getContext("2d");
  const W = c.width, H = c.height;
  // its own dark colours, also when the page is light (M9b): the card is a picture to share
  const CARD = { "--accent": "#f0a63a", "--text": "#e9eaf0", "--dim": "#9298a8", "--bad": "#e05a5a" };
  const col = (n) => CARD[n];
  const g = ctx.createLinearGradient(0, 0, W, H);
  g.addColorStop(0, "#0e0f13");
  g.addColorStop(1, "#1d2029");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, W, H);
  ctx.fillStyle = col("--accent");
  ctx.fillRect(0, 0, W, 8);
  const font = (w, s) => `${w} ${s}px system-ui, "Segoe UI", Roboto, sans-serif`;
  const sys = run.system || {};
  ctx.textBaseline = "alphabetic";
  ctx.fillStyle = col("--accent");
  ctx.font = font(700, 22);
  ctx.fillText(`BINIRU MUSIC LAB  ·  BENCHMARK v${run.version || 1}`, 56, 70);
  ctx.fillStyle = col("--text");
  ctx.font = font(800, 52);
  ctx.fillText(sys.gpu || "Graphics card", 56, 134);
  ctx.fillStyle = col("--dim");
  ctx.font = font(400, 22);
  const sub = [sys.arch, sys.vram_gb && `${sys.vram_gb} GB`, sys.runtime, sys.driver && sys.driver.replace(/\s*\(.*\)$/, ""),
    sys.torch && `PyTorch ${sys.torch.split("+")[0]}`].filter(Boolean).join("  ·  ");
  ctx.fillText(sub, 56, 172);
  // the table: one row per model. Numbers are right-aligned on the column's right edge, so nothing runs off the card
  // (browser test 17 Dec: "2.37 Wh" did).
  // UX-review 18 Dec: "realtime", "peak video memory" (whose?) and "energy / min" (a minute of what?) were unclear:
  // two lines per heading now, the second says what it is
  const cols = [{ x: 640, h: "time", s: "per min of music" }, { x: 800, h: "speed", s: "× realtime" },
    { x: 990, h: "video memory", s: "studio, at its peak" }, { x: 1140, h: "energy", s: "per min of music" }];
  const top = 236;
  ctx.fillStyle = col("--dim");
  ctx.textAlign = "right";
  cols.forEach((k) => {
    ctx.font = font(600, 16);
    ctx.fillText(k.h.toUpperCase(), k.x, top - 18);
    ctx.font = font(400, 14);
    ctx.fillText(k.s, k.x, top);
  });
  ctx.textAlign = "left";
  const scores = run.scores.slice(0, 5);
  const rowH = Math.min(84, (H - 110 - top - 10) / scores.length);
  scores.forEach((s, i) => {
    const y = top + 26 + i * rowH;
    ctx.fillStyle = "rgba(255,255,255,0.04)";
    ctx.fillRect(40, y, W - 80, rowH - 10);
    const mid = y + (rowH - 10) / 2;
    // under the name: what loading cost, and (red) when the card itself was nearly full during a run
    const sub = s.start_s != null ? `+${Math.round(s.start_s)} s to load` : "";
    // the whole card, other programs included (the column shows only the studio's own part)
    const full = s.pressure && s.vram_card_gb != null
      ? `whole card nearly full: ${s.vram_card_gb.toFixed(1)} of ${(s.card_total_gb || 0).toFixed(1)} GB` : "";
    ctx.fillStyle = col("--text");
    ctx.font = font(700, 28);
    ctx.fillText(benchLabel(s.model), 60, mid + (sub || full ? 0 : 10));
    ctx.font = font(400, 17);
    let x = 60;
    if (sub) { ctx.fillStyle = col("--dim"); ctx.fillText(sub, x, mid + 26); x += ctx.measureText(`${sub} · `).width; }
    if (full) { ctx.fillStyle = col("--bad"); ctx.fillText(`⚠ ${full}`, x, mid + 26); }
    const vals = [s.s_per_min != null ? `${s.s_per_min} s` : "–", fmtX(s.realtime),
      s.vram_gb != null ? `${s.vram_gb.toFixed(1)} GB` : "–", s.wh_per_min != null ? `${s.wh_per_min.toFixed(1)} Wh` : "–"];
    ctx.font = font(800, 34);
    ctx.textAlign = "right";
    vals.forEach((v, k) => { ctx.fillStyle = k === 0 ? col("--accent") : col("--text"); ctx.fillText(v, cols[k].x, mid + 12); });
    if (s.spread != null) {  // the spread of the runs, small under the time
      ctx.font = font(400, 16);
      ctx.fillStyle = col("--dim");
      ctx.fillText(`± ${s.spread} s · ${s.runs} runs`, cols[0].x, mid + 32);
    }
    ctx.textAlign = "left";
  });
  ctx.fillStyle = col("--dim");
  ctx.font = font(400, 18);
  const p = (bm.data && bm.data.preset) || {};
  const runs = run.runs > 1 ? ` · average of ${run.runs} runs` : "";
  ctx.fillText(`Create · ${durText(run.duration || p.duration)} of music per model · same prompt, lyrics and seed${runs} · lower time is faster`, 56, H - 64);
  ctx.fillText(["Local AI music on your own PC", "shared by its owner, nothing uploaded", (run.at || "").slice(0, 10)]
    .filter(Boolean).join(" · "), 56, H - 34);
}
function benchText(run) {
  const sys = run.system || {};
  const p = (bm.data && bm.data.preset) || {};
  const lines = [`Biniru Music Lab benchmark v${run.version || 1}${run.at ? ` (${run.at.slice(0, 10)})` : ""}`,
    [sys.gpu, sys.arch, sys.vram_gb && `${sys.vram_gb} GB`, sys.runtime, sys.driver, sys.torch && `PyTorch ${sys.torch}`].filter(Boolean).join(" · ")];
  const gb = (x) => (x == null ? "?" : x.toFixed(1));
  for (const s of run.scores) {
    const time = s.s_per_min == null ? "no time"
      : `${s.s_per_min}${s.spread != null ? ` ± ${s.spread}` : ""} s per minute of music`;
    lines.push(`${benchLabel(s.model)}: ${time} (${fmtX(s.realtime)} realtime${s.runs > 1 ? `, ${s.runs} runs: ${s.times.join(" and ")} s` : ""})` +
      (s.vram_gb != null ? ` · video memory ${gb(s.vram_gb)} GB studio + ${gb(s.vram_other_gb)} GB other programs = ` +
        `${gb(s.vram_card_gb)} of ${gb(s.card_total_gb)} GB${s.pressure ? " (card nearly full)" : ""}` : "") +
      (s.wh_per_min != null ? ` · ${s.wh_per_min} Wh per minute (card only, estimated)` : "") +
      (s.start_s != null ? ` · +${Math.round(s.start_s)} s to load` : ""));
  }
  lines.push(`Same job on every model: Create, ${durText(run.duration || p.duration)}, fixed prompt, lyrics and seed ${p.seed}` +
    `${run.runs > 1 ? `, ${run.runs} runs each (average ± half the difference)` : ""}. Lower time is faster.` +
    ` "Card nearly full" = at least ${Math.round((run.pressure_at || 0.95) * 100)} % of the card's video memory in use during a run.`);
  return lines.join("\n");
}
$("#bench-png").addEventListener("click", () => {
  const run = bm.data && bm.data.run;
  $("#bench-card").toBlob((blob) => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `music-lab-benchmark-${(run && run.run) || "card"}.png`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }, "image/png");
});
$("#bench-copy").addEventListener("click", async () => {
  const run = bm.data && bm.data.run;
  if (!run) return;
  try { await navigator.clipboard.writeText(benchText(run)); $("#bench-copied").textContent = "Copied. You share it yourself: nothing is uploaded."; }
  catch (_) { showCopy(benchText(run)); }
});

function renderBenchTable(groups) {
  const t = $("#bench-table");
  if (!groups.length) { t.innerHTML = `<tr><td class="dim">Nothing made yet.</td></tr>`; return; }
  const head = ["Model", "Mode", "Jobs", "Time / min of music", "× realtime", "Loading",
    "Video memory: studio · other · card", "Card nearly full", "Hottest", "Energy / min of music", "Older songs"];
  t.innerHTML = `<tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr>`;
  const gb = (x) => (x == null ? "?" : x.toFixed(1));
  for (const g of groups) {
    const tr = document.createElement("tr");
    const cells = [benchLabel(g.model), MODE_NAMES[g.mode] || g.mode, g.jobs || "–",
      g.s_per_min != null ? `${g.s_per_min} s` : "–", fmtX(g.realtime), g.start_s != null ? `+${g.start_s} s` : "–",
      g.vram_gb != null ? `${gb(g.vram_gb)} · ${gb(g.vram_other_gb)} · ${gb(g.vram_card_gb)} / ${gb(g.card_total_gb)} GB` : "–",
      g.jobs ? (g.pressure ? `⚠ ${g.pressure} of ${g.jobs}` : "no") : "–",
      g.temp != null ? `${g.temp} °C` : "–", g.wh_per_min != null ? `${g.wh_per_min} Wh` : "–",
      g.older ? `${g.older} · ${g.older_s_per_min} s` : "–"];
    tr.innerHTML = cells.map(() => "<td></td>").join("");
    $$("td", tr).forEach((td, i) => { td.textContent = cells[i]; });
    if (g.pressure) $$("td", tr)[7].classList.add("warn");
    t.appendChild(tr);
  }
}

hwPoll();

// ------------------------------------------------------------------ this page (M9b)
// Look (dark / light / like Windows), a sound and/or a Windows notification when the whole line is done, keys, and
// forms that remember what you typed. All kept in this browser; the server knows nothing of it.
const lightQuery = window.matchMedia("(prefers-color-scheme: light)");
function applyTheme(choice) {
  const light = choice === "light" || (choice === "system" && lightQuery.matches);
  document.documentElement.dataset.theme = light ? "light" : "dark";
  requestAnimationFrame(() => {  // canvases take their colours when drawn: draw them again
    redrawWaves();
    if (hw.data && !hwPanel.hidden && hw.data.history) renderHwPanel(hw.data);
  });
}
const pageSet = {
  theme: store.get("ace.theme") || "dark",
  sound: store.get("ace.sound") !== "off",          // on unless switched off
  notify: store.get("ace.notify") === "on",         // off unless switched on (the browser asks first)
};
applyTheme(pageSet.theme);
lightQuery.addEventListener("change", () => { if (pageSet.theme === "system") applyTheme("system"); });
$("#set-theme").value = pageSet.theme;
$("#set-sound").checked = pageSet.sound;
$("#set-notify").checked = pageSet.notify && "Notification" in window && Notification.permission === "granted";
$("#set-theme").addEventListener("change", () => {
  pageSet.theme = $("#set-theme").value;
  store.set("ace.theme", pageSet.theme);
  applyTheme(pageSet.theme);
});
$("#set-sound").addEventListener("change", () => {
  pageSet.sound = $("#set-sound").checked;
  store.set("ace.sound", pageSet.sound ? "on" : "off");
  if (pageSet.sound) chime();  // so you hear what it sounds like
});
$("#set-notify").addEventListener("change", async () => {
  const box = $("#set-notify");
  if (box.checked) {
    if (!("Notification" in window)) { box.checked = false; $("#set-msg").textContent = "This browser has no notifications."; return; }
    const p = await Notification.requestPermission();
    if (p !== "granted") {
      box.checked = false;
      $("#set-msg").textContent = "The browser did not allow notifications. Allow them in the browser's site settings for 127.0.0.1, then try again.";
      return;
    }
  }
  pageSet.notify = box.checked;
  store.set("ace.notify", pageSet.notify ? "on" : "off");
  $("#set-msg").textContent = pageSet.notify ? "You get a notification when all jobs are done." : "";
});

// A soft two-note chime, made here (no sound file).
let audioCtx = null;
function chime() {
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === "suspended") audioCtx.resume();
    const t0 = audioCtx.currentTime;
    [[659.25, 0], [987.77, 0.16]].forEach(([f, at]) => {
      const o = audioCtx.createOscillator();
      const g = audioCtx.createGain();
      o.type = "sine";
      o.frequency.value = f;
      g.gain.setValueAtTime(0, t0 + at);
      g.gain.linearRampToValueAtTime(0.18, t0 + at + 0.02);
      g.gain.exponentialRampToValueAtTime(0.001, t0 + at + 0.6);
      o.connect(g).connect(audioCtx.destination);
      o.start(t0 + at);
      o.stop(t0 + at + 0.65);
    });
  } catch (_) { /* no sound: never break the page for it */ }
}

// The line: told once, when the last job is done (not for each job: a batch or a benchmark would ring 8 times).
const line = { busy: null, jobs: new Map() };
function watchLine(q) {
  const busy = q.some((j) => j.state === "queued" || j.state === "running");
  for (const j of q) if (busy || line.jobs.has(j.id)) line.jobs.set(j.id, j);
  if (line.busy && !busy) lineDone();
  if (!busy && line.busy !== null) line.jobs = new Map();
  line.busy = busy;
}
function lineDone() {
  const jobs = [...line.jobs.values()];
  const done = jobs.filter((j) => j.state === "done");
  const failed = jobs.filter((j) => j.state === "error").length;
  const songs = done.reduce((a, j) => a + (j.entries || []).length, 0);
  const bench = done.length && done.every((j) => (j.title || "").startsWith("Benchmark"));
  const head = failed && !done.length ? "Failed" : "Done";
  const body = bench ? "The benchmark is done." : [
    songs ? `${songs} new ${songs === 1 ? "song" : "songs"}` : done.length ? `${done.length} done` : "",
    failed ? `${failed} failed` : "",
    done.length === 1 && done[0].title ? `“${done[0].title}”` : "",
  ].filter(Boolean).join(" · ") || "The line is empty.";
  if (pageSet.sound) chime();
  if (pageSet.notify && "Notification" in window && Notification.permission === "granted" &&
      (document.hidden || !document.hasFocus())) {
    try {
      const n = new Notification(`Biniru Music Lab: ${head}`, { body, tag: "ace-line" });
      n.onclick = () => { window.focus(); n.close(); };
    } catch (_) { /* a notification that fails is not worth an error */ }
  }
}

// Keys. Not while typing in a field (except Ctrl+Enter, which is meant for just that), not while Compare is open
// (it has its own keys), and not on a focused button (Space then presses the button, as it should).
document.addEventListener("keydown", (e) => {
  if (window.lyricVideoActive && window.lyricVideoActive()) return;  // L3: a lyric video tab is in front, the studio is not
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
    const form = FORM_OF_MODE[activeMode];
    if (form) { e.preventDefault(); form.requestSubmit(); }
    return;
  }
  if ($("#compare-dialog").open || !$("#studio-down").hidden || e.altKey || e.ctrlKey || e.metaKey) return;
  const t = e.target;
  if (t.closest && t.closest("input, textarea, select, [contenteditable], button, a")) return;
  if (e.key === " ") {
    const m = state.library.find((x) => x.id === state.playing) || visibleEntries()[0];
    if (m) { e.preventDefault(); togglePlay(m); }
  } else if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && state.playing && player.src) {
    e.preventDefault();
    player.currentTime = Math.max(0, Math.min((player.duration || 0) - 0.1, player.currentTime + (e.key === "ArrowLeft" ? -5 : 5)));
  } else if (e.key === "/") {
    e.preventDefault();
    for (const p of sidePanels()) if (!p.hidden) closeSide(p);
    $("#lib-search").focus();
  } else if (e.key === "Escape") {
    for (const p of sidePanels()) if (!p.hidden) closeSide(p);
  }
});

// Forms that remember what you typed, per tab. Not the uploaded song's own fields (start, end, caption: the song is
// not chosen any more after closing) nor the preset lists (choosing one fills the style box).
const FORM_SKIP = new Set(["preset", "start", "end", "source_caption"]);
function formFields(form) {
  return [...form.elements].filter((el) => el.name && !FORM_SKIP.has(el.name) &&
    !["file", "hidden", "button", "submit", "reset"].includes(el.type));
}
function formData(form) {
  const out = {};
  for (const el of formFields(form)) out[el.name] = el.type === "checkbox" ? el.checked : el.value;
  return out;
}
// M10: in a project its settings keep the forms (on the server); without one, this browser keeps them, as before.
function saveForm(mode) {
  if (state.projects.active) { scheduleProjectSave(); return; }
  store.set(`ace.form.${mode}`, JSON.stringify(formData(FORM_OF_MODE[mode])));
}
// byMode: the forms of a project ({create: {...}, remix: {...}, cover: {...}}); none = what this browser kept.
function restoreForms(byMode = null) {
  for (const [mode, form] of Object.entries(FORM_OF_MODE)) {
    let saved = null;
    if (byMode) saved = byMode[mode] || null;
    else try { saved = JSON.parse(store.get(`ace.form.${mode}`) || "null"); } catch (_) { saved = null; }
    if (!saved) continue;
    const changed = [];
    for (const el of formFields(form)) {
      if (!(el.name in saved)) continue;
      if (el.type === "checkbox") el.checked = !!saved[el.name];
      else if (el.tagName === "SELECT" && ![...el.options].some((o) => o.value === saved[el.name])) continue;
      else el.value = saved[el.name];
      changed.push(el);
    }
    // the parts of the form that follow a field (Auto length, the style budget, …) update themselves
    for (const el of changed) {
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    }
  }
}
for (const [mode, form] of Object.entries(FORM_OF_MODE)) {
  let timer = null;
  const later = () => { clearTimeout(timer); timer = setTimeout(() => saveForm(mode), 400); };
  form.addEventListener("input", later);
  form.addEventListener("change", later);
}

// ------------------------------------------------------------------ projects (M10)
// 17 Dec (M10, options A and B as proposed): a project = a name, notes, its own songs and its own
// settings. The server keeps which one is chosen, and new songs and imports go into it. A: switching puts the project's
// settings back by itself (model, decoder, sound, tab and the three forms). B: an exported project zip can be imported
// again, here or on another PC. Without a project the forms stay in this browser, as before (M9b).
const pjPanel = $("#project-panel");
const projectOf = (id) => state.projects.items.find((p) => p.id === id);
const activeProject = () => projectOf(state.projects.active);
const songsIn = (id) => state.library.filter((m) => m.project === id).length;
const nSongs = (n) => `${n} song${n === 1 ? "" : "s"}`;
const sortProjects = () => state.projects.items.sort((a, b) => a.name.localeCompare(b.name));
let pjTimer = null;
let pjPendingFor = "";   // the project whose settings still have to be saved
let pjApplying = false;  // a project's settings are being put on screen: that is no change to save
let notesPending = null; // {id, notes} still to be saved
let notesTimer = null;

async function loadProjects() {
  try { state.projects = await api("/api/projects"); } catch (_) { return; }
  paintProjectButton();
  renderProjectPanel();
  renderLibrary();
}
// 18 Dec: the list next to "Projects…" was double, it goes; the button says which project you are in (new songs
// go into it), and you choose one in the panel behind it.
function paintProjectButton() {
  const p = activeProject();
  const b = $("#open-project");
  b.textContent = p ? `Project: ${p.name}` : "Projects…";
  b.classList.toggle("in-project", !!p);
  b.title = p ? `New songs go into “${p.name}”. Click to choose another project, notes, export and import`
    : "Choose a project, notes, export and import";
}
// What is on screen, kept per project
function settingsNow() {
  const snd = soundSelect();
  return { tab: activeMode, model: modelSelect.value, decoder: decoderSelect.value,
    lokr: snd ? snd.value : "", lokr_scale: snd ? Number(soundScale().value) : 1,
    forms: Object.fromEntries(Object.entries(FORM_OF_MODE).map(([mode, form]) => [mode, formData(form)])) };
}
function scheduleProjectSave() {
  const id = state.projects.active;
  if (!id || pjApplying) return;
  pjPendingFor = id;
  clearTimeout(pjTimer);
  pjTimer = setTimeout(flushProjectSave, 800);
}
async function flushProjectSave() {
  clearTimeout(pjTimer);
  const id = pjPendingFor;
  pjPendingFor = "";
  if (!id) return;
  const settings = settingsNow();
  const p = projectOf(id);
  if (p) p.settings = settings;
  try { await api(`/api/projects/${id}`, { method: "PATCH", json: { settings } }); } catch (_) { /* deleted meanwhile */ }
}
async function flushNotes() {
  clearTimeout(notesTimer);
  const n = notesPending;
  notesPending = null;
  if (!n) return;
  try { await api(`/api/projects/${n.id}`, { method: "PATCH", json: { notes: n.notes } }); }
  catch (e) { $("#pj-msg").textContent = `The notes were not saved: ${e.message}`; }
}
modelSelect.addEventListener("change", scheduleProjectSave);
decoderSelect.addEventListener("change", scheduleProjectSave);
soundBox.addEventListener("change", scheduleProjectSave);
soundBox.addEventListener("input", scheduleProjectSave);
document.addEventListener("ace:tab", scheduleProjectSave);
document.addEventListener("submit", scheduleProjectSave, true);  // what was made with, also after a recipe filled the form
// Closing the page within a second of a change: still saved (keepalive outlives the page)
window.addEventListener("pagehide", () => {
  const send = (id, body) => fetch(`/api/projects/${id}`, { method: "PATCH", keepalive: true,
    headers: { ...OWN, "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (pjPendingFor) { send(pjPendingFor, { settings: settingsNow() }); pjPendingFor = ""; }
  if (notesPending) { send(notesPending.id, { notes: notesPending.notes }); notesPending = null; }
});
function applySettings(s) {
  pjApplying = true;
  try {
    if (s.model && cardOfModel(s.model) && s.model !== modelSelect.value) chooseModel(s.model);
    if (s.decoder && [...decoderSelect.options].some((o) => o.value === s.decoder && !o.hidden)) decoderSelect.value = s.decoder;
    const snd = soundSelect();
    if (snd) {
      snd.value = [...snd.options].some((o) => o.value === (s.lokr || "")) ? s.lokr || "" : "";
      if (s.lokr_scale != null) { soundScale().value = s.lokr_scale; soundScale().dispatchEvent(new Event("input")); }
      syncModel();  // which sounds fit this model
    }
    restoreForms(s.forms || {});  // after the model: a new kind of model resets Versions
    if (s.tab && FORM_OF_MODE[s.tab] && s.tab !== activeMode) showTab(s.tab);
    syncTrigger();
    checkFit();
  } finally { pjApplying = false; }
}
async function switchProject(id) {
  if (id === state.projects.active) return;
  // first keep what is on screen where it belongs: the project it was, or this browser
  if (state.projects.active) { pjPendingFor = state.projects.active; await flushProjectSave(); }
  else leaveNoProject();
  await flushNotes();
  try { state.projects.active = (await api("/api/projects/active", { json: { id } })).active; }
  catch (e) { showError(e.message); await loadProjects(); return; }
  const p = activeProject();
  if (!p) backToNoProject();
  else if (p.settings && p.settings.forms) applySettings(p.settings);
  else { pjPendingFor = p.id; await flushProjectSave(); }       // a new project starts with what is on screen
  state.libScope = "project";
  paintProjectButton();
  renderProjectPanel();
  renderLibrary();
}
// "No project" is a place of its own too: what was on screen there comes back, kept in this browser
function leaveNoProject() {
  Object.keys(FORM_OF_MODE).forEach((mode) => store.set(`ace.form.${mode}`, JSON.stringify(formData(FORM_OF_MODE[mode]))));
  store.set("ace.noproject", JSON.stringify(settingsNow()));
}
function backToNoProject() {
  let s = null;
  try { s = JSON.parse(store.get("ace.noproject") || "null"); } catch (_) { s = null; }
  if (s && s.forms) applySettings(s); else restoreForms();
}
async function newProject() {
  const name = await askText("New project", "", { label: "Name", ok: "Create" });
  if (!name || !name.trim()) return null;
  try {
    const p = await api("/api/projects", { json: { name } });
    state.projects.items.push(p);
    sortProjects();
    await switchProject(p.id);
    return p;
  } catch (e) { showError(e.message); return null; }
}
// The library: with a project chosen, its songs; one click shows them all
function renderScope() {
  if (!pjPanel.hidden) renderProjectPanel();  // its song counts follow the library
  const bar = $("#proj-scope");
  const p = activeProject();
  bar.hidden = !p || !!state.playlist;
  if (bar.hidden) return;
  const only = state.libScope === "project";
  $("span", bar).textContent = only ? `Project “${p.name}”` : `All songs (project “${p.name}” is chosen)`;
  $("button", bar).textContent = only ? "Show all songs" : `Only “${p.name}”`;
}
$("#proj-scope button").addEventListener("click", () => {
  state.libScope = state.libScope === "project" ? "all" : "project";
  renderLibrary();
});
function askProject(m, btn) {  // Edit ▾ › Move to project…
  const go = async (id) => {
    try {
      Object.assign(m, await api(`/api/library/${m.id}/project`, { method: "PUT", json: { project: id } }));
      if (!id) delete m.project;
    } catch (e) { showError(e.message); }
    renderLibrary();
    renderProjectPanel();
  };
  openMenu(btn, [
    { label: `${m.project ? "" : "✓ "}No project`, run: () => go("") },
    ...state.projects.items.map((p) => ({ label: `${m.project === p.id ? "✓ " : ""}${p.name}`, run: () => go(p.id) })),
    { label: "New project…", run: async () => {
      const name = await askText("New project", "", { label: "Name", ok: "Create and move the song" });
      if (!name || !name.trim()) return;
      try {
        const p = await api("/api/projects", { json: { name } });
        state.projects.items.push(p);
        sortProjects();
        paintProjectButton();
        await go(p.id);
      } catch (e) { showError(e.message); }
    } }]);
}
// The panel in the library's place: this project (name, notes, export, delete) and all projects (choose, new, import)
function renderProjectPanel() {
  const p = activeProject();
  $("#pj-current").hidden = !p;
  $("#pj-none").hidden = !!p;
  if (p) {
    if (document.activeElement !== $("#pj-name")) $("#pj-name").value = p.name;
    if (document.activeElement !== $("#pj-notes")) $("#pj-notes").value = p.notes || "";
    $("#pj-info").textContent = `${nSongs(songsIn(p.id))} · started ${(p.created || "").slice(0, 10)} · what you make now goes into this project.`;
    for (const a of ["none", "mp3", "wav"]) $(`#pj-exp-${a}`).href = `/api/projects/${p.id}/export?audio=${a}`;
  }
  const list = $("#pj-list");
  list.innerHTML = state.projects.items.length ? "" : `<p class="hint">No projects yet.</p>`;
  // 18 Dec: the list in the header is gone, so "No project" is chosen here too (else there was no way back)
  const rows = state.projects.items.length
    ? [{ id: "", name: "No project", what: "songs go into no project" }, ...state.projects.items] : [];
  for (const q of rows) {
    const on = q.id === (state.projects.active || "");
    const row = document.createElement("div");
    row.className = `pj-item${on ? " on" : ""}${q.id ? "" : " pj-none"}`;
    row.innerHTML = `<strong></strong><span class="dim"></span><button type="button" class="chip"></button>`;
    $("strong", row).textContent = q.name;
    $(".dim", row).textContent = q.id ? nSongs(songsIn(q.id)) : q.what;
    const b = $("button", row);
    b.textContent = on ? "Chosen" : "Choose";
    b.disabled = on;
    b.addEventListener("click", () => switchProject(q.id));
    list.appendChild(row);
  }
}
$("#open-project").addEventListener("click", () => {
  if (!pjPanel.hidden) { closeSide(pjPanel); return; }
  $("#pj-msg").textContent = "";
  renderProjectPanel();
  showSide(pjPanel);
});
$("#pj-close").addEventListener("click", () => closeSide(pjPanel));
$("#pj-new").addEventListener("click", newProject);
$("#pj-name").addEventListener("change", async (e) => {
  const p = activeProject();
  if (!p) return;
  try { Object.assign(p, await api(`/api/projects/${p.id}`, { method: "PATCH", json: { name: e.target.value } })); }
  catch (err) { showError(err.message); e.target.value = p.name; return; }
  sortProjects();
  paintProjectButton();
  renderProjectPanel();
  renderLibrary();
});
$("#pj-notes").addEventListener("input", (e) => {
  const p = activeProject();
  if (!p) return;
  p.notes = e.target.value;
  notesPending = { id: p.id, notes: p.notes };
  clearTimeout(notesTimer);
  notesTimer = setTimeout(flushNotes, 600);
});
$("#pj-delete").addEventListener("click", async () => {
  const p = activeProject();
  if (!p) return;
  const n = songsIn(p.id);
  if (!(await askConfirm("Delete this project?", `“${p.name}”: ${n === 1 ? "its song stays" : `its ${n} songs stay`} in your library, in no project.`, { ok: "Delete", danger: true }))) return;
  clearTimeout(pjTimer);
  pjPendingFor = "";
  notesPending = null;
  try { await api(`/api/projects/${p.id}`, { method: "DELETE" }); } catch (e) { showError(e.message); }
  state.library.forEach((m) => { if (m.project === p.id) delete m.project; });
  await loadProjects();
  backToNoProject();  // "No project" again: what this browser kept for it
});
$("#pj-import").addEventListener("click", () => $("#pj-import-input").click());
$("#pj-import-input").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  const msg = $("#pj-msg");
  const btn = $("#pj-import");
  btn.disabled = true;
  msg.textContent = `Importing ${file.name}…`;
  try {
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch("/api/projects/import", { method: "POST", body: fd, headers: OWN });
    const r = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof r.detail === "string" ? r.detail : "The import failed.");
    await loadLibrary();
    await loadProjects();
    await switchProject(r.project.id);
    msg.textContent = `Imported “${r.project.name}”: ${nSongs(r.songs)}` + (r.without_audio
      ? `. ${nSongs(r.without_audio)} had no audio in the zip: their recipes are in its project.json.` : ".");
  } catch (err) { msg.textContent = err.message; } finally { btn.disabled = false; }
});

// ------------------------------------------------------------------ the studio itself (M11)
// Quit, Restart and the log, here and on the icon by the clock (app/launcher.py). Every 15 s the page asks
// /api/studio: "updated" = the Python files changed while the studio ran (a restart is needed); no answer twice = it
// stopped; another "boot" = it restarted, so the page reloads (its own files may be new too).
const NAME = "Biniru Music Lab";
const studio = { boot: "", info: null, misses: 0, down: "" };
function showDown(kind) {
  studio.down = kind;
  const [title, text] = {
    restart: [`Restarting ${NAME}…`, "This page reloads by itself as soon as it is back."],
    quit: [`${NAME} has stopped`, "The graphics card is free. You can close this tab. To start again, double-click "
      + "Start-BiniruMusicLab.bat: this page comes back by itself."],
    gone: [`${NAME} is not running`, "It was closed, or it stopped. Start it with Start-BiniruMusicLab.bat: this page "
      + "comes back by itself. Did it stop on its own? Then the log says why: logs\\music-lab.log in the studio folder."],
    slow: [`${NAME} does not come back`, "Right-click its icon by the clock (not there? click the ^ arrow next to the "
      + "clock), then Show the log. Or open logs\\music-lab.log in the studio folder. Start it again with "
      + "Start-BiniruMusicLab.bat: this page comes back by itself."],
  }[kind];
  $("#down-title").textContent = title;
  $("#down-text").textContent = text;
  $("#studio-down").hidden = false;
  $(".studio-down-card").focus();  // I8: a screen reader reads it; Space no longer plays music behind it
}
function paintStudio() {
  const s = studio.info;
  if (!s) return;
  $("#studio-version").textContent = `version ${s.version}`;
  $("#update-bar").hidden = !s.updated;
  $("#update-restart").hidden = !s.supervised;
  $("#studio-restart").disabled = !s.supervised;
  $("#studio-restart").title = s.supervised ? "" : "Started without Start-BiniruMusicLab.bat: close it and start it again.";
  $("#studio-log").disabled = $("#studio-log-folder").disabled = !s.log;
}
async function watchStudio() {
  let wait = 15000;
  try {
    const s = await api("/api/studio");
    if (studio.boot && s.boot !== studio.boot) { location.reload(); return; }  // it restarted: new page too
    studio.boot = s.boot;
    studio.info = s;
    studio.misses = 0;
    if (studio.down === "gone") { studio.down = ""; $("#studio-down").hidden = true; }  // it was only slow
    paintStudio();
  } catch (_) {
    studio.misses += 1;
    if (!studio.down && studio.misses >= 2) showDown("gone");
    wait = 2000;
  }
  if (studio.down) wait = 1000;
  setTimeout(watchStudio, wait);
}
async function stopStudio(what) {  // "quit" or "restart"
  const restart = what === "restart";
  const run = (state.queue || []).find((j) => j.state === "running");
  const waiting = (state.queue || []).filter((j) => j.state === "queued").length;
  let text = restart ? "The studio closes and starts again; this page reloads by itself."
    : "The studio stops and the graphics card is free again. Start it again with Start-BiniruMusicLab.bat.";
  if (run) {
    text = `A song is being made right now. It starts again from the beginning ${restart ? "after the restart"
      : "next time you start the studio"}${waiting ? `; the ${waiting} waiting stay in line` : ""}. ` + text;
  }
  const ok = await askConfirm(restart ? `Restart ${NAME}?` : `Quit ${NAME}?`, text,
    { ok: restart ? "Restart" : "Quit", danger: !!run });
  if (!ok) return;
  try { await api(`/api/studio/${what}`, { method: "POST" }); } catch (e) { showError(e.message); return; }
  showDown(restart ? "restart" : "quit");
  if (restart) setTimeout(() => { if (studio.down === "restart") showDown("slow"); }, 120000);
}
$("#studio-restart").addEventListener("click", () => stopStudio("restart"));
$("#update-restart").addEventListener("click", () => stopStudio("restart"));
$("#studio-quit").addEventListener("click", () => stopStudio("quit"));
$("#studio-log").addEventListener("click", async () => {
  const msg = $("#studio-msg");
  try {
    const { text } = await api("/api/studio/log");
    try {
      await navigator.clipboard.writeText(text);
      msg.textContent = "The log is copied. Check it before you share it: it can contain folder names from this PC.";
    } catch (_) { showCopy(text); }
  } catch (e) { msg.textContent = e.message; }
});
$("#studio-log-folder").addEventListener("click", async () => {
  try { await api("/api/studio/log/folder", { method: "POST" }); } catch (e) { $("#studio-msg").textContent = e.message; }
});
watchStudio();

// ------------------------------------------------------------------ start
// The pill top right. UX-review 18 Dec: it said "Ready" in green on a fresh install that had only YuE2 (while Models &
// settings showed a red ✗ for the starter pack), and also while a job was running. The tab title shows the job too.
const downloading = () => lastModels && lastModels.items.find((i) => i.download && i.download.state === "running");
// U2 (1.2.1): Flash alone is enough to make music (sung or instrumental): no orange "get the starter pack" pill and no
// Models panel at every start. Only Remix needs ACE-Step, and the Remix tab says so with its own button.
const flashOnly = (s) => !!(s && !s.ace_installed && s.flash && s.flash.available);
function paintPill() {
  const s = state.status;
  const pill = $("#model-status");
  if (!s) return;
  const run = (state.queue || []).find((j) => j.state === "running");
  const waiting = (state.queue || []).filter((j) => j.state === "queued").length;
  const set = (text, cls, title = "") => { pill.textContent = text; pill.className = `pill ${cls}`; pill.title = title; };
  if (s.loading_error) set("Models failed to load", "bad", s.loading_error);
  else if (run) {
    const pct = Math.round((run.progress || 0) * 100);
    set(`${run.kind === "read" ? "Reading the song" : run.kind === "timing" ? "Timing the lyrics" : "Making"}… ${pct} %${waiting ? ` · ${waiting} waiting` : ""}`, "busy");
  } else if (downloading()) {
    const d = downloading();
    set(`Downloading ${d.label}… ${Math.round((d.download.progress || 0) * 100)} %`, "busy", "Models & settings › Models shows the details.");
  } else if (yueRunning(lastModels)) {
    const y = lastModels.yue2_install;
    set(`Installing YuE2… step ${y.step || 0} of ${y.steps || 8}`, "busy", "Models & settings › Models shows the details.");
  } else if (flashRunning(lastModels)) {
    const f = lastModels.flash.install;
    set(`Installing ACE Music v1 Flash… step ${f.step || 0} of ${f.steps || 7}`, "busy", "Models & settings › Models shows the details.");
  } else if (!s.ace_installed && !s.models.length) set("No model installed yet", "bad");
  else if (!s.ace_installed && !flashOnly(s)) set("No ACE-Step yet · get the starter pack", "warn",
    "No ACE-Step model yet: Create without singing and Remix need it. Models & settings › starter pack.");
  else if (s.ready) set("Ready · runs on this PC only", "ready",
    flashOnly(s) ? "Remix needs an ACE-Step model: Models & settings › Models › starter pack." : "");
  else set("Loading models…", "");
  const pct = run ? `${Math.round((run.progress || 0) * 100)} % · ` : "";
  document.title = `${pct}Biniru Music Lab`;
}
async function refreshStatus() {
  try {
    const s = await api("/api/status");
    const first = !state.status;
    state.status = s;
    $("#flash-credit").hidden = !(s.flash && s.flash.available);  // v1.2: stays in the top bar while Flash is there
    paintPill();
    if (first) {
      fillLokr();
      fillMethods();
      fillModels();
      fillPresets();
      loadPresetData();  // your own prompts and the genre templates join the preset lists when they come
      pollQueue();  // jobs from before (another tab, or back in line after a restart)
      // M9b: what was typed last time (the preset lists and models are filled now); M10: in a project, its settings
      await loadProjects();
      const pj = activeProject();
      if (pj && pj.settings && pj.settings.forms) applySettings(pj.settings); else restoreForms();
      checkFit();   // M8a: the model is chosen now
      renderLibrary();  // model names for the cards came with this status
      // U5 (1.2.1): an install or download that runs since before this page (a reload): follow it, so the pill shows
      // it and its end is told
      if (s.downloading || [s.cover, s.flash].some((x) => x && x.install && x.install.state === "running")) pollModels();
      if (!s.ace_installed && !flashOnly(s)) {  // a fresh install: say what to do first instead of an empty model chooser
        openModels("No ACE-Step model is installed yet. Download the starter pack below (10.1 GB) to start making music.");
      }
    }
    if (!s.ready && !s.loading_error) setTimeout(refreshStatus, 2000);
    else { createBudget(); remixBudget(); }
  } catch (e) {
    $("#model-status").textContent = "Server not reachable";
    $("#model-status").className = "pill bad";
    setTimeout(refreshStatus, 3000);
  }
}
refreshStatus();
loadLibrary().then(() => {
  syncFilterUI();
  renderLibrary();
  if (window.lyricVideoRestore) window.lyricVideoRestore();  // L3: the lyric videos that were open before the restart
});
loadCollections();
loadPlaylists();
updateBatchTotals();
