"""#264: a match on an enum says what a value outside the enum does: `else`, or `match assume`."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64, X86_64

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

RUN = """\
enum Op: u8 { Push, Add, Mul, Jump, Halt }

fn run(code: ptr<Op>, n: u64) -> u64 {
    var acc: u64 = 0
    var i: u64 = 0
    while (i < n) {
        MATCH (code[i]) {
            Op.Push => { acc += 1 }
            Op.Add => { acc += 2 }
            Op.Mul => { acc *= 2 }
            Op.Jump => { acc += 5 }
            Op.Halt => { acc += 9 }
ELSE        }
        i += 1
    }
    return acc
}
"""

SPARSE = """\
enum Op: u8 { Push = 1, Add = 40, Halt = 200 }

fn code(op: Op) -> u64 {
    var r: u64 = 0
    MATCH (op) {
        Op.Push => { r = 1 }
        Op.Add => { r = 2 }
        Op.Halt => { r = 3 }
    }
    return r
}
"""


def _src(source: str, match: str = "match", orelse: str = "") -> str:
    return source.replace("MATCH", match).replace("ELSE", orelse)


def _errors(source: str, target: object = X86_64) -> list[str]:
    _, diags = sema.analyze(parser.parse(source), target=target)  # type: ignore[arg-type]
    return [d.message for d in diags if d.level is Level.ERROR]


@pytest.mark.parametrize("target", [X86_64, AARCH64], ids=["x86_64", "aarch64"])
def test_without_else_a_value_outside_the_enum_is_an_error(target: object) -> None:
    assert _errors(_src(RUN), target) == [
        "match (code[i]) sur Op : une valeur hors de Op (lue en mémoire, calculée) ne prendrait aucun bras ; "
        "écris `else => { ... }` pour elle, ou `match assume (code[i])` si elle est impossible"
    ]


@pytest.mark.parametrize("target", [X86_64, AARCH64], ids=["x86_64", "aarch64"])
def test_a_missing_variant_is_an_error_on_both_targets(target: object) -> None:
    """It was checked by the x86 lowering only: aarch64 compiled the match without a word."""
    source = _src(RUN, "match assume").replace("            Op.Halt => { acc += 9 }\n", "")
    assert _errors(source, target) == ["match (code[i]) sur Op : Halt sans bras ; ajoute-les, ou un `else =>` si "
                                       "les ignorer est voulu"]  # fmt: skip


def test_else_and_assume_are_each_enough() -> None:
    assert not _errors(_src(RUN, orelse="            else => { acc += 100 }\n"))
    assert not _errors(_src(RUN, "match assume"))


def test_assume_and_else_together_are_refused() -> None:
    with pytest.raises(
        parser.ParseError, match=re.escape("assume dit qu'aucune autre valeur n'arrive, else la traite")
    ):
        parser.parse(_src(RUN, "match assume", "            else => { acc += 100 }\n"))


def _function(asm: str, name: str) -> str:
    start = asm.index(f"\n{name}:\n")
    return asm[start : asm.index(f".size {name}", start)]


def test_assume_drops_the_bound_of_the_table() -> None:
    checked = _function(codegen.generate(compile_ok(_src(RUN, orelse="            else => {\n            }\n"))), "run")
    assumed = _function(codegen.generate(compile_ok(_src(RUN, "match assume"))), "run")
    assert "cmp rax, 4" in checked.replace("\t", " ") or "ja .Lrun" in checked
    assert "hors table" in checked and "hors table" not in assumed
    assert (
        "[table de sauts : 5 entrées, 1 saut indirect ; Op : 5/5 variantes ; supposé dans Op : sans borne]" in assumed
    )


def test_assume_drops_the_last_compare_of_a_chain() -> None:
    assumed = _function(codegen.generate(compile_ok(_src(SPARSE, "match assume"))), "code")
    assert "jmp <match: 200, supposé>" in assumed
    assert "cmp dil, 200" not in assumed and "cmp rdi, 200" not in assumed


def test_on_aarch64_assume_drops_the_bound_too() -> None:
    program, diags = sema.analyze(parser.parse(_src(RUN, "match assume")), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    run = _function(codegen.generate(program), "run")
    assert "b.hi" not in run and "supposé parmi les bras, sans borne" in run


def test_a_union_tag_is_left_alone() -> None:
    """A union's tag is written with its variant: the rule is about enums."""
    source = """\
union Value { Int: i64, Real: f64 }

fn real(v: ptr<Value>, i: u64) -> f64 {
    var x: f64 = 0.0
    match (v[i].tag) {
        Value.Int => { x = f64(v[i].Int) }
        Value.Real => { x = v[i].Real }
    }
    return x
}
"""
    assert not _errors(source)


@needs_cc
def test_at_run_time(tmp_path: Path) -> None:
    """With else, a value outside takes it; with assume, cpu-lang test still checks the hypothesis."""
    checked = _src(RUN, orelse="            else => { acc += 100 }\n").replace("fn run(", "fn run_else(")
    path = tmp_path / "m.cl"
    path.write_text(
        checked
        + _src(RUN, "match assume").replace("enum Op: u8 { Push, Add, Mul, Jump, Halt }\n", "")
        + """
global GOOD: [u8; 4] = [0, 1, 2, 4]
global BAD: [u8; 3] = [0, 9, 1]

test "else prend la valeur hors de l'enum" {
    assert(run_else(ptr<Op>(GOOD), 4) == 15)
    assert(run_else(ptr<Op>(BAD), 3) == 103)
}

test "assume, des valeurs de l'enum" {
    assert(run(ptr<Op>(GOOD), 4) == 15)
}

test "assume, une valeur hors de l'enum" {
    assert(run(ptr<Op>(BAD), 3) == 0)
}
"""
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [(o.name, o.ok) for o in outcomes] == [
        ("else prend la valeur hors de l'enum", True),
        ("assume, des valeurs de l'enum", True),
        ("assume, une valeur hors de l'enum", False),
    ]
    assert outcomes[2].detail == "ligne 24 : match assume : la valeur 9 ne prend aucun bras"
