"""Shared helpers for the Unmochon-300 benchmark (pure; no corpus access)."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from pathlib import Path

MINISTRIES = ["Social Welfare", "Agriculture", "Disaster Management"]
PREFIX = {"Social Welfare": "SW", "Agriculture": "AG", "Disaster Management": "DM"}
CASE_TYPES = ["answerable", "misspelled", "multi_evidence", "verified_missing", "unrelated"]
ANSWER_ACTIONS = {"ANSWER_FROM_EVIDENCE", "SHOW_SOURCE_VERSIONS"}
EXPECTED_ACTIONS = {  # case_type -> set of correct pipeline actions
    "answerable": ANSWER_ACTIONS, "misspelled": ANSWER_ACTIONS, "multi_evidence": ANSWER_ACTIONS,
    "verified_missing": {"REQUEST_RESEARCH_PERMISSION"}, "unrelated": {"DECLINE_OUT_OF_DOMAIN"},
}
TARGET = {  # (case_type, ministry) -> count ; ministry None = any
    **{("answerable", m): 60 for m in MINISTRIES},
    **{("misspelled", m): 15 for m in MINISTRIES},
    **{("multi_evidence", m): 5 for m in MINISTRIES},
    ("verified_missing", None): 30,  # ~10 SW/AG/DM-adjacent each side + other-ministry govt
    ("unrelated", None): 30,          # NOT government-related at all
}
BN = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_MINISTRY_TOKEN = re.compile(r"^(sw|sm|ag|dm|social\w*|socia\w*|agri\w*|disaster\w*|ministry)$", re.I)
_YEAR = re.compile(r"^(19|20)\d\d")
# Same programme, different spellings across editions -> one family (prevents leakage).
FAMILY_ALIAS = {
    "oldageall": "oaa", "oldageallowance": "oaa", "oaa": "oaa",
    "disaallow": "disability", "disallow": "disability", "da": "disability", "da_edu": "disability",
    "depr_hijra": "hijra", "hijra": "hijra",
    "widow": "widow",
}


_PAREN = re.compile(r"\([^)]*\)")
_NOISE = {"fy", "অর্থবছরে", "অর্থবছর", "অর্থ", "বছরে", "budget", "related", "the", "in", "of"}


def _head_words(text: str, n: int = 4) -> str:
    """Year-free, bracket-free first n words: groups editions of one programme."""
    t = _PAREN.sub(" ", (text or "").translate(BN).lower())
    words = [w for w in re.split(r"[_\s\-\.,/:;'\"]+", t)
             if w and not w.isdigit() and not _YEAR.match(w) and w not in _NOISE]
    return "_".join(words[:n])


# A keyword anywhere in the family key -> one programme family (different titles, same scheme).
PROGRAM_KEYWORDS = [("টিআর", "tr"), ("গ্রামীণ_অবকাঠামো_রক্ষণাবেক্ষণ", "tr"), ("kabikha", "kabikha"), ("kabita", "kabikha"),
                    ("কাবিখা", "kabikha"), ("কাবিটা", "kabikha"), ("কাজের_বিনিময়ে_খাদ্য", "kabikha"),
                    ("ffw", "kabikha"), ("egpp", "egpp")]


def _programme(fam: str) -> str:
    pfx, key = fam[:2], fam[2:]
    for kw, name in PROGRAM_KEYWORDS:
        if kw in key:
            return "D:" + name
    return pfx + key


def document_family(doc_id: str | None, program: str | None) -> str:
    return _programme(_document_family(doc_id, program))


def _document_family(doc_id: str | None, program: str | None) -> str:
    """Programme-level grouping used for the dev/heldout split.
    Over-merging is acceptable (stricter split); under-merging leaks editions."""
    if program and program.strip() and program.strip() not in ("-----", "nan"):
        return "P:" + (_head_words(program) or " ".join(program.split()).lower())
    stem = re.sub(r"\.pdf$", "", (doc_id or "").translate(BN), flags=re.I)
    toks = [t for t in re.split(r"[_\s\-\.,]+", stem) if t]
    head = []
    for t in toks:
        if _YEAR.match(t):
            break
        head.append(t.lower())
    while head and _MINISTRY_TOKEN.match(head[0]) and len(head) > 1:
        head.pop(0)
    key = "_".join(head)
    if key in FAMILY_ALIAS:
        return "D:" + FAMILY_ALIAS[key]
    return "D:" + (_head_words(key) or _head_words(stem) or stem.lower())


def split_for(family: str) -> str:
    return "heldout" if int(hashlib.sha256(family.encode("utf-8")).hexdigest(), 16) % 3 == 0 else "dev"


def nfc(text):
    """Canonical Unicode form. The index mixes precomposed (U+09DF য়) and decomposed
    (U+09AF U+09BC) Bengali; compare IDs and tokenize text only after this."""
    return unicodedata.normalize("NFC", text) if isinstance(text, str) else text


def read_jsonl(path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path, rows) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")


def sha256_file(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def frac(k: int, n: int) -> str:
    return f"{k}/{n}"
