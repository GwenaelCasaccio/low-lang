"""std.chan (#199): Chan<T, N, B>, one producer and one consumer."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import parser, sema, testing
from cpu_lang.bench import mpmd_cores
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.sim import mpmd
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import EXAMPLES

STD = Path(testing.__file__).parent / "lib" / "std"

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)


@pytest.mark.parametrize("path", [STD / "chan.cl", EXAMPLES / "chan.cl"], ids=["std", "exemple"])
@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_every_message_arrives_once(path: Path, target: str) -> None:
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def test_the_positions_are_published_once_a_batch() -> None:
    """Fewer lines cross per message with a larger batch (co-simulation)."""
    program, _ = sema.analyze(parser.parse((EXAMPLES / "chan.cl").read_text(), base=EXAMPLES), target=X86_64)
    per_msg = {}
    for b in (1, 64):
        fn = program.function(f"pipe_{b}")
        assert fn is not None
        r = mpmd.simulate(program, fn, {"n": 4000}, GOLDEN_COVE, mpmd_cores(GOLDEN_COVE))
        per_msg[b] = sum(t.transfers for t in r.threads[1:]) / 4000
    assert per_msg[64] < per_msg[1]


def test_n_is_a_power_of_two() -> None:
    src = "import std.chan\n\ntest \"t\" {\n    var c: Chan<u64, 12, 4>\n    chan_init(u64, 12, 4, &c)\n}\n"
    with pytest.raises(ParseError, match="N est une puissance de 2"):
        sema.analyze(parser.parse(src, base=STD.parent), target=X86_64)
