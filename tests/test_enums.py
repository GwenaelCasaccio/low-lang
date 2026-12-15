"""enum and tagged unions: constants, types, exhaustive matches, layout, variant reads."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import exprs, parser, testing
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SRC = """
enum Op: u8 { Push, Add, Mul, Jump = 7, Halt }

union Value {
    Int: i64
    Real: f64
    Text: ptr<u8>
}

struct Instr {
    op: Op
    arg: u32
}

fn step(code: ptr<Instr>, pc: u64) -> u64 {
    var r: u64 = 0
    match assume (code[pc].op) {
        Op.Push => { r = 1 }
        Op.Add, Op.Mul => { r = 2 }
        Op.Jump => { r = 3 }
        Op.Halt => { r = 4 }
    }
    return r
}

fn name(op: Op) -> u64 {
    var r: u64 = 0
    match (op) {
        Op.Push => { r = 10 }
        Op.Add => { r = 11 }
        else => { r = 99 }
    }
    return r
}

fn as_real(v: ptr<Value>, i: u64) -> f64 {
    var x: f64 = 0.0
    match (v[i].tag) {
        Value.Int => { x = f64(v[i].Int) }
        Value.Real => { x = v[i].Real }
        Value.Text => { x = -1.0 }
    }
    return x
}

global CODE: [Instr; 4]
global VALS: [Value; 3]

test "enum et union" {
    CODE[0].op = Op.Push
    CODE[1].op = Op.Mul
    CODE[2].op = Op.Halt
    CODE[3].op = Op.Jump
    assert(step(CODE, 0) == 1)
    assert(step(CODE, 1) == 2)
    assert(step(CODE, 2) == 4)
    assert(step(CODE, 3) == 3)
    assert(name(Op.Add) == 11)
    assert(name(Op.Halt) == 99)
    VALS[0].tag = Value.Int
    VALS[0].Int = -5
    VALS[1].tag = Value.Real
    VALS[1].Real = 2.5
    VALS[2].tag = Value.Text
    assert(as_real(VALS, 0) == -5.0)
    assert(as_real(VALS, 1) == 2.5)
    assert(as_real(VALS, 2) == -1.0)
}
"""

LOCAL = """
union Num {
    I: i64
    F: f64
}

fn twice(k: u64) -> i64 {
    var n: Num
    n.tag = Num.I
    n.I = i64(k)
    var r: i64 = 0
    match (n.tag) {
        Num.I => { r = n.I * 2 }
        Num.F => { r = -1 }
    }
    return r
}

enum Color { Red, Green, Blue }

fn next(c: Color) -> Color {
    var n: Color = Color.Red
    match assume (c) {
        Color.Red => { n = Color.Green }
        Color.Green => { n = Color.Blue }
        Color.Blue => { n = Color.Red }
    }
    return n
}

test "union locale" {
    assert(twice(21) == 42)
    assert(next(Color.Blue) == Color.Red)
    assert(next(next(Color.Red)) == Color.Blue)
}
"""


def _errors(src: str) -> list[str]:
    _, diags = compile_source(src)
    return [d.message for d in diags if d.level is Level.ERROR]


@needs_cc
@pytest.mark.parametrize("src", [SRC, LOCAL])
def test_runs(tmp_path: Path, src: str) -> None:
    path = tmp_path / "e.cl"
    path.write_text(src)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_constants_and_types() -> None:
    m = parser.parse(SRC.split("fn step", maxsplit=1)[0])
    consts = {g.name: g.values[0] for g in m.globals if g.const}
    assert consts == {"Op.Push": 0, "Op.Add": 1, "Op.Mul": 2, "Op.Jump": 7, "Op.Halt": 8,
                      "Value.Int": 0, "Value.Real": 1, "Value.Text": 2}  # fmt: skip
    instr = next(st for st in m.structs if st.name == "Instr")
    assert instr.fields == (("op", "u8"), ("arg", "u32"))  # the enum type: its base


def test_union_layout() -> None:
    compile_ok(SRC.split("test ", maxsplit=1)[0])
    assert exprs.STRUCTS["Value"] == {"tag": ("u8", 0), "Int": ("i64", 8), "Real": ("f64", 8), "Text": ("ptr<u8>", 8)}
    assert exprs.ELEM_SIZE["Value"] == 16
    assert exprs.struct_padding("Value") == 7
    assert exprs.struct_holes("Value") == [("tag", 0), ("Int", 7), (None, 0)]


def test_match_annotation() -> None:
    program = compile_ok(SRC.split("test ", maxsplit=1)[0])
    origins = {i.origin for f in program.functions for i in f.code()[0] if i.origin and "[" in i.origin}
    assert any("Op : 5/5 variantes" in o and "table de sauts" in o for o in origins), origins
    assert any("Op : 2/5 variantes" in o for o in origins), origins
    assert any("union Value : 3/3 variantes" in o for o in origins), origins


def test_missing_variant_is_an_error() -> None:
    src = SRC.split("test ", maxsplit=1)[0].replace("        Op.Halt => { r = 4 }\n", "")
    assert any("Halt sans bras" in e for e in _errors(src))


def test_an_arm_reading_another_variant_is_an_error() -> None:
    src = SRC.split("test ", maxsplit=1)[0].replace("Value.Text => { x = -1.0 }", "Value.Text => { x = v[i].Real }")
    errors = _errors(src)
    assert len(errors) == 1 and "traite Value.Text, et lit la variante Real" in errors[0]


def test_writing_another_variant_is_allowed() -> None:
    src = SRC.split("test ", maxsplit=1)[0].replace(
        "Value.Int => { x = f64(v[i].Int) }", "Value.Int => {\n            v[i].Real = 1.0\n        }"
    )
    assert not _errors(src)


def test_resolve_twice_keeps_the_annotations() -> None:
    m = parser.parse(LOCAL, expand=False)
    once = parser.expand_module(m)
    again = parser.expand_module(once)
    assert once == again


@pytest.mark.parametrize(
    ("src", "message"),
    [
        ("enum E { A, B, A }\n", "en double"),
        ("enum E { A = 1, B = 0, C }\n", "valeur déjà prise"),
        ("enum E: f32 { A }\n", "type de base"),
        ("union U { tag: u64 }\n", "nommée tag"),
    ],
)
def test_declaration_errors(src: str, message: str) -> None:
    with pytest.raises(ParseError, match=message):
        parser.parse(src)
