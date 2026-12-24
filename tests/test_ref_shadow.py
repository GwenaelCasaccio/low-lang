"""&x where a local x hides a function or a global x (#727): the local's slot, on both targets."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64

needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)

SOURCE = """
global total: u64 = 7

fn named(n: u64) -> u64 {
    return n + 1
}

fn bump(c: ptr<u64>) {
    c[0] = c[0] + 1
}

fn f() -> u64 {
    var named: u64 = 0
    bump(&named)
    var total: u64 = 10
    bump(&total)
    return named * 100 + total
}

test "a local hides a function or a global of its name" {
    assert(f() == 111)
    assert(named(1) == 2)
    assert(total == 7)
}
"""


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_a_local_hides_a_function_or_a_global(tmp_path: Path, target: str) -> None:
    """aarch64 took the function's address (adrp x1, named): the store wrote into the code."""
    path = tmp_path / "t.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes
