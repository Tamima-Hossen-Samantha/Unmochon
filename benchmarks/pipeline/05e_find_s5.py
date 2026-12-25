"""Pin the §5 clause in the 2025 policy. 2013 anchor = ..._C0030 (confirmed).
§5 relates stipend (উপবৃত্তি) and allowance (ভাতা), so surface 2025 clauses that
mention both. If none appears, §5 isn't cleanly indexed (OCR/chunk gap).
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

    print("=== 2013 anchor C0030 (full) ===")
    for cid, t in rows("SW_DA_edu_2013_00_Policy_v1"):
        if cid.endswith("_C0030"):
            print(t, "\n")
            break

    print("=== 2025 clauses mentioning BOTH উপবৃত্তি and ভাতা (candidate §5) ===")
    hits = 0
    for cid, t in rows("SOCIALMin_DisaAllow_2025_01_Policy_v1"):
        if "উপবৃত্তি" in t and "ভাতা" in t:
            print(f"\n  {cid}: {t[:320]}")
            hits += 1
    if not hits:
        print(
            "  (none — §5 not cleanly indexed; treat as source-backed pair with a missing anchor)"
        )


if __name__ == "__main__":
    main()
