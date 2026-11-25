"""S (semantic conflict) core — pure logic, no model. Model scoring is injected.

Clause-level NLI on long multi-sentence clauses is weak (the conflicting sentence is
diluted), so each clause is split into sentences, the most rule-bearing ones are kept,
and every (a_sentence, b_sentence) pair is scored in BOTH directions. The clause pair's
contradiction score per direction is the max over sentence pairs; the arg-max pair is
kept as evidence.

Three-valued mapping (never turns uncertainty into "true"):
  s=true    max(p_fwd, p_rev) >= hi
  s=false   max(p_fwd, p_rev) <= lo
  s=unknown otherwise
Raw scores are stored so thresholds can be re-calibrated on human labels without
re-running the model.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Callable, List, Sequence, Tuple

SENT_SPLIT = re.compile(r"(?<=[।!?;])\s+|(?<=\.)\s+(?=[^\d])|\n+")
NORMATIVE = ["হবে", "হইবে", "পাবেন", "পাইবেন", "যোগ্য", "অযোগ্য", "শর্ত", "প্রদান", "টাকা",
             "বয়স", "অগ্রাধিকার", "প্রযোজ্য", "বাতিল", "রহিত", "নিষিদ্ধ", "যাবে না", "জরিমানা",
             "সীমা", "অনূর্ধ্ব", "সর্বোচ্চ", "সর্বনিম্ন", "করতে হবে", "করিতে হইবে"]
NORMATIVE = [unicodedata.normalize("NFC", w) for w in NORMATIVE]

# scorer(premises, hypotheses) -> list of P(contradiction), same length
Scorer = Callable[[Sequence[str], Sequence[str]], List[float]]


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s or "")


def sentences(text: str, min_chars: int = 25, max_chars: int = 600) -> List[str]:
    out = []
    for s in SENT_SPLIT.split(nfc(text)):
        s = " ".join(s.split())
        if len(s) >= min_chars:
            out.append(s[:max_chars])
    return out or ([" ".join(nfc(text).split())[:max_chars]] if text and text.strip() else [])


def top_rule_sentences(text: str, k: int) -> List[str]:
    sents = sentences(text)
    scored = sorted(enumerate(sents), key=lambda x: (-sum(w in x[1] for w in NORMATIVE), x[0]))
    keep = sorted(i for i, _ in scored[:k])          # keep document order
    return [sents[i] for i in keep]


@dataclass
class SResult:
    p_fwd: float
    p_rev: float
    s_result: str
    best_fwd: Tuple[str, str] = ("", "")
    best_rev: Tuple[str, str] = ("", "")
    n_pairs: int = 0
    notes: List[str] = field(default_factory=list)


def to_trivalent(p_fwd: float, p_rev: float, lo: float, hi: float) -> str:
    m = max(p_fwd, p_rev)
    if m >= hi:
        return "true"
    if m <= lo:
        return "false"
    return "unknown"


def score_pair(text_a: str, text_b: str, scorer: Scorer, k: int = 4,
               lo: float = 0.10, hi: float = 0.90) -> SResult:
    sa, sb = top_rule_sentences(text_a, k), top_rule_sentences(text_b, k)
    if not sa or not sb:
        return SResult(0.0, 0.0, "unknown", notes=["empty side"])
    pairs = [(x, y) for x in sa for y in sb]
    fwd = scorer([x for x, _ in pairs], [y for _, y in pairs])
    rev = scorer([y for _, y in pairs], [x for x, _ in pairs])
    i_f = max(range(len(pairs)), key=lambda i: fwd[i])
    i_r = max(range(len(pairs)), key=lambda i: rev[i])
    return SResult(p_fwd=float(fwd[i_f]), p_rev=float(rev[i_r]),
                   s_result=to_trivalent(fwd[i_f], rev[i_r], lo, hi),
                   best_fwd=pairs[i_f], best_rev=(pairs[i_r][1], pairs[i_r][0]),
                   n_pairs=len(pairs))


# Bangla sanity probe: (premise, hypothesis, expected) — expected "contradiction" or "not".
PROBE = [
    ("বিধবা ভাতার জন্য আবেদনকারীর বয়স অবশ্যই ১৮ বছরের বেশি হতে হবে।",
     "বিধবা ভাতার জন্য আবেদনকারীর বয়সের কোনো শর্ত নেই।", "contradiction"),
    ("প্রতিবন্ধী ভাতাভোগী শিক্ষার্থী উপবৃত্তি পাওয়ার যোগ্য নয়।",
     "প্রতিবন্ধী ভাতাভোগী শিক্ষার্থী উপবৃত্তি পাওয়ার যোগ্য।", "contradiction"),
    ("ঋণ ১০ কিস্তিতে পরিশোধ করতে হবে।",
     "ঋণের টাকা দশটি কিস্তিতে ফেরত দিতে হয়।", "not"),
    ("জেলা প্রশাসক ৫ দিনের মধ্যে উপ-বরাদ্দ পাঠাবেন।",
     "উপজেলা কমিটি প্রকল্প তালিকা প্রস্তুত করবে।", "not"),
]


def probe_ok(scorer: Scorer, threshold: float = 0.5) -> Tuple[bool, List[Tuple[str, float, bool]]]:
    p = scorer([a for a, _, _ in PROBE], [b for _, b, _ in PROBE])
    rows = []
    for (a, b, exp), s in zip(PROBE, p):
        ok = (s >= threshold) if exp == "contradiction" else (s < threshold)
        rows.append((exp, float(s), ok))
    return all(r[2] for r in rows), rows
