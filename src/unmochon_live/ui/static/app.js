// Original Unmochon visual shell, connected to the existing v1 orchestration data.
// Browser sessions and CSRF protect requests; the API key never lives in this file.
(function () {
  "use strict";
  let language = "bn";
  let lastResult = null;
  let activeController = null;
  let researchPoll = null;
  let researchJob = null;
  const labels = {
    bn: {
      loading: "অনুসন্ধান চলছে...", rag: "নথিভিত্তিক অনুসন্ধান", live: "সরকারি ওয়েব অনুসন্ধান", clarify: "আরও তথ্য প্রয়োজন",
      EVIDENCE_FOUND: "উৎসের তথ্য পাওয়া গেছে", UNAVAILABLE: "সরকারি উৎস এখন পড়া যায়নি",
      NEEDS_VERIFICATION: "আরও যাচাই প্রয়োজন", CLARIFICATION_REQUIRED: "একটি service বেছে প্রশ্ন করুন",
      foundNote: "এগুলো উৎসের প্রাসঙ্গিক উদ্ধৃতি। আপনার ক্ষেত্রে প্রযোজ্য শর্ত মূল উৎসে মিলিয়ে দেখুন।",
      unavailableNote: "সরকারি ওয়েবসাইট থেকে যাচাইযোগ্য তথ্য পড়া যায়নি। আবার চেষ্টা করুন; এটিকে সফল উত্তর ধরা হচ্ছে না।",
      verifyNote: "প্রশ্নের সম্পূর্ণ উত্তর যাচাই করার মতো তথ্য পাওয়া যায়নি।",
      clause: "সংরক্ষিত নথি", web: "সরকারি ওয়েব পৃষ্ঠা", original: "সম্পূর্ণ মূল লেখা", source: "উৎসের লিংক খুলুন ↗",
      published: "প্রকাশকাল", checked: "সরকারি উৎস পড়ার সময়", page: "পৃষ্ঠা", unknown: "উল্লেখ নেই",
      notChecked: "এই নথির সর্বশেষ সংস্করণ live যাচাই করা হয়নি।",
      fetched: "পৃষ্ঠা পড়া হয়েছে; সর্বশেষ কার্যকর সংস্করণ নিশ্চিত করা হয়নি।",
      candidate: "সম্পর্কিত সংরক্ষিত উদ্ধৃতি — প্রশ্নের পর্যাপ্ততা / freshness নিশ্চিত নয়।",
      diagnostics: "অনুসন্ধানের বিবরণ", backend: "Backend", baseline: "BM25 baseline · original hybrid retriever নয়",
      elapsed: "সময়", error: "অনুসন্ধানে সমস্যা হয়েছে। Server চলছে কি না দেখুন এবং আবার চেষ্টা করুন।",
      retry: "আবার চেষ্টা করুন", signIn: "এই deployment-এ প্রবেশ করতে access key দিন।",
      wrongKey: "Access key সঠিক নয়।", invalid: "২ থেকে ২০০০ অক্ষরের একটি প্রশ্ন লিখুন।",
      expired: "Browser session শেষ হয়েছে। Page reload করে আবার চেষ্টা করুন।",
      rate: "Server এখন ব্যস্ত। কিছুক্ষণ পরে আবার চেষ্টা করুন।"
    },
    en: {
      loading: "Searching...", rag: "Indexed policy search", live: "Official web search", clarify: "More context needed",
      EVIDENCE_FOUND: "Source evidence found", UNAVAILABLE: "Official source unavailable",
      NEEDS_VERIFICATION: "Verification needed", CLARIFICATION_REQUIRED: "Choose one service",
      foundNote: "These are relevant source excerpts. Check the original source for conditions that apply to you.",
      unavailableNote: "Official pages could not be read. Please retry; this is not a successful service answer.",
      verifyNote: "There is not enough evidence to verify a complete answer.",
      clause: "Stored policy document", web: "Official web page", original: "Full original text", source: "Open source ↗",
      published: "Published", checked: "Official page read at", page: "Page", unknown: "Not recorded",
      notChecked: "The latest version of this stored document has not been verified live.",
      fetched: "Page fetched; latest effective version not established.",
      candidate: "Related stored candidate — sufficiency / freshness not established.",
      diagnostics: "Search details", backend: "Backend", baseline: "BM25 baseline · not the original hybrid retriever",
      elapsed: "Time", error: "Search failed. Check that the server is running and retry.",
      retry: "Retry", signIn: "Sign in to this deployment with its access key.",
      wrongKey: "Incorrect access key.", invalid: "Enter a question between 2 and 2000 characters.",
      expired: "Browser session expired. Reload this page and retry.", rate: "The server is busy. Please retry shortly."
    }
  };
  const text = (key) => labels[language][key] || key;
  const debugMode = () => new URLSearchParams(location.search).get("debug") === "1";
  function escapeHTML(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, c => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[c]));
  }
  function csrf() { return document.querySelector('meta[name="ui-csrf"]').content; }
  function safeURL(raw) {
    try {
      const url = new URL(raw);
      if (!raw || !["https:", "http:"].includes(url.protocol) || url.username || url.password) return null;
      return url.href;
    } catch (_) { return null; }
  }
  function dateText(value) {
    if (!value) return text("unknown");
    if (!String(value).includes("T")) return String(value);
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString(language === "bn" ? "bn-BD" : "en-GB");
  }
  function excerpt(evidence, question) {
    const raw = evidence.text || "";
    if (/বয়স|বয়স|\bage\b/i.test(question)) {
      const lines = raw.split("\n");
      const index = lines.findIndex(line => /বয়স|বয়স|\bage\b/i.test(line));
      if (index >= 0) return lines.slice(Math.max(0, index - 1), index + 2).join("\n").slice(0, 1600);
    }
    return raw.length > 1000 ? raw.slice(0, 1000) + "…" : raw;
  }
  function viewerURL(raw) {
    if (!raw) return null;
    try {
      const url = new URL(raw, location.origin);
      return url.origin === location.origin && url.pathname === "/pdfjs/web/viewer.html" ? url.href : null;
    } catch (_) { return null; }
  }
  function sourceViewer(evidence) {
    const internal = viewerURL(evidence.viewer_url);
    if (internal) return internal;
    const source = safeURL(evidence.source_url);
    // Official PDF on a government site: open it in OUR viewer (fetched by the server for this
    // clause) so it shows the highlight and the panel instead of downloading.
    if (source && /\.pdf(?:[?#]|$)/i.test(source) && evidence.source_kind !== "official_web" && evidence.id) {
      const file = "/ui/clause/" + encodeURIComponent(evidence.id) + "/source";
      return "/pdfjs/web/viewer.html?file=" + encodeURIComponent(file) + (Number(evidence.page) > 0 ? "#page=" + Number(evidence.page) : "");
    }
    return null;
  }
  // ---------- compact result rows (source line, title link, 2-3 line snippet)
  const MINISTRIES = {
    "Social Welfare": {logo: "/logo/ministry_sw.png", bn: "সমাজকল্যাণ মন্ত্রণালয়", en: "Ministry of Social Welfare"},
    "Agriculture": {logo: "/logo/ministry_ag.png", bn: "কৃষি মন্ত্রণালয়", en: "Ministry of Agriculture"},
    "Disaster Management": {logo: "/logo/ministry_dm.png", bn: "দুর্যোগ ব্যবস্থাপনা ও ত্রাণ মন্ত্রণালয়", en: "Ministry of Disaster Management and Relief"}
  };
  const MINISTRY_CODES = {SW: "Social Welfare", AG: "Agriculture", DM: "Disaster Management"};
  function ministryInfo(evidence) {
    const raw = evidence.ministry || (evidence.metadata && evidence.metadata.ministry) || "";
    const code = String(evidence.document_id || evidence.id || "").split("_")[0].toUpperCase();
    return MINISTRIES[raw] || MINISTRIES[MINISTRY_CODES[raw]] || MINISTRIES[MINISTRY_CODES[code]] || null;
  }
  const DOC_TYPES = [
    [/gazette/i, "সরকারি গেজেট", "Gazette"], [/circular/i, "পরিপত্র", "Circular"], [/(?:^|_)(?:law|act)(?:_|$)/i, "আইন", "Act"],
    [/rules?(?:_|$)/i, "বিধিমালা", "Rules"], [/guideline|manual/i, "নির্দেশিকা", "Guideline"], [/polic(?:y|ies)/i, "নীতিমালা", "Policy"],
    [/notice|notification/i, "প্রজ্ঞাপন", "Notification"], [/order|_GR_/i, "সরকারি আদেশ", "Order"], [/budget/i, "বাজেট", "Budget"],
    [/report/i, "প্রতিবেদন", "Report"], [/project/i, "প্রকল্প দলিল", "Project document"]
  ];
  function docType(evidence) {
    const id = String(evidence.document_id || evidence.id || "");
    const hit = DOC_TYPES.find(([re]) => re.test(id));
    return hit ? hit[language === "bn" ? 1 : 2] : (language === "bn" ? "সরকারি নথি" : "Government document");
  }
  const bnDigits = value => language === "bn" ? String(value).replace(/[0-9]/g, d => "০১২৩৪৫৬৭৮৯"[d]) : String(value);
  const BOILERPLATE = /শেষ হাল-?নাগাদ|last updated|কনটেন্ট\s*:|^পাতা$|^content\s*:/i;
  function lastUpdated(raw) {
    const m = String(raw || "").match(/(?:শেষ হাল-?নাগাদ করা হয়েছে|last updated)\s*[:：]\s*([^\n]+)/i);
    return m ? m[1].trim() : null;
  }
  function sentences(raw) {
    return String(raw || "").split(/(?<=[।?!.;])\s+|\n+/).map(x => x.trim())
      .filter(x => x.length > 12 && !BOILERPLATE.test(x));
  }
  function snippetFor(evidence, question) {
    // Literal source sentences only; never a generated paraphrase on the results page.
    const all = sentences(evidence.text);
    if (!all.length) return String(evidence.text || "").slice(0, 280);
    const terms = String(question || "").toLowerCase().split(/[\s,।?!.]+/).filter(w => w.length > 1);
    const score = x => terms.reduce((n, w) => n + (x.toLowerCase().includes(w) ? 1 : 0), 0);
    let best = 0;
    all.forEach((x, i) => { if (score(x) > score(all[best])) best = i; });
    // Show the whole policy line: walk back to the sentence that starts the item ("(খ) বয়স: …"),
    // stopping at the end of the previous item (";").
    let first = best;
    while (first > 0 && best - first < 2 && !ITEM_START.test(all[first]) && !/;\s*$/.test(all[first - 1])) first--;
    let out = all.slice(first, best + 1).join(" ");
    if (out.length < 140 && all[best + 1] && !ITEM_START.test(all[best + 1]) && !/;\s*$/.test(all[best])) out += " " + all[best + 1];
    return out.length > 320 ? out.slice(0, 320) + "…" : out;
  }
  function hostOf(raw) { try { return new URL(raw).hostname.replace(/^www\./, ""); } catch (_) { return ""; } }
  function textFragmentURL(source, snippet, fullText) {
    // Browser text fragments (#:~:text=) scroll to and highlight quoted text on a web page.
    // Two directives: the WHOLE clause (start…end words) and, as a fallback, the best sentence.
    // The browser highlights whichever matches the live page; unsupported browsers just open it.
    if (!source || /\.pdf(?:[?#]|$)/i.test(source) || !snippet) return source;
    const enc = w => encodeURIComponent(w).replace(/-/g, "%2D").replace(/,/g, "%2C").replace(/&/g, "%26");
    const clean = t => String(t || "").replace(/…$/, "").replace(/^\s*(?:\(?[০-৯0-9a-zক-ঙ]{1,3}[).।:]\s*)+/, "").trim();
    const directive = t => {
      const w = clean(t).split(/\s+/).filter(Boolean);
      if (w.length < 3) return null;
      return w.length <= 8 ? enc(w.join(" ")) : enc(w.slice(0, 4).join(" ")) + "," + enc(w.slice(-3).join(" "));
    };
    const parts = [];
    const whole = String(fullText || "").replace(/\s+/g, " ").trim();
    if (whole && whole.split(" ").length <= 45) parts.push(directive(whole));
    // the shown line (start…end words), then its last sentence alone as a fallback
    const line = snippet.replace(/…$/, "");
    parts.push(directive(line));
    const sents = line.split(/(?<=[।?!;])\s+/).filter(x => x.trim().length > 12);
    if (sents.length > 1) parts.push(directive(sents[sents.length - 1]));
    const uniq = [...new Set(parts.filter(Boolean))];
    return uniq.length ? source.split("#")[0] + "#:~:" + uniq.map(d => "text=" + d).join("&") : source;
  }
  function idmSafe(viewer) {
    // Download managers (e.g. IDM) grab any request ending in ".pdf", so PDF.js never receives the
    // file. Local PDFs are therefore loaded from /ui/doc/<base64 path>, which has no .pdf in it.
    try {
      const u = new URL(viewer, location.origin);
      const f = u.searchParams.get("file") || "";
      if (f.startsWith("/pdf/")) {
        const rel = decodeURIComponent(f.slice(5));
        const b64 = btoa(unescape(encodeURIComponent(rel))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
        u.searchParams.set("file", "/ui/doc/" + b64);
        return u.pathname + u.search + u.hash;
      }
    } catch (_) { /* keep as is */ }
    return viewer;
  }
  function withClause(viewer, evidence, quote) {
    if (!viewer || !evidence.id) return viewer;
    viewer = idmSafe(viewer);
    const [base, hash = ""] = viewer.split("#");
    // keep page=…, set our clause and answer sentence; drop the old word-by-word &search=
    const keep = hash.split("&").filter(x => x && !/^(clause|quote|search|highlight)=/.test(x));
    const q = String(quote || "").replace(/…$/, "").trim();
    keep.push("clause=" + encodeURIComponent(evidence.id));
    if (q.length >= 8) keep.push("quote=" + encodeURIComponent(q.slice(0, 220)));
    return base + "#" + keep.join("&");
  }
  // Our index sometimes splits one line of a policy into two clauses at "।" (e.g. "(খ) বয়স: … হবে।"
  // and "তবে … হবে;"). Walk back through the previous clauses of the same page until the
  // one that starts the item (a list marker such as "(খ)" or "৩."), so the web highlight covers the
  // whole line, not half of it. Falls back to the plain link on any error.
  const ITEM_START = /^\s*(?:\(?[০-৯0-9]{1,3}[).।:]|\(?[ক-হa-z][).]|[-•▪])/;
  async function extendToLine(a) {
    // Runs right after the results render, so the user's own click opens the final link:
    // browsers only apply #:~:text= highlights on real user navigations.
    try {
      const r = await fetch("/ui/clause/" + encodeURIComponent(a.dataset.extendClause) + "?context=2", {credentials: "same-origin"});
      if (!r.ok) return;
      const c = await r.json();
      const ctx = c.context || [];
      const at = ctx.findIndex(x => x.target);
      if (at < 0) return;
      const parts = [ctx[at].text];
      for (let i = at - 1; i >= 0 && !ITEM_START.test(parts[0]); i--) {
        if (ctx[i].page != null && c.page != null && ctx[i].page !== c.page) break;
        parts.unshift(ctx[i].text);
      }
      if (parts.length > 1) a.href = textFragmentURL(a.href.split("#")[0], a.dataset.snippet, parts.join(" "));
    } catch (_) { /* keep the plain link */ }
  }
  function renderCard(evidence, index, data) {
    const isWeb = evidence.source_kind === "official_web";
    const source = safeURL(evidence.source_url);
    const snippet = snippetFor(evidence, data.question);
    const viewer = withClause(sourceViewer(evidence), evidence, snippetFor(evidence, data.question));
    const href = viewer || textFragmentURL(source, snippet, evidence.text);
    const ministry = ministryInfo(evidence);
    const host = hostOf(source);
    const agency = ministry ? ministry[language] : (host || (language === "bn" ? "সরকারি উৎস" : "Official source"));
    const meta = isWeb ? [agency, host && host !== agency ? host : ""] :
      [agency, docType(evidence), evidence.page ? text("page") + " " + bnDigits(evidence.page) : ""];
    const icon = ministry ? `<img class="res-icon" src="${escapeHTML(ministry.logo)}" alt="">`
      : `<span class="res-icon res-icon-letter" aria-hidden="true">${escapeHTML((agency || "?").trim().charAt(0).toUpperCase())}</span>`;
    const title = escapeHTML(evidence.title || evidence.document_id || host || evidence.id);
    const updated = lastUpdated(evidence.text);
    const details = [
      evidence.published_at ? `<span>${escapeHTML(text("published"))}: ${escapeHTML(dateText(evidence.published_at))}</span>` : "",
      updated ? `<span>${language === "bn" ? "শেষ হালনাগাদ" : "Last updated"}: ${escapeHTML(updated)}</span>` : "",
      isWeb && evidence.checked_at ? `<span>${escapeHTML(text("checked"))}: ${escapeHTML(dateText(evidence.checked_at))}</span>` : "",
      source && viewer ? `<a href="${escapeHTML(source)}" target="_blank" rel="noopener noreferrer">${escapeHTML(text("source"))}</a>` : ""
    ].filter(Boolean).join("");
    return `<article id="clause-${index}" class="res-row">
      <div class="res-source">${icon}<span class="res-meta">${meta.filter(Boolean).map(escapeHTML).join(" · ")}</span></div>
      <h2 class="res-title">${href ? `<a href="${escapeHTML(href)}" target="_blank" rel="noopener noreferrer">${title}</a>` : title}</h2>
      <p class="res-snippet">${escapeHTML(snippet)}</p>
      <div class="res-actions">${viewer ? `<a class="res-btn" href="${escapeHTML(viewer)}" target="_blank" rel="noopener noreferrer">${language === "bn" ? "পিডিএফে দেখুন" : "Open PDF"}</a>` : ""}${source && !/\.pdf(?:[?#]|$)/i.test(source) ? `<a class="res-btn res-btn-web" href="${escapeHTML(textFragmentURL(source, snippet, evidence.text))}" target="_blank" rel="noopener noreferrer"${!isWeb ? ` data-extend-clause="${escapeHTML(evidence.id)}" data-snippet="${escapeHTML(snippet)}"` : ""}>${language === "bn" ? "ওয়েবসাইটে দেখুন" : "Open website"}</a>` : ""}</div>
      <details class="res-more"><summary>${language === "bn" ? "মূল ধারা দেখুন" : "View original clause"}</summary>
        <p class="res-full">${escapeHTML(evidence.text)}</p>${details ? `<div class="res-facts">${details}</div>` : ""}</details>
    </article>`;
  }
  function renderConflictCard(conflict) {
    const valuesHTML = conflict.values.map(v => `
      <div class="conflict-value ${v.is_current ? 'is-current' : 'is-superseded'}">
        <div class="conflict-value-main">
          <span class="conflict-value-text">${escapeHTML(v.value)}</span>
          <span class="conflict-value-date">(${escapeHTML(v.date_display)})</span>
        </div>
        <div class="conflict-value-doc">${escapeHTML(v.display_name || v.doc_id)}</div>
        ${v.is_current
          ? '<div class="conflict-badge conflict-current">নতুন তারিখের উৎস</div>'
          : '<div class="conflict-badge conflict-superseded">আগের তারিখের উৎস</div>'}
      </div>
    `).join('');

    return `
      <div class="conflict-card">
        <div class="conflict-header">
          <span class="conflict-icon">⚠</span>
          <div>
            <div class="conflict-title">সময়ের সাথে পরিবর্তন সনাক্ত হয়েছে</div>
            <div class="conflict-subtitle">${escapeHTML(conflict.label)} - এই তথ্যের একাধিক মান পাওয়া গেছে</div>
          </div>
        </div>
        <div class="conflict-values">
          ${valuesHTML}
        </div>
        <div class="conflict-note">
          তারিখ অনুযায়ী উৎস সাজানো হয়েছে; কোনটি আইনগতভাবে প্রযোজ্য তা এখনও যাচাই করা হয়নি।
        </div>
      </div>`;
  }


  function renderOverview(data) {
    // Plain-language summaries for indexed clauses live in the PDF viewer panel.
    // Web research answers keep up to three source sentences with citations here.
    const overview = data.overview || {};
    const all = data.evidence || [];
    if (!all.some(e => e.source_kind === "official_web")) return "";
    const blocks = (overview.blocks || []).filter(b => !BOILERPLATE.test(b.text) && String(b.text).trim().length > 24).slice(0, 3);
    if (!blocks.length) return "";
    const citations = ids => ids.map(id => {
      const index = all.findIndex(e => e.id === id);
      if (index < 0) return "";
      const e = all[index];
      const url = withClause(sourceViewer(e), e) || textFragmentURL(safeURL(e.source_url), snippetFor(e, data.question), e.text);
      return `<a class="source-chip" href="${escapeHTML(url || "#clause-" + index)}" ${url ? 'target="_blank" rel="noopener noreferrer"' : ""}>${escapeHTML(bnDigits(index + 1))}</a>`;
    }).join(" ");
    return `<section class="answer-overview"><ol class="overview-points">${blocks.map(b => `<li><span>${escapeHTML(b.text)}</span> ${citations(b.evidence_ids || [])}</li>`).join("")}</ol></section>`;
  }
  function renderStage6Sources(data) {
    if (data.action === "REQUEST_WEB_PERMISSION") {
      // fast mode: ask, then re-run the same question with permission to read official websites
      const bn = language === "bn";
      return `<section class="res-status web-permission">
        <p class="res-status-q">${escapeHTML(bn ? "সংরক্ষিত নথিতে যথেষ্ট তথ্য পাওয়া যায়নি। সরকারি ওয়েবসাইটে খুঁজব?" : "Stored documents do not have enough information. Search official government websites?")}</p>
        <div class="res-status-actions"><button type="button" class="btn-primary" data-web="yes">${bn ? "সরকারি উৎসে খুঁজুন" : "Search official sources"}</button><button type="button" class="btn-plain" data-web="no">${bn ? "এখন নয়" : "Not now"}</button></div>
        <p class="res-status-note">${escapeHTML(bn ? "শুধু .gov.bd সরকারি ওয়েবসাইট পড়া হবে।" : "Only official .gov.bd websites are read.")}</p></section>`;
    }
    if (data.action !== "REQUEST_RESEARCH_PERMISSION") return "";
    const offer = data.research_offer;
    const bn = language === "bn";
    if (!(offer && offer.available)) {
      return `<section class="res-status"><p>${escapeHTML(bn ? "সংরক্ষিত নথিতে যথেষ্ট তথ্য পাওয়া যায়নি, এবং এই বিষয়ের সরকারি ওয়েবসাইট চিহ্নিত করা যায়নি।" : "Not enough information in stored documents, and no official website could be identified for this topic.")}</p></section>`;
    }
    return `<section class="res-status research-controls" data-research-ticket="${escapeHTML(offer.ticket)}">
      <p class="res-status-q">${escapeHTML(bn ? "সংরক্ষিত নথিতে যথেষ্ট তথ্য পাওয়া যায়নি। সরকারি ওয়েবসাইটে খুঁজব?" : "Stored documents do not have enough information. Search official websites?")}</p>
      <div class="res-status-actions"><button type="button" class="btn-primary" data-research-action="approve">${bn ? "সরকারি উৎসে খুঁজুন" : "Search official sources"}</button><button type="button" class="btn-plain" data-research-action="deny">${bn ? "এখন নয়" : "Not now"}</button></div>
      <p class="res-status-note">${escapeHTML((bn ? "যেসব সাইটে খোঁজা হবে: " : "Sites searched: ") + (offer.hosts || []).join(", "))}. ${escapeHTML(bn ? "পাওয়া সরকারি তথ্য জ্ঞানভান্ডারে যোগ হবে।" : "Readable official content found will be added to the index.")}</p>
      <p class="research-state" role="status"></p></section>`;
  }
  function renderResults(data) {
    const route = data.route === "RAG" ? "rag" : data.route === "CLARIFY" ? "clarify" : "live";
    const found = data.status === "EVIDENCE_FOUND";
    let note = text(found ? "foundNote" : data.status === "UNAVAILABLE" ? "unavailableNote" : "verifyNote");
    if (data.status === "CLARIFICATION_REQUIRED") note = data.answer;
    let html = found ? renderOverview(data)
      : (/^REQUEST_(RESEARCH|WEB)_PERMISSION$/.test(data.action || "") ? "" : `<section class="res-status"><p>${escapeHTML(note)}</p></section>`);
    (data.conflicts || []).forEach(conflict => { html += renderConflictCard(conflict); });
    html += renderStage6Sources(data);
    if (!(data.evidence || []).length && data.answer) html += `<div class="no-results"><p>${escapeHTML(data.answer)}</p></div>`;
    (data.evidence || []).forEach((item, index) => { html += renderCard(item, index, data); });
    if (debugMode()) html += `<details class="diagnostics"><summary>${escapeHTML(text("diagnostics"))}</summary>
      <p>Generation: ${escapeHTML(data.generation || "")} · Current applicability verified: ${Boolean(data.current_policy_verified)}</p>
      <p>${escapeHTML(text("backend"))}: ${escapeHTML(data.backend)}${String(data.backend).includes("corpus_bm25") ? `<br>${escapeHTML(text("baseline"))}` : ""}</p>
      <p>${escapeHTML(text("elapsed"))}: ${escapeHTML(data.elapsed_ms)} ms</p>
      <ul>${(data.warnings || []).map(w => `<li>${escapeHTML(w)}</li>`).join("")}</ul>
      <pre>${escapeHTML((data.trace || []).join(" → "))}</pre>
    </details>`;
    document.getElementById("results-container").innerHTML = html;
    document.querySelectorAll("a[data-extend-clause]").forEach(extendToLine);
    document.querySelectorAll(".web-permission [data-web]").forEach(b => b.addEventListener("click", () => {
      if (b.dataset.web === "yes") runSearch(data.question, {allow_web: true});
      else b.closest(".web-permission").innerHTML = `<p>${escapeHTML(language === "bn" ? "ঠিক আছে, ওয়েবে খোঁজা হয়নি।" : "OK, the web was not searched.")}</p>`;
    }));
    const controls = document.querySelector(".research-controls");
    if (controls) {
      controls.querySelectorAll("[data-research-action]").forEach(button => {
        button.addEventListener("click", () => researchDecision(controls, button.dataset.researchAction));
      });
      if (researchJob && researchJob.ticket === controls.dataset.researchTicket) {
        controls.querySelectorAll("[data-research-action]").forEach(b => b.disabled = true);
        pollResearch(controls, researchJob.ticket);
      }
    }
  }
  async function researchPost(path, ticket, extra) {
    const res = await fetch(path, {method:"POST", credentials:"same-origin",
      headers:{"Content-Type":"application/json", "X-CSRF-Token":csrf()},
      body:JSON.stringify(Object.assign({ticket}, extra || {}))});
    if (!res.ok) throw new Error("Research action rejected (HTTP " + res.status + ")");
    return res.json();
  }
  async function researchDecision(controls, decision) {
    const ticket = controls.dataset.researchTicket;
    const status = controls.querySelector(".research-state");
    controls.querySelectorAll("button").forEach(b => b.disabled = true);
    try {
      const result = await researchPost("/ui/research/decision", ticket,
        {decision, allow_conditional_update:decision === "approve"});
      status.textContent = decision === "deny" ? (language === "bn" ? "ঠিক আছে, ওয়েবে খোঁজা হয়নি।" : "OK, the web was not searched.")
        : (language === "bn" ? "সরকারি উৎসে খোঁজা হচ্ছে…" : "Searching official sources…");
      if (result.status === "crawling") {
        researchJob = {ticket};
        pollResearch(controls, ticket);
      }
    } catch (err) { status.textContent = err.message; }
  }
  function cancelControl(controls, ticket) {
    if (controls.querySelector("[data-research-cancel]")) return;
    const button = document.createElement("button");
    button.type = "button"; button.dataset.researchCancel = "1";
    button.textContent = language === "bn" ? "বাতিল করুন" : "Cancel"; button.className = "btn-plain";
    button.addEventListener("click", async () => {
      button.disabled = true;
      try { await researchPost("/ui/research/cancel", ticket); pollResearch(controls, ticket); }
      catch (err) { controls.querySelector(".research-state").textContent = err.message; }
    });
    controls.appendChild(button);
  }
  function pollResearch(controls, ticket) {
    if (researchPoll) clearTimeout(researchPoll);
    const progress = {crawling:"সরকারি উৎস অনুসন্ধান",staged_unverified:"Evidence সংগ্রহ হয়েছে",processing:"HTML/PDF/OCR processing",
      verifying:"উৎসের লেখা chunk করার প্রস্তুতি",updating:"নতুন তথ্য জ্ঞানভান্ডারে যোগ হচ্ছে",activating:"জ্ঞানভান্ডার সক্রিয় হচ্ছে",
      requerying:"মূল প্রশ্ন আবার অনুসন্ধান",answer_ready:"উত্তর প্রস্তুত",research_complete:"তথ্য যোগ ও অনুসন্ধান সম্পন্ন",no_usable_evidence:"পড়ার উপযোগী তথ্য পাওয়া যায়নি",
      failed:"গবেষণা থেকে উত্তর তৈরি হয়নি",crawl_failed:"সরকারি evidence সংগ্রহ হয়নি",cancelled:"গবেষণা বাতিল হয়েছে",cancelling:"গবেষণা বন্ধ হচ্ছে",
      expired:"অনুমতির মেয়াদ শেষ",recovery_required:"Index recovery diagnostic প্রয়োজন"};
    const update = async () => {
      if (!document.contains(controls)) return;
      const status = controls.querySelector(".research-state");
      try {
        const state = await researchPost("/ui/research/status", ticket);
        const detail = state.detail || {};
        const busy = ["crawling","processing","processed","verifying","updating","activating","requerying","staged_unverified"].includes(state.status);
        status.textContent = busy ? (language === "bn" ? "সরকারি উৎসে খোঁজা হচ্ছে… (" + (progress[state.status] || state.status) + ")" : "Searching official sources… (" + state.status + ")")
          : (progress[state.status] || state.status) + (detail.message_bn || detail.message ? " · " + (detail.message_bn || detail.message) : "");
        if (debugMode() && detail.issues) status.textContent += " · " + detail.issues.map(i => (i.reasons || []).join(", ")).join("; ");
        if (state.can_cancel) cancelControl(controls, ticket);
        if (["answer_ready","research_complete"].includes(state.status) && state.result) {
          researchJob = null; lastResult = state.result; renderResults(lastResult); return;
        }
        if (["crawling","processing","processed","verifying","updating","activating","requerying","cancelling","staged_unverified"].includes(state.status)) {
          researchPoll = setTimeout(update, 2000);
        } else {
          if (debugMode() && detail.error_type) status.textContent += " · " + detail.error_type + ": " + (detail.message || "");
          const cancel = controls.querySelector("[data-research-cancel]");
          if (cancel && !state.can_cancel) cancel.disabled = true;
        }
      } catch (err) { status.textContent = err.message; }
    };
    update();
  }
  function showLogin() {
    document.getElementById("login-panel").hidden = false;
  }
  function showError(message, question) {
    const container = document.getElementById("results-container");
    container.innerHTML = `<div class="error" role="alert"><p>${escapeHTML(message)}</p><button type="button" class="retry-button">${escapeHTML(text("retry"))}</button></div>`;
    container.querySelector("button").addEventListener("click", () => runSearch(question));
  }
  async function runSearch(question, opts) {
    const loading = document.getElementById("loading");
    if (!loading) return;
    if (question.trim().length < 2 || question.length > 2000) { showError(text("invalid"), question); return; }
    if (!csrf()) { showLogin(); showError(text("signIn"), question); return; }
    if (activeController) activeController.abort();
    const controller = new AbortController(); activeController = controller;
    loading.textContent = opts && opts.allow_web ? (language === "bn" ? "সরকারি ওয়েবসাইটে খোঁজা হচ্ছে…" : "Searching official websites…") : text("loading");
    loading.hidden = false;
    document.getElementById("results-container").innerHTML = "";
    const timeout = setTimeout(() => controller.abort(), 210000); // Stage 6 verifies the pair in a separate process
    try {
      const response = await fetch("/ui/query", {
        method: "POST", credentials: "same-origin", signal: controller.signal,
        headers: {"Content-Type":"application/json", "X-CSRF-Token":csrf()},
        body: JSON.stringify(Object.assign({question: question.trim(), top_k:5}, opts || {}))
      });
      if (response.status === 401) { showLogin(); throw new Error(text("expired")); }
      if (response.status === 503) throw new Error(text("rate"));
      if (!response.ok) throw new Error(text("error"));
      lastResult = await response.json(); renderResults(lastResult);
    } catch (error) {
      if (activeController === controller) showError(error.name === "AbortError" ? text("error") : error.message, question);
    } finally {
      clearTimeout(timeout);
      if (activeController === controller) { loading.hidden = true; activeController = null; }
    }
  }
  function applyLanguage() {
    document.documentElement.lang = language;
    document.querySelectorAll("[data-bn][data-en]").forEach(el => { el.textContent = el.getAttribute("data-" + language); });
    const input = document.getElementById("question-input");
    input.placeholder = input.getAttribute("data-" + language + "-placeholder") || text("invalid");
    input.setAttribute("aria-label", language === "bn" ? "আপনার প্রশ্ন" : "Your question");
    document.getElementById("lang-toggle-link").textContent = language === "bn" ? "English" : "বাংলা";
    // Whole interface follows the language; the emblem stays, the wordmark is Bangla or English.
    const word = document.querySelector(".word-main");
    if (word) { word.src = language === "bn" ? "/logo/unmochon_word_bn.png" : "/logo/unmochon_word_en.png"; word.alt = language === "bn" ? "উন্মোচন" : "Unmochon"; }
    document.title = document.querySelector(".results-page")
      ? (language === "bn" ? "উন্মোচন | ফলাফল" : "Unmochon | Results")
      : (language === "bn" ? "উন্মোচন" : "Unmochon");
    const submit = document.querySelector('#search-form button[type="submit"]');
    if (submit) submit.setAttribute("aria-label", language === "bn" ? "খুঁজুন" : "Search");
    const home = document.querySelector(".search-logo");
    if (home) home.setAttribute("aria-label", language === "bn" ? "হোম" : "Home");
    if (lastResult) renderResults(lastResult);
  }
  document.addEventListener("DOMContentLoaded", () => {
    const overviewStyles = document.createElement('link');
    overviewStyles.rel = 'stylesheet'; overviewStyles.href = '/static/overview.css';
    document.head.appendChild(overviewStyles);
    const rowStyles = document.createElement('link');  // compact result rows; style.css stays byte-identical
    rowStyles.rel = 'stylesheet'; rowStyles.href = '/static/results.css';
    document.head.appendChild(rowStyles);
    try { language = localStorage.getItem("unmochon-language") === "en" ? "en" : "bn"; } catch (_) {}
    applyLanguage();
    document.getElementById("lang-toggle-link").addEventListener("click", event => {
      event.preventDefault(); language = language === "bn" ? "en" : "bn";
      try { localStorage.setItem("unmochon-language", language); } catch (_) {}
      applyLanguage();
    });
    document.getElementById("search-form").addEventListener("submit", event => {
      const q = document.getElementById("question-input").value.trim();
      if (q.length < 2 || q.length > 2000) { event.preventDefault(); document.getElementById("question-input").setCustomValidity(text("invalid")); document.getElementById("question-input").reportValidity(); }
    });
    document.getElementById("question-input").addEventListener("input", event => { event.target.setCustomValidity(""); });
    if (!csrf()) showLogin();
    document.getElementById("login-form").addEventListener("submit", async event => {
      event.preventDefault(); const input = document.getElementById("access-key");
      try {
        const response = await fetch("/ui/login", {method:"POST", credentials:"same-origin", headers:{"Content-Type":"application/json"}, body:JSON.stringify({key:input.value})});
        input.value = "";
        if (!response.ok) throw new Error(text("wrongKey"));
        const result = await response.json(); document.querySelector('meta[name="ui-csrf"]').content = result.csrf;
        document.getElementById("login-panel").hidden = true;
        document.getElementById("login-error").textContent = "";
        const q = new URLSearchParams(location.search).get("q"); if (q) runSearch(q);
      } catch (error) { input.value = ""; document.getElementById("login-error").textContent = error.message; }
    });
    const q = new URLSearchParams(location.search).get("q");
    if (q && document.getElementById("results-container")) {
      document.getElementById("question-input").value = q;
      runSearch(q);
    }
  });
}());
