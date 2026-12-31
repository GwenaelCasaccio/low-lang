"""The lexer of cpu-lang written in cpu-lang (bootstrap/lex.cl, #247): the stream of lexemes.py, byte
for byte, over the corpus; and lexemes.py against lark's tokens."""

from __future__ import annotations

import shutil
import subprocess
from importlib.resources import files
from pathlib import Path

import pytest
from lark import Lark
from typer.testing import CliRunner

from cpu_lang import lexemes, parser
from cpu_lang.cli import app
from cpu_lang.target import AARCH64, X86_64

ROOT = Path(__file__).parent.parent
CORPUS = sorted([*ROOT.glob("examples/*.cl"), *ROOT.glob("src/cpu_lang/lib/std/*.cl"), *ROOT.glob("bootstrap/*.cl")])
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)


def _kinds(source: str) -> list[tuple[str, str]]:
    return [(x.kind, x.text) for x in lexemes.lexemes(source)]


def test_the_lexemes_are_atomic() -> None:
    """`>` alone (ptr<ptr<u8>> closes two types), a FLOAT without its sign, `@cold` two lexemes, an
    NL for a run of line ends with their comments."""
    assert _kinds("a >> 2 >>= x") == [
        ("NAME", "a"), ("OP", ">"), ("OP", ">"), ("INT", "2"), ("OP", ">"), ("OP", ">="), ("NAME", "x"),
    ]  # fmt: skip
    assert _kinds("-1.5e-3 0x1F 'a' '\\n' 2e10") == [
        ("OP", "-"), ("FLOAT", "1.5e-3"), ("INT", "0x1F"), ("INT", "'a'"), ("INT", "'\\n'"), ("FLOAT", "2e10"),
    ]  # fmt: skip
    assert _kinds('@cold f("é\\"") // c\n\n  // d\n  x') == [
        ("OP", "@"), ("NAME", "cold"), ("NAME", "f"), ("OP", "("), ("STRING", '"é\\""'), ("OP", ")"),
        ("NL", " // c\n\n  // d\n  "[1:]), ("NAME", "x"),
    ]  # fmt: skip


def test_a_column_counts_characters() -> None:
    """Like Python's strings: `é` is one column, though two bytes."""
    assert [str(x) for x in lexemes.lexemes('"é" x')] == ['1:1 STRING "é"', "1:5 NAME x"]


def test_an_unknown_character_is_refused() -> None:
    with pytest.raises(lexemes.LexError, match="1:3"):
        lexemes.lexemes("a `b")


def test_cpu_lang_lex_prints_one_lexeme_a_line() -> None:
    res = CliRunner().invoke(app, ["lex", str(ROOT / "examples" / "cat.cl")])
    assert res.exit_code == 0, res.output
    assert res.output.splitlines()[1:3] == ["11:1 NAME import", "11:8 NAME std"]


@pytest.mark.parametrize("path", [p for p in CORPUS if p.parent.name != "bootstrap"], ids=lambda p: p.name)
def test_each_token_of_lark_is_a_run_of_lexemes(path: Path) -> None:
    """lexemes.py cuts the text where lark's parser does (its contextual lexer, what the parser gets):
    each token is exactly a run of lexemes, and each lexeme is in one."""
    grammar = files("cpu_lang").joinpath("grammar.lark").read_text()
    source = parser._unsafe_lines(path.read_text())[0] + "\n"  # what lark reads
    interactive = _lark(grammar).parse_interactive(source)
    tokens = [t for t in interactive.iter_parse() if t.type != "COMMENT"]
    found = lexemes.lexemes(source)
    starts, ends = {x.start for x in found}, {x.end for x in found}
    inside: set[int] = set()
    for t in tokens:
        assert t.start_pos in starts and t.end_pos in ends, f"{path.name}:{t.line}:{t.column} {t.type} {t!r}"
        inside |= {x.start for x in found if t.start_pos <= x.start < t.end_pos}
    assert [str(x) for x in found if x.start not in inside] == []


_LARK: dict[str, Lark] = {}


def _lark(grammar: str) -> Lark:
    if grammar not in _LARK:
        _LARK[grammar] = Lark(grammar, parser="lalr")
    return _LARK[grammar]


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_the_lexer_in_cpu_lang_gives_the_same_stream(tmp_path: Path, target: str) -> None:
    """bootstrap/lex.cl, built without the libc, on every file of the corpus (itself included)."""
    exe = tmp_path / "lex"
    res = CliRunner().invoke(app, ["build", str(ROOT / "bootstrap" / "lex.cl"), "-o", str(exe), "--target", target])
    assert res.exit_code == 0, res.output
    runner = [*(AARCH64 if target == "aarch64" else X86_64).runner, str(exe)]
    for path in CORPUS:
        want = "".join(f"{x}\n" for x in lexemes.lexemes(path.read_text()))
        got = subprocess.run([*runner, str(path)], capture_output=True, check=False, timeout=60)
        assert got.returncode == 0, (path.name, got.stderr)
        assert got.stdout.decode() == want, path.name


@needs_cc
def test_the_lexer_in_cpu_lang_refuses_what_lexemes_refuses(tmp_path: Path) -> None:
    exe, bad = tmp_path / "lex", tmp_path / "bad.cl"
    bad.write_text('fn f() {\n    var s = "pas fermée\n}\n')
    res = CliRunner().invoke(app, ["build", str(ROOT / "bootstrap" / "lex.cl"), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    with pytest.raises(lexemes.LexError):
        lexemes.lexemes(bad.read_text())
    got = subprocess.run([str(exe), str(bad)], capture_output=True, check=False, timeout=60)
    assert got.returncode == 1 and b"invalide" in got.stderr
    if Path("/dev/full").exists():  # a full disk: code 4 and stderr, not a truncated output (#893)
        with Path("/dev/full").open("wb") as full:
            got = subprocess.run([str(exe), str(bad)], stdout=full, stderr=subprocess.PIPE, check=False)
        assert got.returncode == 4 and b"criture impossible" in got.stderr
