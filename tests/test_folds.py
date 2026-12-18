"""Copies folded away (folds.py) and global arrays read in place (views.globals_at)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen
from cpu_lang.ir import IrFunction, IrInstr, IrLoop, IrNode

from .conftest import compile_ok


def _texts(f: IrFunction) -> list[str]:
    def flat(nodes: list[IrNode]) -> list[IrInstr]:
        out: list[IrInstr] = []
        for n in nodes:
            if isinstance(n, IrLoop):
                out += flat(n.body)
            elif isinstance(n, IrInstr):
                out.append(n)
        return out

    return [codegen.instr_text(i) for i in flat(f.body)]


SRC = """
global K: [u8; 64] align 32 = |i| u8(i)
const T: [u64; 4] = [3, 5, 7, 11]

fn low(a: u64, b: u64) -> u64 {
    var c: u64 = a - 1
    c = c & b
    return c
}

fn put(out: ptr<u8>, n: u64) -> u64 {
    var size: ptr<u32> = ptr<u32>(out)
    size[0] = u32(n)
    size = ptr<u32>(&out[8])
    size[0] = u32(n + 1)
    return u64(size)
}

fn third() -> u64 {
    return T[2] + T[3]
}

fn quotes(src: ptr<u8>) -> u64 {
    var v: u8x32 = src[0]
    var q: u8x32
    vpcmpeqb q, v, [K + 32]
    var m: u64
    vpmovmskb m, q
    return m
}
"""


def test_mov_then_sub_is_one_lea() -> None:
    t = _texts(compile_ok(SRC).function("low"))  # type: ignore[arg-type]
    assert any(x.startswith("lea ") and "- 1]" in x for x in t)
    assert not any(x.startswith("sub ") for x in t)


def test_a_copy_used_as_an_address_is_folded() -> None:
    t = _texts(compile_ok(SRC).function("put"))  # type: ignore[arg-type]
    assert "mov dword ptr [rdi], " in "\n".join(t)  # size[0]: through out itself
    assert not any(x.startswith("mov ") and x.endswith(", rdi") for x in t)  # no copy of out


def test_a_global_at_a_constant_place_is_read_in_place() -> None:
    p = compile_ok(SRC)
    third = "\n".join(_texts(p.function("third")))  # type: ignore[arg-type]
    assert "[rip + T + 16]" in third and "[rip + T + 24]" in third and "lea" not in third
    q = "\n".join(_texts(p.function("quotes")))  # type: ignore[arg-type]
    assert "vpcmpeqb ymm" in q and "[rip + K + 32]" in q and "lea" not in q


MAIN_C = r"""
#include <stdint.h>
#include <string.h>
uint64_t low(uint64_t, uint64_t);
uint64_t put(uint8_t *, uint64_t);
uint64_t third(void);
uint64_t quotes(const uint8_t *);
int main(void) {
    uint8_t buf[16] = {0}, s[32];
    for (int i = 0; i < 32; i++) s[i] = (uint8_t)(i * 3);
    uint32_t a, b;
    if (low(12, 7) != (11 & 7)) return 1;
    if (put(buf, 41) != (uint64_t)(buf + 8)) return 2;
    memcpy(&a, buf, 4); memcpy(&b, buf + 8, 4);
    if (a != 41 || b != 42) return 3;
    if (third() != 18) return 4;
    uint64_t want = 0;
    for (int i = 0; i < 32; i++) if (s[i] == 32 + i) want |= 1ull << i;
    if (quotes(s) != want) return 5;
    return 0;
}
"""


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_folded_code_runs(tmp_path: Path) -> None:
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok(SRC)))
    (tmp_path / "main.c").write_text(MAIN_C)
    exe = tmp_path / "t"
    subprocess.run(["cc", "-O1", "-o", str(exe), str(tmp_path / "main.c"), str(tmp_path / "k.s")], check=True)
    assert subprocess.run([str(exe)], check=False).returncode == 0


INLINED = """
@inline
fn pick(c: ptr<u64>, i: u64) -> u64 {
    var b: ptr<u64> = c
    if (i >= c[1]) {
        b = &c[8]
    }
    return b[i]
}

fn f(c: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += pick(c, i)
        i += 1
    }
    return s
}
"""


def test_an_inlined_parameter_shares_the_register_of_its_argument() -> None:
    # pick.1.c = c and pick.1.i = i, neither written while the copy lives: no mov (exprs.allocate,
    # same_value); b = c is written again in the if: a real copy
    f = compile_ok(INLINED).function("f")
    assert f is not None

    def flat(nodes: list[IrNode]) -> list[IrInstr]:
        return [
            i for n in nodes for i in (flat(n.body) if isinstance(n, IrLoop) else [n] if isinstance(n, IrInstr) else [])
        ]

    sources = [i.source for i in flat(f.body)]
    assert not any(x.startswith(("mov pick.1.c,", "mov pick.1.i,")) for x in sources)
    assert any(x.startswith("mov pick.1.b,") for x in sources)
