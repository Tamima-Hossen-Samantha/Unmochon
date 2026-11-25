"""Step 4 — filled review sheet(s) + draft questions -> GOLD jsonl. Refuses incomplete review.

python benchmarks/dataset300/review_to_gold.py \
   --questions data/dataset300/questions_draft_SW.jsonl [more ...] \
   --review data/dataset300/review_SW.csv [more ...] \
   --out data/dataset300/gold_v1.jsonl

Rules (each violation is listed; nothing is written unless --allow-partial):
* every pooled question needs QUESTION_OK on its first row and REVIEWER
* every candidate row needs RELEVANT in {Y, N}
* answerable: >=1 Y.  multi_evidence: Y clauses from >=2 documents.
* verified_missing: 0 Y (then absence_scope_verified=true); a Y means "reclassify".
* unrelated: 0 Y.
* misspelled: inherits gold from variant_of; dropped if the original is dropped or moved.
* QUESTION_OK=M ("moved"): a drafted answerable/multi question that NO indexed clause
  answers becomes verified_missing (absence confirmed by this review). Requires 0 Y.
"""
from __future__ import annotations

import argparse
import collections
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import TARGET, nfc, read_jsonl, write_jsonl  # noqa: E402


def read_review(paths):
    by_q = collections.defaultdict(list)
    for p in paths:
        with open(p, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                by_q[r["query_id"]].append({k: nfc((v or "").strip()) for k, v in r.items()})
    return by_q


def build(questions, review):
    problems, gold, dropped = [], [], []
    by_id = {q["query_id"]: dict(q) for q in questions}
    for qid, q in by_id.items():
        if q["case_type"] == "misspelled":
            continue
        rows = review.get(qid)
        if not rows:
            problems.append(f"{qid}: not in any review sheet")
            continue
        first = rows[0]
        ok = first.get("QUESTION_OK", "").upper()
        reviewer = next((r["REVIEWER"] for r in rows if r.get("REVIEWER")), "")
        if ok not in ("Y", "N", "E", "M"):
            problems.append(f"{qid}: QUESTION_OK must be Y/N/E/M on first row")
            continue
        if not reviewer:
            problems.append(f"{qid}: REVIEWER missing")
            continue
        if ok == "N":
            dropped.append(qid)
            continue
        bad = [r["cand_no"] for r in rows if r.get("RELEVANT", "").upper() not in ("Y", "N")]
        if bad:
            problems.append(f"{qid}: RELEVANT not Y/N on candidates {','.join(bad[:8])}")
            continue
        yes = [r for r in rows if r["RELEVANT"].upper() == "Y"]
        if ok == "M":
            if yes:
                problems.append(f"{qid}: QUESTION_OK=M (not in index) but clauses marked Y")
                continue
            q["moved_from"] = q["case_type"]
            q["case_type"] = "verified_missing"
            q["review_hint"] = (q.get("review_hint") or "") + " | moved: no indexed clause answers it"
        ct = q["case_type"]
        if ct == "answerable" and not yes:
            problems.append(f"{qid}: answerable but no relevant clause -> mark QUESTION_OK=N or reclassify")
            continue
        if ct == "multi_evidence" and len({r["doc_id"] for r in yes}) < 2:
            problems.append(f"{qid}: multi_evidence needs Y clauses from >=2 documents")
            continue
        if ct in ("verified_missing", "unrelated") and yes:
            problems.append(f"{qid}: {ct} but {len(yes)} clause(s) marked relevant -> reclassify as answerable")
            continue
        if ct in ("answerable", "multi_evidence") and not first.get("ANSWER"):
            problems.append(f"{qid}: ANSWER missing")
            continue
        q["gold_evidence_ids"] = [r["clause_id"] for r in yes]
        if ct == "multi_evidence":
            groups = collections.defaultdict(list)
            for r in yes:
                groups[r["doc_id"]].append(r["clause_id"])
            q["required_evidence_groups"] = [groups[d] for d in sorted(groups)]
        elif yes:
            q["required_evidence_groups"] = [q["gold_evidence_ids"]]
        if ct == "verified_missing":
            q["absence_scope_verified"] = True
        q["expected_answer"] = first.get("ANSWER", "")
        q["reviewer_id"] = reviewer
        q["source_reviewed"] = True
        q["independent_review_note"] = first.get("NOTE", "")
        if ok == "E" and first.get("NOTE"):
            q["question_edited_note"] = first["NOTE"]
        gold.append(q)

    done = {g["query_id"]: g for g in gold}
    for qid, q in by_id.items():
        if q["case_type"] != "misspelled":
            continue
        orig = done.get(q["variant_of"])
        if orig and orig.get("moved_from"):
            dropped.append(qid + f" (original {q['variant_of']} moved to verified_missing)")
            continue
        if not orig:
            dropped.append(qid + f" (original {q['variant_of']} not in gold)")
            continue
        q.update({k: orig[k] for k in ("gold_evidence_ids", "required_evidence_groups",
                                       "expected_answer", "split", "document_family")})
        q["reviewer_id"], q["source_reviewed"] = orig["reviewer_id"], True
        gold.append(q)
    return gold, problems, dropped


def coverage(gold):
    have = collections.Counter()
    for g in gold:
        m = g["ministry"] if (g["case_type"], g["ministry"]) in TARGET else None
        have[(g["case_type"], m)] += 1
    lines = []
    for key, want in TARGET.items():
        lines.append(f"  {key[0]:<17} {str(key[1]):<20} {have[key]}/{want}")
    return lines


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--questions", nargs="+", required=True)
    ap.add_argument("--review", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--allow-partial", action="store_true")
    a = ap.parse_args()
    questions = [q for p in a.questions for q in read_jsonl(p)]
    gold, problems, dropped = build(questions, read_review(a.review))
    print(f"gold rows: {len(gold)} | problems: {len(problems)} | dropped: {len(dropped)}")
    for p in problems[:200]:
        print("  PROBLEM", p)
    for d in dropped:
        print("  DROPPED", d)
    print("coverage vs target:")
    print("\n".join(coverage(gold)))
    if problems and not a.allow_partial:
        raise SystemExit("not written: fix the problems above (or --allow-partial for a progress check)")
    write_jsonl(a.out, gold)
    print("wrote", a.out)


if __name__ == "__main__":
    main()
