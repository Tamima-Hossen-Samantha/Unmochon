"""Retrieval-only baselines (no routing): dense, BM25, and RRF(dense, BM25).

Writes 3 prediction files scored by score.py. action is always ANSWER_FROM_EVIDENCE,
so ONLY the retrieval metrics of these runs are meaningful (routing rows will fail by
construction). CAVEAT: gold is pooled from dense+BM25, which favours these lanes —
report them as ablations next to the full system, never alone.

python benchmarks/dataset300/predict_baselines.py --queries data/dataset300/queries_dev.jsonl \
       --out-dir data/dataset300/preds_baselines
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "src"))
from common import nfc, read_jsonl, write_jsonl  # noqa: E402
from pool_candidates import load_corpus, topk  # noqa: E402


def rrf(lists, k=60, depth=10):
    s = {}
    for lst in lists:
        for r, i in enumerate(lst, 1):
            s[i] = s.get(i, 0) + 1 / (k + r)
    return [i for i, _ in sorted(s.items(), key=lambda x: (-x[1], x[0]))][:depth]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--queries", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--model", default=os.getenv("EMBED_MODEL", "BAAI/bge-m3"))
    ap.add_argument("--k", type=int, default=10)
    a = ap.parse_args()

    from unmochon_live.pt_nli import candgen
    from unmochon_live.retrieval.tokenize_bn import tokenize as _tok
    from sentence_transformers import SentenceTransformer

    tokenize = lambda t: _tok(nfc(t))  # noqa: E731
    qs = read_jsonl(a.queries)
    ids, texts, metas, emb = load_corpus()
    qv = SentenceTransformer(a.model).encode([q["question"] for q in qs], normalize_embeddings=True,
                                             batch_size=16, show_progress_bar=True)
    if qv.shape[1] != emb.shape[1]:
        raise SystemExit("embedding dim mismatch: wrong --model")
    dense = qv @ candgen.l2_normalize(emb).T
    w, vocab = candgen.bm25_weights([tokenize(t) for t in texts])
    sparse = (candgen.bm25_query_matrix([tokenize(q["question"]) for q in qs], vocab) @ w.T.tocsc()).toarray()

    runs = {"dense": [], "bm25": [], "rrf": []}
    for qi, q in enumerate(qs):
        d, b = topk(dense[qi], 50), topk(sparse[qi], 50)
        for name, lst in (("dense", d[:a.k]), ("bm25", b[:a.k]), ("rrf", rrf([d, b], depth=a.k))):
            runs[name].append({"query_id": q["query_id"], "ranked_ids": [ids[i] for i in lst],
                               "action": "ANSWER_FROM_EVIDENCE", "run": f"baseline_{name}"})
    out = Path(a.out_dir)
    for name, rows in runs.items():
        write_jsonl(out / f"preds_{name}.jsonl", rows)
        print(f"{name}: {len(rows)} -> {out / f'preds_{name}.jsonl'}")


if __name__ == "__main__":
    main()
