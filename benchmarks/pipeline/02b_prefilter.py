"""B2 — prefilter consolidated pairs into tiers BEFORE the S (NLI) check. No model.

Why: 210,879 pairs is too many to check meaningfully; most are same-topic, not
conflicts. program_name is missing on ~42% of clauses, so programme identity is
re-derived from doc_id with the same family rule as the Unmochon-300 benchmark.

Tiers (a pair lands in the first that applies; records are written unchanged):
  T1  same programme family, different document, both clauses normative
  T2  same ministry, different family, both normative, dense rank <= --t2-rank
  T3  cross-ministry, both normative, dense rank <= --t3-rank
  rest  dropped (counted); also dropped: any pair touching a report / allocation /
        budget / procurement / work-plan document (records decisions, does not set rules)

  python benchmarks/pipeline/02b_prefilter.py --in C:\\unmochon_cache\\candidates\\consolidated.jsonl \
         --out-dir C:\\unmochon_cache\\candidates\\tiers
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
import unicodedata
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "benchmarks" / "dataset300"))
from common import document_family  # noqa: E402

# Rule-bearing markers (obligation, entitlement, eligibility, money, prohibition, repeal).
NORMATIVE = ["হবে", "হইবে", "পাবেন", "পাইবেন", "যোগ্য", "অযোগ্য", "শর্ত", "প্রদান", "টাকা",
             "বয়স", "অগ্রাধিকার", "প্রযোজ্য", "বাতিল", "রহিত", "নিষিদ্ধ", "যাবে না", "জরিমানা",
             "করতে হবে", "করিতে হইবে", "দায়িত্ব", "সীমা", "অনূর্ধ্ব", "সর্বোচ্চ", "সর্বনিম্ন"]
NORMATIVE = [unicodedata.normalize("NFC", w) for w in NORMATIVE]
DIGIT = re.compile(r"[0-9০-৯]")
# Documents that RECORD decisions (reports, allocation/budget orders, procurement, work
# plans) rather than SET rules. Year-to-year differences there are expected, not conflicts.
NON_POLICY = re.compile(
    r"বার্ষিক[_\s]*প্রতিবেদন|প্রতিবেদন|annual|report|alloc|allot|budget|বরাদ্দ|dry[_\s]*food|"
    r"baby[_\s]*food|winter[_\s]*cloth|go[_\s]*food|isec|purchase|procurement|(?<![\u0980-\u09FF])ক্রয়|"
    r"work[_\s]*plan|কর্মপরিকল্পনা|শুদ্ধাচার|installment|কিস্তি|^dm[_\s]*gr[_\s]|ত্রাণ কার্য|"
    r"উপজেলা[_\s]*প্রকল্প[_\s]*বাস্তবায়ন[_\s]*কর্মকর্তার", re.I)


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


def non_policy(doc_id: str, family: str) -> bool:
    return bool(NON_POLICY.search(nfc(doc_id)) or NON_POLICY.search(nfc(family)))


def normative(text: str, min_hits: int = 2, max_digit_ratio: float = 0.25) -> bool:
    t = nfc(text)
    if not t:
        return False
    if len(DIGIT.findall(t)) / max(1, len(t)) > max_digit_ratio:  # tables / allocation lists
        return False
    return sum(1 for w in NORMATIVE if w in t) >= min_hits


def side_info(side: dict):
    a = side["anchor"]
    prog = (side.get("applicability") or {}).get("program")
    return a.get("doc_id"), document_family(a.get("doc_id"), prog), side.get("original_text", "")


def best_dense_rank(rec: dict):
    ranks = [p["rank"] for p in rec.get("retrieval_provenance", []) if p.get("lane") == "dense"]
    return min(ranks) if ranks else None


def ministry_of(doc_id: str, fam_ministry: dict):
    return fam_ministry.get(doc_id)


def tier(rec: dict, ministry: dict, t2_rank: int, t3_rank: int):
    da, fa, ta = side_info(rec["side_a"])
    db, fb, tb = side_info(rec["side_b"])
    if da == db:
        return None, "same_doc"
    if non_policy(da, fa) or non_policy(db, fb):
        return None, "non_policy_doc"
    if not (normative(ta) and normative(tb)):
        return None, "not_normative"
    if fa == fb:
        return "T1", "same_family"
    r = best_dense_rank(rec)
    ma, mb = ministry.get(da), ministry.get(db)
    if ma and ma == mb:
        return ("T2", "same_ministry") if r is not None and r <= t2_rank else (None, "t2_rank")
    return ("T3", "cross_ministry") if r is not None and r <= t3_rank else (None, "t3_rank")


def load_ministry_map():
    """doc_id -> ministry from Chroma metadata (read once)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _paths import CHROMA_PATH, COLLECTION
    import chromadb
    col = chromadb.PersistentClient(path=CHROMA_PATH).get_collection(COLLECTION)
    out, total, off = {}, col.count(), 0
    while off < total:
        got = col.get(limit=2000, offset=off, include=["metadatas"])
        if not got["ids"]:
            break
        for m in got["metadatas"]:
            if m and m.get("doc_id"):
                out[m["doc_id"]] = m.get("ministry")
        off += 2000
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--t2-rank", type=int, default=3)
    ap.add_argument("--t3-rank", type=int, default=2)
    a = ap.parse_args()

    ministry = load_ministry_map()
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {t: open(out / f"pairs_{t}.jsonl", "w", encoding="utf-8") for t in ("T1", "T2", "T3")}
    counts, reasons, fam_pairs = collections.Counter(), collections.Counter(), collections.Counter()
    n = 0
    with open(a.inp, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            rec = json.loads(line)
            n += 1
            t, why = tier(rec, ministry, a.t2_rank, a.t3_rank)
            reasons[why] += 1
            if t:
                counts[t] += 1
                files[t].write(line if line.endswith("\n") else line + "\n")
                if t == "T1":
                    fam_pairs[side_info(rec["side_a"])[1]] += 1
            if n % 50000 == 0:
                print(f"  {n} read  {dict(counts)}", flush=True)
    for fh in files.values():
        fh.close()

    stats = {"input_pairs": n, "kept": {k: f"{v}/{n}" for k, v in sorted(counts.items())},
             "kept_total": f"{sum(counts.values())}/{n}", "reasons": dict(reasons),
             "params": {"t2_rank": a.t2_rank, "t3_rank": a.t3_rank},
             "top_T1_families": fam_pairs.most_common(15)}
    (out / "prefilter_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
