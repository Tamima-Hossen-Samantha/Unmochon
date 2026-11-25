"""B1b — consolidate directional records into deduped pair-keyed ComparisonRecords.
Instrumented: reads directional first, fetches only referenced clauses, logs each stage.
"""

from __future__ import annotations
from pathlib import Path
from collections import defaultdict
from dataclasses import asdict
import argparse, hashlib, json, sys, time

import chromadb

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
try:
    from unmochon_live.pt_nli.contract import (
        ComparisonRecord,
        SideRecord,
        SourceAnchor,
        Applicability,
        RetrievalProvenance,
        now_iso,
        _normalize_record,
    )
except ImportError:
    from src.unmochon_live.pt_nli.contract import (
        ComparisonRecord,
        SideRecord,
        SourceAnchor,
        Applicability,
        RetrievalProvenance,
        now_iso,
        _normalize_record,
    )

import sys as _sys; _sys.path.insert(0, str(Path(__file__).resolve().parent)); import _paths  # noqa: E402
CHROMA_PATH = _paths.CHROMA_PATH
COLLECTION = _paths.COLLECTION
PIPELINE_VERSION = "candgen_full_v1"


def make_side(meta, text, cid, doc_id):
    return SideRecord(
        anchor=SourceAnchor(
            doc_id=doc_id,
            clause_id=cid,
            page_pdf=meta.get("page_number") or None,
            section=meta.get("section") or None,
        ),
        original_text=text,
        applicability=Applicability(
            program=meta.get("program_name"), effective_dates=None
        ),
    )


def log(msg):
    print(msg, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--directional", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    # 1) directional first (local, cheap) — learn the pairs + which clauses we need
    t = time.time()
    log("reading directional file...")
    prov = defaultdict(list)
    needed = set()
    n_lines = 0
    with open(args.directional, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            n_lines += 1
            needed.add(r["q"])
            needed.add(r["c"])
            key = tuple(sorted((r["q"], r["c"])))
            prov[key].append(
                RetrievalProvenance(
                    lane=r["lane"],
                    rank=r["rank"],
                    score=r["score"],
                    query_clause_id=r["q"],
                )
            )
    log(
        f"  {n_lines} lines -> {len(prov)} unique pairs, {len(needed)} clauses needed  ({time.time()-t:.1f}s)"
    )

    # 2) fetch text+metadata ONLY for referenced clauses
    t = time.time()
    log("opening chroma + fetching needed clause text/metadata...")
    col = chromadb.PersistentClient(path=CHROMA_PATH).get_collection(COLLECTION)
    # Batched: one get() for ~15k ids has hung/crashed on this hardware before.
    text_by, meta_by = {}, {}
    ids_needed = sorted(needed)
    for i in range(0, len(ids_needed), 2000):
        got = col.get(ids=ids_needed[i : i + 2000], include=["documents", "metadatas"])
        text_by.update(zip(got["ids"], got["documents"]))
        meta_by.update({cid: (m or {}) for cid, m in zip(got["ids"], got["metadatas"])})
        log(f"  fetched {len(text_by)}/{len(ids_needed)}  ({time.time()-t:.1f}s)")
    missing = [cid for cid in ids_needed if cid not in text_by]
    if missing:
        log(f"  WARN {len(missing)} referenced clauses not in collection, e.g. {missing[:3]}")
    doc_by = {cid: meta_by[cid].get("doc_id") for cid in text_by}
    log(f"  fetched {len(text_by)} clauses  ({time.time()-t:.1f}s)")

    # 3) write consolidated records
    t = time.time()
    outp = Path(args.out)
    outp.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(outp, "w", encoding="utf-8") as w:
        for i, ((a, b), provs) in enumerate(prov.items()):
            if i and i % 5000 == 0:
                log(f"  wrote {i}/{len(prov)}  ({time.time()-t:.1f}s)")
            if a not in text_by or b not in text_by:
                continue
            if doc_by.get(a) == doc_by.get(b):
                continue
            rec = ComparisonRecord(
                record_id=f"CAND_{hashlib.sha256(f'{a}|{b}'.encode()).hexdigest()[:16]}",
                pipeline_version=PIPELINE_VERSION,
                created=now_iso(),
                side_a=make_side(meta_by[a], text_by[a] or "", a, doc_by[a]),
                side_b=make_side(meta_by[b], text_by[b] or "", b, doc_by[b]),
                retrieval_provenance=provs,
            )
            w.write(
                json.dumps(asdict(_normalize_record(rec)), ensure_ascii=False) + "\n"
            )
            n += 1
    log(f"wrote {n} deduped pairs -> {outp}  ({time.time()-t:.1f}s)")


if __name__ == "__main__":
    main()
