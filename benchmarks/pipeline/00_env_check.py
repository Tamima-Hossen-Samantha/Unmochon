"""B0 — environment + index fact sheet. Read-only. Paste the full output back.

Answers, with exact numbers:
  * does the index open, how many clauses / docs, per-ministry split
  * which metadata keys exist (is there a bbox? page? doc_id?)
  * are stored embeddings present and what dimension
  * do the fixture clause IDs used by 04/05 exist
  * are previous candidate-generation outputs lying around
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import CHROMA_PATH, COLLECTION, PIPE_OUT, REPO_ROOT  # noqa: E402

FIXTURE_IDS = [
    "SW_INST_2011_06_Policy_v1_C0002",
    "013-057_C0071",
    "SOCIALMin_DisaAllow_2025_01_Policy_v1_C0029",
    "SW_HSS_2020_00_Policy_v1_C0053",
    "SW_DA_edu_2013_00_Policy_v1_C0030",
]


def main() -> None:
    print("python:", sys.version.split()[0])
    for mod in ("chromadb", "numpy", "scipy", "rank_bm25", "torch", "transformers",
                "sentence_transformers"):
        try:
            m = __import__(mod)
            print(f"  {mod}: {getattr(m, '__version__', '?')}")
        except Exception as e:  # noqa: BLE001
            print(f"  {mod}: MISSING ({type(e).__name__})")
    try:
        import torch
        print("  cuda:", torch.cuda.is_available(),
              torch.cuda.get_device_name(0) if torch.cuda.is_available() else "")
    except Exception:
        pass

    print("\nCHROMA_PATH:", CHROMA_PATH, "exists:", Path(CHROMA_PATH).exists())
    import chromadb
    col = chromadb.PersistentClient(path=CHROMA_PATH).get_collection(COLLECTION)
    total = col.count()
    print("collection:", COLLECTION, "count:", total)

    key_counts = collections.Counter()
    ministries = collections.Counter()
    docs = set()
    bbox_examples = []
    offset = 0
    while offset < total:
        got = col.get(limit=2000, offset=offset, include=["metadatas"])
        if not got["ids"]:
            break
        for cid, m in zip(got["ids"], got["metadatas"]):
            m = m or {}
            key_counts.update(m.keys())
            ministries[m.get("ministry") or "<none>"] += 1
            if m.get("doc_id"):
                docs.add(m["doc_id"])
            for k in m:
                if "bbox" in k.lower() and len(bbox_examples) < 3:
                    bbox_examples.append((cid, k, str(m[k])[:200]))
        offset += 2000

    print("distinct doc_id:", len(docs))
    print("clauses per ministry:", dict(ministries))
    print("\nmetadata keys (key: clauses-having-it / total):")
    for k, v in sorted(key_counts.items()):
        print(f"  {k}: {v}/{total}")
    print("bbox examples:", bbox_examples or "NONE — no metadata key containing 'bbox'")

    sample = col.get(limit=2, include=["metadatas", "embeddings", "documents"])
    embs = sample.get("embeddings")
    dim = len(embs[0]) if embs is not None and len(embs) else 0
    print("\nstored embedding dim:", dim)
    print("sample metadata:", json.dumps(sample["metadatas"][0], ensure_ascii=False)[:1500])

    got = col.get(ids=FIXTURE_IDS, include=[])
    present = set(got["ids"])
    print("\nfixture clause ids present:")
    for cid in FIXTURE_IDS:
        print(f"  {'OK     ' if cid in present else 'MISSING'} {cid}")

    print("\nprevious candidate outputs:")
    for root in {PIPE_OUT, REPO_ROOT / "data", Path(CHROMA_PATH).parent}:
        if root.exists():
            for p in root.rglob("*.jsonl"):
                if any(t in p.name.lower() for t in ("direction", "cand", "pair")):
                    print(f"  {p}  {p.stat().st_size} bytes")
    print("\nDONE")


if __name__ == "__main__":
    main()
