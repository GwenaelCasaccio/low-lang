"""#86: `@expect(leaks == 0)` and `@expect(use_after_free == 0)` before fn, on one run of the
function with its @data (sim/allocs.py)."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import parser, sema
from cpu_lang.cli import app
from cpu_lang.ir import Level, Program
from cpu_lang.parser import ParseError
from cpu_lang.sim import allocs
from cpu_lang.target import AARCH64, X86_64

from .conftest import EXAMPLES

HEAD = """import std.alloc
import std.arena

struct Node {
    v: u64
    next: u64
}
"""


def _program(source: str, target: str) -> Program:
    program, diags = sema.analyze(
        parser.parse(HEAD + source, base=EXAMPLES), target=AARCH64 if target == "aarch64" else X86_64
    )
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program


def _values(source: str, target: str, name: str) -> dict[str, int | None]:
    program = _program(source, target)
    fn = program.function(name)
    assert fn is not None
    return {str(c.contract.metric): c.value for c in allocs.check(program, fn)}


TARGETS = pytest.mark.parametrize("target", ["x86_64", "aarch64"])

FREED = """
@expect(leaks == 0)
@expect(use_after_free == 0)
@data(n = 10)
fn churn(n: u64) -> u64 {
    var h: Heap
    heap_init(&h, 1 << 20)
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var p: ptr<Node> = alloc_or_exit(Node, &h, 1)
        p[0].v = i
        s += p[0].v
        dealloc(Node, &h, p, 1)
    }
    return s
}
"""


@TARGETS
def test_a_function_that_frees_each_block_keeps_its_contracts(target: str) -> None:
    assert _values(FREED, target, "churn") == {"leaks": 0, "use_after_free": 0}


@TARGETS
def test_a_forgotten_free_in_the_loop_is_one_leak_per_turn(target: str) -> None:
    forgot = FREED.replace("        dealloc(Node, &h, p, 1)\n", "")
    assert _values(forgot, target, "churn") == {"leaks": 10, "use_after_free": 0}


@TARGETS
def test_heap_release_gives_the_small_blocks_back(target: str) -> None:
    released = FREED.replace("        dealloc(Node, &h, p, 1)\n", "").replace(
        "    return s\n", "    heap_release(&h)\n    return s\n"
    )
    assert _values(released, target, "churn")["leaks"] == 0


@TARGETS
def test_a_read_after_dealloc_is_a_use_after_free(target: str) -> None:
    late = """
@expect(use_after_free == 0)
@data(n = 10)
fn late(n: u64) -> u64 {
    var h: Heap
    heap_init(&h, 1 << 20)
    var p: ptr<Node> = alloc_or_exit(Node, &h, 1)
    p[0].v = n
    dealloc(Node, &h, p, 1)
    var r: u64 = p[0].v
    heap_release(&h)
    return r
}
"""
    assert _values(late, target, "late") == {"use_after_free": 1}


@TARGETS
def test_a_double_free_counts_as_a_use_after_free(target: str) -> None:
    twice = """
@expect(use_after_free == 0)
fn twice() {
    var h: Heap
    heap_init(&h, 1 << 20)
    var p: ptr<Node> = alloc_or_exit(Node, &h, 1)
    dealloc(Node, &h, p, 1)
    dealloc(Node, &h, p, 1)
}
"""
    assert _values(twice, target, "twice") == {"use_after_free": 1}


@TARGETS
def test_a_pointer_kept_across_arena_reset_is_a_use_after_free(target: str) -> None:
    arena = """
@expect(leaks == 0)
@expect(use_after_free == 0)
@data(n = 4)
fn build(n: u64) -> u64 {
    var h: Heap
    heap_init(&h, 1 << 20)
    var ar: Arena
    arena_init(&ar, &h, 4096)
    var o: Option<ptr<Node>> = arena_alloc(Node, &ar, 1)
    var first: ptr<Node> = ptr<Node>(u64(o.Some))  // par un u64 : hors de regions.py (#78)
    first[0].v = n
    arena_reset(&ar)
    var s: u64 = first[0].v
    arena_free(&ar)
    return s
}
"""
    assert _values(arena, target, "build") == {"leaks": 0, "use_after_free": 1}
    fixed = arena.replace("    arena_reset(&ar)\n    var s: u64 = first[0].v\n", "    var s: u64 = first[0].v\n")
    assert _values(fixed, target, "build") == {"leaks": 0, "use_after_free": 0}
    kept = fixed.replace("    arena_free(&ar)\n", "")
    assert _values(kept, target, "build") == {"leaks": 1, "use_after_free": 0}  # the arena's block


def test_malloc_and_free_of_the_libc_are_followed() -> None:
    libc = """
extern fn malloc(n: u64) -> ptr<u64>
extern fn free(p: ptr<u64>)

@expect(leaks == 0)
@expect(use_after_free == 0)
@data(n = 3)
fn libc(n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var p: ptr<u64> = malloc(64)
        p[0] = i
        s += p[0]
        free(p)
    }
    return s
}
"""
    assert _values(libc, "x86_64", "libc") == {"leaks": 0, "use_after_free": 0}
    assert _values(libc.replace("        free(p)\n", ""), "x86_64", "libc") == {"leaks": 3, "use_after_free": 0}


def test_the_contract_compares_with_a_number() -> None:
    with pytest.raises(ParseError, match="se compare à un nombre"):
        parser.parse("@expect(leaks == ports)\nfn f() {\n}\n")


def test_cpu_lang_sim_reports_the_line_of_the_leak(tmp_path: Path) -> None:
    src = tmp_path / "leak.cl"
    src.write_text(HEAD + FREED.replace("        dealloc(Node, &h, p, 1)\n", ""))
    result = CliRunner().invoke(app, ["sim", "--strict", str(src)])
    assert result.exit_code == 1, result.output
    assert "@expect(leaks == 0) : 10" in result.output
    assert "alloué ligne 17 (16 o)" in result.output  # the alloc_or_exit, line 17 of the file
    assert "@expect(use_after_free == 0) : 0" in result.output
