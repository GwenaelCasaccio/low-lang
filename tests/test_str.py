"""std.str: byte strings (address + length), written in the language, with cost contracts."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import parser, testing
from cpu_lang.ir import Level
from cpu_lang.modules import LIB
from cpu_lang.sema import analyze
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import UARCHS, for_target

X86_CORES = sorted(u.key for u in for_target("x86_64"))  # the x86 code of these tests

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SRC = """
import std.str


fn check_all() -> u64 {
    var ar: Arena
    arena_init(&ar, 4096)
    var bad: u64 = 0
    var hello: ptr<u8> = "bonjour"
    var n: u64 = str_len(hello)
    if (n != 7) { bad += 1 }
    if (!str_eq(hello, 7, "bonjour", 7)) { bad += 2 }
    if (str_eq(hello, 7, "bonsoir", 7)) { bad += 4 }
    if (str_eq(hello, 7, "bon", 3)) { bad += 8 }
    if (str_hash("a", 1) != 12638187200555641996) { bad += 16 }
    if (str_find("le chat", 7, 32) != 2) { bad += 32 }
    if (str_find("abc", 3, 32) != 3) { bad += 64 }
    if (str_find("0123456789012345678901234567890123456789 la fin", 47, 32) != 40) { bad += 4096 }
    var digits: ptr<u8> = "0123456789012345678901234567890123456789012345678901234567890123456789"
    if (str_find(digits, 70, 120) != 70) { bad += 8192 }
    var (v: u64, used: u64) = str_parse_u64("4096 + x", 8)
    if (v != 4096 || used != 4) { bad += 128 }
    var c: ptr<u8> = str_concat(&ar, "bon", 3, "jour", 4)
    if (!str_eq(c, str_len(c), hello, 7)) { bad += 256 }
    var (d: ptr<u8>, dn: u64) = str_from_u64(&ar, 1234509)
    if (!str_eq(d, dn, "1234509", 7)) { bad += 512 }
    var (z: ptr<u8>, zn: u64) = str_from_u64(&ar, 0)
    if (!str_eq(z, zn, "0", 1)) { bad += 1024 }
    arena_free(&ar)
    return bad
}

test "chaînes" {
    assert(check_all() == 0)
}
"""


@needs_cc
def test_strings_run(tmp_path: Path) -> None:
    path = tmp_path / "s.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


@pytest.mark.parametrize("key", X86_CORES)
def test_contracts_hold(key: str) -> None:
    path = LIB / "std" / "str.cl"
    program, diags = analyze(parser.parse(path.read_text(), base=path.parent))
    assert not [d for d in diags if d.level is Level.ERROR], diags
    checked = 0
    for fn in program.functions:
        for loop in fn.loops():
            if not loop.expects:
                continue
            report = analyze_loop(fn, loop, UARCHS[key])
            failed = [f"{fn.name}: {e.expect}" for e in report.expects if not e.ok]
            assert not failed, failed
            checked += len(report.expects)
    assert checked >= 4


def test_hash_is_bound_by_its_dependency_chain() -> None:
    path = LIB / "std" / "str.cl"
    program, _ = analyze(parser.parse(path.read_text(), base=path.parent))
    fn = program.function("str_hash")
    assert fn is not None
    report = analyze_loop(fn, fn.loops()[0], UARCHS["golden_cove"])
    assert report.bottleneck.kind == "dépendances"
    assert 3.5 <= report.cycles_per_iter <= 4.5  # xor (1) + imul (3) per byte
