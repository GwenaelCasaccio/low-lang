"""std.text and std.utf8 (#285): their own tests, against naive versions, on both targets."""

from __future__ import annotations

import shutil

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level
from cpu_lang.modules import LIB
from cpu_lang.target import AARCH64

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
@pytest.mark.parametrize(("name", "least"), [("text", 6), ("utf8", 4)])
def test_the_library_tests_pass(name: str, least: int, target: str) -> None:
    outcomes, diags, _ = testing.run(LIB / "std" / f"{name}.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) >= least and all(o.ok for o in outcomes), outcomes
