"""slice<T>: a (pointer, length) pair, two registers, rewritten before anything else (slices.py)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import aarch64, codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.sim import analyze_loop
from cpu_lang.target import AARCH64
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which("qemu-aarch64") is None or shutil.which("aarch64-linux-gnu-gcc") is None, reason="qemu absent"
)

SRC = r"""
global buf: [f32; 8]

@data(a.len = 1024)
fn total(a: slice<f32>) -> f32 {
    var s: f32 = 0
    var i: u64 = 0
    while (i < a.len) {
        s += a[i]
        i += 1
    }
    return s
}

fn tail(a: slice<f32>, k: u64) -> slice<f32> {
    return a[k..]
}

fn count(text: slice<u8>, c: u8) -> u64 {
    var n: u64 = 0
    var i: u64 = 0
    while (i < text.len) {
        if (text[i] == c) { n += 1 }
        i += 1
    }
    return n
}

fn first(p: ptr<f32>, n: u64) -> f32 {
    var t: slice<f32> = tail(slice(p, n), 1)
    t = t[1..]
    return t[0] + f32(t.len)
}

test "tranches" {
    var k: u64 = 0
    while (k < 8) {
        buf[k] = f32(k)
        k += 1
    }
    var all: slice<f32> = buf[..]
    assert(total(all) == 28.0)
    var t: slice<f32> = tail(all, 3)
    assert(t.len == 5)
    assert(total(t) == 25.0)
    assert(total(buf[2..4]) == 5.0)
    assert(first(all.ptr, all.len) == 8.0)
    var hello: slice<u8> = "hello world"
    assert(hello.len == 11)
    assert(count(hello, 108) == 3)
    assert(count(hello[..5], 108) == 2)
    assert(count(hello[5..5], 108) == 0)
}
"""

FUNCS = SRC.split("test ", maxsplit=1)[0]


def _module(src: str) -> object:
    return parser.parse(src)


def _error(src: str) -> str:
    with pytest.raises(parser.ParseError) as e:
        parser.parse(src)
    return str(e.value)


@needs_cc
def test_runs(tmp_path: Path) -> None:
    path = tmp_path / "s.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True, True], outcomes  # the test, then total on its @data


@needs_qemu
def test_runs_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "s.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True, True], outcomes  # the test, then total on its @data


def _asm(f: object) -> str:
    return "\n".join(codegen.instr_text(i) for i in f.code()[0])  # type: ignore[attr-defined]


def test_a_slice_is_two_registers() -> None:
    f = compile_ok(FUNCS).function("total")
    assert f is not None
    text = _asm(f)
    assert "[rdi + rax*4]" in text and "cmp rax, rsi" in text  # a_ptr in rdi, a_len in rsi


def test_a_slice_result_is_rax_rdx() -> None:
    f = compile_ok(FUNCS).function("tail")
    assert f is not None
    written = {line.split()[1].rstrip(",") for line in _asm(f).splitlines() if line.startswith(("mov", "lea"))}
    assert {"rax", "rdx"} <= written


def test_aarch64_x0_x1() -> None:
    program, diags = sema.analyze(parser.parse(FUNCS), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    text = aarch64.generate(program)
    body = text.split("total:")[1].split("ret")[0]
    assert "[x0, x8, lsl #2]" in body and "cmp x8, x1" in body, body  # a_ptr in x0, a_len in x1


def test_an_extern_takes_the_two_parts() -> None:
    """write(fd, buf, count): a slice<u8> is C's (pointer, length), in rsi and rdx."""
    src = 'extern fn write(fd: i32, s: slice<u8>) -> i64\nfn hi() {\n    write(1, "salut\\n")\n}\n'
    f = compile_ok(src).function("hi")
    assert f is not None
    code = _asm(f).splitlines()
    assert any(c.startswith("lea rsi") for c in code) and any(c.startswith("mov rdx, 6") for c in code), code


def test_a_constant_length_needs_no_variable() -> None:
    m = _module('fn f() -> u64 {\n    var s: slice<u8> = "abc"\n    return s.len\n}\n')
    body = m.functions[0].body  # type: ignore[attr-defined]
    assert [str(st) for st in body] == ["var s_ptr: ptr<u8> = &.Lstr0", "return 3"]


def test_the_simulator_reads_the_length_from_data() -> None:
    f = compile_ok(FUNCS).function("total")
    assert f is not None
    report = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
    assert report.sim.iterations > 0 and report.memory_error is None


def test_errors() -> None:
    assert "se lit seulement" in _error("fn f(a: slice<u8>) {\n    a.len = 3\n}\n")
    assert "a.ptr, a.len ou a[i]" in _error("fn f(a: slice<u8>) -> u64 {\n    return a + 1\n}\n")
    assert "la fin est nécessaire" in _error("fn f(p: ptr<u8>) {\n    var s: slice<u8> = p[1..]\n}\n")
    assert "deux registres" in _error("fn f(a: slice<u8> in rdi) {\n}\n")
    assert "réservé" in _error("fn f(a: slice<u8>) {\n    var a_len: u64 = 0\n}\n")
    assert "pas une tranche" in _error("fn f(a: slice<u8>, p: ptr<u8>) {\n    a = p\n}\n")


GUARDED = r"""
@data(a.len = 1000, a = uniform(0, 9))
fn total(a: slice<u32>) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < a.len) {
        s += a[i]
        i += 1
    }
    return s
}

@data(a.len = 1000)
fn overrun(a: slice<u32>) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i <= a.len) {
        s += a[i]
        i += 1
    }
    return s
}

@data(b.len = 1001)
fn aligned(b: slice<u8> align 16) -> u64 {
    return b[b.len - 1]
}
"""


@needs_cc
def test_a_read_past_the_end_hits_the_protected_page(tmp_path: Path) -> None:
    path = tmp_path / "g.cl"
    path.write_text(GUARDED)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    by_name = {o.name: o for o in outcomes}
    assert by_name["@data total"].ok and by_name["@data aligned"].ok
    bad = by_name["@data overrun"]
    assert not bad.ok and bad.detail == "accès après la fin de 'a' (a.len = 1000), 0 o plus loin", bad
    assert by_name["@data aligned"].detail == "'b' : 7 o avant la page protégée (align)"


@needs_cc
def test_no_guard(tmp_path: Path) -> None:
    path = tmp_path / "g.cl"
    path.write_text(GUARDED)
    outcomes, _, _ = testing.run(path, guard=False)
    assert outcomes == []


@needs_qemu
def test_the_protected_page_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "g.cl"
    path.write_text(GUARDED)
    outcomes, _, _ = testing.run(path, target="aarch64")
    assert [o.ok for o in outcomes] == [True, False, True], outcomes


def test_the_simulated_buffer_is_exactly_the_slice() -> None:
    from cpu_lang.sim import interp

    f = compile_ok(GUARDED).function("total")
    assert f is not None
    _, buffers = interp.setup(f, dict(f.data))
    assert [b.length for b in buffers if b.name == "a_ptr"] == [1000]


CHECKED = r"""
@bounds(check)
@data(a.len = 1024)
fn total(a: slice<u32>) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    @expect(checks_per_iter == 1)
    do {
        s += a[i]
        i += 1
    } while (i < a.len)
    return s
}

@bounds(check)
@data(a.len = 1024)
fn unchecked(a: slice<u32>) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    @expect(checks_per_iter == 0)
    while (i < a.len) {
        bounds(off) {
            s += a[i]
        }
        i += 1
    }
    return s
}

@bounds(check)
fn summed(a: slice<u32>) -> u64 {
    var s: u64 = 0
    s = sum(i in 0..a.len) a[i]
    return s
}

fn get(a: slice<u32>, i: u64) -> u32 {
    bounds(check) {
        return a[i]
    }
}

test "bornes" {
    var buf: [u32; 4]
    buf[0] = 7
    buf[1] = 0
    buf[2] = 0
    buf[3] = 0
    var a: slice<u32> = buf[..]
    assert(get(a, 0) == 7)
    assert(summed(a) == 7)
    assert(get(a, 4) == 0)
}
"""


def test_a_check_is_cmp_and_jae_to_a_trap() -> None:
    program = compile_ok(CHECKED)
    total, unchecked = program.function("total"), program.function("unchecked")
    assert total is not None and unchecked is not None
    text = _asm(total)
    assert "cmp rcx, rsi\njae .Ltotal_cold" in text and "ud2" in text, text
    assert "ud2" not in _asm(unchecked) and "_cold" not in _asm(unchecked)


def test_checks_per_iter() -> None:
    program = compile_ok(CHECKED)
    for name, count in (("total", 1.0), ("unchecked", 0.0)):
        f = program.function(name)
        assert f is not None
        report = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
        assert not report.failed, (name, count)  # @expect(checks_per_iter == count)


@needs_cc
def test_the_trap_says_where_and_with_what(tmp_path: Path) -> None:
    path = tmp_path / "b.cl"
    path.write_text(CHECKED)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    by_name = {o.name: o for o in outcomes}
    bad = by_name["bornes"]
    assert not bad.ok and bad.detail == "ligne 39 : indice 4 hors de la tranche (longueur 4), bounds(check)", bad
    assert by_name["@data total"].ok and by_name["@data unchecked"].ok


@needs_qemu
def test_the_trap_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "b.cl"
    path.write_text(CHECKED)
    outcomes, _, _ = testing.run(path, target="aarch64")
    assert {o.name: o.ok for o in outcomes} == {"bornes": False, "@data total": True, "@data unchecked": True}
    assert "indice 4" in outcomes[0].detail


def test_aarch64_traps_with_brk() -> None:
    program, diags = sema.analyze(parser.parse(CHECKED.split("test ", maxsplit=1)[0]), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert "brk #1" in aarch64.generate(program).split("get:")[1]


def test_bounds_errors() -> None:
    head = "@bounds(check)\nfn f(a: slice<u8>, n: u64) -> u64 {\n    var i: u64 = 0\n"
    loop = head + "    while (a[i] != 0) {\n        i += 1\n    }\n    return i\n}\n"
    assert "condition d'une boucle" in _error(loop)
    both = head + "    if (i < n && a[i] == 0) { i = 1 }\n    return i\n}\n"
    assert "condition composée" in _error(both)
    generated = head + "    i = sum(j in 0..n) a[j * 2]\n    return i\n}\n"
    assert "boucle générée" in _error(generated)
    assert "check (chaque a[i]" in _error("@bounds(on)\nfn f() {\n}\n")


RULES = r"""
@bounds(check)
@data(a.len = 1024, n = 1000)
fn r1(a: slice<u32>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    @expect(checks_per_iter == 0)
    while (i < a.len) {
        s += a[i]
        i += 1
    }
    return s
}

@bounds(check)
@data(a.len = 1024, n = 1000)
fn r2(a: slice<u32>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    @expect(checks_per_iter == 0)
    while (i < n) {
        s += a[i] + a[i + 1]
        i += 1
    }
    return s
}

@bounds(check)
@data(a.len = 1024, n = 1000)
fn kept(a: slice<u32>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    @expect(checks_per_iter == 1)
    while (i < n) {
        s += a[i * 2]
        i += 1
    }
    return s
}

@bounds(check)
@data(a.len = 1024)
fn written(a: slice<u32>) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    @expect(checks_per_iter == 1)
    while (i < a.len) {
        i += 1
        s += a[i]
    }
    return s
}

@bounds(check)
fn shifted(a: slice<u32>, n: u64) -> u64 {
    var s: u64 = 0
    s = sum(i in 0..n) a[i + 2]
    return s
}

@bounds(check)
fn r3() -> u8 {
    var t: slice<u8> = "abc"
    return t[2]
}

test "r2" {
    var buf: [u32; 4]
    var k: u64 = 0
    while (k < 4) {
        buf[k] = 1
        k += 1
    }
    assert(r2(buf[..], 3) == 6)
    assert(r2(buf[..], 0) == 0)
    assert(shifted(buf[..], 2) == 2)
    assert(r2(buf[..], 4) == 0)
}
"""


def _sites(name: str) -> list[str]:
    f = compile_ok(RULES).function(name)
    assert f is not None
    return [what.split(" :")[0] for _, _, what in f.sites]


def test_the_rules_per_site() -> None:
    assert _sites("r1") == ["R1"]
    assert _sites("r2") == ["R2", "R2"]
    assert _sites("kept") == ["gardée"]
    assert _sites("written") == ["gardée"]
    assert _sites("shifted") == ["R2"]
    assert _sites("r3") == ["R3"]
    f = compile_ok(RULES).function("written")
    assert f is not None and f.sites[0][2] == "gardée : après l'écriture de i dans le tour"


def test_no_check_per_iteration_with_r1_r2() -> None:
    program = compile_ok(RULES)
    for name in ("r1", "r2", "kept", "written"):
        f = program.function(name)
        assert f is not None
        report = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
        assert not report.failed, name  # @expect(checks_per_iter == ...)
        assert report.checks and report.checks[0].startswith("a[i"), report.checks
    r2 = _asm(program.function("r2"))
    assert r2.count("ud2") == 1 and "cmp r8, rsi" in r2  # n + 1 <= a_len, once, before the loop
    assert "ud2" not in _asm(program.function("r3"))


@needs_cc
def test_the_hoisted_test_traps(tmp_path: Path) -> None:
    path = tmp_path / "r.cl"
    path.write_text(RULES)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    by_name = {o.name: o for o in outcomes}
    assert by_name["r2"].detail == "ligne 20 : indice 4 hors de la tranche (longueur 4), bounds(check)"
    assert by_name["@data r1"].ok and by_name["@data r2"].ok
    assert "indice 1024" in by_name["@data kept"].detail  # a[i * 2] with n = 1000: really past the end


def test_r3_out_of_bounds_at_compile_time() -> None:
    src = '@bounds(check)\nfn f() -> u8 {\n    var t: slice<u8> = "abc"\n    return t[3]\n}\n'
    assert "t.len vaut 3" in _error(src)


SUBSLICES = """@bounds(check)
fn cut(a: slice<u64>, k: u64, n: u64) -> slice<u64> {
    return a[k..k + n]
}

@bounds(check)
fn rest(a: slice<u64>, k: u64) -> slice<u64> {
    if (k <= a.len) {
        return a[k..]
    }
    return a[..0]
}

@bounds(check)
fn head(n: u64, a: slice<u64, n>, k: { k <= n }) -> slice<u64> {
    return a[..k]
}

fn loose(a: slice<u64>, k: u64, n: u64) -> slice<u64> {
    return a[k..k + n]
}
"""


def test_a_subslice_is_tested_under_bounds_check() -> None:
    """#696: a[lo..hi] under bounds(check), hi <= a.len then lo <= hi (an hi that wrapped is below lo)."""
    module = parser.parse(SUBSLICES)
    sites = {f.name: [w for _, _, w in f.sites] for f in module.functions}
    assert sites["cut"] == ["sous-tranche : k + n <= a.len testé, k <= k + n testé"], sites
    assert sites["rest"] == ["sous-tranche : k <= a.len prouvé (k <= a.len)"], sites
    assert sites["head"] == ["sous-tranche : k <= n prouvé (k <= n)"], sites
    text = codegen.generate(compile_ok(SUBSLICES), "t.cl")
    traps = {
        name: [x.split("#")[0].strip() for x in text.split(f"\n{name}:")[1].split(".size")[0].splitlines()].count("ud2")
        for name in ("cut", "rest", "head", "loose")
    }
    assert traps == {"cut": 2, "rest": 0, "head": 0, "loose": 0}, traps


def test_a_subslice_of_an_array_out_of_bounds_at_compile_time() -> None:
    src = "@bounds(check)\nfn f() -> u64 {\n    var a: [u64; 4]\n    var t: slice<u64> = a[1..5]\n    return t.len\n}\n"
    assert "5 <= 4 est faux" in _error(src)


@needs_cc
def test_a_subslice_past_the_end_traps(tmp_path: Path) -> None:
    path = tmp_path / "s.cl"
    path.write_text(
        SUBSLICES
        + """
test "sous-tranches" {
    var a: [u64; 8]
    var x: slice<u64> = cut(a[..], 2, 6)
    assert(x.len == 6)
    var y: slice<u64> = rest(a[..], 9)
    assert(y.len == 0)
    var z: slice<u64> = cut(a[..], 4, 6)
    assert(z.len == 6)
}
"""
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 1 and not outcomes[0].ok, outcomes
    assert "indice 10 hors de la tranche (longueur 8)" in outcomes[0].detail, outcomes[0].detail


def test_an_access_in_a_condition_is_proven_by_what_comes_before() -> None:
    """R6 (#696): `while (i < n && a[i] != x)` reads a[i] once i < n holds; the body knows i < n too."""
    source = """@bounds(check)
fn scan(a: slice<u64>, x: u64) -> u64 {
    var i: u64 = 0
    var s: u64 = 0
    while (i < a.len && a[i] != x) {
        s += a[i]
        i += 1
    }
    if (i < a.len && a[i] == x) {
        return s
    }
    return 0
}
"""
    f = parser.parse(source).functions[0]
    said = [w for _, _, w in f.sites]
    assert said.count("R6 : i < a.len prouvé (i < a.len), aucune vérification") == 2
    assert not any("gardée" in w for w in said), said


SLOW_FIND = """@bounds(check)
fn slow_find(s: slice<u8>, what: slice<u8>) -> u64 {
    var i: u64 = 0
    while (i + what.len <= s.len) {
        var j: u64 = 0
        while (j < what.len && s[i + j] == what[j]) {
            j += 1
        }
        if (j == what.len) {
            return i
        }
        STEP
    }
    return s.len
}
"""


def test_a_counted_loop_makes_a_sum_a_fact() -> None:
    """#696: `while (i + w <= n)`, i += 1 once a turn, w and n lengths: i + w cannot wrap, the test
    is a fact, and `s[i + j]` with `j < w` is proven (R6)."""
    f = parser.parse(SLOW_FIND.replace("STEP", "i += 1")).functions[0]
    said = [w for _, _, w in f.sites]
    assert sum(w.startswith("R6 : ") for w in said) == 2, said


def test_a_counter_written_twice_is_not_counted() -> None:
    """i written twice a turn: no bound on i, i + w may wrap, s[i + j] stays refused."""
    with pytest.raises(parser.ParseError, match="dans la condition d'une boucle"):
        parser.parse(SLOW_FIND.replace("STEP", "i += 1\n        i += what.len"))


def test_a_nonzero_test_is_at_least_one() -> None:
    """`if (n == 0) { return }` leaves n >= 1 (unsigned): s[n - 1] once n <= s.len."""
    source = """@bounds(check)
fn last(s: slice<u8>, n: u64) -> u8 {
    if (n == 0) {
        return 0
    }
    if (n > s.len) {
        return 0
    }
    return s[n - 1]
}
"""
    said = [w for _, _, w in parser.parse(source).functions[0].sites]
    assert any(w.startswith("R5 : n - 1 < s.len prouvé") for w in said), said


COMPARE = """@bounds(check)
fn compare(a: slice<u64>, b: slice<u64>, n: u64 { n <= a.len && n <= b.len }) -> i64 {
    var i: u64 = 0
    while (i < n && a[i] == b[i]) {
        STEP
    }
    if (i == n) {
        return 0
    }
    if (a[i] < b[i]) {
        return -1
    }
    return 1
}
"""


def test_after_the_loop_i_is_at_most_n() -> None:
    """#696: `while (i < n && ...) { i += 1 }` leaves i <= n; `if (i == n) { return }` then i < n,
    and a[i] after it is proven."""
    said = [w for _, _, w in parser.parse(COMPARE.replace("STEP", "i += 1")).functions[0].sites]
    assert not any("gardée" in w for w in said), said


@pytest.mark.parametrize("step", ["i += 2", "i += 1\n        i += 1"], ids=["two", "twice"])
def test_no_exit_fact_without_a_step_of_one(step: str) -> None:
    source = COMPARE.replace("STEP", step)
    said = [w for _, _, w in parser.parse(source).functions[0].sites]
    assert any("gardée : hors d’une boucle" in w for w in said), said


VECTOR = """@bounds(check)
fn first8(s: slice<f32>) -> f32 {
    var v: f32x8 = s[0]
    return hsum(v)
}

@bounds(check)
fn put8(s: slice<f32>, v: f32x8) {
    s[1] = v
}

@bounds(check)
fn all8(s: slice<f32>, n: u64 { n <= s.len }) -> f32 {
    var i: u64 = 0
    var t: f32x8 = 0.0
    while (i + 8 <= n) {
        var v: f32x8 = s[i]
        t = t + v
        i += 8
    }
    return hsum(t)
}
"""


def test_a_vector_access_is_checked_on_its_last_lane() -> None:
    """#710: `var v: f32x8 = s[0]` reads s[0..8]: tested (or proven) on s[7], not s[0]."""
    m = parser.parse(VECTOR)
    said = {f.name: [(e, w) for _, e, w in f.sites] for f in m.functions}
    assert said["first8"] == [("s[7]", "gardée : hors d’une boucle sur la tranche")]
    assert said["put8"] == [("s[8]", "gardée : hors d’une boucle sur la tranche")]
    assert said["all8"][0][0] == "s[i + 7]" and said["all8"][0][1].startswith("R5 : i + 7 < s.len prouvé"), said


def test_a_vector_read_past_the_end_traps() -> None:
    """3 elements, 8 lanes read: the bounds test traps before the load."""
    source = VECTOR + "\nfn main() -> i32 {\n    var a: [f32; 3]\n    var x: f32 = first8(a[..])\n    return 0\n}\n"
    asm = codegen.generate(compile_ok(source), "t.cl")
    body = asm[asm.index("first8:") :]
    assert "cmp rsi, 7" in body[: body.index("vmovups")]


def test_a_sum_obligation_is_tested_without_wrap() -> None:
    """#696: `k + n <= a.len` not proven under bounds(check): tested as n <= a.len, then
    k <= a.len - n (k + n could wrap and pass)."""
    source = """fn same(p: ptr<u8> { p.len >= n }, n: u64) -> u8 {
    return p[n - 1]
}

@bounds(check)
fn at(a: slice<u8>, k: u64, n: u64) -> u8 {
    return same(&a.ptr[k], n)
}

fn main() -> i32 {
    var b: [u8; 4]
    b[3] = 9
    return i32(at(b[..], 3, 1))
}
"""
    f = next(f for f in parser.parse(source).functions if f.name == "at")
    assert ("same(&a.ptr[k], n)", "obligation k + n <= a.len : testée avant l'appel") in [(e, w) for _, e, w in f.sites]
    asm = codegen.generate(compile_ok(source), "t.cl")
    body = asm[asm.index("\nat:") : asm.index("\nmain:")]
    assert "sub" in body and body.count("cmp") >= 2, body


PARTITION = """fn part(a: ptr<u64> { a.len >= n }, n: u64) -> u64 {
    var pivot: u64 = a[0]
    var edge: u64 = 1
    var i: u64 = 1
    while (i < n) {
        var x: u64 = a[i]
        var y: u64 = a[edge]
        a[edge] = x
        a[i] = y
        var c: bool = x < pivot
        STEP
        i += 1
    }
    edge -= 1
    return a[edge]
}
"""


def test_a_counter_that_steps_at_most_as_fast_stays_below() -> None:
    """#696: edge += 0 or 1, i += 1 a turn, edge <= i on entry: edge <= i at each test and after
    the loop; edge >= 1 too, so `edge -= 1` keeps edge - 1 < i <= n."""
    f = parser.parse(PARTITION.replace("STEP", "edge += u64(c)"), bounds_check=True).functions[0]
    assert f.sites[0][1:] == ("a.block[0]", "gardée : hors d’une boucle sur la tranche")  # n >= 1 past it
    assert not any(w.startswith("gardée") for _, _, w in f.sites[1:]), f.sites


@pytest.mark.parametrize(
    "step", ["edge += 2", "if (c) {\n            edge += 1\n        }"], ids=["faster", "in an if"]
)
def test_no_counter_invariant_otherwise(step: str) -> None:
    f = parser.parse(PARTITION.replace("STEP", step), bounds_check=True).functions[0]
    assert any(e == "a.block[edge]" and w.startswith("gardée") for _, e, w in f.sites), f.sites


def test_a_lowered_counter_stays_below_its_start() -> None:
    """#696: `if (start > 0) { start -= 1 }`, start = n / 2: start <= n (no wrap: start > 0)."""
    source = """fn hs(a: ptr<u64> { a.len >= n }, n: u64) {
    var start: u64 = n / 2
    var end: u64 = n
    while (end > 1) {
        var x: u64
        if (start > 0) {
            start -= 1
            x = a[start]
        } else {
            end -= 1
            x = a[end]
        }
        a[0] = x
    }
}
"""
    f = parser.parse(source, bounds_check=True).functions[0]
    said = {e: w for _, e, w in f.sites}
    assert said["a.block[start]"].startswith("R5") and said["a.block[end]"].startswith("R5"), f.sites


def test_past_a_tested_access_its_index_is_below() -> None:
    """#696: a[k] tested (bounds(check)): k < a.len for what follows, until k is written."""
    source = """@bounds(check)
fn two(a: slice<u64>, k: u64) -> u64 {
    var x: u64 = a[k]
    return x + a[k]
}
"""
    sites = [w for _, _, w in parser.parse(source).functions[0].sites]
    assert sites[0].startswith("gardée") and sites[1].startswith("R5"), sites
