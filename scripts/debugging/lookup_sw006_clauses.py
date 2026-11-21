from pathlib import Path
import chromadb

db = Path(r"C:\unmochon_cache\chromedb_v3")
if not (db / "chroma.sqlite3").is_file():
    raise SystemExit(f"ChromaDB v3 database not found at {db}")

collection = chromadb.PersistentClient(path=str(db)).get_collection("unmochon_clauses")

# -------- Part A: full dump of C0014, C0015, C0016 and any §১১.২ hits in the 2013 policy --------

print("=" * 80)
print("PART A: 2013 policy — full chunks around §১১.২, and marker/content scan")
print("=" * 80)

rows = collection.get(
    where={"doc_id": "SocialMin_OldAgeAll_2013_00_Policy_v1.pdf"},
    include=["documents", "metadatas"],
)
by_id = dict(zip(rows["ids"], zip(rows["documents"], rows["metadatas"])))
print(f"\nTotal indexed clauses for 2013 policy: {len(by_id)}")

for cid in ["SocialMin_OldAgeAll_2013_00_Policy_v1.pdf_C0014",
            "SocialMin_OldAgeAll_2013_00_Policy_v1.pdf_C0015",
            "SocialMin_OldAgeAll_2013_00_Policy_v1.pdf_C0016"]:
    if cid not in by_id:
        print(f"\n{cid} | NOT FOUND")
        continue
    text, meta = by_id[cid]
    page = (meta or {}).get("page_number")
    print(f"\n{'-' * 80}")
    print(f"{cid} | indexed page {page} | metadata keys: {sorted((meta or {}).keys())}")
    print(f"length: {len(text)} chars")
    print(f"{'-' * 80}")
    print(text)

# Scan ALL 87 clauses for §১১.২ signatures
print(f"\n\n{'=' * 80}")
print("PART B: scan all 87 clauses for §১১.২ marker and content signatures")
print("=" * 80)

signatures = [
    ("§১১.২ header", "১১.২"),
    ("subclause 1 content", "ভাতাভোগী নির্বাচন প্রক্রিয়ায় স্বচ্ছতা"),
    ("subclause 1 content alt", "ব্যাপক মাইকিং"),
    ("subclause 2 content", "উপজেলা পর্যায়ে (সকল শ্রেণী"),
    ("subclause 2 content alt", "নির্ধারিত ফরম (পরিশিষ্ট-২)"),
    ("subclause 2 content alt2", "শহর সমাজসেবা কর্মকর্তা"),
]
for label, sig in signatures:
    hits = [(cid, (meta or {}).get("page_number"), text) for cid, (text, meta) in by_id.items() if sig in text]
    print(f"\n[{label}] signature '{sig[:40]}' found in {len(hits)} clause(s):")
    for cid, page, text in hits:
        print(f"  - {cid} | page {page} | snippet: {text[max(0, text.find(sig)-40):text.find(sig)+120]!r}")

# -------- Part C: find the 2025 October circular under ANY doc_id spelling --------

print(f"\n\n{'=' * 80}")
print("PART C: find the 2025 October circular under any indexed doc_id")
print("=" * 80)

# Pull all rows and inspect distinct doc_ids
all_rows = collection.get(include=["metadatas"])
doc_ids = set()
for meta in all_rows["metadatas"]:
    if meta and "doc_id" in meta:
        doc_ids.add(meta["doc_id"])
print(f"\nTotal distinct doc_ids in collection: {len(doc_ids)}")

# Match any doc_id that hints at the October 2025 circular
candidates = sorted(
    d for d in doc_ids
    if ("2025_10" in d or "2025-10" in d or "202510" in d or "Circular" in d.lower().replace("_", "").replace("-", "")
        or "circular" in d.lower())
)
print(f"\nDoc IDs matching 2025-10 or 'circular': {len(candidates)}")
for d in candidates:
    print(f"  - {d}")

# -------- Part D: find the memo number anywhere in any clause text --------

print(f"\n\n{'=' * 80}")
print("PART D: search any clause text for the circular's memo number fragments")
print("=" * 80)

memo_fragments = [
    "৪১.০১.০০০০.০৪৯.১৬.০৬২",   # Bengali
    "41.01.0000.049.16.062",      # English
    "dss.bhata.gov.bd",            # URL fragment
    "online-application",           # URL fragment
    "১৩-১০-২০২৫",                  # intake start date
    "০৬-১১-২০২৫",                  # intake end date
    "G2P",                         # Latin fragment
]
all_rows_full = collection.get(include=["documents", "metadatas"])
for frag in memo_fragments:
    hits = [
        (cid, (meta or {}).get("doc_id"), (meta or {}).get("page_number"))
        for cid, text, meta in zip(all_rows_full["ids"], all_rows_full["documents"], all_rows_full["metadatas"])
        if frag in (text or "")
    ]
    print(f"\n[{frag!r}] found in {len(hits)} clause(s):")
    for cid, did, page in hits[:10]:
        print(f"  - {cid} | doc_id={did} | page={page}")
    if len(hits) > 10:
        print(f"  ... and {len(hits) - 10} more")

# -------- Part E: processed JSONL sanity check --------

print(f"\n\n{'=' * 80}")
print("PART E: processed JSONL directory check")
print("=" * 80)

for root in [Path(r"G:\Capston\Unmochon\data\processed_jsonl"),
             Path(r"G:\Capston\Unmochon\processed_jsonl"),
             Path(r"G:\Capston\Unmochon\data\processed"),
             Path(r"C:\unmochon_cache\processed_jsonl")]:
    if root.exists():
        print(f"\nFound: {root}")
        for f in sorted(root.rglob("*.jsonl")):
            name = f.name
            if "2025_10" in name or "Circular" in name or "circular" in name:
                print(f"  CANDIDATE: {f} | {f.stat().st_size} bytes")
    else:
        print(f"\nNot found: {root}")