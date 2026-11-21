"""Diagnostic: what's in the 523 doc_ids' metadata?
Tells us whether program_name / ministry / doc_type can drive family resolution
better than doc_id prefix matching."""
from collections import defaultdict, Counter
import chromadb

client = chromadb.PersistentClient(path=r"C:\unmochon_cache\chromedb_v3")
col = client.get_collection("unmochon_clauses")
rows = col.get(include=["metadatas"])

doc_meta = defaultdict(lambda: {
    "ministry": Counter(), "program": Counter(), "doc_type": Counter(), "clauses": 0
})
for m in rows["metadatas"]:
    if not m or not m.get("doc_id"):
        continue
    d = doc_meta[m["doc_id"]]
    d["clauses"] += 1
    if m.get("ministry"): d["ministry"][m["ministry"]] += 1
    if m.get("program_name"): d["program"][m["program_name"]] += 1
    if m.get("doc_type"): d["doc_type"][m["doc_type"]] += 1

all_docs = sorted(doc_meta.keys())
print(f"Total docs: {len(all_docs)}")
print(f"Has ministry:     {sum(1 for d in all_docs if doc_meta[d]['ministry'])}")
print(f"Has program_name: {sum(1 for d in all_docs if doc_meta[d]['program'])}")
print(f"Has doc_type:     {sum(1 for d in all_docs if doc_meta[d]['doc_type'])}")

# Multi-value fields (doc tagged with multiple ministries or programs)
multi_ministry = sum(1 for d in all_docs if len(doc_meta[d]["ministry"]) > 1)
multi_program  = sum(1 for d in all_docs if len(doc_meta[d]["program"])  > 1)
print(f"Docs with >1 ministry value:     {multi_ministry}")
print(f"Docs with >1 program_name value: {multi_program}")

# Ministry breakdown
ministry_docs = Counter()
for d in all_docs:
    for mv in doc_meta[d]["ministry"]:
        ministry_docs[mv] += 1
print(f"\nDocs per ministry value:")
for m, c in ministry_docs.most_common():
    print(f"  {c:4d}  {m!r}")

# Program breakdown
prog_docs = Counter()
for d in all_docs:
    for pv in doc_meta[d]["program"]:
        prog_docs[pv] += 1
print(f"\nDocs per program_name value ({len(prog_docs)} distinct, top 40):")
for p, c in prog_docs.most_common(40):
    print(f"  {c:4d}  {p!r}")

# Fertilizer / Agriculture search
print(f"\n--- Fertilizer / Agriculture hits (doc_id + ministry + program) ---")
hits = 0
for d in all_docs:
    hay = (d + " " + " ".join(doc_meta[d]["ministry"]) + " " + " ".join(doc_meta[d]["program"])).lower()
    if any(s in hay for s in ["fertilizer", "fertiliser", "সার", "agriculture", "কৃষি", "ag_"]):
        hits += 1
        if hits <= 20:
            print(f"  {d[:90]}")
            print(f"    ministry={list(doc_meta[d]['ministry'])}")
            print(f"    program={list(doc_meta[d]['program'])}")
            print(f"    clauses={doc_meta[d]['clauses']}")
print(f"Total fertilizer/agriculture doc_ids found: {hits}")

# Sample metadata for messy-named docs
print(f"\n--- Metadata for sample messy doc_ids ---")
samples = [
    "000 Cover_Contents_Preface", "001-012", "001-048", "171-201",
]
for s in samples:
    if s in doc_meta:
        d = doc_meta[s]
        print(f"  {s!r}")
        print(f"    ministry={dict(d['ministry'])}, program={dict(d['program'])}, doc_type={dict(d['doc_type'])}, clauses={d['clauses']}")

# One date-prefixed doc
for d in all_docs:
    if d.startswith(("2025.", "2026.")):
        dm = doc_meta[d]
        print(f"  {d[:90]!r}")
        print(f"    ministry={dict(dm['ministry'])}, program={dict(dm['program'])}, doc_type={dict(dm['doc_type'])}, clauses={dm['clauses']}")
        break