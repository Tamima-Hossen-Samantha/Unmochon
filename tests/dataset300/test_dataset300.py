import csv
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
D300 = ROOT / "benchmarks" / "dataset300"
sys.path.insert(0, str(D300))

import common  # noqa: E402
import review_to_gold  # noqa: E402
import score  # noqa: E402


def q(qid, ct, ministry="Social Welfare", split="dev", **kw):
    base = {"query_id": qid, "case_type": ct, "ministry": ministry, "split": split,
            "question": "প্রশ্ন " + qid, "document_family": "D:x", "variant_of": None,
            "gold_evidence_ids": [], "required_evidence_groups": [], "compare_docs": []}
    base.update(kw)
    return base


def rev(qid, rows, ok="Y", answer="উত্তর", reviewer="TH"):
    out = []
    for n, (cid, doc, rel) in enumerate(rows, 1):
        out.append({"query_id": qid, "cand_no": str(n), "clause_id": cid, "doc_id": doc,
                    "RELEVANT": rel, "QUESTION_OK": ok if n == 1 else "",
                    "ANSWER": answer if n == 1 else "", "REVIEWER": reviewer, "NOTE": ""})
    return out


QUESTIONS = [
    q("SW_A_001", "answerable"),
    q("SW_A_002", "answerable"),
    q("SW_M_001", "misspelled", variant_of="SW_A_001"),
    q("SW_X_001", "multi_evidence"),
    q("MISS_001", "verified_missing", ministry="other_government"),
    q("OOS_001", "unrelated", ministry="unrelated"),
]
REVIEW = {
    "SW_A_001": rev("SW_A_001", [("c1", "d1", "Y"), ("c2", "d1", "N")]),
    "SW_A_002": rev("SW_A_002", [("c3", "d2", "Y"), ("c4", "d2", "Y")]),
    "SW_X_001": rev("SW_X_001", [("c5", "d5", "Y"), ("c6", "d6", "Y"), ("c7", "d6", "N")]),
    "MISS_001": rev("MISS_001", [("c9", "d9", "N")], answer=""),
    "OOS_001": rev("OOS_001", [("c9", "d9", "N")], answer=""),
}


def test_review_to_gold_happy_path():
    gold, problems, dropped = review_to_gold.build(QUESTIONS, REVIEW)
    assert problems == [] and dropped == []
    g = {x["query_id"]: x for x in gold}
    assert g["SW_A_002"]["required_evidence_groups"] == [["c3", "c4"]]
    assert g["SW_X_001"]["required_evidence_groups"] == [["c5"], ["c6"]]
    assert g["SW_M_001"]["gold_evidence_ids"] == ["c1"]  # inherited
    assert g["MISS_001"]["absence_scope_verified"] is True
    assert all(x["source_reviewed"] for x in gold)


@pytest.mark.parametrize("qid,patch,needle", [
    ("SW_A_001", lambda r: [dict(x, RELEVANT="N") for x in r], "no relevant clause"),
    ("SW_A_001", lambda r: [dict(r[0], RELEVANT="")] + r[1:], "RELEVANT not Y/N"),
    ("SW_X_001", lambda r: [dict(x, RELEVANT="Y" if x["doc_id"] == "d5" else "N") for x in r], ">=2 documents"),
    ("MISS_001", lambda r: [dict(r[0], RELEVANT="Y")], "reclassify"),
    ("SW_A_001", lambda r: [dict(r[0], REVIEWER="")] + [dict(x, REVIEWER="") for x in r[1:]], "REVIEWER"),
])
def test_review_rejects_bad_rows(qid, patch, needle):
    review = dict(REVIEW, **{qid: patch(REVIEW[qid])})
    _, problems, _ = review_to_gold.build(QUESTIONS, review)
    assert any(needle in p for p in problems), problems


def test_dropped_original_drops_its_typo_variant():
    review = dict(REVIEW, SW_A_001=rev("SW_A_001", [("c1", "d1", "N")], ok="N"))
    gold, problems, dropped = review_to_gold.build(QUESTIONS, review)
    ids = {g["query_id"] for g in gold}
    assert "SW_A_001" not in ids and "SW_M_001" not in ids
    assert any("SW_M_001" in d for d in dropped)


def test_score_counts_exact_fractions():
    gold, _, _ = review_to_gold.build(QUESTIONS, REVIEW)
    preds = {
        "SW_A_001": {"ranked_ids": ["c2", "c1"], "action": "ANSWER_FROM_EVIDENCE"},   # rank 2
        "SW_A_002": {"ranked_ids": ["x"] * 5, "action": "DECLINE_OUT_OF_DOMAIN"},     # miss
        "SW_M_001": {"ranked_ids": ["x", "x", "x", "c1"], "action": "ANSWER_FROM_EVIDENCE"},  # rank 4
        "SW_X_001": {"ranked_ids": ["c5", "x", "c6"], "action": "SHOW_SOURCE_VERSIONS"},
        "MISS_001": {"ranked_ids": [], "action": "REQUEST_RESEARCH_PERMISSION"},
        "OOS_001": {"ranked_ids": [], "action": "ANSWER_FROM_EVIDENCE"},
    }
    rep = score.report(gold, preds, "dev")
    a = rep["answerable"]
    assert a["hit@1"] == "0/2" and a["hit@3"] == "1/2" and a["hit@10"] == "1/2"
    assert a["false_decline"] == "1/2" and a["correct_action"] == "1/2"
    assert a["MRR"].startswith("0.2500")
    t = rep["misspelled_paired_vs_original"]
    assert t["pairs"] == 1 and t["lost_by_typo"] == "1/1" and t["lost_ids"] == ["SW_M_001"]
    assert rep["multi_evidence"]["complete@3"] == "1/1"
    assert rep["verified_missing"]["correct_action"] == "1/1"
    assert rep["unrelated"]["correct_action"] == "0/1"


def test_freeze_then_tamper_refuses(tmp_path):
    gold, _, _ = review_to_gold.build(QUESTIONS, REVIEW)
    gp, fp = tmp_path / "gold.jsonl", tmp_path / "gold.freeze.json"
    common.write_jsonl(gp, gold)
    run = lambda *args: subprocess.run([sys.executable, str(D300 / "score.py"), *args],
                                       capture_output=True, text=True)
    assert run("freeze", "--gold", str(gp), "--out", str(fp)).returncode == 0
    pp = tmp_path / "p.jsonl"
    common.write_jsonl(pp, [{"query_id": g["query_id"], "ranked_ids": [], "action": "X"} for g in gold])
    ok = run("score", "--gold", str(gp), "--freeze", str(fp), "--predictions", str(pp),
             "--split", "dev", "--out", str(tmp_path / "r.json"))
    assert ok.returncode == 0, ok.stderr
    gp.write_text(gp.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    bad = run("score", "--gold", str(gp), "--freeze", str(fp), "--predictions", str(pp),
              "--split", "dev", "--out", str(tmp_path / "r2.json"))
    assert bad.returncode != 0 and "gold changed" in (bad.stderr + bad.stdout)


def test_family_groups_editions_together():
    f = common.document_family
    assert f("SW_MED_2018_08_Policy_v1", None) == f("SW_MED_2019_10_Gazette_v1", None)
    assert f("SocialMin_OldAgeAll_2013_00_Policy_v1.pdf", None) == f("SW_OAA_2014_02_Gazette_v1", None)
    assert f("SW_DA_edu_2013_00_Policy_v1", None) == f("SOCIALMin_DisaAllow_2025_01_Policy_v1", None)
    assert f("x", "Old Age Allowance") == "P:old_age_allowance"


def test_committed_sw_drafts_assemble_and_align():
    rows = [json.loads(l) for l in open(ROOT / "data/dataset300/questions_draft_SW.jsonl", encoding="utf-8")]
    sample = {json.loads(l)["clause_id"] for l in open(ROOT / "data/dataset300/sw_clause_sample.jsonl", encoding="utf-8")}
    ans = [r for r in rows if r["case_type"] == "answerable"]
    assert len(ans) == 60 and all(r["source_clause_id"] in sample for r in ans)
    by = {r["query_id"]: r for r in rows}
    for r in rows:
        if r["case_type"] == "misspelled":
            assert by[r["variant_of"]]["case_type"] == "answerable"
            assert by[r["variant_of"]]["split"] == r["split"]


def test_moved_question_becomes_verified_missing_and_drops_variant():
    review = dict(REVIEW, SW_A_001=rev("SW_A_001", [("c1", "d1", "N"), ("c2", "d1", "N")], ok="M", answer=""))
    gold, problems, dropped = review_to_gold.build(QUESTIONS, review)
    assert problems == []
    g = {x["query_id"]: x for x in gold}
    assert g["SW_A_001"]["case_type"] == "verified_missing"
    assert g["SW_A_001"]["absence_scope_verified"] is True and g["SW_A_001"]["moved_from"] == "answerable"
    assert "SW_M_001" not in g and any("moved" in d for d in dropped)


def test_moved_with_relevant_clause_is_rejected():
    review = dict(REVIEW, SW_A_001=rev("SW_A_001", [("c1", "d1", "Y")], ok="M"))
    _, problems, _ = review_to_gold.build(QUESTIONS, review)
    assert any("QUESTION_OK=M" in p for p in problems)


def test_nfc_unifies_precomposed_and_decomposed_bengali():
    pre, dec = "বাস্তবায়ন", "বাস্তবায়ন"
    assert pre != dec and common.nfc(pre) == common.nfc(dec)


def test_committed_split_is_balanced_and_leak_free():
    import collections
    rows = []
    for m in ("SW", "AG", "DM"):
        rows += [json.loads(l) for l in open(ROOT / f"data/dataset300/questions_draft_{m}.jsonl", encoding="utf-8")]
    held = collections.Counter(r["ministry"] for r in rows if r["case_type"] == "answerable" and r["split"] == "heldout")
    assert all(n >= 18 for n in held.values()) and len(held) == 3
    fam_splits = collections.defaultdict(set)
    for r in rows:
        if r["case_type"] in ("answerable", "misspelled"):
            fam_splits[r["document_family"]].add(r["split"])
    assert all(len(s) == 1 for s in fam_splits.values())
    by = {r["query_id"]: r for r in rows}
    assert all(r["split"] == by[r["variant_of"]]["split"] for r in rows if r["case_type"] == "misspelled")
