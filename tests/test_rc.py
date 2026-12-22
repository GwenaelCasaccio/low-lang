"""rc<T> (#99, std.rc, rcs.py): counted owners, what Perceus removes said, rc_ops_per_iter."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing, variants
from cpu_lang import explore as ex
from cpu_lang.ir import Level, Program
from cpu_lang.parser import ParseError
from cpu_lang.sim.analysis import analyze_loop
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT, NEOVERSE_N2
from cpu_lang.uarch.model import Uarch

from .conftest import EXAMPLES

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
TARGETS = [pytest.param("x86_64", marks=needs_cc), pytest.param("aarch64", marks=needs_qemu)]

EXAMPLE = EXAMPLES / "rc.cl"
BIASED = EXAMPLES / "rc_biased.cl"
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
    assert [o.ok for o in outcomes] == [True] * 5, outcomes


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_a_loop_that_only_reads_counts_nothing(target: str) -> None:
    """The acceptance: @expect(rc_ops_per_iter == 0) holds on the reading loop (the borrowed
    parameter), 2 where the callee keeps what it is given."""
    program = _program(EXAMPLE.read_text(), target)
    assert _rc_ops(program, "reads", target) == 0
    assert _rc_ops(program, "reads_kept", target) == 2
    assert _rc_ops(program, "replace", target) == 0  # the block reused, alone through the loop


def test_what_perceus_removes_is_said() -> None:
    sites = _sites(EXAMPLE.read_text())
    assert sites["norm1"] == ["m emprunté : lu seulement, son rc_drop (ligne 39) retiré"]
    assert sites["reads"] == [
        "m emprunté : lu seulement, son rc_drop (ligne 56) retiré",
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
    ("kind", "error"),
    [
        ("rc<P, local>", "rc<T>, rc<T, shared>, rc<T, biased> ou rc<T, frozen>"),
        ("rc<P, u64, shared>", "rc<T>, rc<T, shared>, rc<T, biased> ou"),
    ],
)
def test_the_kind_is_rc_or_rc_shared(kind: str, error: str) -> None:
    with pytest.raises(ParseError, match=error):
        parser.parse(HEAD + f"fn f(a: {kind}) {{\n    rc_drop(a)\n}}\n", base=EXAMPLES)


def test_rc_dec_needs_a_result() -> None:
    with pytest.raises(ParseError, match="seul sur sa ligne"):
        parser.parse("fn f(c: ptr<u64>) {\n    rc_dec(c[0])\n}\n")


# --- step 2: alone, reused, copied on write, immortal, inner rc fields ----------------------------


def test_alone_no_test_no_copy_no_rc_dec() -> None:
    """rc_make_mut just after rc_new: the variable is alone, neither tested nor copied, and its
    rc_drop frees without an rc_dec; the reuse in the loop is said too."""
    sites = _sites(EXAMPLE.read_text())
    assert sites["edit"] == ["a seul (ligne 108) : ni test ni copie", "b seul (ligne 111) : rendu sans rc_dec"]
    assert sites["replace"] == [
        "rc_drop(cur) puis rc_new(Mesh) ligne 138 : cur seul (ligne 132), son bloc réutilisé sans test",
        "cur seul (ligne 132) : rendu sans rc_dec",
    ]
    asm = codegen.generate(_program(EXAMPLE.read_text()), "rc.cl")
    edit = asm.split("\nedit:\n", 1)[1].split(".size edit", 1)[0]
    assert "_rc_copied" not in edit and "sub qword" not in edit


def test_shared_it_copies() -> None:
    """A clone taken before: rc_make_mut is left with its test (the copy path), the result is alone."""
    src = HEAD + (
        "fn f(h: ptr<Heap>) -> u64 {\n    var a: rc<P> = rc_new(P, h)\n    var b: rc<P> = rc_clone(a)\n"
        "    var c: rc<P> = rc_make_mut(a)\n    var r: u64 = b[0].x + c[0].x\n    rc_drop(b)\n    rc_drop(c)\n"
        "    return r\n}\n"
    )
    assert _sites(src)["f"] == ["c seul (ligne 10) : rendu sans rc_dec"]


@pytest.mark.parametrize(
    "loop",
    [
        "        rc_drop(keep)\n        keep = rc_clone(cur)\n",
        "        rc_drop(keep)\n        keep = rc_clone(cur)\n        if (i == 3) {\n            continue\n        }\n",
    ],
    ids=["un clone dans la boucle", "un continue"],
)
def test_a_loop_that_shares_it_keeps_the_test(loop: str) -> None:
    src = HEAD + (
        "fn f(h: ptr<Heap>, n: u64) -> u64 {\n    var cur: rc<P> = rc_new(P, h)\n    var keep: rc<P> = rc_new(P, h)\n"
        f"    for (var i: u64 = 0; i < n; i += 1) {{\n{loop}    }}\n    var m: rc<P> = rc_make_mut(cur)\n"
        "    rc_drop(keep)\n    rc_drop(m)\n    return 0\n}\n"
    )
    assert not any("ni test ni copie" in w for w in _sites(src).get("f", []))


@pytest.mark.parametrize("target", TARGETS)
def test_reuse_when_not_alone_takes_a_new_block(tmp_path: Path, target: str) -> None:
    """rc_drop(a) then rc_new: a has another owner, so the reuse gives back one count and a new
    block; the other owner keeps the old value."""
    path = tmp_path / "reuse.cl"
    path.write_text(
        HEAD + "fn swap(a: rc<P>, h: ptr<Heap>) -> rc<P> {\n    rc_drop(a)\n    var b: rc<P> = rc_new(P, h)\n"
        "    b[0].x = 2\n    return b\n}\n\n"
        'test "deux propriétaires" {\n    var h: Heap\n    assert(heap_init(&h, 1 << 20))\n'
        "    var a: rc<P> = rc_new(P, &h)\n    a[0].x = 1\n    var keep: rc<P> = rc_clone(a)\n"
        "    var b: rc<P> = swap(a, &h)\n    assert(keep[0].x == 1)\n    assert(b[0].x == 2)\n"
        "    assert(rc_count(keep) == 1)\n    rc_drop(keep)\n    rc_drop(b)\n}\n"
    )
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes
    sites = _sites(path.read_text())
    assert sites["swap"] == [
        "rc_drop(a) puis rc_new(P) ligne 9 : le bloc de a réutilisé s'il est seul (compte 1), sinon rc_dec et un bloc "
        "neuf"
    ]


def test_an_immortal_counts_nothing() -> None:
    """rc_clone and rc_drop of an rc<T, frozen> are gone: the loop of scale_part has no rc op."""
    program = _program(EXAMPLE.read_text())
    f = program.function("scale_part")
    assert f is not None
    assert not [i for loop in f.loops() for i in loop.instrs() if getattr(i, "rc", False)]


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ("fn f(p: rc<P, frozen>) {\n    p[0].x = 1\n}\n", "en lecture seule : écrit par p\\[0\\].x"),
        (
            "fn g(p: ptr<P>) -> u64 {\n    return p[0].x\n}\n\nfn f(p: rc<P, frozen>) -> u64 {\n    return g(p)\n}\n",
            "donné à g \\(ptr<P>\\), qui pourrait écrire",
        ),
        ("fn f(p: rc<P, frozen>) -> u64 {\n    var q: ptr<P> = p\n    return q[0].x\n}\n", "copié dans q"),
        ("fn f(p: rc<P, frozen>) -> u64 {\n    return rc_count(p)\n}\n", "il n'a plus de compte"),
        (
            "fn g(p: rc<P, frozen>) -> u64 {\n    return p[0].x\n}\n\n"
            "fn f(p: rc<P>) -> u64 {\n    var n: u64 = g(p)\n    rc_drop(p)\n    return n\n}\n",
            "un immortel ne redevient pas compté",
        ),
    ],
    ids=["écrit", "donné", "copié", "compté", "mélangé"],
)
def test_an_immortal_is_read_only(body: str, error: str) -> None:
    with pytest.raises(ParseError, match=error):
        parser.parse(HEAD + body, base=EXAMPLES)


@pytest.mark.parametrize(
    ("structs", "error"),
    [
        ("struct T {\n    a: ?rc<T>\n    b: ?rc<T>\n}\n", "a, b mènent tous à un T"),
        ("struct T {\n    k: u64\n    n: rc<T>\n}\n", "jamais nul : la liste n'aurait pas de fin"),
        (
            "struct T {\n    u: rc<U>\n}\n\nstruct U {\n    t: ?rc<T>\n}\n",
            "les types se tiennent en cycle \\(T -> U -> T\\)",
        ),
    ],
    ids=["arbre", "liste sans fin", "cycle"],
)
def test_a_release_that_cannot_end_is_refused(structs: str, error: str) -> None:
    src = HEAD + structs + "\nfn f(a: rc<T>) {\n    rc_drop(a)\n}\n"
    with pytest.raises(ParseError, match=error):
        parser.parse(src, base=EXAMPLES)
    parser.parse(HEAD + structs, base=EXAMPLES)  # never dropped: nothing to refuse


def test_copy_on_write_of_what_holds_owners_is_refused() -> None:
    src = HEAD + "struct T {\n    p: rc<P>\n}\n\nfn f(a: rc<T>) -> rc<T> {\n    return rc_make_mut(a)\n}\n"
    with pytest.raises(ParseError, match="la copie tiendrait le champ p"):
        parser.parse(src, base=EXAMPLES)


def test_the_list_is_released_by_a_loop() -> None:
    """_rc_drop__Link follows next by a loop (no call to itself) and drops each leaf."""
    module = parser.parse(EXAMPLE.read_text(), base=EXAMPLES)
    [release] = [f for f in module.functions if f.name == "_rc_drop__Link"]
    text = "\n".join(map(str, release.body))
    assert "Loop(" in text, text
    assert "_rc_drop__Link" not in text, text  # no call per node
    assert "_rc_drop__Mesh" in text, text  # each leaf dropped


def test_aarch64_minus_one_is_one_movn() -> None:
    """rc_dec(c, shared) adds -1: one movn, not movz and three movk."""
    asm = codegen.generate(_program(EXAMPLE.read_text(), "aarch64"), "rc.cl")
    lines = asm.splitlines()
    at = next(k for k, line in enumerate(lines) if "ldaddl" in line)
    assert "movn" in lines[at - 1], lines[at - 3 : at + 1]


# --- rc<T, biased> (#100) ------------------------------------------------------------------


@pytest.mark.parametrize("target", TARGETS)
def test_biased_counts_right_with_threads(target: str) -> None:
    """The owner and three others take and give back the table: its count is 1 again; given to
    a thread, the block is given back there."""
    outcomes, diags, _ = testing.run(BIASED, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True, True], outcomes


def test_biased_given_to_a_thread_is_said() -> None:
    sites = _sites(BIASED.read_text())
    assert sites["contended"].count("donné à reader dans un thread : au compte partagé (atomique)") == 3
    assert "t part dans un thread : du compte biaisé au partagé" in sites["handoff"]


def test_the_owner_counts_without_atomics() -> None:
    """The owner's loop: plain add and sub when it is the owner; the atomic is on the other path."""
    asm = codegen.generate(_program(BIASED.read_text()), "t.cl")
    body = asm.split("\nowner:\n", 1)[1].split("\n\n", 1)[0]
    assert "add qword ptr [rcx + 8], 1" in body and "fs:[0]" in body


@pytest.mark.parametrize(
    ("source", "error"),
    [
        ("struct H {\n    p: rc<P, biased>\n}\n", "biased"),
        (
            "fn f(t: rc<P, biased>, q: ptr<rc<P, biased>>) {\n    q[0] = t\n}\n",
            "un autre thread pourrait le lâcher",
        ),
    ],
)
def test_biased_is_not_stored_in_memory(source: str, error: str) -> None:
    with pytest.raises(ParseError, match=error):
        parser.parse(HEAD + source, base=EXAMPLES)


def _explored(ua: Uarch) -> dict[str, float]:
    module = parser.parse(BIASED.read_text(), expand=False, base=EXAMPLES)
    module, _ = parser.select_variants(module, variants.Machine(ua.isa, ua.key))
    points = ex.explore(module, "owner_loop", {"rc.Cell": ["local", "shared", "biased"]}, ua)
    assert all(p.report is not None for p in points), [p.error for p in points]
    return {str(p.values["rc.Cell"]): p.report.cycles_per_iter for p in points if p.report is not None}


@pytest.mark.parametrize("ua", [GOLDEN_COVE, GRACEMONT, NEOVERSE_N2], ids=lambda u: u.key)
def test_explore_compares_the_counts(ua: Uarch) -> None:
    """The owner's loop: biased costs what a plain rc<T> costs, shared its atomics (aarch64
    compiled for N2, an import of std.alloc settled, the tail call of alloc followed)."""
    cycles = _explored(ua)
    assert cycles["biased"] <= cycles["local"] + 1
    assert cycles["shared"] >= 2 * cycles["biased"]


def test_explore_rewrites_the_types() -> None:
    text = "fn f(a: rc<Cell, shared>, b: rc<Cellar>, c: rc<Cell, frozen>) -> rc<Cell> {\n"
    assert ex.rc_rewrite(text, {"Cell": "biased"}) == (
        "fn f(a: rc<Cell, biased>, b: rc<Cellar>, c: rc<Cell, frozen>) -> rc<Cell, biased> {\n"
    )
    assert ex.rc_rewrite(text, {"Cell": "local"}).startswith("fn f(a: rc<Cell>, b")
    module = parser.parse(BIASED.read_text(), expand=False, base=EXAMPLES)
    with pytest.raises(ex.ExploreError, match="n'est pas un comptage"):
        ex.explore(module, "owner_loop", {"rc.Cell": ["atomic"]}, GOLDEN_COVE)
    with pytest.raises(ex.ExploreError, match="n'est pas une struct"):
        ex.explore(module, "owner_loop", {"rc.Nope": ["shared"]}, GOLDEN_COVE)
