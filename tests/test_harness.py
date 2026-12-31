"""#294: the harness of `cpu-lang test`, written in cpu-lang, without a C compiler nor the libc."""

from __future__ import annotations

import os
import shutil
import struct
from pathlib import Path

import pytest

from cpu_lang import bench, benchrun, harness, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64, TARGETS

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.cc, AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
both = pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])


def _run(tmp_path: Path, source: str, target: str) -> tuple[list[testing.Outcome], str]:
    path = tmp_path / "t.cl"
    path.write_text(source)
    outcomes, diags, output = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return outcomes, output


ALONE = """import std.sys

fn copy_u8(x: u64) -> u64 {                  // un nom du harnais aussi
    return x + 1
}

@data(a.len = 5, b = 3, x = 2)
fn past(a: slice<u8>, b: u64, x: f64) -> u64 {
    return u64(a[b + 2])
}

@data(a.len = 5, b = 3)
fn inside(a: slice<u8>, b: u64) -> u64 {
    return u64(a[b + 1])
}

@bounds(check)
fn at(a: slice<u64>, i: u64) -> u64 {
    return a[i]
}

test "passe" {
    assert(copy_u8(1) == 2)
}

test "écrit sans fin de ligne" {
    sys_write(1, "exit 1 0", 8)
    sys_write(2, "line 3", 6)
}

test "faux" {
    var x: u64 = copy_u8(1)
    assert(x == 3)
}

test "plante" {
    var p: ptr<u64> = ptr<u64>(8)
    assert(p[0] == 0)
}

test "borne" {
    var a: [u64; 4]
    a[0] = 1
    assert(at(a[..], 4) == 0)
}

test "sort" {
    sys_exit_group(7)
}

test "encore" {
    assert(copy_u8(2) == 3)
}
"""


@both
def test_each_way_a_test_ends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str) -> None:
    """With as (it builds elfas, once), ld and the emulator alone in the PATH: no C compiler."""
    machine = TARGETS[target]
    tools = tmp_path / "bin"
    tools.mkdir()
    for tool in (machine.assemble[0], machine.linker, *machine.emulator[:1]):
        (tools / tool).symlink_to(shutil.which(tool) or tool)
    monkeypatch.setenv("PATH", str(tools))
    outcomes, output = _run(tmp_path, ALONE, target)
    assert [(o.name, o.ok, o.detail) for o in outcomes] == [
        ("passe", True, ""),
        ("écrit sans fin de ligne", True, ""),
        ("faux", False, "ligne 33 : assert(x == 3)"),
        ("plante", False, "signal 11 (plantage)"),
        ("borne", False, "ligne 19 : indice 4 hors de la tranche (longueur 4), bounds(check)"),
        ("sort", False, "ligne 0 : assert(?)"),
        ("encore", True, ""),
        ("@data past", False, "accès après la fin de 'a' (a.len = 5), 0 o plus loin"),
        ("@data inside", True, ""),
    ]
    assert output == "exit 1 0"


LIBC = """import std.libc

test "tampon de la libc" {
    printf("sans fin de ligne")
}

test "abort" {
    printf("perdu")
    abort()
}

test "alloue" {
    var p: ptr<u8> = malloc(100)
    p[99] = 7
    printf(" %d", i32(p[99]))
    assert(p[99] == 8)
}
"""


@both
def test_a_program_that_calls_the_libc(tmp_path: Path, target: str) -> None:
    outcomes, output = _run(tmp_path, LIBC, target)
    assert [(o.ok, o.detail) for o in outcomes] == [
        (True, ""),
        (False, "signal 6 (plantage)"),
        (False, "ligne 16 : assert(p[99] == 8)"),
    ]
    assert output == "sans fin de ligne 7"  # abort empties nothing, as in C


def test_a_missing_tool_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    path = tmp_path / "t.cl"
    path.write_text(LIBC)
    with pytest.raises(testing.TestError, match=r"cc introuvable : le programme appelle la libc \(malloc\)"):
        testing.run(path)
    path.write_text(ALONE)
    with pytest.raises(testing.TestError, match="ld introuvable : il lie les tests"):
        testing.run(path)


def test_only_the_harness_names_are_seen_by_the_linker() -> None:
    seen = {
        line.split()[1]
        for line in harness.engine("x86_64", "tests.cl").splitlines()
        if line.strip().startswith(".globl ")
    }
    assert seen == {
        "cl_bounds",
        "cl_lengths",
        "cl_shape",
        "cl_misaligned",
        "cl_place",
        "cl_main",
        "cl_site",
        "cl_guard_alloc",
        "cl_guard_free",  # the guard heap of std.alloc (#85)
    }


CALLED = """global calls: [u64; 2]

@data(a = uniform(1, 9), b.offset = 36, n = 100, k = 2, d = 3)
fn scale(a: ptr<u32>, b: ptr<u32>, n: u64, k: u64, d: f32) -> f64 {
    for (var i: u64 = 0; i < n; i += 1) {
        b[i] = a[i] * u32(k)
    }
    calls[0] += 1
    return f64(d) + f64(calls[0])
}

@data(n = 10)
fn last(a: ptr<u64>, n: u64) -> ptr<u64> {
    for (var i: u64 = 0; i < n; i += 1) {
        a[i] = i
    }
    return &a[n]
}

@data(n = 1)
fn crash(n: u64) -> u64 {
    var p: ptr<u64> = ptr<u64>(8)
    return p[n]
}

@data(n = 2000, threads = 2)
fn together(a: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        atomic_add(a[0], 1)
    }
}
"""


def _whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str, name: str) -> bench.Whole:
    """Built and run with as, ld and the emulator alone in the PATH."""
    machine = TARGETS[target]
    (tools := tmp_path / "bin").mkdir()
    for tool in (machine.assemble[0], machine.linker, *machine.emulator[:1]):
        (tools / tool).symlink_to(shutil.which(tool) or tool)
    monkeypatch.setenv("PATH", str(tools))
    program, diags = sema.analyze(parser.parse(CALLED), target=TARGETS[target])
    assert not [d for d in diags if d.level is Level.ERROR], diags
    fn = program.function(name)
    assert fn is not None
    return bench.build_whole(program, fn, tmp_path)


@both
def test_the_values_of_a_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str) -> None:
    """Each call starts from the same globals and buffers; a float comes back from its own register."""
    whole = _whole(tmp_path, monkeypatch, target, "scale")
    results, buffers = benchrun.returned(whole.run(benchrun.VALUES, 3, 1), whole.call)
    assert results == [struct.pack("<d", 4.0)] * 3
    a, b = whole.call.buffers
    assert b.offset == 36
    read = struct.unpack(f"<{len(a.contents) // 4}I", buffers[: len(a.contents)])
    written = struct.unpack("<100I", buffers[len(a.contents) : len(a.contents) + 400])
    assert written == tuple(2 * x for x in read[:100])


@both
def test_a_returned_address_is_a_place_in_a_buffer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    whole = _whole(tmp_path, monkeypatch, target, "last")
    results, _ = benchrun.returned(whole.run(benchrun.VALUES, 1, 1), whole.call)
    assert results == [struct.pack("<Q", 1 << 48 | 80)]


@both
def test_a_crash_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str) -> None:
    whole = _whole(tmp_path, monkeypatch, target, "crash")
    with pytest.raises(bench.BenchError, match="exécution échouée"):
        whole.run(benchrun.VALUES, 1, 1)


@both
def test_threads_without_the_libc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str) -> None:
    cpus = sorted(os.sched_getaffinity(0))[:2]
    if len(cpus) < 2:
        pytest.skip("un seul CPU")
    whole = _whole(tmp_path, monkeypatch, target, "together")
    run = benchrun.timed(whole.run(benchrun.TIME, 3, 3, cpus=cpus))
    assert run.ticks > 0 and run.cycles > 0 and run.counts == ()


def test_the_median_trial_and_the_counts_per_call() -> None:
    """Trials of 1.0, 4.0 and 2.0 cycles per tick; the empty call's events are taken off."""
    half = benchrun.CHAIN // 2
    report = (
        f"empty 30\ntrial 100 {2 * half} 8000000 {2 * half} 8000000\ntrial 100 {half // 2} 1 {half // 2} 1\n"
        f"trial 100 {half} 4000000 {half} 4000000\nrejected 1\n"
        f"base 2000 1000 {benchrun.NONE}\ncount 1020 400 {benchrun.NONE}\nend\n"
    )
    run = benchrun.timed(report.encode(), [benchrun.Group([(0, 0), (0, 1), (0, 5)], 10)])
    assert (run.cycles, run.ghz, run.ticks, run.empty, run.rejected) == (200.0, 4.0, 100.0, 30, 1)
    assert run.counts == ((100.0, 39.0, -1.0),)


WITH_STRUCT = """struct Pair {
    a: u64
    b: u32
}
global pairs: [Pair; 4]

@data(n = 100)
fn add(n: u64) -> u64 {
    for (var i: u64 = 0; i < n; i += 1) {
        pairs[1].a += i
    }
    return pairs[1].a
}

@data(n = 10)
fn again(n: u64) -> u64 {
    for (var i: u64 = 0; i < n; i += 1) {
        pairs[2].a += i
    }
    return pairs[2].a
}
"""


def test_the_engine_leaves_the_structs_of_the_program(tmp_path: Path) -> None:
    """Compiled between two functions of the program, the engine emptied the table of its structs."""
    harness.engine.cache_clear()
    harness.bench_engine.cache_clear()
    program, _ = sema.analyze(parser.parse(WITH_STRUCT))
    for name, total in (("add", 4950), ("again", 45)):
        fn = program.function(name)
        assert fn is not None
        whole = bench.build_whole(program, fn, tmp_path)
        results, _ = benchrun.returned(whole.run(benchrun.VALUES, 2, 1), whole.call)
        assert results == [struct.pack("<Q", total)] * 2
