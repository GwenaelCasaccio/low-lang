"""A global array's pointer kept in memory: its address is recomputed (`lea t, [rip + G]`),
not reloaded from the stack, since it never changes."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

NAMES = [f"v{i}" for i in range(16)]  # more than the registers: G, read once, goes to the stack

SOURCE = (
    """global G: [u64; 4] = [10, 20, 30, 40]

fn pick(x: u64) -> u64 {
"""
    + "".join(f"    var {v}: u64 = x * {i + 2}\n" for i, v in enumerate(NAMES))
    + "    var i: u64 = x & 3\n    var r: u64 = G[i]\n"
    + "    return r + "
    + " + ".join(f"{v} * {v}" for v in NAMES)
    + " - x * x * "
    + str(sum((i + 2) ** 2 for i in range(len(NAMES))))
    + """
}

test "adresse d'une globale recalculée" {
    assert(pick(0) == 10)
    assert(pick(2) == 30)
    assert(pick(7) == 40)
}
"""
)


def test_the_address_is_recomputed() -> None:
    program, diags = sema.analyze(parser.parse(SOURCE))
    assert not diags, diags
    f = program.function("pick")
    assert f is not None
    text = codegen.generate(program, "a.cl")
    body = text[text.index("pick:") :]
    if "G" not in f.allocated or "pile" not in f.allocated["G"]:
        pytest.skip(f"G n'est pas en pile ici : {f.allocated.get('G')}")
    lines = body.splitlines()
    at = next(k for k, line in enumerate(lines) if line.strip().startswith("#") and "r = G[i]" in line)
    reads = lines[at + 1 : at + 4]  # the statement's instructions
    assert any("lea" in line and "rip + G]" in line for line in reads), reads
    assert not any("mov" in line and "rsp" in line and "G" in line.split("#")[0] for line in reads)


@needs_cc
def test_it_runs(tmp_path: Path) -> None:
    path = tmp_path / "g.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path)
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes
