"""Why did the SW_006 probe MISS? Diagnosis only — unbounded rank of the expected
hit per lane, plus both clause texts so we can judge if the anchor is sensible."""
from pathlib import Path
import json, pickle, sys
import chromadb
REPO = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(REPO))
try:
    from unmochon_live.retrieval.shared import to_ascii_digits
    from unmochon_live.retrieval.tokenize_bn import tokenize
except ImportError:
    from src.unmochon_live.retrieval.shared import to_ascii_digits
    from src.unmochon_live.retrieval.tokenize_bn import tokenize

import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(_P(__file__).resolve().parent)); import _paths  # noqa: E402
CHROMA = _paths.CHROMA_PATH; COLL = _paths.COLLECTION
BM25   = __import__("os").getenv("UNMOCHON_BM25", r"C:\unmochon_cache\bm25_index_v3.pkl")
SPLIT  = REPO / "data" / "benchmark" / "holdout_split_v1.json"
Q = "SocialMin_OldAgeAll_2013_00_Policy_v1.pdf_C0015"
T = "SW_MULTI_2025_10_Circular_v2_C0001"

holdout = set(json.loads(SPLIT.read_text(encoding="utf-8"))["holdout_doc_ids"])
col = chromadb.PersistentClient(path=CHROMA).get_collection(COLL)
g = col.get(ids=[Q, T], include=["documents", "metadatas", "embeddings"])
if len(g["ids"]) < 2:
    sys.exit(f"missing clause_id(s); got {g['ids']}")
by = {cid: (doc, meta, emb) for cid, doc, meta, emb in
      zip(g["ids"], g["documents"], g["metadatas"], g["embeddings"])}
qdoc = by[Q][1]["doc_id"]

# dense: rank of T among non-holdout, non-same-doc, searched deep
res = col.query(query_embeddings=[list(by[Q][2])], n_results=3000,
                where={"doc_id": {"$nin": list(holdout) + [qdoc]}}, include=["distances"])
ids = res["ids"][0]
d_rank = (ids.index(T) + 1) if T in ids else None

# bm25: rank of T among eligible, score>0
with open(BM25, "rb") as f: bo = pickle.load(f)
model, bids = bo["bm25"], list(bo["ids"])
meta_all = col.get(include=["metadatas"])
doc_of = {cid: (m or {}).get("doc_id") for cid, m in zip(meta_all["ids"], meta_all["metadatas"])}
elig = {cid for cid in bids if doc_of.get(cid) not in holdout and doc_of.get(cid) != qdoc}
scores = model.get_scores(tokenize(to_ascii_digits(by[Q][0])))
ranked = [cid for cid, s in sorted(zip(bids, scores), key=lambda x: -x[1]) if s > 0 and cid in elig]
b_rank = (ranked.index(T) + 1) if T in ranked else None

print(f"Q {Q}\n  doc={qdoc} prog={by[Q][1].get('program_name')} date={by[Q][1].get('circular_date_excel')}")
print(f"  text: {by[Q][0][:220]!r}")
print(f"T {T}\n  doc={by[T][1]['doc_id']} prog={by[T][1].get('program_name')} date={by[T][1].get('circular_date_excel')}")
print(f"  text: {by[T][0][:220]!r}")
print(f"\ndense rank of T (depth 3000): {d_rank}")
print(f"bm25  rank of T (eligible, score>0): {b_rank}  (nonzero-eligible bm25 hits={len(ranked)})")