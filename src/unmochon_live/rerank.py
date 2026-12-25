"""Second-stage reranking used by BOTH the app (UI/app.py) and the evaluation, so what is
measured is what is served.

  candidates  hybrid top 30, optionally united with dense top 30 ("union")
  reranker    a cross-encoder reads (question, clause) pairs; optionally the clause is prefixed
              with its document title ("title") and Bangla digits are written as 0-9 ("numbers")
  confident   best score >= threshold; below it the app still shows the clauses, with a
              "could not verify" warning and an offer to search official websites

Settings (which options, threshold) are chosen on the DEV questions by eval_known_item.py and
stored in config/reranker.json; the app reads that file.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config" / "reranker.json"
POOL = 30
_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


def numbers(text: str) -> str:
    return (text or "").translate(_BN_DIGITS)


@lru_cache(maxsize=1)
def _doc_meta():
    p = ROOT / "data" / "doc_metadata.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def doc_title(doc_id: str) -> str:
    """Human title of a document: doc_metadata display_name, else the file name made readable."""
    d = doc_id or ""
    m = _doc_meta().get(d) or _doc_meta().get(d.removesuffix(".pdf")) or {}
    if m.get("display_name"):
        return m["display_name"]
    d = re.sub(r"\.pdf$", "", d, flags=re.I)
    d = re.sub(r"_v\d+$", "", d)
    d = re.sub(r"_\d{2}_(Policy|Gazette|Circular|Webpage|Law)$", "", d)
    return re.sub(r"[_\s]+", " ", d).strip()


def candidates(retriever, query: str, pool: str = "rrf", k: int = POOL):
    """Hybrid top k, or hybrid top k united with dense top k (dense-only ones appended)."""
    from .retrieval.query_expansion import expand
    cands = retriever.search(query, top_k=k)
    if pool != "union":
        return cands
    have = {c["id"] for c in cands}
    extra = [i for i in retriever._dense(expand(query), k) if i not in have]
    if extra:
        g = retriever.collection.get(ids=extra, include=["documents", "metadatas"])
        by = {i: (t, m or {}) for i, t, m in zip(g["ids"], g["documents"], g["metadatas"])}
        cands = cands + [{"id": i, "text": by[i][0], "doc_id": by[i][1].get("doc_id", ""),
                          "ministry": by[i][1].get("ministry", ""), "page": by[i][1].get("page_number", 0),
                          "bbox": by[i][1].get("bbox", ""), "rrf_score": 0.0, "dense_only": True}
                         for i in extra if i in by]
    return cands


def pair_text(c, title: bool, nums: bool) -> str:
    t = (c.get("text") or "")[:2000]
    if title:
        t = f"{doc_title(c.get('doc_id', ''))}: {t}"
    return numbers(t) if nums else t


def score(cross, query: str, cands, title=False, nums=False):
    if not cands:
        return []
    q = numbers(query) if nums else query
    return [float(s) for s in cross.predict([(q, pair_text(c, title, nums)) for c in cands], batch_size=32)]


def load_cross(model: str):
    from sentence_transformers import CrossEncoder
    cross = CrossEncoder(model, max_length=512)
    try:
        import torch
        if torch.cuda.is_available():
            cross.model.half()  # same ranking in practice, ~2x faster
    except Exception:  # noqa: BLE001
        pass
    return cross


class Reranker:
    """The deployed second stage, configured from config/reranker.json."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.cross = load_cross(cfg["model"])

    @classmethod
    def from_config(cls, path: Path = CONFIG):
        try:
            cfg = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return cls(cfg) if cfg.get("enabled", True) and cfg.get("model") else None

    def rank(self, retriever, query: str, k: int):
        """Top k clauses (best first) with 'rerank_score', and whether the best one is confident."""
        cands = candidates(retriever, query, self.cfg.get("pool", "rrf"))
        s = score(self.cross, query, cands, self.cfg.get("title", False), self.cfg.get("numbers", False))
        for c, x in zip(cands, s):
            c["rerank_score"] = x
        cands.sort(key=lambda c: -c["rerank_score"])
        return cands[:k], bool(cands) and cands[0]["rerank_score"] >= self.cfg.get("threshold", float("-inf"))
