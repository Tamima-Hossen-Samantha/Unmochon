"""Locate 2025 §5 (ব্যবধানের সমপরিমাণ অর্থ): scan whole doc for the phrase, then
dump C0009..C0014 full text. Either pins §5's chunk ID or confirms it's missing.
"""

from pathlib import Path
import unicodedata
import chromadb

import sys as _sys; _sys.path.insert(0, str(Path(__file__).resolve().parent)); import _paths  # noqa: E402
CHROMA = _paths.CHROMA_PATH
COLL = _paths.COLLECTION
DOC = "SOCIALMin_DisaAllow_2025_01_Policy_v1"
PHRASES = ["ব্যবধানের সমপরিমাণ", "ব্যবধান", "সমপরিমাণ", "বিয়োগ"]


def norm(s):
    return " ".join(unicodedata.normalize("NFC", s or "").split())


def main():
    g = (
        chromadb.PersistentClient(path=CHROMA)
        .get_collection(COLL)
        .get(include=["documents", "metadatas"])
    )
    rows = sorted(
        (mt["clause_id"], norm(d))
        for d, mt in zip(g["documents"], g["metadatas"])
        if mt and mt.get("doc_id") == DOC
    )

    print("=== whole-doc scan for §5 phrases ===")
    found = False
    for cid, t in rows:
        for p in PHRASES:
            k = t.find(p)
            if k != -1:
                print(f"  {cid} [{p}]: ...{t[max(0, k-50): k+140]}...")
                found = True
                break
    if not found:
        print(
            "  none anywhere -> §5 anchor MISSING; use the PDF text for the reasoning fixture"
        )

    print("\n=== full text C0009..C0014 ===")
    want = {f"{DOC}_C{n:04d}" for n in range(9, 15)}
    for cid, t in rows:
        if cid in want:
            print(f"\n--- {cid} ---\n{t}")


if __name__ == "__main__":
    main()
