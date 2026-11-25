"""B1a — directional candidate generation (REBUILT 2026-11-21).

The previous file in this slot was a duplicate of 02 (B1b consolidate); the
original generator was lost. This rebuild emits the directional JSONL that
02_candidate_consolidate.py reads: one line per (query clause -> candidate)
hit, per lane. Logic lives in src/unmochon_live/pt_nli/candgen.py (unit-tested).

Usage:
  python benchmarks/pipeline/01_candidate_generation.py --out data/candidates/directional.jsonl
  python benchmarks/pipeline/02_candidate_consolidate.py \
      --directional data/candidates/directional.jsonl --out data/candidates/consolidated.jsonl

Writes <out>.manifest.json with parameters and exact counts.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import CHROMA_PATH, COLLECTION, REPO_ROOT  # noqa: E402

sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT))
from unmochon_live.pt_nli import candgen  # noqa: E402
from unmochon_live.retrieval.tokenize_bn import tokenize  # noqa: E402

PIPELINE_VERSION = "candgen_b1a_v2"


def log(msg: str) -> None:
    print(msg, flush=True)


def load_corpus(page: int = 2000):
    import chromadb
    col = chromadb.PersistentClient(path=CHROMA_PATH).get_collection(COLLECTION)
    total = col.count()
    ids, texts, metas, embs = [], [], [], []
    offset = 0
    while offset < total:
        got = col.get(limit=page, offset=offset,
                      include=["documents", "metadatas", "embeddings"])
        if not got["ids"]:
            break
        ids.extend(got["ids"])
        texts.extend(d or "" for d in got["documents"])
        metas.extend(m or {} for m in got["metadatas"])
        embs.append(np.asarray(got["embeddings"], dtype=np.float32))
        offset += page
        log(f"  read {min(offset, total)}/{total}")
    return ids, texts, metas, np.vstack(embs), total


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--k-dense", type=int, default=10)
    ap.add_argument("--k-bm25", type=int, default=10)
    ap.add_argument("--min-chars", type=int, default=40,
                    help="clauses shorter than this are neither queries nor candidates")
    ap.add_argument("--limit", type=int, default=0,
                    help="debug: only use the first N clauses")
    args = ap.parse_args()

    t0 = time.time()
    log(f"opening {CHROMA_PATH} [{COLLECTION}]")
    ids, texts, metas, emb, total = load_corpus()
    if args.limit:
        ids, texts, metas, emb = ids[:args.limit], texts[:args.limit], metas[:args.limit], emb[:args.limit]
    doc_ids = [m.get("doc_id") for m in metas]
    log(f"loaded {len(ids)} clauses, emb {emb.shape} ({time.time()-t0:.1f}s)")

    doc_codes = candgen.encode_docs(doc_ids)
    eligible = candgen.eligibility(texts, args.min_chars)
    log(f"eligible clauses: {int(eligible.sum())}/{len(ids)} (min_chars={args.min_chars}); "
        f"no doc_id: {sum(1 for d in doc_ids if not d)}")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    lane_lines = collections.Counter()
    pairs, pair_scope = set(), collections.Counter()
    prog = {cid: (m.get("program_name") or None) for cid, m in zip(ids, metas)}
    mins = {cid: (m.get("ministry") or None) for cid, m in zip(ids, metas)}
    sha = hashlib.sha256()

    with open(out, "w", encoding="utf-8") as w:
        lanes = [("dense", args.k_dense,
                  lambda: candgen.dense_topk(emb, doc_codes, eligible, args.k_dense)),
                 ("bm25", args.k_bm25,
                  lambda: candgen.bm25_topk([tokenize(t) for t in texts],
                                            doc_codes, eligible, args.k_bm25))]
        for lane, k, make in lanes:
            if k <= 0:
                continue
            t = time.time()
            log(f"lane {lane}: k={k} ...")
            for rec in candgen.directional_records(ids, lane, make(), k):
                line = json.dumps(rec, ensure_ascii=False) + "\n"
                w.write(line)
                sha.update(line.encode("utf-8"))
                lane_lines[lane] += 1
                key = tuple(sorted((rec["q"], rec["c"])))
                if key not in pairs:
                    pairs.add(key)
                    a, b = key
                    if prog[a] and prog[a] == prog[b]:
                        pair_scope["same_program"] += 1
                    elif mins[a] and mins[a] == mins[b]:
                        pair_scope["same_ministry_other_program"] += 1
                    else:
                        pair_scope["cross_ministry_or_unknown"] += 1
            log(f"  {lane}: {lane_lines[lane]} lines ({time.time()-t:.1f}s)")

    manifest = {
        "pipeline_version": PIPELINE_VERSION,
        "chroma_path": CHROMA_PATH, "collection": COLLECTION,
        "collection_count": total, "clauses_used": len(ids),
        "eligible": int(eligible.sum()), "params": vars(args),
        "lines_per_lane": dict(lane_lines), "unique_pairs": len(pairs),
        "pair_scope": dict(pair_scope), "sha256": sha.hexdigest(),
        "seconds": round(time.time() - t0, 1),
    }
    Path(str(out) + ".manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    log(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
