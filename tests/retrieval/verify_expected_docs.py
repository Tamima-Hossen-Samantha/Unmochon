"""Check which expected test documents actually exist in ChromaDB.

Before chasing retrieval bugs, confirm which queries CAN be answered
from the current corpus. A query whose expected doc isn't indexed
cannot be solved by better retrieval - that's a corpus gap, not a
retrieval bug.
"""
import json
from pathlib import Path

import chromadb
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

from scripts.chromadb_build import config  # noqa: E402

Q_PATH = PROJECT_ROOT / "data" / "benchmark" / "test_questions.json"


def main():
    questions = json.loads(Q_PATH.read_text(encoding="utf-8"))["questions"]

    client = chromadb.PersistentClient(path=str(config.CHROMADB_DIR))
    coll = client.get_collection(config.COLLECTION_NAME)

    # Pull all unique doc_ids once
    print("Pulling all unique doc_ids from ChromaDB ...")
    seen: set[str] = set()
    offset, page = 0, 2000
    total = coll.count()
    while offset < total:
        got = coll.get(limit=page, offset=offset, include=["metadatas"])
        for m in got["metadatas"]:
            if m.get("doc_id"):
                seen.add(m["doc_id"])
        offset += page
    print(f"  {len(seen)} unique doc_ids indexed\n")

    # Check each test question's expected docs
    report = []
    for q in questions:
        expected = q.get("expected_docs", []) or []
        if not expected:
            continue
        for e in expected:
            key = e.lower().replace(".pdf", "").strip()
            found = [d for d in seen if key and (key in d.lower() or d.lower() in key)]
            status = "FOUND" if found else "MISSING"
            report.append({
                "qid": q["id"], "expected": e, "status": status,
                "matches": found[:3],
            })
            marker = "✓" if found else "✗"
            print(f"Q{q['id']:<2} {marker} {e[:60]}")
            if found:
                for m in found[:2]:
                    print(f"     → {m[:80]}")

    # Summary
    missing = [r for r in report if r["status"] == "MISSING"]
    print()
    print("=" * 70)
    print(f"Total expected docs checked: {len(report)}")
    print(f"Found in corpus:             {len(report) - len(missing)}")
    print(f"Missing from corpus:         {len(missing)}")
    print("=" * 70)

    out = PROJECT_ROOT / "data" / "benchmark" / "expected_docs_coverage.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"\nReport: {out}")


if __name__ == "__main__":
    main()