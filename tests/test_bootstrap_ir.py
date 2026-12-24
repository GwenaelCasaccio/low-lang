"""The semantic analysis of cpu-lang written in cpu-lang 0 (bootstrap/ir.cl, #251): the IR of
`cpu-lang ir`, byte for byte. First milestone: x86-64, u64 functions (parameters, variables,
+ - * / % & | ^ << >>, if / else, while, break, continue, return, calls to the module's functions);
anything else is refused (exit code 3), never lowered differently."""

from __future__ import annotations

import random
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang.cli import app
from cpu_lang.target import AARCH64, X86_64

ROOT = Path(__file__).parent.parent
FILES = sorted((ROOT / "tests" / "data" / "bootstrap" / "ir").glob("*.cl"))
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)


def _build(tmp_path: Path, target: str) -> list[str]:
    exe = tmp_path / "ir"
    res = CliRunner().invoke(app, ["build", str(ROOT / "bootstrap" / "ir.cl"), "-o", str(exe), "--target", target])
    assert res.exit_code == 0, res.output
    return [*(AARCH64 if target == "aarch64" else X86_64).runner, str(exe)]


def _want(path: Path) -> str:
    res = CliRunner().invoke(app, ["ir", str(path)])
    assert res.exit_code == 0, res.output
    return res.output


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_the_ir_in_cpu_lang_is_python_s(tmp_path: Path, target: str) -> None:
    """loop.cl: while becomes if + do-while, the value returned already in rax; branches.cl: else, &&,
    a register shown as itself after a return; exprs.cl: copies sharing a register, mov + add -> lea,
    the destination read on the right (sub), bit fields (movzx, rorx + and), rotation (rorx), shifts by a
    variable (shlx) and their | (not a rotation), a function without result (ret at the end); flow.cl:
    break, continue, ||, !, 5 < a, a register kept free under pressure; consts.cl: constants folded
    (64-bit wrap), expressions compared (computed aside, and + cmp 0 merged), constants wider than 32 bits
    or on the left (loaded first); copies.cl: a copy that dies (its mov removed), a return reading two
    variables of one register; latch.cl: a loop condition ending with || (a u8 flag computed lazily in
    the latch, continue to it); spills.cl: the retry with registers kept free (regionally, then
    everywhere), variables in callee-saved registers (push / pop) or on the stack (red zone, a frame
    beyond it), parameters copied out of their registers at the entry (xchg for a cycle), a copy
    taking the callee-saved register of its source; calls.cl: calls (System V arguments loaded as a
    parallel copy, a cycle through a temporary, the result from rax), variables live across a call
    kept out of the registers it writes (what each callee writes, callees lowered first), a frame
    aligning rsp, recursion; hoist.cl: calls inside expressions and conditions computed first into
    variables (__c<line>_<k>), a condition with a call after its first term computed into a flag,
    a loop condition recomputed in the latch; divs.cl: integer divisions and remainders (div with
    rdx:rax kept free, by a power of two a shift or an and, by another constant a multiplication by
    a magic number, 65-bit ones included), inside expressions and conditions (n / 8 after && a
    shift), a divisor in memory or negative."""
    runner = _build(tmp_path, target)
    for path in FILES:
        got = subprocess.run([*runner, str(path)], capture_output=True, check=False, timeout=60)
        assert got.returncode == 0, (path.name, got.stderr)
        assert got.stdout.decode() == _want(path), path.name


OPS = ["+", "-", "*", "&", "|", "^", "<<", ">>"]
CMP = ["<", "<=", ">", ">=", "==", "!="]


class _Function:
    """One function of the first milestone, at random (each name declared in its block)."""

    def __init__(self, r: random.Random, k: int) -> None:
        self.r, self.k, self.count, self.lines = r, k, 0, []
        params = [f"p{j}" for j in range(r.randint(1, 4))]
        self.names = list(params)
        self.block(1, 0, loop=False)
        self.lines.append(f"    return {self.expr()}")
        sig = ", ".join(f"{p}: u64" for p in params)
        self.text = f"fn f{k}({sig}) -> u64 {{\n" + "\n".join(self.lines) + "\n}\n"

    def atom(self) -> str:
        if self.r.random() < 0.3:
            return str(self.r.choice([0, 1, 2, 3, 7, 8, 16, 255, 65535, 1000, 4294967295, 1 << 40]))
        return self.r.choice(self.names)

    def expr(self, d: int = 0) -> str:
        r = self.r
        if d > 2 or r.random() < 0.35:
            return self.atom()
        op, a, b = r.choice(OPS), self.expr(d + 1), self.expr(d + 1)
        if op in ("<<", ">>") and r.random() < 0.7:
            b = str(r.randint(1, 63))
        return f"({a} {op} {b})" if r.random() < 0.3 else f"{a} {op} {b}"

    def cond(self, d: int = 0) -> str:
        r = self.r
        if d < 1 and r.random() < 0.3:
            c = f"{self.cond(d + 1)} {r.choice(['&&', '||'])} {self.cond(d + 1)}"
            return f"!({c})" if r.random() < 0.2 else c
        a, b = r.choice(self.names), self.atom()
        if r.random() < 0.2:
            a, b = str(r.randint(0, 9)), a
        return f"{a} {r.choice(CMP)} {b}"

    def block(self, ind: int, depth: int, *, loop: bool) -> None:
        r, out, saved = self.r, self.lines, list(self.names)
        pad = "    " * ind
        for _ in range(r.randint(1, 4)):
            k = r.random()
            if k < 0.25 and self.count < 5:
                v = f"v{self.k}_{self.count}"
                self.count += 1
                out.append(f"{pad}var {v}: u64 = {self.expr()}")
                self.names.append(v)
            elif k < 0.55:
                out.append(f"{pad}{r.choice(self.names)} {r.choice(['', '', '+', '-', '^', '&', '|'])}= {self.expr()}")
            elif k < 0.7 and depth < 2:
                out.append(f"{pad}if ({self.cond()}) {{")
                self.block(ind + 1, depth + 1, loop=loop)
                if r.random() < 0.5:
                    out.append(f"{pad}}} else {{")
                    self.block(ind + 1, depth + 1, loop=loop)
                out.append(f"{pad}}}")
            elif k < 0.82 and depth < 2:
                out.append(f"{pad}while ({self.cond()}) {{")
                self.block(ind + 1, depth + 1, loop=True)
                out.append(f"{pad}}}")
            elif k < 0.88 and loop:
                out.extend([f"{pad}if ({self.cond()}) {{", f"{pad}    {r.choice(['break', 'continue'])}", f"{pad}}}"])
            elif k < 0.92:
                out.extend([f"{pad}if ({self.cond()}) {{", f"{pad}    return {self.expr()}", f"{pad}}}"])
        self.names[:] = saved


def _program(seed: int) -> str:
    r = random.Random(seed)
    return "\n".join(_Function(r, k).text for k in range(r.randint(1, 3)))


@needs_cc
def test_random_functions_give_the_same_ir(tmp_path: Path) -> None:
    """Programs drawn at random: the IR is Python's, or refused (exit 3: a spill, a rotation by a
    variable...); most of them are lowered."""
    runner = _build(tmp_path, "x86_64")
    lowered = 0
    for seed in range(40):
        path = tmp_path / f"s{seed}.cl"
        path.write_text(_program(seed))
        res = CliRunner().invoke(app, ["ir", str(path)])
        if res.exit_code != 0:
            continue  # refused by the compiler itself
        got = subprocess.run([*runner, str(path)], capture_output=True, check=False, timeout=60)
        if got.returncode == 3:
            assert got.stderr.startswith(b"ir : "), got.stderr
            continue
        assert got.returncode == 0, (seed, got.stderr)
        assert got.stdout.decode() == res.output, seed
        lowered += 1
    assert lowered >= 30


@needs_cc
def test_what_it_cannot_lower_is_refused(tmp_path: Path) -> None:
    runner = _build(tmp_path, "x86_64")
    path = tmp_path / "u32.cl"  # a type other than u64 (not yet)
    path.write_text("fn f(a: u64) -> u32 {\n    return 1\n}\n")
    got = subprocess.run([*runner, str(path)], capture_output=True, check=False, timeout=60)
    assert got.returncode == 3
    assert got.stderr.startswith(b"ir : "), got.stderr
    assert got.stdout == b""
