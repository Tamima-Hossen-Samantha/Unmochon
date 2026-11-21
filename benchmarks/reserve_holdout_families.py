"""Reserve the held-out document families — v2.

Canonical document family resolution. Explicit assignments take precedence.
Prefix-based fallback for conventional names. Unresolved doc_ids go to
quarantine, printed for review, assigned to neither dev nor holdout.

OAA + Fertilizer families are pinned to dev (Saturday candidate experiment).
SW_MULTI_2025_10_Circular_v2 is explicitly pinned to the SW FY2025-26 intake
family (which belongs to the dev-pinned set) so it cannot leak into holdout.

Asserts document-ID and family-ID disjointness between dev and holdout before
writing. Binds the split to the snapshot fingerprint. Refuses to overwrite
an existing split file.

Usage:
  python reserve_holdout_families.py              # dry run, prints proposal
  python reserve_holdout_families.py --commit     # writes holdout_split_v1.json
"""
from pathlib import Path
import argparse
import json
import random
import sys
from collections import defaultdict
from datetime import datetime

import chromadb

CHROMA_PATH_DEFAULT = r"C:\unmochon_cache\chromedb_v3"
COLLECTION_DEFAULT = "unmochon_clauses"
SNAPSHOT_PATH_DEFAULT = r"data\benchmark\frozen_snapshot_v3.json"
OUTPUT_PATH_DEFAULT = r"data\benchmark\holdout_split_v1.json"

HOLDOUT_FRACTION = 0.20
RANDOM_SEED = 20261120

EXPLICIT_FAMILY_ASSIGNMENTS = {
    # OAA family (DEV, Saturday slice)
    "SocialMin_OldAgeAll_2013_00_Policy_v1.pdf": "SW_OAA",
    "SocialMin_OldAgeAll_2025_11_Webpage_v1.pdF": "SW_OAA",
    "SW_OAA_2014_02_Gazette_v1": "SW_OAA",

    # FY 2025-26 multi-program intake circular (DEV; covers OAA + Widow + Disability + education stipend)
    "SW_MULTI_2025_10_Circular_v1": "SW_FY2025_26_intake",
    "SW_MULTI_2025_10_Circular_v2": "SW_FY2025_26_intake",

    # AG Fertilizer Dealer policy — two editions, same family (DEV, Saturday slice)
    "সার ডিলার নিয়োগ ও সার বিতরণ সংক্রান্ত সমন্বিত নীতিমালা-২০০৯": "AG_Fertilizer_Dealer",
    "সার ডিলার নিয়োগ ও সার বিতরণ সংক্রান্ত সমন্বিত নীতিমালা-২০২৫": "AG_Fertilizer_Dealer",

    # AG Fertilizer Management Act 2006 — single-doc family, stays in DEV
    "013-057": "AG_Fertilizer_Management_Act_2006",

    # AG Fertilizer Control Order 1999 — HOLDOUT (compilation extract + standalone Bengali PDF, two editions)
    "058-070": "AG_Fertilizer_Control_Order_1999",
    "সার নিয়ন্ত্রন আদেশ ১৯৯৯": "AG_Fertilizer_Control_Order_1999",

    # AG Plant Quarantine Act 2011 — HOLDOUT (compilation extract + standalone Bangla version)
    "172-182": "AG_Plant_Quarantine_Act_2011",
    "উদ্ভিদ সংগনিরোধ আইন, ২০১১ (বাংলা ভার্সন)": "AG_Plant_Quarantine_Act_2011",
}

# Prefix-based fallback: (substring_in_lowercase_doc_id, family_name)
# First match wins. Checked after EXPLICIT_FAMILY_ASSIGNMENTS.
FAMILY_FROM_PREFIX = [
    ("socialmin_oldageall_", "SW_OAA"),
    ("socialmin_widow_", "SW_WA"),
    ("sw_oaa_", "SW_OAA"),
    ("sw_wa_", "SW_WA"),
    ("sw_old_widow_", "SW_WA"),
    ("sw_da_", "SW_DA"),
    ("sw_inst_", "SW_INST"),
    ("sw_rss_", "SW_RSS"),
    ("sw_multi_", "SW_MULTI"),
    ("dm_egpp-allocation_", "DM_EGPP"),
    # AG prefixes — update after inspecting actual AG doc_ids in output
]

# Family names (resolved) that must land in dev. Includes Saturday candidate slice.
PIN_TO_DEV_FAMILIES = {
    "SW_OAA",
    "SW_FY2025_26_intake",
    "AG_Fertilizer_Dealer",
}

# Family names that must land in holdout. Explicit choice for the first split:
# SW_DA for a clean SW family that hasn't been inspected; DM_EGPP for the only DM family present.
EXPLICIT_HOLDOUT_FAMILIES = {
    "DM_EGPP",                               # only DM family present
    "AG_Fertilizer_Control_Order_1999",      # AG holdout (2-doc family)
    "AG_Plant_Quarantine_Act_2011",          # AG holdout (2-doc family)
    "SW_WA",                                 # SW holdout (3 docs; SW_DA defensively excluded)
}
EXCLUDE_FROM_HOLDOUT_FAMILIES = {
    "SW_INST",  # SW_018 inspected during seed triage
    "SW_DA",    # SW_019/020 defensively excluded pending Samantha's confirmation
}


def resolve_family(doc_id: str) -> str | None:
    """Return family name, or None if unresolved."""
    if doc_id in EXPLICIT_FAMILY_ASSIGNMENTS:
        return EXPLICIT_FAMILY_ASSIGNMENTS[doc_id]
    low = doc_id.lower()
    for prefix, fam in FAMILY_FROM_PREFIX:
        if prefix in low:
            return fam
    return None


def die(msg: str, code: int = 2):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chroma", default=CHROMA_PATH_DEFAULT)
    ap.add_argument("--collection", default=COLLECTION_DEFAULT)
    ap.add_argument("--snapshot", default=SNAPSHOT_PATH_DEFAULT)
    ap.add_argument("--output", default=OUTPUT_PATH_DEFAULT)
    ap.add_argument("--commit", action="store_true", help="Actually write the split file. Default is dry-run.")
    args = ap.parse_args()

    snapshot_path = Path(args.snapshot)
    if not snapshot_path.exists():
        die(f"Snapshot not found: {snapshot_path}. Run freeze_v3_snapshot.py first.")
    with open(snapshot_path, "r", encoding="utf-8") as f:
        snapshot = json.load(f)
    snapshot_fingerprint = snapshot.get("snapshot_fingerprint")
    if not snapshot_fingerprint:
        die(f"Snapshot has no fingerprint: {snapshot_path}")

    output_path = Path(args.output)
    if output_path.exists() and args.commit:
        die(f"Split file already exists: {output_path}. Bump version (v2) or delete explicitly.")

    client = chromadb.PersistentClient(path=args.chroma)
    collection = client.get_collection(args.collection)
    all_rows = collection.get(include=["metadatas"])

    # Collect unique doc_ids
    doc_ids = sorted({m.get("doc_id") for m in all_rows["metadatas"] if m and m.get("doc_id")})

    # Resolve each doc_id to one family (or quarantine)
    resolved = {}  # doc_id -> family
    quarantine = []  # unresolved doc_ids
    for did in doc_ids:
        fam = resolve_family(did)
        if fam is None:
            quarantine.append(did)
        else:
            resolved[did] = fam

    # Group docs by family
    family_docs = defaultdict(set)
    for did, fam in resolved.items():
        family_docs[fam].add(did)

    all_families = sorted(family_docs.keys())

       # Split — explicit choices take precedence over random assignment
    pinned_dev = sorted(f for f in all_families if f in PIN_TO_DEV_FAMILIES)
    explicit_holdout = sorted(f for f in all_families if f in EXPLICIT_HOLDOUT_FAMILIES)
    excluded_from_holdout = sorted(f for f in all_families if f in EXCLUDE_FROM_HOLDOUT_FAMILIES)

    # Sanity: no family can be pinned to both sides
    both = set(pinned_dev) & set(explicit_holdout)
    if both:
        die(f"Families pinned to both dev and holdout: {sorted(both)}")

    # Remainder = everything not explicitly assigned
    remainder = sorted(
        f for f in all_families
        if f not in PIN_TO_DEV_FAMILIES
        and f not in EXPLICIT_HOLDOUT_FAMILIES
        and f not in EXCLUDE_FROM_HOLDOUT_FAMILIES
    )
    # Excluded-from-holdout families go directly to dev
    excluded_to_dev = sorted(excluded_from_holdout)

    rng = random.Random(RANDOM_SEED)
    shuffled = remainder.copy()
    rng.shuffle(shuffled)

    # With explicit holdout list, no random holdout needed. If list is empty, fall back to random.
    if explicit_holdout:
        holdout_families = sorted(explicit_holdout)
        dev_families_from_split = sorted(shuffled)  # all remainder goes to dev
    else:
        n_holdout = max(1, int(len(remainder) * HOLDOUT_FRACTION)) if remainder else 0
        holdout_families = sorted(shuffled[:n_holdout])
        dev_families_from_split = sorted(shuffled[n_holdout:])

    dev_families = sorted(set(pinned_dev) | set(dev_families_from_split) | set(excluded_to_dev))
    pinned_families = pinned_dev  # keep variable name used downstream

    # Compute doc ID sets
    dev_doc_ids = sorted({d for f in dev_families for d in family_docs[f]})
    holdout_doc_ids = sorted({d for f in holdout_families for d in family_docs[f]})

    # ---- Disjointness assertions ----
    doc_overlap = set(dev_doc_ids) & set(holdout_doc_ids)
    family_overlap = set(dev_families) & set(holdout_families)
    if doc_overlap:
        die(f"Doc IDs appear in both dev and holdout: {sorted(doc_overlap)[:10]} ({len(doc_overlap)} total)")
    if family_overlap:
        die(f"Families appear in both dev and holdout: {sorted(family_overlap)}")

    # ---- Report ----
    print(f"Snapshot fingerprint: {snapshot_fingerprint[:16]}...")
    print(f"Total unique doc_ids: {len(doc_ids)}")
    print(f"  Resolved to family: {len(resolved)}")
    print(f"  Quarantined (unresolved): {len(quarantine)}")
    print(f"\nFamilies: {len(all_families)} total")
    print(f"  Pinned to dev:  {len(pinned_families)} ({sum(len(family_docs[f]) for f in pinned_families)} docs)")
    print(f"  Holdout:        {len(holdout_families)} families, {len(holdout_doc_ids)} docs")
    print(f"  Dev total:      {len(dev_families)} families, {len(dev_doc_ids)} docs")

      # Explicit per-family partition table — every family printed with its assignment.
    partition_of = {}
    for f in all_families:
        if f in pinned_dev:
            partition_of[f] = "dev (pinned)"
        elif f in explicit_holdout:
            partition_of[f] = "holdout (explicit)"
        elif f in excluded_from_holdout:
            partition_of[f] = "dev (excluded from holdout)"
        elif f in holdout_families:
            partition_of[f] = "holdout (random)"
        elif f in dev_families_from_split:
            partition_of[f] = "dev (random)"
        else:
            partition_of[f] = "UNASSIGNED"

    print(f"\nAll {len(all_families)} resolved families with partition:")
    for f in all_families:
        p = partition_of[f]
        n = len(family_docs[f])
        print(f"  [{p:30}] {f:35} {n:4d} docs")

    # Reconciliation check
    counted_dev_families = sum(1 for p in partition_of.values() if p.startswith("dev"))
    counted_holdout_families = sum(1 for p in partition_of.values() if p.startswith("holdout"))
    counted_dev_docs = sum(len(family_docs[f]) for f, p in partition_of.items() if p.startswith("dev"))
    counted_holdout_docs = sum(len(family_docs[f]) for f, p in partition_of.items() if p.startswith("holdout"))
    print(f"\nReconciliation:")
    print(f"  Dev     : {counted_dev_families} families counted, {counted_dev_docs} docs | summary reports {len(dev_families)} families, {len(dev_doc_ids)} docs")
    print(f"  Holdout : {counted_holdout_families} families counted, {counted_holdout_docs} docs | summary reports {len(holdout_families)} families, {len(holdout_doc_ids)} docs")
    if counted_dev_families != len(dev_families) or counted_holdout_families != len(holdout_families):
        die("Reconciliation failed. Family-level counts don't match. Fix before --commit.")

    if quarantine:
        print(f"\nQuarantine (unresolved — neither dev nor holdout). First 30:")
        for d in quarantine[:30]:
            print(f"  - {d}")
        if len(quarantine) > 30:
            print(f"  ... and {len(quarantine) - 30} more")
        print(f"\nAdd explicit EXPLICIT_FAMILY_ASSIGNMENTS or FAMILY_FROM_PREFIX entries "
              f"for these before --commit.")

    # ---- Dry run vs commit ----
    if not args.commit:
        print(f"\n[DRY RUN] No file written. Re-run with --commit to write {output_path}.")
        if quarantine:
            print(f"[DRY RUN] {len(quarantine)} quarantined doc_ids will be EXCLUDED from both splits.")
        return

    split = {
        "version": "v1",
        "created": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "snapshot_fingerprint": snapshot_fingerprint,
        "random_seed": RANDOM_SEED,
        "holdout_fraction_target": HOLDOUT_FRACTION,
        "grouping": "canonical_document_family",
        "explicit_assignments": EXPLICIT_FAMILY_ASSIGNMENTS,
        "pin_to_dev_families": sorted(PIN_TO_DEV_FAMILIES),
        "explicit_holdout_families": sorted(EXPLICIT_HOLDOUT_FAMILIES),
        "exclude_from_holdout_families": sorted(EXCLUDE_FROM_HOLDOUT_FAMILIES),
        "counts": {
            "total_families": len(all_families),
            "pinned_families": len(pinned_families),
            "holdout_families": len(holdout_families),
            "dev_families": len(dev_families),
            "total_doc_ids_resolved": len(resolved),
            "quarantined_doc_ids": len(quarantine),
            "holdout_doc_ids": len(holdout_doc_ids),
            "dev_doc_ids": len(dev_doc_ids),
        },
                "dev_families": dev_families,
        "holdout_families": holdout_families,
        "dev_doc_ids": dev_doc_ids,
        "dev_pinned_doc_ids": sorted({d for f in pinned_dev for d in family_docs[f]}),  # ADD THIS
        "holdout_doc_ids": holdout_doc_ids,
        "quarantined_doc_ids": quarantine,
        "note": "FROZEN. Bound to snapshot_fingerprint. Do not overwrite without versioning.",
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(split, f, ensure_ascii=False, indent=2)
    print(f"\nSplit written to {output_path}")


if __name__ == "__main__":
    main()