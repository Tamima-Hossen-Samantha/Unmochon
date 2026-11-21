"""B1b — consolidate directional records into deduped pair-keyed ComparisonRecords.
Reads directional first, fetches only referenced clauses, logs each stage + peak RSS.
If a full run OOMs, external-sort the directional jsonl by sorted(pair), then stream-group.
"""

from __future__ import annotations
from pathlib import Path
from collections import defaultdict
from dataclasses import asdict
import argparse, hashlib, json, sys, time

import chromadb

try:
    import psutil

    _P = psutil.Process()

    def rss_mb():
        return _P.memory_info().rss / 1e6

except Exception:

    def rss_mb():
        return -1.0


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

CHROMA_PATH = r"C:\unmochon_cache\chromedb_v3"
COLLECTION = "unmochon_clauses"
PIPELINE_VERSION = "candgen_full_v1"


def make_side(meta, text, cid, doc_id):
    # circular date stays in Chroma metadata (keyed by clause_id); B3 reads it there.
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
        f"  {n_lines} lines -> {len(prov)} unique pairs, {len(needed)} clauses needed  "
        f"({time.time()-t:.1f}s)  rss={rss_mb():.0f}MB"
    )

    # 2) fetch text+metadata ONLY for referenced clauses
    t = time.time()
    log("opening chroma + fetching needed clause text/metadata...")
    col = chromadb.PersistentClient(path=CHROMA_PATH).get_collection(COLLECTION)
    got = col.get(ids=sorted(needed), include=["documents", "metadatas"])
    text_by = dict(zip(got["ids"], got["documents"]))
    meta_by = {cid: (m or {}) for cid, m in zip(got["ids"], got["metadatas"])}
    doc_by = {cid: meta_by[cid].get("doc_id") for cid in got["ids"]}
    log(
        f"  fetched {len(text_by)} clauses  ({time.time()-t:.1f}s)  rss={rss_mb():.0f}MB"
    )

    # 3) write consolidated records
    t = time.time()
    peak = rss_mb()
    outp = Path(args.out)
    outp.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(outp, "w", encoding="utf-8") as w:
        for i, ((a, b), provs) in enumerate(prov.items()):
            if i and i % 5000 == 0:
                peak = max(peak, rss_mb())
                log(
                    f"  wrote {i}/{len(prov)}  ({time.time()-t:.1f}s)  rss={rss_mb():.0f}MB peak={peak:.0f}MB"
                )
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
    peak = max(peak, rss_mb())
    log(
        f"wrote {n} deduped pairs -> {outp}  ({time.time()-t:.1f}s)  peak_rss={peak:.0f}MB"
    )


if __name__ == "__main__":
    main()
