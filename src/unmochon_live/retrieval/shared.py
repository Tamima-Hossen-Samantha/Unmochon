"""Shared helpers for the retrieval package.

Kept small on purpose. Anything that lives here is used by more than
one module - digit normalization is used by every extractor, Bengali
regex character class is used by half of them. Code that only matters
to one extractor stays in that extractor's file.
"""

import re

# Bengali numerals -> ASCII. Same table used in date extraction,
# benefit amounts, age, everywhere. Translate once, let the regex
# engine deal with one digit format.
BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

# One Bengali word = unbroken run of chars in the Bengali block.
# Used in patterns that need to match named entities (ministries,
# districts) without pulling in whitespace or punctuation.
BN_WORD = r"[\u0980-\u09FF]+"

# Bengali digit character class, used in patterns that must stay in
# Bengali numerals (e.g. deadline patterns matching dates as written
# in a circular, before any normalization).
BN_DIGIT = r"[০-৯]"


def to_ascii_digits(text: str) -> str:
    """Convert any Bengali numerals in a string to ASCII digits.
    English text, Bengali letters, and punctuation pass through
    unchanged. Returns input unchanged if empty/None."""
    if not text:
        return text
    return text.translate(BN_DIGITS)


def collapse_whitespace(text: str) -> str:
    """Normalize all whitespace runs to a single space, strip edges.
    Used to clean regex matches before deduplication - "সমাজকল্যাণ
    মন্ত্রণালয়" with a stray newline is the same office as one
    without, and should dedupe to the same entry."""
    return re.sub(r"\s+", " ", text).strip()