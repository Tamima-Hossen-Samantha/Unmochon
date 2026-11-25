"""Step 1 — export a stratified clause sample to draft questions from. Read-only.

Picks citizen-relevant, clean clauses spread across document families
(round-robin over families so no single policy dominates), per ministry.

GPU PC:  python benchmarks/dataset300/export_clause_sample.py --out data/dataset300/clause_sample.jsonl
Offline: python benchmarks/dataset300/export_clause_sample.py --csv data/csv/Social_Welfare_clauses.csv --out ...
"""
from __future__ import annotations

import argparse
import collections
import csv
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import MINISTRIES, document_family, split_for, write_jsonl  # noqa: E402

# Terms that mark clauses a citizen would ask about (eligibility, money, documents,
# procedure, deadlines, penalties, relief). Used to RANK, not to filter out.
CITIZEN_TERMS = [
    "যোগ্যতা", "যোগ্য", "বয়স", "ভাতা", "টাকা", "পরিমাণ", "আবেদন", "কাগজ", "সনদ",
    "জাতীয় পরিচয়পত্র", "উপবৃত্তি", "প্রাপ্য", "নির্বাচন", "অগ্রাধিকার", "শর্ত", "বাতিল",
    "সময়সীমা", "মেয়াদ", "জরিমানা", "শাস্তি", "ত্রাণ", "সহায়তা", "ক্ষতিগ্রস্ত", "আশ্রয়কেন্দ্র",
    "সার", "বীজ", "প্রণোদনা", "ভর্তুকি", "ডিলার", "লাইসেন্স", "কৃষক", "ঋণ", "বিতরণ",
    "দায়িত্ব", "কমিটি", "প্রদান", "মাসিক", "বার্ষিক আয়",
]
BOILERPLATE = ["অনুলিপি", "সদয় অবগতি", "জ্ঞাতার্থে", "স্মারক নং", "বিতরণ (জ্যেষ্ঠতার",
               # internal finance memos: allocation/salary releases, not citizen-facing
               "অর্থ বরাদ্দ", "বরাদ্দ বিভাজন", "বেতন উপখাতে", "মঞ্জুরি", "অর্থ শাখা", "প্রাপক:",
               "চিফ একাউন্টস", "শত টাকায়", "উপখাত"]


def score(text: str) -> float:
    hits = sum(1 for t in CITIZEN_TERMS if t in text)
    junk = sum(1 for t in BOILERPLATE if t in text)
    return hits - 3 * junk


def eligible(text: str, meta: dict, min_chars: int, max_chars: int, min_q: float) -> bool:
    if not (min_chars <= len(text) <= max_chars):
        return False
    if str(meta.get("is_table", "")).lower() in ("true", "1"):
        return False
    try:
        if float(meta.get("quality_score") or 1.0) < min_q:
            return False
    except ValueError:
        pass
    return score(text) >= 2


def load_chroma():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
    from _paths import CHROMA_PATH, COLLECTION
    import chromadb
    col = chromadb.PersistentClient(path=CHROMA_PATH).get_collection(COLLECTION)
    total, off = col.count(), 0
    while off < total:
        got = col.get(limit=2000, offset=off, include=["documents", "metadatas"])
        if not got["ids"]:
            break
        for cid, d, m in zip(got["ids"], got["documents"], got["metadatas"]):
            yield cid, d or "", m or {}
        off += 2000


def load_csv(path):
    with open(path, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            yield r["clause_id"], r.get("text") or "", r


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--csv", help="offline source instead of Chroma")
    ap.add_argument("--per-ministry", type=int, default=100)
    ap.add_argument("--min-chars", type=int, default=150)
    ap.add_argument("--max-chars", type=int, default=1500)
    ap.add_argument("--min-quality", type=float, default=0.7)
    ap.add_argument("--seed", type=int, default=20261123)
    a = ap.parse_args()

    src = load_csv(a.csv) if a.csv else load_chroma()
    by_min_fam = collections.defaultdict(lambda: collections.defaultdict(list))
    seen = collections.Counter()
    for cid, text, m in src:
        mn = m.get("ministry")
        seen[mn] += 1
        if mn not in MINISTRIES or not eligible(text, m, a.min_chars, a.max_chars, a.min_quality):
            continue
        fam = document_family(m.get("doc_id"), m.get("program_name"))
        by_min_fam[mn][fam].append({
            "clause_id": cid, "doc_id": m.get("doc_id"), "ministry": mn,
            "document_family": fam, "split": split_for(fam),
            "page_number": m.get("page_number"), "score": score(text),
            "text": " ".join(text.split()),
        })

    rng = random.Random(a.seed)
    out = []
    for mn in MINISTRIES:
        fams = by_min_fam[mn]
        for lst in fams.values():
            rng.shuffle(lst)
            lst.sort(key=lambda r: -r["score"])  # stable: best-scoring first, random ties
        order = sorted(fams)
        rng.shuffle(order)
        picked, i = [], 0
        while len(picked) < a.per_ministry and any(fams[f] for f in order):
            f = order[i % len(order)]
            if fams[f]:
                picked.append(fams[f].pop(0))
            i += 1
        out.extend(picked)
        n_fam = len({r["document_family"] for r in picked})
        n_held = sum(r["split"] == "heldout" for r in picked)
        print(f"{mn}: seen {seen[mn]}, eligible families {len(fams)}, picked {len(picked)} "
              f"from {n_fam} families, heldout {n_held}/{len(picked)}")
    write_jsonl(a.out, out)
    print("wrote", len(out), "->", a.out)


if __name__ == "__main__":
    main()
