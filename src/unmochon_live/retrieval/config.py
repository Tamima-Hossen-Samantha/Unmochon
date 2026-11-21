"""Retrieval configuration, resolved from environment with fallbacks.

Capstone B hardcoded "G:\BD-Policy-RAG-System\data\..." in this file,
which broke the moment the project moved folders. This version reads
from the environment and falls back to paths relative to the project
root, so the same code works on any machine without edits.

Environment variables (all optional, usual overrides for a dev env):
  CHROMADB_DIR         - path to ChromaDB persistent store
  CHROMA_COLLECTION    - collection name inside Chroma
  EMBED_MODEL          - sentence-transformers model id
  BM25_INDEX_PATH      - path to the pickled BM25 index
  CANDIDATES_PER_RETRIEVER - how many hits each retriever returns
                             before fusion (default 50)
  RRF_K                - RRF constant k (default 60, from the paper)
"""

import os
from pathlib import Path

# Project root = three levels up from this file:
# src/unmochon_live/retrieval/config.py -> src/unmochon_live/retrieval
#                                       -> src/unmochon_live
#                                       -> src
#                                       -> <project root>
_PROJECT_ROOT = Path(__file__).resolve().parents[3]

# Honor UNMOCHON_HOME from run_unmochon.py if set, otherwise derive.
_ROOT = Path(os.environ.get("UNMOCHON_HOME", _PROJECT_ROOT)).resolve()


def _env_path(key: str, default: Path) -> Path:
    """Read a filesystem path from env, resolving relative to project
    root so .env can use short paths like 'data/chromedb'."""
    raw = os.environ.get(key, "").strip()
    if not raw:
        return default.resolve()
    p = Path(raw)
    if not p.is_absolute():
        p = _ROOT / p
    return p.resolve()


# --- indexes ---
CHROMADB_DIR: Path = _env_path("CHROMADB_DIR", _ROOT / "data" / "chromedb")
BM25_INDEX_PATH: Path = _env_path(
    "BM25_INDEX_PATH", _ROOT / "data" / "bm25_index.pkl"
)

# --- names ---
COLLECTION_NAME: str = os.environ.get(
    "CHROMA_COLLECTION", "unmochon_clauses"
)
EMBED_MODEL: str = os.environ.get(
    "EMBED_MODEL", "paraphrase-multilingual-MiniLM-L12-v2"
)

# --- retrieval tuning ---
CANDIDATES_PER_RETRIEVER: int = int(
    os.environ.get("CANDIDATES_PER_RETRIEVER", "50")
)
RRF_K: int = int(os.environ.get("RRF_K", "60"))