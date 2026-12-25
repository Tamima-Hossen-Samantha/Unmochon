"""B4a — repeal-construction detector (high precision, low recall).
Fires only on: [named prior instrument] + hereby (এতদ্বারা/এতত্বারা) +
repeal verb (রহিত/বাতিল/রদ) + completion (করা হলো/হইল), and NOT in a
recipient/contract context. প্রতিস্থাপন/স্থলাভিষিক্ত are NOT repeal in v1 —
the audit showed they are beneficiary substitution in this corpus.
"""

from pathlib import Path
import unicodedata
import chromadb

import sys as _sys; _sys.path.insert(0, str(Path(__file__).resolve().parent)); import _paths  # noqa: E402
CHROMA = _paths.CHROMA_PATH
COLL = _paths.COLLECTION


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


HEREBY = ["এতদ্বারা", "এতত্বারা", "এতদ্দ্বারা"]
VERB = ["রহিত", "বাতিল", "রদ"]
DONE = ["করা হলো", "করা হইল", "করা হল", "হইল", "হলো"]
INSTR = ["নীতিমালা", "পরিপত্র", "আদেশ", "প্রজ্ঞাপন", "গেজেট", "সার্কুলার", "স্মারক"]
EXCLUDE = ["ভাতাভোগী", "সুবিধাভোগী", "গ্রহীতা", "গ্রহিতা", "চুক্তি"]


def repeal_event(text):
    """(is_repeal, evidence_snippet). High precision, low recall by design."""
    t = nfc(text)
    for v in VERB:
        i = t.find(v)
        while i != -1:
            before = t[max(0, i - 80) : i]
            after = t[i : i + 40]
            local = t[max(0, i - 30) : i + 30]
            if (
                any(h in before for h in HEREBY)
                and any(d in after for d in DONE)
                and any(ins in before for ins in INSTR)
                and not any(x in local for x in EXCLUDE)
            ):
                return True, t[max(0, i - 45) : i + 25]
            i = t.find(v, i + 1)
    return False, ""


def main():
    tests = {
        "SW_INST_2011_06_Policy_v1_C0002": True,  # real repeal of নীতিমালা-২০০৬
        "SW_INST_2019_10_Policy_v1_C0084": False,  # benefit cancellation
        "SW_DA_2021_08_Gazette_v1_C0035": False,  # contract termination
        "SW_DA_2013_00_Policy_v1_C0033": False,  # beneficiary replacement
    }
    col = chromadb.PersistentClient(path=CHROMA).get_collection(COLL)
    got = col.get(ids=list(tests), include=["documents"])
    text_by = dict(zip(got["ids"], got["documents"]))
    ok = True
    for cid, expect in tests.items():
        res, ev = repeal_event(text_by.get(cid, ""))
        tag = "OK" if res == expect else "FAIL"
        ok = ok and res == expect
        print(f"[{tag}] {cid}: repeal={res} (expected {expect})  {ev[:60]}")
    print("ALL PASS" if ok else "SOME FAILED")


if __name__ == "__main__":
    main()
