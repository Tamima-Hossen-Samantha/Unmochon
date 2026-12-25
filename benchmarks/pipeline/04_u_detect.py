"""B4a — repeal-construction detector v5 (high precision). Verb must act on an
instrument in the SAME affirmative sentence.
 (1) hereby: [instrument] + এতদ্বারা + রহিত/বাতিল + করা হলো, one sentence.
 (2) prior-issuance: পূর্বে/ইতোপূর্বে জারীকৃত ... [instrument] directly before
     রহিত/বাতিল + affirmative, one sentence. kind=blanket if সকল near the target.
Rejected: authority refs (অনুসারে/অনুযায়ী between instrument and verb),
conditionals (গেলে/হলে), recipient/contract context, cross-sentence matches.
Whitespace normalized. Returns (bool, evidence, kind).
"""

from pathlib import Path
import sys, unicodedata
import chromadb

import sys as _sys; _sys.path.insert(0, str(Path(__file__).resolve().parent)); import _paths  # noqa: E402
CHROMA = _paths.CHROMA_PATH
COLL = _paths.COLLECTION


def norm(s):
    return " ".join(unicodedata.normalize("NFC", s or "").split())


HEREBY = ["এতদ্বারা", "এতত্বারা", "এতদ্দ্বারা"]
VERB = ["রহিত", "বাতিল", "রদ"]
DONE = ["করা হলো", "করা হইল", "করা হল"]
INSTR = [
    "নীতিমালা",
    "পরিপত্র",
    "আদেশ",
    "প্রজ্ঞাপন",
    "গেজেট",
    "সার্কুলার",
    "স্মারক",
    "পদ্ধতি",
    "বিধিবিধান",
    "নির্দেশিকা",
]
EXCLUDE = [
    "ভাতাভোগী",
    "সুবিধাভোগী",
    "গ্রহীতা",
    "গ্রহিতা",
    "চুক্তি",
    "অনুমতিপত্র",
    "পরিচয়পত্র",
]
PRIOR = [
    "পূর্বে জারীকৃত",
    "পূর্বে জারিকৃত",
    "ইতঃপূর্বে জারীকৃত",
    "ইতঃপূর্বে জারিকৃত",
    "ইতোপূর্বে জারীকৃত",
    "ইতোপূর্বে জারিকৃত",
]
AFFIRM = [
    "বলে গণ্য হবে",
    "বলে গণ্য হইবে",
    "বলিয়া গণ্য হইবে",
    "বলিয়া গণ্য হবে",
    "করা হলো",
    "করা হইল",
    "করা হল",
    "রহিত হয়ে",
    "রহিত হওয়া",
    "রহিত হইবে",
]
NEG = ["যাবে না", "যায় না", "হবে না", "যাইবে না"]
COND = ["গেলে", "হলে", "হইলে"]
AUTH = ["অনুসারে", "অনুযায়ী", "মোতাবেক"]
DELIM = ["।", "|"]


def _sent_fwd(t, j):
    cands = [k for k in (t.find(d, j) for d in DELIM) if k != -1]
    end = min(cands) if cands else len(t)
    end = min(end, j + 160)
    return t[j:end], end


def _sent_around(t, pos):
    start = max([t.rfind(d, 0, pos) for d in DELIM] + [-1]) + 1
    cands = [k for k in (t.find(d, pos) for d in DELIM) if k != -1]
    end = min(cands) if cands else len(t)
    return t[start:end], start


def repeal_event(text):
    """(is_repeal, evidence, kind). High precision, low recall."""
    t = norm(text)
    # (1) hereby, within one sentence
    for v in VERB:
        i = t.find(v)
        while i != -1:
            sent, s0 = _sent_around(t, i)
            vi = i - s0
            pre = sent[:vi]
            post = sent[vi : vi + 40]
            if (
                any(h in sent for h in HEREBY)
                and any(ins in pre for ins in INSTR)
                and any(d in post for d in DONE)
                and not any(x in sent for x in EXCLUDE)
                and not any(c in post for c in COND)
                and not any(a in pre[-45:] for a in AUTH)
            ):
                return True, sent[:150], "named_hereby"
            i = t.find(v, i + 1)
    # (2) prior-issuance, verb bound to instrument, one sentence
    for p in PRIOR:
        j = t.find(p)
        while j != -1:
            sent, end = _sent_fwd(t, j)
            for v in VERB:
                vi = sent.find(v)
                if vi == -1:
                    continue
                pre = sent[:vi][-45:]
                post = sent[vi : vi + 30]
                if (
                    any(ins in pre for ins in INSTR)
                    and any(a in post for a in AFFIRM)
                    and not any(au in pre for au in AUTH)
                    and not any(c in post for c in COND)
                    and not any(x in sent for x in EXCLUDE)
                ):
                    kind = "blanket_prior" if "সকল" in pre else "named_prior"
                    return True, t[max(0, j - 35) : min(len(t), end + 55)], kind
            j = t.find(p, j + 1)
    return False, "", ""


def main():
    id_tests = {
        "SW_INST_2011_06_Policy_v1_C0002": True,  # named hereby
        "013-057_C0071": True,  # blanket
        "SOCIALMin_DisaAllow_2025_01_Policy_v1_C0029": True,  # named repeal of 2013 policy
        "SW_HSS_2020_00_Policy_v1_C0053": True,  # রহিত হয়ে
        "SW_INST_2019_10_Policy_v1_C0084": False,  # benefit cancellation
        "SW_DA_2021_08_Gazette_v1_C0035": False,  # contract termination
        "SW_DA_2013_00_Policy_v1_C0025": False,  # individual benefit-order cancel
        "SW_DA_2013_00_Policy_v1_C0033": False,  # beneficiary replacement
    }
    text_tests = {
        "pos_linebreak": (
            "সার বিতরণ সম্পর্কিত পূর্বে জারীকৃত সকল আদেশ বাতিল বলে\nগণ্য হবে।",
            True,
        ),
        "neg_cannot_cancel": ("পূর্বে জারীকৃত সকল আদেশ বাতিল করা যাবে না।", False),
        "neg_next_sentence": (
            "পূর্বে জারীকৃত সকল আদেশ পর্যালোচনা করুন। আবেদন বাতিল হলে জানান।",
            False,
        ),
        "neg_id_cards": ("পূর্বে জারীকৃত সকল পরিচয়পত্র বাতিল বলে গণ্য হবে।", False),
        "neg_amendment": (
            "ইতোপূর্বে জারিকৃত নির্দেশিকা সংশোধন/পরিমার্জনক্রমে নিম্নবর্ণিতরূপে।",
            False,
        ),
        "neg_authority": (
            "ইতোপূর্বে জারীকৃত নীতিমালা অনুসারে আবেদনকারীর অনুমতিপত্র বাতিল করা হলো।",
            False,
        ),
        "neg_conditional": (
            "ইতোপূর্বে জারীকৃত নীতিমালা রহিত হয়ে গেলে নতুন বিধান প্রযোজ্য হবে।",
            False,
        ),
        "neg_cross_sent": (
            "নীতিমালা এতদ্বারা প্রকাশ করা হলো। আবেদন বাতিল হলে ব্যবস্থা করা হলো।",
            False,
        ),
    }
    col = chromadb.PersistentClient(path=CHROMA).get_collection(COLL)
    got = col.get(ids=list(id_tests), include=["documents"])
    text_by = dict(zip(got["ids"], got["documents"]))
    ok = True
    missing = [cid for cid in id_tests if cid not in text_by]
    if missing:
        print("MISSING fixtures (FAIL):", missing)
        ok = False
    for cid, expect in id_tests.items():
        if cid not in text_by:
            continue
        res, ev, kind = repeal_event(text_by[cid])
        tag = "OK" if res == expect else "FAIL"
        ok = ok and res == expect
        print(f"[{tag}] {cid}: repeal={res} {kind} (exp {expect})")
    for name, (txt, expect) in text_tests.items():
        res, ev, kind = repeal_event(txt)
        tag = "OK" if res == expect else "FAIL"
        ok = ok and res == expect
        print(f"[{tag}] {name}: repeal={res} {kind} (exp {expect})")
    print("ALL PASS" if ok else "SOME FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
