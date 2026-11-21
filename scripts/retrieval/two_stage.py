"""Two-stage retrieval with layered out-of-scope detection.

Stage 1   broad hybrid retrieval (BM25 + dense + RRF) in hybrid.py
Stage 1a  out-of-scope guard (3 checks: score, vocab overlap, keywords)
Stage 1.5 intent-aware doc filter (doc grouping + coverage + score)
Stage 2   within the top docs, extract answers and rank clauses

Architecture changes from v1 (per 3-AI schema review):
  - Document aggregation uses max(RRF)*0.7 + mean(RRF)*0.3 instead of
    sum(RRF). Sum rewarded long annual reports with many marginal
    mentions over specific policy docs with one strong clause.
  - Filename boost scaled down from +1.0 to +0.02 so it tweaks, not
    dominates, the RRF signal.
  - Intent coverage uses calibrated weights (0.6 * coverage + 0.4 *
    rrf*100) instead of coverage * 1000, so a single false extractor
    fire no longer outranks every retrieval signal.
  - top_docs default raised from 3 to 8. Cross-ministry questions by
    definition need evidence from multiple docs; top-3 permanently
    killed those answers.
  - Clause scoring blends in the Stage 1 semantic signal so no-extractor
    queries still rank by meaning, not just bag-of-words overlap.
"""

from __future__ import annotations

from typing import Any

# Out-of-scope thresholds
OUT_OF_SCOPE_SCORE_MIN = 0.015     # top RRF must exceed this
OUT_OF_SCOPE_VOCAB_MIN = 0.05      # >=5% query tokens in top-3 clauses
OUT_OF_SCOPE_MIN_QTOK_LEN = 3      # ignore short function words

# Domain vocabulary. Query must contain at least one meaningful domain
# word OR fire an intent to be considered in-scope.
DOMAIN_KEYWORDS = {
    # Social Welfare
    "বয়স্ক", "বিধবা", "প্রতিবন্ধী", "চা-শ্রমিক", "চা শ্রমিক",
    "বেদে", "দলিত", "হরিজন", "ভাতা", "সমাজকল্যাণ",
    "পিতা-মাতা", "পরিচর্যা", "প্রার্থী",
    "widow", "old age", "disability", "tea worker", "allowance",
    "bede", "dalit", "harijan",
    # Agriculture
    "সার", "বীজ", "কৃষি", "কৃষক", "ডিলার", "উৎপাদনকারী",
    "নিবন্ধন", "লাইসেন্স", "কাগজপত্র",
    "fertilizer", "seed", "agriculture", "dealer", "farmer",
    "producer", "documents",
    # Disaster Management
    "দুর্যোগ", "ত্রাণ", "শিশুখাদ্য", "শিশু খাদ্য", "কমিটি",
    "শুকনা খাবার", "বরাদ্দ", "কমিটি গঠন",
    "disaster", "relief", "allocation", "baby food",
    # Generic policy vocab
    "নীতিমালা", "যোগ্যতা", "শর্ত", "আবেদন", "বয়স", "আয়সীমা",
    "policy", "eligibility", "criteria", "age", "income",
}


# -----------------------------------------------------------
# Stage 1.5 helpers
# -----------------------------------------------------------
def _group_by_document(candidates, query=""):
    """Aggregate RRF per doc_id using max (not sum) + filename boost.

    Why max over sum: sum rewards documents with many marginal mentions -
    a 20-mention annual report beats a 1-mention specific policy clause.
    Max picks the strongest single clause from each doc, matching 'is
    there ANY relevant clause here' which is what we actually want.

    Blend: 0.7 * max + 0.3 * mean - keeps max dominant but lets docs
    with multiple decent hits slightly edge out docs with just one
    lucky hit.
    """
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
                    # Boost is additive on top of RRF (0.01-0.05 range).
                    # Was 1.0 which swamped RRF; scaled to match.
                    doc_scores[doc_id] += 0.02

    return sorted(doc_scores.items(),
                  key=lambda x: (x[1], len(doc_hits_scores[x[0]])),
                  reverse=True)


def _intent_coverage(retriever, doc_id, intents, extractors_for_intent):
    """How many of the requested intents can be extracted from any
    clause in this document."""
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


# -----------------------------------------------------------
# Stage 2 helpers
# -----------------------------------------------------------
def _score_clause(clause_text, question, intents, extractors_for_intent,
                  stage1_rrf: float = 0.0):
    """Score a clause by extractor confidence + semantic signal + overlap.

    stage1_rrf keeps the semantic signal from Stage 1 alive. Without it,
    when no extractor fires we fall back to bag-of-words - throwing away
    half the pipeline's work.

    Extractor-matched clauses score higher than semantic-only clauses by
    design (1.0 max_conf vs 0.5 semantic cap).
    """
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
    # Rescale RRF to roughly 0-1 range (RRF is typically 0.01-0.05)
    semantic = min(stage1_rrf * 50, 1.0)

    if extracted:
        max_conf = max(e["confidence"] for e in extracted.values())
        return (1.0 * max_conf + 0.3 * semantic + 0.2 * overlap), extracted
    # No extractor fired - fall back to semantic + overlap only.
    # Score is capped lower so extractor-matched clauses rank above.
    return (0.5 * semantic + 0.2 * overlap), {}


def _tier_for_confidence(max_conf):
    if max_conf >= 0.7:
        return "high"
    if max_conf >= 0.5:
        return "medium"
    return "medium"


# -----------------------------------------------------------
# Fallback responses
# -----------------------------------------------------------
def _low_confidence_fallback(stage1_results, return_k):
    return [{
        "id":              c["id"],
        "text":            c["text"],
        "doc_id":          c["doc_id"],
        "page":            c["page"],
        "ministry":        c["ministry"],
        "bbox":            c["bbox"],
        "score":           c["rrf_score"],
        "extracted":       {},
        "confidence_tier": "low",
        "note":            "মূল লেখা দেখুন / See original source",
    } for c in stage1_results[:return_k]]


def _out_of_scope_response():
    return [{
        "id":              "out_of_scope",
        "text":            "",
        "doc_id":          "",
        "page":            0,
        "ministry":        "",
        "bbox":            "",
        "score":           0.0,
        "extracted":       {},
        "confidence_tier": "out_of_scope",
        "note":            (
            "আপনার প্রশ্নটি আমাদের কর্পাসের সাথে সম্পর্কিত নয় বলে মনে "
            "হচ্ছে। আমরা সামাজিক কল্যাণ, কৃষি, এবং দুর্যোগ ব্যবস্থাপনা "
            "মন্ত্রণালয়ের নীতিমালা সংক্রান্ত প্রশ্নের উত্তর দিতে পারি।"
        ),
    }]


def _is_out_of_scope(question, intents, stage1_results):
    """Three-check gate. Query is out-of-scope unless ALL three pass."""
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


# -----------------------------------------------------------
# Public API
# -----------------------------------------------------------
def two_stage_search(
    retriever,
    question: str,
    intents: list[str],
    extractors_for_intent: dict,
    ministry: str | None = None,
    stage1_k: int = 100,
    top_docs: int = 8,       # was 3 - too aggressive for cross-ministry
    return_k: int = 5,
) -> list[dict[str, Any]]:
    """Full two-stage pipeline with layered OOS detection.

    retriever              a HybridRetriever instance
    question               Bengali-normalized query
    intents                list from intent.detect_intents(question)
    extractors_for_intent  the EXTRACTORS_FOR_INTENT registry
    ministry               optional ministry filter
    top_docs               how many docs survive Stage 1.5 (default 8)
    """

    # Stage 1
    stage1 = retriever.search(question, top_k=stage1_k, ministry=ministry)

    # OOS gate
    if _is_out_of_scope(question, intents, stage1):
        return _out_of_scope_response()

    ranked_docs = _group_by_document(stage1, query=question)

    # Stage 1.5: intent-aware doc filter
    if intents:
        coverage_scores: list[tuple[float, str]] = []
        for doc_id, rrf_score in ranked_docs[:15]:   # consider 15 not 10
            coverage = _intent_coverage(retriever, doc_id, intents,
                                        extractors_for_intent)
            if coverage > 0:
                # Calibrated weights. Coverage is 0-N (number of intents
                # with an extractor hit); RRF score is 0.01-0.1 range.
                # Old formula (coverage * 1000) made ANY extractor hit
                # dominate everything - a false-positive extractor beat
                # a document with strong retrieval evidence.
                combined = 0.6 * coverage + 0.4 * (rrf_score * 100)
                coverage_scores.append((combined, doc_id))

        if coverage_scores:
            coverage_scores.sort(reverse=True)
            top_doc_ids = [d for _, d in coverage_scores[:top_docs]]
        else:
            return _low_confidence_fallback(stage1, return_k)
    else:
        return _low_confidence_fallback(stage1, return_k)

    # Stage 2: expand - pull EVERY clause in each top doc
    all_clauses = []
    for doc_id in top_doc_ids:
        got = retriever.collection.get(
            where={"doc_id": doc_id},
            include=["documents", "metadatas"],
        )
        for cid, text, meta in zip(got["ids"], got["documents"],
                                   got["metadatas"]):
            all_clauses.append({
                "id":       cid,
                "text":     text,
                "doc_id":   doc_id,
                "page":     meta.get("page_number", 0),
                "ministry": meta.get("ministry", ""),
                "bbox":     meta.get("bbox", ""),
                "source_url": meta.get("source_url", ""),
            })

    # Stage 2: extractor + semantic scoring
    # Map clause_id -> Stage 1 RRF for the semantic signal fallback
    rrf_by_clause = {c["id"]: c["rrf_score"] for c in stage1}

    scored = []
    for c in all_clauses:
        rrf = rrf_by_clause.get(c["id"], 0.0)
        score, extracted = _score_clause(c["text"], question, intents,
                                         extractors_for_intent,
                                         stage1_rrf=rrf)
        # Keep clauses with EITHER an extractor hit OR a meaningful
        # semantic match. Old code dropped all no-extractor clauses -
        # that lost the right answer when it wasn't extractor-shaped.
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

    if not scored:
        return _low_confidence_fallback(stage1, return_k)

    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:return_k]