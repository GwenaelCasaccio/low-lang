"""#62: Option / Result, generic tagged unions (std.option), and the `?` operator."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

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
        (("val: Option<u64>", "val: Maybe<u64>"),
         "'Maybe<...>' : seuls ptr<T>, slice<T> et les structs ou unions génériques"),
        (("val: Option<u64>", "val: Option<u64, u8>"), "Option<u64, u8> : Option prend 1 type(s) (T)"),
        (("val: Option<u64>", "val: Option<Thing>"), "Option<Thing> : 'Thing' n'est pas un type"),
        (("union Option(comptime T: type)", "union Option(comptime T: f32)"),
         "le paramètre d'une struct ou d'une union générique est un type"),
    ],
)  # fmt: skip
def test_misuses_are_refused(change: tuple[str, str], message: str) -> None:
    assert change[0] in IN_MEMORY
    with pytest.raises(parser.ParseError, match=re.escape(message)):
        parser.parse(IN_MEMORY.replace(*change))


def test_std_option_declares_them() -> None:
    from cpu_lang import modules

    source = "import std.option\n\nfn f(a: ptr<Option<u32>>) -> u32 {\n    var x: u32 = a[0].Some\n    return x\n}\n"
    compile_ok(source)
    assert exprs.SHOWN == {"Option__u32": "Option<u32>"}
    assert (Path(modules.__file__).parent / "lib" / "std" / "option.cl").exists()


TRY = (
    UNIONS
    + """
fn digit(c: u64) -> Result<u64, Fail> {
    if (c > 9) {
        return Result.Err(Fail.Range)
    }
    return Result.Ok(c)
}

fn two(a: u64, b: u64) -> Result<u64, Fail> {
    var x: u64 = digit(a)?
    var y: u64 = digit(b)?
    return Result.Ok(x * 10 + y)
}

fn find(a: ptr<u64>, n: u64, key: u64) -> Option<u64> {
    var i: u64 = 0
    while (i < n) {
        if (a[i] == key) {
            return Option.Some(i)
        }
        i += 1
    }
    return Option.None
}

fn after(a: ptr<u64>, n: u64, key: u64) -> Option<u64> {
    var i: u64 = find(a, n, key)?
    return Option.Some(i + 1)
}
"""
)

BY_HAND = """\
fn digit(c: u64) -> (u8, u64) {
    if (c > 9) {
        return (1, u64(1))
    }
    return (0, c)
}

fn two(a: u64, b: u64) -> (u8, u64) {
    var (t1: u8, v1: u64) = digit(a)
    @branch(taken = 0.01)
    if (t1 == 1) {
        return (t1, v1)
    }
    var x: u64 = v1
    var (t2: u8, v2: u64) = digit(b)
    @branch(taken = 0.01)
    if (t2 == 1) {
        return (t2, v2)
    }
    var y: u64 = v2
    return (0, x * 10 + y)
}
"""


def _body(asm: str, name: str) -> list[str]:
    start = asm.index(f"\n{name}:\n")
    end = asm.index(f".size {name}, .-{name}", start)
    lines = [re.sub(r"\s*#.*$", "", line).rstrip() for line in asm[start:end].splitlines()[2:]]
    return [line for line in lines if line]


def test_in_registers_and_the_question_mark_is_the_hand_written_code() -> None:
    """The acceptance of #62: a Result is (tag, value) in rax:rdx, `?` the branch one writes."""
    from cpu_lang import codegen

    generic = codegen.generate(compile_ok(TRY))
    by_hand = codegen.generate(compile_ok(BY_HAND))
    for name in ("digit", "two"):
        assert _body(generic, name) == _body(by_hand, name), name


def test_a_union_in_registers_is_a_tag_and_a_carrier() -> None:
    functions = {f.name: f for f in parser.parse(TRY).functions}
    assert functions["two"].ret == "(u8, u64)" and functions["after"].ret == "(u8, u64)"  # rax, rdx
    assert [(p.name, p.kind) for p in functions["digit"].params] == [("c", "u64")]


def _ifs(node: object) -> list[object]:
    import dataclasses

    from cpu_lang import syntax as s

    found: list[object] = []
    if isinstance(node, s.If):
        found.append(node)
    if isinstance(node, tuple):
        for x in node:
            found += _ifs(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for fl in dataclasses.fields(node):
            found += _ifs(getattr(node, fl.name))
    return found


def test_the_question_mark_is_a_rare_branch_unless_written() -> None:
    module = parser.parse(
        TRY.replace("    var y: u64 = digit(b)?", "    @branch(taken = 0.25)\n    var y: u64 = digit(b)?")
    )
    two = next(f for f in module.functions if f.name == "two")
    assert [i.profile.taken for i in _ifs(two.body)] == [0.01, 0.25]  # type: ignore[attr-defined]


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
def test_the_results_at_run_time(tmp_path: Path) -> None:
    from cpu_lang import testing
    from cpu_lang.ir import Level

    path = tmp_path / "try.cl"
    path.write_text(
        TRY
        + """
test "option et result" {
    var r: Result<u64, Fail> = two(3, 4)
    assert(r.tag == Result.Ok)
    assert(r.Ok == 34)
    r = two(3, 12)
    assert(r.tag == Result.Err)
    assert(r.Err == Fail.Range)
    var a: [u64; 4]
    a[0] = 5
    a[1] = 7
    a[2] = 9
    a[3] = 11
    var o: Option<u64> = after(a, 4, 9)
    assert(o.tag == Option.Some)
    assert(o.Some == 3)
    o = after(a, 4, 8)
    assert(o.tag == Option.None)
}
"""
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("    var x: u64 = digit(a)?\n", "    var x: u64 = digit(a)? + 1\n"), "? s'écrit seul"),
        (("    var i: u64 = find(a, n, key)?\n", "    var i: u64 = digit(key)?\n"),
         "after rend Option<u64>, pas un Result : ? n'a rien où renvoyer l'échec"),
        (("    return Result.Ok(x * 10 + y)\n", "    return Result.Some(x)\n"),
         "Result<u64, Fail> n'a pas de variante Some"),
        (("    return Option.None\n", "    return Option.Some\n"), "Option.Some porte une valeur : Option.Some(x)"),
        (("    return Option.Some(i + 1)\n", "    return i\n"), "i : une valeur de Option<u64> est une variable"),
    ],
)  # fmt: skip
def test_misuses_in_registers_are_refused(change: tuple[str, str], message: str) -> None:
    assert change[0] in TRY, change[0]
    with pytest.raises(parser.ParseError, match=re.escape(message)):
        parser.parse(TRY.replace(*change))


NICHE = (
    UNIONS
    + """
struct Node { val: u64, next: Option<ptr<Node>> }

fn length(head: Option<ptr<Node>>) -> u64 {
    var n: u64 = 0
    var cur: Option<ptr<Node>> = head
    while (cur.tag == Option.Some) {
        var p: ptr<Node> = cur.Some
        n += 1
        cur = p[0].next
    }
    return n
}

fn first_error(e: ptr<Option<Fail>>, n: u64) -> Option<Fail> {
    var i: u64 = 0
    while (i < n) {
        match (e[i].tag) {
            Option.Some => { return e[i] }
            Option.None => {
            }
        }
        i += 1
    }
    return Option.None
}
"""
)

NICHE_BY_HAND = """\
struct Node { val: u64, next: ptr<Node> }

fn length(head: ptr<Node>) -> u64 {
    var n: u64 = 0
    var cur: ptr<Node> = head
    while (cur != 0) {
        var p: ptr<Node> = cur
        n += 1
        cur = p[0].next
    }
    return n
}
"""


def test_a_niche_has_no_tag() -> None:
    """Option<ptr<T>>: the pointer, None = 0; Option<Fail>: one byte, None = 2 (no variant has it)."""
    compile_ok(NICHE)
    assert exprs.NICHES == {"Option__ptr_Node": ("None", 0), "Option__Fail": ("None", 2)}
    assert exprs.ELEM_SIZE["Option__ptr_Node"] == 8 and exprs.ELEM_SIZE["Option__Fail"] == 1
    assert exprs.ELEM_SIZE["Node"] == 16 and exprs.STRUCTS["Node"]["next.Some"] == ("ptr<Node>", 8)
    functions = {f.name: f for f in parser.parse(NICHE).functions}
    assert [(p.name, p.kind) for p in functions["length"].params] == [("head.i", "ptr<Node>")]  # one register
    assert functions["first_error"].ret == "u8"


def test_a_niche_is_the_hand_written_pointer() -> None:
    from cpu_lang import codegen

    generic = codegen.generate(compile_ok(NICHE))
    by_hand = codegen.generate(compile_ok(NICHE_BY_HAND))
    assert _body(generic, "length") == _body(by_hand, "length")


def test_a_niche_match_is_one_test() -> None:
    from cpu_lang import codegen

    asm = codegen.generate(compile_ok(NICHE))
    body = asm[asm.index("\nfirst_error:\n") : asm.index(".size first_error")]
    assert re.findall(r"^\s+(cmp [^#]*?)\s+#", body, re.MULTILINE) == [
        "cmp rax, rsi",
        "cmp byte ptr [rdi + rax], 2",
        "cmp rax, rsi",
    ]


def test_niches_and_their_absence() -> None:
    source = UNIONS + "struct S { a: Option<bool>, b: Option<u64>, c: Option<Fail> }\n"
    compile_ok(source)
    assert exprs.NICHES == {"Option__bool": ("None", 2), "Option__Fail": ("None", 2)}  # u64: every value used
    assert exprs.ELEM_SIZE["Option__u64"] == 16


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
def test_a_niche_at_run_time(tmp_path: Path) -> None:
    from cpu_lang import testing
    from cpu_lang.ir import Level

    path = tmp_path / "niche.cl"
    path.write_text(
        NICHE
        + """
test "liste" {
    var nodes: [Node; 3]
    nodes[0].next = Option.Some(&nodes[1])
    nodes[1].next = Option.Some(&nodes[2])
    nodes[2].next = Option.None
    assert(length(Option.Some(&nodes[0])) == 3)
    assert(length(Option.None) == 0)
    var e: [Option<Fail>; 3]
    e[0] = Option.None
    e[1] = Option.Some(Fail.Range)
    e[2] = Option.Some(Fail.Empty)
    var r: Option<Fail> = first_error(e, 3)
    assert(r.tag == Option.Some)
    assert(r.Some == Fail.Range)
}
"""
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_a_niche_tag_is_only_compared() -> None:
    wrong = NICHE.replace("        n += 1\n", "        n += u64(cur.tag)\n")
    with pytest.raises(parser.ParseError, match=re.escape("Option<ptr<Node>> n'a pas d'étiquette (niche : None = 0)")):
        parser.parse(wrong)
