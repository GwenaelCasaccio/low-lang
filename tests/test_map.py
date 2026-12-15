"""std.map (#282): Map<K, V>, control bytes compared by groups of 16, and what it asked of the compiler."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import codegen, parser, testing, variants
from cpu_lang.cli import app
from cpu_lang.ir import Level
from cpu_lang.modules import LIB
from cpu_lang.sema import analyze
from cpu_lang.sim import analyze_loop
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import UARCHS

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
MAP = LIB / "std" / "map.cl"
TARGETS = ["x86_64", "aarch64"]


def _passes(path: Path, target: str, count: int) -> None:
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == count
    assert all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
def test_library_tests(target: str) -> None:
    _passes(MAP, target, 6)


@pytest.mark.parametrize("core", ["golden_cove", "gracemont", "neoverse_n2"])
def test_contracts(core: str) -> None:
    """A lookup, found and absent: the model follows the real paths, and the bounds hold."""
    target = AARCH64 if core == "neoverse_n2" else X86_64
    module = parser.parse(MAP.read_text(), expand=False, base=MAP.parent)
    module, _ = parser.select_variants(module, variants.Machine(target.name, core))
    program, diags = analyze(parser.expand_module(module), target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    checked = 0
    for name in ("map_hits", "map_misses"):
        fn = program.function(name)
        assert fn is not None
        (loop,) = fn.loops()
        report = analyze_loop(fn, loop, UARCHS[core], program=program)
        assert all(e.ok for e in report.expects), report.expects
        checked += len(report.expects)
    assert checked == 2


def test_a_lookup_of_an_integer_key_calls_nothing() -> None:
    """The hash, the comparison and the first group are copied in map_get; the rest is a tail jump."""
    asm = codegen.generate(compile_ok(MAP.read_text()))
    body = asm[asm.index("\nmap_get__u64_u64:") : asm.index(".size map_get__u64_u64,")]
    code = re.sub(r"#.*", "", body)
    assert "call" not in code
    assert "jmp _map_get_next__u64_u64" in code
    assert not re.search(r"\b(push|pop|rsp)\b", code)  # a leaf: no frame, nothing in memory


NO_HASH = """
import std.map
struct P { x: u64 }
fn f(m: ptr<Map<P, u64>>) {
    map_init(P, u64, m)
}
"""


def test_a_key_without_hash_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "p.cl"
    path.write_text(NO_HASH)
    result = CliRunner().invoke(app, ["asm", str(path)])
    assert result.exit_code != 0
    assert "impl Hash for P" in " ".join(result.output.split())


OUT_OF_MEMORY = """
import std.map
global MEM: [u64; 512]

fn main() -> i32 {
    var h: Heap
    heap_init_in(&h, ptr<u8>(&MEM[0]), 4096)
    var m: Map<u32, u32>
    map_init(u32, u32, &m)
    var i: u32 = 0
    while (i < 10000) {
        map_put_or_exit(u32, u32, &m, &h, i, i)
        i += 1
    }
    return 0
}
"""


@needs_cc
def test_a_script_stops_when_memory_is_refused(tmp_path: Path) -> None:
    path, exe = tmp_path / "oom.cl", tmp_path / "oom"
    path.write_text(OUT_OF_MEMORY)
    built = CliRunner().invoke(app, ["build", str(path), "-o", str(exe)])
    assert built.exit_code == 0, built.output
    run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=20, check=False)
    assert run.returncode == 12
    assert run.stderr == "std.map: mémoire refusée (plafond du tas ou noyau)\n"


# --- what it asked of the compiler -----------------------------------------------------------

SIZES = """
import std.option
struct Slot(comptime K: type, comptime V: type) { key: K, value: V }
fn bytes(comptime K: type, comptime V: type) -> u64 {
    return size_of(Slot<K, V>) + size_of(ptr<K>)
}
fn set(comptime K: type, comptime V: type, s: ptr<Slot<K, V>>, i: u64, k: K, v: V) {
    @copy
    s[i].key = k
    @copy
    s[i].value = v
}
struct Wide { a: u64, b: u64 }
global A: [Slot<u64, Wide>; 2]
test "size_of d'une struct générique, @copy d'un champ de type T" {
    var small: u64 = bytes(u32, u32)
    var wide: u64 = bytes(u64, Wide)
    assert(small == 16)
    assert(wide == 32)
    var w: Wide
    w.a = 5
    w.b = 6
    set(u64, Wide, &A[0], 1, 9, w)
    assert(A[1].key == 9)
    assert(A[1].value.b == 6)
}
"""


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
def test_generic_struct_as_a_type_argument(tmp_path: Path, target: str) -> None:
    path = tmp_path / "sizes.cl"
    path.write_text(SIZES)
    _passes(path, target, 1)


SEEK = """
@inline
fn seek(a: ptr<u64>, x: u64) -> u64 {
    var i: u64 = 0
    while (i < 8) {
        if (a[i] == x) {
            return i
        }
        i += 1
    }
    return 8
}
fn f(a: ptr<u64>, x: u64) -> u64 {
    var p: u64 = seek(a, x)
    var q: u64 = seek(a, p)
    var r: u64 = seek(a, q)
    var s: u64 = seek(a, r)
    var t: u64 = seek(a, s)
    return t
}
"""


def test_a_return_in_an_inlined_loop_keeps_the_live_ranges() -> None:
    """Its jump goes forward, like a break: the variables of one copy leave their registers to the next."""
    asm = codegen.generate(compile_ok(SEEK))
    body = re.sub(r"#.*", "", asm[asm.index("\nf:") : asm.index(".size f,")])
    assert "rsp" not in body and "push" not in body


AT_THE_RETURN = """
fn f(a: ptr<u64>, b: u64, c: u64, d: u64, e: u64) -> (u64, u64) {
    var i: u64 = b * 3
    var j: u64 = c * 5
    var k: u64 = d ^ e
    if (a[i] == j) {
        return (a[k + 1] * 7, a[j + 2] + i)
    }
    return (a[b] + c + d + e + i + j + k, 0)
}
test "un return peut prendre le registre de toute variable qu'il ne lit pas" {
    var t: [u64; 64]
    for (var n: u64 = 0; n < 64; n += 1) { t[n] = n + 4 }
    var p: ptr<u64> = &t[0]
    var (x: u64, y: u64) = f(p, 2, 2, 12, 5)
    assert(x == 98)
    assert(y == 22)
    var (z: u64, w: u64) = f(p, 2, 3, 12, 5)
    assert(z == 56)
    assert(w == 0)
}
fn mix(x: u64, a: ptr<u64>) -> u64 {
    var h: u64 = x
    h = h ^ (h >> 3)
    h = h - (h & 5)
    h = h + a[h & 7]
    h |= h + 1
    h &= h - 1
    return h
}
test "x = x op (... x ...), sur place" {
    var t: [u64; 8]
    for (var n: u64 = 0; n < 8; n += 1) { t[n] = n * 10 }
    var r: u64 = mix(100, &t[0])
    assert(r == %d)
}
"""


def _mix(h: int) -> int:
    h ^= h >> 3
    h -= h & 5
    h += (h & 7) * 10
    h |= h + 1
    return h & (h - 1)


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
def test_registers_at_a_return_and_updates_in_place(tmp_path: Path, target: str) -> None:
    path = tmp_path / "returns.cl"
    path.write_text(AT_THE_RETURN % _mix(100))
    _passes(path, target, 2)
