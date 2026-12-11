"""`n < T[x].len` with n on the stack: the index of T[x] (x*3, aside) stays busy until the cmp."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

NAMES = [f"v{i}" for i in range(16)]  # more than the registers: some go to the stack

SOURCE = (
    """struct Tab {
    data: u64
    len: u64
    cap: u64
}

global T: [Tab; 4]

fn probe(x: u64, m: u64) -> u64 {
    var n: u64 = m * 1
"""
    + "".join(f"    var {v}: u64 = x * {i + 2}\n" for i, v in enumerate(NAMES))
    + """    T[x].len = 5
    var r: u64 = 0
    if (n < T[x].len) {
        r = 1
    }
    return r + """
    + " + ".join(f"{v} * {v}" for v in NAMES)
    + " - x * x * "
    + str(sum((i + 2) ** 2 for i in range(len(NAMES))))
    + """
}

test "comparaison avec un champ, variable sur la pile" {
    assert(probe(1, 3) == 1)
    assert(probe(2, 7) == 0)
    assert(probe(3, 4) == 1)
}
"""
)


@needs_cc
def test_spilled_side_does_not_take_the_index_register(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path)
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes


needs_qemu = pytest.mark.skipif(
    shutil.which("qemu-aarch64") is None or shutil.which("aarch64-linux-gnu-gcc") is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)


@needs_qemu
def test_the_same_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes
