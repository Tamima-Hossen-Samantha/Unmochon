"""Score the blind human judging sheet written by eval_known_item.py (judge_sheet.csv + judge_key.json).

Each judge fills GRADE (2 = answers the question, 1 = useful but incomplete, 0 = does not answer) in their
own copy of the sheet. Items two judges grade differently are listed for discussion; after they agree,
pass the agreed sheet with --final to get the numbers to report.

  python benchmarks/dataset300/judge_score.py --key results/poster_eval_v5/judge_key.json --sheets judge_A.csv judge_B.csv
  python benchmarks/dataset300/judge_score.py --key results/poster_eval_v5/judge_key.json --final judge_agreed.csv
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict


def read_grades(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return {r["ITEM"]: r["GRADE (2/1/0)"].strip() for r in csv.DictReader(f) if r.get("GRADE (2/1/0)", "").strip()}


def kappa(a, b):
    """Cohen's kappa for two judges over the items both graded."""
    items = [i for i in a if i in b]
    if not items:
        return None
    po = sum(a[i] == b[i] for i in items) / len(items)
    labels = set(a[i] for i in items) | set(b[i] for i in items)
    pe = sum((sum(a[i] == l for i in items) / len(items)) * (sum(b[i] == l for i in items) / len(items)) for l in labels)
    return round((po - pe) / (1 - pe), 3) if pe < 1 else 1.0


def score(key, grades):
    """Per system and question group: top-1 answers it (grade 2), any of top k answers it, top-1 at least useful."""
    best = defaultdict(dict)  # (system, query) -> {rank: grade}
    for item, g in grades.items():
        k = key["items"].get(item)
        if not k:
            continue
        for system, rank in k["ranks"].items():
            best[(system, k["query_id"])][rank] = int(g)
    out = {}
    for system in key["systems"]:
        for group in ("heldout", "fresh"):
            qs = [q for (s, q) in best if s == system and q.startswith("FRESH_") == (group == "fresh")]
            if not qs:
                continue
            g = [best[(system, q)] for q in qs]
            out[f"{system} | {group}"] = {
                "questions": len(qs),
                "top1_answers (grade 2)": f"{sum(x.get(1) == 2 for x in g)}/{len(qs)}",
                f"top{key['k']}_has_answer (grade 2)": f"{sum(2 in x.values() for x in g)}/{len(qs)}",
                "top1_useful (grade >= 1)": f"{sum(x.get(1, 0) >= 1 for x in g)}/{len(qs)}"}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", required=True)
    ap.add_argument("--sheets", nargs="*", default=[], help="each judge's filled copy (agreement check)")
    ap.add_argument("--final", default="", help="the agreed sheet (numbers to report)")
    a = ap.parse_args()
    key = json.load(open(a.key, encoding="utf-8"))
    if len(a.sheets) >= 2:
        g1, g2 = read_grades(a.sheets[0]), read_grades(a.sheets[1])
        diff = sorted(i for i in g1 if i in g2 and g1[i] != g2[i])
        print(json.dumps({"items_both_graded": sum(i in g2 for i in g1), "cohen_kappa": kappa(g1, g2),
                          "disagreements_to_discuss": diff}, indent=1))
    if a.final:
        print(json.dumps(score(key, read_grades(a.final)), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
