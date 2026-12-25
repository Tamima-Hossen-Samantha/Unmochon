"""Locate local clause IDs for the first B4b fixture:
2013 stipend §12(3): student already receiving another govt disability allowance
                     is disqualified from the stipend.
2025 §5: eligible student already receiving the allowance gets the DIFFERENCE
         between stipend and allowance.
"""

from pathlib import Path
import unicodedata
import chromadb

import sys as _sys; _sys.path.insert(0, str(Path(__file__).resolve().parent)); import _paths  # noqa: E402
CHROMA = _paths.CHROMA_PATH
COLL = _paths.COLLECTION


def norm(s):
    return " ".join(unicodedata.normalize("NFC", s or "").split())


def main():
    g = (
        chromadb.PersistentClient(path=CHROMA)
        .get_collection(COLL)
        .get(include=["documents", "metadatas"])
    )

    def rows(did):
        return sorted(
            (mt["clause_id"], norm(d))
            for d, mt in zip(g["documents"], g["metadatas"])
            if mt and mt.get("doc_id") == did
        )

    print(
        "=== 2013 stipend — disqualification for receiving another allowance (around §12) ==="
    )
    for cid, t in rows("SW_DA_edu_2013_00_Policy_v1"):
        if "ভাতা" in t and any(
            k in t
            for k in [
                "যোগ্য হবে না",
                "পাবে না",
                "বিবেচিত হবে না",
                "একযোগে",
                "একই সাথে",
                "অন্য কোন",
            ]
        ):
            print(f"  {cid}: {t[:210]}")

    print("\n=== 2025 — difference between stipend and allowance (around §5) ===")
    for cid, t in rows("SOCIALMin_DisaAllow_2025_01_Policy_v1"):
        if any(
            k in t for k in ["পার্থক্য", "ব্যবধান", "অতিরিক্ত অংশ", "বিয়োগ", "উভয়"]
        ):
            print(f"  {cid}: {t[:210]}")


if __name__ == "__main__":
    main()
