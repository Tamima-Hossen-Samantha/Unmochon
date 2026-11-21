"""List all Agriculture docs grouped by program_name, so we can pick
multi-doc AG families for a usable holdout."""
from collections import defaultdict
import chromadb

c = chromadb.PersistentClient(path=r"C:\unmochon_cache\chromedb_v3").get_collection("unmochon_clauses")
r = c.get(where={"ministry": "Agriculture"}, include=["metadatas"])

by_program = defaultdict(set)
for m in r["metadatas"]:
    if not m:
        continue
    by_program[m.get("program_name", "")].add(m.get("doc_id", ""))

print(f"Total Agriculture programs: {len(by_program)}")
print(f"\nPrograms with 2+ docs (candidates for holdout family):\n")
multi = [(prog, docs) for prog, docs in by_program.items() if len(docs) >= 2]
for prog, docs in sorted(multi, key=lambda x: -len(x[1])):
    print(f"  {len(docs)} docs | {prog[:80]}")
    for did in sorted(docs):
        print(f"    - {did}")
    print()

print(f"\nPrograms with only 1 doc (not ideal for intra-family holdout pairs):")
single = [(prog, docs) for prog, docs in by_program.items() if len(docs) == 1]
print(f"  {len(single)} programs with single doc")