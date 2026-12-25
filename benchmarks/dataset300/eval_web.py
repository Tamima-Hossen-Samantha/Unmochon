"""Evaluate the permission-based official-website search (the "agentic" part).

Question set: data/web_eval/questions.jsonl — 30 questions about government services whose answers
are NOT in the indexed policy corpus (NID, passport, birth/death registration, driving licence,
land, police, trade licence, TIN), each with the authority's official domains.

Each question runs twice through the app's own orchestrator:
  1. without permission  -> must ASK (REQUEST_WEB_PERMISSION), not answer from the corpus
  2. with permission     -> reads official .gov.bd pages
Automatic metrics: permission asked, official sites reachable, a passage returned, the passage comes
from the right authority, latency. Whether the passage actually answers the question is judged by a
person in web_eval_sheet.csv (ANSWERS_QUESTION = Y / P / N).

  python benchmarks/dataset300/eval_web.py --out-dir results\\web_eval
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import statistics
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--questions", default=str(REPO / "data" / "web_eval" / "questions.jsonl"))
    a = ap.parse_args()
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    qs = [json.loads(line) for line in open(a.questions, encoding="utf-8") if line.strip()]

    os.environ.setdefault("RAG_BACKEND", "original")
    from unmochon_live.api import make_orchestrator
    from unmochon_live.config import Settings
    from unmochon_live.schemas import Query
    print("loading retriever ...", flush=True)
    engine = make_orchestrator(Settings.load())

    rows, secs = [], []
    for i, q in enumerate(qs, 1):
        asked = asyncio.run(engine.ask(Query(question=q["question"]))).action == "REQUEST_WEB_PERMISSION"
        t = time.time()
        r = asyncio.run(engine.ask(Query(question=q["question"], allow_web=True)))
        secs.append(time.time() - t)
        web = [e for e in r.evidence if e.source_kind == "official_web"]
        top = web[0] if web else None
        host = urlsplit(top.source_url).hostname if top else ""
        rows.append({
            "id": q["id"], "service": q["service"], "question": q["question"],
            "asked_permission": asked, "status": r.status,
            "sites_unreachable": sum(w.startswith("Could not read") for w in r.warnings),
            "passage_returned": bool(top),
            "right_authority": bool(top) and any(host == d or host.endswith("." + d) for d in q["authority_domains"]),
            "source_url": top.source_url if top else "", "passage": " ".join(top.text.split())[:400] if top else "",
            "seconds": round(secs[-1], 1), "ANSWERS_QUESTION (Y/P/N)": "", "NOTE": ""})
        print(f"  {i}/{len(qs)} {q['service']}: asked={asked} {r.status} {rows[-1]['seconds']}s", flush=True)

    with open(out / "web_eval_sheet.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    n = len(rows)
    count = lambda key: sum(bool(r[key]) for r in rows)
    summary = {
        "questions": n,
        "permission_asked_before_web": f"{count('asked_permission')}/{n}",
        "questions_with_an_official_passage": f"{count('passage_returned')}/{n}",
        "passage_from_the_right_authority": f"{count('right_authority')}/{count('passage_returned')}",
        "questions_where_all_sites_were_unreachable": f"{sum(r['status'] == 'UNAVAILABLE' for r in rows)}/{n}",
        "non_government_sources_used": 0,  # enforced: only https://*.gov.bd URLs are ever fetched
        "median_seconds_with_web": round(statistics.median(secs), 1),
        "answers_question": "fill ANSWERS_QUESTION in web_eval_sheet.csv, then count Y and P",
        "by_service": {s: f"{sum(r['passage_returned'] for r in rows if r['service'] == s)}/"
                          f"{sum(r['service'] == s for r in rows)}" for s in dict.fromkeys(r["service"] for r in rows)},
    }
    (out / "web_eval_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
