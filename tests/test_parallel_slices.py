"""parallel for over slices (#91): `parallel(threads = T) for (&o, x) in zip(c, a) { }`, each
thread on its own sub-slices c[a..b], a[a..b]; no race, decided at compile time."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.bench import mpmd_cores
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.sim import mpmd
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GRACEMONT

from .conftest import EXAMPLES

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)

HEAD = "import std.thread\n\nfn g(c: slice<u64>, a: slice<u64>, w: slice<u64>, p: ptr<u64>, n: u64) {\n"


def _loop(head: str, body: str, options: str = "threads = 2") -> str:
    lines = "".join(f"        {x}\n" for x in body.split("; "))
    return f"{HEAD}    parallel({options}) for {head} {{\n{lines}    }}\n}}\n"


def _errors(src: str) -> list[str]:
    _, diags = sema.analyze(parser.parse(src), target=X86_64)
    return [str(d.message) for d in diags if d.level is Level.ERROR]


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_each_thread_runs_the_loop_on_its_sub_slices(target: str) -> None:
    """zip, enumerate (the index of the whole slice), zip_shortest, a filter, more threads than
    elements, bounds(check): the same result as the loop on one thread."""
    outcomes, diags, _ = testing.run(EXAMPLES / "parallel_slices.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 7 and all(o.ok for o in outcomes), outcomes


def test_no_line_moves_between_the_threads() -> None:
    """races == 0 simulated: the four threads each run a quarter, no line goes from one to another."""
    program, _ = sema.analyze(parser.parse((EXAMPLES / "parallel_slices.cl").read_text(), base=EXAMPLES), target=X86_64)
    fn = program.function("axpy_4")
    assert fn is not None
    r = mpmd.simulate(program, fn, {"c_len": 4096, "a_len": 4096, "b_len": 4096}, GRACEMONT, mpmd_cores(GRACEMONT))
    workers = r.threads[1:]
    assert len(workers) == 4
    assert len({t.instructions for t in workers}) == 1
    assert all(t.transfers == 0 for t in r.threads)


def test_the_thread_loop_is_the_vectorized_one() -> None:
    """Each thread runs the loop of one thread, on its sub-slices: the same vector instructions."""
    program, _ = sema.analyze(parser.parse((EXAMPLES / "parallel_slices.cl").read_text(), base=EXAMPLES), target=X86_64)
    asm = codegen.generate(program)
    worker = next(f.name for f in program.functions if f.name.startswith("__par") and f.name.endswith("axpy_4"))

    def body(name: str) -> str:
        return asm.split(f"\n{name}:")[1].split(f".size {name}", maxsplit=1)[0]

    assert body("axpy_1").count("ymm") == body(worker).count("ymm") > 0


@pytest.mark.parametrize(
    ("head", "body", "why"),
    [
        ("(&o, x) in zip(c, a)", "o = c[0]", "c est coupée entre les threads"),
        ("x in a", "p[0] = x", "par un élément de l'itérateur"),
        ("(i, x) in enumerate(a)", "p[i + 1] = x", "propre à l'itération"),
        ("(i, x) in enumerate(a)", "p[i] = x; o2 = p[i + 1]", "une autre case"),
        ("(&o, x) in zip(c, a)", "n = x", "chaque thread en a sa copie"),
        ("x in chunks<4>(a)", "p[0] = 1", "chunks<4>"),
        ("x in p", "n = 1", "n'est pas une tranche"),
        ("i in 0..n, unroll = 2", "p[i] = 1", "sans option"),
    ],
)
def test_a_write_another_thread_may_touch_is_refused(head: str, body: str, why: str) -> None:
    src = _loop(head, body.replace("o2 = ", "var o2: u64 = "))
    with pytest.raises(ParseError, match=why):
        parser.parse(src)


@pytest.mark.parametrize(
    ("head", "body"),
    [
        ("(&o, x) in zip(c, a)", "o = x + w[0] + n"),  # another slice read, a number
        ("(i, x) in enumerate(a)", "p[i] = x * 2"),  # the index of the whole slice
        ("i in 0..c.len", "c[i] = a[i] + w[i]"),  # a range: a counted loop, slices captured whole
        ("&o in c if o > 3", "o = 3"),
        ("(&o, x) in zip_shortest(c, a)", "o = x; atomic_add(p[0], 1)"),
    ],
)
def test_what_stays_in_the_thread_is_accepted(head: str, body: str) -> None:
    assert not _errors(_loop(head, body))


def test_zip_lengths_are_tested_once_under_bounds_check(tmp_path: Path) -> None:
    path = tmp_path / "zip.cl"
    path.write_text(
        "import std.thread\n\n@bounds(check)\nfn g(c: slice<u64>, a: slice<u64>) {\n"
        "    parallel(threads = 2) for (&o, x) in zip(c, a) {\n        o = x\n    }\n}\n\n"
        'test "t" {\n    var a: [u64; 8]\n    var c: [u64; 8]\n    g(c[..], a[0..7])\n}\n'
    )
    outcomes, diags, _ = testing.run(path, target="x86_64")
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 1 and not outcomes[0].ok
    assert "longueurs différentes (8 et 7)" in str(outcomes[0])
