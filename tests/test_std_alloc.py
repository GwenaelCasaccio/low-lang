"""#273: std.alloc, an allocator written in the language on mmap: explicit heap, sized dealloc,
None when the heap's cap or the kernel refuses."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import cli, codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.modules import LIB
from cpu_lang.target import AARCH64

ALLOC = LIB / "std" / "alloc.cl"
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)


@pytest.mark.parametrize("target", [pytest.param("x86_64", marks=needs_cc), pytest.param("aarch64", marks=needs_qemu)])
def test_std_alloc_tests_pass(target: str) -> None:
    outcomes, _, _ = testing.run(ALLOC, target=target)
    assert len(outcomes) == 7 and all(o.ok for o in outcomes), outcomes


NODE = """\
import std.alloc

struct Node {
    val: u64
    next: u64
}

fn get(h: ptr<Heap>) -> Option<ptr<Node>> {
    return alloc(Node, h, 1)
}

fn put(h: ptr<Heap>, p: ptr<Node>) {
    dealloc(Node, h, p, 1)
}
"""


def _code(name: str) -> list[str]:
    program, diags = sema.analyze(parser.parse(NODE, base=Path.cwd()))
    assert not [d for d in diags if d.level is Level.ERROR], diags
    text = codegen.generate(program)
    body = text[text.index(f"\n{name}:") : text.index(f".size {name},")]
    lines = [line.split("#")[0].strip() for line in body.split("\n")[2:]]
    return [line for line in lines if line and not line.startswith(".")]


def test_the_fast_path_has_no_frame() -> None:
    """A block taken from its free list: no push, no stack, the slow path a tail jump."""
    code = _code("alloc__Node")
    assert not [c for c in code if c.startswith(("push", "pop", "sub rsp", "call"))], code
    assert code.count("jmp _alloc_slow__Node") == 2
    assert len(code) <= 40, code
    put = _code("dealloc__Node")
    assert not [c for c in put if c.startswith(("push", "pop", "sub rsp", "call"))], put
    assert "jmp _heap_unmap" in put


LIST = """\
import std.alloc

struct Node {
    val: u64
    next: ptr<Node>
}

// a list of n nodes, summed, freed: no libc, the heap capped at 64 Mio
fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    var h: Heap
    if (heap_init(&h, 1 << 26) == 0) {
        return 90
    }
    var head: ptr<Node> = ptr<Node>(0)
    var i: u64 = 1
    while (i <= 100000) {
        var n: ptr<Node> = alloc_or_exit(Node, &h, 1)
        n[0].val = i
        n[0].next = head
        head = n
        i += 1
    }
    var sum: u64 = 0
    while (u64(head) != 0) {
        var next: ptr<Node> = head[0].next
        sum += head[0].val
        dealloc(Node, &h, head, 1)
        head = next
    }
    var refused: Option<ptr<u8>> = alloc(u8, &h, 1 << 27)
    heap_release(&h)
    if (refused.tag == Option.Some) {
        return 91
    }
    if (sum != 5000050000) {
        return 92
    }
    return 7
}
"""


@pytest.mark.parametrize("target", [pytest.param("x86_64", marks=needs_cc), pytest.param("aarch64", marks=needs_qemu)])
def test_a_program_allocating_without_the_libc(tmp_path: Path, target: str) -> None:
    src = tmp_path / "list.cl"
    src.write_text(LIST)
    exe = tmp_path / "list"
    cli.build(src, exe, obj=False, debug=False, uarch=None, target=target, overflow_check=False)
    assert cli._LIBC[src] == ([], True)
    runner = AARCH64.emulator if target == "aarch64" else ()
    assert subprocess.run([*runner, str(exe)], check=False).returncode == 7
    assert b"libc.so" not in exe.read_bytes()


@pytest.mark.parametrize(
    ("target", "key"), [("x86_64", "golden_cove"), ("x86_64", "gracemont"), ("aarch64", "neoverse_n2")]
)
def test_the_fast_path_contract_holds(target: str, key: str) -> None:
    """heap_churn: a block taken then given back, n times; the heap on a global, no system call."""
    from cpu_lang import variants
    from cpu_lang.sim import analyze_loop
    from cpu_lang.target import TARGETS
    from cpu_lang.uarch import UARCHS

    ua = UARCHS[key]
    module = parser.parse(ALLOC.read_text(), expand=False, base=ALLOC.parent)
    module, _ = parser.select_variants(module, variants.Machine(target, ua.key))
    program, diags = sema.analyze(parser.expand_module(module), target=TARGETS[target])
    assert not [d for d in diags if d.level is Level.ERROR], diags
    fn = program.function("heap_churn")
    assert fn is not None
    (loop,) = fn.loops()
    report = analyze_loop(fn, loop, ua, program=program)
    mine = [e for e in report.expects if e.expect.uarch == key]
    assert len(mine) == 1 and mine[0].ok, report.expects
