"""B3s-label — build a BLIND human labelling sheet from S-scored pairs.

Stratified by tier and by the model's max contradiction score (high / mid / low) so
the sample contains likely conflicts AND likely non-conflicts; a random sample would
contain almost no conflicts and accuracy could not be measured. Model scores are NOT
written to the sheet (the labeller must not see them); they go to a separate key file.

  python benchmarks/pipeline/03s_label_sheet.py --scored-dir C:\\unmochon_cache\\candidates\\scored \
         --out data\\pt_nli\\label_sheet_v1.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path

PLAN = {"T1": (25, 20, 15), "T2": (10, 8, 7), "T3": (6, 5, 4)}  # dev: (high, mid, low) per tier
PLAN_HELDOUT = {"T1": (30, 25, 20), "T2": (20, 17, 13), "T3": (10, 8, 7)}  # 150 pairs

import sys as _sys
_sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dataset300"))
from common import document_family  # noqa: E402


def families(r) -> set:
    return {document_family(r["side_a"]["anchor"]["doc_id"], (r["side_a"].get("applicability") or {}).get("program")),
            document_family(r["side_b"]["anchor"]["doc_id"], (r["side_b"].get("applicability") or {}).get("program"))}


def bucket(p: float, lo: float, hi: float) -> str:
    return "high" if p >= hi else ("low" if p <= lo else "mid")


def read_jsonl(p):
    with open(p, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scored-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--lo", type=float, default=0.10)
    ap.add_argument("--hi", type=float, default=0.90)
    ap.add_argument("--seed", type=int, default=20261124)
    ap.add_argument("--heldout", action="store_true",
                    help="150-pair held-out plan; excludes every family used in --exclude-key")
    ap.add_argument("--exclude-key", help="key .jsonl of the dev sheet (its families are excluded)")
    ap.add_argument("--double", type=int, default=50, help="held-out: pairs preselected for 2 labellers")
    a = ap.parse_args()
    plan = PLAN_HELDOUT if a.heldout else PLAN
    banned_ids, banned_fams = set(), set()
    if a.exclude_key:
        banned_ids = {k["record_id"] for k in read_jsonl(a.exclude_key)}

    rng = random.Random(a.seed)
    d = Path(a.scored_dir)
    picked = []
    if banned_ids:
        for tier in PLAN:
            sp = d / f"scored_{tier}.jsonl"
            if sp.exists():
                for r in read_jsonl(sp):
                    if r["record_id"] in banned_ids:
                        banned_fams |= families(r)
    for tier, (nh, nm, nl) in plan.items():
        sp, ep = d / f"scored_{tier}.jsonl", d / f"s_evidence_{tier}.jsonl"
        if not sp.exists():
            continue
        ev = {e["record_id"]: e for e in read_jsonl(ep)}
        by_b = {"high": [], "mid": [], "low": []}
        for r in read_jsonl(sp):
            if r["record_id"] in banned_ids or (families(r) & banned_fams):
                continue
            e = ev[r["record_id"]]
            by_b[bucket(e.get("score", max(e["p_fwd"], e["p_rev"])), a.lo, a.hi)].append((r, e))
        want = {"high": nh, "mid": nm, "low": nl}
        short = 0
        for b in ("high", "mid", "low"):
            rng.shuffle(by_b[b])
            take = by_b[b][: want[b]]
            short += want[b] - len(take)
            picked += [(tier, b, r, e) for r, e in take]
            by_b[b] = by_b[b][len(take):]
        for b in ("mid", "high", "low"):           # fill shortfall from what remains
            while short and by_b[b]:
                r, e = by_b[b].pop()
                picked.append((tier, b, r, e))
                short -= 1
    rng.shuffle(picked)

    double = set()
    if a.heldout and a.double:
        strata = {}
        for i, (tier, b, _, _) in enumerate(picked):
            strata.setdefault((tier, b), []).append(i)
        # round-robin across (tier, bucket) strata so the double set covers every stratum
        queues = [list(v) for v in strata.values()]
        while len(double) < min(a.double, len(picked)) and any(queues):
            for q in queues:
                if q and len(double) < a.double:
                    double.add(q.pop(0))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    key = []
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["pair_no", "record_id", "doc_a", "page_a", "doc_b", "page_b",
                    "clause_a", "clause_b", "key_sentence_a", "key_sentence_b",
                    "LABEL", "EVIDENCE", "NOTE", "LABELER"])
        for n, (tier, b, r, e) in enumerate(picked, 1):
            A, B = r["side_a"], r["side_b"]
            sa, sb = e["best_fwd"] if e["p_fwd"] >= e["p_rev"] else e["best_rev"]
            w.writerow([n, r["record_id"], A["anchor"]["doc_id"], A["anchor"].get("page_pdf"),
                        B["anchor"]["doc_id"], B["anchor"].get("page_pdf"),
                        " ".join(A["original_text"].split())[:1200],
                        " ".join(B["original_text"].split())[:1200], sa, sb, "", "", "", ""])
            key.append({"pair_no": n, "record_id": r["record_id"], "tier": tier, "bucket": b,
                        "double_label": (n - 1) in double,
                        "p_fwd": e["p_fwd"], "p_rev": e["p_rev"], "s_result": r["s_result"]})
    kp = out.with_suffix(".key.jsonl")
    with open(kp, "w", encoding="utf-8") as f:
        for k in key:
            f.write(json.dumps(k, ensure_ascii=False) + "\n")
    if double:
        # labeller-2 copy: only the preselected pairs, same pair_no, no model output
        with open(out, encoding="utf-8-sig", newline="") as f:
            allrows = list(csv.reader(f))
        p2 = out.with_name(out.stem + "_labeller2.csv")
        with open(p2, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(allrows[0])
            w.writerows(r for r in allrows[1:] if (int(r[0]) - 1) in double)
        print(f"double-labelled subset: {len(double)} pairs -> {p2}")
    comp = {}
    for tier, b, r, _ in picked:
        c = comp.setdefault(tier, {"pairs": 0, "families": set(), "by_bucket": {}})
        c["pairs"] += 1
        c["families"] |= families(r)
        c["by_bucket"][b] = c["by_bucket"].get(b, 0) + 1
    comp = {t: {"pairs": c["pairs"], "families": len(c["families"]), "by_bucket": c["by_bucket"]}
            for t, c in sorted(comp.items())}
    summary = {"total_pairs": len(picked), "per_tier": comp, "double_labelled": len(double),
               "excluded_dev_families": len(banned_fams), "seed": a.seed, "heldout": a.heldout}
    out.with_suffix(".composition.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("composition:", json.dumps(summary))
    if banned_fams:
        print(f"excluded {len(banned_fams)} programme families used in the dev sheet")
    print(f"wrote {len(picked)} pairs -> {out}  (hidden key -> {kp}; do not give the key to the labeller)")


if __name__ == "__main__":
    main()
