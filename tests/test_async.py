"""#206: async fn and await, a state machine run by poll(&t) (asyncs.py); std.task."""

from __future__ import annotations

import re
import shutil

import pytest

from cpu_lang import codegen, parser, testing
from cpu_lang.ir import IrLoop, Level
from cpu_lang.sim.analysis import analyze_loop
from cpu_lang.sim.interp import _Machine
from cpu_lang.target import AARCH64
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT, Uarch

from .conftest import EXAMPLES, compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
TARGETS = [
    "x86_64",
    pytest.param("aarch64", marks=pytest.mark.skipif(shutil.which(AARCH64.cc) is None, reason="cc aarch64")),
]

READY = """\
import std.option

async fn ready(c: ptr<u64>) -> u64 {
    await until(c[0] != 0)
    return c[0] * 10
}

fn peek(c: ptr<u64>) -> u64 {
    var t: ready.frame = ready(c)
    var r: Option<u64> = poll(&t)
    return u64(r.tag)
}
"""


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
def test_the_example_runs(target: str) -> None:
    outcomes, diags, _ = testing.run(EXAMPLES / "async.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True, True], outcomes


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
def test_std_task_runs_two_tasks_in_turn(target: str) -> None:
    outcomes, diags, _ = testing.run(EXAMPLES.parent / "src" / "cpu_lang" / "lib" / "std" / "task.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_the_assembly_names_each_point_of_resumption() -> None:
    asm = codegen.generate(compile_ok((EXAMPLES / "async.cl").read_text(), base=EXAMPLES))
    assert "# async sum_ready : 1 await ; poll(&t) rend Option<u64>" in asm
    assert "sum_ready.frame.state : 0 début · 1 après le await l.23 · 2 fini" in asm
    assert "# async ping : 1 await ; poll(&t) rend bool (vrai : fini)" in asm
    assert "\nping__task:" in asm  # std.task reaches ping__poll through it


def test_a_frame_holds_the_frame_of_what_it_awaits() -> None:
    module = parser.parse((EXAMPLES / "async.cl").read_text(), base=EXAMPLES)
    (frame,) = [st for st in module.structs if st.name == "sum_ready.frame"]
    assert ("await1", "ready.frame") in frame.fields
    assert frame.expects and frame.expects[0].metric == "frame_bytes"


def test_frame_bytes_is_checked() -> None:
    source = (
        READY
        + "\n@expect(frame_bytes <= 8)\nasync fn twice(c: ptr<u64>) -> u64 {\n"
        + ("    var a: u64 = await ready(c)\n    var b: u64 = await ready(c)\n    return a + b\n}\n")
    )
    _, diags = compile_source(source)
    (error,) = [d for d in diags if d.level is Level.ERROR]
    assert "struct twice.frame: contrat frame_bytes <= 8 non tenu (obtenu" in error.message


@pytest.mark.parametrize("core", [GOLDEN_COVE, GRACEMONT], ids=lambda u: u.key)
def test_the_cost_of_an_await_is_simulated(core: Uarch) -> None:
    program = compile_ok((EXAMPLES / "async.cl").read_text(), base=EXAMPLES)
    for name in ("drive", "pingpong"):
        fn = program.function(name)
        assert fn is not None
        loop = next(n for n in fn.body if isinstance(n, IrLoop))
        report = analyze_loop(fn, loop, core, program=program)
        assert 5 < report.cycles_per_iter < 80, (name, report.cycles_per_iter)


POLLING = """\
fn f(c: ptr<u64>) -> u64 {
    var t: ready.frame = ready(c)
    var r: Option<u64> = poll(&t)
    BODY
    return 0
}
"""


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("fn f(c: ptr<u64>) {\n    await until(c[0] != 0)\n}\n", "seulement dans le corps d'un async fn, pas dans f"),
        ("async fn g(n: u64) {\n    yield n\n}\n", "yield n : seulement dans le corps d'un gen fn"),
        (READY + "fn f(c: ptr<u64>) -> u64 {\n    var x: u64 = ready(c)\n    return x\n}\n",
         "un async fn ne s'appelle pas ; crée sa frame"),
        ("async fn a(c: ptr<u64>) {\n    await b(c)\n}\nasync fn b(c: ptr<u64>) {\n    await a(c)\n}\n",
         "s'attend lui-même"),
        ("fn h(c: ptr<u64>) -> u64 {\n    return 1\n}\nasync fn g(c: ptr<u64>) {\n    await h(c)\n}\n",
         "h n'est pas un async fn"),
        (READY + "async fn g(c: ptr<u64>) {\n    var x: u32 = 0\n    x = await ready(c)\n}\n",
         "x doit être un u64, ce que rend ready"),
        ("async fn v(c: ptr<u64>) {\n    return\n}\nasync fn g(c: ptr<u64>) {\n    var x: u64 = await v(c)\n}\n",
         "v ne rend pas de valeur"),
        ("struct P { x: u64, y: u64 }\nasync fn g(n: u64) -> P {\n    return\n}\n",
         "poll rend un Option d'un scalaire"),
        ("async fn g(n: u64) -> u64 {\n    return n\n}\n", "poll(&t) rend un Option<u64> ; import std.option"),
        (READY + POLLING.replace("BODY", "r = poll(c)"), "poll prend l'adresse d'une frame d'async fn, poll(&g)"),
        (READY + POLLING.replace("BODY", "var u: ready.frame = t"), "une frame d'async fn ne se copie pas"),
        ("@expect(frame_bytes <= 8)\nfn f(n: u64) -> u64 {\n    return n\n}\n",
         "frame_bytes borne la frame d'un async fn"),
    ],
)  # fmt: skip
def test_what_is_refused(source: str, message: str) -> None:
    with pytest.raises(parser.ParseError, match=re.escape(message)):
        parser.parse(source)


def test_a_narrow_store_in_a_qword_never_written_is_kept() -> None:  # #609
    m = _Machine([])
    m.narrow_store(0x1003, 1, 7)
    assert m.load(0x1003, 1) == 7
    assert m.load(0x1000, 8) == 7 << 24


def test_a_call_through_a_local_survives_inlining() -> None:
    source = (
        "fn twice(x: u64) -> u64 {\n    return 2 * x\n}\n"
        "@inline\nfn apply(f: fn(u64) -> u64, x: u64) -> u64 {\n    var g: fn(u64) -> u64 = f\n    return g(x)\n}\n"
        "fn h(x: u64) -> u64 {\n    return apply(&twice, x) + 1\n}\n"
    )
    compile_ok(source)


def test_a_cast_to_a_function_pointer_or_a_frame_pointer_parses() -> None:
    source = READY + (
        "fn f(p: u64, c: ptr<u64>) -> u64 {\n    var g: ptr<fn(u64) -> bool> = ptr<fn(u64) -> bool>(p)\n"
        "    var q: ptr<ready.frame> = ptr<ready.frame>(p)\n    return u64(q) + u64(g) + c[0]\n}\n"
    )
    compile_ok(source)


def test_a_for_loop_in_a_generator_resumed_by_next() -> None:
    source = (
        "import std.option\ngen fn up(n: u64) -> u64 {\n    for (var i: u64 = 0; i < n; i += 1) {\n        yield i\n"
        "    }\n}\nfn f(n: u64) -> u64 {\n    var g: up.frame = up(n)\n    var r: Option<u64> = next(&g)\n"
        "    return r.Some\n}\n"
    )
    compile_ok(source)
