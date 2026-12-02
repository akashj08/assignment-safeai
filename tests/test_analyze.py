"""Unit tests for the analysis logic, with no HTTP layer involved."""

from __future__ import annotations

import hashlib

import pytest

from app.analyze import analyze


def test_counts_words_chars_and_lines() -> None:
    result = analyze("one two two\nthree three three", top_n=5)

    assert result.chars == len("one two two\nthree three three")
    assert result.words == 6
    assert result.unique_words == 3
    assert result.lines == 2


def test_top_words_are_ranked_by_count_then_alphabetically() -> None:
    # "b" and "a" both appear twice, so the tie must break alphabetically to
    # keep the response stable for identical input.
    result = analyze("b b a a c", top_n=3)

    assert result.top_words == [("a", 2), ("b", 2), ("c", 1)]


def test_top_n_zero_returns_no_words_but_still_counts() -> None:
    result = analyze("alpha beta", top_n=0)

    assert result.top_words == []
    assert result.words == 2


def test_word_matching_is_case_insensitive_and_keeps_internal_punctuation() -> None:
    result = analyze("Don't don't well-known WELL-KNOWN", top_n=2)

    assert result.unique_words == 2
    assert result.top_words == [("don't", 2), ("well-known", 2)]


def test_sha256_matches_hashlib_for_plain_ascii() -> None:
    text = "the quick brown fox"

    assert analyze(text, top_n=1).sha256 == hashlib.sha256(text.encode()).hexdigest()


def test_unicode_is_normalised_so_equivalent_input_hashes_alike() -> None:
    composed = "caf\u00e9"  # é as a single code point
    decomposed = "cafe\u0301"  # e + combining acute accent

    assert analyze(composed, top_n=1).sha256 == analyze(decomposed, top_n=1).sha256


def test_empty_text_is_handled_without_raising() -> None:
    result = analyze("", top_n=5)

    assert (result.chars, result.words, result.lines) == (0, 0, 0)
    assert result.top_words == []


def test_negative_top_n_is_rejected() -> None:
    with pytest.raises(ValueError, match="top_n"):
        analyze("anything", top_n=-1)
