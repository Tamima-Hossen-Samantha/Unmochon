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

# scorer(premises, hypotheses) -> list of P(contradiction), same length            (v1)
Scorer = Callable[[Sequence[str], Sequence[str]], List[float]]
# scorer3(premises, hypotheses) -> list of (P(contradiction), P(entailment)) pairs   (v2)
Scorer3 = Callable[[Sequence[str], Sequence[str]], List[Tuple[float, float]]]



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


# ---------------------------------------------------------------- v2 scoring
# v1 took the MAX contradiction over up to 32 sentence-pair x direction checks, which is
# biased high and fires on sentences about different subjects (programme A pays X,
# programme B pays Y). v2 requires: same subject (word overlap), contradiction in BOTH
# directions (score = the lower one), and contradiction > entailment in both directions.

_WORD = re.compile(r"[\u0980-\u09FFA-Za-z]{3,}")
STOP = {nfc(w) for w in [
    "এবং", "অথবা", "করা", "করতে", "হবে", "হইবে", "জন্য", "থেকে", "হতে", "এই", "সকল", "কোন",
    "কোনো", "তার", "তাদের", "সংশ্লিষ্ট", "নিম্নরূপ", "অনুযায়ী", "প্রদান", "করিবে", "করবে",
    "থাকবে", "থাকিবে", "বিষয়ে", "ক্ষেত্রে", "যাহা", "যেমন", "উক্ত", "নিম্নবর্ণিত", "বাংলাদেশ"]}


def content_words(text: str) -> set:
    return {w for w in _WORD.findall(nfc(text)) if w not in STOP}


def overlap(a: str, b: str) -> float:
    wa, wb = content_words(a), content_words(b)
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


@dataclass
class SResult2:
    score: float                 # symmetric contradiction score of the best same-subject pair
    s_result: str
    p_fwd: float = 0.0           # P(contradiction) A->B of the best pair
    p_rev: float = 0.0           # P(contradiction) B->A of the best pair
    best: Tuple[str, str] = ("", "")
    best_overlap: float = 0.0
    n_pairs: int = 0
    n_same_subject: int = 0
    reason: str = ""
    e_fwd: float = 0.0           # P(entailment) A->B of the reported pair
    e_rev: float = 0.0


def score_pair_v2(text_a: str, text_b: str, scorer3: Scorer3, k: int = 4, lo: float = 0.10,
                  hi: float = 0.90, min_overlap: float = 0.15, ent_hi: float = 0.80) -> SResult2:
    sa, sb = top_rule_sentences(text_a, k), top_rule_sentences(text_b, k)
    if not sa or not sb:
        return SResult2(0.0, "unknown", reason="empty side")
    pairs = [(x, y) for x in sa for y in sb]
    gated = [(x, y, ov) for x, y in pairs if (ov := overlap(x, y)) >= min_overlap]
    if not gated:
        # Absence of an aligned sentence pair is missing evidence, not proof of compatibility
        # (OCR loss, paraphrase, dropped operative sentence) -> unknown, never false.
        return SResult2(0.0, "unknown", n_pairs=len(pairs), reason="no aligned sentence pair")
    fwd = scorer3([x for x, _, _ in gated], [y for _, y, _ in gated])
    rev = scorer3([y for _, y, _ in gated], [x for x, _, _ in gated])
    best_i, best_s = -1, 0.0
    for i, ((cf, ef), (cr, er)) in enumerate(zip(fwd, rev)):
        sym = min(cf, cr) if (cf > ef and cr > er) else 0.0
        if sym > best_s:
            best_i, best_s = i, sym
    # "false" needs POSITIVE evidence of compatibility on aligned text: some aligned pair with
    # strong entailment (either direction) and low contradiction both ways. A low contradiction
    # score alone (neutral output, omitted exception, unreadable span) stays "unknown".
    compatible = [j for j, ((cf, ef), (cr, er)) in enumerate(zip(fwd, rev))
                  if max(ef, er) >= ent_hi and max(cf, cr) <= lo]
    # "false" also requires: (1) NO aligned pair shows contradiction above lo in EITHER direction
    # (a multi-rule clause can agree on one sentence and conflict on another), and (2) every
    # selected rule sentence of at least one side was aligned to something (no rule left
    # uncompared).
    any_contra = max(max(cf, cr) for (cf, _), (cr, _) in zip(fwd, rev)) > lo
    def is_rule(t):
        return any(w in t for w in NORMATIVE)
    rules_a, rules_b = {x for x in sa if is_rule(x)}, {y for y in sb if is_rule(y)}
    cov_a = bool(rules_a) and rules_a <= {x for x, _, _ in gated}
    cov_b = bool(rules_b) and rules_b <= {y for _, y, _ in gated}
    if best_s >= hi:
        res, reason, i = "true", "aligned: contradiction both directions", best_i
    elif compatible and not any_contra and (cov_a or cov_b):
        res, reason, i = "false", "aligned: compatible (entailment), all rules of one side covered", compatible[0]
    elif compatible and not any_contra:
        res, reason, i = "unknown", "aligned: compatible on some rules, others uncompared", compatible[0]
    elif compatible:
        res, reason, i = "unknown", "aligned: compatible on one pair, contradiction signal on another", compatible[0]
    else:
        res = "unknown"
        reason = "aligned: indeterminate (neutral or mid score)"
        i = best_i if best_i >= 0 else max(range(len(gated)), key=lambda j: min(fwd[j][0], rev[j][0]))
    x, y, ov = gated[i]
    return SResult2(score=best_s, s_result=res, p_fwd=float(fwd[i][0]), p_rev=float(rev[i][0]),
                    best=(x, y), best_overlap=round(ov, 3), n_pairs=len(pairs),
                    n_same_subject=len(gated), reason=reason,
                    e_fwd=float(fwd[i][1]), e_rev=float(rev[i][1]))
