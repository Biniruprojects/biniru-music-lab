"use strict";
// LRC module L3 + L4 (21 Dec 2026): the Lyric Video tab, and the engine that draws and codes the video in this page.
//
// L3: tabs at the top of the studio, like a browser: Library · Lyric video — Song A · … (feedback, 21 Dec: "de module
// kan wel een tabblad worden dat dan het hele scherm in beslag neemt, dan kan je via de tabs terug naar je library en
// kan een lrc project blijven open staan"). Each tab is the project of one song; everything saves by itself
// (library/<song>/lyricvideo.json) and a restart opens the same tabs. The timing editor (lyric-editor.js) sits in the
// tab under the preview. Render draws every frame with WebGL2, codes it on the graphics card (WebCodecs, H.264) and
// sends it to the server in parts while it is made; ffmpeg puts the song's sound under it there. The card is shared
// with the job line: a render waits for a song that is being made, and the line waits for a render.
//
// L4: the letters. Four OFL fonts come with the studio (web/fonts); scripts they do not have (Chinese, Korean, …) fall
// back to the fonts of Windows, which are used here and never shipped. Each word becomes a signed distance field (our
// own code below: the exact Euclidean distance transform of Felzenszwalb and Huttenlocher), so it is sharp at 4K and
// glow and shadow come from the shader. Layout per format: 16:9 up to 2 rows, 1:1 up to 3, 9:16 up to 4 with the
// bottom 20 % and the right 15 % free for the buttons of TikTok and Shorts. A line that does not fit (fast rap) is
// split into pages that each show when their first word is sung.
//
// L5: the looks. A look is a folder with look.json and its own GLSL (web/looks, checked by app/looks.py): a background
// shader, the typography (our own styles, with settings), a camera and up to two post shaders. Every shader gets the
// same few numbers (time, bass, mid, high, kick, chorus, progress, palette, size) and nothing else. A shader that does
// not compile, or that makes the card take back the drawing surface, switches its look off and Plain takes over.
//
// L6: two more looks. Kinetic Type (the typography style "justified-stack": every row as wide as the box, the sung word
// bigger, long notes stretched, the chorus turned inside out) and Particle Words (the layer type "particles" and the style
// "particle-form": the test of 20 Dec, rewritten so a particle's place follows from the time alone). The camera now works
// in the vertex shaders, for the words and the particles, with a light turn in depth.
//
// L7: the last three looks. Neon Grid (chrome letters: a fill in the text shader), Tunnel Flight (the style "flyby", and
// u_travel / u_speed: a distance that grows as fast as the music, worked out once for the whole song) and Liquid Dream
// (the style "liquid-break": the letters ripple in the text shader and break through sharp when sung).
// Uses the page's helpers from app.js: $, api, state, openAsk, askConfirm, showError, esc, player, loadLibrary,
// timeLyrics, download, fmtTime.

(() => {
  // ================================================================== formats, fonts, looks
  const FPS = 30;
  const SIZES = {
    "16:9": { "1080p": [1920, 1080], "4k": [3840, 2160] },
    "9:16": { "1080p": [1080, 1920], "4k": [2160, 3840] },
    "1:1": { "1080p": [1080, 1080], "4k": [2160, 2160] },
  };
  // Layout in a frame of 1080 "design pixels" on the short side; safe = the box text stays in [left, top, right, bottom]
  const FORMATS = {
    "16:9": { label: "16:9", note: "YouTube, screens", safe: [0.07, 0.12, 0.93, 0.88], rows: 2, max: 140, min: 54 },
    "9:16": { label: "9:16", note: "TikTok, Shorts, Reels", safe: [0.07, 0.10, 0.85, 0.80], rows: 4, max: 128, min: 52 },
    "1:1": { label: "1:1", note: "Instagram", safe: [0.08, 0.10, 0.92, 0.90], rows: 3, max: 128, min: 50 },
  };
  const FONTS = [
    { key: "anton", label: "Anton", note: "heavy, narrow", family: "LV Anton", file: "Anton-Regular.ttf", weight: 400,
      range: "400", upper: true, lh: 1.08 },
    { key: "montserrat", label: "Montserrat", note: "wide", family: "LV Montserrat", file: "Montserrat.ttf", weight: 800,
      range: "100 900", lh: 1.2 },
    { key: "nunito", label: "Nunito", note: "round", family: "LV Nunito", file: "Nunito.ttf", weight: 800,
      range: "200 1000", lh: 1.2 },
    { key: "playfair", label: "Playfair Display", note: "serif", family: "LV Playfair", file: "PlayfairDisplay.ttf",
      weight: 700, range: "400 900", lh: 1.22 },
  ];
  const FALLBACK = '"Segoe UI", "Microsoft YaHei", "Yu Gothic", "Malgun Gothic", "Nirmala UI", sans-serif';
  const fontOf = (key) => FONTS.find((f) => f.key === key) || FONTS[1];
  const css = (f, px) => `${f.weight} ${px}px "${f.family}", ${FALLBACK}`;

  // L5: the looks come from the server, checked (app/looks.py, format in docs/LOOK-FORMAT.md). A look only chooses
  // from our own layer types; its GLSL is the one part that is the maker's own. A look that does not compile or that
  // stops the card is switched off for this visit (badLooks) and Plain takes its place.
  let LOOKS = [];
  let looksSkipped = [];
  let looksLoad = null;
  // key -> why it was switched off. Kept in this browser (review 22 Dec: a look that stops the card came back at every
  // visit); its card offers "Try again".
  const badLooks = new Map();
  const keepBad = () => { try { localStorage.setItem("lv.badLooks", JSON.stringify(Object.fromEntries(badLooks))); } catch (_) { /* not kept */ } };
  try { for (const [k, v] of Object.entries(JSON.parse(localStorage.getItem("lv.badLooks") || "{}"))) badLooks.set(k, String(v)); } catch (_) { /* none */ }
  // The first picture of every look is waited for (gl.finish) under its own name, so a shader that stops the card is
  // caught by name. When the whole page went down during that first picture, the name is still here at the next start.
  const probed = new Set();
  try { for (const k of JSON.parse(localStorage.getItem("lv.probed") || "[]")) probed.add(String(k)); } catch (_) { /* none */ }
  const keepProbed = () => { try { localStorage.setItem("lv.probed", JSON.stringify([...probed])); } catch (_) { /* not kept */ } };
  // 1.2.1 (audit 23 Dec): a look that is not the studio's own (a zip, the community, made with AI) draws its first
  // picture only while the graphics card makes nothing. A shader that is far too heavy can make Windows restart the
  // graphics driver, and a song being made would stop with it. Once it drew a picture here, it draws like every look.
  const cardBusy = () => ((typeof state !== "undefined" && state.queue) || []).some((j) => j.state === "running");
  const mustWait = (l) => !!l && !!l.own && !probed.has(l.key) && cardBusy();
  let lastProbe = null;  // { look, at }
  const culprit = () => (lastProbe && performance.now() - lastProbe.at < 3000 ? lastProbe.look : null);
  const heavyWhy = (l) => `“${l.name}” made the graphics card take back its drawing surface (a shader that is too heavy can do that).`;
  try {
    const k = localStorage.getItem("lv.probing");
    if (k) { localStorage.removeItem("lv.probing"); badLooks.set(k, "The page stopped while this look drew its first picture."); keepBad(); }
  } catch (_) { /* none */ }
  let lastBadAt = 0;
  const lookOf = (key) => (!badLooks.has(key) && LOOKS.find((l) => l.key === key)) || LOOKS.find((l) => l.key === "plain") || LOOKS[0];
  const layerOf = (look, type) => look.layers.find((l) => l.type === type) || null;
  const postsOf = (look) => look.layers.filter((l) => l.type === "post");
  function loadLooks(fresh = false) {
    if (!looksLoad || fresh) {
      looksLoad = api("/api/lyricvideo/looks").then((r) => { LOOKS = r.looks || []; looksSkipped = r.skipped || []; })
        .catch((e) => { looksLoad = null; throw e; });
    }
    return looksLoad;
  }
  class LookError extends Error {
    constructor(look, why) { super(why); this.look = look; }
  }
  const MADE_WITH = "Made with Biniru Music Lab";
  const MADE_SECONDS = 2.0;

  const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
  const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
  const smooth = (a, b, x) => { const t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };
  const mix = (a, b, m) => a.map((v, i) => v + (b[i] - v) * m);
  // [Pre-Chorus] and [Post-Chorus] lead to and away from the chorus: not one themselves (review 22 Dec)
  const isChorus = (section) => /chorus|hook|refrain|drop/i.test(section || "") && !/\b(pre|post)[- ]?chorus/i.test(section || "");
  const make = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };

  // ================================================================== fonts
  const fontLoads = {};
  function loadFont(f) {
    if (!fontLoads[f.key]) {
      const face = new FontFace(f.family, `url(/web/fonts/${f.file})`, { weight: f.range });
      document.fonts.add(face);
      fontLoads[f.key] = face.load().catch(() => null);  // missing: the fallback fonts draw it
    }
    return fontLoads[f.key];
  }
  const loadAllFonts = () => Promise.all(FONTS.map(loadFont));

  // ================================================================== signed distance fields (our own code)
  const SDF_PX = 128;     // the size a word is drawn at for its distance field
  const SPREAD = 16;      // pixels of distance on each side of the edge that the field holds
  const BIG = 1e20;

  // Squared distance transform of one row or column (Felzenszwalb & Huttenlocher 2012, "Distance Transforms of
  // Sampled Functions"): the lower envelope of parabolas rooted at every sample.
  // z[0] = -BIG never gets passed: with f at most BIG, s stays above -BIG / 2, so k never drops below 0.
  function edt1(f, n, d, v, z) {
    let k = 0;
    v[0] = 0; z[0] = -BIG; z[1] = BIG;
    const cross = (q, r) => (f[q] + q * q - (f[r] + r * r)) / (2 * q - 2 * r);  // where parabolas q and r meet
    for (let q = 1; q < n; q++) {
      let s = cross(q, v[k]);
      while (s <= z[k]) { k--; s = cross(q, v[k]); }
      k++;
      v[k] = q; z[k] = s; z[k + 1] = BIG;
    }
    for (let q = 0, j = 0; q < n; q++) {
      while (z[j + 1] < q) j++;
      const r = v[j];
      d[q] = (q - r) * (q - r) + f[r];
    }
  }
  function edt2(grid, w, h) {
    const n = Math.max(w, h);
    const f = new Float64Array(n), d = new Float64Array(n), v = new Int32Array(n), z = new Float64Array(n + 1);
    for (let x = 0; x < w; x++) {
      for (let y = 0; y < h; y++) f[y] = grid[y * w + x];
      edt1(f, h, d, v, z);
      for (let y = 0; y < h; y++) grid[y * w + x] = d[y];
    }
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) f[x] = grid[y * w + x];
      edt1(f, w, d, v, z);
      for (let x = 0; x < w; x++) grid[y * w + x] = d[x];
    }
  }
  // Draws text once with Canvas2D (kerning, ligatures and fallback fonts come for free) and turns its coverage into
  // distances: inside and outside separately, with partly covered edge pixels placed between (sub-pixel edge).
  function sdfOf(ctx, text, f) {
    ctx.font = css(f, SDF_PX);
    const m = ctx.measureText(text);
    const pad = SPREAD + 2;
    const left = Math.max(0, Math.ceil(m.actualBoundingBoxLeft || 0));
    const asc = Math.ceil(Math.max(m.actualBoundingBoxAscent || 0, m.fontBoundingBoxAscent || SDF_PX * 0.9));
    const desc = Math.ceil(Math.max(m.actualBoundingBoxDescent || 0, m.fontBoundingBoxDescent || SDF_PX * 0.25));
    const w = Math.max(1, Math.ceil(Math.max(m.width, m.actualBoundingBoxRight || 0)) + left + 2 * pad);
    const h = asc + desc + 2 * pad;
    const c = ctx.canvas;
    if (c.width < w || c.height < h) { c.width = Math.max(c.width, w); c.height = Math.max(c.height, h); ctx.font = css(f, SDF_PX); }
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = "#fff";
    ctx.textBaseline = "alphabetic";
    ctx.fillText(text, pad + left, pad + asc);
    const img = ctx.getImageData(0, 0, w, h).data;
    const size = w * h;
    const outer = new Float64Array(size), inner = new Float64Array(size);
    for (let i = 0; i < size; i++) {
      const a = img[i * 4 + 3] / 255;
      if (a >= 1) { outer[i] = 0; inner[i] = BIG; } else if (a <= 0) { outer[i] = BIG; inner[i] = 0; } else {
        const o = Math.max(0, 0.5 - a), n = Math.max(0, a - 0.5);
        outer[i] = o * o; inner[i] = n * n;
      }
    }
    edt2(outer, w, h);
    edt2(inner, w, h);
    const data = new Uint8Array(size);
    for (let i = 0; i < size; i++) {
      const dist = Math.sqrt(outer[i]) - Math.sqrt(inner[i]);  // > 0 outside the letter
      data[i] = clamp(Math.round(255 * (0.5 - dist / (2 * SPREAD))), 0, 255);
    }
    return { w, h, data, ox: pad + left, base: pad + asc, adv: m.width };
  }

  // One texture holds the distance fields of the words on screen, packed in shelves. Full: it starts again empty (a
  // frame needs a few lines of words, a texture of 4096² holds a few hundred).
  class Atlas {
    constructor(gl, size = 4096) {
      this.gl = gl;
      this.size = Math.min(size, gl.getParameter(gl.MAX_TEXTURE_SIZE));
      this.tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, this.tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, this.size, this.size, 0, gl.RED, gl.UNSIGNED_BYTE, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      const c = document.createElement("canvas");
      c.width = 1024; c.height = 256;
      this.ctx = c.getContext("2d", { willReadFrequently: true });
      this.reset();
    }
    reset() { this.map = new Map(); this.x = 0; this.y = 0; this.row = 0; this.gen = (this.gen || 0) + 1; }
    get(text, f) {
      const key = `${f.key}\u0000${text}`;
      let e = this.map.get(key);
      if (e) return e;
      const s = sdfOf(this.ctx, text, f);
      if (s.w > this.size) return null;  // a single "word" wider than the texture: not drawn
      if (this.x + s.w > this.size) { this.x = 0; this.y += this.row + 1; this.row = 0; }
      if (this.y + s.h > this.size) return null;  // full: the caller resets and tries again
      const gl = this.gl;
      gl.bindTexture(gl.TEXTURE_2D, this.tex);
      gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
      gl.texSubImage2D(gl.TEXTURE_2D, 0, this.x, this.y, s.w, s.h, gl.RED, gl.UNSIGNED_BYTE, s.data);
      e = { u0: this.x / this.size, v0: this.y / this.size, u1: (this.x + s.w) / this.size, v1: (this.y + s.h) / this.size,
        w: s.w, h: s.h, ox: s.ox, base: s.base, adv: s.adv };
      this.map.set(key, e);
      this.x += s.w + 1;
      this.row = Math.max(this.row, s.h);
      return e;
    }
  }

  // ================================================================== measuring and layout (L4)
  const measureCtx = document.createElement("canvas").getContext("2d");
  const widthCache = new Map();
  function widthOf(text, f) {  // advance at 1 design pixel of font size
    const key = `${f.key}\u0000${text}`;
    let w = widthCache.get(key);
    if (w == null) {
      measureCtx.font = css(f, SDF_PX);
      w = measureCtx.measureText(text).width / SDF_PX;
      widthCache.set(key, w);
    }
    return w;
  }
  function fontMetrics(f) {  // ascent, descent and the height of a capital at 1 design pixel
    measureCtx.font = css(f, SDF_PX);
    const m = measureCtx.measureText("ÀHgjÉ");
    const cap = measureCtx.measureText("H").actualBoundingBoxAscent;
    return { asc: (m.fontBoundingBoxAscent || SDF_PX * 0.92) / SDF_PX, desc: (m.fontBoundingBoxDescent || SDF_PX * 0.24) / SDF_PX,
      cap: (cap || SDF_PX * 0.72) / SDF_PX };
  }
  const capCache = new Map();  // L7: the capital height per font (the chrome fill runs from its top to the baseline)
  function capOf(f) {
    let c = capCache.get(f.key);
    if (c == null) { c = fontMetrics(f).cap; capCache.set(f.key, c); }
    return c;
  }
  // The rows of words with the smallest widest row (exactly r rows, in order).
  function balance(widths, space, r) {
    const n = widths.length;
    const pre = [0];
    for (const w of widths) pre.push(pre[pre.length - 1] + w);
    const cost = (i, j) => pre[j + 1] - pre[i] + space * (j - i);  // words i..j on one row
    const best = Array.from({ length: r + 1 }, () => new Array(n).fill(Infinity));
    const cut = Array.from({ length: r + 1 }, () => new Array(n).fill(-1));
    for (let j = 0; j < n; j++) best[1][j] = cost(0, j);
    for (let k = 2; k <= r; k++) {
      for (let j = k - 1; j < n; j++) {
        for (let i = k - 1; i <= j; i++) {
          const v = Math.max(best[k - 1][i - 1], cost(i, j));
          if (v < best[k][j]) { best[k][j] = v; cut[k][j] = i; }
        }
      }
    }
    const rows = [];
    let j = n - 1;
    for (let k = r; k >= 1; k--) {
      const i = k === 1 ? 0 : cut[k][j];
      rows.unshift([i, j]);
      j = i - 1;
    }
    return { max: best[r][n - 1], rows };
  }
  // The largest size at which these words fit the safe box in at most `rows` rows; null when below the minimum.
  function fit(texts, f, fmt, box, scale = 1) {
    const space = widthOf(" ", f);
    const widths = texts.map((t) => widthOf(t, f));
    let bestFit = null;
    for (let r = 1; r <= Math.min(fmt.rows, texts.length); r++) {
      const b = balance(widths, space, r);
      const size = Math.min(fmt.max * scale, (box.w * 0.95) / b.max, box.h / (r * f.lh));  // a little air at the sides
      if (!bestFit || size > bestFit.size * 1.04) bestFit = { size, rows: b.rows, widths, space };
    }
    return bestFit && bestFit.size >= fmt.min ? bestFit : null;
  }
  function splitEven(ks, n, wOf) {  // n pieces of about equal width, in order
    const total = ks.reduce((s, k) => s + wOf(k), 0);
    const parts = [];
    let cur = [], acc = 0, made = 0;
    ks.forEach((k, i) => {
      cur.push(k);
      acc += wOf(k);
      const left = ks.length - i - 1;
      if (made < n - 1 && acc >= (total * (made + 1)) / n && left >= n - 1 - made) { parts.push(cur); cur = []; made++; }
    });
    if (cur.length) parts.push(cur);
    return parts;
  }
  // Pages: what is on screen together. A line is one page when it fits, else 2, 3, … pages of about equal width.
  // typo: the look's typography (L5): size (× the format's largest size) and position ("center", "low" = lower part)
  function buildPages(words, lines, fontKey, fmtKey, upper, typo = {}) {
    const f = fontOf(fontKey);
    const fmt = FORMATS[fmtKey];
    const [VW, VH] = designSize(fmtKey);
    const box = { x: fmt.safe[0] * VW, y: fmt.safe[1] * VH, w: (fmt.safe[2] - fmt.safe[0]) * VW, h: (fmt.safe[3] - fmt.safe[1]) * VH };
    const text = (k) => (upper ? words[k].w.toLocaleUpperCase() : words[k].w);
    const met = fontMetrics(f);
    const pages = [];
    lines.forEach((ln, li) => {
      // A line the model did not find in the song is not sung there (a YuE2 cover can sing other words): it stays out
      // of the video until someone places it in the timing (21 Dec feedback: "die worden niet gezongen, maar komen
      // wel in beeld"; its words were spread evenly over the gap, three lines in three seconds).
      if (ln.lost) return;
      const ks = [];
      for (let k = ln.first; k <= ln.last; k++) ks.push(k);
      if (!ks.length) return;
      const chorus = isChorus(ln.section);
      if (typo.style === "justified-stack") {
        for (const pg of stackPages(ks, text, f, fmt, fmtKey, box, met, upper, typo, chorus)) {
          pages.push({ line: li, ...pg, section: ln.section || "", lost: false, mid: (met.asc - met.desc) / 2 });
        }
        return;
      }
      const scale = (typo.size || 1) * (chorus ? typo.chorus_scale || 1 : 1);  // L6: the chorus may be bigger
      let parts = [ks], fits = [fit(ks.map(text), f, fmt, box, scale)];
      for (let n = 2; fits.some((x) => !x) && n <= ks.length; n++) {
        parts = splitEven(ks, n, (k) => widthOf(text(k), f));
        fits = parts.map((p) => fit(p.map(text), f, fmt, box, scale));
      }
      parts.forEach((p, pi) => {
        const ft = fits[pi] || { size: fmt.min, rows: [[0, p.length - 1]], widths: p.map((k) => widthOf(text(k), f)), space: widthOf(" ", f) };
        const rowH = ft.size * f.lh;
        const blockH = rowH * ft.rows.length;
        const top = typo.position === "low" ? clamp(box.y + box.h * 0.74 - blockH / 2, box.y, box.y + box.h - blockH)
          : box.y + (box.h - blockH) / 2;
        const place = [];
        ft.rows.forEach(([i, j], ri) => {
          let rw = 0;
          for (let q = i; q <= j; q++) rw += ft.widths[q] + (q > i ? ft.space : 0);
          let x = box.x + (box.w - rw * ft.size) / 2;
          const base = top + ri * rowH + (rowH + (met.asc - met.desc) * ft.size) / 2;
          for (let q = i; q <= j; q++) {
            place.push({ k: p[q], text: text(p[q]), x, base, w: ft.widths[q] * ft.size });
            x += (ft.widths[q] + ft.space) * ft.size;
          }
        });
        pages.push({ line: li, ks: p, size: ft.size, place, section: ln.section || "", lost: !!ln.lost,
          mid: (met.asc - met.desc) / 2 });
      });
    });
    return { pages, box, font: f, met };
  }
  function designSize(fmtKey) {
    const [w, h] = SIZES[fmtKey]["1080p"];
    return [w, h];
  }

  // L6, the typography style "justified-stack" (Kinetic Type): a line is a block of rows that are each as wide as the
  // box, so short words ("ALL", "MY") grow big. Of every way to break the words into rows (in order), the one that fills
  // the box best once it fits (a row of one short word would make the block too tall and everything small, so it only
  // wins when that still fills more); rows smaller than 1.5 × the format's smallest size count less. A line too long for
  // that becomes 2, 3, … pages. The verse uses 1 / chorus_scale of the box, the chorus all of it.
  const STACK_ROWS = { "16:9": 3, "9:16": 5, "1:1": 4 };
  const STACK_WORDS = 12;  // at most this many words in one block
  function stackBlock(texts, f, box, met, upper, maxRows, fmt) {
    const widths = texts.map((t) => widthOf(t, f));
    const space = widthOf(" ", f);
    const n = texts.length;
    const inkH = upper ? met.cap : (met.asc + met.desc) * 0.92;  // the height of a row at 1 design pixel
    const target = box.w * 0.9;  // room for a word that grows or stretches
    const sMax = (box.h * 0.6) / inkH;  // one word never takes more than 60 % of the height
    // rows smaller than this count less (an 11 % high row of the box's short side, at least 1.5 × the format's minimum)
    const floor = Math.max(fmt.min * 1.5, (0.11 * Math.min(box.w, box.h)) / inkH);
    const GAP = 0.12;  // between rows, × the mean size
    let best = null;
    const cuts = [];
    const tryRows = () => {
      const rows = [];
      let i = 0;
      for (const c of [...cuts, n]) { rows.push([i, c - 1]); i = c; }
      const natW = rows.map(([a, b]) => {
        let w = 0;
        for (let q = a; q <= b; q++) w += widths[q] + (q > a ? space : 0);
        return w;
      });
      let sizes = natW.map((w) => Math.min(target / w, sMax));
      const mean = (ss) => ss.reduce((s, x) => s + x, 0) / ss.length;
      const H = sizes.reduce((s, x) => s + x * inkH, 0) + GAP * mean(sizes) * (sizes.length - 1);
      if (H > box.h) sizes = sizes.map((s) => (s * box.h) / H);
      // how much of the box the letters fill; small rows count less
      const ink = sizes.reduce((s, x, r) => s + natW[r] * x * x * inkH, 0) / (box.w * box.h);
      const lo = Math.min(...sizes), contrast = Math.max(...sizes) / lo;  // a big word next to a tiny row reads badly
      const score = ink * Math.min(1, lo / floor) / (1 + 0.12 * Math.max(0, contrast - 3)) * (1 - 0.03 * (rows.length - 1));
      if (!best || score > best.score) {
        best = { score, rows, sizes, natW, widths, space, inkH, gap: GAP * mean(sizes), H: Math.min(H, box.h) };
      }
    };
    const walk = (from, left) => {  // every way to cut the words into at most maxRows rows
      tryRows();
      if (left <= 0) return;
      for (let c = from; c < n; c++) { cuts.push(c); walk(c + 1, left - 1); cuts.pop(); }
    };
    walk(1, Math.min(maxRows, n) - 1);
    return best;
  }
  function stackPages(ks, text, f, fmt, fmtKey, box0, met, upper, typo, chorus) {
    const shrink = chorus ? 1 : 1 / (typo.chorus_scale || 1);
    const box = { x: box0.x + (box0.w * (1 - shrink)) / 2, y: box0.y + (box0.h * (1 - shrink)) / 2, w: box0.w * shrink, h: box0.h * shrink };
    const maxRows = STACK_ROWS[fmtKey] || 3;
    const wOf = (k) => widthOf(text(k), f);
    let best = null, pick = null;
    const most = Math.min(ks.length, Math.max(8, Math.ceil(ks.length / STACK_WORDS) + 2));
    for (let n = Math.max(1, Math.ceil(ks.length / STACK_WORDS)); n <= most; n++) {
      const parts = n === 1 ? [ks] : splitEven(ks, n, wOf);
      if (parts.some((p) => p.length > STACK_WORDS)) continue;
      const blocks = parts.map((p) => stackBlock(p.map(text), f, box, met, upper, maxRows, fmt));
      const small = Math.min(...blocks.map((b) => Math.min(...b.sizes)));
      if (!best || small > best.score) best = { parts, blocks, score: small };
      if (small >= fmt.min * 1.5) { pick = { parts, blocks }; break; }
    }
    if (!best) {  // review 22 Dec: a very long line (a pasted paragraph, CJK without breaks) fit no split → a crash
      const parts = [];
      for (let i = 0; i < ks.length; i += STACK_WORDS) parts.push(ks.slice(i, i + STACK_WORDS));
      best = { parts, blocks: parts.map((p) => stackBlock(p.map(text), f, box, met, upper, maxRows, fmt)) };
    }
    pick = pick || best;
    return pick.parts.map((p, pi) => {
      const b = pick.blocks[pi];
      const top = typo.position === "low" ? clamp(box.y + box.h * 0.74 - b.H / 2, box.y, box.y + box.h - b.H) : box.y + (box.h - b.H) / 2;
      const place = [], rows = [];
      let y = top;
      b.rows.forEach(([i, j], ri) => {
        const s = b.sizes[ri];
        const rh = s * b.inkH;
        const base = upper ? y + rh : y + s * met.asc * 0.92;
        let x = box.x + (box.w - b.natW[ri] * s) / 2;
        const row = { first: place.length, size: s, base, mid: y + rh / 2, cx: box.x + box.w / 2, space: b.space * s };
        for (let q = i; q <= j; q++) {
          place.push({ k: p[q], text: text(p[q]), x, base, w: b.widths[q] * s, size: s, row: ri });
          x += (b.widths[q] + b.space) * s;
        }
        row.last = place.length - 1;
        rows.push(row);
        y += rh + b.gap;
      });
      return { ks: p, size: Math.min(...b.sizes), place, rows, maxW: box0.w };
    });
  }

  // ================================================================== WebGL2
  const QUAD_VS = `#version 300 es
in vec2 a; out vec2 uv; void main() { uv = a * 0.5 + 0.5; gl_Position = vec4(a, 0.0, 1.0); }`;
  // A look's shader is wrapped: we write the version, the numbers it gets (the only input it has) and main(); the look
  // writes vec3 background(vec2 uv) or vec3 post(vec2 uv, vec3 col). #line 1 makes the compiler's line numbers those
  // of the look's own file.
  const LOOK_HEAD = `#version 300 es
precision highp float;
uniform float u_time, u_bass, u_mid, u_high, u_kick, u_chorus, u_progress, u_amount, u_dither, u_travel, u_speed;
uniform vec2 u_res;
uniform vec3 u_pal[4];
uniform sampler2D u_scene;
out vec4 lv_out;
// L7: an integer hash of the number's bits. The usual fract(sin(dot(p, …)) * 43758.5) loses its precision on large
// coordinates (a picture of 1920 pixels) and drew stars in vertical dotted lines.
float lv_hash(vec2 p) {
  uvec2 q = floatBitsToUint(p + 0.0);
  uint h = q.x * 0x9e3779b9u ^ (q.y + 0x7f4a7c15u) * 0x85ebca6bu;
  h ^= h >> 16; h *= 0x7feb352du; h ^= h >> 15; h *= 0x846ca68bu; h ^= h >> 16;
  return float(h & 0xffffffu) / 16777216.0;
}
vec3 scene(vec2 uv) { return texture(u_scene, uv).rgb; }
#line 1
`;
  // dither: no bands in the H.264. The same in every frame: noise that changes per frame cost the encoder its bits
  // (21 Dec: 10 Mb/s for a calm background, whatever bitrate was asked)
  const LOOK_MAIN = {
    background: `
void main() {
  vec3 c = background(gl_FragCoord.xy / u_res);
  lv_out = vec4(clamp(c + u_dither * (lv_hash(gl_FragCoord.xy) - 0.5) / 160.0, 0.0, 1.0), 1.0);
}`,
    post: `
void main() {
  vec2 uv = gl_FragCoord.xy / u_res;
  vec3 s = scene(uv);
  vec3 c = mix(s, post(uv, s), u_amount);
  lv_out = vec4(clamp(c + u_dither * (lv_hash(gl_FragCoord.xy) - 0.5) / 160.0, 0.0, 1.0), 1.0);
}`,
  };
  const LOOK_UNIFORMS = ["u_time", "u_bass", "u_mid", "u_high", "u_kick", "u_chorus", "u_progress", "u_amount", "u_dither",
    "u_res", "u_pal", "u_scene", "u_travel", "u_speed"];
  // L6: the camera works in the vertex shaders, for the words and the particles alike: zoom and turn around the middle,
  // a shift, and a light turn in depth (yaw, pitch) seen in perspective. The w it returns lets the card map the letters
  // perspective-correct.
  const CAM_GLSL = `
uniform vec2 res;
uniform vec4 cam0;  // centre x, y (pixels), zoom, turn (radians)
uniform vec4 cam1;  // shift x, y (pixels), yaw, pitch (radians)
uniform float camOn;
vec4 lv_place(vec2 p, float still, out float lv_w) {
  vec2 sp = p;
  lv_w = 1.0;
  if (camOn > 0.5 && still < 0.5) {
    vec2 q = (p - cam0.xy) * cam0.z;
    float c = cos(cam0.w), s = sin(cam0.w);
    q = vec2(q.x * c - q.y * s, q.x * s + q.y * c);
    float cy = cos(cam1.z), sy = sin(cam1.z), cp = cos(cam1.w), sp2 = sin(cam1.w);
    float z1 = -q.x * sy;
    float y2 = q.y * cp - z1 * sp2, z2 = q.y * sp2 + z1 * cp;
    float f = 1.6 * max(res.x, res.y);
    lv_w = (f + z2) / f;
    sp = cam0.xy + vec2(q.x * cy, y2) / lv_w + cam1.xy;
  }
  vec2 n = sp / res * 2.0 - 1.0;
  return vec4(n.x * lv_w, -n.y * lv_w, 0.0, lv_w);
}`;
  const TEXT_VS = `#version 300 es
in vec2 a_pos; in vec2 a_uv; in vec4 a_col; in vec4 a_sty; in vec4 a_fin;
out vec2 v_uv; out vec4 v_col; out vec4 v_sty; out vec4 v_fin;
${CAM_GLSL}
void main() { float w; gl_Position = lv_place(a_pos, a_sty.w, w); v_uv = a_uv; v_col = a_col; v_sty = a_sty; v_fin = a_fin; }`;
  // a_sty: x = glow strength, y = glow reach (in field units, 0..0.5), z = extra softness (shadows), w = 1: the camera
  // leaves it alone ("Made with").
  // L7, a_fin: x = 1: a chrome fill (Neon Grid: the gradient of u_chrome from the top of the capitals, y = 0, to the
  // baseline, y = 1, with a hard horizon in the middle; the glow keeps the word's own colour), z = how much the letters
  // ripple as if under liquid (Liquid Dream). The ripple moves the lookup at most 7 pixels of the distance field, inside
  // the word's own padding (18), so it never reads a neighbour in the atlas.
  const TEXT_FS = `#version 300 es
precision highp float; in vec2 v_uv; in vec4 v_col; in vec4 v_sty; in vec4 v_fin;
uniform sampler2D sdf; uniform float u_time, u_atlas; uniform vec3 u_chrome[4]; out vec4 o;
vec3 chromeAt(float y) {
  return y < 0.52 ? mix(u_chrome[0], u_chrome[1], smoothstep(0.0, 0.52, y)) : mix(u_chrome[2], u_chrome[3], smoothstep(0.52, 1.0, y));
}
void main() {
  vec2 uv = v_uv;
  if (v_fin.z > 0.0) {
    vec2 q = v_uv * u_atlas;
    vec2 r = vec2(sin(q.y * 0.11 + u_time * 1.7 + sin(q.x * 0.045 + u_time * 0.9) * 1.8),
                  cos(q.x * 0.09 - u_time * 1.3 + sin(q.y * 0.05 - u_time * 0.7) * 1.8));
    uv += r * v_fin.z * 7.0 / u_atlas;
  }
  float d = texture(sdf, uv).r;
  float aa = max(fwidth(d) * 0.75, v_sty.z);
  float fill = smoothstep(0.5 - aa, 0.5 + aa, d);
  float glow = v_sty.x * smoothstep(0.5 - v_sty.y, 0.5, d) * (1.0 - fill);
  float a = clamp(fill + glow * 0.6, 0.0, 1.0) * v_col.a;
  if (v_fin.x > 0.5) o = vec4((chromeAt(clamp(v_fin.y, 0.0, 1.0)) * fill + v_col.rgb * glow * 0.6) * v_col.a, a);
  else o = vec4(v_col.rgb * a, a);
}`;
  const FLOATS = 16;  // per vertex: pos 2, uv 2, colour 4, style 4, finish 4

  // L6: the particles (the layer type "particles", the engine of Particle Words; the test of 20 Dec ported). In the test
  // every particle carried its speed from frame to frame and the trails were a picture kept between frames. Here a
  // particle's place is worked out on the card from the time alone, like everything else in this engine (the preview
  // can jump, the gallery draws any moment, the export gives the same picture):
  // - free particles drift in a slow swirl, wrapping around the picture;
  // - when a page appears, the particles that have a home in its letters are pulled in by a damped spring, each after
  //   its own small delay (so the letters fill in); the word being sung breathes with the bass;
  // - when it leaves, they burst outward and sink back into the drift; the next page catches them on the way;
  // - a ring of sparks circles the word being sung (and goes to the next word a little before it starts, v5 of the test);
  // - a trail is the same particle drawn a few moments back, fainter; a still particle adds up to its own colour.
  // Positions are in design pixels (1080 on the short side): the preview, the gallery and a 4K export are the same.
  const PART_VS = `#version 300 es
precision highp float;
precision highp int;
in vec3 a_homeA;     // the particle's home in the page before (design pixels; z = word, -1 = no home)
in vec3 a_homeB;     // and in the page now
uniform vec2 u_dres;           // design size
uniform float u_k;             // design pixels -> canvas pixels
uniform float u_t, u_dt;       // the time of the newest sample; the time between samples
uniform float u_bass, u_kick;
uniform vec4 u_pA, u_pB;       // the pages: appear, leave, there (0/1), burst strength
uniform vec4 u_wB[48];         // the words of the page now: centre x, y, start, end
uniform vec4 u_ring[64];       // the ring: centre x, y and half size over the last moments
uniform vec4 u_ringV[16];      // how much of the ring there is then (4 a vec4)
uniform vec2 u_ringT;          // the time of u_ring[0], seconds between entries
uniform vec4 u_set;            // trail fade per sample, size, dust, flow
uniform float u_swarm, u_halo, u_norm;
uniform vec2 u_scl;            // the size of a letter's particles in the pages (small letters: small particles)
uniform vec3 u_pal[4];
uniform vec4 u_tone;           // palette places of upcoming, sung, active words
uniform vec4 u_alpha;          // their alphas
out vec4 v_col;
${CAM_GLSL}
uint lv_h(uint x) { x ^= x >> 16; x *= 0x7feb352du; x ^= x >> 15; x *= 0x846ca68bu; x ^= x >> 16; return x; }
float rnd(uint k) { return float(lv_h(uint(gl_VertexID) * 16u + k) & 0xffffffu) / 16777216.0; }
vec2 freeRaw(float t) {
  float fl = u_set.w;
  vec2 p = vec2(rnd(0u), rnd(1u)) * (u_dres + 100.0);
  p += ((vec2(rnd(2u), rnd(3u)) - 0.5) * 36.0 + vec2(0.0, -8.0)) * fl * t;
  float ph = rnd(4u) * 6.2832, amp = (30.0 + 70.0 * rnd(5u)) * min(1.0, fl + 0.2);
  return p + vec2(sin(t * 0.31 * fl + ph + p.y * 0.003), cos(t * 0.23 * fl + ph * 1.7 + p.x * 0.0027)) * amp;
}
vec2 freeAt(float t) { return mod(freeRaw(t), u_dres + 100.0) - 50.0; }
vec2 releasedAt(vec2 h, float tau, float t, float strength) {
  tau = max(tau, 0.0);
  // outward from the middle, spread wide (a line is wide: straight out from the middle made horizontal streaks)
  vec2 d = h - u_dres * 0.5;
  d = d / max(1.0, length(d)) + (vec2(rnd(6u), rnd(7u)) - 0.5) * 1.6;
  d /= max(0.2, length(d));
  float sp = (500.0 + 900.0 * rnd(8u)) * strength;
  vec2 p = h + d * sp * (1.0 - exp(-2.2 * tau)) / 2.2 - vec2(0.0, 60.0 * rnd(9u) * tau);
  return mix(p, freeAt(t), smoothstep(0.5, 2.4, tau));
}
float pull(float tau) {  // 1 = still where it would be, 0 = home: a damped spring after the particle's own delay
  float x = tau - (0.06 + 0.42 * rnd(10u));
  return x <= 0.0 ? 1.0 : exp(-5.5 * x) * cos(7.5 * x);
}
void main() {
  float ts = u_t - float(gl_InstanceID) * u_dt;
  vec3 dust = mix(u_pal[1], u_pal[2], 0.35);
  float dustA = u_set.z * (0.3 + 0.4 * u_bass);
  vec3 sungC = u_pal[int(u_tone.y)];
  vec3 col = dust;
  float al = dustA, sz = 1.4 + 1.5 * rnd(11u), freeShare = 1.0;
  vec2 p;
  bool inB = u_pB.z > 0.5 && ts >= u_pB.x;
  bool hasA = u_pA.z > 0.5 && a_homeA.z >= 0.0;
  if (float(gl_VertexID) >= u_swarm) {  // the ring
    p = freeAt(ts);
    float idx = clamp((ts - 0.02 - 0.1 * rnd(12u) - u_ringT.x) / u_ringT.y, 0.0, 63.0);
    int i0 = int(floor(idx)), i1 = min(63, i0 + 1);
    float fr = idx - float(i0);
    vec4 r = mix(u_ring[i0], u_ring[i1], fr);
    float v = mix(u_ringV[i0 / 4][i0 % 4], u_ringV[i1 / 4][i1 % 4], fr);
    if (v > 0.001) {
      float th = rnd(13u) * 43.98 + ts * (1.2 + rnd(13u));
      float grow = (1.0 + 0.35 * u_bass) * (0.9 + 0.5 * rnd(14u));
      p = mix(p, r.xy + vec2(cos(th) * (r.z + 46.0), sin(th) * (r.w + 34.0)) * grow, v);
      col = mix(dust, u_pal[int(u_tone.z)], v);
      al = mix(dustA, 0.18 + 0.25 * u_bass, v);
      sz = mix(sz, 1.3 + 2.0 * rnd(14u), v);
      freeShare = 1.0 - v;
    }
  } else if (inB && a_homeB.z >= 0.0) {  // a home in the page now
    vec2 h = a_homeB.xy;
    vec2 src = hasA ? releasedAt(a_homeA.xy, ts - u_pA.y, ts, u_pA.w) : freeAt(ts);
    if (ts < u_pB.y) {
      vec4 wd = u_wB[min(int(a_homeB.z), 47)];
      bool now = ts >= wd.z && ts < wd.w + 0.05;  // the word being sung ("active" is a reserved word in GLSL)
      if (now) h +=(h - wd.xy) * u_bass * 0.10 + vec2(sin(ts * 40.0 + rnd(15u) * 50.0), cos(ts * 37.0 + rnd(15u) * 40.0)) * 1.2 * u_bass;
      float A = pull(ts - u_pB.x);
      p = h + (src - h) * A;
      freeShare = hasA ? 0.0 : A;
      float tw = 0.75 + 0.25 * sin(ts * (3.0 + rnd(16u) * 5.0) + rnd(16u) * 40.0);
      if (now) { col = u_pal[int(u_tone.z)]; al = u_alpha.z; sz = 4.2 + 2.6 * u_bass; }
      else if (ts >= wd.w) { col = sungC; al = u_alpha.y * tw; sz = 3.2; }
      else { col = u_pal[int(u_tone.x)]; al = u_alpha.x * tw; sz = 2.8; }
      sz *= u_scl.y;
    } else {
      float tau = ts - u_pB.y, m = smoothstep(0.0, 1.2, tau);
      p = releasedAt(h, tau, ts, u_pB.w);
      col = mix(sungC, dust, m); al = mix(u_alpha.y * 0.8, dustA, m); sz = mix(3.2 * u_scl.y, sz, m);
      freeShare = smoothstep(0.5, 2.4, tau);
    }
  } else if (hasA && (inB || ts >= u_pA.y)) {  // a home in the page before only: blown away
    float tau = ts - u_pA.y, m = smoothstep(0.0, 1.2, tau);
    p = releasedAt(a_homeA.xy, tau, ts, u_pA.w);
    col = mix(sungC, dust, m); al = mix(u_alpha.y * 0.8, dustA, m); sz = mix(3.2 * u_scl.x, sz, m);
    freeShare = smoothstep(0.5, 2.4, tau);
  } else if (hasA && ts >= u_pA.x) {  // a moment of the page before (the trail over a page change)
    p = a_homeA.xy + (freeAt(ts) - a_homeA.xy) * pull(ts - u_pA.x);
    col = sungC; al = u_alpha.y * 0.8; sz = 3.2 * u_scl.x; freeShare = 0.0;
  } else {
    p = freeAt(ts);
  }
  if (freeShare > 0.0) {  // the kick pushes the drifting particles out from the middle
    vec2 d = p - u_dres * 0.5;
    p += d / max(1.0, length(d)) * 28.0 * u_kick * freeShare;
  }
  // a sample on the other side of a wrap around the picture would draw a streak across it: leave it out
  if (gl_InstanceID > 0 && freeShare > 0.01) {
    vec2 D = u_dres + 100.0;
    if (floor(freeRaw(ts) / D) != floor(freeRaw(u_t) / D)) al = 0.0;
  }
  float w;
  gl_Position = lv_place(p * u_k, 0.0, w);
  float px = sz * u_set.y * u_k / w * (u_halo > 0.5 ? 5.0 : 1.0);
  float shown = max(px, 1.0);
  gl_PointSize = shown;
  float weight = u_halo > 0.5 ? 0.135 : u_norm * pow(u_set.x, float(gl_InstanceID));
  float a = al * weight * (px * px) / (shown * shown);
  v_col = vec4(col * a, a);
}`;
  const PART_FS = `#version 300 es
precision mediump float; in vec4 v_col; out vec4 o;
void main() { float d = length(gl_PointCoord - 0.5); o = v_col * smoothstep(0.5, 0.0, d); }`;
  const PART_UNIFORMS = ["u_dres", "u_k", "u_t", "u_dt", "u_bass", "u_kick", "u_pA", "u_pB", "u_wB", "u_ring", "u_ringV", "u_ringT",
    "u_set", "u_swarm", "u_halo", "u_norm", "u_scl", "u_pal", "u_tone", "u_alpha", "res", "cam0", "cam1", "camOn"];
  const RING_N = 64, RING_STEP = 1 / 150, RING_LEAD = 0.3;  // the ring leaves for the next word 0.3 s before it starts
  const MAX_TRAIL = 10;

  class Renderer {
    constructor(canvas) {
      this.canvas = canvas;
      const gl = canvas.getContext("webgl2", { antialias: false, alpha: false, premultipliedAlpha: true,
        preserveDrawingBuffer: true });
      if (!gl) throw new Error("This browser cannot draw with WebGL2, which the lyric video needs.");
      this.gl = gl;
      this.text = this.prog(TEXT_VS, TEXT_FS);
      this.quad = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
      this.vbuf = gl.createBuffer();
      this.verts = new Float32Array(FLOATS * 6 * 256);
      this.atlas = new Atlas(gl);
      this.loc = Object.fromEntries(["res", "sdf", "cam0", "cam1", "camOn", "u_time", "u_atlas", "u_chrome"]
        .map((n) => [n, gl.getUniformLocation(this.text, n)]));
      this.attr = Object.fromEntries(["a_pos", "a_uv", "a_col", "a_sty", "a_fin"].map((n) => [n, gl.getAttribLocation(this.text, n)]));
      this.looks = new Map();  // "<look>|<layer>" -> { prog, loc, attrA } (or { error })
      this.targets = [];       // two pictures to draw into when a look has post layers
      this.part = null;        // L6: the particle program, made when a look has particles
      this.homeBufs = new Map();  // the particles' homes of a page, on the card (the last few pages)
    }
    setCam(L, cam) {  // the camera's numbers for a program that has CAM_GLSL
      const gl = this.gl;
      gl.uniform1f(L.camOn, cam ? 1 : 0);
      if (!cam) return;
      gl.uniform4f(L.cam0, cam.cx, cam.cy, cam.zoom, cam.rot);
      gl.uniform4f(L.cam1, cam.dx, cam.dy, cam.yaw || 0, cam.pitch || 0);
    }
    // The program of one layer of a look, compiled once. A look whose GLSL does not compile throws LookError.
    lookProgram(look, i) {
      const key = `${look.key}|${i}`;
      let p = this.looks.get(key);
      if (!p) {
        const layer = look.layers[i];
        try {
          const prog = this.prog(QUAD_VS, LOOK_HEAD + layer.glsl + LOOK_MAIN[layer.type]);
          const gl = this.gl;
          p = { prog, attrA: gl.getAttribLocation(prog, "a"),
            loc: Object.fromEntries(LOOK_UNIFORMS.map((n) => [n, gl.getUniformLocation(prog, n)])) };
        } catch (e) {
          p = { error: `The ${layer.type} shader of “${look.name}” does not compile: ${String(e.message || e).trim().split("\n").slice(0, 3).join(" ")}` };
        }
        this.looks.set(key, p);
      }
      if (p.error) throw new LookError(look, p.error);
      return p;
    }
    target(i, W, H) {  // a picture of the canvas' size to draw into (for the post layers)
      const gl = this.gl;
      let t = this.targets[i];
      if (!t || t.w !== W || t.h !== H) {
        if (t) { gl.deleteTexture(t.tex); gl.deleteFramebuffer(t.fb); }
        const tex = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, tex);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, W, H, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        const fb = gl.createFramebuffer();
        gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
        gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
        t = this.targets[i] = { tex, fb, w: W, h: H };
      }
      return t;
    }
    // One full-screen pass of a look's layer, with the numbers every shader gets.
    pass(p, u, W, H, amount, dither, scene) {
      const gl = this.gl;
      gl.useProgram(p.prog);
      const L = p.loc;
      gl.uniform1f(L.u_time, u.time); gl.uniform1f(L.u_bass, u.bass); gl.uniform1f(L.u_mid, u.mid);
      gl.uniform1f(L.u_high, u.high); gl.uniform1f(L.u_kick, u.kick); gl.uniform1f(L.u_chorus, u.chorus);
      gl.uniform1f(L.u_progress, u.progress); gl.uniform1f(L.u_amount, amount); gl.uniform1f(L.u_dither, dither);
      gl.uniform1f(L.u_travel, u.travel || 0); gl.uniform1f(L.u_speed, u.speed || 0);  // L7
      gl.uniform2f(L.u_res, W, H);
      gl.uniform3fv(L.u_pal, u.pal);
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, scene ? scene.tex : null);
      gl.uniform1i(L.u_scene, 1);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
      gl.enableVertexAttribArray(p.attrA);
      gl.vertexAttribPointer(p.attrA, 2, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      gl.disableVertexAttribArray(p.attrA);
    }
    prog(vs, fs) {
      const gl = this.gl;
      const p = gl.createProgram();
      for (const [type, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
        const s = gl.createShader(type);
        gl.shaderSource(s, src);
        gl.compileShader(s);
        if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
        gl.attachShader(p, s);
      }
      gl.linkProgram(p);
      if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
      return p;
    }
    size(w, h) { if (this.canvas.width !== w) this.canvas.width = w; if (this.canvas.height !== h) this.canvas.height = h; }
    // frame = { look, u: {time, bass, mid, high, kick, chorus, progress, pal (12 floats)},
    //   cam: {cx, cy, zoom, rot, dx, dy, yaw, pitch} | null,
    //   items: [{text, font, x, base, size, col: [r,g,b,a], glow, reach, soft, scale, sx, cx, cy, fixed}],
    //   particles: see particles() | null }
    // Positions are in pixels of this canvas. Background, then the particles, then the words (the camera moves them, not
    // "fixed" ones), then the post layers, each reading the picture before it.
    draw(frame) {
      const gl = this.gl, W = this.canvas.width, H = this.canvas.height;
      const look = frame.look;
      const bgIndex = look.layers.findIndex((l) => l.type === "background");
      const posts = look.layers.map((l, i) => (l.type === "post" ? i : -1)).filter((i) => i >= 0);
      const progs = [this.lookProgram(look, bgIndex), ...posts.map((i) => this.lookProgram(look, i))];  // LookError first
      gl.viewport(0, 0, W, H);
      gl.disable(gl.BLEND);
      let into = posts.length ? this.target(0, W, H) : null;
      gl.bindFramebuffer(gl.FRAMEBUFFER, into ? into.fb : null);
      this.pass(progs[0], frame.u, W, H, 1, posts.length ? 0 : 1, null);
      if (frame.particles) this.particles(frame, W, H);
      this.words(frame, W, H);
      posts.forEach((li, n) => {
        const last = n === posts.length - 1;
        const from = into;
        into = last ? null : this.target((n + 1) % 2, W, H);
        gl.bindFramebuffer(gl.FRAMEBUFFER, into ? into.fb : null);
        gl.disable(gl.BLEND);
        this.pass(progs[n + 1], frame.u, W, H, look.layers[li].amount, last ? 1 : 0, from);
      });
    }
    words(frame, W, H) {
      const gl = this.gl;
      if (!frame.items.length) return;
      // the distance fields of every word in this frame; a full atlas starts again once
      let entries = frame.items.map((it) => this.atlas.get(it.text, it.font));
      if (entries.some((e) => e === null)) {
        this.atlas.reset();
        entries = frame.items.map((it) => this.atlas.get(it.text, it.font));
      }
      const need = frame.items.length * 6 * FLOATS;
      if (this.verts.length < need) this.verts = new Float32Array(need * 2);
      const V = this.verts;
      let o = 0;
      frame.items.forEach((it, i) => {
        const e = entries[i];
        if (!e) return;
        const sc = (it.size / SDF_PX) * (it.scale || 1);
        const sx = it.sx || 1;  // L6: stretched sideways (a long note), from its left edge
        // the word's own origin, scaled around (cx, cy) when it pops
        let x0 = it.x, y0 = it.base;
        if (it.scale && it.scale !== 1 && it.cx != null) { x0 = it.cx + (it.x - it.cx) * it.scale; y0 = it.cy + (it.base - it.cy) * it.scale; }
        const L = x0 - e.ox * sc * sx, T = y0 - e.base * sc, R = L + e.w * sc * sx, B = T + e.h * sc;
        const quad = [[L, T, e.u0, e.v0], [R, T, e.u1, e.v0], [L, B, e.u0, e.v1], [L, B, e.u0, e.v1], [R, T, e.u1, e.v0], [R, B, e.u1, e.v1]];
        // L7: where a corner is between the top of the capitals (0) and the baseline (1), for the chrome fill
        const capH = capOf(it.font) * sc * SDF_PX, capTop = y0 - capH;
        const chrome = it.chrome ? 1 : 0, warp = it.warp || 0;
        for (const [x, y, u, v] of quad) {  // the camera is in the vertex shader (CAM_GLSL)
          V[o++] = x; V[o++] = y; V[o++] = u; V[o++] = v;
          V[o++] = it.col[0]; V[o++] = it.col[1]; V[o++] = it.col[2]; V[o++] = it.col[3];
          V[o++] = it.glow || 0; V[o++] = it.reach || 0.25; V[o++] = it.soft || 0; V[o++] = it.fixed ? 1 : 0;
          V[o++] = chrome; V[o++] = (y - capTop) / capH; V[o++] = warp; V[o++] = 0;
        }
      });
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.useProgram(this.text);
      gl.uniform2f(this.loc.res, W, H);
      this.setCam(this.loc, frame.cam);
      gl.uniform1f(this.loc.u_time, frame.u.time);
      gl.uniform1f(this.loc.u_atlas, this.atlas.size);
      gl.uniform3fv(this.loc.u_chrome, frame.chrome || new Float32Array(12));
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.atlas.tex);
      gl.uniform1i(this.loc.sdf, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.vbuf);
      gl.bufferData(gl.ARRAY_BUFFER, V.subarray(0, o), gl.DYNAMIC_DRAW);
      const S = FLOATS * 4;
      const at = (name, n, off) => {
        const l = this.attr[name];
        gl.enableVertexAttribArray(l);
        gl.vertexAttribPointer(l, n, gl.FLOAT, false, S, off * 4);
      };
      at("a_pos", 2, 0); at("a_uv", 2, 2); at("a_col", 4, 4); at("a_sty", 4, 8); at("a_fin", 4, 12);
      gl.drawArrays(gl.TRIANGLES, 0, o / FLOATS);
      for (const n of Object.keys(this.attr)) gl.disableVertexAttribArray(this.attr[n]);
    }
    // L6: the particles layer. frame.particles = { layer, typo, form (the words are made of particles), A, B (the page
    // before and the page now: { key, appear, leave, burst, words: [{cx, cy, s, e}] }, times already shown early),
    // t, dres (design size), ring (64 × centre, half size), ringV (64), ringT0, homes(page) -> Float32Array(count × 3) }
    particles(frame, W, H) {
      const gl = this.gl, pf = frame.particles, lay = pf.layer, typo = pf.typo;
      if (!this.part) {
        const prog = this.prog(PART_VS, PART_FS);
        this.part = { prog, loc: Object.fromEntries(PART_UNIFORMS.map((n) => [n, gl.getUniformLocation(prog, n)])),
          aA: gl.getAttribLocation(prog, "a_homeA"), aB: gl.getAttribLocation(prog, "a_homeB") };
      }
      const P = this.part, L = P.loc, N = lay.count;
      gl.useProgram(P.prog);
      const bind = (loc, pp) => {
        if (loc < 0) return;
        const buf = pf.form && pp ? this.homeBuf(pf, pp) : null;
        if (buf) {
          gl.bindBuffer(gl.ARRAY_BUFFER, buf);
          gl.enableVertexAttribArray(loc);
          gl.vertexAttribPointer(loc, 3, gl.FLOAT, false, 0, 0);
        } else {
          gl.disableVertexAttribArray(loc);
          gl.vertexAttrib3f(loc, 0, 0, -1);  // no home
        }
      };
      bind(P.aA, pf.A);
      bind(P.aB, pf.B);
      const page = (pp) => (pp ? [pp.appear, pp.leave, 1, pp.burst * lay.burst] : [0, 0, 0, 0]);
      const K = Math.min(MAX_TRAIL, 1 + Math.round(9 * lay.trail));  // samples: the particle now and its trail
      const fade = 0.55 + 0.35 * lay.trail;
      let sum = 0;
      for (let j = 0; j < K; j++) sum += fade ** j;
      const wb = new Float32Array(48 * 4);
      if (pf.B) pf.B.words.slice(0, 48).forEach((w, i) => wb.set([w.cx, w.cy, w.s, w.e], i * 4));
      gl.uniform2f(L.u_dres, pf.dres[0], pf.dres[1]);
      gl.uniform1f(L.u_k, W / pf.dres[0]);
      gl.uniform1f(L.u_t, pf.t);
      gl.uniform1f(L.u_dt, 1 / 40);
      gl.uniform1f(L.u_bass, frame.u.bass);
      gl.uniform1f(L.u_kick, frame.u.kick);
      gl.uniform4fv(L.u_pA, page(pf.A));
      gl.uniform4fv(L.u_pB, page(pf.B));
      gl.uniform4fv(L.u_wB, wb);
      gl.uniform4fv(L.u_ring, pf.ring);
      gl.uniform4fv(L.u_ringV, pf.ringV);
      gl.uniform2f(L.u_ringT, pf.ringT0, RING_STEP);
      gl.uniform4f(L.u_set, fade, lay.size, lay.dust, lay.flow);
      gl.uniform1f(L.u_swarm, swarmStart(lay));
      gl.uniform1f(L.u_norm, 1.35 / sum);  // a particle that stands still adds up to 1.35 × its colour (as in the test)
      gl.uniform2f(L.u_scl, pf.A ? pf.A.scale : 1, pf.B ? pf.B.scale : 1);
      gl.uniform3fv(L.u_pal, frame.u.pal);
      gl.uniform4f(L.u_tone, typo.upcoming.color, typo.sung.color, typo.active.color, 0);
      gl.uniform4f(L.u_alpha, typo.upcoming.alpha, typo.sung.alpha, typo.active.alpha, 0);
      gl.uniform2f(L.res, W, H);
      this.setCam(L, frame.cam);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE);
      gl.uniform1f(L.u_halo, 1);  // a faint halo around the newest sample, then the cores with their trail
      gl.drawArrays(gl.POINTS, 0, N);
      gl.uniform1f(L.u_halo, 0);
      gl.drawArraysInstanced(gl.POINTS, 0, N, K);
      for (const loc of [P.aA, P.aB]) if (loc >= 0) gl.disableVertexAttribArray(loc);
    }
    homeBuf(pf, pp) {  // the homes of one page on the card; the last 12 pages are kept
      const gl = this.gl;
      let e = this.homeBufs.get(pp.key);
      if (e) {
        this.homeBufs.delete(pp.key);
        this.homeBufs.set(pp.key, e);
        return e.buf;
      }
      const buf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.bufferData(gl.ARRAY_BUFFER, pf.homes(pp), gl.STATIC_DRAW);
      e = { buf };
      this.homeBufs.set(pp.key, e);
      if (this.homeBufs.size > 12) {
        const [k0, old] = this.homeBufs.entries().next().value;
        gl.deleteBuffer(old.buf);
        this.homeBufs.delete(k0);
      }
      return buf;
    }
  }
  const swarmStart = (lay) => (lay.ring ? lay.count - Math.round(lay.count * 0.07) : lay.count);  // the ring's particles

  // ================================================================== the song's sound: bass per frame
  async function analyse(id) {
    const buf = await (await fetch(`/api/library/${id}/audio`)).arrayBuffer();
    const ac = new OfflineAudioContext(1, 1, 44100);
    const audio = await ac.decodeAudioData(buf);
    const sr = audio.sampleRate, n = audio.length, ch = audio.numberOfChannels;
    const chans = [];
    for (let c = 0; c < ch; c++) chans.push(audio.getChannelData(c));
    // L5: four numbers per frame for the looks. Bass = two one-pole low-passes at 150 Hz; mid = 400 Hz-2 kHz (the
    // difference of two low-passes); high = above 4 kHz; each the RMS of its frame, scaled so the loud 5 % is about 1.
    // Kick: the bass rises clearly above its last 8 frames (as in the Particle Words test), then dies away in ±0.12 s.
    const pole = (hz) => Math.exp(-2 * Math.PI * hz / sr);
    const a150 = pole(150), a400 = pole(400), a2k = pole(2000), a4k = pole(4000);
    const frames = Math.ceil((n / sr) * FPS), per = sr / FPS;
    const bass = new Float32Array(frames), mid = new Float32Array(frames), high = new Float32Array(frames);
    let y1 = 0, y2 = 0, l4 = 0, l2 = 0, l4k = 0;
    for (let f = 0; f < frames; f++) {
      let sb = 0, sm = 0, sh = 0, cnt = 0;
      const end = Math.min(n, Math.floor((f + 1) * per));
      for (let i = Math.floor(f * per); i < end; i++) {
        let s = 0;
        for (let c = 0; c < ch; c++) s += chans[c][i];
        s /= ch;
        y1 = (1 - a150) * s + a150 * y1; y2 = (1 - a150) * y1 + a150 * y2;
        l4 = (1 - a400) * s + a400 * l4; l2 = (1 - a2k) * s + a2k * l2; l4k = (1 - a4k) * s + a4k * l4k;
        const m = l2 - l4, h = s - l4k;
        sb += y2 * y2; sm += m * m; sh += h * h; cnt++;
      }
      const k = Math.max(1, cnt);
      bass[f] = Math.sqrt(sb / k); mid[f] = Math.sqrt(sm / k); high[f] = Math.sqrt(sh / k);
    }
    for (const arr of [bass, mid, high]) {
      const sorted = Array.from(arr).sort((x, y) => x - y);
      const p95 = sorted[Math.floor(sorted.length * 0.95)] || 1;
      for (let f = 0; f < frames; f++) arr[f] = Math.min(1.4, arr[f] / p95);
    }
    const kick = new Float32Array(frames);
    const decay = Math.exp(-1 / (0.12 * FPS));
    let last = -9;
    for (let f = 0; f < frames; f++) {
      let hit = 0;
      if (f >= 8 && f - last > 2) {
        let m = 0;
        for (let q = 1; q <= 8; q++) m += bass[f - q];
        const rise = bass[f] - m / 8;
        if (rise > 0.16 && bass[f] > 0.45) { hit = Math.min(1, rise * 2.5); last = f; }
      }
      kick[f] = Math.max(hit, f ? kick[f - 1] * decay : 0);
    }
    return { bass, mid, high, kick };
  }

  // ================================================================== the look "Plain": one frame, from t alone
  // Nothing is kept between frames, so the preview can jump anywhere and the export gives the same picture.
  const LEAD = 0.45, HOLD = 1.4, FADE_IN = 0.22, FADE_OUT = 0.18;
  function pageTimes(pages, T) {
    const out = pages.map((p) => ({ start: T[p.ks[0]][0], end: T[p.ks[p.ks.length - 1]][1] }));
    for (let i = 0; i < out.length; i++) out[i].appear = out[i].start - LEAD;
    for (let i = 1; i < out.length; i++) out[i].appear = Math.max(out[i].appear, Math.min(out[i - 1].start + 0.25, out[i].start));
    for (let i = 0; i < out.length; i++) {
      const next = out[i + 1];
      out[i].leave = next ? Math.min(out[i].end + HOLD, next.appear) : out[i].end + HOLD;
      out[i].leave = Math.max(out[i].leave, out[i].appear + 0.1);
    }
    return out;
  }
  // The camera layer (L5): breathing on the bass, a punch on the kick, a slow sway and a tilt. Around the middle.
  // L6: tilt3d, a light turn in depth that breathes on the bass (Kinetic Type).
  function cameraOf(c, u, W, H, k) {
    if (!c || !(c.breath || c.punch || c.sway || c.tilt || c.tilt3d)) return null;
    const zoom = 1 + c.breath * 0.035 * u.bass + c.punch * 0.07 * u.kick;
    const rot = ((c.tilt + c.sway * 1.6 * Math.sin(u.time * 0.37)) * Math.PI) / 180;
    const deg = Math.PI / 180, d3 = c.tilt3d || 0;
    return { cx: W / 2, cy: H / 2, zoom, rot,
      dx: c.sway * 9 * Math.sin(u.time * 0.23) * k, dy: c.sway * 7 * Math.cos(u.time * 0.31) * k,
      yaw: d3 * (7 * Math.sin(u.time * 0.19) + 2 * u.bass) * deg, pitch: d3 * (4 * Math.sin(u.time * 0.13 + 1) + 3 * u.bass) * deg };
  }
  // The look's palettes, or the first rule whose words are in the song's style (synthwave → neon, lo-fi → warm)
  function paletteFor(look, style) {
    const s = (style || "").toLowerCase();
    for (const r of look.palette_by_style || []) if (r.match.some((w) => s.includes(w))) return r;
    return look.palettes;
  }
  // scene: {layout, T, times, early, dur, audio, look, typo, cam, palettes, fmt, title, titleText, madeWith, W, H};
  // returns what Renderer.draw takes. The typography styles: "lines" here, "justified-stack" in stackWords, and
  // "particle-form" in the particles (particleFrame).
  function frameOf(scene, t) {
    const { layout, T, W, typo } = scene;
    const k = W / designSize(scene.fmt)[0];
    const ts = t + (scene.early || 0);
    const times = scene.times;
    // the page in view (the last one that appeared), and the palette: chorus or not, crossfading as pages change
    let pi = -1;
    for (let i = 0; i < times.length; i++) if (times[i].appear <= ts) pi = i;
    const chorus = (i) => (i >= 0 && isChorus(layout.pages[i].section) ? 1 : 0);
    let m = chorus(pi);
    if (pi >= 0 && chorus(pi - 1) !== m && scene.look.palette_change !== "cut") {  // L6: "cut" jumps (Kinetic Type)
      m = mix([chorus(pi - 1)], [m], smooth(times[pi].appear, times[pi].appear + 0.8, ts))[0];
    }
    const pv = scene.palettes.verse.map(hex), pc = scene.palettes.chorus.map(hex);
    const pal = pv.map((c, i) => mix(c, pc[i], m));
    const A = scene.audio;
    const fi = Math.floor(t * FPS);
    const at = (arr) => (arr && arr.length ? arr[clamp(fi, 0, arr.length - 1)] || 0 : 0);
    const tv = travelOf(scene);  // L7: the distance travelled and the speed now
    const tf = clamp(fi, 0, tv.speed.length - 1);
    const u = { time: t, bass: at(A && A.bass), mid: at(A && A.mid), high: at(A && A.high), kick: at(A && A.kick), chorus: m,
      progress: scene.dur ? clamp(t / scene.dur, 0, 1) : 0, pal: new Float32Array(pal.flat()),
      travel: tv.travel[tf] + tv.speed[tf] * (t - tf / FPS), speed: tv.speed[tf] };
    const frame = { look: scene.look, u, cam: cameraOf(scene.cam, u, W, scene.H, k), items: [] };
    const chrome = typo.fill === "chrome";
    if (chrome) {  // L7: the chrome of Neon Grid, from the palette: dark top to a bright horizon, dark below to warm
      const white = [1, 1, 1], black = [0, 0, 0];
      frame.chrome = new Float32Array([...mix(pal[2], black, 0.45), ...mix(pal[2], white, 0.85), ...mix(pal[0], pal[3], 0.3),
        ...mix(pal[3], [1, 0.85, 0.4], 0.5)]);
    }
    const col = (part, alpha) => [...pal[typo[part].color], typo[part].alpha * alpha];
    const f = layout.font;
    const push = (it) => {  // a word, with its shadow under it when the look has one
      if (chrome) it.chrome = true;
      if (typo.shadow > 0) {
        const o = 5 * k;
        frame.items.push({ ...it, x: it.x + o, base: it.base + o, cx: it.cx != null ? it.cx + o : null, cy: it.cy != null ? it.cy + o : null,
          col: [0, 0, 0, 0.7 * typo.shadow * it.col[3]], glow: 0, soft: 0.09, chrome: false });
      }
      frame.items.push(it);
    };
    const form = typo.style === "particle-form";  // L6: the particles make the words (and the title)
    // the title over an instrumental intro of 3.5 s or more
    const first = times.length ? times[0].appear : Infinity;
    if (!form && scene.title && first >= 3.5 && t < first) {
      const a = smooth(0.3, 1.0, t) * (1 - smooth(first - 1.0, first - 0.3, t));
      if (a > 0.003) {
        const VW = designSize(scene.fmt)[0];
        const box = layout.box;
        const size = Math.min(FORMATS[scene.fmt].max * 0.8, (box.w * 0.9) / Math.max(1, widthOf(scene.titleText, f)));
        const w = widthOf(scene.titleText, f) * size;
        push({ text: scene.titleText, font: f, x: (VW / 2 - w / 2) * k,
          base: (box.y + box.h / 2 + (layout.met.asc - layout.met.desc) * size / 2) * k, size: size * k,
          col: col("sung", a * 0.92), glow: 0.25 * a, reach: 0.3 });
      }
    }
    if (pi >= 0 && !form) {
      const tm = times[pi];
      const cut = typo.enter === "cut";  // L6: there at once and gone at once (Kinetic Type)
      const fadeIn = cut ? 0.001 : typo.enter === "slam" ? 0.06 : FADE_IN;
      const fadeOut = cut ? 0.04 : FADE_OUT;
      const alpha = smooth(tm.appear, tm.appear + fadeIn, ts) * (1 - smooth(tm.leave - fadeOut, tm.leave, ts));
      const page = layout.pages[pi];
      const liquid = typo.style === "liquid-break";
      if (typo.style === "flyby") flyWords(scene, pi, ts, k, col, push);
      else if (alpha > 0.003 && page.rows) stackWords(scene, page, ts, alpha, k, col, push);
      else if (alpha > 0.003) {
        const rise = typo.enter === "rise" ? (1 - smooth(tm.appear, tm.appear + FADE_IN, ts)) * 14 : 0;
        const slam = typo.enter === "slam" ? 1 + 0.25 * (1 - smooth(tm.appear, tm.appear + 0.12, ts)) : 1;
        // L7, liquid-break: the page rises out of the liquid and melts back into it
        const wPage = liquid ? Math.max(1 - smooth(tm.appear, tm.appear + 0.5, ts), smooth(tm.leave - 0.45, tm.leave, ts)) : 0;
        page.place.forEach((p, q) => {
          const [s, e] = T[p.k];
          let c = col("upcoming", alpha), glow = typo.upcoming.glow * alpha, scale = typo.upcoming.scale;
          let warp = 1;  // liquid-break: words still to come are under the liquid
          if (ts >= e) {
            c = col("sung", alpha); glow = typo.sung.glow * alpha; scale = typo.sung.scale;
            warp = 0.5 * smooth(e, e + 0.8, ts);  // sung: slowly back under
          } else if (ts >= s) {
            c = col("active", alpha);
            glow = typo.active.glow * alpha;
            scale = (typo.active.hold || 1) * (1 + (typo.active.scale - 1) * (1 - smooth(0, 0.16, ts - s)));
            warp = 1 - smooth(0, 0.15, ts - s);  // breaking through: sharp
          }
          const cx = (p.x + p.w / 2) * k, cy = (p.base - page.mid * page.size) * k;
          const it = { text: p.text, font: f, x: p.x * k, base: (p.base + rise) * k, size: page.size * k,
            col: c, glow, reach: 0.22, scale: scale * slam, cx, cy: cy + rise * k };
          if (liquid) {
            it.warp = clamp(Math.max(warp, wPage), 0, 1) * (typo.warp ?? 0.7);
            const bob = Math.sin(t * 1.3 + q * 0.9) * 4 * it.warp * k;  // under the liquid a word floats a little
            it.base += bob; it.cy += bob;
          }
          push(it);
        });
      }
    }
    if (scene.particles) frame.particles = particleFrame(scene, t);
    // "Made with Biniru Music Lab": small and calm in the last 2 s, inside the safe box; the camera leaves it alone
    if (scene.madeWith && t >= scene.dur - MADE_SECONDS) {
      const a = smooth(scene.dur - MADE_SECONDS, scene.dur - MADE_SECONDS + 0.4, t) * 0.8;
      const box = layout.box;
      const size = 30;
      const w = widthOf(MADE_WITH, f) * size;
      frame.items.push({ text: MADE_WITH, font: f, x: (box.x + (box.w - w) / 2) * k, base: (box.y + box.h - size * 0.4) * k,
        size: size * k, col: [...pal[typo.sung.color], a], fixed: true });
    }
    return frame;
  }

  // L7, the typography style "flyby" (Tunnel Flight): a page comes at you out of the distance (from the middle of the safe
  // box, small and faint), stays while it is sung and comes slowly nearer, and flies past the camera when the next one
  // comes. Two pages can be in view: the one flying past and the one arriving.
  function flyWords(scene, pi, ts, k, col, push) {
    const { layout, times, T, typo } = scene;
    const f = layout.font;
    const vx = designSize(scene.fmt)[0] / 2, vy = layout.box.y + layout.box.h / 2;  // the vanishing point
    const draw = (i) => {
      const tm = times[i], page = layout.pages[i];
      const q = clamp((ts - tm.appear) / 0.55, 0, 1);
      let sc = (0.05 + 0.95 * (1 - (1 - q) ** 3)) * (1 + 0.05 * clamp((ts - tm.appear) / Math.max(1, tm.leave - tm.appear), 0, 1));
      let alpha = smooth(0.05, 0.45, sc);
      if (ts > tm.leave) {  // past the camera
        const g = ts - tm.leave;
        sc *= Math.exp(3.2 * g);
        alpha *= 1 - smooth(0.05, 0.4, g);
      }
      if (alpha < 0.003) return;
      for (const p of page.place) {
        const [s, e] = T[p.k];
        let c = col("upcoming", alpha), glow = typo.upcoming.glow * alpha, scale = typo.upcoming.scale;
        if (ts >= e) { c = col("sung", alpha); glow = typo.sung.glow * alpha; scale = typo.sung.scale; } else if (ts >= s) {
          c = col("active", alpha);
          glow = typo.active.glow * alpha;
          scale = (typo.active.hold || 1) * (1 + (typo.active.scale - 1) * (1 - smooth(0, 0.16, ts - s)));
        }
        const size = page.size * sc;
        const x = vx + (p.x - vx) * sc, base = vy + (p.base - vy) * sc;
        push({ text: p.text, font: f, x: x * k, base: base * k, size: size * k, col: c, glow, reach: 0.22, scale,
          cx: (x + (p.w * sc) / 2) * k, cy: (base - page.mid * size) * k });
      }
    };
    if (pi > 0 && ts < times[pi - 1].leave + 0.45) draw(pi - 1);
    draw(pi);
  }

  // L7: how far the picture has travelled (u_travel, Tunnel Flight) and how fast it goes now (u_speed): a speed that
  // follows the energy of the song (bass and middle, smoothed over ±0.4 s), 1.5× in a chorus and 3× in a drop (gliding
  // there in ±0.5 s), summed over the song. Worked out once for the whole song, so a frame still follows from t alone.
  function travelOf(scene) {
    const c = scene.tcache;
    if (c && c.audio === scene.audio && c.times === scene.times && c.early === scene.early) return c;
    const n = Math.max(1, Math.ceil((scene.dur || 1) * FPS) + 2);
    const A = scene.audio && scene.audio.bass && scene.audio.bass.length ? scene.audio : null;
    const pages = scene.layout.pages, times = scene.times, early = scene.early || 0;
    const speed = new Float32Array(n), travel = new Float32Array(n + 1);
    const ae = Math.exp(-1 / (0.4 * FPS)), am = Math.exp(-1 / (0.5 * FPS));
    let e = 0.5, mul = 1, pi = -1;
    for (let fr = 0; fr < n; fr++) {
      while (pi + 1 < times.length && times[pi + 1].appear <= fr / FPS + early) pi++;
      const sec = pi >= 0 ? pages[pi].section || "" : "";
      const target = /drop/i.test(sec) ? 3 : isChorus(sec) ? 1.5 : 1;
      mul = target + (mul - target) * am;
      const g = A ? Math.min(fr, A.bass.length - 1) : 0;
      const raw = A ? (A.bass[g] + A.mid[g]) / 2 : 0.5;
      e = raw + (e - raw) * ae;
      speed[fr] = (0.35 + 0.65 * Math.min(1.3, e)) * mul;
      travel[fr + 1] = travel[fr] + speed[fr] / FPS;
    }
    scene.tcache = { audio: scene.audio, times: scene.times, early: scene.early, speed, travel };
    return scene.tcache;
  }

  // L6: the words of a justified-stack page in one frame. The word being sung keeps active.hold × its size, with a pop of
  // active.scale at its start that settles in 0.12 s; a long note (over 0.6 s) stretches it sideways while it lasts. A
  // row that grows wider than the safe box shrinks as a whole around its middle, and the rest of the row moves along.
  function stackWords(scene, page, ts, alpha, k, col, push) {
    const { typo, T } = scene;
    const f = scene.layout.font;
    const onTop = [];  // the word being sung is drawn last
    for (const row of page.rows) {
      const ws = [];
      let width = row.space * (row.last - row.first);
      for (let q = row.first; q <= row.last; q++) {
        const p = page.place[q];
        const [s, e] = T[p.k];
        let part = "upcoming", u = 1, sx = 1;
        if (ts >= e) part = "sung";
        else if (ts >= s) {
          part = "active";
          u = (typo.active.hold || 1) * (1 + (typo.active.scale - 1) * (1 - smooth(0, 0.12, ts - s)));
        }
        if (typo.stretch > 0 && e - s > 0.6) {
          const amt = typo.stretch * 0.6 * clamp((e - s - 0.6) / 0.8, 0, 1);
          const g = ts < s ? 0 : ts < e ? smooth(s + 0.1, e, ts) : 1 - smooth(e, e + 0.15, ts);
          sx = 1 + amt * g;
        }
        ws.push({ p, part, u, sx, w: p.w * u * sx });
        width += p.w * u * sx;
      }
      const rf = Math.min(1, (page.maxW * 0.99) / width);
      let x = row.cx - (width * rf) / 2;
      for (const it of ws) {
        const item = { text: it.p.text, font: f, x: x * k, base: (row.mid + (row.base - row.mid) * rf * it.u) * k,
          size: it.p.size * rf * it.u * k, sx: it.sx, col: col(it.part, alpha), glow: typo[it.part].glow * alpha, reach: 0.22 };
        if (it.part === "active") onTop.push(item); else push(item);
        x += (it.w + row.space) * rf;
      }
    }
    onTop.forEach(push);
  }

  // ------------------------------------------------------------------ L6: the particles' pages, homes and ring
  // The pages as the particles see them (times shown early already, in seconds of the song): the title over an
  // instrumental intro (particle-form makes it from particles too), then every page of the layout. burst = how hard a
  // page is blown away when it leaves: harder into a chorus, and with the bass (as in the test).
  const wordOf = (pg, p, s, e) => {
    const size = p.size || pg.size;
    return { cx: p.x + p.w / 2, cy: p.base - pg.mid * size, hw: p.w / 2, hh: size * 0.45, s, e };
  };
  function particlePages(scene) {
    const c = scene.pcache;
    if (c && c.times === scene.times && c.early === scene.early && c.audio === scene.audio) return c.list;
    const early = scene.early || 0;
    const list = [];
    const first = scene.times.length ? scene.times[0].appear - early : Infinity;
    const tp = scene.titlePage;
    if (tp && first >= 3.5) {
      list.push({ page: tp, appear: 0.3, leave: Math.max(1.3, first - 1.0), chorus: false, title: true,
        words: tp.place.map((p) => wordOf(tp, p, -1, -1)) });
    }
    scene.layout.pages.forEach((pg, i) => {
      const tm = scene.times[i];
      list.push({ page: pg, appear: tm.appear - early, leave: tm.leave - early, chorus: isChorus(pg.section),
        words: pg.place.map((p) => { const [s, e] = scene.T[p.k]; return wordOf(pg, p, s - early, e - early); }) });
    });
    const bass = scene.audio && scene.audio.bass;
    const bassAt = (tt) => (bass && bass.length ? bass[clamp(Math.floor(tt * FPS), 0, bass.length - 1)] : 0);
    const lay = scene.particles, f = scene.layout.font;
    list.forEach((pp, i) => {
      const nx = list[i + 1];
      pp.burst = (nx ? (nx.chorus && !pp.chorus ? 1.8 : 0.9) : 1.0) + 0.5 * bassAt(pp.leave);
      pp.scale = clamp(pp.page.size / 124, 0.45, 1.2);  // the test's particles were made for letters of 124 px
      pp.key = `${lay.count}|${lay.ring}|${pp.chorus}|${f.key}|`
        + pp.page.place.map((p) => `${p.text}@${p.x.toFixed(1)},${p.base.toFixed(1)},${(p.size || pp.page.size).toFixed(2)}`).join(";");
    });
    scene.pcache = { times: scene.times, early: scene.early, audio: scene.audio, list };
    return list;
  }
  // The ring at time tt (seconds of the song, shown early): around the word that starts within RING_LEAD s, gliding
  // there in 0.22 s; from the last word of the page before when the pages follow each other. v = how much it is there.
  function ringAt(list, tt) {
    if (!list.length) return null;
    let bi = -1;
    for (let i = 0; i < list.length; i++) if (list[i].appear <= tt) bi = i;
    if (bi < 0) {
      const w0 = list[0].words[0];
      return w0 ? { cx: w0.cx, cy: w0.cy, hw: w0.hw, hh: w0.hh, v: 0 } : null;
    }
    const pp = list[bi], ws = pp.words;
    if (!ws.length) return null;
    let w = 0;
    for (let i = 0; i < ws.length; i++) if (ws[i].s <= tt + RING_LEAD) w = i;
    const prev = bi > 0 ? list[bi - 1] : null;
    const follows = prev && !prev.title && prev.words.length && prev.leave >= pp.appear - 0.05;
    const from = w > 0 ? ws[w - 1] : follows ? prev.words[prev.words.length - 1] : ws[0];
    const to = ws[w];
    const q = smooth(0, 0.22, tt - (w > 0 ? to.s - RING_LEAD : pp.appear));
    const L = (a, b) => a + (b - a) * q;
    const v = pp.title ? 0 : (follows ? 1 : smooth(pp.appear, pp.appear + 0.3, tt)) * (1 - smooth(pp.leave, pp.leave + 0.3, tt));
    return { cx: L(from.cx, to.cx), cy: L(from.cy, to.cy), hw: L(from.hw, to.hw), hh: L(from.hh, to.hh), v };
  }
  function particleFrame(scene, t) {
    const list = particlePages(scene);
    let bi = -1;
    for (let i = 0; i < list.length; i++) if (list[i].appear <= t) bi = i;
    const lay = scene.particles;
    const ring = new Float32Array(RING_N * 4), ringV = new Float32Array(RING_N);
    const t0 = t - (RING_N - 1) * RING_STEP;
    let last = null;
    for (let j = 0; lay.ring && j < RING_N; j++) {
      const r = ringAt(list, t0 + j * RING_STEP) || last;
      if (!r) continue;
      ring.set([r.cx, r.cy, r.hw, r.hh], j * 4);
      ringV[j] = r.v;
      last = { ...r, v: 0 };
    }
    return { layer: lay, typo: scene.typo, form: scene.typo.style === "particle-form", A: bi > 0 ? list[bi - 1] : null,
      B: bi >= 0 ? list[bi] : null, t, dres: designSize(scene.fmt), ring, ringV, ringT0: t0, homes: (pp) => homesOf(scene, pp) };
  }
  // Where the particles of a page sit: the letters drawn once with Canvas2D and sampled on a grid that follows the size
  // (about 40 points across the height of a letter), shaken a little so it is not a grid, shuffled with a seed of the
  // page (the same page gives the same particles), and at most 60 % of the particles (80 % in a chorus: a bigger swarm).
  const homeCache = new Map();
  let sampleCtx = null;
  function hashStr(s) {
    let h = 2166136261;
    for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }
  function homesOf(scene, pp) {
    let h = homeCache.get(pp.key);
    if (h) return h;
    const lay = scene.particles, f = scene.layout.font, N = lay.count;
    const cap = Math.floor((pp.chorus ? 0.8 : 0.6) * swarmStart(lay));
    if (!sampleCtx) {
      const c = document.createElement("canvas");
      c.width = 2048; c.height = 640;
      sampleCtx = c.getContext("2d", { willReadFrequently: true });
    }
    const ctx = sampleCtx, CW = ctx.canvas.width, CH = ctx.canvas.height;
    let seed = hashStr(pp.key) || 1;
    const rnd = () => { seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0; return seed / 4294967296; };
    const pts = [];
    pp.page.place.forEach((p, wi) => {
      const size = p.size || pp.page.size;
      ctx.font = css(f, size);
      const m = ctx.measureText(p.text);
      const pad = 4;
      const left = Math.max(0, Math.ceil(m.actualBoundingBoxLeft || 0));
      const asc = Math.ceil(m.actualBoundingBoxAscent || size), desc = Math.ceil(m.actualBoundingBoxDescent || size * 0.3);
      const w = Math.min(CW, Math.ceil(Math.max(m.width, m.actualBoundingBoxRight || 0)) + left + 2 * pad);
      const hgt = Math.min(CH, asc + desc + 2 * pad);
      ctx.clearRect(0, 0, w, hgt);
      ctx.fillStyle = "#fff";
      ctx.textBaseline = "alphabetic";
      ctx.fillText(p.text, pad + left, pad + asc);
      const img = ctx.getImageData(0, 0, w, hgt).data;
      const step = clamp(size / 41, 1.5, 3.2);
      for (let y = 0; y < hgt; y += step) {
        for (let x = 0; x < w; x += step) {
          const jx = x + (rnd() - 0.5) * step * 0.7, jy = y + (rnd() - 0.5) * step * 0.7;
          const ix = clamp(Math.round(jx), 0, w - 1), iy = clamp(Math.round(jy), 0, hgt - 1);
          if (img[(iy * w + ix) * 4 + 3] > 128) pts.push(p.x - pad - left + jx, p.base - pad - asc + jy, wi);
        }
      }
    });
    const n = pts.length / 3;
    const order = Array.from({ length: n }, (_, i) => i);
    for (let i = n - 1; i > 0; i--) { const j = Math.floor(rnd() * (i + 1)); [order[i], order[j]] = [order[j], order[i]]; }
    h = new Float32Array(N * 3);
    const use = Math.min(n, cap);
    for (let i = 0; i < N; i++) {
      if (i < use) h.set([pts[order[i] * 3], pts[order[i] * 3 + 1], pts[order[i] * 3 + 2]], i * 3);
      else h[i * 3 + 2] = -1;
    }
    homeCache.set(pp.key, h);
    if (homeCache.size > 48) homeCache.delete(homeCache.keys().next().value);
    return h;
  }

  // A scene for one size and one look: everything frameOf needs. T may be the editor's live times (the preview).
  function makeScene(src, project, W, H, look = lookOf(project.look)) {
    const typo = layerOf(look, "typography");
    const fontKey = project.font || typo.font;
    const f = fontOf(fontKey);
    const upper = !!(f.upper || typo.upper);
    const layout = buildPages(src.words, src.lines, fontKey, project.format, upper, typo);
    const scene = { layout, T: src.T, early: src.early, dur: src.dur, audio: src.audio, look, typo, cam: layerOf(look, "camera"),
      palettes: paletteFor(look, src.style), fmt: project.format, title: !!src.title,
      titleText: upper ? (src.title || "").toLocaleUpperCase() : src.title || "", madeWith: project.made_with !== false, W, H,
      particles: layerOf(look, "particles") };
    scene.times = pageTimes(layout.pages, src.T);
    if (typo.style === "particle-form" && src.title) {  // the title as particles: laid out like a line, a little smaller
      const ws = src.title.split(/\s+/).filter(Boolean).map((w) => ({ w }));
      const tl = ws.length ? buildPages(ws, [{ first: 0, last: ws.length - 1, section: "" }], fontKey, project.format, upper,
        { ...typo, style: "lines", size: 0.8 }) : null;
      scene.titlePage = tl && tl.pages.length === 1 ? tl.pages[0] : null;
    }
    return scene;
  }

  // ================================================================== tabs and the project view (L3)
  const tabs = { open: [], active: "" };  // song ids; active "" = Library
  const projects = new Map();             // id -> { m, project, videos, info, audio, audioP }
  const renders = new Map();              // id -> render state (one runs at a time)
  let view = null;                        // the DOM of the project view (built once)
  let preview = null;                     // { renderer, raf, key, layoutKey, scene }
  let entering = null;

  const song = (id) => (state.library || []).find((m) => m.id === id);
  window.lyricVideoActive = () => !!tabs.active;

  function saveTabs() {
    api("/api/lyricvideo/tabs", { method: "PUT", json: { open: tabs.open, active: tabs.active } }).catch(() => {});
  }

  function paintTabs() {
    const bar = $("#lv-tabs");
    bar.hidden = !tabs.open.length;
    bar.textContent = "";
    const lib = make("button", `lv-tab${tabs.active ? "" : " active"}`, "Library");
    lib.type = "button";
    lib.addEventListener("click", () => activate(""));
    bar.appendChild(lib);
    for (const id of tabs.open) {
      const m = song(id) || (projects.get(id) || {}).m || { title: "Song" };
      const b = make("div", `lv-tab${tabs.active === id ? " active" : ""}`);
      b.setAttribute("role", "tab");
      // review 22 Dec: "Lyric video —" on every tab ate the bar on a narrow window
      const name = make("button", "lv-tab-name", `🎬 ${m.title || "Song"}`);
      name.type = "button";
      name.title = `Lyric video of ${m.title || "this song"}`;
      name.addEventListener("click", () => activate(id));
      b.appendChild(name);
      const r = renders.get(id);
      if (r && (r.state === "rendering" || r.state === "waiting" || r.state === "finishing")) {
        b.appendChild(make("span", "lv-tab-busy", r.state === "waiting" ? "waiting" : `${Math.round(r.pct * 100)} %`));
      }
      const x = make("button", "lv-tab-x", "×");
      x.type = "button";
      x.title = "Close this lyric video (it is saved)";
      x.setAttribute("aria-label", `Close the lyric video of ${m.title || "this song"}`);
      x.addEventListener("click", (e) => { e.stopPropagation(); closeTab(id); });
      b.appendChild(x);
      bar.appendChild(b);
    }
  }

  // ⋯ › Lyric video…: opens (or goes to) the song's tab
  async function openLyricVideo(m) {
    if (!tabs.open.includes(m.id)) {
      if (tabs.open.length >= 12) { showError("Twelve lyric videos are open. Close one first."); return; }
      tabs.open.push(m.id);
    }
    await activate(m.id);
  }
  window.openLyricVideo = openLyricVideo;

  async function closeTab(id) {
    const r = renders.get(id);
    if (r && ["waiting", "rendering", "finishing"].includes(r.state)) {
      if (!(await askConfirm("Stop the render?", "This lyric video is being made. Closing its tab stops it.",
        { ok: "Stop and close", danger: true, cancelLabel: "Keep rendering" }))) return;
      r.stop();
    }
    if (tabs.active === id) {
      const i = tabs.open.indexOf(id);
      const next = tabs.open[i + 1] || tabs.open[i - 1] || "";
      if (!(await activate(next === id ? "" : next, id))) return;
    }
    tabs.open = tabs.open.filter((x) => x !== id);
    projects.delete(id);
    paintTabs();
    saveTabs();
  }

  // A song that cannot be opened (deleted, or the looks did not load): the tab goes without switching tabs, which
  // closeTab() would do, and that switch would wait for the very enter() that calls this (review 22 Dec: deadlock).
  function dropTab(id) {
    tabs.open = tabs.open.filter((x) => x !== id);
    projects.delete(id);
    if (tabs.active === id) {
      tabs.active = "";
      if (view) view.id = "";
      document.body.classList.remove("lv-on");
      $("#lv-view").hidden = true;
      if (typeof renderLibrary === "function") renderLibrary();
    }
    paintTabs();
    saveTabs();
  }

  // Switch to the library ("") or a project. The project that is left saves first (the editor, the position).
  // One switch at a time: two quick clicks during a save would otherwise close the editor twice (review 22 Dec).
  let tabOp = Promise.resolve();
  function activate(id) {
    const run = tabOp.then(() => switchTo(id));
    tabOp = run.catch(() => {});
    return run;
  }
  async function switchTo(id) {
    if (entering) await entering;
    if (id === tabs.active && (id === "" || (view && view.id === id))) { paintTabs(); return true; }
    if (tabs.active && !(await leave())) return false;
    tabs.active = id;
    paintTabs();
    saveTabs();
    document.body.classList.toggle("lv-on", !!id);
    $("#lv-view").hidden = !id;
    if (!id) {
      if (typeof renderLibrary === "function") renderLibrary();
      return true;
    }
    if (typeof player !== "undefined" && player && !player.paused) player.pause();
    entering = enter(id).finally(() => { entering = null; });
    await entering;
    return true;
  }

  async function leave() {
    const p = view && view.id ? projects.get(view.id) : null;
    const now = window.lyricEditorNow && window.lyricEditorNow();
    if (p && now && now.id === view.id) saveProject(view.id, { position: Math.round(now.t * 100) / 100 }, true);
    if (window.unmountLyricEditor && !(await window.unmountLyricEditor())) return false;
    stopPreview();
    if (view) view.id = "";
    return true;
  }

  async function enter(id) {
    buildView();
    view.id = id;
    const m = song(id) || { id, title: "Song" };
    let data;
    try {
      [data] = await Promise.all([api(`/api/library/${id}/lyricvideo`), loadLooks()]);
    } catch (e) {
      showError(e.message);
      dropTab(id);
      return;
    }
    if (view.id !== id) return;  // another tab was chosen while this one loaded
    let p = projects.get(id);
    if (!p) { p = { m, audio: null, audioP: null }; projects.set(id, p); }
    Object.assign(p, { m: song(id) || m, project: data.project, videos: data.videos, info: data });
    paintTabs();
    paintSide(p);
    paintVideos(p);
    paintRender(p);
    view.title.textContent = data.title || "Song";
    view.col.scrollTop = 0;  // another song's tab opened half-way down the column (review 22 Dec)
    view.lostNote.hidden = true;  // the preview fills it in for this song
    if (!data.timed) { showEmpty(p, data); return; }
    view.empty.hidden = true;
    view.frame.hidden = false;
    if (!p.audioP) p.audioP = analyse(id).then((a) => { p.audio = a; return a; }).catch(() => null);
    await loadAllFonts();
    if (view.id !== id) return;
    const ok = await window.mountLyricEditor(view.editor, p.m, { listHost: view.lines, position: data.project.position || 0 });
    if (!ok || view.id !== id) return;
    addFold();
    p.made = (p.m.lyric_timing && p.m.lyric_timing.made) || "";  // the timing it opened with: a new one mounts again
    if (!data.project.position) {  // a first visit opens at the first sung line, not on an empty intro (review 22 Dec)
      const now = window.lyricEditorNow && window.lyricEditorNow();
      const first = now && now.lines ? now.lines.find((ln) => !ln.lost) : null;
      if (first && now.T[first.first]) window.lyricEditorSeek(Math.max(0, now.T[first.first][0] - 0.3));
    }
    startPreview(p);
  }

  // Review 22 Dec: on a laptop the timing editor took the lower half and pushed the looks out of view, while most people
  // never touch it. On a low window it folds to its title and play row; "Fix the timing ▾" opens it (remembered).
  const foldOpen = () => { const s = store.get("lv.timingOpen"); return s === "1" || (s !== "0" && window.innerHeight >= 900); };
  function paintFold() {
    const b = view && view.editor.querySelector(".lv-fold");
    if (!b) return;
    const open = foldOpen();
    view.editor.classList.toggle("folded", !open);
    b.textContent = open ? "Hide the timing ▴" : "Fix the timing ▾";
    b.setAttribute("aria-expanded", String(open));
    fitFrame();
  }
  function addFold() {
    const head = view.editor.querySelector(".le-head");
    if (!head || head.querySelector(".lv-fold")) { paintFold(); return; }
    const b = make("button", "chip lv-fold");
    b.type = "button";
    b.addEventListener("click", () => { store.set("lv.timingOpen", foldOpen() ? "0" : "1"); paintFold(); });
    head.appendChild(b);
    paintFold();
  }

  // The timing job of this song, while it waits or runs (the job knows its song: "song")
  const timingJobOf = (id) => (state.queue || []).find((j) => j.kind === "timing" && j.song === id
    && (j.state === "running" || j.state === "queued"));

  function showEmpty(p, data) {
    view.frame.hidden = true;
    view.empty.hidden = false;
    view.editor.textContent = "";
    view.lines.textContent = "";
    const job = data.instrumental ? null : timingJobOf(p.m.id);
    const key = data.instrumental ? "i" : job ? `${job.state}|${Math.round((job.progress || 0) * 100)}` : `${data.has_lyrics}`;
    if (view.empty.dataset.key === key && view.empty.childElementCount) return;  // the job poll repaints only on change
    view.empty.dataset.key = key;
    view.empty.textContent = "";
    if (data.instrumental) {
      view.empty.appendChild(make("p", "", "This song has no singing, so there are no lyrics to show."));
      return;
    }
    if (job) {  // review 22 Dec: after "Time the lyrics" the tab looked the same, the only sign was the pill top right
      view.empty.appendChild(make("h3", "", job.state === "running"
        ? `Finding when every word is sung… ${Math.round((job.progress || 0) * 100)} %`
        : "Waiting for its turn on the graphics card…"));
      view.empty.appendChild(make("p", "", "The video appears here by itself. You may close this tab or make music meanwhile."));
      return;
    }
    view.empty.appendChild(make("h3", "", data.has_lyrics ? "First: when is every word sung?" : "First: the lyrics"));
    view.empty.appendChild(make("p", "", data.has_lyrics
      ? "The lyrics of this song are not timed yet. The music model listens to the song and finds every word (it takes about a quarter of the song's length). This tab opens the video when it is done."
      : "This song has no lyrics yet. Paste them, or look them up online (lrclib.net). Then the music model finds when every word is sung."));
    const b = make("button", "chip ask-ok", data.has_lyrics ? "Time the lyrics" : "Add the lyrics…");
    b.type = "button";
    b.addEventListener("click", () => timeLyrics(p.m));
    view.empty.appendChild(b);
  }
  // app.js: the job list was polled
  window.lyricVideoJobsChanged = () => {
    if (!view || !view.id || view.empty.hidden) return;
    const p = projects.get(view.id);
    if (p && p.info && !p.info.timed) showEmpty(p, p.info);
  };

  // The library was loaded again (after a job, a delete, …): new titles, songs that are gone, timing that is done.
  // It is only called after a load, so an empty library is a real one (all songs deleted): its tabs go too.
  window.lyricVideoLibraryChanged = () => {
    if (!tabs.open.length) return;
    const gone = tabs.open.filter((id) => !song(id));
    if (gone.length) {
      for (const id of gone) if (!renders.has(id) || !["waiting", "rendering", "finishing"].includes(renders.get(id).state)) {
        tabs.open = tabs.open.filter((x) => x !== id);
        projects.delete(id);
        if (tabs.active === id) { tabs.active = ""; leave(); document.body.classList.remove("lv-on"); $("#lv-view").hidden = true; }
      }
      saveTabs();
    }
    paintTabs();
    if (tabs.active && view && view.id === tabs.active) {
      const m = song(tabs.active);
      const p = projects.get(tabs.active);
      if (m && p && p.info && !p.info.timed && m.lyric_timing) { view.id = ""; activate(tabs.active); return; }
      // timed AGAIN while open: the editor holds the old times and would save them over the new ones (review 22 Dec)
      if (m && p && p.made && m.lyric_timing && m.lyric_timing.made && m.lyric_timing.made !== p.made
          && !(renders.has(m.id) && ["waiting", "rendering", "finishing"].includes(renders.get(m.id).state))) {
        p.made = m.lyric_timing.made;
        reopen(tabs.active);
      }
    }
  };
  // the same tab again, fresh: leave it (the editor saves) and enter it
  async function reopen(id) {
    const run = tabOp.then(async () => {
      if (tabs.active !== id || !(await leave())) return;
      entering = enter(id).finally(() => { entering = null; });
      await entering;
    });
    tabOp = run.catch(() => {});
    return run;
  }

  // After the first library load: the tabs that were open before the restart.
  window.lyricVideoRestore = async () => {
    let t;
    try { t = await api("/api/lyricvideo/tabs"); } catch (_) { return; }
    tabs.open = (t.open || []).filter((id) => song(id));
    if (!tabs.open.length) return;
    paintTabs();
    if (t.active && tabs.open.includes(t.active)) activate(t.active);
  };

  // ------------------------------------------------------------------ saving the project
  const saveTimers = new Map();
  function saveProject(id, changes, now = false) {
    const p = projects.get(id);
    if (!p) return;
    Object.assign(p.project, changes);
    p.pending = Object.assign(p.pending || {}, changes);
    clearTimeout(saveTimers.get(id));
    const send = () => {
      const body = p.pending;
      p.pending = null;
      if (!body) return;
      api(`/api/library/${id}/lyricvideo`, { method: "PUT", json: body })
        .then(() => { if (view && view.id === id) view.saved.textContent = "Saved"; })
        .catch((e) => { if (view && view.id === id) view.saved.textContent = `Not saved: ${e.message}`; });
    };
    if (now) send(); else { if (view && view.id === id) view.saved.textContent = "Changed…"; saveTimers.set(id, setTimeout(send, 400)); }
  }
  // Closing the page (or F5, or Quit) within the 400 ms: still saved; keepalive outlives the page (review 22 Dec)
  window.addEventListener("pagehide", () => {
    for (const [id, p] of projects) {
      if (!p.pending) continue;
      fetch(`/api/library/${id}/lyricvideo`, { method: "PUT", keepalive: true,
        headers: { ...OWN, "Content-Type": "application/json" }, body: JSON.stringify(p.pending) }).catch(() => {});
      p.pending = null;
    }
  });

  // ------------------------------------------------------------------ the view
  function buildView() {
    if (view) return;
    const root = $("#lv-view");
    view = { root, id: "" };
    const top = make("div", "lv-top");
    const stage = make("div", "lv-stage");
    view.stage = stage;
    view.frame = make("div", "lv-frame");
    view.canvas = make("canvas", "lv-canvas");
    view.canvas.title = "Click to play or pause";
    view.safe = make("div", "lv-safe");
    view.safe.hidden = true;
    view.wait = make("div", "lv-wait", "This look is new here. It is shown as soon as the song on the graphics card is "
      + "ready: a look that is too heavy could stop that song.");
    view.wait.hidden = true;
    view.frame.append(view.canvas, view.safe, view.wait);
    view.empty = make("div", "lv-empty");
    view.empty.hidden = true;
    stage.append(view.frame, view.empty);
    view.canvas.addEventListener("click", () => window.lyricEditorToggle && window.lyricEditorToggle());
    view.canvas.addEventListener("webglcontextlost", (e) => {
      e.preventDefault();
      stopPreview();
      view.lost = true;
      // L5: most likely a look's shader (too heavy): switch it off, Plain comes back with the drawing surface.
      // A reset of the card loses EVERY drawing surface: when a look was just drawn for the first time (a gallery
      // picture), that one is the cause, not the look on screen (review 22 Dec). Wait a moment for the gallery's own
      // lost event, then decide.
      setTimeout(() => {
        const p = projects.get(view.id);
        const look = culprit() || (p && p.project ? lookOf(p.project.look) : null);
        if (look && look.key !== "plain" && (culprit() || Date.now() - lastBadAt > 5000)) markBad(look, heavyWhy(look), true);
      }, 100);
    });
    view.canvas.addEventListener("webglcontextrestored", () => {
      view.lost = false;
      const p = projects.get(view.id);
      if (p) startPreview(p, true);
    });
    new ResizeObserver(() => fitFrame()).observe(stage);

    const linesCol = make("div", "lv-linescol");
    linesCol.appendChild(make("h3", "", "Lines"));
    view.lines = make("div", "lv-lines");
    linesCol.appendChild(view.lines);

    const side = make("aside", "lv-side");
    view.col = side;
    const head = make("div", "lv-sidehead");
    view.title = make("h2", "lv-title");
    view.saved = make("span", "lv-saved", "");
    head.append(view.title, view.saved);
    side.appendChild(head);
    // the steps in order; Render stays in view at the bottom of the column (sticky) however far it scrolls
    view.side = make("div", "lv-settings");
    side.appendChild(view.side);
    view.lostNote = make("p", "lv-lostnote");  // lines left out of the video (not found in the song)
    view.lostNote.hidden = true;
    side.appendChild(view.lostNote);
    view.render = make("div", "lv-render");
    side.appendChild(view.render);
    view.videos = make("div", "lv-videos");
    side.appendChild(view.videos);

    top.append(stage, linesCol, side);
    view.editor = make("div", "lv-editor");
    root.append(top, view.editor);
    window.addEventListener("resize", () => paintFold());
    // After a mouse click a button keeps the focus, and Space would press it again instead of playing (the editor's
    // keys skip controls since 22 Dec): let go of it. A keyboard press (detail 0) keeps the focus where it is.
    for (const el of [root, $("#lv-tabs")]) {
      el.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b && e.detail > 0) b.blur(); });
    }
  }

  function group(title, hint) {
    const g = make("div", "lv-group");
    g.appendChild(make("h3", "", title));
    if (hint) g.appendChild(make("p", "hint", hint));
    return g;
  }
  function choice(options, value, onPick, cls = "") {
    const row = make("div", `lv-choice ${cls}`);
    for (const o of options) {
      const b = make("button", `lv-opt${o.value === value ? " on" : ""}`);
      b.type = "button";
      b.setAttribute("aria-pressed", String(o.value === value));
      b.appendChild(make("span", "lv-opt-label", o.label));
      if (o.note) b.appendChild(make("span", "lv-opt-note", o.note));
      if (o.font) b.querySelector(".lv-opt-label").style.fontFamily = `"${o.font}", ${FALLBACK}`;
      b.addEventListener("click", () => onPick(o.value));
      row.appendChild(b);
    }
    return row;
  }

  function paintSide(p) {
    const box = view.side;
    box.textContent = "";
    const pr = p.project;
    const set = (changes) => {
      if (renders.has(p.m.id) && ["waiting", "rendering", "finishing"].includes(renders.get(p.m.id).state)) {
        showError("This video is being rendered. Change it when the render is done (or stop it).");
        return;
      }
      const old = renders.get(p.m.id);  // the last render's message goes with the next change (review 22 Dec)
      if (old && ["done", "stopped", "error"].includes(old.state)) renders.delete(p.m.id);
      saveProject(p.m.id, changes);
      paintSide(p);
      paintRender(p);
      if (preview) { preview.layoutKey = ""; preview.key = ""; }
      fitFrame();
    };
    // L5: the gallery, each look with a small live picture (drawThumbs) of this song at the moment you are at.
    // Review 22 Dec: on a laptop not one card was in view (7 tall cards under 4 buttons) → a compact grid of pictures
    // with names; what the chosen look is, and what you can do with it, under the grid.
    const look = lookOf(pr.look);
    const timed = !!(p.info && p.info.timed);
    const g1 = group("Look");
    if (!timed) g1.appendChild(make("p", "hint", "First time the lyrics: then every look shows your song."));
    // L8: more looks: from the community, one someone shared (a zip), or one an AI assistant makes with our prompt.
    // U12 (1.2.1): these sat under the gallery and the look's own buttons, out of view on a laptop (at 1366×768 even
    // the gallery does not fit): now a row of three above the gallery, same names, so the guides still match.
    const tools = make("div", "lv-looktools");
    const pickZip = make("input");
    pickZip.type = "file";
    pickZip.accept = ".zip,application/zip";
    pickZip.hidden = true;
    pickZip.className = "lv-lookzip";
    pickZip.addEventListener("change", () => {
      const f = pickZip.files && pickZip.files[0];
      pickZip.value = "";
      if (f) addLook(f, set);
    });
    const comB = make("button", "chip lv-browselooks", "Browse community looks…");
    comB.type = "button";
    comB.title = "Looks other people made and shared (asks GitHub for the list when you click)";
    comB.addEventListener("click", () => browseCommunity(set));
    const addB = make("button", "chip lv-addlook", "Add a look… (.zip)");
    addB.type = "button";
    addB.title = "Install a look someone shared: a zip with look.json and its shaders";
    addB.addEventListener("click", () => pickZip.click());
    const aiB = make("button", "chip lv-ailook", "Make a look with AI…");
    aiB.type = "button";
    aiB.title = "A prompt for Claude, ChatGPT or another assistant, with everything it needs to make a look";
    aiB.addEventListener("click", () => lookPrompt());
    tools.append(pickZip, comB, addB, aiB);
    g1.appendChild(tools);
    const gal = make("div", `lv-gallery${timed ? "" : " untimed"}`);
    view.thumbs = [];
    view.thumbKey = "";
    for (const l of LOOKS) {
      const bad = badLooks.has(l.key);
      const b = make("button", `lv-look${l.key === look.key ? " on" : ""}${bad ? " bad" : ""}`);
      b.type = "button";
      b.setAttribute("aria-pressed", String(l.key === look.key));
      b.title = bad ? `Switched off: ${badLooks.get(l.key)}` : l.note || l.name;
      const c = make("canvas", "lv-thumb");
      const [tw, th] = SIZES[pr.format]["1080p"];
      c.width = Math.round((tw * 240) / Math.max(tw, th));
      c.height = Math.round((th * 240) / Math.max(tw, th));
      const txt = make("span", "lv-look-text");
      txt.append(make("span", "lv-opt-label", l.name));
      if (l.own) txt.append(make("span", "lv-look-by", l.community ? "from the community" : "added by you"));
      if (bad) txt.appendChild(make("span", "lv-look-bad", "Switched off"));
      b.append(c, txt);
      if (bad) {
        b.addEventListener("click", () => offLook(p, l, set));
      } else {
        b.addEventListener("click", () => set({ look: l.key }));
        view.thumbs.push({ look: l, canvas: c });
      }
      gal.appendChild(b);
    }
    g1.appendChild(gal);
    const about = make("div", "lv-lookabout");
    about.append(make("p", "lv-look-note", look.note || ""),
      make("p", "lv-look-by", `${look.name} · ${look.author} · ${look.license}${look.own ? (look.community ? " · from the community" : " · added by you") : ""}`));
    const acts = make("div", "lv-lookacts");
    // L8: share any look as a zip, remove one of your own: next to the look they act on
    // 1.2.1 (review U13): "Save … as a zip", so "Share" means one thing only (with the community)
    const shareB = make("button", "chip lv-sharelook", `Save “${look.name}” as a zip`);
    shareB.type = "button";
    shareB.title = "The look as a zip, to give to someone or to start your own from";
    shareB.addEventListener("click", () => download(`/api/lyricvideo/looks/${look.key}/zip`));
    acts.appendChild(shareB);
    if (look.own && !look.community) {  // v1.2: your own look to the community gallery (through the browser)
      const comB = make("button", "chip lv-communityshare", "Share with the community…");
      comB.type = "button";
      comB.title = "Send this look to the community gallery: the studio saves the zip and opens the form on GitHub";
      comB.addEventListener("click", () => shareCommunity(look));
      acts.appendChild(comB);
    }
    if (look.own) {
      const rmB = make("button", "chip danger lv-removelook", `Remove “${look.name}”…`);
      rmB.type = "button";
      rmB.addEventListener("click", () => removeLook(p, look));
      acts.appendChild(rmB);
    }
    about.appendChild(acts);
    g1.appendChild(about);
    if (looksSkipped.length) {  // for makers: why their look is not in the list (with Copy: paste it to the assistant)
      const why = make("details", "lv-skipped");
      why.appendChild(make("summary", "", `${looksSkipped.length} look${looksSkipped.length > 1 ? "s" : ""} could not be used`));
      const all = looksSkipped.map((s) => `${s.folder}: ${s.why}`).join("\n");
      for (const s of looksSkipped) why.appendChild(make("p", "hint", `${s.folder}: ${s.why}`));
      const cp = make("button", "chip", "Copy");
      cp.type = "button";
      cp.title = "Made with AI? Paste this into the assistant";
      cp.addEventListener("click", async () => {
        try { await navigator.clipboard.writeText(all); cp.textContent = "Copied"; } catch (_) { cp.textContent = "Select it and press Ctrl+C"; }
      });
      why.appendChild(cp);
      g1.appendChild(why);
    }
    box.appendChild(g1);
    // review 22 Dec: the column in the order of the steps (look → format → size → font), Render under it
    const g3 = group("Format");
    g3.appendChild(choice(Object.entries(FORMATS).map(([k, f]) => ({ value: k, label: f.label, note: f.note })), pr.format,
      (v) => set({ format: v }), "lv-formats"));
    const safe = make("label", "switch lv-safe-switch");
    const sIn = make("input");
    sIn.type = "checkbox";
    sIn.checked = !!view.showSafe;
    sIn.addEventListener("change", () => { view.showSafe = sIn.checked; fitFrame(); });
    safe.title = "The part of the picture that TikTok, Shorts and Instagram do not cover with their buttons";
    safe.append(sIn, make("span", "", "Show the safe area (preview only)"));
    g3.appendChild(safe);
    box.appendChild(g3);
    const g4 = group("Size");
    g4.appendChild(choice([{ value: "1080p", label: "1080p", note: "Full HD" }, { value: "4k", label: "4K", note: "twice as sharp, 4× the file" }],
      pr.resolution, (v) => set({ resolution: v }), "lv-sizes"));
    box.appendChild(g4);
    const own = layerOf(look, "typography").font;
    const g2 = group("Font");
    g2.appendChild(choice(FONTS.map((f) => ({ value: f.key, label: f.label, note: f.note + (f.key === own ? " · the look's choice" : ""), font: f.family })),
      pr.font || own, (v) => set({ font: v === own ? "" : v }), "lv-fonts"));
    box.appendChild(g2);
    const made = make("label", "switch lv-made");
    const mIn = make("input");
    mIn.type = "checkbox";
    mIn.checked = pr.made_with !== false;
    mIn.addEventListener("change", () => set({ made_with: mIn.checked }));
    made.title = "Small and calm, in the last 2 seconds. It helps other people find the studio.";
    made.append(mIn, make("span", "", "“Made with Biniru Music Lab” at the end"));
    box.appendChild(made);
  }

  function fitFrame() {
    if (!view || !view.id) return;
    const p = projects.get(view.id);
    if (!p || !p.project) return;
    const [w, h] = SIZES[p.project.format]["1080p"];
    const r = view.stage.getBoundingClientRect();
    const sc = Math.min((r.width - 2) / w, (r.height - 2) / h);
    if (!(sc > 0)) return;
    const fw = Math.floor(w * sc), fh = Math.floor(h * sc);
    view.frame.style.width = `${fw}px`;
    view.frame.style.height = `${fh}px`;
    const fmt = FORMATS[p.project.format];
    Object.assign(view.safe.style, { left: `${fmt.safe[0] * 100}%`, top: `${fmt.safe[1] * 100}%`,
      right: `${(1 - fmt.safe[2]) * 100}%`, bottom: `${(1 - fmt.safe[3]) * 100}%` });
    view.safe.hidden = !view.showSafe;
    if (preview) preview.key = "";
  }

  // ------------------------------------------------------------------ the preview (real time, with the editor's sound)
  function startPreview(p, fresh = false) {
    stopPreview();
    if (fresh || !view.renderer) {
      try { view.renderer = new Renderer(view.canvas); } catch (e) { view.empty.hidden = false; view.empty.textContent = e.message; return; }
    }
    preview = { renderer: view.renderer, raf: 0, key: "", layoutKey: "", scene: null };
    fitFrame();
    const tick = () => {
      if (!preview) return;
      preview.raf = requestAnimationFrame(tick);
      if (view.lost || view.root.hidden) return;
      const now = window.lyricEditorNow && window.lyricEditorNow();
      if (!now || now.id !== p.m.id) return;
      const pr = p.project;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const W = Math.max(2, Math.round(view.frame.clientWidth * dpr)), H = Math.max(2, Math.round(view.frame.clientHeight * dpr));
      // which lines are left out (not found in the song): placing one in the timing brings it back at once
      const lostKey = now.lines.map((ln) => (ln.lost ? "1" : "0")).join("");
      const lookKey = lookOf(pr.look).key;  // a look switched off draws as Plain
      const layoutKey = `${lookKey}|${pr.font}|${pr.format}|${W}x${H}|${lostKey}`;
      const src = { words: now.words, lines: now.lines, T: now.T, early: now.early, dur: now.dur, audio: p.audio,
        title: p.info.title, style: p.info.style };
      const waiting = mustWait(lookOf(pr.look));
      if (view.wait.hidden === waiting) view.wait.hidden = !waiting;
      if (waiting) { drawThumbs(p, src, now); return; }  // the studio's own looks still draw in the gallery
      if (layoutKey !== preview.layoutKey) {
        preview.layoutKey = layoutKey;
        paintLost(now.lines);
        try {
          preview.scene = makeScene(src, pr, W, H);
        } catch (e) {  // review 22 Dec: a scene that throws left the preview black for good (scene null)
          preview.scene = null;
          preview.layoutKey = "";
          markBad(lookOf(pr.look), e.message || String(e));
          return;
        }
      }
      const sc = preview.scene;
      if (!sc) return;
      if (sc.T !== now.T || sc.verDrawn !== now.ver) { sc.T = now.T; sc.times = pageTimes(sc.layout.pages, now.T); sc.verDrawn = now.ver; }
      sc.early = now.early;
      sc.audio = p.audio;
      sc.madeWith = pr.made_with !== false;
      const key = `${now.t.toFixed(3)}|${now.ver}|${layoutKey}|${!!p.audio}|${sc.madeWith}|${now.early}`;
      if (key !== preview.key) {
        preview.key = key;
        preview.renderer.size(W, H);
        try {
          preview.renderer.draw(frameOf(sc, now.t));
        } catch (e) {
          markBad(e instanceof LookError ? e.look : lookOf(pr.look), e.message || String(e));
          return;
        }
        if (now.playing && Math.abs(now.t - (p.lastSavedPos || 0)) > 5) {
          p.lastSavedPos = now.t;
          saveProject(p.m.id, { position: Math.round(now.t * 100) / 100 });
        }
      }
      drawThumbs(p, src, now);
    };
    preview.raf = requestAnimationFrame(tick);
  }

  // The gallery's small pictures: every look at the moment you are at, a few times a second while it plays. One small
  // drawing surface of its own, copied into each card (not a WebGL context per card).
  function drawThumbs(p, src, now) {
    if (!view.thumbs || !view.thumbs.length) return;
    const pr = p.project;
    const tq = now.playing ? Math.floor(now.t * 4) / 4 : now.t;  // 4 pictures a second while playing
    const key = `${tq.toFixed(2)}|${now.ver}|${pr.format}|${pr.font}|${pr.made_with}|${view.thumbs.length}|${!!p.audio}|${src.lines.map((l) => (l.lost ? 1 : 0)).join("")}|${cardBusy()}`;
    if (key === view.thumbKey) return;
    view.thumbKey = key;
    const [w, h] = SIZES[pr.format]["1080p"];
    const sc = 240 / Math.max(w, h);
    const W = Math.round(w * sc), H = Math.round(h * sc);
    if (!view.thumbR) {
      try { view.thumbR = new Renderer(document.createElement("canvas")); } catch (_) { return; }
      view.thumbR.canvas.addEventListener("webglcontextlost", (e) => {
        e.preventDefault();
        view.thumbR = null;
        view.thumbKey = "";
        const c = culprit();
        if (c) markBad(c, heavyWhy(c), true);
      });
    }
    const rd = view.thumbR;
    rd.size(W, H);
    for (const th of view.thumbs) {
      if (badLooks.has(th.look.key)) continue;
      if (mustWait(th.look)) { waitThumb(th, W, H); continue; }
      th.waiting = false;
      const skey = `${th.look.key}|${pr.format}|${pr.font}|${W}x${H}|${now.ver}|${!!p.audio}|${src.lines.map((l) => (l.lost ? 1 : 0)).join("")}`;
      const first = !probed.has(th.look.key);
      try {
        if (th.sceneKey !== skey) { th.sceneKey = skey; th.scene = makeScene({ ...src, T: now.T.map((x) => [x[0], x[1]]) }, pr, W, H, th.look); }
        th.scene.madeWith = pr.made_with !== false;
        if (first) {
          lastProbe = { look: th.look, at: performance.now() };
          try { localStorage.setItem("lv.probing", th.look.key); } catch (_) { /* not kept */ }
        }
        rd.draw(frameOf(th.scene, now.t));
        if (first) {
          rd.gl.finish();  // its first picture is waited for: a shader that stops the card is caught here, by name
          try { localStorage.removeItem("lv.probing"); } catch (_) { /* not kept */ }
          if (rd.gl.isContextLost()) { view.thumbR = null; markBad(th.look, heavyWhy(th.look), true); return; }
          probed.add(th.look.key);
          keepProbed();
        }
      } catch (e) {  // ANY fault while a look is drawn is that look's (review 22 Dec: a TypeError froze the gallery)
        try { localStorage.removeItem("lv.probing"); } catch (_) { /* not kept */ }
        th.sceneKey = "";
        markBad(th.look, e.message || String(e));
        return;
      }
      if (th.canvas.width !== W) th.canvas.width = W;
      if (th.canvas.height !== H) th.canvas.height = H;
      th.canvas.getContext("2d").drawImage(view.thumbR.canvas, 0, 0);
    }
  }
  // A new look's card while the graphics card makes a song (mustWait): a quiet plain picture, drawn once
  function waitThumb(th, W, H) {
    if (th.waiting) return;
    th.waiting = true;
    th.sceneKey = "";
    if (th.canvas.width !== W) th.canvas.width = W;
    if (th.canvas.height !== H) th.canvas.height = H;
    const g = th.canvas.getContext("2d");
    g.fillStyle = "#15171f";
    g.fillRect(0, 0, W, H);
    g.fillStyle = "#9aa0b4";
    g.font = "13px sans-serif";
    g.textAlign = "center";
    g.textBaseline = "middle";
    g.fillText("Shown after the song", W / 2, H / 2);
  }

  // L8: install a look from a zip (the server checks it like every look). Your own look with the same name is replaced
  // only after asking. A new version gets a new chance (switched off before) and new shaders (the renderers keep
  // compiled programs per look).
  async function addLook(file, set, replace = false) {
    const fd = new FormData();
    fd.append("file", file);
    let r;
    try {
      r = await api(`/api/lyricvideo/looks/import${replace ? "?replace=true" : ""}`, { method: "POST", body: fd });
    } catch (e) {
      if (e.status === 409 && !replace) {
        if (await askConfirm("Replace your look?", `${e.message} Put the one from “${file.name}” in its place? The old one is gone after this.`,
          { ok: "Replace", cancelLabel: "Keep the old one" })) {
          await addLook(file, set, true);
        }
        return;
      }
      const text = `Nothing was added. ${e.message} Made with AI? Copy this and paste it into the assistant. Got it from someone? Ask them for a new zip.`;
      openAsk({ title: "This look cannot be added", text, cancel: null, error: true, extra: { label: "Copy message", run: copyRun(e.message, text) } });
      return;
    }
    tookLook(r, set);
  }
  // A look came in (a zip, or from the community): the gallery gets it, and it is chosen.
  function tookLook(r, set) {
    LOOKS = r.looks || [];
    looksSkipped = r.skipped || [];
    looksLoad = Promise.resolve();
    badLooks.delete(r.look.key);
    keepBad();
    probed.delete(r.look.key);
    keepProbed();  // a new version draws its first picture again only while the card is free
    for (const rd of [view.renderer, view.thumbR]) {
      if (rd) for (const k of [...rd.looks.keys()]) if (k.startsWith(`${r.look.key}|`)) rd.looks.delete(k);
    }
    set({ look: r.look.key });
  }
  // v1.2 (docs/PLAN-COMMUNITY-LOOKS.md): looks other people shared, from the community repository on GitHub. Only on
  // this click does the studio go out (through its own server: the page itself only talks to the studio); Add checks
  // the zip against the list's sha256, then the same import and check as "Add a look… (.zip)".
  async function browseCommunity(set, refresh = false) {
    let box = document.querySelector("dialog.lv-community");
    if (!box) {
      box = make("dialog", "ask-dialog lv-community");
      box.setAttribute("aria-label", "Community looks");
      document.body.appendChild(box);
    }
    box.innerHTML = "";
    const head = make("div", "lv-com-head");
    head.append(make("h2", "", "Community looks"));
    const close = make("button", "chip", "Close");
    close.type = "button";
    close.addEventListener("click", () => box.close());
    head.append(close);
    const intro = make("p", "lv-com-intro", "Looks that people made and shared. Asking GitHub for the list…");
    const grid = make("div", "lv-com-grid");
    box.append(head, intro, grid);
    if (!box.open) box.showModal();
    let r;
    try {
      r = await api(`/api/lyricvideo/community${refresh ? "?refresh=true" : ""}`);
    } catch (e) {
      intro.textContent = e.message;
      const again = make("button", "chip", "Try again");
      again.type = "button";
      again.addEventListener("click", () => browseCommunity(set, true));
      intro.after(again);
      return;
    }
    intro.textContent = r.looks.length
      ? `${r.looks.length} look${r.looks.length > 1 ? "s" : ""} from the community. Click Add to put one in your gallery.`
      : "No community looks yet. Be the first: choose a look of your own and click “Share with the community…”.";
    for (const c of r.looks) {
      const card = make("div", "lv-com-card");
      if (c.preview) {
        const img = make("img", "lv-com-img");
        img.alt = c.name;
        img.loading = "lazy";
        img.src = `/api/lyricvideo/community/${encodeURIComponent(c.key)}/preview`;
        card.append(img);
      } else {
        card.append(make("div", "lv-com-img lv-com-noimg", c.name));
      }
      card.append(make("strong", "", c.name),
        make("span", "lv-look-by", `${c.author} · ${c.license}${c.version ? ` · v${c.version}` : ""}`),
        make("p", "lv-com-note", c.note || ""));
      const btn = make("button", "chip", c.update ? "Update" : c.added_here ? "✓ Added" : "Add");
      btn.type = "button";
      btn.disabled = c.added_here && !c.update;
      btn.addEventListener("click", () => addCommunity(c, set, btn));
      card.append(btn);
      grid.append(card);
    }
  }
  async function addCommunity(c, set, btn, replace = false) {
    btn.disabled = true;
    btn.textContent = "Adding…";
    let r;
    try {
      r = await api(`/api/lyricvideo/community/${encodeURIComponent(c.key)}${replace || c.update ? "?replace=true" : ""}`,
        { method: "POST", json: {} });
    } catch (e) {
      btn.disabled = false;
      btn.textContent = c.update ? "Update" : "Add";
      if (e.status === 409 && !replace) {
        if (await askConfirm("Replace your look?", `${e.message} Put the community look “${c.name}” in its place? Your own one is gone after this.`,
          { ok: "Replace", cancelLabel: "Keep mine" })) {
          await addCommunity(c, set, btn, true);
        }
        return;
      }
      openAsk({ title: "This look cannot be added", text: `Nothing was added. ${e.message}`, cancel: null, error: true });
      return;
    }
    btn.textContent = "✓ Added";
    tookLook(r, set);
  }
  // v1.2: your own look to the community: the studio saves the zip and opens the repository's form in the browser,
  // with the name, your name and the licence filled in. No GitHub key in the studio: you send it in yourself.
  // 1.2.1 (review U14, U16, U17): one main button does both steps in their order, the window says where the zip goes
  // and that what you send is public, and a second click while the name is checked does nothing.
  let sharing = false;
  async function shareCommunity(look) {
    if (sharing) return;
    sharing = true;
    let r;
    try { r = await api(`/api/lyricvideo/share/${encodeURIComponent(look.key)}`); } catch (e) { showError(e.message); return; } finally { sharing = false; }
    const ok = await openAsk({
      title: `Share “${look.name}” with the community`,
      text: (r.taken ? `⚠ ${r.taken}\n\n` : "")  // a name that is taken: said here, not only after the form
        + `1. Click “Save the zip and open GitHub”: ${look.key}.zip goes to your Downloads folder, and the form opens `
        + "in your browser, with the name, your name and the licence filled in.\n"
        + "2. Drag the zip from Downloads into “The look (.zip)”, tick the rules and click Create.\n\n"
        + "You need a free GitHub account. What you send is public there: the look, your GitHub name and the maker's "
        + "name. A check runs at once (the same as “Add a look… (.zip)”), then a person looks at it. Once accepted, "
        + "everyone can add it from Browse community looks… and from musiclab.biniruprojects.com/looks.\n\n"
        + "Only share a look you made yourself (alone or with AI), without brand names, logos or real people. Everyone "
        + `may then use it under its licence (${look.license}).`,
      ok: "Save the zip and open GitHub", cancel: "Cancel",
      extra: { label: "Only save the zip", run: () => download(r.zip) } });
    if (!ok) return;
    download(r.zip);
    window.open(r.url, "_blank", "noopener");
  }
  // A prompt for an AI assistant (Claude, ChatGPT, Gemini, a local model) with everything it needs to make a look: the
  // format, the settings and the rules (web/look-prompt.md: the format app/looks.py checks; a test keeps them together).
  // Feedback, 22 Dec: "zoals bij gumroad voor die landingpages, die voorzien ook een prompt met alles in".
  async function lookPrompt() {
    let text;
    try {
      const res = await fetch("/web/look-prompt.md", { cache: "no-store" });
      if (!res.ok) throw new Error(`Error ${res.status}`);
      text = await res.text();
    } catch (e) {
      showError(`The prompt could not be loaded: ${e.message}`);
      return;
    }
    await openAsk({
      title: "Make a look with AI",
      // 23 Dec: ChatGPT and Claude in the browser can make a zip with the files in it, so the prompt asks for the zip
      // itself now (web/look-prompt.md, ANSWER): no saving files one by one in Notepad.
      text: "Copy this prompt into Claude, ChatGPT or another assistant and say what you would like (or “free choice”). "
        + "It makes the look as a zip file: download it and press “Add a look… (.zip)”. "
        + "An assistant that cannot make files gives the files as text instead, and says how to zip them. "
        + "If something is wrong, the studio says what: paste that back into the assistant.",
      copy: text, ok: "Close", cancel: null,
      extra: { label: "Copy the prompt", primary: true, run: async (_, say) => {
        try {
          await navigator.clipboard.writeText(text);
          say("Copied. Paste it into your assistant; add the zip it helps you make with “Add a look… (.zip)”.");
        } catch (_) {
          say("Copying did not work: click in the text below, press Ctrl+A and then Ctrl+C.");
        }
      } },
    });
  }
  async function removeLook(p, look) {
    if (!(await askConfirm(`Remove the look “${look.name}”?`,
      "It is removed from this studio. The videos you made with it stay; lyric videos that used it go back to Plain.",
      { ok: "Remove", danger: true }))) return;
    try {
      const r = await api(`/api/lyricvideo/looks/${look.key}`, { method: "DELETE" });
      LOOKS = r.looks || [];
      looksSkipped = r.skipped || [];
    } catch (e) {
      showError(e.message);
      return;
    }
    saveProject(p.m.id, { look: "plain" });
    paintSide(p);
    paintRender(p);
    if (preview) { preview.layoutKey = ""; preview.key = ""; }
  }

  // A look that does not compile, or that made the card take back its drawing surface, is switched off for this visit;
  // the song's project goes back to Plain. Said in our own window (21 Dec plan: "context lost" → preset off + melding).
  let plainSaid = false;
  function markBad(look, why, heavy = false) {
    if (!look || badLooks.has(look.key)) return;
    if (look.key === "plain") { if (!plainSaid) { plainSaid = true; showError(why); } return; }  // nothing to fall back to
    lastBadAt = Date.now();
    badLooks.set(look.key, why);
    keepBad();
    const p = view && view.id ? projects.get(view.id) : null;
    if (p && p.project.look === look.key) saveProject(p.m.id, { look: "plain" });
    if (p) { paintSide(p); paintRender(p); }
    if (preview) { preview.layoutKey = ""; preview.key = ""; }
    const text = `The studio switched it off and uses Plain for now. Pick another look (its card has “Try again”). What happened: ${why}`;
    openAsk({ title: heavy ? `“${look.name}” is too heavy for this graphics card` : `“${look.name}” does not work here`,
      cancel: null, error: true, text, extra: { label: "Copy message", run: copyRun(why, text) } });
  }
  // "Copy message" in a window: for the assistant that made the look (look-prompt.md: "paste that back")
  const copyRun = (what, shown) => async (_, say) => {
    try { await navigator.clipboard.writeText(what); say(`${shown} (Copied: paste it into the assistant.)`); } catch (_) { say(`${shown} (Copying did not work: select the text and press Ctrl+C.)`); }
  };
  // a switched-off look's card: try it again, or (your own) remove it: also when it never worked (review 22 Dec)
  async function offLook(p, l, set) {
    const again = await openAsk({ title: `“${l.name}” is switched off`, ok: "Try again", cancel: "Cancel",
      text: `${badLooks.get(l.key)} Try it again? If it is too heavy, the screen can flicker once.`,
      extra: l.own ? { label: "Remove the look", run: () => { $("#ask-cancel").click(); removeLook(p, l); } } : null });
    if (!again) return;
    badLooks.delete(l.key);
    keepBad();
    probed.delete(l.key);
    keepProbed();
    set({ look: l.key });
  }
  function stopPreview() {
    if (preview) cancelAnimationFrame(preview.raf);
    preview = null;
  }

  // ------------------------------------------------------------------ the videos of this song
  const fmtMB = (b) => (b >= 1e9 ? `${(b / 1e9).toFixed(2)} GB` : `${Math.max(0.1, b / 1e6).toFixed(1)} MB`);
  function paintVideos(p) {
    const box = view.videos;
    box.textContent = "";
    box.appendChild(make("h3", "", "Videos of this song"));
    if (!p.videos || !p.videos.length) {
      box.appendChild(make("p", "hint", "None yet: Make the video makes one. Download puts the MP4 in your Downloads folder."));
      return;
    }
    const ul = make("ul", "lv-vlist");
    const r = renders.get(p.m.id);
    for (const v of p.videos) {
      const li = make("li");
      const known = LOOKS.find((l) => l.key === v.look);
      const what = `${known ? known.name : v.look} · ${v.format} · ${v.resolution === "4k" ? "4K" : v.resolution}`;
      if (r && r.state === "done" && r.video && r.video.file === v.file) li.classList.add("new");  // the one just made
      li.appendChild(make("span", "lv-vname", what));
      li.appendChild(make("span", "lv-vmeta", `${fmtMB(v.bytes)} · ${v.made.replace("T", " ").slice(0, 16)}`));
      const btns = make("span", "lv-vbtns");
      const url = `/api/library/${p.m.id}/video/${v.file}`;
      const play = make("button", "chip", "▶ Watch");
      play.type = "button";
      play.addEventListener("click", () => watch(url, what, p.m.id));
      const dl = make("button", "chip", "Download MP4");
      dl.type = "button";
      dl.addEventListener("click", () => download(`${url}?dl=1`));
      const del = make("button", "chip danger", "Delete…");
      del.type = "button";
      del.addEventListener("click", async () => {
        if (!(await askConfirm("Delete this video?", `${what} (${fmtMB(v.bytes)}) is deleted for good. The song and its timing stay.`,
          { ok: "Delete", danger: true }))) return;
        try {
          const r = await api(url, { method: "DELETE" });
          p.videos = r.videos;
          paintVideos(p);
          loadLibrary();
        } catch (e) { showError(e.message); }
      });
      btns.append(play, dl, del);
      li.appendChild(btns);
      ul.appendChild(li);
    }
    box.appendChild(ul);
  }
  function watch(url, what, id) {
    window.lyricEditorPause && window.lyricEditorPause();
    const old = $("#lv-watch");
    if (old) old.remove();
    const dlg = make("dialog", "lv-watch");
    dlg.id = "lv-watch";
    const head = make("div", "sheet-head");
    const m = id ? song(id) : null;  // review 22 Dec: the title lacked the song, and there was no Download in it
    head.appendChild(make("h2", "", [m && m.title, what].filter(Boolean).join(" · ")));
    const dl = make("button", "chip", "Download MP4");
    dl.type = "button";
    dl.addEventListener("click", () => download(`${url}?dl=1`));
    head.appendChild(dl);
    const close = make("button", "chip", "Close");
    close.type = "button";
    head.appendChild(close);
    const video = make("video");
    video.controls = true;
    video.src = url;
    dlg.append(head, video);
    document.body.appendChild(dlg);
    const done = () => { video.pause(); video.removeAttribute("src"); video.load(); dlg.close(); dlg.remove(); };
    close.addEventListener("click", done);
    dlg.addEventListener("cancel", (e) => { e.preventDefault(); done(); });
    dlg.showModal();
    video.play().catch(() => {});
  }

  // ================================================================== render (L3): draw, code, send in parts
  const PART = 8 << 20;
  const yieldNow = () => new Promise((r) => { const ch = new MessageChannel(); ch.port1.onmessage = () => r(); ch.port2.postMessage(0); });
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function paintRender(p) {
    const box = view.render;
    box.textContent = "";
    const id = p.m.id;
    const r = renders.get(id);
    const busy = r && ["waiting", "rendering", "finishing"].includes(r.state);
    const pr = p.project;
    // review 22 Dec: the main button looked like every other chip, "render" is editor jargon, and nothing said to keep
    // the page open (the video is made IN this page)
    const btn = make("button", "chip ask-ok primary lv-go", busy ? "Making the video…" : "Make the video");
    btn.type = "button";
    btn.disabled = !!busy || !p.info.timed;
    btn.addEventListener("click", () => startRender(p));
    box.appendChild(btn);
    // one line while idle: this block stays in view at the bottom of the column, also on a laptop screen
    if (!p.info.timed) box.appendChild(make("p", "hint", "First time the lyrics (on the left)."));
    else if (!busy) {
      const h = make("p", "hint", `MP4 · ${pr.format} · ${pr.resolution === "4k" ? "4K" : "1080p"} · with the song's sound.`);
      h.title = "Made on your graphics card, in this page. A song that is being made waits for the video, and the other way round.";
      box.appendChild(h);
    } else {
      box.appendChild(make("p", "hint", "Keep this page open until it is done (you may use the Library tab)."));
    }
    if (!r) return;
    const st = make("div", `lv-progress ${r.state}`);
    if (busy) {
      const bar = make("div", "lv-bar");
      const fill = make("div", "lv-fill");
      fill.style.width = `${Math.round(r.pct * 100)}%`;
      bar.appendChild(fill);
      st.appendChild(bar);
    }
    st.appendChild(make("p", "lv-msg", r.msg || ""));
    if (busy && r.state !== "finishing") {  // the sound goes under it: past the point where Stop still stops
      const stop = make("button", "chip danger", "Stop");
      stop.type = "button";
      stop.addEventListener("click", () => r.stop());
      st.appendChild(stop);
    }
    if (r.state === "done" && r.video) {  // the next step, right where the user looks (review 22 Dec)
      const url = `/api/library/${id}/video/${r.video.file}`;
      const row = make("div", "lv-donebtns");
      const w = make("button", "chip ask-ok", "▶ Watch");
      w.type = "button";
      w.addEventListener("click", () => watch(url, r.what || "", id));
      const d = make("button", "chip", "Download MP4");
      d.type = "button";
      d.addEventListener("click", () => download(`${url}?dl=1`));
      row.append(w, d);
      st.appendChild(row);
    }
    box.appendChild(st);
  }
  function paintLost(lines) {
    const n = lines.filter((ln) => ln.lost).length;
    view.lostNote.hidden = !n;
    view.lostNote.textContent = !n ? "" : `${n} of ${lines.length} lines are not in the video: the music model did not `
      + "hear them in the song. Want one in? Choose it under Lines, then tap it along (T) or drag its words.";
  }
  function renderChanged(id) {
    paintTabs();
    const p = projects.get(id);
    if (p && view && view.id === id) paintRender(p);
  }

  async function snapshot(p) {
    // the times as saved (the editor saves by itself; what it still holds counts too)
    const now = window.lyricEditorNow && window.lyricEditorNow();
    if (now && now.id === p.m.id) {
      return { words: now.words, lines: now.lines.map((ln) => ({ ...ln })), T: now.T.map((x) => [x[0], x[1]]),
        early: now.early, dur: now.dur };
    }
    const d = await api(`/api/library/${p.m.id}/words`);
    const words = [], lines = [], T = [];
    (d.words.lines || []).forEach((ln, li) => {
      const first = words.length;
      ln.words.forEach((w) => { words.push({ w: w.w, line: li }); T.push([w.start, w.end]); });
      lines.push({ text: ln.text, section: ln.section || "", first, last: words.length - 1,
        lost: ln.found != null && ln.found < d.found_min && !ln.placed });  // the same rule as the editor
    });
    return { words, lines, T, early: d.words.show_early != null ? d.words.show_early : d.show_early_default,
      dur: Number(d.duration) || d.words.duration || 0 };
  }

  // 8 Mb/s (4K: 26), or 12 (4K: 40) for a look that says "bitrate": "high". Measured 22 Dec (VMAF against 60 Mb/s, 30 s
  // of a song per look): 8 or 12 makes no visible difference for Plain, Kinetic Type, Neon Grid and Tunnel Flight (≤ 0.5
  // points, Plain uses only ±7 Mb/s anyway); Liquid Dream loses 1.7 and Particle Words 3, most when a line bursts (the
  // worst frame 45 against 57). After a YouTube-like re-encode (4 Mb/s) 8 or 12 differs by at most 1 point.
  const bitrateOf = (W, H, look) => {
    const big = W * H > 1920 * 1088, high = look && look.bitrate === "high";
    return big ? (high ? 40_000_000 : 26_000_000) : (high ? 12_000_000 : 8_000_000);
  };
  // Review 22 Dec: only High profile on the hardware was tried, and "supported" can still fail on the first frame (a
  // busy card, no encoder session left). Now High, Main, Baseline × hardware, any, software, each tried on one frame.
  async function encoderFor(W, H, look) {
    const big = W * H > 1920 * 1088;
    const level = big ? "33" : "28";
    const probe = (cfg) => new Promise((res) => {
      let bad = false;
      try {
        const e = new VideoEncoder({ output: () => {}, error: () => { bad = true; } });
        e.configure(cfg);
        const c = new OffscreenCanvas(W, H);
        c.getContext("2d").fillRect(0, 0, W, H);
        const vf = new VideoFrame(c, { timestamp: 0 });
        e.encode(vf, { keyFrame: true });
        vf.close();
        e.flush().then(() => { try { e.close(); } catch (_) { /* closed */ } res(!bad); },
          () => { try { e.close(); } catch (_) { /* closed */ } res(false); });
      } catch (_) { res(false); }
    });
    for (const codec of [`avc1.6400${level}`, `avc1.4d00${level}`, `avc1.42e0${level}`]) {
      for (const hw of ["prefer-hardware", "no-preference", "prefer-software"]) {
        const cfg = { codec, width: W, height: H, bitrate: bitrateOf(W, H, look), framerate: FPS, avc: { format: "annexb" },
          latencyMode: "quality", hardwareAcceleration: hw };
        try { if (!(await VideoEncoder.isConfigSupported(cfg)).supported) continue; } catch (_) { continue; }
        if (await probe(cfg)) return cfg;
      }
    }
    return null;
  }

  async function startRender(p) {
    const id = p.m.id;
    for (const [rid, other] of renders) {
      if (rid !== id && ["waiting", "rendering", "finishing"].includes(other.state)) {
        const om = song(rid);
        showError(`The lyric video of “${om ? om.title : "another song"}” is being rendered. One render at a time: this one can start when that one is done.`);
        return;
      }
    }
    if (typeof VideoEncoder === "undefined") { showError("This browser cannot code video (WebCodecs). Open the studio in Edge or Chrome."); return; }
    const pr = { ...p.project };
    const r = { state: "waiting", pct: 0, msg: "Asking for the graphics card…", stopped: false, render: "" };
    r.stop = () => { r.stopped = true; r.msg = "Stopping…"; renderChanged(id); };
    renders.set(id, r);
    renderChanged(id);
    try {
      await runRender(p, pr, r);
    } catch (e) {
      r.state = "error";
      r.msg = `The video could not be finished. Nothing was kept. What happened: ${e.message || e}`;
      if (r.render) api(`/api/video/${r.render}/cancel`, { json: {} }).catch(() => {});
      if (e instanceof LookError) markBad(e.look, e.message, true);  // L5: the look is switched off, Plain takes over
      loadLibrary();  // the song may be gone (deleted during the render): its tab goes then (review 22 Dec)
    }
    renderChanged(id);
  }

  async function runRender(p, pr, r) {
    const id = p.m.id;
    // the size it will have, so the studio can say beforehand when the disk is too full (review 22 Dec)
    const [W0, H0] = SIZES[pr.format][pr.resolution];
    const mb = Math.ceil((bitrateOf(W0, H0, lookOf(pr.look)) / 8) * (Number(p.info.duration) || 300) / 1e6);
    // 1. the card: wait while a song is being made (or another video renders)
    for (;;) {
      if (r.stopped) { r.state = "stopped"; r.msg = "Stopped before it started."; return; }
      const a = await api("/api/video/ask", { json: { entry_id: id, mb } });
      if (a.granted) { r.render = a.render; break; }
      r.msg = a.wait === "job" ? `Waiting for “${a.title}”, which is being made (the graphics card does one thing at a time)…`
        : `Waiting for the lyric video of “${a.title}”…`;
      renderChanged(id);
      await sleep(2000);
    }
    // 2. what to draw, at the full size
    r.state = "rendering";
    r.msg = "Preparing…";
    renderChanged(id);
    const [W, H] = SIZES[pr.format][pr.resolution];
    await Promise.all([loadAllFonts(), loadLooks()]);
    const look = lookOf(pr.look);  // fixed for this render (a look switched off renders as Plain)
    r.look = look;
    const cfg = await encoderFor(W, H, look);  // the look says how many bits it needs
    if (!cfg) {
      throw new Error(pr.resolution === "4k" ? "This PC cannot make 4K video. Choose 1080p."
        : "This browser has no H.264 video encoder that works here. Update Edge or Chrome, or try it in the other one.");
    }
    const src = await snapshot(p);
    const audio = p.audio || (p.audioP ? await p.audioP : null) || await analyse(id).catch(() => null);
    // the scene first: when it throws, no 4K drawing surface is left behind (review 22 Dec: one per failed render)
    const scene = makeScene({ ...src, audio, title: p.info.title, style: p.info.style }, pr, W, H, look);
    const canvas = document.createElement("canvas");
    canvas.width = W; canvas.height = H;
    const renderer = new Renderer(canvas);
    let lost = false;
    canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); lost = true; });
    const dur = src.dur || p.info.duration || 0;
    const frames = Math.max(1, Math.ceil(dur * FPS));
    // 3. code: the parts go to the server while the next frames are drawn
    let pending = [], pendingBytes = 0, part = 0, sent = 0, encErr = null, lastSend = performance.now();
    let chain = Promise.resolve();
    const flushPart = (force) => {
      if (!pendingBytes || (!force && pendingBytes < PART)) return;
      const buf = new Uint8Array(pendingBytes);
      let o = 0;
      for (const c of pending) { buf.set(c, o); o += c.length; }
      pending = []; pendingBytes = 0;
      const n = part++;
      lastSend = performance.now();
      chain = chain.then(() => api(`/api/video/${r.render}/part?n=${n}`, { method: "POST", body: buf })).then(() => { sent++; });
      chain.catch(() => {});  // handled where it is awaited; not an "uncaught" error in between (review 22 Dec)
    };
    const enc = new VideoEncoder({
      output: (chunk) => { const b = new Uint8Array(chunk.byteLength); chunk.copyTo(b); pending.push(b); pendingBytes += b.length; },
      error: (e) => { encErr = e; },
    });
    enc.configure(cfg);
    const t0 = performance.now();
    try {
      for (let f = 0; f < frames; f++) {
        if (r.stopped) break;
        if (encErr) throw encErr;
        if (lost) {
          throw new LookError(look, `The look “${look.name}” made the graphics card take back its drawing surface `
            + "(WebGL context lost; a shader that is too heavy can do that).");
        }
        renderer.draw(frameOf(scene, f / FPS));
        const vf = new VideoFrame(canvas, { timestamp: Math.round((f * 1e6) / FPS), duration: Math.round(1e6 / FPS) });
        enc.encode(vf, { keyFrame: f % (FPS * 2) === 0 });
        vf.close();
        // the "dequeue" event, not a timer: timers run once a second when the window is minimised
        while (enc.encodeQueueSize > 4) await new Promise((res) => enc.addEventListener("dequeue", res, { once: true }));
        flushPart(false);
        if (part - sent > 3) await chain;  // never more than a few parts waiting in this page
        if (performance.now() - lastSend > 5000) {
          lastSend = performance.now();
          chain = chain.then(() => api(`/api/video/${r.render}/beat`, { json: {} }));
          chain.catch(() => {});
        }
        if (f % 15 === 0) {
          const el = (performance.now() - t0) / 1000;
          r.pct = f / frames;
          const left = f > 0 ? (el / f) * (frames - f) : 0;
          r.msg = f > 0 ? `${Math.round(r.pct * 100)} % · about ${fmtTime(left)} left` : "Making the video…";
          renderChanged(id);
          await yieldNow();
        }
      }
      if (r.stopped) {
        enc.close();
        await chain.catch(() => {});
        await api(`/api/video/${r.render}/cancel`, { json: {} }).catch(() => {});
        r.state = "stopped";
        r.msg = "Stopped. Nothing was kept.";
        return;
      }
      await enc.flush();
      if (encErr) throw encErr;
      enc.close();
      flushPart(true);
      await chain;
      if (r.stopped) {  // Stop during the last parts: still nothing kept (review 22 Dec: it was ignored here)
        await api(`/api/video/${r.render}/cancel`, { json: {} }).catch(() => {});
        r.state = "stopped";
        r.msg = "Stopped. Nothing was kept.";
        return;
      }
    } catch (e) {
      try { enc.close(); } catch (_) { /* closed already */ }
      await chain.catch(() => {});
      throw e;
    } finally {
      const ext = renderer.gl.getExtension("WEBGL_lose_context");
      if (ext) ext.loseContext();  // the export's own drawing surface goes back to the card at once
    }
    // 4. the sound under it (the card is free from here)
    r.state = "finishing";
    r.pct = 1;
    r.msg = "Putting the sound under it…";
    renderChanged(id);
    const secs = (performance.now() - t0) / 1000;
    const res = await api(`/api/video/${r.render}/finish`, { json: { look: look.key, format: pr.format,
      resolution: pr.resolution, fps: FPS, frames } });
    r.render = "";
    r.state = "done";
    r.video = res.video;
    r.what = `${look.name} · ${pr.format} · ${pr.resolution === "4k" ? "4K" : "1080p"}`;
    r.msg = `Your video is ready (${fmtMB(res.video.bytes)}, made in ${fmtTime(secs)}).${res.note ? ` ${res.note}` : ""}`;
    const pp = projects.get(id);
    if (pp) { pp.videos = res.videos; if (view && view.id === id) paintVideos(pp); }
    loadLibrary();
  }

  // tests: the pure parts (layout, distance fields) without a page around them; L7: the renderer and the travel, to draw
  // a moment of a song with sections it does not have (a drop)
  window.__lyricVideo = { buildPages, balance, fit, sdfOf, edt1, FORMATS, FONTS, SIZES, designSize, loadAllFonts, makeScene,
    frameOf, pageTimes, renders, tabs, loadLooks, looks: () => LOOKS, skipped: () => looksSkipped, badLooks, paletteFor,
    analyse, Renderer, travelOf };
})();
