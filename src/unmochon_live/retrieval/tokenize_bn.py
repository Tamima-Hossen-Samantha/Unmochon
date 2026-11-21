"""Tokenizer for BM25 over mixed Bengali and English policy text.

BM25 needs the text split into terms. Bengali is space separated so
whitespace splitting mostly works, but government documents are full
of danda, memo numbers and bracketed clause markers that need
stripping first or they end up glued to real words.

Bengali digits are normalized to ASCII before splitting so "৬০০" and
"600" tokenize to the same term and match each other in BM25.
"""

import re

from .shared import to_ascii_digits

# Punctuation that appears in Bengali government documents. Danda
# and double danda are sentence enders; the rest are ordinary.
_PUNCT = re.compile(
    r'[।॥,\.\-\(\)\[\]\{\}:;"\'\|/\\!\?\*\u2013\u2014]'
)


def tokenize(text: str) -> list[str]:
    """Split text into lowercase terms for BM25.

    Single characters are dropped - they are almost always list
    markers like (ক) or stray punctuation, and they add noise
    without helping any query.
    """
    if not text:
        return []

    text = to_ascii_digits(text)
    text = _PUNCT.sub(" ", text)
    text = text.lower()

    return [t for t in text.split() if len(t) > 1]