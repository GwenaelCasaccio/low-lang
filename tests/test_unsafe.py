"""Raw pointer operations and `unsafe` (#696, step 1): listed, a warning outside unsafe under @safety(ptr)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import codegen, parser, sema, testing, unsafes
from cpu_lang.cli import app
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.target import AARCH64, X86_64

from .conftest import EXAMPLES, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
TARGETS = [pytest.param("x86_64", marks=needs_cc), pytest.param("aarch64", marks=needs_qemu)]
EXAMPLE = EXAMPLES / "unsafe.cl"

ISSUE = """@bounds(check)
fn f(p: ptr<u64>, i: u64) -> u64 {
    var q: ptr<u64> = ptr<u64>(u64(p) + 8 * i)
    return p[i] + q[1000000]
}
"""


def _warnings(source: str) -> list[tuple[int, str]]:
    _, diags = compile_source(source)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return [(d.line, d.message) for d in diags if d.level is Level.WARNING and "hors de unsafe" in d.message]


def _raw(source: str, name: str) -> list[tuple[int, str, bool]]:
    return list(next(f for f in parser.parse(source).functions if f.name == name).raw)


def test_the_issue_example_is_listed_and_silent_by_default() -> None:
    """Without @safety(ptr), no warning: the accesses are only listed (f.raw, cpu-lang check)."""
    assert _warnings(ISSUE) == []
    assert _raw(ISSUE, "f") == [(3, "ptr<u64>(u64(p) + 8 * i)", False), (4, "p[i]", False), (4, "q[1000000]", False)]


def test_safety_ptr_warns_each_raw_operation() -> None:
    found = _warnings("@safety(ptr)\n" + ISSUE)
    assert [line for line, _ in found] == [4, 5, 5], found
    assert found[0][1].startswith("ptr<u64>(u64(p) + 8 * i) hors de unsafe : une adresse faite d'un nombre")
    assert found[1][1].startswith("p[i] hors de unsafe : un ptr<T> ne porte pas de longueur")


def test_unsafe_block_and_unsafe_fn_silence_the_warning() -> None:
    source = """@safety(ptr)
fn g(p: ptr<u64>, i: u64) -> u64 {
    var s: u64 = 0
    unsafe {
        s += p[i]
    }
    return s + p[i]
}

@unsafe
fn h(p: ptr<u64>, k: u64) -> ptr<u64> {
    return &p[k]
}
"""
    assert [line for line, _ in _warnings(source)] == [7]  # the p[i] after the block
    assert _raw(source, "g") == [(5, "p[i]", True), (7, "p[i]", False)]
    assert _raw(source, "h") == [(12, "&p[k]", True)]  # &p[k] once, not also p[k]
    f = next(f for f in parser.parse(source).functions if f.name == "g")
    assert f.unsafe_blocks == ((4, 6),)


@pytest.mark.parametrize(
    "line",
    [
        "return p[0]",  # the value p points to
        "return u64(ptr<u64>(0))",  # the null pointer
        "return u64(ptr<u8>(p))",  # the same address read otherwise
        "return a[i]",  # a slice: bounds(check) sees it
        "return u64(&p[0])",
    ],
)
def test_what_is_not_a_raw_operation(line: str) -> None:
    source = f"@safety(ptr)\nfn f(p: ptr<u64>, a: slice<u64>, i: u64) -> u64 {{\n    {line}\n}}\n"
    assert _warnings(source) == []


def test_fields_through_a_pointer_and_nested_indices() -> None:
    source = """struct P { x: u64, y: u64 }
fn f(p: ptr<P>, q: ptr<u64>, i: u64) -> u64 {
    return p[i].x + q[q[i]]
}
"""
    texts = [t for _, t, _ in _raw(source, "f")]
    assert texts == ["p[i].x", "q[q[i]]", "q[i]"], texts


def test_a_generic_instance_warns_once() -> None:
    source = """@safety(ptr)
fn get(comptime T: type, p: ptr<T>, i: u64) -> T {
    return p[i]
}

fn a(p: ptr<u64>) -> u64 {
    return get(u64, p, 1)
}

fn b(p: ptr<u32>) -> u32 {
    return get(u32, p, 2)
}
"""
    assert [line for line, _ in _warnings(source)] == [3]


def test_only_safety_ptr_is_known() -> None:
    with pytest.raises(ParseError, match=r"seulement @safety\(ptr\)"):
        parser.parse("@safety(all)\nfn f() -> u64 {\n    return 0\n}\n")


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_unsafe_changes_nothing_in_the_code(target: str) -> None:
    plain = """fn g(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}
"""
    marked = plain.replace("        s += p[i]\n", "        unsafe {\n            s += p[i]\n        }\n")
    machine = AARCH64 if target == "aarch64" else X86_64

    def code(source: str) -> list[str]:
        program, diags = sema.analyze(parser.parse(source), target=machine)
        assert not [d for d in diags if d.level is Level.ERROR], diags
        text = codegen.generate(program, "t.cl")
        return [
            x.split("#")[0].split("//")[0].strip() for x in text.splitlines() if not x.lstrip().startswith(("#", "//"))
        ]

    assert code(plain) == code(marked)


def test_check_lists_the_blocks_and_the_accesses() -> None:
    result = CliRunner().invoke(app, ["check", str(EXAMPLE)], terminal_width=200)
    assert result.exit_code == 0, result.output
    assert "total, pointeurs : 1 bloc unsafe (l. 34-36) ; 1 opération brute dans unsafe" in result.output
    assert "at, pointeurs : @unsafe ; 1 opération brute dans unsafe" in result.output
    assert "avertissement" not in result.output


@pytest.mark.parametrize("target", TARGETS)
def test_the_example_passes_without_warning(target: str) -> None:
    outcomes, diags, _ = testing.run(EXAMPLE, target=target)
    assert not diags, diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def test_a_variable_declared_in_unsafe_is_seen_after() -> None:
    """unsafe adds no block: a variable declared inside is the function's, as anywhere else."""
    source = """@safety(ptr)
fn g(p: ptr<u64>, i: u64) -> u64 {
    unsafe {
        var t: u64 = p[i]
        p[1] = t
    }
    return t + p[0]
}
"""
    assert _warnings(source) == []
    assert [line for line, _, safe in _raw(source, "g") if safe] == [4, 5]


ORIGINS = """@bounds(check)
fn at(a: slice<u64>, k: u64, i: u64) -> u64 {
    var p: ptr<u64> = &a[k]
    return p[i]
}

@bounds(check)
fn first(a: slice<u64>, n: u64) -> slice<u64> {
    var p: ptr<u64> = a.ptr
    return slice(p, n)
}

@bounds(check)
fn piece(a: slice<u64>, k: u64, n: u64) -> slice<u64> {
    return slice(&a.ptr[k], n)
}

fn moved(a: slice<u64>, k: u64) -> u64 {
    var p: ptr<u64> = &a[k]
    k += 1
    return p[1]
}

fn bare(p: ptr<u64>, n: u64) -> slice<u64> {
    var s: slice<u64> = slice(p, n)
    return p[1..n]
}
"""


def test_a_pointer_of_known_origin_is_no_raw_operation() -> None:
    """#696, step 2: p = &a[k], a a slice, p, a, k never written: p[i] is a[k + i]."""
    module = parser.parse(ORIGINS)
    raw = {f.name: [t for _, t, _ in f.raw] for f in module.functions}
    assert raw == {"at": [], "first": [], "piece": [], "moved": ["p[1]"], "bare": ["slice(p, n)", "p[1..n]"]}, raw


def test_under_bounds_check_it_is_checked_on_its_slice() -> None:
    sites = {f.name: [(t, w) for _, t, w in f.sites] for f in parser.parse(ORIGINS).functions}
    assert ("a[k + i]", "gardée : hors d’une boucle sur la tranche") in sites["at"], sites["at"]
    assert sites["first"] == [("a[..n]", "sous-tranche : n <= a.len testé")], sites["first"]
    assert sites["piece"] == [("a[k..k + n]", "sous-tranche : k + n <= a.len testé, k <= k + n testé")]
    _, diags = compile_source(ORIGINS)
    assert not [d for d in diags if d.level is Level.ERROR], diags


def test_outside_bounds_check_the_code_stays_as_written() -> None:
    plain = ORIGINS.replace("@bounds(check)\n", "")
    module = parser.parse(plain)
    assert all(not f.sites for f in module.functions)
    at = next(f for f in module.functions if f.name == "at")
    assert "p[i]" in str(at.body[-1])


CONTAGION = """@safety(ptr)

@unsafe
fn at(p: ptr<u64>, k: u64) -> ptr<u64> {
    return &p[k]
}

fn caller(p: ptr<u64>) -> u64 {
    var q: ptr<u64> = at(p, 3)
    unsafe {
        q = at(p, 4)
    }
    return q[0]
}

@trusted("n est la taille du bloc, donnée par l'appelant")
fn total(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn user(p: ptr<u64>) -> u64 {
    return total(p, 4)
}
"""


def test_a_call_to_an_unsafe_function_is_raw() -> None:
    """#696: @unsafe is catching, its caller writes the call in unsafe (or is @unsafe itself)."""
    said = "at(p, 3) hors de unsafe : at est @unsafe, rien ne le vérifie ; écris-le dans unsafe { }"
    assert _warnings(CONTAGION) == [(9, said)]
    assert _raw(CONTAGION, "caller") == [(9, "at(p, 3)", False), (11, "at(p, 4)", True)]


def test_trusted_admits_its_raw_operations_and_its_callers_need_nothing() -> None:
    assert _raw(CONTAGION, "total") == [(20, "p[i]", True)]
    assert _raw(CONTAGION, "user") == []
    f = next(f for f in parser.parse(CONTAGION).functions if f.name == "total")
    assert f.trusted == "n est la taille du bloc, donnée par l'appelant"


def test_check_shows_the_reason() -> None:
    said = unsafes.report(((20, "p[i]", True),), (), False, "la raison")
    assert said == "@trusted (« la raison ») ; 1 opération brute admise"


def test_trusted_needs_a_reason() -> None:
    with pytest.raises(ParseError, match="écris pourquoi"):
        parser.parse('@trusted("")\nfn f() -> u64 {\n    return 0\n}\n')


SIZED = """extern fn malloc(n: u64) -> ptr<u64>

@trusted("malloc(8n) : n éléments")
fn get(n: u64) -> r: ptr<u64> { r.len == n } {
    return malloc(n * 8)
}

@bounds(check)
fn inside(n: u64, i: u64) -> u64 {
    var p: ptr<u64> = get(n)
    if (i < n) {
        return p[i]
    }
    return 0
}

@bounds(check)
fn piece(n: u64, k: u64, m: u64) -> slice<u64> {
    var p: ptr<u64> = get(n)
    return slice(&p[k], m)
}
"""


def test_a_sized_result_gives_its_block_as_origin() -> None:
    """#696: -> r: ptr<T> { r.len == n } under @trusted: the caller's p comes from slice(p, n)."""
    module = parser.parse(SIZED)
    raw = {f.name: list(f.raw) for f in module.functions}
    assert raw == {"get": [], "inside": [], "piece": []}, raw
    sites = {f.name: [w for _, _, w in f.sites] for f in module.functions}
    assert sites["inside"] == ["R5 : i < p.block.len prouvé (p.block.len == n, i < n), aucune vérification"]
    assert sites["piece"] == ["sous-tranche : k + m <= p.block.len testé, k <= k + m testé"]


@pytest.mark.parametrize(
    ("head", "said"),
    [
        ("fn get(n: u64) -> r: ptr<u64> { r.len == n } {", "il faut @trusted"),
        ('@trusted("x")\nfn get(n: u64) -> r: ptr<u64> { r.len < n } {', "seulement r.len == n"),
        ('@trusted("x")\nfn get(n: u64) -> r: ptr<u64> { r.len == m } {', "m n'est ni un paramètre"),
    ],
)
def test_a_sized_result_is_admitted_only_under_trusted(head: str, said: str) -> None:
    source = f"extern fn malloc(n: u64) -> ptr<u64>\n\n{head}\n    return malloc(n * 8)\n}}\n"
    with pytest.raises(ParseError, match=said):
        parser.parse(source)


def test_alloc_or_exit_knows_its_size() -> None:
    source = """import std.alloc

@bounds(check)
fn f(h: ptr<Heap>, n: u64, i: u64) -> u64 {
    var p: ptr<u64> = alloc_or_exit(u64, h, n)
    if (i < n) {
        return p[i]
    }
    return 0
}
"""
    f = next(f for f in parser.parse(source).functions if f.name == "f")
    assert f.raw == ()
    assert [w for _, _, w in f.sites] == ["R5 : i < p.block.len prouvé (p.block.len == n, i < n), aucune vérification"]


EXTERNS = """@trusted("xmalloc ne rend jamais nul : il s'arrête avant")
extern fn xmalloc(n: u64) -> r: ptr<u64> { r.len == n }

@trusted("read(2) rend au plus n")
extern fn c_read(fd: i32, buf: ptr<u8>, n: u64) -> r: u64 { r <= n }

extern fn c_get(a: slice<f32>, i: { i < a.len }) -> f32

@bounds(check)
fn block(n: u64, i: u64) -> u64 {
    var p: ptr<u64> = xmalloc(n)
    if (i < n) {
        return p[i]
    }
    return 0
}

@bounds(check)
fn last(a: slice<u8>, buf: ptr<u8>) -> u8 {
    var got: u64 = c_read(0, buf, a.len)
    if (got > 0) {
        return a[got - 1]
    }
    return 0
}

fn pick(a: slice<f32>, i: u64) -> f32 {
    if (i < a.len) {
        return c_get(a, i)
    }
    return 0.0
}
"""


def test_an_extern_contract_is_admitted_under_trusted() -> None:
    """#696: the postconditions of an extern are admitted under @trusted, its preconditions proven here."""
    sites = {f.name: [w for _, _, w in f.sites] for f in parser.parse(EXTERNS).functions}
    assert sites["block"] == ["R5 : i < p.block.len prouvé (p.block.len == n, i < n), aucune vérification"]
    assert sites["last"] == ["R5 : got - 1 < a.len prouvé (got <= a.len, got > 0), aucune vérification"]
    assert sites["pick"] == ["obligation i < a.len : prouvée (i < a.len)"]


@pytest.mark.parametrize(
    ("decl", "said"),
    [
        ("extern fn c_f(n: u64) -> r: { r < n }", "ou @trusted"),
        ('@trusted("x")\nextern fn c_f(n: u64) -> r: ptr<u8> { r.len < n }', "seulement r.len == n"),
        ('@trusted("x")\nextern fn c_f(n: u64) -> r: i64 { r < n }', "entier non signé"),
    ],
)
def test_an_extern_contract_needs_trusted_and_a_known_form(decl: str, said: str) -> None:
    with pytest.raises(ParseError, match=said):
        parser.parse(decl + "\n")


MAPPED = """import std.alloc

@bounds(check)
fn fill(n: u64) -> u64 {
    var p: ptr<u8> = map_or_exit(n)
    for (var i: u64 = 0; i < n; i += 1) {
        p[i] = u8(i)
    }
    var s: u64 = u64(p[n - 1])
    unmap(p, n)
    return s
}

test "map_or_exit" {
    assert(fill(100) == 99)
}
"""


def test_map_or_exit_gives_a_block_of_n_bytes() -> None:
    f = next(f for f in parser.parse(MAPPED).functions if f.name == "fill")
    assert [w for _, _, w in f.sites] == [
        "R5 : i < p.block.len prouvé (p.block.len == n, i < n), aucune vérification",
        "gardée : hors d’une boucle sur la tranche",  # p[n - 1]: n may be 0
    ]


@pytest.mark.parametrize("target", TARGETS)
def test_map_or_exit_runs(target: str, tmp_path: Path) -> None:
    path = tmp_path / "m.cl"
    path.write_text(MAPPED)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


ONE_LINE = """@safety(ptr)
fn f(p: ptr<u64>, a: u64, i: u64) -> (u64, u64) {
    unsafe { p[i] = 3 }
    unsafe { var q: ptr<u64> = ptr<u64>(a) }
    unsafe { touch(ptr<u64>(a)) }
    if (i > 9) {
        unsafe { return q[i] }
    }
    unsafe { return (q[i], p[i]) }
}

fn touch(p: ptr<u64>) {
}
"""


def test_an_unsafe_statement_fits_on_its_line() -> None:
    """#696, step 3: `unsafe { stmt }` keeps the line count, so the std moves to unsafe without moving a line."""
    f = next(f for f in parser.parse(ONE_LINE).functions if f.name == "f")
    assert f.unsafe_blocks == ((3, 3), (4, 4), (5, 5), (7, 7), (9, 9))
    assert [line for line, _, safe in f.raw if not safe] == []
    assert len(f.raw) == 6


def test_the_std_modules_under_safety_have_no_raw_operation_left() -> None:
    """A std module that declares @safety(ptr) writes each raw operation in unsafe (#696, step 3)."""
    lib = Path(parser.__file__).parent / "lib" / "std"
    migrated = [p for p in sorted(lib.glob("*.cl")) if "\n@safety(ptr)\n" in p.read_text()]
    assert {p.stem for p in migrated} >= {"rand", "arena", "task", "file"}
    for path in migrated:
        text = path.read_text()
        testing_ = text.replace("const CL_TESTING = 0 ", "const CL_TESTING = 1 ")  # the test binary's branches
        for head, body in (("", text), ("target aarch64\n", text), ("", testing_), ("target aarch64\n", testing_)):
            module = parser.parse(head + body, base=path.parent)  # each variant (fn ... for aarch64) too
            own = [f for f in module.functions if f.module is None]
            left = [(f.name, line, text) for f in own for line, text, safe in f.raw if not safe]
            assert left == [], (path.name, head)


def test_an_unsafe_expression_fits_in_a_condition() -> None:
    """`while (unsafe { s[n] } != 0)`: a raw operation in a condition, on its line (#696, step 3)."""
    source = "@safety(ptr)\nfn f(s: ptr<u8>) -> u64 {\n    var n: u64 = 0\n    while (unsafe { s[n] } != 0) {\n"
    source += "        n += 1\n    }\n    return n\n}\n"
    f = parser.parse(source).functions[0]
    assert f.unsafe_blocks == ((4, 4),)
    assert [(line, safe) for line, _, safe in f.raw] == [(4, True)]


def test_a_copy_and_a_condition_fit_in_unsafe() -> None:
    """`@copy` then `unsafe { p[i] = x }`, and `unsafe { ok = p[i] == 1 }`: still one line each (#696, step 3)."""
    source = """struct P {
    a: u64
    b: u64
}

@safety(ptr)
fn f(p: ptr<P>, x: P, i: u64, c: ptr<u64>) -> bool {
    @copy
    unsafe { p[i] = x }
    var ok: bool = 0
    unsafe { ok = c[1] == 1 }
    return ok
}
"""
    f = next(f for f in parser.parse(source).functions if f.name == "f")
    assert f.unsafe_blocks == ((9, 9), (11, 11))
    assert [(line, safe) for line, _, safe in f.raw] == [(9, True), (11, True)]


@pytest.mark.parametrize("example", sorted(p.name for p in EXAMPLES.glob("*.cl")))
def test_no_std_generic_left_outside_unsafe(example: str) -> None:
    """The instances of the std's generics, made by the examples, write their raw operations in unsafe
    too (#696, step 3): the std's own tests do not make every instance (rc<T> in rc_biased.cl)."""
    path = EXAMPLES / example
    for head in ("", "target aarch64\n"):
        try:
            module = parser.parse(head + path.read_text(), base=path.parent)
        except ParseError:
            continue  # an x86-only example, read for aarch64
        left = sorted({(f.module, line, text) for line, text, f in unsafes.warnings(module) if f.module})
        assert left == [], (example, head)


def test_any_statement_fits_in_a_one_line_unsafe() -> None:
    """`unsafe { stmt }` on its line is read before the grammar: a reduction, a tail call fit too (#696)."""
    source = """@safety(ptr)
fn f(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    unsafe { s = sum(i in 0..n) p[i] }  // une réduction
    return s
}
"""
    f = parser.parse(source).functions[0]
    assert f.unsafe_blocks == ((4, 4),)
    assert f.raw and all(safe for _, _, safe in f.raw)


CONTRACT = """@bounds(check)
fn total(p: ptr<u64> { p.len >= n }, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

@bounds(check)
fn from(a: slice<u64>, k: u64) -> u64 {
    if (k <= a.len) {
        var q: ptr<u64> = &a[k]
        return total(q, a.len - k)
    }
    return 0
}

@bounds(check)
fn some(a: slice<u64>, m: u64) -> u64 {
    return total(a.ptr, m)
}

@bounds(check)
fn twice(p: ptr<u64> { p.len >= n }, n: u64) -> u64 {
    return total(p, n) + total(p, n)
}

fn raw(p: ptr<u64>, n: u64) -> u64 {
    return total(p, n)
}

test "contrat" {
    var a: [u64; 4]
    a[0] = 1
    a[1] = 2
    a[2] = 3
    a[3] = 4
    assert(from(a[..], 1) == 9)
    assert(some(a[..], 4) == 10)
    assert(twice(&a[0], 4) == 20)
}
"""


def test_a_pointer_parameter_with_a_length_is_proven() -> None:
    """#696: p: ptr<T> { p.len >= n } is a slice of n elements in the function, each caller proves it."""
    functions = {f.name: f for f in parser.parse(CONTRACT).functions}
    sites = {name: [w for _, _, w in f.sites] for name, f in functions.items()}
    assert sites["total"] == ["R5 : i < p.block.len prouvé (p.block.len == n, i < n), aucune vérification"]
    assert any(w.startswith("obligation k + a.len - k <= a.len : prouvée (k <= a.len") for w in sites["from"])
    assert "obligation m <= a.len : testée avant l'appel" in sites["some"]
    assert sites["twice"] == ["obligation n <= p.block.len : prouvée (p.block.len == n)"] * 2
    assert all(not f.raw for name, f in functions.items() if name != "raw")
    assert functions["raw"].raw == ((30, "total(p, n)", False),)  # p of unknown origin: nothing proves it


@pytest.mark.parametrize("target", TARGETS)
def test_a_pointer_parameter_with_a_length_runs(target: str, tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(CONTRACT)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


@pytest.mark.parametrize(
    ("param", "said"),
    [
        ("p: ptr<u64> { p.len > n }", "seulement p.len >= n"),
        ("p: ptr<u64> { p.len >= m }", "m n'est pas un paramètre entier"),
    ],
)
def test_a_pointer_contract_has_one_form(param: str, said: str) -> None:
    source = f"fn f({param}, n: u64) -> u64 {{\n    return n\n}}\n"
    with pytest.raises(Exception, match=said):
        sema.front(parser.parse(source))


PROVE = """fn sum(a: slice<u64>) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < a.len; i += 1) {
        s += a[i]
    }
    return s
}

fn first(a: slice<u64>) -> u64 {
    return a[0]
}

fn scan(a: slice<u64>, x: u64) -> u64 {
    var i: u64 = 0
    while (i < a.len && a[i] != x) {
        i += 1
    }
    return i
}

fn hope(a: slice<u64>, x: u64) -> u64 {
    var i: u64 = 0
    while (a[i] != x) {
        i += 1
    }
    return i
}
"""


def test_check_prove_counts_what_bounds_check_proves(tmp_path: Path) -> None:
    """`cpu-lang check --prove` (#696): every function under bounds(check), without changing the code: what
    is proven, what would be tested, what bounds(check) refuses (set aside, its reason said)."""
    path = tmp_path / "p.cl"
    path.write_text(PROVE)
    result = CliRunner().invoke(app, ["check", "--prove", str(path)], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    assert "sum : 1 prouvé(s), 0 testé(s), 0 opération(s) brute(s)" in result.output
    assert "first : 0 prouvé(s), 1 testé(s)" in result.output
    assert "scan : 1 prouvé(s), 0 testé(s)" in result.output  # R6: a[i] once i < a.len holds
    assert "hope : pas sous bounds(check), bounds(check) : a[i] dans la condition d'une boucle" in result.output
    assert "prouvés : 2 sur 3 (66 %) ; testés : 1 ; opérations brutes : 0 ; 1 fonction(s) à part" in result.output


def test_a_widening_pointer_cast_is_raw() -> None:
    """#696: `ptr<u64>(p)`, p a ptr<u8>: q[0] reads 8 bytes where p points to 1. A cast to the same
    size (f32 as i32) or to bytes reads no more: not raw."""
    source = """fn casts(p: ptr<u8>, f: ptr<f32>, w: ptr<u64>) -> u64 {
    var q: ptr<u64> = ptr<u64>(p)
    var i: ptr<i32> = ptr<i32>(f)
    var b: ptr<u8> = ptr<u8>(w)
    var h: ptr<u32> = ptr<u32>(w)
    return q[0] + u64(i[0]) + u64(b[0]) + u64(h[0])
}
"""
    assert [(line, t) for line, t, _ in _raw(source, "casts")] == [(2, "ptr<u64>(p)")]


PT_CAST = """struct Pt {
    x: u32
    y: u32
}

struct Big {
    a: u64
    b: u64
}

@safety(ptr)
fn pts(a: ptr<u64>, i: u64) -> u32 {
    var s: ptr<Pt> = ptr<Pt>(a)
    return s[i].y
}

@safety(ptr)
fn bigs(a: ptr<u64>) -> u64 {
    unsafe {
        var b: ptr<Big> = ptr<Big>(a)
        return b[0].b
    }
}

test "a ptr<Pt> over u64 words" {
    var w: [u64; 2]
    w[0] = 0x0000000700000003
    w[1] = 0x0000000900000005
    assert(pts(&w[0], 1) == 9)
    assert(bigs(&w[0]) == 0x0000000900000005)
}
"""

OTHER_PT = """struct Pt {
    x: u64
    y: u64
    z: u64
}

fn f(p: ptr<Pt>) -> u64 {
    return p[0].z
}
"""


def test_a_struct_cast_is_sized_by_its_own_module() -> None:
    """#930: ptr<Pt>(a), a a ptr<u64>, Pt of 8 bytes: the same size, not raw; ptr<Big>(a), Big of
    16 bytes: raw. The sizes are the module's, whatever the process laid out before (a Pt of 24
    bytes compiled in between; a new process knew no struct at all)."""
    first = _raw(PT_CAST, "pts"), _raw(PT_CAST, "bigs")
    compile_source(OTHER_PT)
    assert (_raw(PT_CAST, "pts"), _raw(PT_CAST, "bigs")) == first
    assert first == ([(14, "s[i].y", False)], [(20, "ptr<Big>(a)", True)])


@pytest.mark.parametrize("target", TARGETS)
def test_a_cast_to_a_struct_of_the_same_size_warns_nowhere(tmp_path: Path, target: str) -> None:
    """#930: under @safety(ptr), ptr<Pt>(a) reads no more than a points to: no warning for it, on
    both targets, after another Pt was compiled in the same process."""
    compile_source(OTHER_PT)
    path = tmp_path / "pts.cl"
    path.write_text(PT_CAST)
    outcomes, diags, _ = testing.run(path, target=target)
    assert [d.message for d in diags if "ptr<Pt>(a)" in d.message] == []
    assert outcomes and all(o.ok for o in outcomes), outcomes
