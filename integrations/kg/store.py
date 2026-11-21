"""Serialize + load the GovKG.

Two formats:
  pickle    fast load at runtime; the production format
  JSON      human-readable, diff-able, easy to inspect for bugs

Both are written on build. Only pickle is loaded at runtime.
"""
import json
import pickle
from pathlib import Path

import networkx as nx


def save_graph(g: nx.DiGraph, out_dir) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pkl = out_dir / "govkg.pkl"
    js = out_dir / "govkg.json"

    with pkl.open("wb") as f:
        pickle.dump(g, f, protocol=pickle.HIGHEST_PROTOCOL)

    data = nx.node_link_data(g, edges="edges")
    js.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                  encoding="utf-8")

    return {"pickle": pkl, "json": js}


def load_graph(pkl_path) -> nx.DiGraph:
    with Path(pkl_path).open("rb") as f:
        return pickle.load(f)