"""Which index and model does each part of Unmochon use? Prints facts only, changes nothing.

  python tools/diag_backend.py
"""
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")


def size_mb(p: Path) -> str:
    if not p.exists():
        return "MISSING"
    total = sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else p.stat().st_size
    return f"{total / 1e6:.0f} MB"


def dim_of(model: str) -> str:
    for base in [Path(model)] + [Path(os.getenv(k, "")) for k in ("HF_HUB_CACHE", "HF_HOME", "TRANSFORMERS_CACHE")]:
        cands = [base / "config.json"] + list(base.glob(f"**/*{Path(model).name}*/**/config.json"))[:3] if str(base) else []
        for c in cands:
            if c.is_file():
                try:
                    return str(json.loads(c.read_text(encoding="utf-8")).get("hidden_size"))
                except Exception:  # noqa: BLE001
                    pass
    return "?"


print("== Evaluation / clause tooltip index (unmochon_live.retrieval.config) ==")
from unmochon_live.retrieval import config as rc  # noqa: E402
print("CHROMADB_DIR   ", rc.CHROMADB_DIR, size_mb(Path(rc.CHROMADB_DIR)))
print("BM25_INDEX_PATH", rc.BM25_INDEX_PATH, size_mb(Path(rc.BM25_INDEX_PATH)))
print("EMBED_MODEL    ", rc.EMBED_MODEL, "hidden_size:", dim_of(rc.EMBED_MODEL))
try:
    import chromadb
    col = chromadb.PersistentClient(path=str(rc.CHROMADB_DIR)).get_collection(rc.COLLECTION_NAME)
    got = col.get(limit=1, include=["embeddings"])
    print("collection     ", rc.COLLECTION_NAME, "clauses:", col.count(),
          "vector dim:", len(got["embeddings"][0]) if got["ids"] else "?")
except Exception as e:  # noqa: BLE001
    print("collection      ERROR", type(e).__name__, e)

print("\n== Live app backend (Stage 6 generation, used by run_unmochon.py) ==")
ws = Path(os.getenv("STAGE6_WORKSPACE") or ROOT / "data/stage6_workspace")
print("STAGE6_WORKSPACE", ws, "| drive:", ws.drive or "(relative)")
act = ws / "active.json"
if act.is_file():
    a = json.loads(act.read_text(encoding="utf-8"))
    gen = ws / "generations" / str(a.get("generation"))
    gen = gen if gen.exists() else next((p for p in ws.rglob(str(a.get("generation"))) if p.is_dir()), gen)
    print("active generation", a.get("generation"), "| dir:", gen)
    idx = gen / "index"
    print("index folder     ", size_mb(idx), "(copied on EVERY query)")
    sel = idx / "selected_corpus.jsonl"
    if sel.is_file():
        print("selected clauses ", sum(1 for _ in sel.open(encoding="utf-8")))
    wsj = ws / "workspace.json"
    if wsj.is_file():
        w = json.loads(wsj.read_text(encoding="utf-8"))
        print("model_path       ", w.get("model_path"), "| model_cache:", w.get("model_cache"))
else:
    print("active.json      MISSING")

print("\n== Disk speed (copy 200 MB test is skipped; timing a small read) ==")
t = time.perf_counter()
n = 0
for f in list(ws.rglob("*"))[:400]:
    if f.is_file():
        n += len(f.read_bytes()[:1_000_000])
print(f"read {n / 1e6:.0f} MB from workspace in {time.perf_counter() - t:.1f}s")
