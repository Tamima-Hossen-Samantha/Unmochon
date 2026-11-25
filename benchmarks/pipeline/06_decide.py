"""B6 — final PT-NLI decision pass + report.

Re-derives decision from (s, t, u) for every record via contract._normalize_record
(which rejects any record whose stored decision contradicts the rule), writes the
normalised records, and prints exact counts with denominators.

Usage:
  python benchmarks/pipeline/06_decide.py --in <records.jsonl> --out <decided.jsonl>
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from dataclasses import asdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
from unmochon_live.pt_nli.contract import _normalize_record, load_records  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    records = load_records(args.inp)
    n = len(records)
    dec, reason, stu = collections.Counter(), collections.Counter(), collections.Counter()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as w:
        for r in records:
            r = _normalize_record(r)
            dec[r.decision] += 1
            reason[r.decision_reason.split("(")[0]] += 1
            stu[(r.s_result, r.t_result, r.u_result)] += 1
            w.write(json.dumps(asdict(r), ensure_ascii=False) + "\n")

    print(f"records: {n}")
    for k in ("true", "false", "unknown"):
        print(f"  decision={k}: {dec[k]}/{n}")
    print("reasons:", dict(reason))
    print("(s,t,u) combos:")
    for k, v in stu.most_common():
        print(f"  {k}: {v}/{n}")


if __name__ == "__main__":
    main()
