"""#62: Option / Result, generic tagged unions (std.option), and the `?` operator."""

from __future__ import annotations

import re

import pytest

from cpu_lang import exprs, parser

from .conftest import compile_ok

UNIONS = """\
union Option(comptime T: type) {
    None
    Some: T
}

union Result(comptime T: type, comptime E: type) {
    Ok: T
    Err: E
}

enum Fail: u8 { Empty, Range }
"""

IN_MEMORY = (
    UNIONS
    + """
struct Slot { key: u64, val: Option<u64> }

fn total(a: ptr<Option<u64>>, n: u64) -> u64 {
    var i: u64 = 0
    var s: u64 = 0
    while (i < n) {
        match (a[i].tag) {
            Option.Some => { s += a[i].Some }
            Option.None => {
            }
        }
        i += 1
    }
    return s
}

fn errors(r: ptr<Result<f64, Fail>>, q: ptr<Slot>, n: u64) -> u64 {
    var c: u64 = 0
    if (r[0].tag == Result.Err) { c += 1 }
    if (q[0].val.tag == Option.None) { c += 1 }
    return c
}
"""
)


def test_an_instance_per_type_laid_out_like_any_union() -> None:
    compile_ok(IN_MEMORY)
    assert exprs.SHOWN == {"Option__u64": "Option<u64>", "Result__f64_Fail": "Result<f64, Fail>"}
    assert exprs.STRUCTS["Option__u64"] == {"tag": ("u8", 0), "Some": ("u64", 8)}  # None: a tag, no payload
    assert exprs.STRUCTS["Result__f64_Fail"] == {"tag": ("u8", 0), "Ok": ("f64", 8), "Err": ("u8", 8)}
    assert exprs.ELEM_SIZE["Option__u64"] == 16
    assert exprs.STRUCTS["Slot"]["val.Some"] == ("u64", 16)  # a union by value in a struct: flattened


def test_a_match_on_the_tag_is_exhaustive() -> None:
    """Option.None, Option.Some: the generic's constants, one set for all its instances."""
    missing = IN_MEMORY.replace("            Option.None => {\n            }\n", "")
    with pytest.raises(AssertionError, match=re.escape("None sans bras")):
        compile_ok(missing)


def test_an_arm_reads_its_own_variant() -> None:
    wrong = IN_MEMORY.replace("Option.None => {\n", "Option.None => {\n                s += a[i].Some\n")
    with pytest.raises(AssertionError, match=re.escape("union Option<u64> : ce bras traite Option.None")):
        compile_ok(wrong)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("val: Option<u64>", "val: Maybe<u64>"), "'Maybe<...>' : seuls ptr<T>, slice<T> et les unions génériques"),
        (("val: Option<u64>", "val: Option<u64, u8>"), "Option<u64, u8> : Option prend 1 type(s) (T)"),
        (("val: Option<u64>", "val: Option<Thing>"), "Option<Thing> : 'Thing' n'est pas un type"),
        (("union Option(comptime T: type)", "union Option(comptime T: u64)"),
         "le paramètre d'une union générique est un type"),
    ],
)  # fmt: skip
def test_misuses_are_refused(change: tuple[str, str], message: str) -> None:
    assert change[0] in IN_MEMORY
    with pytest.raises(parser.ParseError, match=re.escape(message)):
        parser.parse(IN_MEMORY.replace(*change))


def test_std_option_declares_them() -> None:
    from pathlib import Path

    from cpu_lang import modules

    source = "import std.option\n\nfn f(a: ptr<Option<u32>>) -> u32 {\n    var x: u32 = a[0].Some\n    return x\n}\n"
    compile_ok(source)
    assert exprs.SHOWN == {"Option__u32": "Option<u32>"}
    assert (Path(modules.__file__).parent / "lib" / "std" / "option.cl").exists()
