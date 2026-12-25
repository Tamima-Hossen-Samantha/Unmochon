"""B3s-eval — score S-check versions against the human-labelled sheet. All numbers k/n.

  python benchmarks/pipeline/03s_eval_labels.py --labels data\\pt_nli\\label_sheet_v1_labelled.csv \
         --version v1=C:\\unmochon_cache\\candidates\\scored --version v2=C:\\unmochon_cache\\candidates\\scored_v2 \
         --out data\\pt_nli\\s_eval_v1.json

LABEL column: C = conflict, N = no conflict, ? = cannot tell (excluded, counted).
CAVEAT (written into the report): the 100 pairs were sampled stratified by v1 score,
so precision/recall describe this sample, not the whole 6,562-pair population.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
from pathlib import Path


def read_scores(d: Path) -> dict:
    out = {}
    for p in d.glob("s_evidence_*.jsonl"):
        with open(p, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    e = json.loads(line)
                    out[e["record_id"]] = e
    return out


def frac(k, n):
    return f"{k}/{n}"


def binary(labels, scores, thr):
    tp = sum(1 for l, s in zip(labels, scores) if l == "C" and s >= thr)
    fp = sum(1 for l, s in zip(labels, scores) if l == "N" and s >= thr)
    fn = sum(1 for l, s in zip(labels, scores) if l == "C" and s < thr)
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * p * r / (p + r) if p + r else 0.0
    return {"threshold": thr, "precision": frac(tp, tp + fp), "recall": frac(tp, tp + fn),
            "f1": round(f1, 3), "flagged": tp + fp}


def evaluate(rows, scores, lo, hi):
    labels, vals, tri = [], [], []
    missing = 0
    for r in rows:
        e = scores.get(r["record_id"])
        if e is None:
            missing += 1
            continue
        s = e.get("score", max(e.get("p_fwd", 0), e.get("p_rev", 0)))
        labels.append(r["LABEL"])
        vals.append(s)
        tri.append("true" if s >= hi else ("false" if s <= lo else "unknown"))
    n_c, n_n = labels.count("C"), labels.count("N")
    conf = collections.Counter(zip(labels, tri))
    table = {f"label={l}": {t: frac(conf[(l, t)], labels.count(l)) for t in ("true", "unknown", "false")}
             for l in ("C", "N")}
    said_true = [l for l, t in zip(labels, tri) if t == "true"]
    said_false = [l for l, t in zip(labels, tri) if t == "false"]
    sweep = [binary(labels, vals, round(t, 2)) for t in [x / 20 for x in range(4, 20)]]
    best = max(sweep, key=lambda x: (x["f1"], x["threshold"])) if sweep else None
    return {
        "pairs_scored": len(labels), "missing_scores": missing, "labelled_C": n_c, "labelled_N": n_n,
        "three_valued_at_lo_hi": {"lo": lo, "hi": hi, "confusion": table,
                                  "precision_of_true": frac(said_true.count("C"), len(said_true)),
                                  "recall_of_C_as_true": frac(sum(1 for l, t in zip(labels, tri) if l == "C" and t == "true"), n_c),
                                  "false_wrong(C said false)": frac(said_false.count("C"), len(said_false)),
                                  "decided(not unknown)": frac(len(said_true) + len(said_false), len(labels))},
        "binary_threshold_sweep": sweep, "best_f1": best,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--labels", required=True)
    ap.add_argument("--version", action="append", required=True, help="name=scored_dir (repeatable)")
    ap.add_argument("--lo", type=float, default=0.10)
    ap.add_argument("--hi", type=float, default=0.90)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    with open(a.labels, encoding="utf-8-sig", newline="") as f:
        allrows = list(csv.DictReader(f))
    for r in allrows:
        r["LABEL"] = (r.get("LABEL") or "").strip().upper()
    counts = collections.Counter(r["LABEL"] or "(blank)" for r in allrows)
    bad = [r["pair_no"] for r in allrows if r["LABEL"] not in ("C", "N", "?")]
    rows = [r for r in allrows if r["LABEL"] in ("C", "N")]
    report = {"label_counts": dict(counts), "unlabelled_or_invalid_pairs": bad[:50],
              "used_for_scoring": frac(len(rows), len(allrows)),
              "cannot_claim": "Sample stratified by v1 score; numbers describe these labelled pairs, "
                              "not the full candidate population. Single labeller unless noted.",
              "versions": {}}
    for spec in a.version:
        name, d = spec.split("=", 1)
        report["versions"][name] = evaluate(rows, read_scores(Path(d)), a.lo, a.hi)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
