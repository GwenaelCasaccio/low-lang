"""A syntax error on a reserved word says so (`word` is the size of a memory access)."""

from __future__ import annotations

import pytest

from cpu_lang import parser


@pytest.mark.parametrize(
    "src",
    [
        "fn f(word: u64) -> u64 {\n    return word\n}\n",  # read as a size: [rsp] was expected
        "fn f(a: u64) -> u64 {\n    var x: u64 = a + byte\n    return x\n}\n",
    ],
)
def test_a_reserved_word_is_named(src: str) -> None:
    with pytest.raises(parser.ParseError, match="est un mot réservé, choisis un autre nom"):
        parser.parse(src)


def test_an_ordinary_error_has_no_hint() -> None:
    with pytest.raises(parser.ParseError) as info:
        parser.parse("fn f(a: u64) -> u64 {\n    return a +\n}\n")
    assert "mot réservé" not in str(info.value)


def test_the_list_comes_from_the_grammar() -> None:
    words = parser.reserved_words()
    assert {"var", "return", "while", "word", "qword"} <= words
    assert "salut" not in words  # a word in a comment of the grammar
