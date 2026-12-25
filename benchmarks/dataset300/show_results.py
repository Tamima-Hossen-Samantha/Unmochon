"""Print the three poster tables (percentages, for terminal screenshots).

  python benchmarks/dataset300/show_results.py results/poster_eval_v5 --others results/other_models --engines results/engine_compare.csv
  python benchmarks/dataset300/show_results.py results/poster_eval_v5 --make-engine-sheet results/engine_compare.csv

Table 1  Unmochon vs methods used in published work, all run on OUR held-out questions and corpus.
         --others: one or more eval_known_item.py runs with --extra-models (other published embedding models).
Table 2  (literature comparison: not printed here, see the poster).
Extra    Robustness: spelling mistakes / Banglish, and out-of-scope questions (for the poster text).
Table 3  Unmochon vs Google / Bing / ChatGPT on 30 held-out questions; the sheet is filled by hand.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
from pathlib import Path
from urllib.parse import quote_plus

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "src"))
from common import read_jsonl  # noqa: E402

OURS = ("Unmochon v2", "UNMOCHON (ours)", "unmochon_v2", "")
# (report key, label, predictions file, reference) - extra models appear only if --others has them
METHODS = [("BM25", "BM25 (keyword)", "bm25", "[1]"),
           ("Dense (LaBSE)", "LaBSE", "dense_labse", "[2]"),
           ("Dense (bangla-embed-e5-small)", "Bangla-e5 (BD)", "dense_bangla_embed_e5_small", "[3]"),
           ("Dense (multilingual-e5-large)", "mE5-large", "dense_multilingual_e5_large", "[4]"),
           ("Dense (bge-m3)", "BGE-M3", "dense", "[5]"),
           ("Hybrid RRF", "Hybrid BM25+BGE-M3", "hybrid", "[6]"),
           ("Hybrid + reranker", "Hybrid + reranker", "hybrid_reranker", "[7]")]
REFS = """REFERENCES (method as used in published work; check each before citing)
  [1] Robertson & Zaragoza 2009, BM25; Bengali IR models study, arXiv:1706.03266
  [2] Feng et al. 2022, LaBSE (ACL)
  [3] kazalbrur/bangla-embed-e5-small, Bangla embedding model (Hugging Face)
  [4] Wang et al. 2024, multilingual-E5 (mE5); best of 18 encoders in a BRAC Univ.
      Bengali FAQ retrieval study; Bangladesh legal RAG, arXiv:2609.24177
  [5] Chen et al. 2024, BGE-M3 (multilingual embedding)
  [6] LegalRAG: hybrid retrieval for Bangla government regulations, arXiv:2504.16121
  [7] standard retrieve-then-rerank pipeline, reranker BAAI/bge-reranker-v2-m3"""
ENGINES = ["GOOGLE", "BING", "CHATGPT"]


def pct(x):
    return f"{100 * x:.1f}%"


def frac(a, b):
    return f"{pct(a / b) if b else '-'} ({a}/{b})"


def table(title, head, rows):
    w = [max(len(str(r[i])) for r in [head] + rows) for i in range(len(head))]
    line = "+" + "+".join("-" * (x + 2) for x in w) + "+"
    fmt = lambda r: "| " + " | ".join(str(c).rjust(w[i]) if i and str(c)[:1] in "0123456789<-" else str(c).ljust(w[i])
                                      for i, c in enumerate(r)) + " |"
    print(f"\n{title}\n{line}\n{fmt(head)}\n{line.replace('-', '=')}")
    for r in rows:
        print(fmt(r))
    print(line)


def mcnemar(b, c):
    n, k = b + c, min(b, c)
    return 1.0 if n == 0 else min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


def questions():
    return {q["query_id"]: q for m in ("SW", "AG", "DM")
            for q in read_jsonl(REPO / "data" / "dataset300" / f"questions_draft_{m}.jsonl")}


def heldout_ids(qs, rep):
    excluded = set(rep["counts"].get("excluded_ids", []))
    return sorted(i for i, q in qs.items() if q["case_type"] == "answerable" and q["split"] == "heldout" and i not in excluded)


def preds(folder, name):
    f = folder / f"predictions_{name}.jsonl"
    return {d["query_id"]: d["ranked_ids"] for d in read_jsonl(f)} if f.exists() else None


def engine_sample(qs, rep, n=30):
    ids = heldout_ids(qs, rep)
    return sorted(random.Random(7).sample(ids, min(n, len(ids))))


def make_engine_sheet(qs, rep, path):
    from unmochon_live.rerank import doc_title
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "question", "question_en", "correct_document", "correct_answer_says", "google_link", "bing_link"]
                   + [f"{e}_{c}" for e in ENGINES for c in ("RIGHT_DOC", "ANSWER")] + ["NOTE"])
        for i in engine_sample(qs, rep):
            q = qs[i]
            w.writerow([i, q["question"], q["question_en"], doc_title(q["source_doc_id"]), q.get("review_hint", ""),
                        "https://www.google.com/search?q=" + quote_plus(q["question"]),
                        "https://www.bing.com/search?q=" + quote_plus(q["question"])] + [""] * (2 * len(ENGINES) + 1))
    print(f"wrote {path}: fill the Y/N columns by hand, then run show_results.py with --engines")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", default="results/poster_eval_v5")
    ap.add_argument("--others", nargs="*", default=[], help="eval_known_item.py run(s) with --extra-models")
    ap.add_argument("--engines", default="", help="filled engine_compare.csv")
    ap.add_argument("--make-engine-sheet", default="", help="write the blank Google/Bing/ChatGPT sheet here")
    a = ap.parse_args()
    out = Path(a.out)
    rep = json.loads((out / "known_item_report.json").read_text(encoding="utf-8"))
    qs = questions()
    if a.make_engine_sheet:
        return make_engine_sheet(qs, rep, Path(a.make_engine_sheet))

    runs = [(rep, out)] + [(json.loads((Path(o) / "known_item_report.json").read_text(encoding="utf-8")), Path(o))
                           for o in a.others]
    def find(key, section):  # first run that scored this method (the main run wins)
        return next(((r, f) for r, f in runs if key in section(r)), (None, None))
    held = heldout_ids(qs, rep)
    ours = preds(out, OURS[2])
    gold = lambda i: qs[i]["source_clause_id"]
    hit = lambda p, i, k: gold(i) in p.get(i, [])[:k]

    # TABLE 1 - every method on the same held-out questions, same clauses
    rows = []
    for key, label, fname, ref in METHODS + [OURS]:
        src, folder = find(key, lambda r: r["answerable_by_split"]["heldout"])
        if not src:
            continue
        b, p = src["answerable_by_split"]["heldout"][key], preds(folder, fname)
        if key == OURS[0]:
            sig = "-"
        else:
            w = sum(hit(ours, i, 1) and not hit(p, i, 1) for i in held)
            l_ = sum(hit(p, i, 1) and not hit(ours, i, 1) for i in held)
            pv = mcnemar(w, l_)
            sig = (f"{pv:.4f}" if pv >= 0.0001 else "<0.0001") + (" *" if pv < 0.05 else "")
        rows.append([f"{label} {ref}".strip(), pct(b["strict_hit@1"]["rate"]), pct(b["strict_hit@5"]["rate"]),
                     f'{b["MRR@5"]:.3f}', f'{b["nDCG@10"]:.3f}', pct(b["doc_hit@1"]["rate"]),
                     f'{src["latency_per_query"][key]["median_ms"] / 1000:.2f} s', sig])
    table(f"TABLE 1. Retrieval accuracy vs published methods ({len(held)} held-out questions, same PDFs)",
          ["Method", "Hit@1", "Hit@5", "MRR@5", "nDCG@10", "PDF@1", "Time", "p-value"], rows)
    print(REFS)

    # EXTRA - robustness (for the poster text)
    typo_rows = []
    for key, label, _, ref in METHODS + [OURS]:
        src, _ = find(key, lambda r: r.get("misspelled_paired", {}))
        if src:
            t = src["misspelled_paired"][key]
            o, m = t["original_strict_hit@5"]["rate"], t["misspelled_strict_hit@5"]["rate"]
            typo_rows.append([f"{label} {ref}".strip(), pct(o), pct(m), f"{100 * (m - o):+.1f} pts"])
    pairs = rep["misspelled_paired"][OURS[0]]["pairs"]
    table(f"EXTRA A. Spelling mistakes / Banglish ({pairs} question pairs, Hit@5)",
          ["Method", "Correct spelling", "With typos", "Drop"], typo_rows)
    v2 = rep["unmochon_v2"]["flagged_not_confident"]["heldout"]
    f2 = lambda t: frac(*map(int, t.split("/")))
    af = list(map(int, v2["answerable (should be low)"].split("/")))
    table("EXTRA B. Out of scope - Unmochon, held-out",
          ["Question type", "Correct behaviour", "Result"],
          [["Unrelated (cricket, weather)", "flag 'not verified'", f2(v2["unrelated (should be high)"])],
           ["On-topic, not in our PDFs", "flag 'not verified'", f2(v2["not in our PDFs (should be high)"])],
           ["Answer is in our PDFs", "answer confidently", frac(af[1] - af[0], af[1])],
           ["Confident answers", "first clause correct", f2(rep["unmochon_v2"]["confident_and_rank1_correct"]["heldout"])]])

    # TABLE 3 - general search engines (hand-filled sheet)
    if not a.engines or not Path(a.engines).exists():
        print("\nTABLE 3. skipped (fill the engine sheet, then add --engines)")
    else:
        with open(a.engines, encoding="utf-8-sig") as f:
            sheet = list(csv.DictReader(f))
        ids = [r["id"] for r in sheet]
        yes = lambda col: sum(r.get(col, "").strip().upper() == "Y" for r in sheet)
        filled = lambda e: any(r.get(f"{e}_RIGHT_DOC", "").strip() for r in sheet)
        rows = [[e.title().replace("Chatgpt", "ChatGPT"), frac(yes(f"{e}_RIGHT_DOC"), len(sheet)),
                 frac(yes(f"{e}_ANSWER"), len(sheet))] for e in ENGINES if filled(e)]
        doc5 = sum(any(c.rsplit("_C", 1)[0] == qs[i]["source_doc_id"] for c in ours.get(i, [])[:5]) for i in ids)
        rows.append([OURS[1], frac(doc5, len(ids)), frac(sum(hit(ours, i, 5) for i in ids), len(ids))])
        table(f"TABLE 3. Unmochon vs general search engines ({len(ids)} held-out questions, top 5 results)",
              ["Search tool", "Right policy PDF in top 5", "Answer in top 5"], rows)

    print("""
METRICS
  Hit@k        the correct clause is in the top k results (Hit@1 = ranked first)
  MRR@5        average of 1/rank of the correct clause (1st=1, 2nd=0.5, 3rd=0.33)
  nDCG@10      ranking quality of the top 10; lower positions count less (0 to 1)
  PDF@1        the first result comes from the correct policy document
  Time         median search time per question
  p-value      exact McNemar test on Hit@1, Unmochon vs that method; * = p < 0.05
  Held-out     questions never used to choose any setting (an unseen exam)
  Table 3      Google/Bing/ChatGPT judged by hand; for Unmochon 'Answer' = the exact
               source clause is in the top 5 (stricter than the hand judgement)""")


if __name__ == "__main__":
    main()
