"""Iterators over slices (iterators.py): for x in a, zip, zip_shortest, enumerate, unfolded into
index loops before anything else."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, testing
from cpu_lang.ir import IrInstr, Level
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
    unknown = "fn f(a: slice<u64>) {\n    for x in rev(a) {\n    }\n}\n"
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
