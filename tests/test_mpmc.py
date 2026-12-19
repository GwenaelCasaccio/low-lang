"""std.mpmc (#200): Mpmc<T, N>, a bounded queue with several producers and consumers."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.target import AARCH64, X86_64

from .conftest import EXAMPLES

STD = Path(testing.__file__).parent / "lib" / "std"

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)


@pytest.mark.parametrize("path", [STD / "mpmc.cl", EXAMPLES / "mpmc.cl"], ids=["std", "exemple"])
@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_every_message_arrives_once(path: Path, target: str) -> None:
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def test_mpsc_recv_has_no_cas() -> None:
    """The single consumer reads its position without a locked instruction (x86: no lock prefix)."""
    src = (
        "import std.mpmc\n\nfn take(q: ptr<Mpmc<u64, 4>>) -> u64 {\n"
        "    var m: Option<u64> = mpsc_recv(u64, 4, q)\n    return m.Some\n}\n"
    )
    program, diags = sema.analyze(parser.parse(src, base=STD.parent), target=X86_64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    asm = codegen.generate(program, "a.cl")
    assert "mpsc_recv" in asm
    assert "lock " not in asm


def test_n_is_a_power_of_two() -> None:
    src = 'import std.mpmc\n\ntest "t" {\n    var q: Mpmc<u64, 12>\n    mpmc_init(u64, 12, &q)\n}\n'
    with pytest.raises(ParseError, match="N est une puissance de 2"):
        sema.analyze(parser.parse(src, base=STD.parent), target=X86_64)
