"""B4 recall check — find repeals we might be MISSING.
A 'near-miss' = a repeal verb (রহিত/বাতিল/রদ) near a named instrument
(নীতিমালা/আদেশ/...) where the high-precision detector returned False.
Counts across non-holdout; shows snippets from DEV docs only (they shape any
loosening). If dev near-misses are all benefit/contract/beneficiary
cancellations, the detector is right and explicit repeal really is rare.
If some are genuine policy repeals worded differently, we loosen B4a.
"""

from pathlib import Path
import json, unicodedata, importlib.util
import chromadb

REPO = Path(__file__).resolve().parents[2]
SPLIT = REPO / "data" / "benchmark" / "holdout_split_v1.json"
import sys as _sys; _sys.path.insert(0, str(Path(__file__).resolve().parent)); import _paths  # noqa: E402
CHROMA = _paths.CHROMA_PATH
COLL = _paths.COLLECTION

spec = importlib.util.spec_from_file_location(
    "d", str(REPO / "benchmarks" / "pipeline" / "04_u_detect.py")
)
det = importlib.util.module_from_spec(spec)
spec.loader.exec_module(det)


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


VERB = ["রহিত", "বাতিল", "রদ"]
INSTR = ["নীতিমালা", "আদেশ", "পরিপত্র", "প্রজ্ঞাপন", "গেজেট", "সার্কুলার", "স্মারক"]


def near_instrument(text):
    t = nfc(text)
    for v in VERB:
        i = t.find(v)
        while i != -1:
            w = t[max(0, i - 60) : i + 60]
            if any(ins in w for ins in INSTR):
                return True, t[max(0, i - 45) : i + 35]
            i = t.find(v, i + 1)
    return False, ""


def main():
    sp = json.loads(SPLIT.read_text(encoding="utf-8"))
    ho = set(sp["holdout_doc_ids"])
    dev = set(sp.get("dev_doc_ids", []))
    g = (
        chromadb.PersistentClient(path=CHROMA)
        .get_collection(COLL)
        .get(include=["documents", "metadatas"])
    )
    nm = 0
    dev_ex = []
    for d, mt in zip(g["documents"], g["metadatas"]):
        if not mt or mt.get("doc_id") in ho:
            continue
        hit, snip = near_instrument(d)
        if hit and not det.repeal_event(d)[0]:
            nm += 1
            if mt.get("doc_id") in dev and len(dev_ex) < 25:
                dev_ex.append((mt.get("clause_id"), snip))
    print(
        f"near-miss (repeal verb near a named instrument, detector=False), non-holdout: {nm}"
    )
    print(
        "dev examples (classify each: real repeal we missed / benefit / contract / beneficiary):"
    )
    for c, e in dev_ex:
        print(f"  {c} :: {e[:80].replace(chr(10), ' ')}")


if __name__ == "__main__":
    main()
