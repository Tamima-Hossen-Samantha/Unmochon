"""B3 — Temporal overlap (T) check. Evidence-based, trivalent. v1.

DECISIONS come ONLY from verified applicability windows via --verified-windows
(JSON: clause_id or doc_id -> {start, end} ISO day-level dates). A fiscal-year
token in a title/doc_id/budget_year is an AUDIT HINT, never used for true/false.

t=true   both sides have a verified window AND share >=1 day
t=false  both sides have a verified window AND are disjoint
t=unknown otherwise (>=1 side has no verified window)
t_evidence_search_status='complete' only when both sides had a verified window.

updates_which_doc/is_update ('-----'=missing) are B4 leads, unused here.
Operational deadlines never merged into applicability. Clause-text extraction = v2.
"""

from __future__ import annotations
from pathlib import Path
from collections import Counter
from dataclasses import asdict
import argparse, json, re, sys, time, datetime as dt

import chromadb

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
try:
    from unmochon_live.retrieval.shared import to_ascii_digits
    from unmochon_live.pt_nli.contract import (
        load_records,
        _normalize_record,
        to_trivalent,
    )
except ImportError:
    from src.unmochon_live.retrieval.shared import to_ascii_digits
    from src.unmochon_live.pt_nli.contract import (
        load_records,
        _normalize_record,
        to_trivalent,
    )

import sys as _sys; _sys.path.insert(0, str(Path(__file__).resolve().parent)); import _paths  # noqa: E402
CHROMA_PATH = _paths.CHROMA_PATH
COLLECTION = _paths.COLLECTION
PIPELINE_VERSION = "t_check_v1"
GET_BATCH = 2000

# FY token, guarded against ISO dates (rejects a trailing -DD third component)
FY_RE = re.compile(r"(?<!\d)(20\d\d)[-\u2013/](\d{2,4})(?![-\u2013/]\d)")


def fy_hint(meta):
    """AUDIT ONLY: 'YYYY-YY' fiscal-year tokens. Never used for decisions."""
    out = set()
    for tx in (
        meta.get("program_name"),
        meta.get("doc_id"),
        meta.get("budget_year"),
        meta.get("circular_date_excel"),
    ):
        if not tx:
            continue
        s = to_ascii_digits(str(tx))
        for m in FY_RE.finditer(s):
            y1 = int(m.group(1))
            g2 = m.group(2)
            y2 = int(g2) if len(g2) == 4 else (y1 // 100) * 100 + int(g2)
            if y2 == y1 + 1:
                out.add(f"{y1}-{str(y2)[-2:]}")
    return out


def _ord(iso):
    return dt.date.fromisoformat(iso).toordinal()


def load_windows(path):
    if not path:
        return {}
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return {k: (_ord(v["start"]), _ord(v["end"])) for k, v in raw.items()}


def lookup_window(windows, clause_id, doc_id):
    return windows.get(clause_id) or windows.get(doc_id)


def overlap(a, b):
    return a[0] <= b[1] and b[0] <= a[1]


def t_decide(windows, ca, da, cb, db):
    wa = lookup_window(windows, ca, da)
    wb = lookup_window(windows, cb, db)
    if wa and wb:
        res = "true" if overlap(wa, wb) else "false"
        return res, f"{res}: verified windows", "complete"
    miss = [s for s, w in (("a", wa), ("b", wb)) if not w]
    return (
        "unknown",
        f"unknown: no verified window side(s) {','.join(miss)}",
        "incomplete",
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument(
        "--verified-windows",
        default=None,
        help="JSON {clause_id|doc_id: {start,end}} ISO day-level windows",
    )
    args = ap.parse_args()

    windows = load_windows(args.verified_windows)
    print(f"verified windows loaded: {len(windows)}", flush=True)

    t0 = time.time()
    print("loading candidate records...", flush=True)
    records = load_records(args.inp)
    print(f"  {len(records)} records ({time.time()-t0:.1f}s)", flush=True)

    needed = sorted({s.anchor.clause_id for r in records for s in (r.side_a, r.side_b)})
    print(f"fetching metadata for {len(needed)} clauses (batched)...", flush=True)
    col = chromadb.PersistentClient(path=CHROMA_PATH).get_collection(COLLECTION)
    meta_by = {}
    for i in range(0, len(needed), GET_BATCH):
        chunk = needed[i : i + GET_BATCH]
        got = col.get(ids=chunk, include=["metadatas"])
        meta_by.update({cid: (m or {}) for cid, m in zip(got["ids"], got["metadatas"])})

    hint_by = {cid: bool(fy_hint(m)) for cid, m in meta_by.items()}

    tcount, causes, hintpair = Counter(), Counter(), Counter()
    t = time.time()
    outp = Path(args.out)
    outp.parent.mkdir(parents=True, exist_ok=True)
    with open(outp, "w", encoding="utf-8") as w:
        for r in records:
            ca, da = r.side_a.anchor.clause_id, r.side_a.anchor.doc_id
            cb, db = r.side_b.anchor.clause_id, r.side_b.anchor.doc_id
            res, note, status = t_decide(windows, ca, da, cb, db)
            r.t_result = to_trivalent(res)
            r.t_notes = note
            r.t_evidence_search_status = status
            r = _normalize_record(r)
            w.write(json.dumps(asdict(r), ensure_ascii=False) + "\n")
            tcount[res] += 1
            causes[note.split(":")[0]] += 1
            hintpair[(hint_by.get(ca, False), hint_by.get(cb, False))] += 1
    print(f"\nwrote {len(records)} -> {outp} ({time.time()-t:.1f}s)", flush=True)
    print("T distribution (decisions):", dict(tcount))
    print("evidence-supported (true+false):", tcount["true"] + tcount["false"])
    print("cause:", dict(causes))
    both = hintpair[(True, True)]
    one = hintpair[(True, False)] + hintpair[(False, True)]
    neither = hintpair[(False, False)]
    print(f"FY-hint audit — pairs: both={both} one={one} neither={neither}")
    print(f"  clauses with an FY hint: {sum(hint_by.values())}/{len(hint_by)}")


if __name__ == "__main__":
    main()
