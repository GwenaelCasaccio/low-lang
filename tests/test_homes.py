"""#399: on aarch64, variables never live together share a register (homes.py)."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import aarch64, parser, sema, testing
from cpu_lang.cli import _load
from cpu_lang.ir import IrFunction, Level
from cpu_lang.target import AARCH64

ROOT = Path(__file__).parent.parent

SAVED_INT = {f"x{k}" for k in range(19, 31)}
ANY = {f"x{k}" for k in range(31)} | {f"v{k}" for k in range(32)}
AFTER_CALL = {f"x{k}" for k in range(2, 18)} | {f"v{k}" for k in (*range(2, 8), *range(16, 32))}
UNSET = ANY - {f"{c}{k}" for c in "xv" for k in range(8)} - SAVED_INT - {f"v{k}" for k in range(8, 16)}
READS_ALL = {"str", "stp", "strb", "strh", "cmp", "tst", "fcmp", "cbz", "cbnz", "br", "blr", "stlr", "prfm"}
READS_DEST = {"movk", "bfi", "bit", "fmla", "fmls"}
ATOMIC = ("ldadd", "swp", "ldset", "ldclr", "ldeor", "cas")


def _compiled(source: str) -> dict[str, IrFunction]:
    program, diags = sema.analyze(parser.parse(source), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return {f.name: f for f in program.functions}


def _code(f: IrFunction) -> list[str]:
    return [x for line in aarch64._text(f.body, None) if (x := line.split("//")[0].strip())]


def _lost_reads(lines: list[str]) -> list[str]:
    """Instructions that read a register which, on some path, nothing wrote since the entry or since a
    call that may have destroyed it."""
    code: list[str] = []
    labels: dict[str, int] = {}
    for line in lines:
        if line.endswith(":"):
            labels[line[:-1]] = len(code)
        else:
            code.append(line)
    unset: dict[int, frozenset[str]] = {0: frozenset(UNSET)}
    todo, lost = [0], set()
    while todo:
        k = todo.pop()
        if k >= len(code):
            continue
        op, _, rest = code[k].partition(" ")
        now = set(unset[k])
        named = re.sub(r"\.L\w+|:lo12:\S+", "", rest) if op not in {"b", "bl"} else ""
        regs = [("x" if c in "xw" else "v") + n for c, n in re.findall(r"\b([xwvqdsbh])(\d+)\b", named)]
        written = 0 if op in READS_ALL or op.startswith("b.") else 2 if op == "ldp" else 1
        dest, read = regs[:written], regs[written:]
        if op.startswith(ATOMIC):
            dest, read = regs[:2], [regs[0], *regs[2:]]
        elif op in READS_DEST or (op == "mov" and "[" in rest.split(",")[0]):
            read = regs
        lost |= {code[k] for r in read if r in now}
        now -= set(dest)
        if op in {"bl", "blr"}:
            now |= AFTER_CALL
        if op in {"ret", "brk"}:
            following: list[int] = []
        elif op == "b":
            following = [labels[rest]] if rest in labels else []
        elif op == "br":
            following = list(labels.values())
        else:
            jumps = op.startswith("b.") or op in {"cbz", "cbnz"}
            following = [k + 1, *([labels[rest.split(",")[-1].strip()]] if jumps else [])]
        for n in following:
            joined = unset.get(n, frozenset()) | now
            if n not in unset or joined != unset[n]:
                unset[n] = joined
                todo.append(n)
    return sorted(lost)


MANY = "".join(f"    var a{k}: u64 = x * {2 * k + 3}\n    s = s ^ (a{k} + (a{k} >> {k + 1}))\n" for k in range(30))


def test_thirty_short_lives_need_no_frame() -> None:
    f = _compiled(f"fn f(x: u64) -> u64 {{\n    var s: u64 = 0\n{MANY}    return s\n}}\n")["f"]
    assert not [x for x in _code(f) if "sp" in x or "x29" in x]


def test_only_what_crosses_a_call_is_saved() -> None:
    f = _compiled(
        "fn g(x: u64) -> u64 {\n    return x + 1\n}\n"
        f"fn f(x: u64, y: u64) -> u64 {{\n    var s: u64 = 0\n{MANY}"
        "    var r: u64 = noinline g(s)\n    return r + y\n}\n"
    )["f"]
    saved = {r for x in _code(f) for r in re.findall(r"\bx(?:19|2\d)\b", x)} - {"x29"}
    assert saved == {"x19"}  # y


def test_a_vector_dead_at_a_call_is_not_saved() -> None:
    source = """fn g(x: f32) -> f32 {
    return x + 1.0
}
fn f(a: ptr<f32>, x: f32) -> f32 {
    var v: f32x4 = splat(x)
    var w: f32x4 = v * a[0]
    var s: f32 = hsum(w)
    var r: f32 = noinline g(s)
    return hsum(v) + r
}
"""
    code = _code(_compiled(source)["f"])
    assert len([x for x in code if x.startswith("str q")]) == 1  # v, not w


CALLS = """fn mix(a: u64, b: u64, c: u64, d: u64) -> u64 {
    return a * 1000 + b * 100 + c * 10 + d
}
fn turned(a: u64, b: u64, c: u64, d: u64) -> u64 {
    var r: u64 = noinline mix(d, c, b, a)
    return r
}
fn store(p: ptr<u64>, i: u64, a: u64, b: u64, c: u64) {
    p[i] = noinline mix(c, b, a, i)
}
fn through(h: fn(u64, u64, u64, u64) -> u64, a: u64, b: u64, c: u64) -> u64 {
    return h(c, a, b, a)
}
fn loop(n: u64, k: u64) -> u64 {
    var s: u64 = 0
    var before: u64 = k
    for (var i: u64 = 0; i < n; i += 1) {
        var x: u64 = i * k
        var y: u64 = before + x
        s += noinline mix(x, y, i, before)
        before = y
    }
    return s + before
}
"""


def _loop(n: int, k: int) -> int:
    s, before = 0, k
    for i in range(n):
        y = before + i * k
        s, before = s + i * k * 1000 + y * 100 + i * 10 + before, y
    return s + before


@pytest.mark.skipif(shutil.which(AARCH64.compiler) is None, reason="pas de compilateur aarch64")
def test_arguments_taken_from_the_registers_they_go_to(tmp_path: Path) -> None:
    path = tmp_path / "calls.cl"
    path.write_text(
        CALLS
        + f"""test "t" {{
    var r: u64 = turned(1, 2, 3, 4)
    assert(r == 4321)
    var p: [u64; 4]
    store(&p[0], 3, 4, 5, 6)
    assert(p[3] == 6543)
    r = through(mix, 1, 2, 3)
    assert(r == 3121)
    r = loop(9, 7)
    assert(r == {_loop(9, 7)})
}}
"""
    )
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_the_check_sees_a_lost_register() -> None:
    code = _code(_compiled(CALLS)["loop"])
    assert _lost_reads(code) == []
    code.insert(code.index("bl mix") + 1, "mov x19, x5")
    assert _lost_reads(code) == ["mov x19, x5"]


@pytest.mark.parametrize(
    "name", ["bench/map.cl", "bench/sort.cl", "bench/float.cl", "bench/string.cl", "bench/array.cl"]
)
def test_no_register_destroyed_by_a_call_is_read(name: str) -> None:
    program, _ = _load(ROOT / name, None, "aarch64")
    assert {f.name: lost for f in program.functions if (lost := _lost_reads(_code(f)))} == {}


def _many_vectors(count: int, head: str, tail: str) -> str:
    """`count` vectors live at once, then added."""
    loads = "".join(f"    var v{k}: u8x16 = p[{16 * k}]\n" for k in range(count))
    adds = "".join(f"    orr v0, v0, v{k}\n" for k in range(1, count))
    return f"{head} {{\n{loads}{adds}{tail}}}\n"


def test_a_leaf_without_floats_gives_v0_to_v7_to_its_vectors() -> None:
    """v19-v31 hold 13 vectors; a byte loop that keeps its constants needs more."""
    head, tail = "fn f(p: ptr<u8>) -> u64", "    var r: u64\n    fmov r, v0\n    return r\n"
    f = _compiled(_many_vectors(20, head, tail))["f"]
    lines = _code(f)
    loaded = {x.split()[1].rstrip(",").replace("q", "v") for x in lines if x.startswith("ldr q")}
    assert len(loaded) == 20 and not loaded & {f"v{k}" for k in range(8, 16)}
    assert not _lost_reads(lines)


@pytest.mark.parametrize("head", ["fn f(p: ptr<u8>, x: f32) -> u64", "fn f(p: ptr<u8>) -> f32"])
def test_v0_to_v7_stay_to_the_floats_given_or_returned(head: str) -> None:
    tail = "    var r: f32 = 1.0\n    return r\n" if head.endswith("f32") else "    return 0\n"
    _, diags = sema.analyze(parser.parse(_many_vectors(14, head, tail)), target=AARCH64)
    assert any("plus de registre v libre" in d.message for d in diags)
