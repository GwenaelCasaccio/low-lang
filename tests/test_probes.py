"""Stack probes (#375): an on-stack array that could jump over the guard is probed page by page;
one smaller than the guard is not, and lands in the guard past the end of the stack."""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, exprs, parser, probes, sema, testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64, X86_64

from .conftest import EXAMPLES

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
TARGETS = [pytest.param("x86_64", marks=needs_cc), pytest.param("aarch64", marks=needs_qemu)]
EXAMPLE = EXAMPLES / "stack_probe.cl"

# a thread of 64 Kio that recurses, each level taking an array: past the end of its stack
DEEP = """import std.thread

fn down(depth: u64) -> u64 {{
    var buf: [u64; {n}] on stack @max({n})
    buf[0] = depth
    var s: u64 = buf[0]
    if (depth > 0) {{
        s += down(depth - 1)
    }}
    return s
}}

fn work(out: ptr<u64>) {{
    out[0] = down(4)
}}

test "trop profond" {{
    var r: u64 = 0
    scope {{
        spawn(stack = 65536) work(&r)
    }}
    assert(r == 10)
}}
"""


def _asm(source: str, target: str = "x86_64") -> str:
    program, diags = sema.analyze(parser.parse(source), target=AARCH64 if target == "aarch64" else X86_64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return codegen.generate(program, "t.cl")


def _function(text: str, name: str) -> list[str]:
    body = text.split(f"\n{name}:\n", 1)[1].split(f".size {name}", 1)[0]
    code = [line.split(" # ")[0].split(" // ")[0].strip() for line in body.splitlines()]
    return [c for c in code if c and not c.startswith(("#", "."))]


@pytest.mark.parametrize("target", TARGETS)
def test_the_example_runs(target: str) -> None:
    outcomes, diags, _ = testing.run(EXAMPLE, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("n", [65536, 262144], ids=["sous-la-garde", "sonde"])
def test_past_the_stack_it_traps(tmp_path: Path, target: str, n: int) -> None:
    """The acceptance: an array past the end of a thread's stack stops at the guard, a SIGSEGV
    and not a corruption. 512 Kio (less than the guard): the sub lands in it; 2 Mio (more): the
    probes walk down to it."""
    path = tmp_path / "deep.cl"
    path.write_text(DEEP.format(n=n))
    outcomes, _, _ = testing.run(path, target=target)
    assert [o.ok for o in outcomes] == [False], outcomes
    assert outcomes[0].detail.startswith("signal 11"), outcomes


def test_under_the_guard_nothing_is_probed() -> None:
    text = EXAMPLE.read_text()
    x86 = _asm(text)
    assert not [c for c in _function(x86, "light") if c.endswith(", 0") and c.startswith("mov qword ptr")]
    heavy = _function(x86, "heavy")
    assert sum(1 for c in heavy if c.startswith("mov qword ptr [") and c.endswith("], 0")) == 1, heavy
    assert any(c.startswith("sub ") and c.endswith(", 4096") for c in heavy), heavy
    a64 = _asm(text, "aarch64")
    assert not [c for c in _function(a64, "light") if c.startswith("str xzr")]
    assert sum(1 for c in _function(a64, "heavy") if c.startswith("str xzr, [")) == 1


def test_the_rule_is_said() -> None:
    sites = {f.name: [w for _, _, w in f.sites] for f in sema.front(parser.parse(EXAMPLE.read_text()))[0].functions}
    assert sites["light"] == ["524351 octets au plus, moins que la garde (1024 Kio) : pas de sondage"]
    probed = "2097215 octets au plus, la garde en a 1024 Kio : sondé, une écriture par page (4096 octets)"
    assert sites["heavy"] == [probed]


def test_a_target_without_guard_probes_everything() -> None:
    """stack_guard = 0 (a system that commits its stack page by page): every array is probed."""
    windows = dataclasses.replace(X86_64, stack_guard=0)
    probed = probes.insert(parser.parse(EXAMPLE.read_text()), windows, exprs.ELEM_SIZE)
    light = next(f for f in probed.functions if f.name == "light")
    assert any("sondé" in w for _, _, w in light.sites), light.sites


def test_a_count_past_max_still_goes_to_the_trap(tmp_path: Path) -> None:
    """The probes stop at @max: more elements than that reach stack_alloc's test (ud2), not a
    probe past the guard."""
    path = tmp_path / "over.cl"
    path.write_text(
        "fn big(n: u64) -> u64 {\n"
        "    var buf: [u64; n] on stack @max(262144)\n"
        "    buf[0] = n\n"
        "    return buf[0]\n"
        "}\n\n"
        'test "trop" {\n'
        "    assert(big(300000) == 300000)\n"
        "}\n"
    )
    if shutil.which("cc") is None:
        pytest.skip("cc absent")
    outcomes, _, _ = testing.run(path, target="x86_64")
    assert [o.ok for o in outcomes] == [False], outcomes
    assert outcomes[0].detail.startswith("signal 4"), outcomes
