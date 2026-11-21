"""Freeze the v3 ChromaDB + BM25 + GovKG snapshot — v2.

Hard fails if any artifact is missing or if BM25 clause IDs do not match
ChromaDB exactly. Hashes file bytes for BM25 and GovKG, hashes content+metadata
for ChromaDB (not just IDs — OCR fixes and metadata updates leave IDs intact).
Produces a single snapshot_fingerprint that downstream split and scoring scripts
bind to. Refuses to overwrite an existing snapshot unless --force is passed.

Usage:
  python freeze_v3_snapshot.py                               # default paths, write if new
  python freeze_v3_snapshot.py --chroma PATH --bm25 PATH --govkg PATH
  python freeze_v3_snapshot.py --force                       # overwrite existing (recomputes fingerprint)
"""
from pathlib import Path
import argparse
import hashlib
import json
import pickle
import sys
from datetime import datetime

import chromadb

DEFAULTS = {
    "chroma_path": r"C:\unmochon_cache\chromedb_v3",
    "collection": "unmochon_clauses",
    "bm25_path": r"C:\unmochon_cache\bm25_index_v3.pkl",
    "govkg_path": r"G:\Capston\Unmochon\data\govkg\govkg.pkl",
    "output_path": r"data\benchmark\frozen_snapshot_v3.json",
}


def die(msg: str, code: int = 2):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def hash_chroma_content(collection) -> dict:
    """Hash IDs, document text, and metadata values separately so downstream
    scripts can tell which part changed between snapshots."""
    rows = collection.get(include=["documents", "metadatas", "embeddings"])
    ids = rows["ids"]
    docs = rows["documents"] or [""] * len(ids)
    metas = rows["metadatas"] or [{}] * len(ids)

    # Sort by id for deterministic hash
    order = sorted(range(len(ids)), key=lambda i: ids[i])
    sorted_ids = [ids[i] for i in order]
    sorted_docs = [docs[i] or "" for i in order]
    sorted_metas = [metas[i] or {} for i in order]

    # Serialize metadata deterministically (sort keys)
    meta_strs = [json.dumps(m, sort_keys=True, ensure_ascii=False) for m in sorted_metas]

    id_hash = sha256_text("\n".join(sorted_ids))
    doc_hash = sha256_text("\n".join(sorted_docs))
    meta_hash = sha256_text("\n".join(meta_strs))

       # Verify embedding dim from one row
    embed_dim = None
    embeds = rows.get("embeddings")
    if embeds is not None and len(embeds) > 0:
        first = embeds[0]
        if first is not None:
            embed_dim = int(len(first))

    all_meta_keys = sorted({k for m in sorted_metas for k in m.keys()})
    doc_ids = sorted({m.get("doc_id") for m in sorted_metas if m.get("doc_id")})

    return {
        "clause_count": len(ids),
        "doc_id_count": len(doc_ids),
        "doc_ids": doc_ids,
        "clause_ids": sorted_ids,
        "id_hash": id_hash,
        "document_text_hash": doc_hash,
        "metadata_hash": meta_hash,
        "metadata_fields_present": all_meta_keys,
        "embedding_dim_observed": embed_dim,
    }


def extract_bm25_clause_ids(bm25_obj) -> list[str]:
    """Try common BM25 artifact structures. Fails loudly if unrecognized."""
    if isinstance(bm25_obj, dict):
        # Could be {clause_id: tokens} or {clause_id: {"tokens": ..., ...}} or
        # a wrapper {"clause_ids": [...], "bm25": ...}
        if "clause_ids" in bm25_obj and isinstance(bm25_obj["clause_ids"], list):
            return sorted(bm25_obj["clause_ids"])
        if "ids" in bm25_obj and isinstance(bm25_obj["ids"], list):
            return sorted(bm25_obj["ids"])
        # Otherwise assume keys ARE clause IDs
        return sorted(str(k) for k in bm25_obj.keys())
    for attr in ("clause_ids", "corpus_ids", "ids", "doc_ids"):
        if hasattr(bm25_obj, attr):
            return sorted(getattr(bm25_obj, attr))
    die(
        f"Could not extract clause IDs from BM25 artifact of type {type(bm25_obj).__name__}. "
        f"Inspect the pickle and tell Claude its structure."
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chroma", default=DEFAULTS["chroma_path"])
    ap.add_argument("--collection", default=DEFAULTS["collection"])
    ap.add_argument("--bm25", default=DEFAULTS["bm25_path"])
    ap.add_argument("--govkg", default=DEFAULTS["govkg_path"])
    ap.add_argument("--output", default=DEFAULTS["output_path"])
    ap.add_argument("--force", action="store_true", help="Overwrite existing snapshot even if fingerprint matches.")
    args = ap.parse_args()

    chroma_path = Path(args.chroma)
    bm25_path = Path(args.bm25)
    govkg_path = Path(args.govkg)
    output_path = Path(args.output)

    # Hard-fail on missing artifacts
    if not chroma_path.exists():
        die(f"ChromaDB path not found: {chroma_path}")
    if not bm25_path.exists():
        die(f"BM25 pickle not found: {bm25_path}")
    if not govkg_path.exists():
        die(f"GovKG pickle not found: {govkg_path}")

    print(f"ChromaDB: {chroma_path}\\{args.collection}")
    client = chromadb.PersistentClient(path=str(chroma_path))
    collection = client.get_collection(args.collection)

    print("Hashing ChromaDB content and metadata...")
    chroma_fp = hash_chroma_content(collection)
    print(f"  clauses:     {chroma_fp['clause_count']}")
    print(f"  doc_ids:     {chroma_fp['doc_id_count']}")
    print(f"  embed dim:   {chroma_fp['embedding_dim_observed']}")
    if chroma_fp["embedding_dim_observed"] not in (1024, None):
        die(f"Expected bge-m3 1024-dim embeddings, got {chroma_fp['embedding_dim_observed']}.")

    print(f"BM25: {bm25_path}")
    with open(bm25_path, "rb") as f:
        bm25_obj = pickle.load(f)
    bm25_clause_ids = extract_bm25_clause_ids(bm25_obj)
    bm25_file_hash = sha256_file(bm25_path)
    print(f"  BM25 clause count: {len(bm25_clause_ids)}")
    print(f"  BM25 file sha256:  {bm25_file_hash[:16]}...")

    # Parity check
    chroma_ids_set = set(chroma_fp["clause_ids"])
    bm25_ids_set = set(bm25_clause_ids)
    in_chroma_only = chroma_ids_set - bm25_ids_set
    in_bm25_only = bm25_ids_set - chroma_ids_set
    if in_chroma_only or in_bm25_only:
        print(f"  ChromaDB-only IDs: {len(in_chroma_only)}")
        print(f"  BM25-only IDs:     {len(in_bm25_only)}")
        for cid in sorted(in_chroma_only)[:5]:
            print(f"    [chroma-only] {cid}")
        for cid in sorted(in_bm25_only)[:5]:
            print(f"    [bm25-only]   {cid}")
        die("BM25 and ChromaDB clause IDs do not match. Rebuild BM25 against this ChromaDB before freezing.")
    print("  BM25 and ChromaDB clause IDs match exactly.")

    print(f"GovKG: {govkg_path}")
    with open(govkg_path, "rb") as f:
        g = pickle.load(f)
    govkg_file_hash = sha256_file(govkg_path)
    graph_type = type(g).__name__
    edge_types = set()
    for _u, _v, data in g.edges(data=True):
        et = data.get("type") or data.get("relation") or data.get("edge_type") or data.get("label")
        if et:
            edge_types.add(et)
    govkg_fp = {
        "path": str(govkg_path),
        "file_sha256": govkg_file_hash,
        "graph_type": graph_type,
        "nodes": g.number_of_nodes(),
        "edges": g.number_of_edges(),
        "edge_types_observed": sorted(edge_types),
    }
    print(f"  type: {graph_type}, nodes: {govkg_fp['nodes']}, edges: {govkg_fp['edges']}")
    print(f"  edge types: {govkg_fp['edge_types_observed']}")
    print(f"  file sha256: {govkg_file_hash[:16]}...")

    # Combined fingerprint
    fingerprint_input = "\n".join([
        f"chroma:{chroma_fp['id_hash']}",
        f"chroma_docs:{chroma_fp['document_text_hash']}",
        f"chroma_meta:{chroma_fp['metadata_hash']}",
        f"bm25:{bm25_file_hash}",
        f"govkg:{govkg_file_hash}",
    ])
    fingerprint = sha256_text(fingerprint_input)
    print(f"\nSnapshot fingerprint: {fingerprint}")

    snapshot = {
        "version": "v3",
        "frozen_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "snapshot_fingerprint": fingerprint,
        "chromadb": {
            "path": str(chroma_path),
            "collection": args.collection,
            "embedding_model_expected": "BAAI/bge-m3",
            "embedding_dim_expected": 1024,
            "embedding_dim_observed": chroma_fp["embedding_dim_observed"],
            "clause_count": chroma_fp["clause_count"],
            "doc_id_count": chroma_fp["doc_id_count"],
            "id_hash": chroma_fp["id_hash"],
            "document_text_hash": chroma_fp["document_text_hash"],
            "metadata_hash": chroma_fp["metadata_hash"],
            "metadata_fields_present": chroma_fp["metadata_fields_present"],
        },
        "bm25": {
            "path": str(bm25_path),
            "file_sha256": bm25_file_hash,
            "clause_count": len(bm25_clause_ids),
            "parity_with_chromadb": "exact",
        },
        "govkg": govkg_fp,
    }

    # Refuse to overwrite unless --force
    if output_path.exists():
        with open(output_path, "r", encoding="utf-8") as f:
            existing = json.load(f)
        if existing.get("snapshot_fingerprint") == fingerprint and not args.force:
            print(f"\nExisting snapshot at {output_path} matches current fingerprint. No write.")
            sys.exit(0)
        if existing.get("snapshot_fingerprint") != fingerprint and not args.force:
            print(
                f"\nERROR: snapshot at {output_path} has different fingerprint:\n"
                f"  existing: {existing.get('snapshot_fingerprint')}\n"
                f"  current:  {fingerprint}\n"
                f"Bump to v4 (change output path) or re-run with --force if you intend to replace."
            )
            sys.exit(3)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, ensure_ascii=False, indent=2)
    print(f"\nFrozen snapshot written to {output_path}")


if __name__ == "__main__":
    main()