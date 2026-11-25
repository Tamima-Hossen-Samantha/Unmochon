"""Step 2 — turn drafts (per ministry) into unreviewed benchmark rows.

python benchmarks/dataset300/assemble_drafts.py --ministry SW \
    --drafts benchmarks/dataset300/drafts/sw_drafts.py \
    --sample data/dataset300/sw_clause_sample.jsonl \
    --out data/dataset300/questions_draft_SW.jsonl

Global sets (verified_missing / other-govt / unrelated) are emitted only with
--with-global, once, from whichever drafts file holds them.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PREFIX, document_family, nfc, read_jsonl, split_for, write_jsonl  # noqa: E402

NAME = {v: k for k, v in PREFIX.items()}


def load_drafts(path):
    spec = importlib.util.spec_from_file_location("drafts", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def base_row(qid, case_type, ministry, bn, en, split, family, drafted_by):
    return {
        "query_id": qid, "case_type": case_type, "ministry": ministry, "split": split,
        "question": bn, "question_en": en, "document_family": family,
        "source_clause_id": None, "source_doc_id": None, "variant_of": None,
        "review_hint": "", "review_check": "", "compare_docs": [],
        "gold_evidence_ids": [], "required_evidence_groups": [], "expected_answer": "",
        "requested_date": "", "absence_scope_verified": None,
        "drafted_by": drafted_by, "source_reviewed": False, "reviewer_id": "",
        "independent_review_note": "",
    }


def hashed_split(key: str) -> str:
    return "heldout" if int(hashlib.sha256(key.encode()).hexdigest(), 16) % 3 == 0 else "dev"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ministry", required=True, choices=sorted(NAME))
    ap.add_argument("--drafts", required=True)
    ap.add_argument("--sample", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--with-global", action="store_true")
    ap.add_argument("--drafted-by", default="claude-draft-v1")
    a = ap.parse_args()

    ministry, pfx = NAME[a.ministry], a.ministry
    d = load_drafts(a.drafts)
    sample = read_jsonl(a.sample)
    rows = []

    answerable_ids = []
    for i, (idx, bn, en, hint, check) in enumerate(d.ANSWERABLE, 1):
        s = sample[idx]
        if s["ministry"] != ministry:
            raise ValueError(f"sample row {idx} is {s['ministry']}, not {ministry}")
        r = base_row(f"{pfx}_A_{i:03d}", "answerable", ministry, bn, en,
                     s["split"], s["document_family"], a.drafted_by)
        r.update(source_clause_id=s["clause_id"], source_doc_id=s["doc_id"],
                 review_hint=hint, review_check=check)
        rows.append(r)
        answerable_ids.append(r)

    for i, (v, bn, kind) in enumerate(getattr(d, "MISSPELLED", []), 1):
        if isinstance(v, str):  # unique substring of the original question (safer than an index)
            hits = [r for r in answerable_ids if v in r["question"]]
            if len(hits) != 1:
                raise ValueError(f"misspelled #{i}: key {v!r} matches {len(hits)} questions")
            orig = hits[0]
        else:
            orig = answerable_ids[v]
        r = base_row(f"{pfx}_M_{i:03d}", "misspelled", ministry, bn, orig["question_en"],
                     orig["split"], orig["document_family"], a.drafted_by)
        r.update(variant_of=orig["query_id"], review_hint=f"variant of {orig['query_id']} ({kind})",
                 source_clause_id=orig["source_clause_id"], source_doc_id=orig["source_doc_id"])
        rows.append(r)

    exact = {nfc(r["doc_id"]): r["doc_id"] for r in sample if r.get("doc_id")}
    for i, (bn, en, docs, date) in enumerate(getattr(d, "MULTI_EVIDENCE", []), 1):
        docs = [exact.get(nfc(x), x) for x in docs]
        fam = document_family(docs[0], None)
        r = base_row(f"{pfx}_X_{i:03d}", "multi_evidence", ministry, bn, en,
                     split_for(fam), fam, a.drafted_by)
        r.update(compare_docs=docs, requested_date=date,
                 review_hint="needs >=2 evidence groups, one per compared document")
        rows.append(r)

    if a.with_global:
        for i, (bn, en) in enumerate(getattr(d, "VERIFIED_MISSING", []), 1):
            qid = f"MISS_{pfx}_{i:03d}"
            r = base_row(qid, "verified_missing", ministry, bn, en, hashed_split(qid),
                         "MISSING:" + qid, a.drafted_by)
            r.update(absence_scope_verified=False,
                     review_hint="confirm NO pooled clause answers it; else reclassify as answerable")
            rows.append(r)
        for i, (bn, en) in enumerate(getattr(d, "OTHER_GOVT", []), 1):
            qid = f"MISS_GOV_{i:03d}"
            r = base_row(qid, "verified_missing", "other_government", bn, en, hashed_split(qid),
                         "MISSING:" + qid, a.drafted_by)
            r.update(absence_scope_verified=False,
                     review_hint="government but other ministry; confirm not in index")
            rows.append(r)
        for i, (bn, en) in enumerate(getattr(d, "UNRELATED", []), 1):
            qid = f"OOS_{i:03d}"
            rows.append(base_row(qid, "unrelated", "unrelated", bn, en, hashed_split(qid),
                                 "OOS:" + qid, a.drafted_by))

    ids = [r["query_id"] for r in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate query ids")
    write_jsonl(a.out, rows)
    c = collections.Counter((r["case_type"], r["split"]) for r in rows)
    print(f"wrote {len(rows)} rows -> {a.out}")
    for k in sorted(c):
        print(f"  {k[0]:<17} {k[1]:<8} {c[k]}")


if __name__ == "__main__":
    main()
