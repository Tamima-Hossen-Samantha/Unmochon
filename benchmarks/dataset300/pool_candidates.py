"""Step 3 (GPU PC) — pool candidate evidence per question and write the REVIEW SHEET.

For each question: dense top-K (same embedding model as the index) ∪ BM25 top-K
∪ (multi_evidence) top-3 inside each compared document ∪ the source clause
∪ (optional) the system's own top-K from a predictions file.
Misspelled rows are not pooled: they inherit the gold of `variant_of`.

python benchmarks/dataset300/pool_candidates.py \
   --questions data/dataset300/questions_draft_SW.jsonl \
   --out data/dataset300/review_SW.csv [--model BAAI/bge-m3] [--k 10]

Open the CSV in Excel (UTF-8). Fill ONLY the yellow columns:
  RELEVANT     Y = this clause answers (part of) the question, N = no
  QUESTION_OK  on the first row of each question: Y keep / N drop / E edited (put fix in NOTE)
               / M = sensible question but NO clause in the list answers it (moves to 'not indexed')
  ANSWER       on the first row: short correct answer, in your words, from the Y clauses
  REVIEWER     your initials
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "benchmarks" / "pipeline"))
sys.path.insert(0, str(REPO / "src"))
from common import nfc, read_jsonl  # noqa: E402

COLUMNS = ["query_id", "case_type", "ministry", "split", "question", "question_en",
           "review_hint", "review_check", "cand_no", "lanes", "is_source", "clause_id",
           "doc_id", "page", "clause_text", "RELEVANT", "QUESTION_OK", "ANSWER",
           "REVIEWER", "NOTE"]


def load_corpus():
    from _paths import CHROMA_PATH, COLLECTION
    import chromadb
    col = chromadb.PersistentClient(path=CHROMA_PATH).get_collection(COLLECTION)
    total, off = col.count(), 0
    ids, texts, metas, embs = [], [], [], []
    while off < total:
        got = col.get(limit=2000, offset=off, include=["documents", "metadatas", "embeddings"])
        if not got["ids"]:
            break
        ids += got["ids"]
        texts += [t or "" for t in got["documents"]]
        metas += [m or {} for m in got["metadatas"]]
        embs.append(np.asarray(got["embeddings"], dtype=np.float32))
        off += 2000
    return ids, texts, metas, np.vstack(embs)


def topk(scores: np.ndarray, k: int, mask: np.ndarray | None = None) -> list[int]:
    s = scores.copy()
    if mask is not None:
        s[~mask] = -np.inf
    k = min(k, int(np.isfinite(s).sum()))
    if k <= 0:
        return []
    idx = np.argpartition(-s, k - 1)[:k]
    return [int(i) for i in idx[np.argsort(-s[idx], kind="stable")] if np.isfinite(s[i]) and s[i] > 0]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--questions", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default=os.getenv("EMBED_MODEL", "BAAI/bge-m3"))
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--k-negative", type=int, default=5, help="pool size for missing/unrelated")
    ap.add_argument("--system-predictions", action="append", default=[],
                    help="predictions jsonl to add a system's top-k (repeatable: one per retrieval variant)")
    a = ap.parse_args()

    from unmochon_live.pt_nli import candgen
    from unmochon_live.retrieval.tokenize_bn import tokenize as _tok
    from sentence_transformers import SentenceTransformer

    def tokenize(t):
        return _tok(nfc(t))

    qs = [q for q in read_jsonl(a.questions) if q["case_type"] != "misspelled"]
    print(f"pooling {len(qs)} questions (misspelled rows inherit gold)")
    ids, texts, metas, emb = load_corpus()
    pos = {nfc(cid): i for i, cid in enumerate(ids)}
    doc_ids = np.asarray([nfc(m.get("doc_id") or "") for m in metas], dtype=object)
    print(f"corpus {len(ids)} clauses, stored dim {emb.shape[1]}")

    model = SentenceTransformer(a.model)
    qv = model.encode([q["question"] for q in qs], normalize_embeddings=True,
                      batch_size=16, show_progress_bar=True)
    if qv.shape[1] != emb.shape[1]:
        raise SystemExit(f"model {a.model} dim {qv.shape[1]} != index dim {emb.shape[1]}: wrong --model")
    dense = qv @ candgen.l2_normalize(emb).T

    w, vocab = candgen.bm25_weights([tokenize(t) for t in texts])
    qm = candgen.bm25_query_matrix([tokenize(q["question"]) for q in qs], vocab)
    sparse = (qm @ w.T.tocsc()).toarray()

    system = {}  # query_id -> [(lane_name, ranked_ids), ...]
    for path in a.system_predictions:
        for p in read_jsonl(path):
            system.setdefault(p["query_id"], []).append((p.get("run") or Path(path).stem, p["ranked_ids"]))

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    n_rows = 0
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=COLUMNS)
        wr.writeheader()
        for qi, q in enumerate(qs):
            k = a.k if q["case_type"] in ("answerable", "multi_evidence") else a.k_negative
            lanes: dict[int, list[str]] = {}

            def add(i, lane):
                lanes.setdefault(i, [])
                if lane not in lanes[i]:
                    lanes[i].append(lane)
            for i in topk(dense[qi], k):
                add(i, "dense")
            for i in topk(sparse[qi], k):
                add(i, "bm25")
            for d in q.get("compare_docs") or []:
                m = doc_ids == nfc(d)
                if not m.any():
                    print(f"  WARN {q['query_id']}: compare doc not in index: {d}")
                for i in topk(dense[qi], 3, m):
                    add(i, f"doc:{d[:20]}")
            if nfc(q.get("source_clause_id")) in pos:
                add(pos[nfc(q["source_clause_id"])], "source")
            elif q.get("source_clause_id"):
                print(f"  WARN {q['query_id']}: source clause not in index: {q['source_clause_id']}")
            for run_name, ranked in system.get(q["query_id"], []):
                for cid in ranked[:a.k]:
                    if nfc(cid) in pos:
                        add(pos[nfc(cid)], "sys:" + run_name.split()[0].lower())
            order = sorted(lanes, key=lambda i: (-float(dense[qi][i]), i))
            for n, i in enumerate(order, 1):
                wr.writerow({
                    "query_id": q["query_id"], "case_type": q["case_type"], "ministry": q["ministry"],
                    "split": q["split"], "question": q["question"] if n == 1 else "",
                    "question_en": q.get("question_en", "") if n == 1 else "",
                    "review_hint": q.get("review_hint", "") if n == 1 else "",
                    "review_check": q.get("review_check", "") if n == 1 else "",
                    "cand_no": n, "lanes": "+".join(lanes[i]),
                    "is_source": "Y" if nfc(ids[i]) == nfc(q.get("source_clause_id")) else "",
                    "clause_id": ids[i], "doc_id": metas[i].get("doc_id"),
                    "page": metas[i].get("page_number"),
                    "clause_text": " ".join(texts[i].split())[:900],
                })
                n_rows += 1
    print(f"wrote {n_rows} candidate rows for {len(qs)} questions -> {out}")
    print(f"avg pool size: {n_rows / max(1, len(qs)):.1f}")


if __name__ == "__main__":
    main()
