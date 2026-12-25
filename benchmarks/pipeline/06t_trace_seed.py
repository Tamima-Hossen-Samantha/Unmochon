"""B6t — trace verified seed pairs through every pipeline stage (diagnostic recall).

Input: data/pt_nli/seed_trace_checklist.csv with INCLUDE=yes, VERIFIED_S/T/U/LIVE and both
ANCHOR_*_CLAUSE_ID filled by a person. For each pair, reports the first stage where it is lost:
  indexed -> retrieved (top-10 either lane, either direction) -> kept by prefilter (tier or
  rejection reason) -> S verdict in each scored dir given.
Recall denominator = included pairs with VERIFIED_S=true and BOTH anchors indexed.
Pairs with an anchor missing from the index are COVERAGE GAPS, reported separately.

  python benchmarks/pipeline/06t_trace_seed.py --checklist data\\pt_nli\\seed_trace_checklist.csv \
     --directional data\\candidates\\directional.jsonl --tiers C:\\unmochon_cache\\candidates\\tiers \
     --scored v2=C:\\unmochon_cache\\candidates\\scored_v2 --scored v2b=C:\\unmochon_cache\\candidates\\scored_v2b \
     --out data\\pt_nli\\seed_trace_v1.json
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import importlib.util
import json
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def nfc(s):
    return unicodedata.normalize("NFC", (s or "").strip())


def record_id(a: str, b: str) -> str:
    x, y = sorted((a, b))
    return f"CAND_{hashlib.sha256(f'{x}|{y}'.encode()).hexdigest()[:16]}"


def frac(k, n):
    return f"{k}/{n}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--checklist", required=True)
    ap.add_argument("--directional", required=True)
    ap.add_argument("--tiers", required=True)
    ap.add_argument("--scored", action="append", default=[], help="name=dir (repeatable)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    with open(a.checklist, encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if nfc(r["INCLUDE"]).lower() == "yes"]
    pairs = [(r["pair_id"], nfc(r["ANCHOR_OLD_CLAUSE_ID"]), nfc(r["ANCHOR_NEW_CLAUSE_ID"]), r) for r in rows]

    from _paths import CHROMA_PATH, COLLECTION
    import chromadb
    col = chromadb.PersistentClient(path=CHROMA_PATH).get_collection(COLLECTION)
    wanted = sorted({c for _, o, n, _ in pairs for c in (o, n) if c})
    got = col.get(ids=wanted, include=["documents", "metadatas"]) if wanted else {"ids": [], "documents": [], "metadatas": []}
    idx = {cid: (d, m or {}) for cid, d, m in zip(got["ids"], got["documents"], got["metadatas"])}

    keys = {frozenset((o, n)) for _, o, n, _ in pairs if o and n}
    hits = collections.defaultdict(list)
    with open(a.directional, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            k = frozenset((r["q"], r["c"]))
            if k in keys:
                hits[k].append(f"{r['lane']}#{r['rank']} from {'old' if r['q'] in {p[1] for p in pairs} else 'new'}")

    tier_of = {}
    for t in ("T1", "T2", "T3"):
        p = Path(a.tiers) / f"pairs_{t}.jsonl"
        if p.exists():
            with open(p, encoding="utf-8") as f:
                for line in f:
                    tier_of[json.loads(line)["record_id"]] = t

    scored = {}
    for spec in a.scored:
        name, d = spec.split("=", 1)
        ev = {}
        for p in Path(d).glob("s_evidence_*.jsonl"):
            with open(p, encoding="utf-8") as f:
                for line in f:
                    e = json.loads(line)
                    ev[e["record_id"]] = e
        res = {}
        for p in Path(d).glob("scored_*.jsonl"):
            with open(p, encoding="utf-8") as f:
                for line in f:
                    r = json.loads(line)
                    res[r["record_id"]] = r["s_result"]
        scored[name] = (res, ev)

    pf_spec = importlib.util.spec_from_file_location("pf", str(HERE / "02b_prefilter.py"))
    pf = importlib.util.module_from_spec(pf_spec)
    pf_spec.loader.exec_module(pf)
    ministry = {m.get("doc_id"): m.get("ministry") for _, m in idx.values()}

    out, lost = [], collections.Counter()
    for pid, o, n, r in pairs:
        row = {"pair_id": pid, "verified": {k: r[f"VERIFIED_{k}"] for k in ("S", "T", "U", "LIVE")},
               "anchor_old": o, "anchor_new": n}
        if not (o and n):
            row["stage_lost"] = "anchors not filled"
        elif o not in idx or n not in idx:
            row["stage_lost"] = "coverage gap: anchor not in index"
            row["missing"] = [c for c in (o, n) if c not in idx]
        else:
            k = frozenset((o, n))
            rid = record_id(o, n)
            row["record_id"] = rid
            row["retrieved_by"] = hits.get(k, [])
            if idx[o][1].get("doc_id") == idx[n][1].get("doc_id"):
                row["stage_lost"] = "same document (excluded by design)"
            elif not hits.get(k):
                row["stage_lost"] = "not retrieved (outside top-10 both lanes, both directions)"
            elif rid not in tier_of:
                side = lambda c: {"anchor": {"doc_id": idx[c][1].get("doc_id")}, "original_text": idx[c][0],
                                  "applicability": {"program": idx[c][1].get("program_name")}}
                rec = {"side_a": side(o), "side_b": side(n),
                       "retrieval_provenance": [{"lane": h.split("#")[0], "rank": int(h.split("#")[1].split()[0])} for h in hits[k]]}
                row["stage_lost"] = f"prefilter: {pf.tier(rec, ministry, 3, 2)[1]}"
            else:
                row["tier"] = tier_of[rid]
                row["s"] = {name: {"s_result": res.get(rid), "score": ev.get(rid, {}).get("score"),
                                   "reason": ev.get(rid, {}).get("reason")} for name, (res, ev) in scored.items()}
                row["stage_lost"] = None
        lost[row["stage_lost"] or "reached S"] += 1
        out.append(row)

    denom = [x for x in out if x["verified"]["S"] == "true" and x.get("record_id")]
    summary = {"included_pairs": len(out), "stage_counts": dict(lost),
               "recall_denominator(S=true, both anchors indexed)": len(denom),
               "reached_S": frac(sum(1 for x in denom if x["stage_lost"] is None), len(denom))}
    for name in scored:
        summary[f"{name}: S=true among denominator"] = frac(
            sum(1 for x in denom if (x.get("s") or {}).get(name, {}).get("s_result") == "true"), len(denom))
    summary["coverage_gaps"] = [x["pair_id"] for x in out if (x["stage_lost"] or "").startswith("coverage gap")]
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps({"summary": summary, "pairs": out}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
