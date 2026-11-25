"""Single source of truth for PT-NLI pipeline paths.

Override with environment variables instead of editing scripts:
  UNMOCHON_CHROMA      path to the ChromaDB persistent directory
  UNMOCHON_COLLECTION  collection name (default: unmochon_clauses)
  UNMOCHON_PIPE_OUT    where pipeline outputs are written

Defaults keep the historical Windows location so existing runs still work.
"""
from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

CHROMA_PATH = os.getenv("UNMOCHON_CHROMA", r"C:\unmochon_cache\chromedb_v3")
COLLECTION = os.getenv("UNMOCHON_COLLECTION", "unmochon_clauses")
PIPE_OUT = Path(os.getenv("UNMOCHON_PIPE_OUT", str(REPO_ROOT / "data" / "candidates")))
