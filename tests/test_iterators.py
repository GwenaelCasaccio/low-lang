"""Iterators over slices (iterators.py): for x in a, zip, zip_shortest, enumerate, unfolded into
index loops before anything else."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, testing
from cpu_lang.ir import IrInstr, Level, MemOp
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which("qemu-aarch64") is None or shutil.which("aarch64-linux-gnu-gcc") is None, reason="qemu absent"
)

SRC = r"""
global A: [f32; 1003]
global B: [f32; 1003]
global C: [f32; 1003]
global U: [u64; 1003]
global V: [u64; 1003]

@data(a.len = 1000, b.len = 1000)
fn dot(a: slice<f32>, b: slice<f32>) -> f32 {
    var s: f32
    @expect(cycles_per_iter <= 4.0)
    s = sum((x, y) in zip(a, b), unroll = 4) x * y
    return s
}

@data(n = 1000)
fn dot_ref(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    var s: f32
    @expect(cycles_per_iter <= 4.0)
    s = sum(i in 0..n, unroll = 4) a[i] * b[i]
    return s
}

fn twice(c: slice<f32>, a: slice<f32>) {
    for (&o, x) in zip(c, a), unroll = 2 {
        o = x * 2.0
    }
}

fn first_big(a: slice<u64>, lim: u64) -> u64 {
    var found: u64 = a.len
    for (i, x) in enumerate(a) {
        if (x > lim) {
            found = i
            break
        }
    }
    return found
}

@bounds(check)
@data(a.len = 1000)
fn total(a: slice<u64>) -> u64 {
    var s: u64 = 0
    @expect(checks_per_iter == 0)
    for x in a {
        s += x
    }
    return s
}

@bounds(check)
fn added(a: slice<u64>, b: slice<u64>) -> u64 {
    var s: u64 = 0
    s = sum((x, y) in zip(a, b)) x + y
    return s
}

fn shortest(a: slice<u64>, b: slice<u64>) -> u64 {
    var s: u64 = 0
    s = sum((x, y) in zip_shortest(a, b)) x + y
    return s
}

fn reference(n: u64) -> f32 {
    var s: f32 = 0
    var i: u64 = 0
    while (i < n) {
        s += A[i] * B[i]
        i += 1
    }
    return s
}

test "itérateurs" {
    var k: u64 = 0
    while (k < 1003) {
        A[k] = f32(k % 7)
        B[k] = f32(k % 5)
        U[k] = k
        V[k] = 2 * k
        k += 1
    }
    var bad: u64 = 0
    var j: u64 = 0
    while (j < 11) {
        var n: u64 = 0
        match (j) {
            0 => { n = 0 }
            1 => { n = 1 }
            2 => { n = 7 }
            3 => { n = 8 }
            4 => { n = 15 }
            5 => { n = 16 }
            6 => { n = 17 }
            7 => { n = 31 }
            8 => { n = 32 }
            9 => { n = 33 }
            else => { n = 1003 }
        }
        if (dot(A[..n], B[..n]) != reference(n)) { bad += 1 }
        twice(C[..n], A[..n])
        if (n > 0 && C[n - 1] != 2.0 * A[n - 1]) { bad += 2 }
        if (total(U[..n]) != n * (n - 1) / 2) { bad += 4 }
        if (added(U[..n], V[..n]) != 3 * (n * (n - 1) / 2)) { bad += 8 }
        j += 1
    }
    assert(bad == 0)
    assert(first_big(U[..], 500) == 501)
    assert(first_big(U[..10], 500) == 10)
    assert(shortest(U[..5], V[..3]) == 9)
    assert(shortest(U[..2], V[..30]) == 3)
}

test "zip : longueurs différentes" {
    assert(added(U[..5], V[..4]) == 0)
}
"""

FUNCS = SRC.split("test ", maxsplit=1)[0]


def _error(src: str) -> str:
    with pytest.raises(parser.ParseError) as e:
        parser.parse(src)
    return str(e.value)


@needs_cc
def test_runs(tmp_path: Path) -> None:
    path = tmp_path / "it.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    by_name = {o.name: o for o in outcomes}
    assert by_name["itérateurs"].ok, by_name["itérateurs"]
    bad = by_name["zip : longueurs différentes"]
    assert not bad.ok and "zip de longueurs différentes (5 et 4)" in bad.detail  # equal lengths, tested
    assert by_name["@data total"].ok


def test_zip_is_the_hand_written_loop() -> None:
    """sum((x, y) in zip(a, b), unroll = 4) x * y: the same main loop as dot_sum, the same cycles."""
    program = compile_ok(FUNCS)
    loops = {}
    for name in ("dot", "dot_ref"):
        f = program.function(name)
        assert f is not None
        loop = f.loops()[0]
        loops[name] = [codegen.instr_text(i).split()[0] for i in loop.instrs()]
        report = analyze_loop(f, loop, GOLDEN_COVE)
        assert report.cycles_per_iter == pytest.approx(4.0, abs=0.05) and not report.failed
    assert loops["dot"] == loops["dot_ref"]


def test_no_check_in_the_loop() -> None:
    program = compile_ok(FUNCS)
    f = program.function("total")
    assert f is not None
    report = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
    assert not report.failed  # checks_per_iter == 0
    sites = [what for _, access, what in f.sites]
    assert sites[0].startswith("for x in a : boucle scalaire for (it"), sites
    assert sites[1].startswith("R1 : itérateur"), sites
    added = program.function("added")
    assert added is not None
    assert "longueurs égales testées avant la boucle" in added.sites[0][2]


def test_the_elementwise_form() -> None:
    f = compile_ok(FUNCS).function("twice")
    assert f is not None
    assert [lp.role for lp in f.loops()] == ["for, principale", "for, reste"]


def test_errors() -> None:
    value = "fn f(a: slice<u64>) {\n    for x in a {\n        x = 1\n    }\n}\n"
    assert "écris &x" in _error(value)
    pointer = "fn f(p: ptr<u64>) -> u64 {\n    var s: u64 = 0\n    s = sum(x in p) x\n    return s\n}\n"
    assert "'p' n'est pas une tranche" in _error(pointer)
    options = (
        "fn f(a: slice<u64>) -> u64 {\n    var s: u64 = 0\n    for x in a, unroll = 2 {\n"
        "        s += x\n    }\n    return s\n}\n"
    )
    assert "les options demandent" in _error(options)
    count = "fn f(a: slice<u64>, b: slice<u64>) {\n    for x in zip(a, b) {\n        x = 1\n    }\n}\n"
    assert "2 nom(s) attendu(s)" in _error(count)
    unknown = "fn f(a: slice<u64>) {\n    for x in each(a) {\n    }\n}\n"
    assert "un itérateur" in _error(unknown)


INTEGERS = r"""global U: [u64; 1003]
global V: [u64; 1003]

fn first_big(a: slice<u64>, lim: u64) -> u64 {
    var found: u64 = a.len
    for (i, x) in enumerate(a) {
        if (x > lim) {
            found = i
            break
        }
    }
    return found
}

@bounds(check)
fn total(a: slice<u64>) -> u64 {
    var s: u64 = 0
    for x in a {
        s += x
    }
    return s
}

@bounds(check)
fn added(a: slice<u64>, b: slice<u64>) -> u64 {
    var s: u64 = 0
    s = sum((x, y) in zip(a, b)) x + y
    return s
}

fn shortest(a: slice<u64>, b: slice<u64>) -> u64 {
    var s: u64 = 0
    s = sum((x, y) in zip_shortest(a, b)) x + y
    return s
}

test "entiers" {
    var k: u64 = 0
    while (k < 1003) {
        U[k] = k
        V[k] = 2 * k
        k += 1
    }
    assert(total(U[..1003]) == 502503)
    assert(total(U[..0]) == 0)
    assert(added(U[..17], V[..17]) == 408)
    assert(first_big(U[..], 500) == 501)
    assert(shortest(U[..5], V[..3]) == 9)
}

test "zip inégal" {
    assert(added(U[..5], V[..4]) == 0)
}
"""


@needs_qemu
def test_integers_on_aarch64(tmp_path: Path) -> None:
    """The f32 forms (vectors of 256 bits) are x86 only, as before; the integer ones run on aarch64."""
    path = tmp_path / "it.cl"
    path.write_text(INTEGERS)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True, False], outcomes
    assert "zip de longueurs différentes (5 et 4)" in outcomes[1].detail


def test_shortest_without_a_branch() -> None:
    """zip_shortest: n = min(a.len, b.len, c.len), cmp + cmova, no jump before the loop."""
    src = (
        "fn f(a: slice<u64>, b: slice<u64>, c: slice<u64>) -> u64 {\n    var s: u64 = 0\n"
        "    s = sum((x, y, z) in zip_shortest(a, b, c)) x + y + z\n    return s\n}\n"
    )
    f = compile_ok(src).function("f")
    assert f is not None
    names = [i.mnemonic for i in f.body if isinstance(i, IrInstr)]
    before = names[: names.index("cmova") + 1]
    assert names.count("cmova") == 2, names
    assert not [m for m in before if m.startswith("j")], names


FILTERS = r"""global A: [f32; 1003]
global B: [f32; 1003]
global C: [f32; 1003]
global U: [u64; 1003]
global I: [i64; 1003]

fn pos(a: slice<f32>) -> f32 {
    var s: f32
    s = sum(x in a if x > 0.0, unroll = 4) x
    return s
}

fn pos_ref(n: u64) -> f32 {
    var s: f32 = 0
    var i: u64 = 0
    while (i < n) {
        if (A[i] > 0.0) { s += A[i] }
        i += 1
    }
    return s
}

fn above(a: slice<u64>, lim: u64) -> u64 {
    var s: u64 = 0
    s = sum(x in a if x > lim, unroll = 2) x
    return s
}

fn negatives(a: slice<i64>) -> i64 {
    var s: i64 = 0
    s = sum(x in a if x < 0) x
    return s
}

fn between(a: slice<f32>) -> u64 {
    var k: u64
    k = count(x in a if x > 0.0) x < 3.0
    return k
}

fn positive(a: slice<f32>) -> u64 {
    var k: u64
    k = count(x in a if x > 0.0, via = popcnt)
    return k
}

fn clip(c: slice<f32>, a: slice<f32>) {
    for (&o, x) in zip(c, a) if x > 2.0 {
        o = 2.0
    }
}

test "filtres" {
    var k: u64 = 0
    while (k < 1003) {
        A[k] = f32(k % 7) - 3.0
        U[k] = k
        I[k] = i64(k % 5) - 2
        C[k] = 9.0
        k += 1
    }
    var bad: u64 = 0
    var j: u64 = 0
    while (j < 11) {
        var n: u64 = 0
        match (j) {
            0 => { n = 0 }
            1 => { n = 1 }
            2 => { n = 7 }
            3 => { n = 8 }
            4 => { n = 15 }
            5 => { n = 16 }
            6 => { n = 17 }
            7 => { n = 31 }
            8 => { n = 32 }
            9 => { n = 33 }
            else => { n = 1003 }
        }
        if (pos(A[..n]) != pos_ref(n)) { bad |= 1 }
        var lim: u64 = n / 2
        var want: u64 = 0
        var m: u64 = lim + 1
        while (m < n) {
            want += m
            m += 1
        }
        if (above(U[..n], lim) != want) { bad |= 2 }
        var neg: i64 = 0
        var cnt: u64 = 0
        var pc: u64 = 0
        m = 0
        while (m < n) {
            if (m % 5 == 0) { neg -= 2 }
            if (m % 5 == 1) { neg -= 1 }
            var r: u64 = m % 7
            if (r == 4 || r == 5) { cnt += 1 }
            if (r >= 4) { pc += 1 }
            m += 1
        }
        if (negatives(I[..n]) != neg) { bad |= 4 }
        if (between(A[..n]) != cnt) { bad |= 8 }
        if (positive(A[..n]) != pc) { bad |= 16 }
        j += 1
    }
    assert((bad & 1) == 0)
    assert((bad & 2) == 0)
    assert((bad & 4) == 0)
    assert((bad & 8) == 0)
    assert((bad & 16) == 0)
    clip(C[..1003], A[..1003])
    assert(C[6] == 2.0)
    assert(C[5] == 9.0)
}
"""


@needs_cc
def test_filters_run(tmp_path: Path) -> None:
    """Filtered sums (f32, u64, i64), counts with and without a body, a filtered write; n = 0 .. 1003."""
    path = tmp_path / "f.cl"
    path.write_text(FILTERS)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def _mnemonics(src: str, name: str) -> list[str]:
    f = compile_ok(src).function(name)
    assert f is not None
    return [i.mnemonic for i in f.body if isinstance(i, IrInstr)]


def test_filters_without_a_branch() -> None:
    """The mask: vcmpps + vandps (f32), cmp + cmov of a zeroed register (integers: the element
    loaded once), vpand of two masks (count)."""
    funcs = FILTERS.split("test ", maxsplit=1)[0]
    loops = compile_ok(funcs)
    for name, wanted in (
        ("pos", {"vcmpps", "vandps"}),
        ("above", {"cmovbe"}),
        ("negatives", {"cmovge"}),
        ("between", {"vpand"}),
    ):
        f = loops.function(name)
        assert f is not None
        main = [i.mnemonic for i in f.loops()[0].instrs()]
        assert wanted <= set(main), (name, main)
        assert [m for m in main if m.startswith("j")] == [main[-1]], (name, main)  # the loop's own jump only
    above = loops.function("above")
    assert above is not None
    loads = [i for i in above.loops()[0].instrs() if any(isinstance(o, MemOp) for o in i.operands)]
    assert len(loads) == 2, loads  # unroll = 2: one load per element, the comparison reads the register
    f = loops.function("clip")
    assert f is not None
    assert "un if par élément (filtre)" in f.sites[0][2]


def test_filter_errors() -> None:
    def fn(body: str) -> str:
        head = "fn f(a: slice<f32>, b: slice<f32>, p: ptr<f32>, n: u64) -> f32 {\n    var s: f32\n"
        return f"{head}{body}\n    return s\n}}\n"

    cases = [
        ("    s = max(x in a if x > 0.0) x", "pas d'élément neutre"),
        ("    for (&o, x) in zip(a, b) if x > 0.0, unroll = 2 {\n        o = 1.0\n    }", "store masqué, ou compacter"),
        ("    s = sum(x in a if x > total(a)) x", "double parcours"),
        ("    s = sum(i in 0..n if i > 2) p[i]", "un filtre porte sur un itérateur"),
        ("    s = sum(x in collect(a)) x", "pas d'allocation cachée"),
        ("    s = sum(x in sort(a)) x", "n'est pas un parcours"),
        ("    s = sum(x in flat_map(a)) x", "nombre d'éléments inconnu"),
        ("    s = sum(x in a)", "il manque le corps"),
    ]
    for body, message in cases:
        src = fn(body) + "fn total(a: slice<f32>) -> f32 {\n    return 0.0\n}\n"
        assert message in _error(src), body


INTEGER_FILTERS = r"""global U: [u64; 1003]
global I: [i64; 1003]

fn above(a: slice<u64>, lim: u64) -> u64 {
    var s: u64 = 0
    s = sum(x in a if x > lim, unroll = 2) x
    return s
}

fn negatives(a: slice<i64>) -> i64 {
    var s: i64 = 0
    s = sum(x in a if x < 0) x
    return s
}

fn bump(c: slice<u64>, a: slice<u64>) {
    for (&o, x) in zip(c, a) if x > 10 {
        o = x
    }
}

test "filtres entiers" {
    var k: u64 = 0
    while (k < 1003) {
        U[k] = k
        I[k] = i64(k % 5) - 2
        k += 1
    }
    assert(above(U[..1003], 1000) == 2003)
    assert(above(U[..17], 8) == 100)
    assert(above(U[..0], 8) == 0)
    assert(negatives(I[..10]) == -6)
    assert(negatives(I[..1]) == -2)
    bump(U[..20], U[100..120])
    assert(U[3] == 103)
}
"""


@needs_qemu
def test_integer_filters_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text(INTEGER_FILTERS)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


SEARCHES = r"""global A: [f32; 1003]
global B: [u8; 1003]
global C: [u8; 1003]
global U: [u64; 1003]

fn find_byte(s: slice<u8>, c: u8) -> u64 {
    var i: u64
    i = find(x in s) x == c
    return i
}

fn first_space(s: slice<u8>) -> u64 {
    var i: u64
    i = find(x in s) x == 32
    return i
}

fn has_neg(a: slice<f32>) -> bool {
    var r: bool
    r = any(x in a) x < 0.0
    return r
}

fn all_small(a: slice<f32>, lim: f32) -> bool {
    var r: bool
    r = all(x in a) x <= lim
    return r
}

fn same(a: slice<u8>, b: slice<u8>) -> bool {
    var r: bool
    r = all((x, y) in zip(a, b)) x == y
    return r
}

fn above(a: slice<u64>, lim: u64) -> u64 {
    var k: u64
    k = find(x in a) lim < x
    return k
}

fn ordered(a: slice<u64>) -> u64 {
    var h: u64 = 7
    h = fold(x in a) h * 31 + x
    return h
}

fn ordered_ref(a: slice<u64>) -> u64 {
    var h: u64 = 7
    var i: u64 = 0
    while (i < a.len) {
        h = h * 31 + a[i]
        i += 1
    }
    return h
}

fn evens(a: slice<u64>) -> u64 {
    var s: u64 = 0
    s = fold(x in a if x < 10) s + x
    return s
}

test "recherches" {
    var k: u64 = 0
    while (k < 1003) {
        A[k] = f32(k)
        B[k] = u8(65 + k % 20)
        C[k] = B[k]
        U[k] = k
        k += 1
    }
    var bad: u64 = 0
    var j: u64 = 0
    while (j < 11) {
        var n: u64 = 0
        match (j) {
            0 => { n = 0 }
            1 => { n = 1 }
            2 => { n = 7 }
            3 => { n = 8 }
            4 => { n = 31 }
            5 => { n = 32 }
            6 => { n = 33 }
            7 => { n = 63 }
            8 => { n = 64 }
            9 => { n = 65 }
            else => { n = 1003 }
        }
        if (find_byte(B[..n], 0) != n) { bad |= 1 }
        if (first_space(B[..n]) != n) { bad |= 2 }
        if (has_neg(A[..n])) { bad |= 4 }
        if (!all_small(A[..n], 2000.0)) { bad |= 8 }
        if (!same(B[..n], C[..n])) { bad |= 16 }
        if (above(U[..n], 5000) != n) { bad |= 32 }
        if (ordered(U[..n]) != ordered_ref(U[..n])) { bad |= 64 }
        if (n > 0) {
            var last: u64 = n - 1
            B[last] = 32
            if (first_space(B[..n]) != last) { bad |= 128 }
            if (find_byte(B[..n], 32) != last) { bad |= 256 }
            B[last] = u8(65 + last % 20)
            A[last] = -1.0
            if (!has_neg(A[..n])) { bad |= 512 }
            if (all_small(A[..n], -2.0)) { bad |= 1024 }
            A[last] = f32(last)
            C[last] = 0
            if (same(B[..n], C[..n])) { bad |= 2048 }
            C[last] = B[last]
            if (above(U[..n], last - 1) != last && last > 0) { bad |= 4096 }
        }
        j += 1
    }
    assert(bad == 0)
    assert(evens(U[..100]) == 45)
}
"""


@needs_cc
def test_searches_run(tmp_path: Path) -> None:
    """find / any / all / fold, n = 0 .. 1003, found at the last element or not at all."""
    path = tmp_path / "s.cl"
    path.write_text(SEARCHES)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


@needs_qemu
def test_searches_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "s.cl"
    path.write_text(SEARCHES)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


FIND = """
fn by_find(s: slice<u8>, c: u8) -> u64 {
    var i: u64
    i = find(x in s) x == c
    return i
}

fn by_hand(s: slice<u8>, c: u8) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < s.len && s[i] != c) {
        i += 1
    }
    return i
}
"""


def test_find_is_the_vectorized_while() -> None:
    """find(x in s) x == c: the instructions of the @vectorize while written by hand (str_find)."""
    program = compile_ok(FIND)
    shapes = []
    for name in ("by_find", "by_hand"):
        f = program.function(name)
        assert f is not None
        shapes.append([i.mnemonic for i in f.body if isinstance(i, IrInstr)])
    assert shapes[0] == shapes[1]


def test_searches_report_their_form() -> None:
    funcs = SEARCHES.split("test ", maxsplit=1)[0]
    program = compile_ok(funcs)
    sites = {}
    for name in ("find_byte", "above", "ordered"):
        f = program.function(name)
        assert f is not None
        sites[name] = f.sites[0][2]
    assert "@vectorize while, un vecteur par test" in sites["find_byte"]
    assert "while scalaire (u64, <= : pas de comparaison vectorielle)" in sites["above"]
    assert "boucle scalaire dans l'ordre" in sites["ordered"]


def test_fold_keeps_the_chain() -> None:
    """fold: one chain through s, its latency per element (vaddss: 2 cycles on Golden Cove);
    sum on the same data reassociates (vectors, several accumulators)."""
    src = (
        "@data(a.len = 1000)\nfn f(a: slice<f32>) -> f32 {\n    var s: f32 = 0.0\n"
        "    @expect(carried(s) <= 2)\n    s = fold(x in a) s + x\n    return s\n}\n"
    )
    f = compile_ok(src).function("f")
    assert f is not None
    report = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
    assert not report.failed
    assert report.cycles_per_iter == pytest.approx(2.0, abs=0.05)


def test_search_errors() -> None:
    def fn(body: str) -> str:
        head = "fn f(a: slice<u64>, b: slice<u64>, n: u64) -> u64 {\n    var k: u64\n"
        return f"{head}{body}\n    return k\n}}\n"

    cases = [
        ("    k = find(i in 0..n) i == 3", "find porte sur un itérateur"),
        ("    k = find(x in a) x", "find teste une comparaison"),
        ("    k = find(x in a if x > 1) x == 3", "un filtre s'écrit dans la comparaison"),
        ("    k = find((i, x) in enumerate(a)) x == 3", "find donne déjà l'indice"),
        ("    k = find(x in a) n == 3", "la comparaison lit un élément"),
        ("    k = fold(x in a, unroll = 2) k + x", "fold garde l'ordre des éléments"),
    ]
    for body, message in cases:
        assert message in _error(fn(body)), body


LAST = r"""global A: [f32; 1003]
global C: [f32; 1003]
global U: [u64; 1003]
global O: [u64; 1003]
global B: [u8; 1003]
global P: [u8; 1003]

fn twice(c: slice<f32>, a: slice<f32>) {
    for (&o, v) in chunks<8>(c, a) {
        o = v * v
    }
}

@data(a.len = 1024)
fn vsum(a: slice<f32>) -> f32 {
    var acc: f32x8 = 0
    @expect(cycles_per_iter <= 2.0)
    for v in chunks<8>(a), tail = none {
        acc = acc + v
    }
    var s: f32 = hsum(acc)
    return s
}

fn backwards(a: slice<u64>) -> u64 {
    var h: u64 = 0
    h = fold(x in rev(a)) h * 3 + x
    return h
}

fn last_big(a: slice<u64>, lim: u64) -> u64 {
    var found: u64 = a.len
    var k: u64 = a.len
    for x in rev(a) {
        k -= 1
        if (x > lim) {
            found = k
            break
        }
    }
    return found
}

@bounds(check)
fn keep_big(out: slice<u64>, a: slice<u64>, lim: u64) -> u64 {
    var k: u64
    k = compact(x in a if x > lim, into = out)
    return k
}

fn keep_pos(out: slice<f32>, a: slice<f32>) -> u64 {
    var k: u64
    k = compact(x in a if x > 0.0, into = out) x * 2.0
    return k
}

fn letters(out: slice<u8>, a: slice<u8>) -> u64 {
    var k: u64
    k = compact(x in a if x >= 65, into = out)
    return k
}

test "c" {
    var i: u64 = 0
    while (i < 1003) {
        A[i] = f32(i % 9) - 4.0
        U[i] = i
        B[i] = u8(60 + i % 10)
        i += 1
    }
    twice(C[..1003], A[..1003])
    assert(C[0] == 16.0)
    assert(C[1002] == A[1002] * A[1002])
    assert(C[1001] == A[1001] * A[1001])
    C[3] = 99.0
    twice(C[..3], A[1..4])
    assert(C[2] == 1.0)
    assert(C[3] == 99.0)
    assert(vsum(A[..1000]) == -4.0)
    assert(backwards(U[..3]) == 2 * 9 + 1 * 3 + 0)
    assert(last_big(U[..100], 50) == 99)
    assert(last_big(U[..10], 50) == 10)
    assert(keep_big(O[..1003], U[..1003], 1000) == 2)
    assert(O[0] == 1001)
    assert(O[1] == 1002)
    assert(keep_pos(C[..1003], A[..9]) == 4)
    assert(C[3] == 8.0)
    assert(letters(P[..1003], B[..20]) == 10)
    assert(P[9] == 69)
}

test "compact trop court" {
    assert(keep_big(O[..3], U[..10], 0) == 9)
}
"""

PORTABLE = r"""global A: [f32; 1004]
global C: [f32; 1004]
global U: [u64; 1003]
global O: [u64; 1003]

fn twice4(c: slice<f32>, a: slice<f32>) {
    for (&o, v) in chunks<4>(c, a), tail = none {
        o = v * v
    }
}

fn backwards(a: slice<u64>) -> u64 {
    var h: u64 = 0
    h = fold(x in rev(a)) h * 3 + x
    return h
}

fn keep_big(out: slice<u64>, a: slice<u64>, lim: u64) -> u64 {
    var k: u64
    k = compact(x in a if x > lim, into = out)
    return k
}

@bounds(check)
fn checked4(c: slice<f32>, a: slice<f32>) {
    for (&o, v) in chunks<4>(c, a), tail = none {
        o = v + v
    }
}

test "a64" {
    var i: u64 = 0
    while (i < 1003) {
        A[i] = f32(i % 9) - 4.0
        U[i] = i
        i += 1
    }
    twice4(C[..1004], A[..1004])
    assert(C[0] == 16.0)
    assert(C[1001] == A[1001] * A[1001])
    assert(backwards(U[..3]) == 21)
    assert(keep_big(O[..1003], U[..1003], 1000) == 2)
    assert(O[1] == 1002)
}

test "chunks pas multiple" {
    checked4(C[..6], A[..6])
}
"""


@needs_cc
def test_chunks_rev_compact_run(tmp_path: Path) -> None:
    """chunks<8> with its masked tail (nothing written past the end), tail = none, fold over rev,
    for over rev with break, compact of u64 / f32 / u8; compact's output too short, tested."""
    path = tmp_path / "c.cl"
    path.write_text(LAST)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    by_name = {o.name: o for o in outcomes}
    assert by_name["c"].ok, by_name["c"]
    assert by_name["@data vsum"].ok
    short = by_name["compact trop court"]
    assert not short.ok and "compact : 3 places pour 10 éléments" in short.detail


@needs_qemu
def test_chunks_rev_compact_on_aarch64(tmp_path: Path) -> None:
    """chunks<4> (f32x4) with tail = none: NEON has no masked load; rev and compact as on x86."""
    path = tmp_path / "c.cl"
    path.write_text(PORTABLE)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True, False], outcomes
    assert "chunks : longueur 6, pas un multiple de 4 (tail = none)" in outcomes[1].detail


def test_compact_without_a_branch() -> None:
    funcs = LAST.split("test ", maxsplit=1)[0]
    program = compile_ok(funcs)
    f = program.function("keep_big")
    assert f is not None
    main = [i.mnemonic for i in f.loops()[0].instrs()]
    assert "seta" in main and [m for m in main if m.startswith("j")] == [main[-1]], main
    assert "sans branchement" in f.sites[0][2] and "out.len >= a.len testé avant la boucle" in f.sites[0][2]
    twice = program.function("twice")
    assert twice is not None
    names = [i.mnemonic for i in twice.body if isinstance(i, IrInstr)]
    assert "vmaskmovps" in names, names  # the tail: masked load and store


def test_last_iterator_errors() -> None:
    def fn(body: str) -> str:
        head = "fn f(a: slice<f32>, b: slice<f32>, u: slice<u64>, n: u64) -> u64 {\n    var k: u64\n    var s: f32\n"
        return f"{head}{body}\n    return k\n}}\n"

    cases = [
        ("    s = sum(v in chunks<8>(a)) v", "chunks dans un for"),
        ("    for v in chunks<5>(a) {\n        s = 1.0\n    }", "pas de vecteur f32x5"),
        (
            "    for v in chunks<8>(a), tail = some {\n        s = 1.0\n    }",
            "seulement tail = mask (défaut), scalar ou none",
        ),
        ("    for v in chunks<8>(a) {\n        break\n    }", "break / continue dans chunks"),
        ("    for v in zip<8>(a) {\n        s = 1.0\n    }", "seul chunks prend une taille"),
        ("    for x in rev(u), unroll = 2 {\n        k += x\n    }", "rev est une boucle scalaire"),
        ("    k = compact(x in u, into = u)", "sans filtre c'est une copie"),
        ("    k = compact(x in u if x > 3)", "into = la tranche de sortie"),
        ("    k = compact(x in u if x > 3, into = a)", "'a' est de f32, 'u' de u64"),
    ]
    for body, message in cases:
        assert message in _error(fn(body)), body


FIND_LAST = r"""global U: [u64; 100]
global A: [f32; 100]

fn last_of(a: slice<u64>, c: u64) -> u64 {
    var k: u64
    k = find(x in rev(a)) x == c
    return k
}

fn last_neg(a: slice<f32>) -> u64 {
    var k: u64
    k = find(x in rev(a)) x < 0.0
    return k
}

fn any_back(a: slice<u64>, c: u64) -> bool {
    var r: bool
    r = any(x in rev(a)) x == c
    return r
}

test "rev find" {
    var i: u64 = 0
    while (i < 100) {
        U[i] = i % 10
        A[i] = f32(i % 7) - 1.0
        i += 1
    }
    assert(last_of(U[..100], 3) == 93)
    assert(last_of(U[..100], 42) == 100)
    assert(last_of(U[..0], 3) == 0)
    assert(last_of(U[..4], 3) == 3)
    assert(last_neg(A[..100]) == 98)
    assert(any_back(U[..100], 9) == 1)
    assert(any_back(U[..9], 9) == 0)
}
"""

SCALAR_TAIL = r"""global A: [f32; 1003]
global C: [f32; 1003]

fn sq(c: slice<f32>, a: slice<f32>) {
    for (&o, v) in chunks<8>(c, a), tail = scalar {
        o = v * v + 1.0
    }
}

fn sq_mask(c: slice<f32>, a: slice<f32>) {
    for (&o, v) in chunks<8>(c, a) {
        o = v * v + 1.0
    }
}

test "scalar tail" {
    var i: u64 = 0
    while (i < 1003) {
        A[i] = f32(i % 9) - 4.0
        i += 1
    }
    C[1001] = 7.0
    sq(C[..1001], A[..1001])
    assert(C[1000] == A[1000] * A[1000] + 1.0)
    assert(C[993] == A[993] * A[993] + 1.0)
    assert(C[1001] == 7.0)
    sq(C[..3], A[..3])
    assert(C[2] == 5.0)
}
"""

PERMUTE = r"""global A: [f32; 1003]
global O: [f32; 1003]
global Q: [f32; 1003]

@data(a.len = 1000, out.len = 1000)
fn keep_perm(out: slice<f32>, a: slice<f32>, lim: f32) -> u64 {
    var k: u64
    k = compact(x in a if x > lim, into = out, via = permute)
    return k
}

@data(a.len = 1000, out.len = 1000)
fn keep_scalar(out: slice<f32>, a: slice<f32>, lim: f32) -> u64 {
    var k: u64
    k = compact(x in a if x > lim, into = out)
    return k
}

test "permute" {
    var i: u64 = 0
    while (i < 1003) {
        A[i] = f32((i * 7919) % 13) - 6.0
        i += 1
    }
    var bad: u64 = 0
    var n: u64 = 0
    while (n < 1003) {
        var a: u64 = keep_perm(O[..1003], A[..n], 0.5)
        var b: u64 = keep_scalar(Q[..1003], A[..n], 0.5)
        if (a != b) { bad |= 1 }
        var j: u64 = 0
        while (j < b) {
            if (O[j] != Q[j]) { bad |= 2 }
            j += 1
        }
        n += 37
    }
    assert(bad == 0)
}
"""


@needs_cc
@pytest.mark.parametrize("src", [FIND_LAST, SCALAR_TAIL, PERMUTE], ids=["find-rev", "tail-scalar", "permute"])
def test_leftovers_run(tmp_path: Path, src: str) -> None:
    """find from the end; chunks with a scalar tail (nothing written past the end); compact by
    the permutation table against the scalar compact, n = 0, 37, ... 999."""
    path = tmp_path / "l.cl"
    path.write_text(src)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert all(o.ok for o in outcomes), outcomes


@needs_qemu
def test_find_last_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "l.cl"
    path.write_text(FIND_LAST)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_permute_is_branchless_and_cheaper() -> None:
    """8 elements a turn: vcmpps, vmovmskps, popcnt, vpermps, one store; 2.17 cycles per 8 on
    Golden Cove against 1.51 per element for the scalar compact."""
    program = compile_ok(PERMUTE.split("test ", maxsplit=1)[0])
    f = program.function("keep_perm")
    assert f is not None
    loop = f.loops()[0]
    main = [i.mnemonic for i in loop.instrs()]
    assert {"vcmpps", "vmovmskps", "popcnt", "vpermps"} <= set(main), main
    assert [m for m in main if m.startswith("j")] == [main[-1]], main
    per_turn = analyze_loop(f, loop, GOLDEN_COVE).cycles_per_iter
    g = program.function("keep_scalar")
    assert g is not None
    per_element = analyze_loop(g, g.loops()[0], GOLDEN_COVE).cycles_per_iter
    assert per_turn / 8 < per_element / 4, (per_turn, per_element)
    assert "table de permutations" in f.sites[0][2]


def test_leftover_errors() -> None:
    def fn(body: str) -> str:
        head = (
            "fn f(a: slice<f32>, c: slice<f32>, u: slice<u64>, w: slice<u64>) -> u64 {\n"
            "    var k: u64\n    var acc: f32x8 = 0\n"
        )
        return f"{head}{body}\n    return k\n}}\n"

    cases = [
        ("    for v in chunks<8>(a), tail = scalar {\n        acc = acc + v\n    }", "le corps lit 'acc' (f32x8)"),
        ("    k = compact(x in u if x > 3, into = w, via = permute)", "des f32 (vcmpps, vpermps), ici u64"),
        ("    k = compact(x in a if x > 0.0, into = c, via = permute) x * 2.0", "les éléments eux-mêmes"),
        ("    k = compact(x in a if x > x * 2.0, into = c, via = permute)", "un filtre x OP clé"),
        ("    k = compact(x in a if x > 0.0, into = c, via = table)", "via = scalar (défaut) ou permute"),
    ]
    for body, message in cases:
        assert message in _error(fn(body)), body


EMPTY = """fn mul(c: slice<u64>, a: slice<u64>) {
    for (&o, x) in zip(c, a) {
        o = x * 3
    }
}

fn bytes(c: slice<u8>, a: slice<u8>) {
    for (&o, x) in zip(c, a) {
        o = x + 1
    }
}

fn floats(c: slice<f32>, a: slice<f32>) {
    for (&o, x) in zip(c, a) {
        o = x + 1.0
    }
}

fn scalar(c: slice<u64>, a: slice<u64>) {
    for (&o, x) in zip(c, a) {
        var t: u64 = x + 1
        o = t
    }
}

fn idx(c: slice<u64>) {
    for (i, x) in enumerate(c) {
        c[i] = x + 1
    }
}

fn back(c: slice<u64>) {
    for &o in rev(c) {
        o = o * 3
    }
}

fn shortest(c: slice<u64>, a: slice<u64>) {
    for (&o, x) in zip_shortest(c, a) {
        o = x * 3
    }
}

fn total(a: slice<u64>) -> u64 {
    var s: u64 = 0
    s = sum(x in a) x * 3
    return s
}

fn filt(c: slice<u64>) {
    for &o in c if o > 0 {
        o = 0
    }
}

test "mul" {
    var a: [u64; 2]
    var c: [u64; 2]
    c[0] = 77
    mul(c[0..0], a[0..0])
    assert(c[0] == 77)
}

test "bytes" {
    var a: [u8; 2]
    var c: [u8; 2]
    c[0] = 77
    bytes(c[0..0], a[0..0])
    assert(c[0] == 77)
}

test "floats" {
    var a: [f32; 2]
    var c: [f32; 2]
    c[0] = 7.0
    floats(c[0..0], a[0..0])
    assert(c[0] == 7.0)
}

test "scalar" {
    var a: [u64; 2]
    var c: [u64; 2]
    c[0] = 77
    scalar(c[0..0], a[0..0])
    assert(c[0] == 77)
}

test "idx" {
    var c: [u64; 2]
    c[0] = 77
    idx(c[0..0])
    assert(c[0] == 77)
}

test "back" {
    var c: [u64; 2]
    c[0] = 7
    c[1] = 7
    back(c[1..1])
    assert(c[0] == 7)
    assert(c[1] == 7)
}

test "short" {
    var a: [u64; 2]
    var c: [u64; 2]
    c[0] = 77
    shortest(c[0..0], a[0..1])
    assert(c[0] == 77)
}

test "total" {
    var a: [u64; 2]
    a[0] = 5
    assert(total(a[0..0]) == 0)
}

test "filt" {
    var c: [u64; 2]
    c[0] = 77
    filt(c[0..0])
    assert(c[0] == 77)
}
"""


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_an_empty_slice_runs_no_turn(tmp_path: Path, target: str) -> None:
    """#666: the element-wise loop without a vector nor a rest (a 64-bit product, bytes) was a
    do-while: on empty slices it read and wrote one element. Each form, on empty slices."""
    path = tmp_path / "empty.cl"
    path.write_text(EMPTY)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 9 and all(o.ok for o in outcomes), outcomes
