// Clause page for results with no PDF to open: the clause in its place among its neighbours,
// highlighted, with the explanation/voice panel (unmochon_tooltip.js) opened automatically.
(function () {
  "use strict";
  const m = location.hash.match(/[#&]clause=([^&]+)/);
  if (!m) return;
  const id = decodeURIComponent(m[1]);
  let lang = "bn";
  try { if (localStorage.getItem("unmochon-language") === "en") lang = "en"; } catch (_) {}
  const T = lang === "bn"
    ? {brand: "উন্মোচন", page: "পৃষ্ঠা", note: "এই নথির পিডিএফ এখানে নেই; সূচিতে থাকা লেখা দেখানো হচ্ছে। হলুদ অংশটি আপনার ফলাফলের ধারা।",
       src: "সরকারি উৎসে দেখুন ↗", missing: "এই ধারাটি সূচিতে নেই।", title: "উন্মোচন | ধারা",
       ministries: {"Social Welfare": "সমাজকল্যাণ মন্ত্রণালয়", "Agriculture": "কৃষি মন্ত্রণালয়", "Disaster Management": "দুর্যোগ ব্যবস্থাপনা ও ত্রাণ মন্ত্রণালয়"}}
    : {brand: "Unmochon", page: "Page", note: "The PDF of this document is not available here; showing the indexed text. The yellow part is your result.",
       src: "View on the official site ↗", missing: "This clause is not in the index.", title: "Unmochon | Clause",
       ministries: {"Social Welfare": "Ministry of Social Welfare", "Agriculture": "Ministry of Agriculture", "Disaster Management": "Ministry of Disaster Management and Relief"}};
  const digits = v => lang === "bn" ? String(v).replace(/[0-9]/g, d => "০১২৩৪৫৬৭৮৯"[d]) : String(v);
  const $ = id_ => document.getElementById(id_);
  function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function safeURL(raw) { try { const u = new URL(raw); return ["http:", "https:"].includes(u.protocol) && !u.username ? u.href : null; } catch (_) { return null; } }
  document.documentElement.lang = lang;
  document.title = T.title;
  window.addEventListener("DOMContentLoaded", async () => {
    $("cv-brand").textContent = T.brand;
    try {
      const r = await fetch("/ui/clause/" + encodeURIComponent(id) + "?context=2", {credentials: "same-origin"});
      if (!r.ok) throw Object.assign(new Error("HTTP " + r.status), {status: r.status});
      const c = await r.json();
      $("cv-meta").textContent = [T.ministries[c.ministry] || c.ministry, c.page ? T.page + " " + digits(c.page) : ""].filter(Boolean).join(" · ");
      $("cv-title").textContent = c.doc_id || "";
      $("cv-note").textContent = T.note;
      const doc = $("cv-doc");
      let target = null;
      (c.context && c.context.length ? c.context : [{clause_id: id, text: c.text, target: true}]).forEach(x => {
        const p = el("p", "cv-clause" + (x.target ? " cv-target" : ""), x.text);
        if (x.target) { p.id = "target"; target = p; }
        doc.append(p);
      });
      if (target) target.scrollIntoView({block: "center"});
      const src = safeURL(c.source_url);
      if (src) { const a = el("a", null, T.src); a.href = src; a.target = "_blank"; a.rel = "noopener noreferrer"; $("cv-links").append(a); }
    } catch (e) {
      $("cv-doc").append(el("p", "cv-error", e.status === 404 ? T.missing : "Error: " + e.message));
    }
  });
}());
