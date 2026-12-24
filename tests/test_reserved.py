"""A syntax error on a reserved word says so; the size of a memory access (`word`) is a keyword
only before `ptr` or `[` (#722)."""

from __future__ import annotations

import pytest

from cpu_lang import parser
from cpu_lang import syntax as s


def test_a_reserved_word_is_named() -> None:
    with pytest.raises(parser.ParseError, match="'var' est un mot réservé, choisis un autre nom"):
        parser.parse("var calls: u64 = 0\n")  # a global is `global calls: u64 = 0`


@pytest.mark.parametrize(
    "src",
    [
        "fn f(word: u64) -> u64 {\n    return word\n}\n",
        "fn f(word: slice<u8>) -> u8 {\n    return word[0]\n}\n",  # a size is `word [rsp]`, with a space
        "fn f(a: u64) -> u64 {\n    var byte: u64 = a + 1\n    return byte\n}\n",
        "fn opt(a: u64) -> u64 {\n    return a\n}\nfn g(a: u64) -> u64 {\n    opt(a)\n    return opt(a)\n}\n",
    ],
    ids=["word", "word[0]", "byte", "opt"],
)
def test_word_byte_and_opt_are_names(src: str) -> None:
    parser.parse(src, expand=False)


def test_a_size_before_a_memory_access_stays_one() -> None:
    f = parser.parse("fn f() {\n    mov rax, qword ptr [rsp + 8]\n    mov eax, dword [rsp]\n}\n").functions[0]
    sizes = [op.size for st in f.body if isinstance(st, s.Instr) for op in st.operands if isinstance(op, s.Mem)]
    assert sizes == ["qword", "dword"]


def test_an_ordinary_error_has_no_hint() -> None:
    with pytest.raises(parser.ParseError) as info:
        parser.parse("fn f(a: u64) -> u64 {\n    return a +\n}\n")
    assert "mot réservé" not in str(info.value)


def test_the_list_comes_from_the_grammar() -> None:
    words = parser.reserved_words()
    assert {"var", "return", "while"} <= words
    assert "word" not in words and "salut" not in words  # salut: a word in a comment of the grammar
