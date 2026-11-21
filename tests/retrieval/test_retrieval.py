"""Run the two-stage retriever against hand-written test questions.

CLI flags:
  --disable-doctype-weight   skip the doc-type weighting
  --debug-doctype-weight     print per-query doc-type weighting trace
  --trace-expected           write per-expected-doc JSON trace, auto-named
                             trace_expected_baseline.json or
                             trace_expected_weighted.json based on arm
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

from unmochon_live.retrieval.hybrid import HybridRetriever  # noqa: E402
from unmochon_live.retrieval.intent import detect_intents  # noqa: E402
from unmochon_live.retrieval.extractors import EXTRACTORS_FOR_INTENT  # noqa: E402
from unmochon_live.retrieval.two_stage import two_stage_search  # noqa: E402

QUESTIONS_PATH = PROJECT_ROOT / "data" / "benchmark" / "test_questions.json"
REPORT_PATH = PROJECT_ROOT / "data" / "benchmark" / "test_retrieval_report.json"


def _load_ag_alias_map() -> dict[str, str]:
    try:
        df = pd.read_excel(
            PROJECT_ROOT / "data" / "Agriculture_Policies_Metadata.xlsx",
            sheet_name="Metadata",
        )
    except Exception as e:
        print(f"  WARN: couldn't load AG alias map: {e}")
        return {}
    m: dict[str, str] = {}
    for _, row in df.iterrows():
        renamed = str(row.get("doc id") or "").strip().lower().replace(".pdf", "")
        bengali = str(row.get("pdf name") or "").strip().lower().replace(".pdf", "")
        if renamed and bengali:
            m[renamed] = bengali
    return m


_AG_ALIAS = _load_ag_alias_map()


def _expected_in_doc(expected: list[str], doc_id: str) -> bool:
    if not doc_id:
        return False
    doc_lower = doc_id.lower()
    for e in expected:
        key = e.lower().replace(".pdf", "").strip()
        if not key:
            continue
        if key in doc_lower or doc_lower in key:
            return True
        alias = _AG_ALIAS.get(key)
        if alias and (alias in doc_lower or doc_lower in alias):
            return True
    return False


def _hit_at_k(hits: list[dict], expected: list[str], k: int) -> bool:
    for h in hits[:k]:
        if _expected_in_doc(expected, h.get("doc_id", "")):
            return True
    return False


def _build_trace_expected_labels(expected: list[str]) -> list[str]:
    """Expand each expected label with its AG alias (if any)."""
    out = []
    for e in expected:
        out.append(e)
        key = e.lower().replace(".pdf", "").strip()
        alias = _AG_ALIAS.get(key)
        if alias:
            out.append(alias)
    # Dedupe preserving order
    seen = set()
    deduped = []
    for e in out:
        k = e.lower()
        if k not in seen:
            seen.add(k)
            deduped.append(e)
    return deduped


def run(args):
    arm = "baseline" if args.disable_doctype_weight else "weighted"
    trace_path = (PROJECT_ROOT / "data" / "benchmark" /
                  f"trace_expected_{arm}.json")

    data = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))
    questions = data["questions"]
    print(f"Loaded {len(questions)} test questions")
    print(f"arm: {arm}")
    print(f"doctype_debug:  {'ON' if args.debug_doctype_weight else 'off'}")
    print(f"trace_expected: {'ON' if args.trace_expected else 'off'}")
    print()

    print("Loading retriever ...")
    r = HybridRetriever()
    print()

    results = []
    full_trace = {}
    totals = {"n": 0, "n_with_expected": 0,
              "hit1": 0, "hit3": 0, "hit5": 0,
              "oos": 0, "no_intent": 0, "low_tier": 0}

    for q in questions:
        qid = q["id"]
        bn = q["bn"]
        ministry = q.get("ministry")
        expected = q.get("expected_docs", []) or []

        intents = detect_intents(bn)

        trace_labels = None
        q_trace_out = None
        trace_meta = None
        if args.trace_expected and expected:
            trace_labels = _build_trace_expected_labels(expected)
            q_trace_out = {}
            trace_meta = {}

        hits = two_stage_search(
            r, bn, intents, EXTRACTORS_FOR_INTENT,
            ministry=ministry, stage1_k=100, top_docs=8, return_k=5,
            enable_doctype_weight=not args.disable_doctype_weight,
            debug_doctype_weight=args.debug_doctype_weight,
            trace_expected_labels=trace_labels,
            trace_out=q_trace_out,
            trace_meta=trace_meta,
        )

        if args.trace_expected and expected:
            full_trace[str(qid)] = {
                "question_bn": bn,
                "ministry": ministry,
                "intents": intents,
                "expected_docs": expected,
                "weight_enabled": not args.disable_doctype_weight,
                "route": trace_meta.get("route") if trace_meta else None,
                "top_returned": trace_meta.get("top_returned") if trace_meta else None,
                "traced_candidates": q_trace_out or {},
            }

        is_oos = len(hits) == 1 and hits[0].get("confidence_tier") == "out_of_scope"
        is_low = all(h.get("confidence_tier") == "low" for h in hits) if hits else False
        no_intent = not intents

        totals["n"] += 1
        if is_oos:
            totals["oos"] += 1
        if no_intent:
            totals["no_intent"] += 1
        if is_low and not is_oos:
            totals["low_tier"] += 1

        h1 = h3 = h5 = None
        if expected:
            totals["n_with_expected"] += 1
            h1 = _hit_at_k(hits, expected, 1)
            h3 = _hit_at_k(hits, expected, 3)
            h5 = _hit_at_k(hits, expected, 5)
            totals["hit1"] += int(h1)
            totals["hit3"] += int(h3)
            totals["hit5"] += int(h5)

        print(f"Q{qid} [{ministry or 'ANY'}] {bn[:80]}")
        print(f"  intents: {intents or '(none)'}")
        if is_oos:
            print(f"  -> OUT_OF_SCOPE")
        else:
            print(f"  returned: {len(hits)} hits")
            for i, h in enumerate(hits[:3], 1):
                mark = ""
                if expected and _expected_in_doc(expected, h.get("doc_id", "")):
                    mark = "  <-"
                print(f"  [{i}] tier={h.get('confidence_tier','?'):<8} "
                      f"{h.get('doc_id','')[:60]}{mark}")
        if expected:
            print(f"  expected: {expected[0][:70]}")
            print(f"  hit@1={h1}  hit@3={h3}  hit@5={h5}")
        print()

        results.append({
            "id": qid, "question_bn": bn, "ministry": ministry,
            "intents": intents, "num_hits": len(hits),
            "top_doc_ids": [h.get("doc_id", "") for h in hits[:5]],
            "top_tiers": [h.get("confidence_tier", "") for h in hits[:5]],
            "expected_docs": expected,
            "hit_at_1": h1, "hit_at_3": h3, "hit_at_5": h5,
            "is_oos": is_oos, "is_low": is_low, "no_intent": no_intent,
        })

    print("=" * 70)
    print("SUMMARY")
    print("=" * 70)
    n = totals["n"]
    e = totals["n_with_expected"]
    print(f"arm: {arm}")
    print(f"Total questions:         {n}")
    print(f"With expected docs:      {e}")
    print(f"OOS responses:           {totals['oos']}/{n}")
    print(f"No intent detected:      {totals['no_intent']}/{n}")
    print(f"All-low-confidence:      {totals['low_tier']}/{n}")
    if e:
        print(f"Hit@1:                   {totals['hit1']}/{e} ({totals['hit1']/e*100:.1f}%)")
        print(f"Hit@3:                   {totals['hit3']}/{e} ({totals['hit3']/e*100:.1f}%)")
        print(f"Hit@5:                   {totals['hit5']}/{e} ({totals['hit5']/e*100:.1f}%)")

    REPORT_PATH.write_text(
        json.dumps({"summary": totals, "results": results},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\nReport: {REPORT_PATH}")

    if args.trace_expected:
        trace_path.write_text(
            json.dumps(full_trace, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"Trace:  {trace_path}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--disable-doctype-weight", action="store_true")
    p.add_argument("--debug-doctype-weight", action="store_true")
    p.add_argument("--trace-expected", action="store_true",
                   help="write per-expected-doc JSON trace")
    args = p.parse_args()
    run(args)