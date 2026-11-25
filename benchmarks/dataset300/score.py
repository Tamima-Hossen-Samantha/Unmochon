"""Step 6 — score predictions against the FROZEN gold. Every metric is k/n.

Freeze once (writes sha256; refuses to overwrite):
  python benchmarks/dataset300/score.py freeze --gold data/dataset300/gold_v1.jsonl \
         --out data/dataset300/gold_v1.freeze.json
Export blinded queries for the system (no gold inside):
  python benchmarks/dataset300/score.py queries --gold ... --split dev --out data/dataset300/queries_dev.jsonl
Score:
  python benchmarks/dataset300/score.py score --gold ... --freeze ... --split dev \
         --predictions preds_dev.jsonl --out results/dev_run1.json

Prediction row: {"query_id", "ranked_ids": [...], "action", "ministry_pred"?}
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import EXPECTED_ACTIONS, MINISTRIES, frac, read_jsonl, sha256_file, write_jsonl  # noqa: E402

ANSWERING = ("answerable", "misspelled", "multi_evidence")


def first_rank(ranked, relevant):
    return next((i for i, x in enumerate(ranked, 1) if x in relevant), None)


def retrieval_block(rows, preds):
    n = len(rows)
    c = collections.Counter()
    rr = 0.0
    for g in rows:
        p = preds[g["query_id"]]
        ranked = p.get("ranked_ids") or []
        rel = set(g["gold_evidence_ids"])
        r = first_rank(ranked, rel)
        for k in (1, 3, 10):
            c[f"hit@{k}"] += bool(r and r <= k)
        groups = g.get("required_evidence_groups") or [g["gold_evidence_ids"]]
        for k in (3, 10):
            c[f"complete@{k}"] += all(set(gr) & set(ranked[:k]) for gr in groups)
        rr += 1 / r if r else 0
        act = p.get("action")
        c["correct_action"] += act in EXPECTED_ACTIONS[g["case_type"]]
        c["false_decline"] += act == "DECLINE_OUT_OF_DOMAIN"
        c["unnecessary_permission"] += act == "REQUEST_RESEARCH_PERMISSION"
        mp = p.get("ministry_pred")
        c["ministry_mismatch"] += bool(mp and mp != g["ministry"])
    out = {k: frac(v, n) for k, v in sorted(c.items())}
    out["MRR"] = f"{rr / n:.4f} (sum of 1/rank {rr:.2f} over n={n})" if n else "n=0"
    out["n"] = n
    return out, c, rr


def routing_block(rows, preds, case_type):
    rows = [g for g in rows if g["case_type"] == case_type]
    ok = sum(preds[g["query_id"]].get("action") in EXPECTED_ACTIONS[case_type] for g in rows)
    acts = collections.Counter(preds[g["query_id"]].get("action") for g in rows)
    return {"correct_action": frac(ok, len(rows)), "actions_seen": dict(acts), "n": len(rows)}


def paired_typo(rows, preds):
    by_id = {g["query_id"]: g for g in rows}
    pairs = [(g, by_id.get(g["variant_of"])) for g in rows if g["case_type"] == "misspelled"]
    pairs = [(m, o) for m, o in pairs if o]
    if not pairs:
        return {"pairs": 0}
    def hit3(g):
        r = first_rank(preds[g["query_id"]].get("ranked_ids") or [], set(g["gold_evidence_ids"]))
        return bool(r and r <= 3)
    both = sum(hit3(o) and hit3(m) for m, o in pairs)
    lost = sum(hit3(o) and not hit3(m) for m, o in pairs)
    gained = sum(hit3(m) and not hit3(o) for m, o in pairs)
    return {"pairs": len(pairs), "original_hit@3": frac(sum(hit3(o) for _, o in pairs), len(pairs)),
            "misspelled_hit@3": frac(sum(hit3(m) for m, _ in pairs), len(pairs)),
            "both_hit": frac(both, len(pairs)), "lost_by_typo": frac(lost, len(pairs)),
            "gained_by_typo": frac(gained, len(pairs)),
            "lost_ids": [m["query_id"] for m, o in pairs if hit3(o) and not hit3(m)]}


def report(gold, preds, split):
    rows = [g for g in gold if g["split"] == split]
    missing = [g["query_id"] for g in rows if g["query_id"] not in preds]
    if missing:
        raise SystemExit(f"{len(missing)} queries have no prediction, e.g. {missing[:5]}")
    out = {"split": split, "n_queries": len(rows),
           "case_counts": dict(collections.Counter(g["case_type"] for g in rows))}
    ans = [g for g in rows if g["case_type"] == "answerable"]
    out["answerable"] = retrieval_block(ans, preds)[0]
    out["answerable_by_ministry"] = {m: retrieval_block([g for g in ans if g["ministry"] == m], preds)[0]
                                     for m in MINISTRIES}
    out["misspelled"] = retrieval_block([g for g in rows if g["case_type"] == "misspelled"], preds)[0]
    out["misspelled_paired_vs_original"] = paired_typo(gold, preds) if split else None
    out["multi_evidence"] = retrieval_block([g for g in rows if g["case_type"] == "multi_evidence"], preds)[0]
    out["verified_missing"] = routing_block(rows, preds, "verified_missing")
    out["unrelated"] = routing_block(rows, preds, "unrelated")
    out["cannot_claim"] = ("Pooled gold (dense+BM25+source[+system]); clauses no lane retrieved may be "
                           "missing from gold. No answer-text quality measured. Only SW/AG/DM.")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("freeze"); f.add_argument("--gold", required=True); f.add_argument("--out", required=True)
    q = sub.add_parser("queries"); q.add_argument("--gold", required=True)
    q.add_argument("--split", choices=["dev", "heldout"], required=True); q.add_argument("--out", required=True)
    s = sub.add_parser("score")
    for k in ("--gold", "--freeze", "--predictions", "--out"):
        s.add_argument(k, required=True)
    s.add_argument("--split", choices=["dev", "heldout"], required=True)
    a = ap.parse_args()

    if a.cmd == "freeze":
        if Path(a.out).exists():
            raise SystemExit("freeze file exists; gold is frozen. Version a new gold instead.")
        gold = read_jsonl(a.gold)
        if not all(g.get("source_reviewed") for g in gold):
            raise SystemExit("unreviewed rows present")
        man = {"gold": a.gold, "sha256": sha256_file(a.gold), "rows": len(gold),
               "frozen_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "case_split": {f"{k[0]}|{k[1]}": v for k, v in
                              collections.Counter((g["case_type"], g["split"]) for g in gold).items()}}
        Path(a.out).write_text(json.dumps(man, indent=2), encoding="utf-8")
        print(json.dumps(man, indent=2))
    elif a.cmd == "queries":
        rows = [{"query_id": g["query_id"], "question": g["question"], "split": g["split"]}
                for g in read_jsonl(a.gold) if g["split"] == a.split]
        write_jsonl(a.out, rows)
        print(f"{len(rows)} blinded queries -> {a.out}")
    else:
        man = json.loads(Path(a.freeze).read_text(encoding="utf-8"))
        if sha256_file(a.gold) != man["sha256"]:
            raise SystemExit("gold changed after freeze — refusing to score")
        preds = {p["query_id"]: p for p in read_jsonl(a.predictions)}
        rep = report(read_jsonl(a.gold), preds, a.split)
        rep["gold_sha256"] = man["sha256"]
        rep["predictions"] = a.predictions
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        if Path(a.out).exists():
            raise SystemExit("result file exists; choose a new name")
        Path(a.out).write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(rep, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
