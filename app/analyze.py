"""Text analysis logic.

Kept free of HTTP concerns so it can be tested directly and reused.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter
from typing import NamedTuple

# A "word" is a run of letters, digits, apostrophes or hyphens. This is a
# deliberate simplification: it is predictable and documented rather than
# clever, which matters more than linguistic accuracy for this service.
_WORD_RE = re.compile(r"[^\W_]+(?:['\-][^\W_]+)*", re.UNICODE)


class WordCount(NamedTuple):
    word: str
    count: int


class Analysis(NamedTuple):
    chars: int
    words: int
    unique_words: int
    lines: int
    sha256: str
    top_words: list[WordCount]


def analyze(text: str, top_n: int) -> Analysis:
    """Summarise ``text``.

    ``top_n`` caps how many of the most frequent words are returned. Ties are
    broken alphabetically so the response is stable for identical input,
    which is what makes the endpoint testable.
    """
    if top_n < 0:
        raise ValueError("top_n must not be negative")

    # Normalise so that visually identical input hashes and counts the same
    # way regardless of how the client encoded its accents.
    normalised = unicodedata.normalize("NFC", text)
    tokens = [match.group(0).casefold() for match in _WORD_RE.finditer(normalised)]
    counts = Counter(tokens)

    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    top_words = [WordCount(word=word, count=count) for word, count in ranked[:top_n]]

    return Analysis(
        chars=len(normalised),
        words=len(tokens),
        unique_words=len(counts),
        lines=len(normalised.splitlines()),
        sha256=hashlib.sha256(normalised.encode("utf-8")).hexdigest(),
        top_words=top_words,
    )
