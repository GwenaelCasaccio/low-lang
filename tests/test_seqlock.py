"""Read-mostly locks (#197): lock(s[i]) @seq(write) / @seq(read), lock(m[i]) @write / @read."""

from __future__ import annotations

import shutil

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.target import AARCH64, X86_64

from .conftest import EXAMPLES

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)


def _function(name: str, target: object) -> list[str]:
    path = EXAMPLES / "seqlock.cl"
    program, diags = sema.analyze(parser.parse(path.read_text(), base=path.parent), target=target)  # type: ignore[arg-type]
    assert not [d for d in diags if d.level is Level.ERROR], diags
    if target is AARCH64:
        from cpu_lang import aarch64

        text = aarch64.generate(program, "a.cl")
    else:
        text = codegen.generate(program, "a.cl")
    lines = [ln.split("#")[0].split("//")[0].strip() for ln in text.splitlines()]
    start = lines.index(f"{name}:")
    end = next(k for k in range(start + 1, len(lines)) if lines[k] == "ret")
    return lines[start:end]


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_no_reader_sees_half_a_write(target: str) -> None:
    """Natively on the CI's N2, this is the memory-order test: a missing barrier shows up there."""
    outcomes, diags, _ = testing.run(EXAMPLES / "seqlock.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def _order(lines: list[str], *wanted: str) -> list[int]:
    return [next(k for k, ln in enumerate(lines) if ln.startswith(w)) for w in wanted]


def test_aarch64_reader_loads_stay_between_the_two_sequence_loads() -> None:
    lines = _function("read_seq", AARCH64)
    first, data, fence = _order(lines, "ldapr", "ldr x5, [x20]", "dmb ishld")
    assert first < data < fence
    assert lines[fence + 1].startswith("ldr ")  # the sequence again, after the barrier
    assert not any(ln.startswith(("stlr", "cas", "ldadd")) for ln in lines[first:fence])  # it writes nothing


def test_aarch64_writer_makes_the_odd_sequence_visible_before_the_data() -> None:
    lines = _function("write_seq", AARCH64)
    take, fence, data, give = _order(lines, "casa", "dmb ish", "str ", "stlr")
    assert take < fence < data < give


def test_x86_reader_needs_no_barrier() -> None:
    lines = _function("read_seq", X86_64)
    assert not any(ln.startswith("mfence") for ln in lines)
    assert not any(ln.startswith("lock ") for ln in lines)


def test_a_reader_does_not_write() -> None:
    src = "fn f(s: ptr<u64>, d: ptr<u64>) {\n    lock(s[0]) @seq(read) {\n        d[1] = d[0]\n    }\n}\n"
    with pytest.raises(ParseError, match="une écriture en mémoire"):
        parser.parse(src)


def test_the_seq_side_is_named() -> None:
    src = "fn f(s: ptr<u64>, d: ptr<u64>) {\n    lock(s[0]) @seq(both) {\n        d[1] = 1\n    }\n}\n"
    with pytest.raises(ParseError, match=r"@seq\(write\) ou @seq\(read\)"):
        parser.parse(src)


def test_a_waiting_writer_goes_before_new_readers() -> None:
    module = parser.parse((EXAMPLES / "seqlock.cl").read_text(), base=EXAMPLES, expand=False)
    text = repr(next(f for f in module.functions if f.name == "read_rw").body)
    assert "role='attente de l\\'écrivain'" in text or "attente de l'écrivain" in text
