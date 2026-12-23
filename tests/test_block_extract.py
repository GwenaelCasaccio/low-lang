"""blockextract.py: a basic block's values chosen together, shared between lines (#693)."""

from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import blockextract, egraph, extract, parser, testing
from cpu_lang import syntax as s
from cpu_lang.ir import Level
from cpu_lang.uarch import GOLDEN_COVE, NEOVERSE_N2

from .test_comptime_functions import both

pytest.importorskip("highspy")

SOURCE = """\
fn shared(a: ptr<u64>, n: u64, y: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var u: u64 = a[i] * 3
        var v: u64 = a[i] * 3 + y
        s += u + v
        i += 1
    }
    return s
}

fn stored(a: ptr<u64>, b: ptr<u64>, i: u64) -> u64 {
    var x: u64 = a[i] * 5
    b[i] = x
    var z: u64 = a[i] * 5 + 1
    return x + z
}

fn apart(a: ptr<u64>, b: ptr<u64> noalias, i: u64) -> u64 {
    var x: u64 = a[i] * 5
    b[i] = x
    var z: u64 = a[i] * 5 + 1
    return x + z
}

fn swapped(x: u64, y: u64) -> u64 {
    var t: u64 = x
    x = y * 3
    y = t * 3
    return x - y
}

test "les blocs calculent les mêmes valeurs" {
    var a: [u64; 4]
    a[0] = 1
    a[1] = 2
    a[2] = 3
    a[3] = 18446744073709551615
    var want: u64 = 0
    for (var k: u64 = 0; k < 4; k += 1) {
        want += 3 * a[k] + 3 * a[k] + 7
    }
    assert(shared(&a[0], 4, 7) == want)
    var b: [u64; 4]
    assert(stored(&a[0], &b[0], 1) == 10 + 11)
    assert(stored(&a[0], &a[0], 1) == 10 + 51)
    assert(apart(&a[0], &b[0], 2) == 15 + 16)
    assert(swapped(2, 5) == 15 - 6)
}
"""


def _module() -> s.Module:
    return parser.parse(SOURCE, expand=False)


def _rewritten(name: str, k: int = 2) -> list[blockextract.Rewritten]:
    module = _module()
    f = next(f for f in module.functions if f.name == name)
    (block,) = blockextract.blocks(f, module)
    return blockextract.rewrite(block, module, GOLDEN_COVE, k, strict=True)


def test_a_value_two_lines_compute_is_computed_once() -> None:
    """u = a[i] * 3 and v = a[i] * 3 + y: one load, one product, u and v gone (read nowhere
    else); s += u + v takes it all."""
    best, *_ = _rewritten("shared")
    assert best.removed == ["u", "v"]
    assert sum(line.count("a[i]") for line in best.text) == 1
    assert best.text[-1] == "i += 1"  # a line the choice keeps stays as written
    assert best.after.cycles < best.before.cycles


def test_a_store_that_may_reach_a_load_keeps_it_apart() -> None:
    """b[i] = x between two reads of a[i]: b may point at a, the second read stays after the
    store and is not the first one (a@1 in the e-graph)."""
    for r in _rewritten("stored"):
        at = next(k for k, line in enumerate(r.text) if line.startswith("b[i] ="))
        assert any("a[i]" in line for line in r.text[at + 1 :]), r.text  # read again after the store
        assert not any(line.startswith("var z") and "x" in line.split("=", 1)[1] for line in r.text)


def test_without_alias_the_load_crosses_the_store() -> None:
    """b is noalias: a[i] after the store is the a[i] before, z = x + 1."""
    best, *_ = _rewritten("apart")
    assert any(line.replace(" ", "") in ("varz:u64=x+1", "varz:u64=1+x") for line in best.text), best.text


def test_an_old_value_read_after_it_is_written_is_saved_first() -> None:
    best, *_ = _rewritten("swapped")
    assert best.text[0].startswith("var t") and best.text[0].endswith("= x")
    assert best.removed == ["t"]


@both
def test_the_rewritten_blocks_compute_the_same(tmp_path: Path, target: str) -> None:
    source = SOURCE
    for name in ("swapped", "apart", "stored", "shared"):  # from the bottom: the lines above stay put
        module = parser.parse(source, expand=False)
        f = next(f for f in module.functions if f.name == name)
        (block,) = blockextract.blocks(f, module)
        best, *_ = blockextract.rewrite(block, module, GOLDEN_COVE, strict=True)
        got = blockextract.apply(source, best)
        assert got is not None
        source = got
    path = tmp_path / "b.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes)


def test_a_block_is_of_one_type_and_takes_no_call() -> None:
    module = parser.parse(
        """\
fn f(a: ptr<u32>, x: u64, y: u32) -> u64 {
    var p: u64 = x * 3
    var q: u64 = x * 5 + p
    var r: u32 = y * 3
    var w: u32 = y * 3 + a[0]
    var c: u64 = g(x)
    return p + q + u64(r + w) + c
}

fn g(x: u64) -> u64 {
    return x
}
""",
        expand=False,
    )
    found = blockextract.blocks(module.functions[0], module)
    assert [(b.kind, b.lines) for b in found] == [("u64", (2, 3)), ("u32", (4, 5))]


def test_nothing_under_overflow_check() -> None:
    module = parser.parse(
        "fn f(x: u64) -> u64 {\n    overflow(check) {\n        var p: u64 = x * 3\n        var q: u64 = x * 3 + 1\n"
        "        return p + q\n    }\n}\n",
        expand=False,
    )
    assert blockextract.blocks(module.functions[0], module) == []


def test_one_statement_is_not_a_block() -> None:
    module = parser.parse("fn f(x: u64) -> u64 {\n    var p: u64 = x * 3\n    return p\n}\n", expand=False)
    assert blockextract.blocks(module.functions[0], module) == []


def test_a_schedule_that_changes_a_value_is_caught() -> None:
    """The text read back must land each root in its class: swapping two lines of a correct
    rewrite, or reading the new value of a variable, is refused."""
    module = _module()
    f = next(f for f in module.functions if f.name == "swapped")
    (block,) = blockextract.blocks(f, module)
    g = egraph.EGraph()
    built = blockextract._Builder(g, block, module)
    built.statements(block.statements)
    roots = built.roots(blockextract._live_out(block))
    assert blockextract._same(g, built, roots, ["var t: u64 = x", "x = y * 3", "y = t * 3"])
    assert not blockextract._same(g, built, roots, ["x = y * 3", "y = x * 3"])  # y reads the new x
    assert not blockextract._same(g, built, roots, ["x = y * 3", "y = y * 3"])


def test_aarch64_costs_its_own_instructions() -> None:
    module = _module()
    f = next(f for f in module.functions if f.name == "shared")
    (block,) = blockextract.blocks(f, module)
    best, *_ = blockextract.rewrite(block, module, NEOVERSE_N2, strict=True)
    assert sum(line.count("a[i]") for line in best.text) == 1
    assert best.after.slots < best.before.slots
    assert isinstance(best.choice, extract.BlockChoice)


def test_an_index_keeps_its_grouping() -> None:
    """mem[MEM + (count - 1)] written back as such: str() would say mem[MEM + count - 1], another
    tree (found on examples/regvm.cl, refused by the check)."""
    e = s.Index("mem", s.BinOp("+", s.Name("m"), s.BinOp("-", s.Name("count"), s.Imm(1))))
    assert extract.exact(e) == "mem[m + (count - 1)]"


@pytest.mark.parametrize("name", ["hot.cl", "work.cl", "regvm.cl"])
def test_every_block_of_an_example_is_rewritten_or_kept_never_changed(name: str) -> None:
    """Strict: a choice whose schedule the check refuses fails here. regvm.cl found the grouping
    of an index; work.cl moves a store after the variable of its address is written again."""
    path = Path(__file__).parent.parent / "examples" / name
    module = parser.parse(path.read_text(), expand=False, base=path.parent)
    for f in module.functions:
        if f.module is None:
            for block in blockextract.blocks(f, module):
                blockextract.rewrite(block, module, GOLDEN_COVE, seconds=2.0, strict=True)


COPIED = """\
const SHIFT = 8

fn decode(code: ptr<u64>, n: u64) -> u64 {
    var pc: u64 = 0
    var w: u64 = code[0]
    var op: u64 = 0
    var a: u64 = 0
    var s: u64 = 0
    while (pc < n) {
        a = (w >> SHIFT) & 15
        pc += 1
        w = code[pc]
        op = w & 255
        s += a + op
    }
    return s
}
"""


def test_the_copies_of_a_block_are_those_of_its_assembly(monkeypatch: pytest.MonkeyPatch) -> None:
    """A field (rorx then and), a load held in w then read by movzx, a const folded (#694):
    the solver's copies, copies_of on its choice and the block compiled agree."""
    module = parser.parse(COPIED, expand=False)
    f = module.functions[0]
    (block,) = blockextract.blocks(f, module)
    monkeypatch.setattr(blockextract, "_cheaper", lambda after, before: True)  # every choice
    found = blockextract.rewrite(block, module, GOLDEN_COVE, k=2, seconds=5.0, strict=True)
    assert found
    for r in found:
        assert r.choice.modeled == r.choice.copies == r.after.copies, r.text
