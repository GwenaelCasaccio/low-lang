"""parallel for (#201): parallel(threads = T, split = S, id = t) for (...) { }."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import parser, sema, testing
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

HEAD = "import std.thread\n\nfn f(p: ptr<u64>) {\n}\n\nfn g(a: ptr<u64>, b: ptr<u64>, m: ptr<u64>, n: u64) {\n"


def _loop(body: str, options: str = "threads = 2") -> str:
    lines = "".join(f"        {x}\n" for x in body.split("; "))
    return f"{HEAD}    parallel({options}) for (var i: u64 = 0; i < n; i += 1) {{\n{lines}    }}\n}}\n"


def _analyze(src: str) -> list[str]:
    _, diags = sema.analyze(parser.parse(src), target=X86_64)
    return [str(d.message) for d in diags if d.level is Level.ERROR]


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_the_three_splits_give_the_same_result(target: str) -> None:
    outcomes, diags, _ = testing.run(EXAMPLES / "parallel.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


@pytest.mark.parametrize(
    ("body", "why"),
    [
        ("a[0] = i", "propre à l'itération"),
        ("a[i] = a[i + 1]", "une autre case peut être en train de changer"),
        ("b[i] = 1; a[i] = b[i + 1]", "une autre case"),
        ("n = i", "chaque thread en a sa copie"),
        ("f(a)", "un appel reçoit un pointeur"),
    ],
)
def test_a_write_not_proven_its_own_is_refused(body: str, why: str) -> None:
    with pytest.raises(ParseError, match=why):
        parser.parse(_loop(body))


@pytest.mark.parametrize(
    "body",
    [
        "b[i] = a[i] + a[i + 1]",  # a is only read
        "var k: u64 = a[i]; k += 1; b[i] = k",  # a variable of the body
        "var x: u64 = a[i]; atomic_add(m[0], x)",
        "lock(m[0]) {; m[1] = m[1] + a[i]; }",
    ],
)
def test_reads_atomics_and_locks_are_free(body: str) -> None:
    assert not _analyze(_loop(body).replace("{;\n", "{\n"))


def test_the_options_are_checked() -> None:
    with pytest.raises(ParseError, match="nombre de threads"):
        parser.parse(_loop("b[i] = 1", "split = static"))
    with pytest.raises(ParseError, match="static, dynamic"):
        parser.parse(_loop("b[i] = 1", "threads = 2, split = chunks(4)"))
    with pytest.raises(ParseError, match="le pas est i"):
        parser.parse(
            HEAD + "    parallel(threads = 2) for (var i: u64 = 0; i < n; i += 2) {\n        b[i] = 1\n    }\n}\n"
        )


@pytest.mark.parametrize(("split", "per_iter"), [("static", 0.0), ("dynamic", 1 / 16)])
def test_dynamic_takes_one_atomic_per_block(split: str, per_iter: float) -> None:
    """atomics_per_iter: 1 / C for dynamic(C), none for static (co-simulation, every thread)."""
    program, _ = sema.analyze(parser.parse((EXAMPLES / "parallel.cl").read_text(), base=EXAMPLES), target=X86_64)
    fn = program.function(f"flat_{split}")
    assert fn is not None
    n = 2048
    r = mpmd.simulate(program, fn, {"n": n}, GRACEMONT, mpmd_cores(GRACEMONT))
    locked = sum(t.locked for t in r.threads[1:])
    assert per_iter <= locked / n <= per_iter + 4 / n + 0.001


def test_the_thread_number_is_named(tmp_path: Path) -> None:
    path = tmp_path / "id.cl"
    path.write_text(
        "import std.thread\n\nfn g(a: ptr<u64>, n: u64) {\n"
        "    parallel(threads = 3, id = t) for (var i: u64 = 0; i < n; i += 1) {\n        a[i] = t\n    }\n}\n\n"
        'test "t" {\n    var a: [u64; 9]\n    g(&a[0], 9)\n    assert(a[0] == 0)\n    assert(a[4] == 1)\n'
        "    assert(a[8] == 2)\n}\n"
    )
    outcomes, diags, _ = testing.run(path, target="x86_64")
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_a_threaded_sum_is_the_same_each_run(target: str) -> None:
    """#202: twenty runs of sum(..., threads = 4) over floats give the same bits; max too."""
    outcomes, diags, _ = testing.run(EXAMPLES / "reduce.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 2 and all(o.ok for o in outcomes), outcomes


def test_each_thread_writes_its_result_on_its_own_line() -> None:
    """No line moves between the worker threads (co-simulation): slot t is 64 bytes from slot t - 1."""
    program, _ = sema.analyze(parser.parse((EXAMPLES / "reduce.cl").read_text(), base=EXAMPLES), target=X86_64)
    fn = program.function("squares_4")
    assert fn is not None
    r = mpmd.simulate(program, fn, {"n": 4096}, GRACEMONT, mpmd_cores(GRACEMONT))
    assert len(r.threads) == 5
    assert all(t.transfers == 0 for t in r.threads[1:])


def test_a_threaded_reduction_is_over_a_range_with_i_as_index() -> None:
    head = "import std.thread\n\nfn g(a: ptr<u64>, n: u64) -> u64 {\n    var s: u64 = 0\n"
    with pytest.raises(ParseError, match="seulement en indice"):
        parser.parse(head + "    s = sum(i in 0..n, threads = 2) a[i] * i\n    return s\n}\n")
    with pytest.raises(ParseError, match="entre 2 et 64"):
        parser.parse(head + "    s = sum(i in 0..n, threads = 99) a[i]\n    return s\n}\n")
