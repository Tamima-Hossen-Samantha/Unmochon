"""Hybrid retrieval: BM25 + dense vectors, fused with RRF.

Dense search finds clauses that mean the same thing in different
words. BM25 finds exact matches, which matters here because policy
text is full of memo numbers, amounts and ages that must match
precisely. Neither alone is enough, so both run and RRF merges the
rankings.

Queries pass through a Bengali policy-domain synonym expander before
retrieval. User vocabulary (বয়সসীমা, আয়সীমা) rarely matches the
wording used in actual policy clauses (বছর, আয়), and the multilingual
embedding model does not bridge that gap reliably.

Bilingual queries: English -> Bengali translation is done by the
CALLER before calling search(). Intent detection also needs the
translated query, so translation must happen up the stack - doing it
here would mean intent classification sees English while retrieval
sees Bengali, breaking intent detection on English queries.
"""

from __future__ import annotations

import pickle
from typing import Any

import chromadb
from sentence_transformers import SentenceTransformer

from . import config
from .query_expansion import expand
from .tokenize_bn import tokenize


class HybridRetriever:
    """Loads both indexes once and answers queries against them.

    Intended to live for the lifetime of the server process - loading
    the embedder and BM25 payload is expensive and should happen once
    at startup, not per query.
    """

    def __init__(self) -> None:
        self._client = chromadb.PersistentClient(path=str(config.CHROMADB_DIR))
        self.collection = self._client.get_collection(config.COLLECTION_NAME)

        self.model = SentenceTransformer(config.EMBED_MODEL)

        with open(config.BM25_INDEX_PATH, "rb") as f:
            payload = pickle.load(f)
        self._bm25 = payload["bm25"]
        self._bm25_ids: list[str] = payload["ids"]
        # id -> position in BM25 arrays, so we can filter sparse results
        # by allowed id set without a linear scan every query.
        self._bm25_id_to_pos = {
            doc_id: i for i, doc_id in enumerate(self._bm25_ids)
        }

    # ------------------------------------------------------------------
    # internal retrievers
    # ------------------------------------------------------------------

    def _dense(
        self,
        query: str,
        k: int,
        where: dict | None = None,
    ) -> list[str]:
        emb = self.model.encode([query]).tolist()
        res = self.collection.query(
            query_embeddings=emb,
            n_results=k,
            where=where,
        )
        return res["ids"][0]

    def _sparse(
        self,
        query: str,
        k: int,
        allowed_ids: set[str] | None = None,
    ) -> list[str]:
        """BM25 search. Returns ids in rank order.

        allowed_ids restricts results to a specific set (e.g. one
        ministry). Filtering happens BEFORE k-truncation - otherwise
        a query could return fewer than k allowed results even though
        more exist further down the full ranking.
        """
        tokens = tokenize(query)
        if not tokens:
            return []

        scores = self._bm25.get_scores(tokens)
        ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)

        out: list[str] = []
        for i in ranked:
            if scores[i] <= 0:
                break
            doc_id = self._bm25_ids[i]
            if allowed_ids is not None and doc_id not in allowed_ids:
                continue
            out.append(doc_id)
            if len(out) >= k:
                break
        return out

    def _get_allowed_ids(self, where: dict | None) -> set[str] | None:
        """Ask ChromaDB which ids match the metadata filter so BM25
        can be restricted to the same set before fusion. Pulling ids
        only (no documents/embeddings) keeps this cheap even at scale.
        """
        if where is None:
            return None
        got = self.collection.get(where=where, include=[])
        return set(got["ids"])

    @staticmethod
    def _rrf(rankings: list[list[str]], k: int) -> list[tuple[str, float]]:
        """Reciprocal Rank Fusion.

        Each list contributes 1/(k + rank) to every id it contains. A
        document ranked well by both retrievers beats one ranked highly
        by only one - which is the whole point of running both.
        """
        scores: dict[str, float] = {}
        for ranking in rankings:
            for rank, doc_id in enumerate(ranking, start=1):
                scores[doc_id] = scores.get(doc_id, 0) + 1.0 / (k + rank)
        return sorted(scores.items(), key=lambda x: x[1], reverse=True)

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def search(
        self,
        query: str,
        top_k: int = 10,
        ministry: str | None = None,
        exclude_tables: bool = False,
    ) -> list[dict[str, Any]]:
        """Run both retrievers, fuse, and return results with metadata.

        Query is expected to already be in Bengali (caller translates
        if the user typed English). See module docstring for why.

        ministry        restricts to one ministry, e.g. "Social Welfare"
        exclude_tables  drops table documents from the dense side
        """
        # Expand with domain synonyms BEFORE retrieval so both BM25 and
        # dense see the enriched form. Original query terms are kept.
        query = expand(query)

        where: dict = {}
        if ministry:
            where["ministry"] = ministry
        if exclude_tables:
            where["is_table"] = False
        active_where = where or None

        n = config.CANDIDATES_PER_RETRIEVER

        # Resolve allowed ids ONCE, then apply to both retrievers.
        allowed_ids = self._get_allowed_ids(active_where)

        dense_ids = self._dense(query, n, where=active_where)
        sparse_ids = self._sparse(query, n, allowed_ids=allowed_ids)

        fused = self._rrf([dense_ids, sparse_ids], config.RRF_K)
        top_ids = [doc_id for doc_id, _ in fused[:top_k]]
        if not top_ids:
            return []

        got = self.collection.get(
            ids=top_ids, include=["documents", "metadatas"]
        )
        # ChromaDB returns these in its own order, so rebuild the
        # ranking we actually asked for.
        by_id = {
            i: (d, m)
            for i, d, m in zip(got["ids"], got["documents"], got["metadatas"])
        }
        score_by_id = dict(fused)

        results: list[dict[str, Any]] = []
        for doc_id in top_ids:
            if doc_id not in by_id:
                continue
            text, meta = by_id[doc_id]
            results.append(
                {
                    "id": doc_id,
                    "text": text,
                    "rrf_score": score_by_id[doc_id],
                    "in_dense": doc_id in dense_ids,
                    "in_sparse": doc_id in sparse_ids,
                    "ministry": meta.get("ministry", ""),
                    "doc_id": meta.get("doc_id", ""),
                    "page": meta.get("page_number", 0),
                    "bbox": meta.get("bbox", ""),
                    "is_table": meta.get("is_table", False),
                }
            )
        return results