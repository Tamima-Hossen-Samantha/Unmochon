"""B4c — find candidate pairs where U (an applicable override) could flip a provisional conflict.

Runs the high-precision repeal detector (04) over every clause, proposes targets with the
resolver (05), flags saving clauses in the repealing document (a saving clause leaves U
unknown in the one-scope prototype), and joins against S-scored pairs. Output is a sheet for
HUMAN verification; nothing here sets U=true automatically.

  python benchmarks/pipeline/04c_u_candidates.py --scored-dir C:\\unmochon_cache\\candidates\\scored_v2 \
         --out data\\pt_nli\\u_candidates_v1.csv

Known limits: the detector is precision-first (misses many repeals); the resolver's programme
codes are SW-oriented, so AG/DM targets often stay unresolved (listed as such, not dropped).
"""
from __future__ import annotations

import argparse
import collections
import csv
import importlib.util
import json
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _paths import CHROMA_PATH, COLLECTION  # noqa: E402


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, str(HERE / file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SAVING = [unicodedata.normalize("NFC", w) for w in [
    "গৃহীত ব্যবস্থা", "বলবৎ থাকবে", "বলবৎ থাকিবে", "কার্যকর থাকবে", "কার্যকর থাকিবে",
    "হেফাজত", "সংরক্ষণ সত্ত্বেও", "রহিতকরণ সত্ত্বেও", "রহিত হওয়া সত্ত্বেও", "চলমান থাকবে"]]


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


def has_saving(text: str) -> bool:
    t = nfc(text)
    return any(w in t for w in SAVING)


def load_corpus():
    import chromadb
    col = chromadb.PersistentClient(path=CHROMA_PATH).get_collection(COLLECTION)
    total, off, out = col.count(), 0, []
    while off < total:
        got = col.get(limit=2000, offset=off, include=["documents", "metadatas"])
        if not got["ids"]:
            break
        out += [(cid, d or "", m or {}) for cid, d, m in zip(got["ids"], got["documents"], got["metadatas"])]
        off += 2000
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scored-dir", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    det = _load("det", "04_u_detect.py")
    res = _load("res", "05_u_resolve.py")
    corpus = load_corpus()
    all_docs = sorted({m.get("doc_id") for _, _, m in corpus if m.get("doc_id")})
    doc_text = collections.defaultdict(list)
    for _, t, m in corpus:
        doc_text[m.get("doc_id")].append(t)
    saving_doc = {d: has_saving(" ".join(ts)) for d, ts in doc_text.items()}

    repeals = []  # (clause_id, repealing_doc, kind, evidence, targets)
    for cid, text, m in corpus:
        hit, ev, kind = det.repeal_event(text)
        if not hit:
            continue
        doc = m.get("doc_id")
        _, _, _, targets = res.resolve_target(ev, doc, all_docs)
        repeals.append((cid, doc, kind, ev, targets))
    print(f"repeal clauses: {len(repeals)} in {len({r[1] for r in repeals})} documents; "
          f"with resolved targets: {sum(1 for r in repeals if r[4])}; blanket: {sum(1 for r in repeals if r[2] == 'blanket_prior')}")

    override = {}  # frozenset(docA, docB) -> repeal info
    for cid, doc, kind, ev, targets in repeals:
        for t in targets:
            override[frozenset((doc, t))] = {"repeal_clause": cid, "repealing_doc": doc, "target_doc": t,
                                             "kind": kind, "evidence": ev, "saving_in_repealing_doc": saving_doc.get(doc, False)}

    rows, by_s = [], collections.Counter()
    d = Path(a.scored_dir)
    for sp in sorted(d.glob("scored_T*.jsonl")):
        tier = sp.stem.split("_")[-1]
        ev = {}
        ep = d / f"s_evidence_{tier}.jsonl"
        if ep.exists():
            with open(ep, encoding="utf-8") as f:
                ev = {json.loads(l)["record_id"]: json.loads(l) for l in f if l.strip()}
        with open(sp, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                da, db = r["side_a"]["anchor"]["doc_id"], r["side_b"]["anchor"]["doc_id"]
                o = override.get(frozenset((da, db)))
                if not o:
                    continue
                e = ev.get(r["record_id"], {})
                by_s[r["s_result"]] += 1
                rows.append({"record_id": r["record_id"], "tier": tier, "doc_a": da, "doc_b": db,
                             "repealing_doc": o["repealing_doc"], "target_doc": o["target_doc"],
                             "repeal_kind": o["kind"], "repeal_clause": o["repeal_clause"],
                             "repeal_evidence": " ".join(o["evidence"].split())[:400],
                             "saving_clause_in_repealing_doc": "Y" if o["saving_in_repealing_doc"] else "",
                             "s_result": r["s_result"], "s_score": e.get("score", ""),
                             "key_sentence_a": (e.get("best_fwd") or ["", ""])[0],
                             "key_sentence_b": (e.get("best_fwd") or ["", ""])[1],
                             "clause_a": " ".join(r["side_a"]["original_text"].split())[:900],
                             "clause_b": " ".join(r["side_b"]["original_text"].split())[:900],
                             "VERIFY_S": "", "VERIFY_T": "", "VERIFY_U": "", "SCOPE": "", "NOTE": ""})
    rows.sort(key=lambda x: ({"true": 0, "unknown": 1, "false": 2}[x["s_result"]], -(x["s_score"] or 0)))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        if rows:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    with open(out.with_suffix(".repeals.jsonl"), "w", encoding="utf-8") as f:
        for cid, doc, kind, ev_, targets in repeals:
            f.write(json.dumps({"clause_id": cid, "doc_id": doc, "kind": kind, "targets": targets,
                                "saving_in_doc": saving_doc.get(doc, False),
                                "evidence": " ".join(ev_.split())[:300]}, ensure_ascii=False) + "\n")
    print(f"scored pairs whose documents are in a proposed override relation: {len(rows)} "
          f"(S: {dict(by_s)}) -> {out}")
    print(f"all detected repeals -> {out.with_suffix('.repeals.jsonl')}")


if __name__ == "__main__":
    main()
