"""Generate a draft rename_map.csv from current ChromaDB doc_ids.

Reviewer should open the output CSV in Excel, correct any wrong
suggestions, and approve or reject PRUNE rows. SJSQ signs off before
the actual migration script runs.
"""

import csv
import re
from pathlib import Path
from collections import Counter

import chromadb

CHROMA_DIR = "C:/unmochon_cache/chromedb_v3"
COLLECTION = "unmochon_clauses"
OUT_CSV = Path("G:/Capston/Unmochon/data/migration/rename_map_draft.csv")

# Patterns for one-time DM allocation memos that likely shouldn't be
# in a policy retrieval corpus. Flag for SJSQ to decide.
PRUNE_PATTERNS = [
    r"_Dry_Food_",
    r"_Baby_Food_",
    r"_GO_Food_",
    r"_Winter_Cloth_",
    r"_Winter_Clothকম্বল",
    r"_Tent_Alloc_",
    r"_GR_",
    r"_TR_Alloc_",
    r"_TR_~",
    r"_Sanction-Letter_",
    r"_Report-Submission_",
    r"_Purchase Plan_",
    r"_Procurement Plan",
    r"_Annual-Purchase_Plan_",
    r"_EGPP-Allocation_",
    r"_ISEC_Project_",
    r"_Disaster_Resistant_Housing_",
    r"_Various_Orders_",
    r"_Budget_Related_",
    r"_BIJOYEE Project_",
    r"_Dry Food",
]

# Ministry code prefixes we want to enforce
MINISTRY_CODE = {
    "Agriculture": "AG",
    "Social Welfare": "SW",
    "Disaster Management": "DM",
}


def is_already_clean(doc_id: str, ministry: str) -> bool:
    code = MINISTRY_CODE.get(ministry, "")
    # Starts with any ministry code and has _vX structure
    if re.match(rf"^(SW|AG|DM|SM|SOCIAL|SociaMin|SocialMin|Agri|HFW|LAND|PME)_", doc_id):
        return True
    return False


def is_prune_candidate(doc_id: str) -> bool:
    for pat in PRUNE_PATTERNS:
        if re.search(pat, doc_id, re.IGNORECASE):
            return True
    return False


def is_page_range_chunk(doc_id: str) -> bool:
    return bool(re.match(r"^\d{3}[-\s]\d{3}$", doc_id)) or doc_id in {
        "Cover_Contents_Preface", "000 Cover_Contents_Preface",
        "Monitoring", "A Hand book Mapping", "3008(5)",
    }


def suggest_name(old: str, ministry: str, clause_count: int) -> tuple[str, str]:
    """Returns (suggested_new_id, notes)."""
    code = MINISTRY_CODE.get(ministry, "UNKNOWN")

    # Check prune patterns FIRST — before clean check.
    # A DM allocation memo may have a DM_ prefix but is still a prune candidate.
    if is_prune_candidate(old):
        return "PRUNE_ALLOCATION_MEMO", "one-time admin memo — SJSQ decides prune vs keep"

    if is_already_clean(old, ministry):
        # Light cleanup: trim .pdf, trim spaces
        cleaned = old.strip()
        if cleaned.lower().endswith(".pdf"):
            cleaned = cleaned[:-4]
        if cleaned != old:
            return cleaned, "minor cleanup (trimmed suffix/spaces)"
        return old, "already clean"

    if is_page_range_chunk(old):
        return f"UNKNOWN_PageRangeChunk_{old.replace(' ', '_')}", "page-range chunk — identify source PDF before mapping"

    # Bengali-titled doc: generate placeholder for human to fill
    slug = re.sub(r"[^\w]", "_", old)[:60]
    return f"{code}_REVIEW_{slug}", "Bengali title — please provide English canonical name"


def main():
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)

    c = chromadb.PersistentClient(CHROMA_DIR)
    col = c.get_collection(COLLECTION)
    r = col.get(limit=20000)

    counts = Counter()
    ministries = {}
    for m in r["metadatas"]:
        did = m.get("doc_id", "")
        counts[did] += 1
        ministries[did] = m.get("ministry", "UNKNOWN")

    rows = []
    for old_id, count in counts.most_common():
        ministry = ministries.get(old_id, "UNKNOWN")
        new_id, notes = suggest_name(old_id, ministry, count)
        needs_review = "no" if notes == "already clean" else "yes"
        rows.append({
            "old_doc_id": old_id,
            "suggested_new_doc_id": new_id,
            "ministry": ministry,
            "clause_count": count,
            "needs_review": needs_review,
            "notes": notes,
        })

    with open(OUT_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    total = len(rows)
    review = sum(1 for r in rows if r["needs_review"] == "yes")
    prune = sum(1 for r in rows if r["suggested_new_doc_id"] == "PRUNE_ALLOCATION_MEMO")
    clean = total - review

    print(f"Wrote {OUT_CSV}")
    print(f"  Total doc_ids: {total}")
    print(f"  Already clean: {clean}")
    print(f"  Needs review:  {review}")
    print(f"    of which PRUNE candidates: {prune}")


if __name__ == "__main__":
    main()