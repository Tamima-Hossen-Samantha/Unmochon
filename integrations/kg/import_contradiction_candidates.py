"""Import seed contradiction pairs as CANDIDATES, not live contradicts edges.

Writes a sidecar JSON at data/govkg/contradiction_candidates.json with:
  - one record per seed pair_id
  - resolution status for both docs (exact / alias / ambiguous / missing)
  - edge NOT added to the live graph

PT-NLI requires temporal-overlap verification (T condition) and
supersession check (¬U condition) before a document pair becomes a
live contradicts edge. The seed data has neither. This import stays
read-only on the graph.
"""
from __future__ import annotations
import json
import pickle
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
GOVKG_PKL = PROJECT_ROOT / "data" / "govkg" / "govkg.pkl"
SEED_JSON = PROJECT_ROOT / "data" / "benchmark" / "contradictions_seed.json"
OUT_JSON = PROJECT_ROOT / "data" / "govkg" / "contradiction_candidates.json"

from integrations.kg.schema import DOCUMENT, nid


def normalize_doc_key(raw: str) -> str:
    if not raw:
        return ""
    s = raw.strip()
    if s.lower().endswith(".pdf"):
        s = s[:-4]
    return s.lower()


# Manual alias map for known-typo'd seed doc_ids.
# Add entries here as unresolved cases are investigated.
EXPLICIT_ALIASES = {
    # SW_012-SW_016: corpus has typo 'SocialmMin' (lowercase m) — not the seed
    "socialmin_widow_2013_00_policy_v1":
        "SocialmMin_Widow_2013_00_Policy_v1",

    # AG_001-AG_007: fertilizer dealer policies indexed under Bengali titles
    "agri_fertilizerdealerpolicy_2009_08_policy_v1.pdf":
        "সার ডিলার নিয়োগ ও সার বিতরণ সংক্রান্ত সমন্বিত নীতিমালা-২০০৯",
    "agri_fertilizerdealerpolicy_2009_08_policy_v1":
        "সার ডিলার নিয়োগ ও সার বিতরণ সংক্রান্ত সমন্বিত নীতিমালা-২০০৯",
    "agri_fertilizerdealerpolicy_2025_11_policy_v1.pdf":
        "সার ডিলার নিয়োগ ও সার বিতরণ সংক্রান্ত সমন্বিত নীতিমালা-২০২৫",
    "agri_fertilizerdealerpolicy_2025_11_policy_v1":
        "সার ডিলার নিয়োগ ও সার বিতরণ সংক্রান্ত সমন্বিত নীতিমালা-২০২৫",

    # SW_006-SW_007: OAA October 2025 circular (missing underscore in seed)
    "socialmin_oldageall2025_10_circular_v1":
        "SocialMin_OldAgeAll2025_10_Circular_v1",

    # SW_017: not a real source — placeholder in seed, map to None to skip
    "offcial webpage": None,
}


def resolve_document(g, raw_doc_id: str):
    """Return (node_id, resolution_kind, matched_doc_id). Resolution kinds:
      'exact'       - direct nid() match
      'alias'       - via EXPLICIT_ALIASES
      'case_strip'  - matched after .pdf/.pdF strip and casefold
      'ambiguous'   - multiple nodes substring-match; flagged for review
      'missing'     - no match
    """
    if not raw_doc_id:
        return None, "missing", None
    key = normalize_doc_key(raw_doc_id)

    # Exact
    exact_node = nid(DOCUMENT, raw_doc_id)
    if g.has_node(exact_node):
        return exact_node, "exact", raw_doc_id

    stripped = raw_doc_id
    for suffix in (".pdf", ".pdF", ".PDF"):
        if stripped.lower().endswith(suffix.lower()):
            stripped = stripped[:-len(suffix)]
    exact_stripped = nid(DOCUMENT, stripped)
    if g.has_node(exact_stripped):
        return exact_stripped, "exact", stripped

    # Explicit alias
    if key in EXPLICIT_ALIASES:
        alias = EXPLICIT_ALIASES[key]
        if alias is None:
            return None, "missing", None
        node = nid(DOCUMENT, alias)
        if g.has_node(node):
            return node, "alias", alias

    # Case-insensitive exact (after normalization)
    prefix = f"{DOCUMENT}:"
    case_match = None
    substring_matches = []
    for node in g.nodes():
        if not node.startswith(prefix):
            continue
        cand_id = node[len(prefix):]
        cand_key = normalize_doc_key(cand_id)
        if cand_key == key:
            case_match = (node, cand_id)
            break
        # Collect substring candidates but DON'T auto-accept
        if min(len(key), len(cand_key)) >= 25:
            if key in cand_key or cand_key in key:
                substring_matches.append((node, cand_id))
    if case_match:
        return case_match[0], "case_strip", case_match[1]
    if substring_matches:
        return None, "ambiguous", [m[1] for m in substring_matches]
    return None, "missing", None


def main():
    print(f"Loading GovKG from {GOVKG_PKL} ...")
    with open(GOVKG_PKL, "rb") as f:
        g = pickle.load(f)
    print(f"  nodes: {g.number_of_nodes()}, edges: {g.number_of_edges()}")

    print(f"Loading seed pairs from {SEED_JSON} ...")
    seed = json.loads(SEED_JSON.read_text(encoding="utf-8"))
    pairs = seed["pairs"]
    print(f"  {len(pairs)} seed pairs\n")

    candidates = []
    status_counter = Counter()
    for pair in pairs:
        old_node, old_kind, old_match = resolve_document(
            g, pair.get("old_doc", ""))
        new_node, new_kind, new_match = resolve_document(
            g, pair.get("new_doc", ""))

        both_resolved = (old_node is not None and new_node is not None)
        overall_status = (
            "resolved" if both_resolved and
            old_kind in ("exact", "alias", "case_strip") and
            new_kind in ("exact", "alias", "case_strip")
            else "needs_review"
        )
        status_counter[overall_status] += 1

        candidates.append({
            "pair_id": pair.get("pair_id"),
            "ministry": pair.get("ministry"),
            "category": pair.get("category"),
            "contradicting_rule": pair.get("contradicting_rule"),
            "older_value": pair.get("older_value"),
            "newer_value": pair.get("newer_value"),
            "label": pair.get("label"),
            "source": pair.get("source"),
            "annotator_1": pair.get("annotator_1"),
            "annotator_2": pair.get("annotator_2"),
            "old_doc_raw": pair.get("old_doc"),
            "new_doc_raw": pair.get("new_doc"),
            "old_doc_resolution": {
                "kind": old_kind,
                "matched": old_match,
                "node": old_node,
            },
            "new_doc_resolution": {
                "kind": new_kind,
                "matched": new_match,
                "node": new_node,
            },
            "status": overall_status,
            "needs": {
                "clause_pair_identification": True,
                "temporal_overlap_check": True,
                "supersession_check": True,
                "second_annotator": not pair.get("annotator_2"),
            },
        })

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT_JSON.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({
            "summary": {
                "total_pairs": len(pairs),
                "status": dict(status_counter),
            },
            "candidates": candidates,
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(OUT_JSON)

    print(f"Written: {OUT_JSON}")
    print(f"\nResolution summary:")
    for k, v in status_counter.most_common():
        print(f"  {v:3d}  {k}")
    print(f"\nGraph was NOT modified. No contradicts edges added.")
    print(f"\nNext step: verify needs_review rows, then run a separate")
    print(f"clause-pair verification pass before any live contradicts edge.")


if __name__ == "__main__":
    main()