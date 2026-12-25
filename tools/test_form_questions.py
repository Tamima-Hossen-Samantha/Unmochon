"""Run real user questions (Google Form export) through the live search pipeline and write a
sheet for human judgment. Changes nothing in the index.

  python tools/test_form_questions.py --xlsx form.xlsx --out results\\form_test_v2.csv [--web]

Only rows whose consent answer starts with "Yes" are used. E-mail addresses are never read out.
Columns to fill by hand: ANSWERED (Y = an answer is in the top 5, P = partly, N = no), NOTE.
"""
import argparse
import csv
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

CATS = ["DM", "SW", "LAND", "HOME", "CITIZEN", "AG", "OTHER"]  # form columns 4..10, in order
INDEXED = {"DM", "SW", "AG"}  # ministries currently in the index


def read_form(path):
    import openpyxl
    rows = list(openpyxl.load_workbook(path, read_only=True).worksheets[0].iter_rows(values_only=True))
    out = []
    for n, r in enumerate(rows[1:], 1):
        if not r[2] or not str(r[2]).strip().lower().startswith("yes"):
            continue
        for cat, v in zip(CATS, r[3:10]):
            for q in re.split(r"\n+", str(v or "").strip()):
                q = q.strip().strip('"')
                if len(q) > 3 and q.lower() not in {"n/a", "na", "no", "none", "nothing"}:
                    out.append({"respondent": n, "category": cat, "question": q})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--xlsx", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--web", action="store_true", help="also search official websites when stored documents are not enough")
    a = ap.parse_args()
    qs = read_form(a.xlsx)
    print(f"{len(qs)} questions from consenting respondents", flush=True)

    # The same pipeline as the app: Banglish rewrite, hybrid two-stage search, OCR-garbage filter,
    # and (with --web) the official-website search that the user would approve in the UI.
    import asyncio
    import os
    os.environ.setdefault("RAG_BACKEND", "original")
    from unmochon_live.api import make_orchestrator
    from unmochon_live.config import Settings
    from unmochon_live.schemas import Query
    print("loading retriever ...", flush=True)
    engine = make_orchestrator(Settings.load())

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cols = ["no", "category", "in_index", "question", "status", "action", "route", "web_used", "seconds"] + \
           [f"top{i}_{f}" for i in range(1, 4) for f in ("source", "page", "tier", "text")] + ["ANSWERED", "NOTE"]
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for i, q in enumerate(qs, 1):
            t = time.time()
            try:
                r = asyncio.run(engine.ask(Query(question=q["question"], top_k=a.k, allow_web=a.web)))
                status, action, route, ev, trace = r.status, r.action, r.route, r.evidence, r.trace
            except Exception as e:  # noqa: BLE001
                status, action, route, ev, trace = f"ERROR {type(e).__name__}: {e}", None, None, [], []
            row = {"no": i, "category": q["category"], "in_index": "yes" if q["category"] in INDEXED else "no",
                   "question": q["question"], "status": status, "action": action, "route": route,
                   "web_used": any(x.startswith("OFFICIAL_PAGES_FETCHED") for x in trace),
                   "seconds": round(time.time() - t, 1), "ANSWERED": "", "NOTE": ""}
            for j, e in enumerate(ev[:3], 1):
                row[f"top{j}_source"] = e.source_url if e.source_kind == "official_web" else e.document_id
                row[f"top{j}_page"] = e.page
                row[f"top{j}_tier"] = e.confidence_tier or e.source_kind
                row[f"top{j}_text"] = " ".join(e.text.split())[:300]
            w.writerow(row)
            f.flush()
            print(f"  {i}/{len(qs)} [{q['category']}] {status} {action or ''} {row['seconds']}s", flush=True)
    print(f"done -> {out}. Fill ANSWERED (Y/P/N) for each row, then send the file back.")


if __name__ == "__main__":
    main()
