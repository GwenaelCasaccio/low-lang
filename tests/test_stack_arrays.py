"""#373: `var buf: [T; n] on stack @max(N)`, local arrays of a size known at run time; #374: `stack { }`."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, stacks, testing
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.target import AARCH64, X86_64

from .conftest import EXAMPLES

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)
TARGETS = [None, pytest.param("aarch64", marks=needs_qemu)]

SUM = """fn sum(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn f(n: u64) -> u64 {
    var buf: [u64; n] on stack @max(64)
    for (var i: u64 = 0; i < n; i += 1) {
        buf[i] = i
    }
    return sum(buf, n)
}
"""

# 8 parameters (g, h on the stack), a fixed local array, two arrays on the stack, calls with stack
# arguments: the frame from rbp, the outgoing arguments from rsp
MIXED = """fn sum8(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64, h: u64) -> u64 {
    return a + b + c + d + e + f + g + h
}

fn fill(p: ptr<u32>, n: u64, k: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        p[i] = u32(i * k)
    }
}

fn mixed(n: u64, m: u64, a: u64, b: u64, c: u64, d: u64, g: u64, h: u64) -> u64 {
    var fixed: [u64; 4]
    fixed[0] = g
    fixed[3] = h
    var small: [u32; n] on stack @max(100)
    var big: [u8; m] on stack @max(5000)
    fill(small, n, 3)
    for (var i: u64 = 0; i < m; i += 1) {
        big[i] = u8(i)
    }
    var s: u64 = 0
    for (var j: u64 = 0; j < n; j += 1) {
        s += u64(small[j])
    }
    var t: u64 = 0
    for (var k: u64 = 0; k < m; k += 1) {
        t += u64(big[k])
    }
    var x: u64 = sum8(s, t, a, b, c, d, fixed[0], fixed[3])
    return sum8(x, 1, 2, 3, 4, 5, g, h)
}

test "cadre dynamique" {
    // s = 3 * 45 = 135 ; t = 32640 + 946 = 33586 ; x = 33746 ; 33746 + 15 + 15
    assert(mixed(10, 300, 1, 2, 3, 4, 7, 8) == 33776)
    assert(mixed(0, 0, 1, 2, 3, 4, 7, 8) == 55)
    assert(mixed(100, 5000, 0, 0, 0, 0, 0, 0) > 0)
}
"""


def _asm(source: str, target: str = "x86_64") -> str:
    program, diags = sema.analyze(parser.parse(source), target=AARCH64 if target == "aarch64" else X86_64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return codegen.generate(program, "t.cl")


def _function(text: str, name: str) -> list[str]:
    body = text.split(f"\n{name}:\n", 1)[1].split(f".size {name}", 1)[0]
    code = [line.split(" # ")[0].split(" // ")[0].strip() for line in body.splitlines()]
    return [c for c in code if c and not c.startswith(("#", "."))]


def test_x86_takes_rbp_and_moves_rsp() -> None:
    code = _function(_asm(SUM), "f")
    assert code[:2] == ["push rbp", "mov rbp, rsp"]
    assert "cmp rdi, 64" in code and "ja .Lf_overflow" in code  # more than @max: the trap
    assert "imul rdx, rdx, 8" in code and "sub rsp, rdx" in code and "and rsp, -64" in code
    k = code.index("ret")
    assert code[k - 2 : k] == ["mov rsp, rbp", "pop rbp"]


def test_the_frame_is_from_rbp_the_outgoing_arguments_from_rsp() -> None:
    code = _function(_asm(MIXED.split("test ", maxsplit=1)[0]), "mixed")
    alloc = code.index("mov rbp, rsp")
    assert alloc < code.index("sub rsp, r13")  # rbp set before rsp moves
    after = code[alloc:]
    assert not [c for c in after if "[rsp + 4" in c or "[rsp + 7" in c]  # the fixed array: from rbp
    assert "mov qword ptr [rsp], r11" in after and "mov qword ptr [rsp + 8], r11" in after  # g, h for sum8
    assert any("[rbp + 48]" in c for c in after)


def test_aarch64_moves_sp_under_x29() -> None:
    code = _function(_asm(SUM, "aarch64"), "f")
    assert code[:2] == ["stp x29, x30, [sp, #-16]!", "mov x29, sp"]
    assert "b.hi .Lf_overflow" in code and "lsl x16, x8, #3" in code
    assert "sub sp, sp, x16" in code and "and x16, x16, #-64" in code and "mov sp, x16" in code
    k = code.index("ret")
    assert code[k - 2 : k] == ["mov sp, x29", "ldp x29, x30, [sp], #16"]


def test_a_leaf_keeps_its_frame_on_aarch64() -> None:
    """Without the array, a leaf has no frame; with it, x29 must hold one."""
    src = "fn f(n: u64) -> u64 {\n    var b: [u8; n] on stack @max(16)\n    b[0] = 1\n    return u64(b[0])\n}\n"
    assert "mov x29, sp" in _asm(src, "aarch64")


def test_a_count_known_at_compile_time() -> None:
    src = "fn f() -> u64 {\n    var b: [u64; 5] on stack @max(8)\n    b[4] = 3\n    return b[4]\n}\n"
    assert "sub rsp, 64" in _function(_asm(src), "f")  # 40 bytes, a multiple of 64
    _, diags = sema.analyze(parser.parse(src.replace("[u64; 5]", "[u64; 9]")))
    assert any("9 éléments, plus que @max(8)" in d.message for d in diags), diags


def test_without_it_nothing_changes() -> None:
    src = SUM.replace("    var buf: [u64; n] on stack @max(64)\n", "    var buf: [u64; 64]\n")
    for target in ("x86_64", "aarch64"):
        assert "rbp" not in _asm(src, target)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "fn f(n: u64) {\n    for (var i: u64 = 0; i < n; i += 1) {\n        var b: [u8; n] on stack @max(8)\n"
            "        b[0] = 1\n    }\n}\n",
            "dans une boucle",
        ),
        ("@inline\nfn f(n: u64) {\n    var b: [u8; n] on stack @max(8)\n    b[0] = 1\n}\n", "@inline"),
        ("gen fn f(n: u64) -> u64 {\n    var b: [u8; n] on stack @max(8)\n    yield 1\n}\n", "gen fn"),
        (
            "fn g(n: u64) -> u64 {\n    return n\n}\n\nfn f(n: u64) -> u64 {\n    var b: [u8; n] on stack @max(8)\n"
            "    b[0] = 1\n    return tail g(n)\n}\n",
            "return tail",
        ),
        ("fn f(n: u64, m: u64) {\n    var b: [u8; n] on stack @max(m + 1)\n    b[0] = 1\n}\n", "une constante"),
    ],
    ids=["boucle", "inline", "gen", "tail", "max"],
)
def test_where_it_is_refused(source: str, message: str) -> None:
    with pytest.raises(ParseError, match=message):
        parser.parse(source)


def test_an_inline_call_is_refused() -> None:
    src = SUM + "\nfn g(n: u64) -> u64 {\n    return inline f(n)\n}\n"
    _, diags = sema.analyze(parser.parse(src))
    assert any("tableaux sur la pile (on stack)" in d.message for d in diags), diags


def test_the_thread_stack_counts_the_bound() -> None:
    program, _ = sema.analyze(parser.parse(SUM))
    f = program.function("f")
    assert f is not None and f.stack_arrays == 64 * 8 + 63
    assert stacks.own_bytes(f) == 8 + 8 + f.stack_arrays  # the return address, push rbp, the arrays


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
def test_it_runs(tmp_path: Path, target: str | None) -> None:
    path = tmp_path / "mixed.cl"
    path.write_text(MIXED)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
def test_more_than_max_traps(tmp_path: Path, target: str | None) -> None:
    path = tmp_path / "trop.cl"
    path.write_text(
        SUM + '\ntest "trop" {\n    assert(f(65) == 0)\n}\n\ntest "assez" {\n    assert(f(64) == 2016)\n}\n'
    )
    outcomes, _, _ = testing.run(path, target=target)
    assert [o.ok for o in outcomes] == [False, True], outcomes
    assert "signal" in outcomes[0].detail


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
def test_the_example_runs(target: str | None) -> None:
    outcomes, diags, _ = testing.run(EXAMPLES / "stack_arrays.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


LOOP = """fn total(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn churn(rounds: u64) -> u64 {
    var acc: u64 = 0
    for (var r: u64 = 0; r < rounds; r += 1) {
        stack {
            var n: u64 = (r & 63) + 1
            var buf: [u64; n] on stack @max(64)
            for (var i: u64 = 0; i < n; i += 1) {
                buf[i] = i
            }
            acc += total(buf, n)
        }
    }
    return acc
}

fn first_big(rounds: u64, limit: u64) -> u64 {
    var found: u64 = 0
    for (var r: u64 = 0; r < rounds; r += 1) {
        stack {
            var buf: [u64; 64] on stack @max(64)
            buf[0] = r
            if (r % 3 == 0) {
                continue
            }
            if (buf[0] > limit) {
                found = buf[0]
                break
            }
        }
    }
    return found
}

fn early(rounds: u64) -> u64 {
    for (var r: u64 = 0; r < rounds; r += 1) {
        stack {
            var buf: [u64; 8] on stack @max(8)
            buf[7] = r
            if (r == 500000) {
                return buf[7]
            }
        }
    }
    return 0
}

test "un million de tours" {
    var expect: u64 = 0
    for (var r: u64 = 0; r < 1000000; r += 1) {
        var n: u64 = (r & 63) + 1
        expect += n * (n - 1) / 2
    }
    assert(churn(1000000) == expect)
}

test "continue, break, return rendent la pile" {
    assert(first_big(2000000, 1000000) == 1000001)
    assert(early(1000000) == 500000)
}
"""


def test_a_stack_block_is_one_mov_in_one_mov_out() -> None:
    code = _function(_asm(LOOP.split("test ", maxsplit=1)[0]), "churn")
    buf = code[code.index("and rsp, -64") + 1]  # buf = rsp, the array's start
    saves = [c for c in code if c.endswith(", rsp") and c.startswith("mov r") and c not in ("mov rbp, rsp", buf)]
    restores = [c for c in code if c.startswith("mov rsp, r") and c != "mov rsp, rbp"]
    assert len(saves) == 1 and len(restores) == 1, code
    assert code.index(saves[0]) < code.index("and rsp, -64") < code.index(restores[0])
    a64 = _function(_asm(LOOP.split("test ", maxsplit=1)[0], "aarch64"), "churn")
    assert (
        sum(1 for c in a64 if c.startswith("mov x") and c.endswith(", sp") and c not in ("mov x29, sp", "mov x16, sp"))
        == 1
    )
    assert sum(1 for c in a64 if c.startswith("mov sp, x") and c not in ("mov sp, x29", "mov sp, x16")) == 1


def test_an_empty_stack_block_costs_nothing() -> None:
    src = "fn f(n: u64) -> u64 {\n    var s: u64 = 0\n    stack {\n        s = n + 1\n    }\n    return s\n}\n"
    plain = src.replace("    stack {\n", "    if (n == n) {\n")
    code = _function(_asm(src), "f")
    assert "rbp" not in " ".join(code) and not [c for c in code if "rsp" in c]
    assert len(code) <= len(_function(_asm(plain), "f"))


def test_a_loop_still_refuses_an_array_outside_a_block() -> None:
    src = LOOP.split("test ", maxsplit=1)[0].replace("        stack {\n", "        if (r < rounds) {\n", 1)
    with pytest.raises(ParseError, match=r"ou dans un bloc stack \{ \}"):
        parser.parse(src)


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
def test_a_million_rounds_keep_the_stack_bounded(tmp_path: Path, target: str | None) -> None:
    """Without the block, a million rounds of up to 575 bytes: far past the 8 MiB stack."""
    path = tmp_path / "loop.cl"
    path.write_text(LOOP)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True, True], outcomes
