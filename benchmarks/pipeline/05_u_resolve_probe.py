"""B4b grounding probe — what does the disability repeal name, and does it resolve?
Prints the full C0029 repeal sentence + proviso, and lists disability-related docs
with dates so we can see which 2013 instrument it points to (Act vs Policy).
"""

from pathlib import Path
import unicodedata
import chromadb

import sys as _sys; _sys.path.insert(0, str(Path(__file__).resolve().parent)); import _paths  # noqa: E402
CHROMA = _paths.CHROMA_PATH
COLL = _paths.COLLECTION
TARGET = "SOCIALMin_DisaAllow_2025_01_Policy_v1_C0029"


def norm(s):
    return " ".join(unicodedata.normalize("NFC", s or "").split())


def main():
    col = chromadb.PersistentClient(path=CHROMA).get_collection(COLL)
    g = col.get(include=["documents", "metadatas"])
    for d, mt in zip(g["documents"], g["metadatas"]):
        if mt and mt.get("clause_id") == TARGET:
            t = norm(d)
            k = t.find("ইতোপূর্বে")
            print("=== C0029 repeal context ===")
            print(repr(t[max(0, k - 30) : k + 230]))
            print(
                "repealing doc:",
                mt.get("doc_id"),
                "| date:",
                mt.get("circular_date_excel"),
            )
            break
    print("\n=== disability-related docs (doc_id :: program :: date) ===")
    seen = {}
    for mt in g["metadatas"]:
        if not mt:
            continue
        did = mt.get("doc_id") or ""
        prog = mt.get("program_name") or ""
        if (
            "disaallow" in did.lower()
            or "sw_da" in did.lower()
            or "প্রতিবন্ধী" in prog
            or "প্রতিবন্ধী" in did
        ):
            seen[did] = (prog[:45], mt.get("circular_date_excel"))
    for did, (prog, date) in sorted(seen.items()):
        print(f"  {did} :: {prog} :: {date}")


if __name__ == "__main__":
    main()
