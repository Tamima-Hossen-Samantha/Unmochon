"""Verify identity of the two 2013 disability targets — compare title/memo/authority
from their header clauses: one instrument indexed twice, or two instruments?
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
    for did in ["SW_DA_2013_00_Policy_v1", "SW_DA_edu_2013_00_Policy_v1"]:
        cl = sorted(
            (mt["clause_id"], norm(d))
            for d, mt in zip(g["documents"], g["metadatas"])
            if mt and mt.get("doc_id") == did
        )
        print(f"\n=== {did}  (clauses: {len(cl)}) ===")
        for cid, t in cl[:3]:
            print(f"  {cid}: {t[:180]}")


if __name__ == "__main__":
    main()
