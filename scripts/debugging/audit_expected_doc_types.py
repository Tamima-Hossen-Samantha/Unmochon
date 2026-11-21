"""Audit the doc_type status in ChromaDB for the specific docs that
Q15, Q19, Q21 expect. Decides whether doc-type weighting will help
these cases or needs metadata fixes first.
"""
import pandas as pd
import chromadb
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CHROMA_DIR = "C:/unmochon_cache/chromedb_v3"

# The expected doc_ids for the questions where Annual Reports dominate
EXPECTED = [
    ("Q15", "Agri_EarlyShortDurationCropVarietyTechnologyPolicy_2021_08_Policy_v1"),
    ("Q19", "Agri_NationalAgriculturalPolicy_2018_08_Policy_v1"),
    ("Q21", "Agri_RabiCropsIncentiveFundRelease_2025_09_Order_v1"),
]

# Load Excel alias map (English canonical → Bengali actual)
df = pd.read_excel(
    PROJECT_ROOT / "data" / "Agriculture_Policies_Metadata.xlsx",
    sheet_name="Metadata",
)
alias = {}
for _, row in df.iterrows():
    eng = str(row.get("doc id") or "").strip().replace(".pdf", "").lower()
    ben = str(row.get("pdf name") or "").strip().replace(".pdf", "")
    if eng and ben:
        alias[eng] = ben

client = chromadb.PersistentClient(CHROMA_DIR)
col = client.get_collection("unmochon_clauses")

for qid, exp_en in EXPECTED:
    print(f"\n=== {qid}: {exp_en}")
    key = exp_en.lower()
    bengali = alias.get(key)
    print(f"  Excel alias → {bengali or '(NOT FOUND)'}")

    # Try exact match on the English name first
    r_en = col.get(where={"doc_id": exp_en}, limit=3, include=["metadatas"])
    if r_en["ids"]:
        dt = r_en["metadatas"][0].get("doc_type", "MISSING")
        print(f"  English doc_id in ChromaDB: YES ({len(r_en['ids'])}+ clauses)")
        print(f"  doc_type: {dt}")
        continue

    print(f"  English doc_id in ChromaDB: NO")

    if bengali:
        r_bn = col.get(where={"doc_id": bengali}, limit=3,
                       include=["metadatas"])
        if r_bn["ids"]:
            dt = r_bn["metadatas"][0].get("doc_type", "MISSING")
            print(f"  Bengali doc_id in ChromaDB: YES ({len(r_bn['ids'])}+ clauses)")
            print(f"  doc_type: {dt}")
        else:
            print(f"  Bengali doc_id in ChromaDB: NO — alias is stale")