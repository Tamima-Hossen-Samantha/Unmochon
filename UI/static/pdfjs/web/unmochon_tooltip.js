// Unmochon clause tooltip: highlight box on the cited clause + panel with the clause text,
// a plain-language explanation (Bangla / English) and read-aloud buttons.
// Loaded as an external file (PDF.js CSP forbids inline script). Audio plays only on click:
// browsers block sound without a user gesture, and hover is not a gesture.
(function () {
  "use strict";
  const m = location.hash.match(/[#&]clause=([^&]+)/);
  if (!m) return;
  const clauseId = decodeURIComponent(m[1]);
  const enc = encodeURIComponent(clauseId);
  // The answer line from the results page: the panel shows, explains and reads just that line
  // (the server accepts it only if it is part of this clause).
  const qMatch = location.hash.match(/[#&]quote=([^&]+)/);
  const qp = (sep) => (qMatch ? sep + "q=" + qMatch[1] : "");
  const T = {
    bn: { title: "ধারা ও সহজ ব্যাখ্যা", clause: "মূল ধারা", expl: "সহজ ব্যাখ্যা", readClause: "▶ ধারা শুনুন",
          readExpl: "▶ ব্যাখ্যা শুনুন", stop: "■ থামান", toggle: "English", close: "বন্ধ করুন",
          open: "ব্যাখ্যা ও শুনুন", loading: "লোড হচ্ছে… (প্রথমবার কিছু সময় লাগতে পারে)",
          none: "সহজ ব্যাখ্যা তৈরি করা যায়নি। Ollama চালু আছে কি না দেখুন।", missing: "এই ধারাটি সূচিতে নেই।",
          browserVoice: "সার্ভারের ভয়েস নেই, ব্রাউজারের ভয়েস ব্যবহার করা হচ্ছে।", mt: "" },
    en: { title: "Clause and plain explanation", clause: "Original clause", expl: "Plain explanation",
          readClause: "▶ Read clause (Bangla)", readExpl: "▶ Read explanation", stop: "■ Stop",
          toggle: "বাংলা", close: "Close", open: "Explain & listen", loading: "Loading… (first time can be slow)",
          none: "No plain explanation could be generated. Check that Ollama is running.", missing: "This clause is not in the index.",
          browserVoice: "Server voice unavailable; using the browser voice.",
          mt: "Machine translation from Bangla; check the original clause." },
  };
  // Start in the language the user chose on the search page (same origin, same storage).
  let lang = "bn", data = null, audio = null, busy = false;
  try { if (localStorage.getItem("unmochon-language") === "en") lang = "en"; } catch (_) {}
  const expl = {};

  // ---------- DOM
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  const launcher = el("button", "unm-launcher", T.bn.open);
  launcher.type = "button";
  const panel = el("div", "unm-panel");
  panel.hidden = true;
  panel.setAttribute("role", "dialog");
  const head = el("div", "unm-head");
  const title = el("strong", "unm-title");
  const closeBtn = el("button", "unm-x", "×");
  closeBtn.type = "button";
  head.append(title, closeBtn);
  const clauseLabel = el("div", "unm-label");
  const clauseText = el("p", "unm-clause");
  const explLabel = el("div", "unm-label");
  const explText = el("p", "unm-expl");
  const mtNote = el("small", "unm-mt");
  const controls = el("div", "unm-controls");
  const bClause = el("button", "unm-btn");
  const bExpl = el("button", "unm-btn unm-primary");
  const bStop = el("button", "unm-btn");
  const bLang = el("button", "unm-btn unm-lang");
  [bClause, bExpl, bStop, bLang].forEach((b) => { b.type = "button"; });
  controls.append(bClause, bExpl, bStop, bLang);
  const status = el("div", "unm-status");
  status.setAttribute("aria-live", "polite");
  panel.append(head, clauseLabel, clauseText, explLabel, explText, mtNote, controls, status);
  document.body.append(launcher, panel);

  function paint() {
    const t = T[lang];
    title.textContent = t.title;
    closeBtn.setAttribute("aria-label", t.close);
    panel.setAttribute("aria-label", t.title);
    clauseLabel.textContent = t.clause;
    explLabel.textContent = t.expl;
    bClause.textContent = t.readClause;
    bExpl.textContent = t.readExpl;
    bStop.textContent = t.stop;
    bLang.textContent = t.toggle;
    launcher.textContent = t.open;
    mtNote.textContent = t.mt;
    mtNote.hidden = lang !== "en";
  }
  paint();

  // ---------- data
  async function getJSON(url) {
    const r = await fetch(url, { credentials: "same-origin" });
    if (!r.ok) throw Object.assign(new Error("HTTP " + r.status), { status: r.status });
    return r.json();
  }
  async function loadClause() {
    try {
      data = await getJSON("/ui/clause/" + enc + qp("?"));
      clauseText.textContent = data.text;
    } catch (e) {
      // Not in the local index (e.g. a PDF found by web research): no panel rather than an empty one.
      if (e.status === 404) { launcher.hidden = true; panel.hidden = true; launcher.dataset.missing = "1"; return; }
      clauseText.textContent = "Error: " + e.message;
    }
  }
  async function loadExplanation() {
    if (expl[lang] !== undefined) { show(); return; }
    explText.textContent = T[lang].loading;
    try {
      const r = await getJSON("/ui/clause/" + enc + "/explain?lang=" + lang + qp("&"));
      expl[lang] = r.explanation || null;
    } catch (e) {
      expl[lang] = null;
    }
    show();
  }
  function show() { explText.textContent = expl[lang] || T[lang].none; }

  // ---------- audio
  function stop() {
    if (audio) { audio.pause(); audio = null; }
    if (window.speechSynthesis) window.speechSynthesis.cancel();
    busy = false;
  }
  function browserSpeak(text, l) {
    if (!window.speechSynthesis || !text) return;
    const u = new SpeechSynthesisUtterance(text);
    u.lang = l === "bn" ? "bn-BD" : "en-US";
    window.speechSynthesis.speak(u);
    status.textContent = T[lang].browserVoice;
  }
  async function play(part) {
    stop();
    busy = true;
    const l = part === "clause" ? "bn" : lang;
    status.textContent = T[lang].loading;
    try {
      const r = await fetch("/ui/clause/" + enc + "/audio?part=" + part + "&lang=" + l + qp("&"), { credentials: "same-origin" });
      if (r.status === 503) {
        const text = part === "clause" ? (data && data.text) : expl[lang];
        browserSpeak(text, l);
        return;
      }
      if (!r.ok) throw new Error("HTTP " + r.status);
      const url = URL.createObjectURL(await r.blob());
      if (!busy) { URL.revokeObjectURL(url); return; }
      audio = new Audio(url);
      audio.addEventListener("ended", () => { URL.revokeObjectURL(url); status.textContent = ""; });
      await audio.play();
      status.textContent = "";
    } catch (e) {
      status.textContent = "Audio error: " + e.message;
    }
  }

  // ---------- open / close
  // Open next to the click so the highlighted line stays visible.
  // Without a click position (launcher button) it sits in the bottom-right corner.
  function place(e) {
    const s = panel.style;
    if (!e || e.clientX == null || e.target === launcher) { s.left = s.top = ""; s.right = s.bottom = ""; return; }
    const w = panel.offsetWidth, h = panel.offsetHeight, gap = 14, pad = 10;
    // below the clicked line if it fits, else above it; centred on the click, inside the window
    const top = e.clientY + gap + h <= innerHeight - pad ? e.clientY + gap : Math.max(pad, e.clientY - gap - h);
    s.left = Math.min(Math.max(pad, e.clientX - w / 2), innerWidth - w - pad) + "px";
    s.top = top + "px";
    s.right = s.bottom = "auto";
  }
  function open(e) {
    panel.hidden = false;
    launcher.hidden = true;
    place(e);
    if (!data) loadClause();
    loadExplanation();
  }
  function close() { panel.hidden = true; launcher.hidden = launcher.dataset.missing === "1"; stop(); }
  launcher.addEventListener("click", open);
  closeBtn.addEventListener("click", close);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !panel.hidden) close(); });
  bClause.addEventListener("click", () => play("clause"));
  bExpl.addEventListener("click", async () => { if (expl[lang] === undefined) await loadExplanation(); play("explanation"); });
  bStop.addEventListener("click", () => { stop(); status.textContent = ""; });
  bLang.addEventListener("click", () => { stop(); lang = lang === "bn" ? "en" : "bn"; paint(); loadExplanation(); });

  // ---------- highlight boxes on the page: the answer line's rectangles (from the server, which
  // reads scanned pages with OCR), or the clause box when it is small enough to be meaningful.
  let rects = null;      // located answer-line rectangles, PDF points, top-left origin
  let forceBox = false;  // answer line not found anywhere: fall back to the clause box
  function boxesToDraw(h) {
    if (rects && rects.length) return rects;
    if (!data || !data.bbox) return [];
    const tall = (data.bbox[3] - data.bbox[1]) > 0.25 * h;   // half a page of yellow helps nobody
    if (quote && (!forceBox || tall)) return [];
    return [data.bbox];
  }
  function drawOverlay(app) {
    if (!data || !data.page) return;
    const pv = app.pdfViewer.getPageView(data.page - 1);
    if (!pv || !pv.pdfPage || !pv.viewport) return;
    const [, , w, h] = pv.pdfPage.view;
    // PyMuPDF boxes have a top-left origin; PDF space is bottom-left. Apply the viewport's
    // transform matrix directly (stable across PDF.js versions; v6 removed the helpers).
    const [a, b, c, d, e, f] = pv.viewport.transform;
    const pt = (x, y) => [a * x + c * y + e, b * x + d * y + f];
    pv.div.querySelectorAll(".unm-overlay").forEach(n => n.remove());
    boxesToDraw(h).forEach(([x1, y1, x2, y2]) => {
      if (x2 > w + 5 || y2 > h + 5) return; // not PDF points (e.g. OCR pixel space)
      const p1 = pt(x1 - 2, h - y2 - 2), p2 = pt(x2 + 2, h - y1 + 2);
      const box = el("div", "unm-overlay");
      box.tabIndex = 0;
      box.setAttribute("role", "button");
      box.setAttribute("aria-label", T[lang].open);
      box.addEventListener("click", open);
      box.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); open(); } });
      Object.assign(box.style, {left: Math.min(p1[0], p2[0]) + "px", top: Math.min(p1[1], p2[1]) + "px",
        width: Math.abs(p2[0] - p1[0]) + "px", height: Math.abs(p2[1] - p1[1]) + "px"});
      pv.div.append(box);
    });
    const first = pv.div.querySelector(".unm-overlay");
    if (first && !first.dataset.seen) { first.dataset.seen = "1"; first.scrollIntoView({block: "center"}); }
  }
  async function locate() {
    // ask the server where the answer line is (text layer, else OCR); null if it cannot tell
    try {
      const f = new URLSearchParams(location.search).get("file") || "";
      const r = await getJSON("/ui/clause/" + enc + "/locate" + qp("?") + "&f=" + encodeURIComponent(f));
      return r.rects && r.rects.length ? r.rects : null;
    } catch (_) { return null; }
  }

  // The answer sentence from the results page (#quote=...): highlighted with PDF.js' own phrase
  // search, so only that sentence is marked. Needs a text layer (not scanned images).
  const qm = location.hash.match(/[#&]quote=([^&]+)/);
  const quote = qm ? decodeURIComponent(qm[1]) : "";
  // PDF text often differs slightly from the indexed text (OCR, spelling), so try the whole line,
  // then its last and first sentences, then its first words; if nothing matches, draw the box.
  function candidates(q) {
    const s = q.split(/(?<=[।?!;])\s+/).map(v => v.trim()).filter(v => v.length >= 8);
    const words = q.replace(/^\s*\(?[০-৯0-9a-zক-ঙ]{1,3}[).।:]\s*/, "").split(/\s+/);
    return [...new Set([q, s[s.length - 1], s[0], words.slice(0, 6).join(" ")].filter(v => v && v.length >= 8))];
  }
  function findQuote(app) {
    if (!quote || quote.length < 8) return;
    const list = candidates(quote);
    let i = 0, done = false;
    const run = () => app.eventBus.dispatch("find", {source: window, type: "", query: list[i], phraseSearch: true,
      caseSensitive: false, entireWord: false, highlightAll: false, findPrevious: false, matchDiacritics: false});
    app.eventBus.on("updatefindcontrolstate", (ev) => {
      if (done || !ev || ev.state === 3) return;           // 3 = pending
      if (ev.state === 1 && i + 1 < list.length) { i++; run(); return; }  // 1 = not found: next try
      done = true;
      if (ev.state === 1) { forceBox = true; drawOverlay(app); }          // nothing matched: box
    });
    run();
  }
  // Clicking the highlighted answer (box or found text) opens the panel.
  document.addEventListener("click", (e) => {
    if (e.target.closest && e.target.closest(".textLayer .highlight.selected")) open(e);
  });
  function whenReady(attempt) {
    const app = window.PDFViewerApplication;
    if (app && app.eventBus && app.pdfDocument && app.pdfViewer) {
      loadClause().then(async () => {
        rects = quote ? await locate() : null;
        drawOverlay(app);
        if (quote && !rects) setTimeout(() => findQuote(app), 600);  // last resort: PDF.js text search
      });
      app.eventBus.on("pagerendered", (ev) => { if (data && ev.pageNumber === data.page) drawOverlay(app); });
      return;
    }
    if (attempt < 60) setTimeout(() => whenReady(attempt + 1), 500);
  }
  // Pages without a PDF (the clause page) ask for the panel to open straight away.
  if (document.body && document.body.dataset.unmOpen === "1") { open(); return; }
  window.addEventListener("load", () => whenReady(0));
})();
