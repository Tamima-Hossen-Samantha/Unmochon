"""Merge ministry Excel metadata into the ChromaDB collection.

Does three things in one pass:
  1. Fix 'Unknown' ministry clauses (AGRerun* files that slipped
     through the filename matcher).
  2. Attach source_url, program_name, doc_type, circular_date,
     is_update and updates_which_doc to every clause the Excel
     identifies - this fills the 14.6% source_url coverage gap and
     gives GovKG the supersession edges it needs.
  3. Report coverage per ministry so the gap is visible.

Matching strategy differs per ministry because the Excel files
identify documents differently:
  SW  -> Excel 'doc id' (renamed convention) matches ChromaDB doc_id
         directly, with .pdf suffix stripped/added as needed.
  AG  -> Excel 'doc id' (renamed) first; fall back to 'pdf name'
         (Bengali) for clauses whose doc_id is still the raw name.
  DM  -> Excel 'File name' is a UUID that DOES NOT match ChromaDB's
         'DM_<English topic>' prefix. We match by MEMO NUMBER
         instead: Excel 'issue number' is the memo, which is embedded
         verbatim (or OCR-garbled) in the clause TEXT. Build a
         text-based memo index once, join rows through it.

All updates use Chroma's metadata update API - no re-embedding,
~2 min total on 15k clauses.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import chromadb
import pandas as pd
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

from scripts.chromadb_build import config  # noqa: E402

DATA_DIR = PROJECT_ROOT / "data"
REPORT = PROJECT_ROOT / "data" / "metadata_merge_report.json"

# Bengali->ASCII digit map, same table as shared.py
BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


# ----------------------------------------------------------------
# helpers
# ----------------------------------------------------------------
def clean(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and pd.isna(v):
        return ""
    return str(v).strip()


def norm_doc_id(s: str) -> str:
    """Normalize a doc_id for matching: strip .pdf, lowercase,
    collapse whitespace. Keeps Bengali characters intact."""
    s = s.strip()
    if s.lower().endswith(".pdf"):
        s = s[:-4]
    return re.sub(r"\s+", " ", s).lower()


def norm_memo(s: str) -> str:
    """Strip Bengali digits -> ASCII, drop all non-digits.
    A memo like '৫১.০১.০০০০.০১৩.৯৬.০১৩.২৬.৩৯' becomes
    a bare 20-digit string that matches whether the OCR kept
    the dots or not."""
    s = s.translate(BN_DIGITS)
    digits = re.sub(r"\D", "", s)
    return digits


# ----------------------------------------------------------------
# excel loaders
# ----------------------------------------------------------------
def load_sw() -> dict[str, dict]:
    """Return map: normalized doc_id -> patch dict."""
    df = pd.read_excel(DATA_DIR / "Policies Metadata.xlsx",
                       sheet_name="Metadata")
    out: dict[str, dict] = {}
    for _, row in df.iterrows():
        doc_id_raw = clean(row.get("doc id"))
        if not doc_id_raw:
            continue
        key = norm_doc_id(doc_id_raw)
        out[key] = {
            "source_url": clean(row.get("source_url")),
            "program_name": clean(row.get("program name")),
            "doc_type": clean(row.get("doc type")),
            "circular_date_excel": clean(row.get("circular date")),
            "budget_year": clean(row.get("budget year")),
            "is_update": clean(row.get("is update? ")).lower() == "yes",
            "updates_which_doc": clean(row.get("update with which doc")),
        }
    return out


def load_ag() -> tuple[dict[str, dict], dict[str, dict]]:
    """Return two maps - by renamed doc_id, and by Bengali pdf name."""
    df = pd.read_excel(DATA_DIR / "Agriculture_Policies_Metadata.xlsx",
                       sheet_name="Metadata")
    by_renamed: dict[str, dict] = {}
    by_bengali: dict[str, dict] = {}
    for _, row in df.iterrows():
        renamed = clean(row.get("doc id"))
        bengali = clean(row.get("pdf name"))
        patch = {
            "source_url": clean(row.get("source_url")),
            "program_name": clean(row.get("program name")),
            "doc_type": clean(row.get("doc type")),
            "circular_date_excel": clean(row.get("circular date")),
            "budget_year": clean(row.get("budget year")),
            "is_update": clean(row.get("is update?")).lower() == "yes",
            "updates_which_doc": clean(row.get("update with which doc")),
        }
        if renamed:
            by_renamed[norm_doc_id(renamed)] = patch
        if bengali:
            by_bengali[norm_doc_id(bengali)] = patch
    return by_renamed, by_bengali


def load_dm() -> dict[str, dict]:
    """Return map: normalized MEMO NUMBER -> patch dict.
    Excel's DM doc identifier is a UUID that doesn't match ChromaDB
    doc_ids. Memo numbers do appear in clause text, so we key by them.
    """
    df = pd.read_excel(DATA_DIR / "Diaster policies.xlsx",
                       sheet_name="Sheet1")
    out: dict[str, dict] = {}
    for _, row in df.iterrows():
        memo_raw = clean(row.get("issue number"))
        if not memo_raw:
            continue
        memo = norm_memo(memo_raw)
        if len(memo) < 10:  # too short to be a real memo
            continue
        out[memo] = {
            "source_url": clean(row.get("Url")),
            "program_name": clean(row.get("Program")),
            "doc_type": clean(row.get("Doc type")),
            "circular_date_excel": clean(row.get("Published")),
            "memo_number": memo_raw,
        }
    return out


# ----------------------------------------------------------------
# chroma pagination
# ----------------------------------------------------------------
def pull_all(coll, include):
    total = coll.count()
    ids, docs, metas = [], [], []
    offset, page = 0, 2000
    while offset < total:
        got = coll.get(limit=page, offset=offset, include=include)
        ids.extend(got["ids"])
        if "documents" in include:
            docs.extend(got["documents"])
        if "metadatas" in include:
            metas.extend(got["metadatas"])
        offset += page
    return ids, docs, metas


# ----------------------------------------------------------------
# Unknown ministry fix
# ----------------------------------------------------------------
def infer_ministry_from_id(cid: str) -> str:
    cid_lower = cid.lower()
    if cid.startswith("DM_"):
        return "Disaster Management"
    if "agr" in cid_lower or "কৃষি" in cid:
        return "Agriculture"
    # AGRerun* clauses are the main Unknown bucket; everything that
    # wasn't labeled by filename is Agriculture by elimination here.
    return "Agriculture"


# ----------------------------------------------------------------
# main
# ----------------------------------------------------------------
def main():
    print("Merging Excel metadata into ChromaDB\n")

    print("Loading Excel metadata ...")
    sw = load_sw()
    ag_renamed, ag_bengali = load_ag()
    dm_by_memo = load_dm()
    print(f"  SW: {len(sw)} rows")
    print(f"  AG: {len(ag_renamed)} by renamed, {len(ag_bengali)} by Bengali")
    print(f"  DM: {len(dm_by_memo)} rows with memo numbers")

    print("\nOpening ChromaDB ...")
    client = chromadb.PersistentClient(path=str(config.CHROMADB_DIR))
    coll = client.get_collection(config.COLLECTION_NAME)
    total = coll.count()
    print(f"  {total} clauses in collection")

    print("\nPulling all clauses (docs + metadata) ...")
    ids, docs, metas = pull_all(coll, include=["documents", "metadatas"])
    print(f"  pulled {len(ids)} rows")

    # Build DM memo -> matching clause doc_ids index ONCE
    print("\nBuilding DM memo index from clause text ...")
    memo_pattern = re.compile(r"[০-৯0-9][০-৯0-9.\-\s]{15,}[০-৯0-9]")
    dm_doc_to_memo: dict[str, str] = {}
    for cid, text, meta in zip(ids, docs, metas):
        if meta.get("ministry") != "Disaster Management":
            continue
        doc_id = meta.get("doc_id", "")
        if doc_id in dm_doc_to_memo:
            continue
        # Find any 15+ digit run in the text, normalize, see if it
        # matches an Excel memo.
        for m in memo_pattern.finditer(text):
            candidate = norm_memo(m.group(0))
            if candidate in dm_by_memo:
                dm_doc_to_memo[doc_id] = candidate
                break
    print(f"  matched {len(dm_doc_to_memo)} unique DM documents by memo")

    # Walk every clause and compute the patch
    print("\nComputing patches ...")
    patch_ids: list[str] = []
    patch_metas: list[dict] = []

    counts = {
        "unknown_fixed": 0,
        "sw_matched": 0, "sw_missed": 0,
        "ag_matched": 0, "ag_missed": 0,
        "dm_matched": 0, "dm_missed": 0,
    }

    for cid, meta in zip(ids, metas):
        changed = False
        new_meta = dict(meta)

        # 1. Fix Unknown ministry
        if new_meta.get("ministry") == "Unknown":
            guess = infer_ministry_from_id(cid)
            new_meta["ministry"] = guess
            counts["unknown_fixed"] += 1
            changed = True

        ministry = new_meta.get("ministry", "")
        doc_id = new_meta.get("doc_id", "")
        patch = None

        if ministry == "Social Welfare":
            patch = sw.get(norm_doc_id(doc_id))
            counts["sw_matched" if patch else "sw_missed"] += 1
        elif ministry == "Agriculture":
            patch = ag_renamed.get(norm_doc_id(doc_id)) \
                or ag_bengali.get(norm_doc_id(doc_id))
            counts["ag_matched" if patch else "ag_missed"] += 1
        elif ministry == "Disaster Management":
            memo = dm_doc_to_memo.get(doc_id)
            patch = dm_by_memo.get(memo) if memo else None
            counts["dm_matched" if patch else "dm_missed"] += 1

        if patch:
            # Only overwrite empty / missing fields; never clobber
            # existing good data with Excel blanks.
            for k, v in patch.items():
                if not v:
                    continue
                if not new_meta.get(k):
                    new_meta[k] = v
                    changed = True
            # source_url: always prefer Excel if we have one
            if patch.get("source_url"):
                new_meta["source_url"] = patch["source_url"]
                changed = True

        if changed:
            patch_ids.append(cid)
            patch_metas.append(new_meta)

    print(f"  {len(patch_ids)} clauses need updates")

    # Update in batches - Chroma handles ~1000 per call cleanly
    print("\nWriting updates to ChromaDB ...")
    BATCH = 500
    for i in range(0, len(patch_ids), BATCH):
        coll.update(ids=patch_ids[i:i + BATCH],
                    metadatas=patch_metas[i:i + BATCH])
        print(f"  updated {min(i + BATCH, len(patch_ids))}/{len(patch_ids)}")

    report = {
        "total_clauses": total,
        "updated_clauses": len(patch_ids),
        "unknown_ministries_fixed": counts["unknown_fixed"],
        "coverage": {
            "social_welfare": {
                "matched": counts["sw_matched"],
                "missed": counts["sw_missed"],
                "rate": round(counts["sw_matched"] / max(
                    counts["sw_matched"] + counts["sw_missed"], 1), 3),
            },
            "agriculture": {
                "matched": counts["ag_matched"],
                "missed": counts["ag_missed"],
                "rate": round(counts["ag_matched"] / max(
                    counts["ag_matched"] + counts["ag_missed"], 1), 3),
            },
            "disaster_management": {
                "matched": counts["dm_matched"],
                "missed": counts["dm_missed"],
                "rate": round(counts["dm_matched"] / max(
                    counts["dm_matched"] + counts["dm_missed"], 1), 3),
                "unique_docs_memo_matched": len(dm_doc_to_memo),
            },
        },
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    print(f"\nReport: {REPORT}")
    print(json.dumps(report["coverage"], indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()