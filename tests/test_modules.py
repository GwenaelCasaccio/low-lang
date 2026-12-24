from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import parser, testing
from cpu_lang.cli import app
from cpu_lang.ir import Level
from cpu_lang.sema import analyze
from cpu_lang.target import TARGETS

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SOMME = """fn somme(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var x: u64 = a[i]
        s += x
    }
    return s
}
"""


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    return tmp_path


def test_import_merges_functions_and_marks_their_module(tmp_path: Path) -> None:
    base = _tree(tmp_path, {"outils/somme.cl": SOMME})
    src = "import outils.somme\nglobal t: [u64; 4] = [1, 2, 3, 4]\nfn f() -> u64 {\n    return somme(t, 4)\n}\n"
    program, diags = analyze(parser.parse(src, base=base))
    assert not [d for d in diags if d.level is Level.ERROR]
    by_name = {f.name: f for f in program.functions}
    assert by_name["somme"].module == "outils.somme"
    assert by_name["f"].module is None


def test_the_same_module_twice_is_merged_once(tmp_path: Path) -> None:
    base = _tree(tmp_path, {"s.cl": SOMME, "b.cl": "import s\nfn b() {\n}\n"})
    module = parser.parse("import s\nimport b\nfn f() {\n}\n", base=base)
    assert [f.name for f in module.functions].count("somme") == 1


def test_the_same_extern_in_two_modules_is_one_symbol(tmp_path: Path) -> None:
    """The same C signature, declared on other lines and under other parameter names (#756)."""
    base = _tree(tmp_path, {"c.cl": "// libc\n\nextern fn labs(v: i64) -> i64\n"})
    module = parser.parse("import c\nextern fn labs(x: i64) -> i64\nfn f() {\n}\n", base=base)
    assert [f.name for f in module.externs] == ["labs"]


VARIANTS = """fn width() -> u64 for x86_64 {
    return 32
}

fn width() -> u64 for aarch64 {
    return 16
}
"""


def test_both_variants_of_a_module_reached_twice_are_kept(tmp_path: Path) -> None:
    """A module with an x86_64 and an aarch64 variant of a function (std.mem's copy_u8), reached
    by two imports: the second variant is not the first one met again."""
    base = _tree(tmp_path, {"w.cl": VARIANTS, "b.cl": "import w\nfn b() {\n}\n"})
    module = parser.parse("import w\nimport b\nfn f() {\n}\n", base=base, expand=False)
    assert sorted(f.only for f in module.functions if f.name == "width") == [("aarch64",), ("x86_64",)]


@pytest.mark.parametrize(
    ("files", "src", "message"),
    [
        ({}, "import nulle.part\n", "module introuvable (nulle/part.cl)"),
        ({"bad.cl": "fn g() -> u64 {\n    return y\n}\n"}, "import bad\n", "bad.cl:2: nom inconnu 'y'"),
        ({"s.cl": SOMME}, "import s\nfn somme() {\n}\n", "la fonction 'somme' est déjà défini(e)"),
        ({"c1.cl": "import c2\n", "c2.cl": "import c1\n"}, "import c1\n", "import circulaire"),
        (
            {"c.cl": "extern fn labs(x: i64) -> i64\n"},
            "import c\nextern fn labs(x: i32) -> i64\n",
            "l'extern 'labs' est déjà défini(e)",
        ),
    ],
)
def test_import_errors(tmp_path: Path, files: dict[str, str], src: str, message: str) -> None:
    base = _tree(tmp_path, files)
    with pytest.raises(parser.ParseError) as info:
        parser.parse(src, base=base)
    assert message in info.value.message
    assert info.value.line == 1


ALIASED = """import std.reduce as r
import std.libc as mem

global F: [f32; 4] = [1.0, 2.0, 3.0, 4.0]

fn sum_f32(a: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 100.0
    return s
}

test "espaces de noms" {
    assert(sum_f32(F, 4) == 100.0)
    assert(r.sum_f32(F, 4) == 10.0)
    var p: ptr<f32> = mem.alloc_f32(16)
    p[0] = 2.5
    var m: Option<f32> = r.max_f32(p, 1)
    assert(m.Some == 2.5)
    m = r.max(f32, p, 1)
    assert(m.Some == 2.5)
    assert(r.sum(f32, F, 4) == 10.0)
    mem.free(ptr<u8>(p))
}
"""


@needs_cc
def test_import_as_keeps_names_apart(tmp_path: Path) -> None:
    """Own sum_f32 and r.sum_f32 side by side; mem.free reaches the C symbol free."""
    path = tmp_path / "ns.cl"
    path.write_text(ALIASED)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_aliased_module_renames_its_own_calls(tmp_path: Path) -> None:
    (tmp_path / "lib.cl").write_text(
        "global K: u64 = 3\n\nfn helper(x: u64) -> u64 {\n    return x + K\n}\n\n"
        "fn twice(x: u64) -> u64 {\n    var K: u64 = 1\n    var y: u64 = helper(x)\n    return y + K\n}\n"
    )
    src = "import lib\nimport lib as l\n\nfn main(x: u64) -> u64 {\n    var a: u64 = l.twice(x)\n    return a\n}\n"
    m = parser.parse(src, base=tmp_path)
    names = sorted(f.name for f in m.functions)
    assert names == ["helper", "l.helper", "l.twice", "main", "twice"]
    twice = next(f for f in m.functions if f.name == "l.twice")
    body = " ".join(map(str, twice.body))
    assert "l.helper(x)" in body and "y + K" in body  # the local K hides l.K: not renamed
    assert {g.name for g in m.globals} == {"K", "l.K"}


def test_alias_is_a_simple_name(tmp_path: Path) -> None:
    with pytest.raises(parser.ParseError, match="un nom simple après as"):
        parser.parse("import std.mem as a.b\n", base=tmp_path)


@needs_cc
def test_an_imported_module_may_have_impls(tmp_path: Path) -> None:
    """Checking the module renamed its methods in place: the importer found `u8__twice`."""
    module = (
        "interface Twice {\n    fn twice(x: Self) -> u64\n}\n"
        "impl Twice for u8 {\n    fn twice(x: u8) -> u64 {\n        return u64(x) * 2\n    }\n}\n"
        "fn both(comptime T: Twice, x: T) -> u64 {\n    return T.twice(x)\n}\n"
    )
    _tree(tmp_path, {"tw.cl": module})
    for head, call in (("import tw", "both"), ("import tw as w", "w.both")):
        path = tmp_path / "main.cl"
        path.write_text(f'{head}\ntest "t" {{\n    assert({call}(u8, 21) == 42)\n}}\n')
        outcomes, diags, _ = testing.run(path)
        assert not [d for d in diags if d.level is Level.ERROR], diags
        assert [o.ok for o in outcomes] == [True], outcomes


@needs_cc
def test_a_tag_named_by_the_tests_of_a_module_is_exported(tmp_path: Path) -> None:
    """std.mem's tests name Option.Some, its find only builds it: the tag was left out as test data."""
    path = tmp_path / "main.cl"
    path.write_text(
        "import std.mem\nglobal A: [u8; 40]\n"
        'test "t" {\n    A[9] = 4\n    var o: Option<u64> = find(u8, A, 40, 4)\n    assert(o.tag == Option.Some)\n}\n'
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


PARTS = """const TABLE: [u64; 2] = [5, 7]
const OTHER: [u64; 2] = [1, 2]
global seen: u64 = 0
fn direct(i: u64) -> u64 {
    return TABLE[i]
}
fn through(i: u64) -> u64 {
    var x: u64 = direct(i)
    return x + 1
}
fn pointed(x: u64) -> u64 {
    return x * 2
}
fn unused(i: u64) -> u64 {
    seen = i
    return OTHER[i]
}
interface Weight {
    fn weight(x: Self) -> u64
}
impl Weight for u64 {
    fn weight(x: u64) -> u64 {
        return x * 3
    }
}
fn turns(p: ptr<u64>, n: u64) -> u64 {
    comptime U = 1
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}
"""
USES = """import parts
const MINE: [u64; 2] = [3, 4]
schedule turns_mine = turns(U = 2)
fn f(i: u64) -> u64 {
    var h: fn(u64) -> u64 = &pointed
    var a: u64 = through(i)
    var b: u64 = h(a)
    return b
}
fn alone(x: u64) -> u64 {
    return x
}
test "f" {
    var x: u64 = f(1)
    assert(x == 16)
}
"""


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_only_what_the_file_reaches_is_compiled(tmp_path: Path, target: str) -> None:
    """Calls, addresses and schedules lead to imported functions, these to globals (#419)."""
    base = _tree(tmp_path, {"parts.cl": PARTS, "uses.cl": USES})
    program, diags = analyze(parser.parse(USES, base=base), target=TARGETS[target])
    assert not diags
    assert {f.name for f in program.functions} == {"f", "alone", "through", "direct", "pointed", "turns_mine"}
    assert {g.name for g in program.globals} == {"MINE", "TABLE"}
    kept, _ = analyze(parser.parse(USES, base=base), target=TARGETS[target], keep=frozenset({"unused"}))
    assert kept.function("unused") is not None
    assert {g.name for g in kept.globals} == {"MINE", "TABLE", "OTHER", "seen"}
    if shutil.which("cc") is not None:
        outcomes, _, _ = testing.run(base / "uses.cl", target=target)
        assert [o.ok for o in outcomes] == [True]


def test_sim_names_an_imported_function(tmp_path: Path) -> None:
    base = _tree(tmp_path, {"parts.cl": PARTS, "uses.cl": USES})
    res = CliRunner().invoke(app, ["sim", str(base / "uses.cl"), "-f", "turns"])
    assert res.exit_code == 0, res.output
    assert "turns" in res.output
