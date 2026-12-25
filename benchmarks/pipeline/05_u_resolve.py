"""B4b — supersession resolver v3 (candidate proposer).
Extracts year + program token + instrument type from the REPEAL SENTENCE only
(the one with a repeal verb + instrument), not the whole snippet — so a nearby
year/type from the amend or proviso sentence can't leak in. Proposes candidates;
U stays unknown until the instrument identity and scope are source-verified.
"""

from pathlib import Path
import re, sys, importlib.util
import chromadb

REPO = Path(__file__).resolve().parents[2]
import sys as _sys; _sys.path.insert(0, str(Path(__file__).resolve().parent)); import _paths  # noqa: E402
CHROMA = _paths.CHROMA_PATH
COLL = _paths.COLLECTION
spec = importlib.util.spec_from_file_location(
    "d", str(REPO / "benchmarks" / "pipeline" / "04_u_detect.py")
)
det = importlib.util.module_from_spec(spec)
spec.loader.exec_module(det)

BN = "০১২৩৪৫৬৭৮৯"


def ascii_digits(s):
    return (s or "").translate(str.maketrans(BN, "0123456789"))


def years_in(text):
    return {int(y) for y in re.findall(r"(?:19|20)\d\d", ascii_digits(text))}


def toks(d):
    return {x.upper() for x in re.split(r"[^A-Za-z0-9]+", d) if x}


PROGRAM_TERMS = [
    ("প্রতিবন্ধী", ["DA", "DisaAllow", "DisAllow"]),
    ("শিক্ষা উপবৃত্তি", ["edu"]),
    ("বিধবা", ["WA", "Widow"]),
    ("স্বামী নিগৃহীতা", ["WA", "Widow"]),
    ("বয়স্ক", ["OAA", "OldAgeAll"]),
]
INSTR_TYPE = [
    ("নীতিমালা", "POLICY"),
    ("আইন", "LAW"),
    ("অধ্যাদেশ", "ORDINANCE"),
    ("পরিপত্র", "CIRCULAR"),
    ("প্রজ্ঞাপন", "GAZETTE"),
    ("গেজেট", "GAZETTE"),
]


def repeal_sentence(evidence):
    for s in re.split(r"[।|]", evidence or ""):
        if any(v in s for v in det.VERB) and any(i in s for i in det.INSTR):
            return s
    return evidence or ""


def resolve_target(evidence, repealing_doc, all_doc_ids):
    sent = repeal_sentence(evidence)
    yrs = years_in(sent)
    rep_year = max(years_in(repealing_doc), default=9999)
    codes = {c.upper() for term, cs in PROGRAM_TERMS if term in sent for c in cs}
    types = {ty for w, ty in INSTR_TYPE if w in sent}
    cands = []
    for d in all_doc_ids:
        if d == repealing_doc:
            continue
        dt = toks(d)
        dy = years_in(d)
        if (
            (dy & yrs)
            and any(y < rep_year for y in dy)
            and (codes & dt)
            and ((not types) or (types & dt))
        ):
            cands.append(d)
    return sorted(yrs), sorted(codes), sorted(types), sorted(cands)


def main():
    col = chromadb.PersistentClient(path=CHROMA).get_collection(COLL)
    g = col.get(include=["documents", "metadatas"])
    all_doc_ids = sorted(
        {(mt or {}).get("doc_id") for mt in g["metadatas"] if mt and mt.get("doc_id")}
    )
    ev = rep_doc = None
    for d, mt in zip(g["documents"], g["metadatas"]):
        if mt and mt.get("clause_id") == "SOCIALMin_DisaAllow_2025_01_Policy_v1_C0029":
            ev = det.repeal_event(d)[1]
            rep_doc = mt.get("doc_id")
            break
    yrs, codes, types, cands = resolve_target(ev, rep_doc, all_doc_ids)
    print("repeal sentence:", repr(repeal_sentence(ev)))
    print("years:", yrs, "| codes:", codes, "| types:", types)
    print("candidates:", cands)
    want = {"SW_DA_2013_00_Policy_v1", "SW_DA_edu_2013_00_Policy_v1"}
    cs = set(cands)
    ok = cs == want
    print("PASS" if ok else f"FAIL — missing {want - cs} / unexpected {cs - want}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
