"""`for i in 0..n, unroll = U { c[i] = ... }` in lanes on both targets (#347): floats and integers,
scalars copied into the lanes, closures, and what stays one by one."""

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import codegen, parser, testing
from cpu_lang.cli import app
from cpu_lang.ir import Level
from cpu_lang.sema import analyze
from cpu_lang.target import AARCH64

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
TYPES = ("f32", "f64", "u64", "i64", "u32", "i32", "u16", "i16", "u8", "i8")

MAP = """\
fn map(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64, comptime f: fn(T) -> T) {
    for i in 0..n, unroll = 2 {
        dst[i] = f(a[i])
    }
}
"""


def _passes(path: Path, src: str) -> None:
    path.write_text(src)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def _for(kind: str, expr: str, options: str = ", unroll = 2") -> str:
    return (
        f"fn f(c: ptr<{kind}>, a: ptr<{kind}>, b: ptr<{kind}>, n: u64, k: {kind}) {{\n"
        f"    for i in 0..n{options} {{\n        c[i] = {expr}\n    }}\n}}\n"
    )


def _x86(src: str) -> list[str]:
    f = compile_ok(src).function("f")
    assert f is not None
    return [codegen.instr_text(i) for i in f.loops()[0].instrs()]


def _neon(src: str) -> list[str]:
    program, diags = analyze(parser.parse(src), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    f = program.function("f")
    assert f is not None
    return [codegen.instr_text(i) for i in f.loops()[0].instrs()]


@pytest.mark.parametrize(
    ("kind", "x86", "neon"),
    [
        ("f32", "vaddps ymm", ".4s"),
        ("f64", "vaddpd ymm", ".2d"),
        ("u32", "vpaddd ymm", ".4s"),
        ("i32", "vpaddd ymm", ".4s"),
        ("u64", "vpaddq ymm", ".2d"),
        ("i64", "vpaddq ymm", ".2d"),
    ],
)
def test_one_instruction_for_a_vector_of_elements(kind: str, x86: str, neon: str) -> None:
    src = _for(kind, "a[i] + b[i]")
    assert sum(i.startswith(x86) for i in _x86(src)) == 2  # unroll = 2
    add = "fadd" if kind[0] == "f" else "add"
    assert sum(i.startswith(f"{add} v") and neon in i for i in _neon(src)) == 2


@pytest.mark.parametrize("kind", ["f32", "u32"])
def test_what_no_iteration_changes_is_spread_before_the_loop(kind: str) -> None:
    src = _for(kind, "a[i] * (k + k) + k")
    for body in (_x86(src), _neon(src)):
        assert not any(i.startswith(("vbroadcast", "vpbroadcast", "dup")) for i in body), body


@pytest.mark.parametrize(("kind", "expr"), [("u64", "a[i] * b[i]"), ("u8", "a[i] + b[i]"), ("u32", "a[i] >> 3")])
def test_without_a_vector_instruction_one_by_one(kind: str, expr: str) -> None:
    assert not any("ymm" in i for i in _x86(_for(kind, expr)))


def _run(kind: str) -> str:
    """Two maps against a scalar loop, for n from 0 to 40, and an element after the last."""
    c = "2.0" if kind[0] == "f" else "2"
    check = """        i = 0
        while (i < n) {
            x = A[i]
            w = WANT
            g = D[i]
            assert(g == w)
            i += 1
        }
        g = D[n]
        assert(g == guard)
"""
    return (
        MAP + f"fn double(x: {kind}) -> {kind} {{\n    return x + x\n}}\n"
        f"global A: [{kind}; 40]\nglobal D: [{kind}; 41]\n"
        f'test "{kind}" {{\n    var i: u64 = 0\n'
        f"    while (i < 40) {{\n        A[i] = {kind}(i * 7 % 13)\n        i += 1\n    }}\n"
        f"    var k: {kind} = {kind}(3)\n    var guard: {kind} = {kind}(99)\n"
        f"    var x: {kind}\n    var w: {kind}\n    var g: {kind}\n"
        "    var n: u64 = 0\n    while (n <= 40) {\n        D[n] = guard\n"
        f"        map({kind}, D, A, n, |x| [k] x * k + {c})\n" + check.replace("WANT", f"x * k + {c}")
        + f"        map({kind}, D, A, n, double)\n" + check.replace("WANT", "x + x")
        + "        n += 1\n    }\n}\n"
    )  # fmt: skip


@needs_cc
@pytest.mark.parametrize("kind", TYPES)
def test_every_element_and_none_after_n(tmp_path: Path, kind: str) -> None:
    _passes(tmp_path / "t.cl", _run(kind))


@needs_cc
def test_an_odd_n_one_by_one_writes_nothing_after_it(tmp_path: Path) -> None:
    """unroll = 2 over single elements: the last one has its own loop (tail = scalar)."""
    _passes(
        tmp_path / "t.cl",
        "global D: [u64; 4]\nglobal A: [u64; 4]\n"
        "fn f(c: ptr<u64>, a: ptr<u64>, n: u64) {\n"
        "    for i in 0..n, unroll = 2 {\n        c[i] = a[i] * a[i]\n    }\n}\n"
        'test "impair" {\n    D[1] = 7\n    f(D, A, 1)\n    var g: u64 = D[1]\n    assert(g == 7)\n}\n',
    )


@needs_cc
def test_a_closure_inside_an_expression_keeps_the_width_of_its_type(tmp_path: Path) -> None:
    _passes(
        tmp_path / "t.cl",
        MAP.replace("f(a[i])", "f(a[i]) >> 1") + "global A: [u8; 2] = [200, 100]\nglobal D: [u8; 2]\n"
        'test "repli" {\n    map(u8, D, A, 2, |x| x + x)\n    var g: u8 = D[0]\n    assert(g == 72)\n}\n',
    )


def test_a_second_declaration_is_refused_on_aarch64() -> None:
    src = "fn f(a: u64) -> u64 {\n    var x: u64 = a\n    var x: u64 = a + 1\n    return x\n}\n"
    _, diags = analyze(parser.parse(src), target=AARCH64)
    assert any("déjà déclarée" in d.message for d in diags)


def test_a_closure_assigned_to_a_variable_leaves_no_copy() -> None:
    """scan: acc = f(acc, a[i]) is acc = acc + a[i], one add from memory per element."""
    src = (
        "@inline\nfn scan(comptime T: type, c: ptr<T>, a: ptr<T>, n: u64, comptime f: fn(T, T) -> T) {\n"
        "    var acc: T = 0\n    var i: u64 = 0\n    while (i < n) {\n        acc = f(acc, a[i])\n"
        "        c[i] = acc\n        i += 1\n    }\n}\n"
        "fn f(c: ptr<u64>, a: ptr<u64>, n: u64) {\n    scan(u64, c, a, n, |x, y| x + y)\n}\n"
    )
    assert len(_x86(src)) == 5  # add, mov, add, cmp, jb


def test_zip_costs_the_loop_written_by_hand() -> None:
    bench = Path(__file__).parent.parent / "bench" / "vec_closures.cl"
    for target, cores in (("x86_64", ("golden_cove", "gracemont")), ("aarch64", ("neoverse_n2",))):
        for core in cores:
            args = ["sim", str(bench), "--target", target, "--uarch", core, "-t", "0"]
            res = CliRunner().invoke(app, args, env={"COLUMNS": "200"})
            assert res.exit_code == 0, res.output
            assert res.output.count("+0.0%") == 4  # zip_add_f32, zip_add_f64: main loop and tail


def test_a_fused_multiply_add_writes_its_variable_directly() -> None:
    """a[i] * k + 1.0 on NEON: one copy of the addend per fmla (it adds to its destination), not two."""
    body = _neon(_for("f32", "a[i] * k + 1.0"))
    assert sum(i.startswith("fmla v") for i in body) == 2
    assert sum(i.startswith("mov v") for i in body) == 2
