"""Two-stage retrieval with layered out-of-scope detection + doc-type
weighting + optional per-expected-doc trace.

Trace instrumentation (Nov 19 v2 per ChatGPT review):
  - Records each matched ChromaDB doc_id separately, not merged by
    expected label.
  - Final rank computed from actual returned results on every path
    (OOS, no-intent fallback, no-coverage fallback, normal).
  - Applied weight recorded explicitly (1.0 when disabled).
  - Top returned clause recorded alongside expected doc's best clause.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

# Out-of-scope thresholds
OUT_OF_SCOPE_SCORE_MIN = 0.015
OUT_OF_SCOPE_VOCAB_MIN = 0.05
OUT_OF_SCOPE_MIN_QTOK_LEN = 3

DOMAIN_KEYWORDS = {
    "বয়স্ক", "বিধবা", "প্রতিবন্ধী", "চা-শ্রমিক", "চা শ্রমিক",
    "বেদে", "দলিত", "হরিজন", "ভাতা", "সমাজকল্যাণ",
    "পিতা-মাতা", "পরিচর্যা", "প্রার্থী",
    "widow", "old age", "disability", "tea worker", "allowance",
    "bede", "dalit", "harijan",
    "সার", "বীজ", "কৃষি", "কৃষক", "ডিলার", "উৎপাদনকারী",
    "নিবন্ধন", "লাইসেন্স", "কাগজপত্র",
    "fertilizer", "seed", "agriculture", "dealer", "farmer",
    "producer", "documents",
    "দুর্যোগ", "ত্রাণ", "শিশুখাদ্য", "শিশু খাদ্য", "কমিটি",
    "শুকনা খাবার", "বরাদ্দ", "কমিটি গঠন",
    "disaster", "relief", "allocation", "baby food",
    "নীতিমালা", "যোগ্যতা", "শর্ত", "আবেদন", "বয়স", "আয়সীমা",
    "policy", "eligibility", "criteria", "age", "income",
}

DOC_TYPE_WEIGHT = {
    "Policy": 1.0, "Law": 1.0, "Act": 1.0, "Ordinance": 1.0,
    "Rules": 1.0, "Regulation": 1.0, "Order": 1.0, "Circular": 1.0,
    "Gazette": 1.0, "Notification": 0.95, "Guideline": 0.95,
    "ActionPlan": 0.90, "Memo": 0.85, "Strategy": 0.85,
    "Resolution": 0.85, "Compilation": 0.80, "Charter": 0.80,
    "Manual": 0.80, "Schedule": 0.75, "Plan": 0.75, "Handbook": 0.75,
    "Annexure": 0.70, "Webpage": 0.60, "Form": 0.60,
    "Report": 0.65, "Review": 0.65, "Budget": 0.55, "Table": 0.50,
}

DOC_TYPE_BY_KEY = {name.casefold(): name for name in DOC_TYPE_WEIGHT}
DOC_TYPE_BY_KEY.update({
    "annualreport": "Report", "বার্ষিক প্রতিবেদন": "Report",
    "প্রতিবেদন": "Report", "পরিকল্পনা": "Plan", "বাজেট": "Budget",
    "কর্মপরিকল্পনা": "ActionPlan", "বিধিমালা": "Rules",
    "প্রবিধানমালা": "Regulation", "আইন": "Act", "নীতিমালা": "Policy",
    "নীতি": "Policy", "কৌশল": "Strategy", "কৌশলপত্র": "Strategy",
    "পরিপত্র": "Circular", "মেমো": "Memo", "নির্দেশিকা": "Guideline",
    "তফসিল": "Schedule", "প্রজ্ঞাপন": "Notification",
    "আদেশ": "Order", "governmentorder": "Order", "জিও": "Order",
    "অধ্যাদেশ": "Ordinance", "পরিশিষ্ট": "Annexure",
    "রিজলিউশন": "Resolution", "রিজুলিউশন": "Resolution",
})


def _normalize_doc_type(raw_type: str):
    if not raw_type:
        return None
    primary = re.sub(r"\([^()]*\)", "", raw_type)
    primary = " ".join(unicodedata.normalize("NFC", primary).casefold().split())
    if not primary:
        matches = re.findall(r"\(([^()]*)\)", raw_type)
        if matches:
            primary = " ".join(
                unicodedata.normalize("NFC", matches[0]).casefold().split()
            )
    key = re.sub(r"[\s-]+", "", primary) if primary.isascii() else primary
    return DOC_TYPE_BY_KEY.get(key)


def _apply_doctype_weights(ranked_docs, retriever, debug=False):
    pre_ranks = {doc_id: i for i, (doc_id, _) in enumerate(ranked_docs)}
    weighted = []
    traces = []
    for doc_id, score in ranked_docs:
        try:
            r = retriever.collection.get(
                where={"doc_id": doc_id}, limit=1, include=["metadatas"],
            )
            raw_type = (r["metadatas"][0].get("doc_type", "")
                        if r["metadatas"] else "")
        except Exception:
            raw_type = ""
        canonical = _normalize_doc_type(raw_type) if raw_type else None
        weight = DOC_TYPE_WEIGHT.get(canonical, 1.0) if canonical else 1.0
        new_score = score * weight
        weighted.append((doc_id, new_score))
        if debug:
            traces.append({
                "doc_id": doc_id,
                "raw_type": raw_type or "(MISSING)",
                "canonical": canonical or "(unmapped)",
                "weight": weight,
                "pre_score": round(score, 5),
                "post_score": round(new_score, 5),
                "pre_rank": pre_ranks.get(doc_id, -1),
            })
    weighted.sort(key=lambda x: x[1], reverse=True)
    if debug:
        post_ranks = {doc_id: i for i, (doc_id, _) in enumerate(weighted)}
        for t in traces:
            t["post_rank"] = post_ranks.get(t["doc_id"], -1)
        traces = [t for t in traces
                  if (t["pre_rank"] < 10 or t["post_rank"] < 10)]
        return weighted, traces
    return weighted, None


def _matches_expected(expected_label: str, candidate_doc_id: str) -> bool:
    """Case-insensitive substring match in either direction, .pdf-stripped."""
    if not candidate_doc_id or not expected_label:
        return False
    c = candidate_doc_id.lower()
    e = expected_label.lower().strip().replace(".pdf", "")
    if not e:
        return False
    return e in c or c in e


def _new_trace_record(matched_doc_id: str, expected_labels: list) -> dict:
    return {
        "matched_doc_id": matched_doc_id,
        "expected_labels": list(expected_labels),
        "stage1_best_rank_1based": None,
        "stage1_best_rrf": None,
        "stage1_clauses_hit": 0,
        "ranked_doc_rank_1based": None,
        "ranked_doc_score": None,
        "raw_doc_type": None,
        "canonical_doc_type": None,
        "applied_weight": None,
        "doctype_rank_1based": None,
        "doctype_score": None,
        "coverage_count": None,
        "coverage_combined": None,
        "in_top_docs": False,
        "top_docs_rank_1based": None,
        "stage2_best_clause": None,
        "final_rank_1based": None,
    }


def _ensure_trace_entry(trace_out, matched_doc_id, expected_labels):
    if matched_doc_id not in trace_out:
        trace_out[matched_doc_id] = _new_trace_record(
            matched_doc_id, expected_labels)


def _find_matched_candidates(trace_expected_labels, candidate_doc_id):
    """Return list of expected labels that match this candidate."""
    if not trace_expected_labels or not candidate_doc_id:
        return []
    return [e for e in trace_expected_labels
            if _matches_expected(e, candidate_doc_id)]


def _group_by_document(candidates, query=""):
    doc_hits_scores: dict[str, list] = {}
    for c in candidates:
        doc_id = c["doc_id"]
        doc_hits_scores.setdefault(doc_id, []).append(c["rrf_score"])
    doc_scores: dict[str, float] = {}
    for doc_id, scores in doc_hits_scores.items():
        mx = max(scores)
        mn = sum(scores) / len(scores)
        doc_scores[doc_id] = 0.7 * mx + 0.3 * mn
    if query:
        q_tokens = [t for t in query.split() if len(t) >= 3]
        for doc_id in list(doc_scores.keys()):
            doc_lower = doc_id.lower()
            for token in q_tokens:
                if token.lower() in doc_lower:
                    doc_scores[doc_id] += 0.02
    return sorted(doc_scores.items(),
                  key=lambda x: (x[1], len(doc_hits_scores[x[0]])),
                  reverse=True)


def _intent_coverage(retriever, doc_id, intents, extractors_for_intent):
    if not intents:
        return 0
    got = retriever.collection.get(
        where={"doc_id": doc_id}, include=["documents"],
    )
    covered = 0
    for intent in intents:
        extractors = extractors_for_intent.get(intent, [])
        for text in got["documents"]:
            if any(ex(text)[0] for ex in extractors):
                covered += 1
                break
    return covered


def _score_clause(clause_text, question, intents, extractors_for_intent,
                  stage1_rrf: float = 0.0):
    extracted: dict[str, dict] = {}
    for intent in intents:
        for extractor in extractors_for_intent.get(intent, []):
            value, conf = extractor(clause_text)
            if value:
                extracted[extractor.__name__] = {
                    "value": value, "confidence": conf,
                }
    q_tokens = set(question.split())
    c_tokens = set(clause_text.split())
    overlap = len(q_tokens & c_tokens) / max(len(q_tokens), 1)
    semantic = min(stage1_rrf * 50, 1.0)
    if extracted:
        max_conf = max(e["confidence"] for e in extracted.values())
        return (1.0 * max_conf + 0.3 * semantic + 0.2 * overlap), extracted
    return (0.5 * semantic + 0.2 * overlap), {}


def _score_clause_with_components(clause_text, question, intents,
                                  extractors_for_intent, stage1_rrf):
    """Same as _score_clause but also returns component breakdown for trace."""
    score, extracted = _score_clause(
        clause_text, question, intents, extractors_for_intent, stage1_rrf)
    q_tokens = set(question.split())
    c_tokens = set(clause_text.split())
    overlap = len(q_tokens & c_tokens) / max(len(q_tokens), 1)
    semantic = min(stage1_rrf * 50, 1.0)
    max_conf = (max((e["confidence"] for e in extracted.values()), default=0.0)
                if extracted else 0.0)
    components = {
        "max_extractor_conf": round(max_conf, 4),
        "semantic": round(semantic, 4),
        "overlap": round(overlap, 4),
        "rrf": round(stage1_rrf, 5),
        "n_extractors_fired": len(extracted),
    }
    return score, extracted, components


def _tier_for_confidence(max_conf):
    if max_conf >= 0.7:
        return "high"
    if max_conf >= 0.5:
        return "medium"
    return "medium"


def _low_confidence_fallback(stage1_results, return_k):
    return [{
        "id": c["id"], "text": c["text"], "doc_id": c["doc_id"],
        "page": c["page"], "ministry": c["ministry"], "bbox": c["bbox"],
        "score": c["rrf_score"], "extracted": {},
        "confidence_tier": "low",
        "note": "মূল লেখা দেখুন / See original source",
    } for c in stage1_results[:return_k]]


def _out_of_scope_response():
    return [{
        "id": "out_of_scope", "text": "", "doc_id": "", "page": 0,
        "ministry": "", "bbox": "", "score": 0.0, "extracted": {},
        "confidence_tier": "out_of_scope",
        "note": ("আপনার প্রশ্নটি আমাদের কর্পাসের সাথে সম্পর্কিত নয় বলে মনে "
                 "হচ্ছে। আমরা সামাজিক কল্যাণ, কৃষি, এবং দুর্যোগ ব্যবস্থাপনা "
                 "মন্ত্রণালয়ের নীতিমালা সংক্রান্ত প্রশ্নের উত্তর দিতে পারি।"),
    }]


def _is_out_of_scope(question, intents, stage1_results):
    if not stage1_results:
        return True
    if stage1_results[0]["rrf_score"] < OUT_OF_SCOPE_SCORE_MIN:
        return True
    q_tokens = [t.lower() for t in question.split()
                if len(t) >= OUT_OF_SCOPE_MIN_QTOK_LEN]
    if q_tokens:
        top_text = " ".join(r["text"].lower() for r in stage1_results[:3])
        matches = sum(1 for t in q_tokens if t in top_text)
        overlap = matches / len(q_tokens)
        if overlap < OUT_OF_SCOPE_VOCAB_MIN:
            return True
    q_lower = question.lower()
    has_domain_keyword = any(kw.lower() in q_lower for kw in DOMAIN_KEYWORDS)
    has_intent = bool(intents)
    if not has_domain_keyword and not has_intent:
        return True
    return False


def _finalize_trace(trace_out, final_results, route, top_returned=None):
    """Called at every return point. Computes final_rank from the actually
    returned list regardless of which path produced it. Also stamps route
    into top_returned slot (handled by caller via top_returned arg)."""
    if trace_out is None:
        return
    for rank, c in enumerate(final_results):
        did = c.get("doc_id", "")
        if did and did in trace_out:
            if trace_out[did]["final_rank_1based"] is None:
                trace_out[did]["final_rank_1based"] = rank + 1


def two_stage_search(
    retriever,
    question: str,
    intents: list[str],
    extractors_for_intent: dict,
    ministry: str | None = None,
    stage1_k: int = 100,
    top_docs: int = 8,
    return_k: int = 5,
    enable_doctype_weight: bool = True,
    debug_doctype_weight: bool = False,
    trace_expected_labels: list[str] | None = None,
    trace_out: dict | None = None,
    trace_meta: dict | None = None,
) -> list[dict[str, Any]]:
    """
    trace_expected_labels: list of expected doc labels to trace.
    trace_out: dict keyed by matched_doc_id; function mutates in-place.
    trace_meta: dict to receive {"route": ..., "top_returned": {...}}
    """

    # Stage 1
    stage1 = retriever.search(question, top_k=stage1_k, ministry=ministry)

    # Trace stage 1: record each matched candidate separately
    if trace_expected_labels and trace_out is not None:
        for rank, c in enumerate(stage1):
            did = c["doc_id"]
            matched_labels = _find_matched_candidates(
                trace_expected_labels, did)
            if matched_labels:
                _ensure_trace_entry(trace_out, did, matched_labels)
                tr = trace_out[did]
                if tr["stage1_best_rank_1based"] is None:
                    tr["stage1_best_rank_1based"] = rank + 1
                    tr["stage1_best_rrf"] = round(c["rrf_score"], 5)
                tr["stage1_clauses_hit"] += 1

    # OOS gate
    if _is_out_of_scope(question, intents, stage1):
        final = _out_of_scope_response()
        if trace_meta is not None:
            trace_meta["route"] = "oos"
            trace_meta["top_returned"] = None
        _finalize_trace(trace_out, final, "oos")
        return final

    ranked_docs = _group_by_document(stage1, query=question)

    # Trace ranked_docs
    if trace_expected_labels and trace_out is not None:
        for rank, (did, score) in enumerate(ranked_docs):
            if did in trace_out:
                tr = trace_out[did]
                if tr["ranked_doc_rank_1based"] is None:
                    tr["ranked_doc_rank_1based"] = rank + 1
                    tr["ranked_doc_score"] = round(score, 5)

    # Doc-type weighting (always record applied_weight, even when disabled)
    if enable_doctype_weight:
        ranked_docs, _doctype_trace = _apply_doctype_weights(
            ranked_docs, retriever, debug=debug_doctype_weight,
        )
        if debug_doctype_weight and _doctype_trace:
            print(f"  [doctype-trace] Q={question[:60]}")
            for t in _doctype_trace:
                arrow = "→" if t["pre_rank"] != t["post_rank"] else " "
                print(f"    rank {t['pre_rank']:>2} {arrow} {t['post_rank']:>2}  "
                      f"w={t['weight']:.2f}  "
                      f"{t['canonical']:<12}  {t['doc_id'][:50]}")

    # Trace post-doctype rank and record applied_weight
    if trace_expected_labels and trace_out is not None:
        for rank, (did, score) in enumerate(ranked_docs):
            if did in trace_out:
                tr = trace_out[did]
                if tr["doctype_rank_1based"] is None:
                    tr["doctype_rank_1based"] = rank + 1
                    tr["doctype_score"] = round(score, 5)
                    if enable_doctype_weight:
                        try:
                            r = retriever.collection.get(
                                where={"doc_id": did}, limit=1,
                                include=["metadatas"],
                            )
                            raw = (r["metadatas"][0].get("doc_type", "")
                                   if r["metadatas"] else "")
                            canon = _normalize_doc_type(raw) if raw else None
                            tr["raw_doc_type"] = raw or "(MISSING)"
                            tr["canonical_doc_type"] = canon or "(unmapped)"
                            tr["applied_weight"] = (
                                DOC_TYPE_WEIGHT.get(canon, 1.0)
                                if canon else 1.0
                            )
                        except Exception:
                            tr["applied_weight"] = 1.0
                    else:
                        tr["applied_weight"] = 1.0

    # Stage 1.5
    if intents:
        coverage_scores = []
        coverage_by_doc = {}
        for doc_id, rrf_score in ranked_docs[:15]:
            coverage = _intent_coverage(retriever, doc_id, intents,
                                        extractors_for_intent)
            combined = 0.6 * coverage + 0.4 * (rrf_score * 100)
            coverage_by_doc[doc_id] = (coverage, combined)
            if coverage > 0:
                coverage_scores.append((combined, doc_id))

        if trace_expected_labels and trace_out is not None:
            for did, (cov, comb) in coverage_by_doc.items():
                if did in trace_out:
                    tr = trace_out[did]
                    if tr["coverage_count"] is None:
                        tr["coverage_count"] = cov
                        tr["coverage_combined"] = round(comb, 5)

        if coverage_scores:
            coverage_scores.sort(reverse=True)
            top_doc_ids = [d for _, d in coverage_scores[:top_docs]]
        else:
            final = _low_confidence_fallback(stage1, return_k)
            if trace_meta is not None:
                trace_meta["route"] = "no_coverage"
                trace_meta["top_returned"] = _summarize_top(
                    final, question, intents, extractors_for_intent, stage1)
            _finalize_trace(trace_out, final, "no_coverage")
            return final
    else:
        final = _low_confidence_fallback(stage1, return_k)
        if trace_meta is not None:
            trace_meta["route"] = "no_intent"
            trace_meta["top_returned"] = _summarize_top(
                final, question, intents, extractors_for_intent, stage1)
        _finalize_trace(trace_out, final, "no_intent")
        return final

    if trace_expected_labels and trace_out is not None:
        for rank, did in enumerate(top_doc_ids):
            if did in trace_out:
                tr = trace_out[did]
                tr["in_top_docs"] = True
                tr["top_docs_rank_1based"] = rank + 1

    # Stage 2
    all_clauses = []
    for doc_id in top_doc_ids:
        got = retriever.collection.get(
            where={"doc_id": doc_id},
            include=["documents", "metadatas"],
        )
        for cid, text, meta in zip(got["ids"], got["documents"],
                                   got["metadatas"]):
            all_clauses.append({
                "id": cid, "text": text, "doc_id": doc_id,
                "page": meta.get("page_number", 0),
                "ministry": meta.get("ministry", ""),
                "bbox": meta.get("bbox", ""),
                "source_url": meta.get("source_url", ""),
            })

    rrf_by_clause = {c["id"]: c["rrf_score"] for c in stage1}
    scored = []
    best_clause_by_doc: dict[str, dict] = {}

    for c in all_clauses:
        rrf = rrf_by_clause.get(c["id"], 0.0)
        score, extracted, components = _score_clause_with_components(
            c["text"], question, intents, extractors_for_intent, rrf)

        if c["doc_id"] in trace_out if trace_out is not None else False:
            existing = best_clause_by_doc.get(c["doc_id"])
            if existing is None or score > existing["score"]:
                best_clause_by_doc[c["doc_id"]] = {
                    "clause_id": c["id"],
                    "score": round(score, 4),
                    "components": components,
                }

        if not extracted and rrf < 0.01:
            continue
        c["score"] = score
        c["extracted"] = extracted
        if extracted:
            max_conf = max(e["confidence"] for e in extracted.values())
            c["confidence_tier"] = _tier_for_confidence(max_conf)
        else:
            c["confidence_tier"] = "medium"
        scored.append(c)

    if trace_expected_labels and trace_out is not None:
        for did, bc in best_clause_by_doc.items():
            if did in trace_out:
                trace_out[did]["stage2_best_clause"] = bc

    if not scored:
        final = _low_confidence_fallback(stage1, return_k)
        if trace_meta is not None:
            trace_meta["route"] = "no_scored"
            trace_meta["top_returned"] = _summarize_top(
                final, question, intents, extractors_for_intent, stage1)
        _finalize_trace(trace_out, final, "no_scored")
        return final

    scored.sort(key=lambda x: x["score"], reverse=True)
    final = scored[:return_k]

    if trace_meta is not None:
        trace_meta["route"] = "normal"
        trace_meta["top_returned"] = _summarize_top(
            final, question, intents, extractors_for_intent, stage1)
    _finalize_trace(trace_out, final, "normal")
    return final


def _summarize_top(final_results, question, intents, extractors_for_intent,
                   stage1):
    """Return {clause_id, doc_id, score, components} for the top returned
    clause, for trace comparison with expected docs' best clauses."""
    if not final_results:
        return None
    top = final_results[0]
    rrf_by_clause = {c["id"]: c["rrf_score"] for c in stage1}
    rrf = rrf_by_clause.get(top.get("id", ""), 0.0)
    text = top.get("text", "") or ""
    _, _, components = _score_clause_with_components(
        text, question, intents, extractors_for_intent, rrf)
    return {
        "clause_id": top.get("id", ""),
        "doc_id": top.get("doc_id", ""),
        "score": round(top.get("score", top.get("rrf_score", 0.0)), 4),
        "confidence_tier": top.get("confidence_tier", ""),
        "components": components,
    }