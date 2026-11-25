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

PLAN = {"T1": (25, 20, 15), "T2": (10, 8, 7), "T3": (6, 5, 4)}  # (high, mid, low) per tier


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
    a = ap.parse_args()

    rng = random.Random(a.seed)
    d = Path(a.scored_dir)
    picked = []
    for tier, (nh, nm, nl) in PLAN.items():
        sp, ep = d / f"scored_{tier}.jsonl", d / f"s_evidence_{tier}.jsonl"
        if not sp.exists():
            continue
        ev = {e["record_id"]: e for e in read_jsonl(ep)}
        by_b = {"high": [], "mid": [], "low": []}
        for r in read_jsonl(sp):
            e = ev[r["record_id"]]
            by_b[bucket(max(e["p_fwd"], e["p_rev"]), a.lo, a.hi)].append((r, e))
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

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    key = []
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["pair_no", "record_id", "doc_a", "page_a", "doc_b", "page_b",
                    "clause_a", "clause_b", "key_sentence_a", "key_sentence_b",
                    "LABEL", "NOTE", "LABELER"])
        for n, (tier, b, r, e) in enumerate(picked, 1):
            A, B = r["side_a"], r["side_b"]
            sa, sb = e["best_fwd"] if e["p_fwd"] >= e["p_rev"] else e["best_rev"]
            w.writerow([n, r["record_id"], A["anchor"]["doc_id"], A["anchor"].get("page_pdf"),
                        B["anchor"]["doc_id"], B["anchor"].get("page_pdf"),
                        " ".join(A["original_text"].split())[:1200],
                        " ".join(B["original_text"].split())[:1200], sa, sb, "", "", ""])
            key.append({"pair_no": n, "record_id": r["record_id"], "tier": tier, "bucket": b,
                        "p_fwd": e["p_fwd"], "p_rev": e["p_rev"], "s_result": r["s_result"]})
    kp = out.with_suffix(".key.jsonl")
    with open(kp, "w", encoding="utf-8") as f:
        for k in key:
            f.write(json.dumps(k, ensure_ascii=False) + "\n")
    print(f"wrote {len(picked)} pairs -> {out}  (hidden key -> {kp}; do not give the key to the labeller)")


if __name__ == "__main__":
    main()
