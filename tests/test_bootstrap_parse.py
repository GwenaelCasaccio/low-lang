"""The parser of cpu-lang written in cpu-lang 0 (bootstrap/parse.cl, #250): the tree of
`cpu-lang ast`, byte for byte, on the files of the subset."""

from __future__ import annotations

import random
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import astdump, lexemes, parser, subset
from cpu_lang.cli import app
from cpu_lang.target import AARCH64, X86_64

ROOT = Path(__file__).parent.parent
# the files in cpu-lang 0: the compiler's sources, two examples, and the edge cases
FILES = sorted([
    *ROOT.glob("bootstrap/*.cl"), ROOT / "examples" / "cat.cl", ROOT / "examples" / "alloc_vs_malloc.cl",
    ROOT / "tests" / "data" / "bootstrap" / "edges.cl", ROOT / "tests" / "data" / "bootstrap" / "constructs.cl",
    ROOT / "src" / "cpu_lang" / "lib" / "std" / "file.cl",
])  # fmt: skip
# beyond cpu-lang 0: the rest of the grammar, as parse.cl learns it
BEYOND = [
    ROOT / "tests" / "data" / "bootstrap" / name
    for name in (
        "attributes.cl",
        "expects.cl",
        "threads.cl",
        "decls.cl",
        "consts.cl",
        "locks.cl",
        "reductions.cl",
        "asm.cl",
        "flow.cl",
        "rest.cl",
        "last.cl",
        "more.cl",
        "end.cl",
        "forms.cl",
    )
]
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)


def _build(tmp_path: Path, target: str) -> list[str]:
    exe = tmp_path / "parse"
    res = CliRunner().invoke(app, ["build", str(ROOT / "bootstrap" / "parse.cl"), "-o", str(exe), "--target", target])
    assert res.exit_code == 0, res.output
    return [*(AARCH64 if target == "aarch64" else X86_64).runner, str(exe)]


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_the_files_are_in_the_subset(path: Path) -> None:
    assert [str(o) for o in subset.outside(path.read_text())] == []


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_the_parser_in_cpu_lang_gives_the_same_tree(tmp_path: Path, target: str) -> None:
    """Itself included; constructs.cl: for x in s, for &y, for (i, x) in enumerate(s), for i in 0..t,
    do-while, defer f(x) (f(x)?, m.h(x), inline f(x)), inline f(x) and noinline f(x) alone or in an
    expression, defer { }, unsafe { } (its lines), match on an enum
    and on integers, enum (u8 too),
    union (a variant without type), test and assert; attributes.cl: target, uarch, @data, @inline, @hot,
    @align_loops, @overflow, @bounds, @unsafe, @trusted, @same_as, @comptime, @entry; expects.cl: @expect
    before a function and before while, for, do (a value written as Python's repr of a float), @carries;
    threads.cl: scope (its end: the line after its line end), spawn, parallel, atomics (an order last; alone
    on its line: Assign((), op); var x = op: declared, then received), hsum, splat, mulhi;
    decls.cl: generic structs and unions (comptime T: type), generic params, extern fn (... variadic),
    tls, align, shared globals, variants (fn f() for x86_64), @branch and @cold (their contracts on the loop too);
    consts.cl: global init lists and strings, constant values folded at the end of the file (64-bit wrap,
    a small negative value kept), comptime N = v, comptime if, floats, fn(T) -> T kinds, mut params,
    interface, impl, T.drop(x);
    locks.cl: lock(m[i]) and its kinds (@ticket, @mcs, @spin, @seq, @read, @write), unfolded as parser.py does;
    reductions.cl: s = sum(i in lo..hi, opts) e, over zip, overflow(wrap) { }, bounds(check) { }, comptime for
    (acc#r names), select(c, x, y);
    asm.cl: instructions (a name, then operands or the line end: the mnemonic in lower case; inline call f,
    noinline CALL f), labels,
    memory operands [a + i*8 - 16] with a size, read and written;
    flow.cl: closures |x, y| [k] e, refined params a: ptr<T> { a.len >= n }, @expect before a reduction,
    async fn and await, @vectorize, on stack arrays, comptime assert, labels and goto, gen fn, yield,
    for (x in g());
    rest.cl: comptime N: u64 struct params (numbers), Chan<u64, 1024, 1>, schedule, noalias, i: { i < n }
    (a u64), return tail f(x), for (&o, x, y) in zip;
    last.cl: float globals, @copy, for i in 0..n, unroll = 4, stack { }, -746.0, barrier(..) @tree(k, id),
    slice<u64, n> (length), -> r: { r < n }, while (var x = f()), if (var x = f()), var k: { k <= n },
    barrier(b[i], n), @vectorize then @expect, a unsafe { e } read twice (noted once);
    more.cl: @opt(flatten(it)), for &o in c if o < 0, comptime for f in fields(T), size_of(Slot<K, V>),
    sstack { }, @threaded then @expect, @expect before for x in, masked(a[i], on), fma(x, y, z);
    end.cl: = |i| f(i) tables (the @comptime functions run on the tree), chunks<8>(a), ptr<T in sstack>,
    f(x)? and check(x)?, field(p, f) = x, type_of(f) == Option<u64>, comptime if arms (no block), in as a name,
    return n != 0 written (an if, then return 0) against return n;
    forms.cl (#971): type X = distinct T, @expect before a struct, align N, in r (a param, a var), copy,
    match assume;
    std/file.cl: @safety(ptr), ?ptr<u8>, unsafe { s } on
    one line (read before the grammar: first in unsafe_blocks). edges.cl: (x + 1) < y, else if,
    x >> 3 << 1, >>=, signed, q[1].b[2], s[x..],
    ptr<ptr<u8>>(p), var (a, b) = f(), e, g = f(), return !(c), two blocks declaring v, two for."""
    runner = _build(tmp_path, target)
    for path in FILES + BEYOND:
        want = astdump.dump(parser.parse(path.read_text(), expand=False, imports=False))
        got = subprocess.run([*runner, str(path)], capture_output=True, check=False, timeout=60)
        assert got.returncode == 0, (path.name, got.stderr)
        assert got.stdout.decode() == want, path.name


# the whole corpus (#250's criterion): every example, std module and bench program, and the
# bootstrap's own test files (iterator_fors.cl: an @expect before a for over zip, #899)
CORPUS = sorted([
    *ROOT.glob("examples/*.cl"), *ROOT.glob("src/cpu_lang/lib/std/*.cl"), *ROOT.glob("bench/**/*.cl"),
    *ROOT.glob("tests/data/bootstrap/ir/*.cl"),
])  # fmt: skip


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_the_whole_corpus_gives_the_same_tree(tmp_path: Path, target: str) -> None:
    """Examples, std, bench and the bootstrap's test files: the tree of `cpu-lang ast`, byte for byte
    (the @comptime tables filled)."""
    runner = _build(tmp_path, target)
    assert len(CORPUS) > 100
    for path in CORPUS:
        want = astdump.dump(parser.parse(path.read_text(), expand=False, imports=False))
        got = subprocess.run([*runner, str(path)], capture_output=True, check=False, timeout=60)
        assert got.returncode == 0, (path.name, got.stdout[-300:], got.stderr)
        assert got.stdout.decode() == want, path.name


ERRORS = {
    "an expression missing": "fn f(a: u64) -> u64 {\n    return a +\n}\n",
    "a parenthesis open": "fn f(a: u64) -> u64 {\n    var x: u64 = (a + 1\n    return x\n}\n",
    "if without parentheses": "fn f(a: u64) -> u64 {\n    if a < 1 {\n        return 1\n    }\n    return a\n}\n",
    "a parameter list open": "fn f(a: u64 -> u64 {\n    return a\n}\n",
    "the end of the file": "struct S {\n    a: u64\n",
    "a string without its end": 'fn f(a: u64) -> u64 {\n    return "abc\n}\n',
    "a tab before": "fn f(a: u64) -> u64 {\n\tx = = 2\n    return a\n}\n",
    "a reserved word": "var calls: u64 = 0\n",
    "ptr<u8> is one lexeme": "fn f(p: ptr ptr<u8>) {\n}\n",
    "a quote in the context": "fn f(a: u8) -> bool {\n    return a == '\\'' +\n}\n",
    "assert outside a test": "fn f(n: u64) -> u64 {\n    assert(n < 10)\n    return n\n}\n",
    "a conversion of two values": "fn f(a: u64) -> u64 {\n    return u64(a, a)\n}\n",
    "defer of an assignment": "fn f(s: u64) -> u64 {\n    defer s -= 1\n    return s\n}\n",
    "defer of a field": "fn f(s: u64) -> u64 {\n    defer s.x -= 1\n    return s\n}\n",
    "a mode before an instruction": "fn f(s: u64) -> u64 {\n    inline mov rax, 1\n    return s\n}\n",
    "a mode before a conversion": "fn f(s: u64) -> u64 {\n    return inline u64(s)\n}\n",
    "a mode then an assignment": "fn f(s: u64) -> u64 {\n    inline s -= 1\n    return s\n}\n",
    "a mode alone": "fn f(s: u64) -> u64 {\n    s = inline + 1\n    return s\n}\n",
    "defer of a name alone": "fn f(s: u64) -> u64 {\n    defer s\n    return s\n}\n",
    "a long line": "fn f(a: u64) -> u64 {\n    return " + "a + " * 16 + "* a" + " + a" * 7 + "\n}\n",
}


def _python(path: Path, source: str) -> str:
    try:
        return str(astdump.dump(parser.parse(source, expand=False, imports=False)))
    except parser.ParseError as e:
        return f"{path}:{e.line}:{e.column}: erreur: {e.message}\n"


@needs_cc
def test_an_error_as_the_python_parser_writes_it(tmp_path: Path) -> None:
    """FILE:L:C: erreur: syntaxe invalide près de '...' : lark's place and context (get_context, 40
    characters each side, stripped, repr), the hint on a reserved word, a transformer's error."""
    runner = _build(tmp_path, "x86_64")
    for what, source in ERRORS.items():
        path = tmp_path / "bad.cl"
        path.write_text(source)
        want = _python(path, source)
        assert "erreur:" in want, what
        got = subprocess.run([*runner, str(path)], capture_output=True, check=False, timeout=60)
        assert (got.returncode, got.stdout.decode()) == (1, want), what
    if Path("/dev/full").exists():  # a full disk: code 4 and stderr, not a truncated tree (#893)
        with Path("/dev/full").open("wb") as full:
            source = str(ROOT / "bootstrap" / "lex.cl")
            got = subprocess.run([*runner, source], stdout=full, stderr=subprocess.PIPE, check=False, timeout=60)
        assert got.returncode == 4 and b"criture impossible" in got.stderr


@needs_cc
def test_mutations_same_message(tmp_path: Path) -> None:
    """A lexeme of a file deleted, doubled, or one put before it. parser.cl replays lark's tables on a
    syntax error (lalr.cl, #1027): the same message, where lark stops, a syntax error further down
    before a transformer's (lark reads the whole file first). A transformer's error: the same line;
    parser.cl's own error in a file lark accepts, refused (code 3). A program that only leaves
    cpu-lang 0 is the Python parser's alone."""
    runner = _build(tmp_path, "x86_64")
    rng = random.Random(250)
    extra = [
        "(",
        ")",
        "{",
        "}",
        "=",
        "+",
        "<",
        ",",
        ":",
        "[",
        "var",
        "if",
        "return",
        "x",
        "1",
        "&&",
    ]  # no line end: `f` alone is an instruction
    same = 0
    for name in ("bootstrap/lex.cl", "examples/cat.cl", "tests/data/bootstrap/edges.cl"):
        source = (ROOT / name).read_text()
        spots = lexemes.lexemes(source)
        for _ in range(20):
            at = rng.choice(spots)
            mutated = [
                source[: at.start] + source[at.end :],
                source[: at.start] + rng.choice(extra) + " " + source[at.start :],
                source[: at.start] + source[at.start : at.end] + " " + source[at.start :],
            ][rng.randrange(3)]
            path = tmp_path / "m.cl"
            path.write_text(mutated)
            want = _python(path, mutated)
            got = subprocess.run([*runner, str(path)], capture_output=True, check=False, timeout=60)
            out = got.stdout.decode()
            assert got.returncode in (0, 1, 3), (mutated, got.stderr)
            if "syntaxe invalide" in want:  # lark's error, where lark stops
                assert (got.returncode, out) == (1, want), mutated
            elif want.startswith(str(path)):  # a transformer's: the same line, or refused
                assert got.returncode == 3 or out.split(":")[:2] == want.split(":")[:2], (want, out)
            elif got.returncode == 0:
                assert out == want, mutated
            same += out == want
    assert same >= 55  # 60 mutations: beyond cpu-lang 0, the Python parser's alone


def test_the_reserved_words_are_the_grammar_s() -> None:
    text = (ROOT / "bootstrap" / "parser.cl").read_text()
    words = re.search(r'var words: slice<u8> = "([a-z_ ]+)"', text)
    assert words is not None
    assert words.group(1).split() == sorted(parser.reserved_words())
