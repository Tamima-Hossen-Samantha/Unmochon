"""Rebalance dev/heldout so each ministry has ~1/3 of its answerable questions held out.

The hash-only split gave heldout answerable SW 24 / DM 17 / AG 13 (of 60 each): too thin
for a per-ministry claim. This keeps whole programme families together (no family in both
splits), picks families per ministry in a fixed hash order until the target is reached,
makes misspelled rows follow their original, and puts a multi_evidence row in heldout if
ANY of its compared documents' families is heldout. Run BEFORE human review / freezing.

  python benchmarks/dataset300/rebalance_split.py --target 20
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import document_family, read_jsonl, write_jsonl  # noqa: E402

FILES = [HERE.parents[1] / "data" / "dataset300" / f"questions_draft_{m}.jsonl" for m in ("SW", "AG", "DM")]


def h(s: str) -> int:
    return int(hashlib.sha256(s.encode("utf-8")).hexdigest(), 16)


def rebalance(rows: list[dict], target: int) -> tuple[list[dict], dict]:
    held_fams: set[str] = set()
    by_min = collections.defaultdict(lambda: collections.Counter())
    for r in rows:
        if r["case_type"] == "answerable":
            by_min[r["ministry"]][r["document_family"]] += 1
    for ministry, fams in by_min.items():
        n = 0
        for fam in sorted(fams, key=h):
            if n >= target:
                break
            held_fams.add(fam)
            n += fams[fam]
    by_id = {r["query_id"]: r for r in rows}
    for r in rows:
        ct = r["case_type"]
        if ct == "answerable":
            r["split"] = "heldout" if r["document_family"] in held_fams else "dev"
        elif ct == "multi_evidence":
            fams = {document_family(d, None) for d in r.get("compare_docs") or []} | {r["document_family"]}
            r["split"] = "heldout" if fams & held_fams else "dev"
    for r in rows:
        if r["case_type"] == "misspelled":
            r["split"] = by_id[r["variant_of"]]["split"]
    # leakage audit: a family must not carry answerable questions in both splits
    seen = collections.defaultdict(set)
    for r in rows:
        if r["case_type"] in ("answerable", "misspelled"):
            seen[r["document_family"]].add(r["split"])
    leaks = sorted(f for f, s in seen.items() if len(s) > 1)
    report = {
        "answerable_heldout_by_ministry": dict(collections.Counter(
            r["ministry"] for r in rows if r["case_type"] == "answerable" and r["split"] == "heldout")),
        "split_by_case": {f"{k[0]}|{k[1]}": v for k, v in sorted(collections.Counter(
            (r["case_type"], r["split"]) for r in rows).items())},
        "total": dict(collections.Counter(r["split"] for r in rows)),
        "family_leaks": leaks,
    }
    return rows, report


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", type=int, default=20)
    a = ap.parse_args()
    per_file = {p: read_jsonl(p) for p in FILES}
    allrows = [r for rs in per_file.values() for r in rs]
    _, report = rebalance(allrows, a.target)
    if report["family_leaks"]:
        raise SystemExit(f"family leak, not written: {report['family_leaks'][:5]}")
    for p, rs in per_file.items():
        write_jsonl(p, rs)
    import json
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
