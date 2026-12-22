"""rc<T> (#99, std.rc, rcs.py): counted owners, what Perceus removes said, rc_ops_per_iter."""

from __future__ import annotations

import shutil

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level, Program
from cpu_lang.parser import ParseError
from cpu_lang.sim.analysis import analyze_loop
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GOLDEN_COVE, NEOVERSE_N2

from .conftest import EXAMPLES

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
TARGETS = [pytest.param("x86_64", marks=needs_cc), pytest.param("aarch64", marks=needs_qemu)]

EXAMPLE = EXAMPLES / "rc.cl"
HEAD = "import std.rc\n\nstruct P {\n    x: u64\n}\n\n"


def _program(source: str, target: str = "x86_64") -> Program:
    program, diags = sema.analyze(
        parser.parse(source, base=EXAMPLES), target=AARCH64 if target == "aarch64" else X86_64
    )
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program


def _sites(source: str) -> dict[str, list[str]]:
    return {f.name: [w for _, _, w in f.sites] for f in parser.parse(source, base=EXAMPLES).functions if f.sites}


def _rc_ops(program: Program, name: str, target: str = "x86_64") -> float:
    f = program.function(name)
    assert f is not None
    report = analyze_loop(f, f.loops()[0], NEOVERSE_N2 if target == "aarch64" else GOLDEN_COVE)
    [got] = [e for e in report.expects if e.expect.metric == "rc_ops_per_iter"]
    assert got.ok, got
    return got.actual


@pytest.mark.parametrize("target", TARGETS)
def test_the_example_counts_right(target: str) -> None:
    """Two owners then one; four threads take and give back 10 000 times: the count is 1 again."""
    outcomes, diags, _ = testing.run(EXAMPLE, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True, True], outcomes


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_a_loop_that_only_reads_counts_nothing(target: str) -> None:
    """The acceptance: @expect(rc_ops_per_iter == 0) holds on the reading loop (the borrowed
    parameter), 2 where the callee keeps what it is given."""
    program = _program(EXAMPLE.read_text(), target)
    assert _rc_ops(program, "reads", target) == 0
    assert _rc_ops(program, "reads_kept", target) == 2


def test_what_perceus_removes_is_said() -> None:
    sites = _sites(EXAMPLE.read_text())
    assert sites["norm1"] == ["m emprunté : lu seulement, son rc_drop (ligne 30) retiré"]
    assert sites["reads"] == [
        "m emprunté : lu seulement, son rc_drop (ligne 47) retiré",
        "norm1 emprunte m : rc_clone(m) et le rc_drop de norm1 retirés",
    ]
    assert "keep" not in sites  # it returns its parameter: an owner


def test_a_clone_dropped_in_the_same_block_is_fused() -> None:
    source = HEAD + (
        "fn alias(a: rc<P>) -> u64 {\n"
        "    var b: rc<P> = rc_clone(a)\n"
        "    var x: u64 = b[0].x\n"
        "    rc_drop(b)\n"
        "    var y: u64 = a[0].x\n"
        "    rc_drop(a)\n"
        "    return x + y\n"
        "}\n\n"
        "fn give(p: rc<P>) -> rc<P> {\n"
        "    return p\n"
        "}\n\n"
        "fn moved(h: ptr<Heap>) -> rc<P> {\n"
        "    var a: rc<P> = rc_new(P, h)\n"
        "    var b: rc<P> = give(rc_clone(a))\n"
        "    rc_drop(a)\n"
        "    return b\n"
        "}\n"
    )
    sites = _sites(source)
    assert "b emprunte a (rc_drop(b) ligne 10 retiré) : rien n'est compté" in sites["alias"], sites
    assert sites["moved"] == ["rc_clone(a) et rc_drop(a) ligne 23 retirés : a déplacé, rien n'est compté"], sites
    x86 = codegen.generate(_program(source), "t.cl")
    moved = x86.split("\nmoved:\n", 1)[1].split(".size moved", 1)[0]
    assert "add qword ptr [" not in moved and "sub" not in moved.replace("sub rsp", ""), moved


def test_plain_and_shared_counters() -> None:
    """rc<T>: add (ldr + add + str); rc<T, shared>: lock add (ldadd), lock xadd (ldaddl)."""
    source = HEAD + (
        "fn keep(p: rc<P>) -> rc<P> {\n    return p\n}\n\n"
        "fn keep_s(p: rc<P, shared>) -> rc<P, shared> {\n    return p\n}\n\n"
        "fn plain(a: rc<P>) -> rc<P> {\n    var b: rc<P> = keep(rc_clone(a))\n    rc_drop(b)\n    return a\n}\n\n"
        "fn atomic(a: rc<P, shared>) -> rc<P, shared> {\n"
        "    var b: rc<P, shared> = keep_s(rc_clone(a))\n    rc_drop(b)\n    return a\n}\n"
    )
    x86 = codegen.generate(_program(source), "t.cl")
    plain = x86.split("\nplain:\n", 1)[1].split(".size plain", 1)[0]
    atomic = x86.split("\natomic:\n", 1)[1].split(".size atomic", 1)[0]
    assert "add qword ptr [" in plain and "lock" not in plain, plain
    assert "lock add qword ptr [" in atomic and "lock xadd" in atomic, atomic
    a64 = codegen.generate(_program(source, "aarch64"), "t.cl")
    atomic64 = a64.split("\natomic:\n", 1)[1].split(".size atomic", 1)[0]
    assert "ldadd " in atomic64 and "ldaddl " in atomic64, atomic64


def test_an_rc_given_to_a_thread_must_be_shared() -> None:
    source = HEAD + (
        "import std.thread\n\n"
        "fn work(p: rc<P>) {\n    rc_drop(p)\n}\n\n"
        "fn f(a: rc<P>) {\n    scope {\n        spawn(stack = 16384) work(a)\n    }\n}\n"
    )
    with pytest.raises(ParseError, match=r"deux threads compteraient en même temps ; rc<P, shared>"):
        parser.parse(source, base=EXAMPLES)


def test_plain_and_shared_do_not_mix() -> None:
    source = HEAD + ("fn take(p: rc<P, shared>) {\n    rc_drop(p)\n}\n\nfn f(a: rc<P>) {\n    take(a)\n}\n")
    with pytest.raises(ParseError, match="a est rc<P>, attendu rc<P, shared>"):
        parser.parse(source, base=EXAMPLES)


def test_an_rc_is_consumed_once() -> None:
    """The rules of own<T> (owns.py): a leak, a use after the last drop."""
    leak = HEAD + "fn f(a: rc<P>) -> u64 {\n    var b: rc<P> = rc_clone(a)\n    rc_drop(a)\n    return b[0].x\n}\n"
    with pytest.raises(ParseError, match="fuite"):
        parser.parse(leak, base=EXAMPLES)
    after = HEAD + "fn f(a: rc<P>) -> u64 {\n    rc_drop(a)\n    return a[0].x\n}\n"
    with pytest.raises(ParseError, match="après avoir été consommé"):
        parser.parse(after, base=EXAMPLES)


@pytest.mark.parametrize(
    ("kind", "error"), [("rc<P, local>", "rc<T> ou rc<T, shared>"), ("rc<P, u64, shared>", "rc<T> ou rc<T, shared>")]
)
def test_the_kind_is_rc_or_rc_shared(kind: str, error: str) -> None:
    with pytest.raises(ParseError, match=error):
        parser.parse(HEAD + f"fn f(a: {kind}) {{\n    rc_drop(a)\n}}\n", base=EXAMPLES)


def test_rc_dec_needs_a_result() -> None:
    with pytest.raises(ParseError, match="seul sur sa ligne"):
        parser.parse("fn f(c: ptr<u64>) {\n    rc_dec(c[0])\n}\n")
