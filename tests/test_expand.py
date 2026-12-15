"""`cpu-lang expand`: the unfolding of each high-level construction, layer by layer (#54)."""

from __future__ import annotations

from pathlib import Path
from textwrap import dedent

import pytest
from typer.testing import CliRunner

from cpu_lang import expand
from cpu_lang.cli import app

SOURCE = """
fn unrolled(a: ptr, b: ptr, n: u64) {
    comptime U = 2
    var i: u64 = 0
    var x: f32x8
    comptime for k in 0..U {
        var acc#k: f32x8 = 0
    }
    do {
        comptime for k in 0..U {
            x = [a + i*4 + k*32]
            acc#k += x * [b + i*4 + k*32]
        }
        i += 8 * U
    } while (i < n)
    acc0 += acc1
    vzeroupper
    ret
}

schedule unrolled4 = unrolled(U = 4)

fn total(a: slice<u64>) -> u64 {
    var s: u64 = 0
    for x in a {
        s += x
    }
    return s
}

fn dot_sum(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    var s: f32
    s = sum(i in 0..n, unroll = 2) a[i] * b[i]
    return s
}

@inline
fn sq(x: u64) -> u64 {
    return x * x
}

fn big(x: u64) -> u64 {
    return x * 3
}

fn hoisted(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (big(a[i]) > 10) {
            s += sq(a[i])
        }
        i += 1
    }
    return s
}

fn gcd(a: u64, b: u64) -> u64 {
    if (b == 0) {
        return a
    }
    return tail gcd(b, a % b)
}

enum Op: u8 { Add, Sub }

fn run(op: Op, x: u64) -> u64 {
    match (op) {
        Op.Add => {
            return x + 1
        }
        Op.Sub => {
            return x - 1
        }
        else => {
        }
    }
    return 0
}
"""


@pytest.fixture(scope="module")
def expansion(tmp_path_factory: pytest.TempPathFactory) -> expand.Expansion:
    path = tmp_path_factory.mktemp("expand") / "constructions.cl"
    path.write_text(SOURCE)
    return expand.Expansion(path)


def _layer(expansion: expand.Expansion, name: str, layer: str) -> expand.Layer:
    return next(x for x in expansion.layers(name) if x.name == layer)


def _text(lines: str) -> list[str]:
    return dedent(lines).strip("\n").splitlines()


def test_the_layers_in_order(expansion: expand.Expansion) -> None:
    names = [x.name for x in expansion.layers("gcd")]
    assert names == ["source", "déplié", "réécrit", "bas niveau", "assembleur"]
    assert _layer(expansion, "gcd", "source").lines[-1] == "}"
    assert _layer(expansion, "gcd", "déplié").same  # nothing for comptime to do


def test_comptime_for(expansion: expand.Expansion) -> None:
    assert _layer(expansion, "unrolled", "déplié").lines == _text("""
        fn unrolled(a: ptr, b: ptr, n: u64) {
            var i: u64 = 0
            var x: f32x8
            var acc0: f32x8 = 0
            var acc1: f32x8 = 0
            do {
                x = [a + i*4]
                acc0 += x * [b + i*4]
                x = [a + i*4 + 32]
                acc1 += x * [b + i*4 + 32]
                i += 16
            } while (i < n)
            acc0 += acc1
            vzeroupper
            ret
        }
    """)
    assert _layer(expansion, "unrolled", "réécrit").same


def test_a_schedule_has_no_text_of_its_own(expansion: expand.Expansion) -> None:
    assert "unrolled4" in expansion.names()
    source, unrolled, *_ = expansion.layers("unrolled4")
    assert source.lines == ["// unrolled4 : un schedule, sans texte"]
    assert "        acc3 += x * [b + i*4 + 96]" in unrolled.lines and "        i += 32" in unrolled.lines


def test_an_iterator_over_a_slice(expansion: expand.Expansion) -> None:
    assert _layer(expansion, "total", "déplié").lines == _text("""
        fn total(a_ptr: ptr<u64>, a_len: u64) -> u64 {
            var s: u64 = 0
            var it25.i: u64
            it25.i = 0
            if (it25.i < a_len) {
                do {
                    s += a_ptr[it25.i]
                    // le pas (continue arrive ici) :
                    it25.i += 1
                } while (it25.i < a_len)
            }
            return s
        }
    """)


def test_a_reduction(expansion: expand.Expansion) -> None:
    lines = _layer(expansion, "dot_sum", "déplié").lines
    k = lines.index("        do {  // boucle sum, principale")
    assert [x.strip() for x in lines[k : k + 5]] == [
        x.strip()
        for x in _text("""
                do {  // boucle sum, principale
                    s.0 += a[i] * b[i]
                    s.1 += a[i + 8] * b[i + 8]
                    i += 16
                } while (i <= i.last)
    """)
    ]
    assert "    s = hsum(s.0)" in lines and "        do {  // boucle sum, reste" in lines


def test_inline_and_a_call_out_of_a_condition(expansion: expand.Expansion) -> None:
    lines = [x.strip() for x in _layer(expansion, "hoisted", "réécrit").lines]
    k = lines.index("var __c50_0: u64 = big(a[i])")  # a call in a condition: computed before it
    assert lines[k : k + 7] == _text("""
        var __c50_0: u64 = big(a[i])
        if (__c50_0 > 10) {
        var __c51_0: u64
        var sq.1.x: u64 = a[i]
        __c51_0 = sq.1.x * sq.1.x
        s += __c51_0
        }
    """)


def test_a_tail_call(expansion: expand.Expansion) -> None:
    # the call: a jump back to the start
    assert _layer(expansion, "gcd", "réécrit").lines == _text("""
        fn gcd(a: u64, b: u64) -> u64 {
            do {
                if (b == 0) {
                    return a
                }
                var __c62_0: u64 = a % b
                a = b
                b = __c62_0
            } while (1 == 1)
        }
    """)


def test_a_match_on_an_enum(expansion: expand.Expansion) -> None:
    assert _layer(expansion, "run", "déplié").lines[:3] == _text("""
        fn run(op: u8, x: u64) -> u64 {
            match (op) {  // Op
                0 => {
    """)


def test_the_low_level_beside_the_assembler(expansion: expand.Expansion) -> None:
    low = _layer(expansion, "unrolled", "bas niveau").lines
    asm = _layer(expansion, "unrolled", "assembleur").lines
    assert len(low) == len(asm)  # one line each
    k = low.index("    vfmadd231ps acc0, x, [b + i*4]")
    assert low[k - 1] == "    // 12: acc0 += x * [b + i*4]"
    assert asm[k] == "    vfmadd231ps ymm1, ymm0, [rsi + rax*4]"


def test_cli(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(SOURCE)
    res = CliRunner().invoke(app, ["expand", str(path), "-f", "gcd"])
    assert res.exit_code == 0, res.output
    assert "── réécrit" in res.output and "identique à la couche précédente" in res.output
    assert CliRunner().invoke(app, ["expand", str(path), "-f", "nope"]).exit_code == 2


def test_the_reference_of_a_function_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(SOURCE + "\n@same_as(gcd)\nfn gcd2(a: u64, b: u64) -> u64 {\n    return tail gcd2(b, a % b)\n}\n")
    assert expand.Expansion(path).layers("gcd2")[2].lines[0] == "@same_as(gcd)"


def test_a_defer_is_copied_before_each_exit(tmp_path: Path) -> None:
    path = tmp_path / "d.cl"
    path.write_text(
        "fn f(n: u64, s: ptr<u64>) -> u64 {\n    defer {\n        s[0] += 1\n    }\n"
        "    if (n > 3) {\n        return n\n    }\n    return 0\n}\n"
    )
    written, unrolled, *_ = expand.Expansion(path).layers("f")
    assert written.lines[1] == "    defer {"
    assert unrolled.lines == _text("""
        fn f(n: u64, s: ptr<u64>) -> u64 {
            if (n > 3) {
                s[0] += 1
                return n
            }
            s[0] += 1
            return 0
        }
    """)
