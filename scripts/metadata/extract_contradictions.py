"""Pull hand-annotated contradiction pairs out of the ministry Excel
metadata files into a benchmark JSON the PT-NLI evaluator reads.

Excel schema (AG, SW): sheet "Contradiction" with columns
  pair id | doc name(old) | doc name new | contradicting rule
  | older value | newer value

Disaster Management's Excel has no separate Contradiction sheet - its
within-row "Contradiction" and "Changes" columns are per-doc notes,
not pair annotations, so DM contradictions will come from PT-NLI
mining rather than manual seeds. That's noted in the output log.

Output: data/benchmark/contradictions_seed.json, one record per pair.
Pair IDs are namespaced by ministry (SW_001, AG_001) so the full
250-pair benchmark can merge files from multiple sources without
collisions.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
OUT_PATH = PROJECT_ROOT / "data" / "benchmark" / "contradictions_seed.json"

SOURCES = [
    {
        "ministry": "Social Welfare",
        "prefix": "SW",
         "file": "Policies Metadata.xlsx",
        "sheet": "Contradiction",
    },
    {
        "ministry": "Agriculture",
        "prefix": "AG",
        "file": "Agriculture_Policies_Metadata.xlsx",
        "sheet": "Contradiction",
    },
]


def _clean(v):
    """Excel cells come back as nan, floats, numerics - normalize to
    stripped strings, empty for missing."""
    if v is None:
        return ""
    if isinstance(v, float) and pd.isna(v):
        return ""
    return str(v).strip()


def extract_source(spec: dict) -> list[dict]:
    path = DATA_DIR / spec["file"]
    if not path.exists():
        print(f"  MISSING: {path}")
        return []
    df = pd.read_excel(path, sheet_name=spec["sheet"])
    pairs = []
    for i, row in df.iterrows():
        old_doc = _clean(row.get("doc name(old)"))
        new_doc = _clean(row.get("doc name new"))
        rule = _clean(row.get("contradicting rule"))
        older_value = _clean(row.get("older value"))
        newer_value = _clean(row.get("newer value"))

        # Skip empty rows - Excel often has trailing blanks
        if not (old_doc and new_doc and rule):
            continue

        # Local pair id from the sheet, prefixed with ministry
        local_id = _clean(row.get("pair id")) or str(i + 1)
        try:
            local_num = int(float(local_id))
            pair_id = f"{spec['prefix']}_{local_num:03d}"
        except ValueError:
            pair_id = f"{spec['prefix']}_{local_id}"

        pairs.append({
            "pair_id": pair_id,
            "ministry": spec["ministry"],
            "old_doc": old_doc,
            "new_doc": new_doc,
            "contradicting_rule": rule,
            "older_value": older_value,
            "newer_value": newer_value,
            # Default category - annotator can refine later
            "category": "Eligibility Threshold Conflict",
            "label": "contradiction",
            "source": "manual_annotation_excel",
            "annotator_1": "team",
            "annotator_2": "",
        })
    return pairs


def main():
    print("Extracting contradiction pairs from Excel metadata\n")
    all_pairs: list[dict] = []
    for spec in SOURCES:
        print(f"[{spec['ministry']}] reading {spec['file']}:{spec['sheet']}")
        got = extract_source(spec)
        print(f"  extracted: {len(got)} pairs")
        all_pairs.extend(got)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(
        json.dumps({"pairs": all_pairs, "count": len(all_pairs)},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\nWrote {len(all_pairs)} pairs to {OUT_PATH}")
    print("Note: DM has no Contradiction sheet; DM pairs will be added"
          " from PT-NLI mining + manual annotation.")


if __name__ == "__main__":
    main()