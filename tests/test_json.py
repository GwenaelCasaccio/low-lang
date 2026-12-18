"""std.json (#429, #430, #431, #433): its own tests, on both targets: against the definition, byte by
byte, and against sums computed by simdjson; and the schemas of bench/json."""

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
def test_the_library_tests_pass(target: str) -> None:
    outcomes, diags, _ = testing.run(LIB / "std" / "json.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 12 and all(o.ok for o in outcomes), outcomes


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_the_schemas_of_the_bench_read_their_documents(target: str) -> None:
    outcomes, diags, _ = testing.run(LIB.parents[2] / "bench" / "json" / "schema.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 1 and all(o.ok for o in outcomes), outcomes
