"""B1a — directional candidate generation core (pure, testable, no Chroma).

For every eligible query clause, retrieve top-K *cross-document* neighbours
from two independent lanes and emit one directional record per hit:

    {"q": <query clause_id>, "c": <candidate clause_id>, "lane": "dense"|"bm25",
     "rank": <1-based rank within lane, cross-doc only>, "score": float, "budget_k": K}

This is exactly the input format consumed by 02_candidate_consolidate.py.

Design choices (deliberate, keep them unless measured otherwise):
* Dense lane uses the embeddings ALREADY STORED in Chroma (L2-normalised here,
  cosine). No model load -> no GPU, and guaranteed identical to the live index.
* BM25 lane is a sparse-matrix re-implementation of rank_bm25.BM25Okapi with the
  clause's UNIQUE tokens as the query. Scores equal BM25Okapi.get_scores(unique
  tokens) (unit-tested). The matrix form makes all-vs-all ~1000x faster than
  calling get_scores 16k times.
* Same-document hits are excluded BEFORE taking top-K, so K means K cross-doc
  candidates (02 would drop same-doc pairs anyway, wasting budget).
* Ineligible clauses (too short: headers, page numbers) are neither queries nor
  candidates.
* Deterministic: ties broken by candidate index.
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Iterable, Iterator, List, Sequence, Tuple

import numpy as np
from scipy import sparse

Hit = Tuple[int, float]  # (candidate index, score)


# ---------------------------------------------------------------- dense lane

def l2_normalize(emb: np.ndarray) -> np.ndarray:
    emb = np.asarray(emb, dtype=np.float32)
    norms = np.linalg.norm(emb, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return emb / norms


def _topk_rows(scores: np.ndarray, k: int) -> List[List[Hit]]:
    """Top-k per row of a dense score block; -inf entries never returned."""
    out: List[List[Hit]] = []
    n = scores.shape[1]
    kk = min(k, n)
    if kk <= 0:
        return [[] for _ in range(scores.shape[0])]
    part = np.argpartition(-scores, kk - 1, axis=1)[:, :kk]
    for r in range(scores.shape[0]):
        idx = part[r]
        vals = scores[r, idx]
        order = np.lexsort((idx, -vals))  # score desc, then index asc
        row = [(int(idx[o]), float(vals[o])) for o in order if np.isfinite(vals[o])]
        out.append(row)
    return out


def _mask_block(scores: np.ndarray, q_idx: np.ndarray, doc_codes: np.ndarray,
                eligible: np.ndarray) -> None:
    """In-place: forbid same-doc candidates, self, and ineligible candidates."""
    same_doc = doc_codes[q_idx][:, None] == doc_codes[None, :]
    scores[same_doc] = -np.inf
    scores[:, ~eligible] = -np.inf


def dense_topk(emb: np.ndarray, doc_codes: np.ndarray, eligible: np.ndarray,
               k: int, block: int = 1024) -> Iterator[Tuple[int, List[Hit]]]:
    e = l2_normalize(emb)
    queries = np.flatnonzero(eligible)
    for s in range(0, len(queries), block):
        q_idx = queries[s:s + block]
        sims = e[q_idx] @ e.T
        _mask_block(sims, q_idx, doc_codes, eligible)
        for qi, hits in zip(q_idx, _topk_rows(sims, k)):
            yield int(qi), hits


# ----------------------------------------------------------------- bm25 lane

def bm25_weights(tokens: Sequence[Sequence[str]], k1: float = 1.5, b: float = 0.75,
                 epsilon: float = 0.25) -> Tuple[sparse.csr_matrix, dict]:
    """Doc-term BM25 weight matrix W (N x V), matching rank_bm25.BM25Okapi."""
    n_docs = len(tokens)
    vocab: dict = {}
    rows, cols, tfs = [], [], []
    doc_len = np.zeros(n_docs, dtype=np.float64)
    df: Counter = Counter()
    for d, toks in enumerate(tokens):
        doc_len[d] = len(toks)
        c = Counter(toks)
        for t, f in c.items():
            j = vocab.setdefault(t, len(vocab))
            rows.append(d)
            cols.append(j)
            tfs.append(f)
        df.update(c.keys())
    avgdl = float(doc_len.sum() / n_docs) if n_docs else 0.0

    # rank_bm25 Okapi idf with epsilon floor for negative idf
    idf = np.zeros(len(vocab), dtype=np.float64)
    for t, j in vocab.items():
        idf[j] = math.log(n_docs - df[t] + 0.5) - math.log(df[t] + 0.5)
    avg_idf = float(idf.mean()) if len(idf) else 0.0
    idf[idf < 0] = epsilon * avg_idf

    tf = np.asarray(tfs, dtype=np.float64)
    dl = doc_len[np.asarray(rows, dtype=np.int64)] if rows else np.zeros(0)
    denom = tf + k1 * (1 - b + b * dl / (avgdl or 1.0))
    vals = idf[np.asarray(cols, dtype=np.int64)] * tf * (k1 + 1) / denom
    w = sparse.csr_matrix((vals, (rows, cols)), shape=(n_docs, len(vocab)))
    return w, vocab


def bm25_query_matrix(tokens: Sequence[Sequence[str]], vocab: dict) -> sparse.csr_matrix:
    """Binary query matrix Q (N x V) of each clause's unique in-vocab tokens."""
    rows, cols = [], []
    for d, toks in enumerate(tokens):
        for t in set(toks):
            j = vocab.get(t)
            if j is not None:
                rows.append(d)
                cols.append(j)
    data = np.ones(len(rows), dtype=np.float64)
    return sparse.csr_matrix((data, (rows, cols)), shape=(len(tokens), len(vocab)))


def bm25_topk(tokens: Sequence[Sequence[str]], doc_codes: np.ndarray,
              eligible: np.ndarray, k: int, block: int = 512
              ) -> Iterator[Tuple[int, List[Hit]]]:
    w, vocab = bm25_weights(tokens)
    q = bm25_query_matrix(tokens, vocab)
    wt = w.T.tocsc()
    queries = np.flatnonzero(eligible)
    for s in range(0, len(queries), block):
        q_idx = queries[s:s + block]
        scores = (q[q_idx] @ wt).toarray()
        scores[scores <= 0] = -np.inf  # no shared term -> not a candidate
        _mask_block(scores, q_idx, doc_codes, eligible)
        for qi, hits in zip(q_idx, _topk_rows(scores, k)):
            yield int(qi), hits


# --------------------------------------------------------------- orchestration

def encode_docs(doc_ids: Sequence[str]) -> np.ndarray:
    codes: dict = {}
    return np.asarray([codes.setdefault(d or f"__nodoc_{i}", len(codes))
                       for i, d in enumerate(doc_ids)], dtype=np.int64)


def eligibility(texts: Sequence[str], min_chars: int) -> np.ndarray:
    return np.asarray([len((t or "").strip()) >= min_chars for t in texts], dtype=bool)


def directional_records(ids: Sequence[str], lane: str,
                        hits_iter: Iterable[Tuple[int, List[Hit]]], k: int
                        ) -> Iterator[dict]:
    for qi, hits in hits_iter:
        for rank, (ci, score) in enumerate(hits, start=1):
            yield {"q": ids[qi], "c": ids[ci], "lane": lane, "rank": rank,
                   "score": round(score, 6), "budget_k": k}
