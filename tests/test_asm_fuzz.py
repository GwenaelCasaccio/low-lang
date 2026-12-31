"""The encoders std/asm/x64.cl and std/asm/a64.cl against the GNU assembler, instruction by
instruction (#232's criterion): random operands for every mnemonic of their tables (registers of
every size, immediates at the edges of each form, memory operands with every base, index and
displacement), kept when gas assembles them, then assembled by bootstrap/elf.cl. Every line it
encodes has gas's bytes; a line it refuses is counted, never encoded differently."""

from __future__ import annotations

import os
import random
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang.cli import app
from cpu_lang.target import AARCH64, X86_64, Target

from .test_bootstrap_elf import _object

ROOT = Path(__file__).parent.parent
ASM = ROOT / "src" / "cpu_lang" / "lib" / "std" / "asm"
SEEDS = (1, 2, 3)
LINES = 1500

GPR = {
    8: ["al", "cl", "dl", "bl", "spl", "bpl", "sil", "dil", "ah", "ch", "r8b", "r11b", "r15b"],
    16: ["ax", "cx", "dx", "bx", "sp", "bp", "si", "di", "r8w", "r12w", "r15w"],
    32: ["eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi", "r8d", "r9d", "r13d", "r15d"],
    64: ["rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi", "r8", "r9", "r12", "r13", "r15"],
}
PTR = {8: "byte", 16: "word", 32: "dword", 64: "qword", 128: "xmmword", 256: "ymmword"}
EDGES = [0, 1, 2, 3, 7, 8, 31, 63, 64, 127, 128, 255, 256, 4095, 4096, 32767, 65535, 65536, 2**31 - 1, 2**31]
EDGES += [2**32 - 1, 2**32, 2**48, 2**63 - 1, 0x5555555555555555, 0xFF00FF00, 0xFFFF0000]


def _table(source: str, after: str) -> list[list[str]]:
    """The rows of the first string literal after `after` in an encoder: "a b c;d e f;" -> [[a, b, c]...]."""
    text = source[source.index(after) :]
    literal = re.search(r'"([^"]{200,})"', text)
    assert literal is not None
    return [row.split() for row in literal.group(1).split(";") if row.strip()]


def _imm(rng: random.Random) -> int:
    v = rng.choice(EDGES) + rng.choice([0, 0, 0, 1, -1])
    return -v if rng.random() < 0.3 else v


def _x86_mem(rng: random.Random, size: int | None) -> str:
    base = rng.choice([*GPR[64], "rip", None])
    parts = []
    if base == "rip":
        parts = ["rip + .Ld" if rng.random() < 0.5 else "rip + 64"]
    else:
        if base is not None:
            parts.append(base)
        if rng.random() < 0.5 or base is None:
            index = rng.choice([r for r in GPR[64] if r != "rsp"])
            parts.append(f"{index}*{rng.choice([1, 2, 4, 8])}" if rng.random() < 0.7 else index)
        disp = rng.choice([0, 0, 1, -1, 8, 127, 128, -128, -129, 4096, 2**31 - 1, -(2**31)])
        if disp or not parts:
            parts.append(f"{disp}" if disp >= 0 or not parts else f"- {-disp}")
    text = "[" + " + ".join(parts).replace("+ -", "-").replace("+ - ", "- ") + "]"
    return f"{PTR[size]} ptr {text}" if size else text


def _x86_line(rng: random.Random, ints: list[str], vec: list[list[str]]) -> str:
    if rng.random() < 0.4:
        row = rng.choice(vec)
        name, form = row[0], row[6]
        width = rng.choice([128, 256])
        prefix = "xmm" if width == 128 else "ymm"

        def vr() -> str:
            return f"{prefix}{rng.randrange(16)}"

        def operand() -> str:
            return _x86_mem(rng, rng.choice([None, width, 32, 64])) if rng.random() < 0.3 else vr()

        shapes: dict[str, Callable[[], str]] = {
            "v": lambda: f"{vr()}, {vr()}, {operand()}",
            "m": lambda: f"{vr()}, {operand()}",
            "i": lambda: f"{vr()}, {vr()}, {operand()}, {rng.randrange(256)}",
            "b": lambda: f"{vr()}, {vr()}, {operand()}, {vr()}",
            "I": lambda: f"{vr()}, {operand()}, {rng.randrange(256)}",
            "x": lambda: f"xmm{rng.randrange(16)}, ymm{rng.randrange(16)}, {rng.randrange(2)}",
            "h": lambda: f"{vr()}, {vr()}, {rng.randrange(64)}",
            "M": lambda: rng.choice([f"{vr()}, {operand()}", f"{_x86_mem(rng, width)}, {vr()}"]),
            "S": lambda: rng.choice(
                [
                    f"xmm{rng.randrange(16)}, xmm{rng.randrange(16)}, xmm{rng.randrange(16)}",
                    f"xmm{rng.randrange(16)}, {_x86_mem(rng, rng.choice([32, 64]))}",
                    f"{_x86_mem(rng, rng.choice([32, 64]))}, xmm{rng.randrange(16)}",
                ]
            ),
            "c": lambda: f"xmm{rng.randrange(16)}, xmm{rng.randrange(16)}, {rng.choice(GPR[64] + GPR[32])}",
            "t": lambda: f"{rng.choice(GPR[64] + GPR[32])}, xmm{rng.randrange(16)}",
            "k": lambda: rng.choice(
                [f"{vr()}, {vr()}, {_x86_mem(rng, width)}", f"{_x86_mem(rng, width)}, {vr()}, {vr()}"]
            ),
            "d": lambda: rng.choice(
                [f"xmm{rng.randrange(16)}, {rng.choice(GPR[32])}", f"{rng.choice(GPR[32])}, xmm{rng.randrange(16)}"]
            ),
            "q": lambda: rng.choice(
                [
                    f"xmm{rng.randrange(16)}, {rng.choice(GPR[64])}",
                    f"{rng.choice(GPR[64])}, xmm{rng.randrange(16)}",
                    f"xmm{rng.randrange(16)}, xmm{rng.randrange(16)}",
                    f"xmm{rng.randrange(16)}, {_x86_mem(rng, 64)}",
                ]
            ),
            "z": lambda: "",
        }
        return f"{name} {shapes[form]()}".strip()
    name = rng.choice(ints)
    if rng.random() < 0.15:
        cc = rng.choice(["e", "ne", "b", "ae", "l", "ge", "le", "g", "s", "ns", "o", "a", "be", "p", "np", "z", "nz"])
        kind = rng.choice(["j", "set", "cmov"])
        if kind == "j":
            return f"j{cc} {rng.choice(['.Lb', '.Lf', 'glob', 'undef'])}"
        if kind == "set":
            return f"set{cc} {rng.choice(GPR[8]) if rng.random() < 0.7 else _x86_mem(rng, 8)}"
        size = rng.choice([16, 32, 64])
        return (
            f"cmov{cc} {rng.choice(GPR[size])}, {rng.choice(GPR[size]) if rng.random() < 0.7 else _x86_mem(rng, size)}"
        )
    size = rng.choice([8, 16, 32, 64])

    def reg(s: int = size) -> str:
        return rng.choice(GPR[s])

    shape = rng.choice(["rr", "ri", "rm", "mr", "mi", "r", "m", "", "rri", "rmi", "r1", "rcl", "sym"])
    ops = {
        "rr": f"{reg()}, {reg()}",
        "ri": f"{reg()}, {_imm(rng)}",
        "rm": f"{reg()}, {_x86_mem(rng, size)}",
        "mr": f"{_x86_mem(rng, size)}, {reg()}",
        "mi": f"{_x86_mem(rng, size)}, {_imm(rng)}",
        "r": reg(),
        "m": _x86_mem(rng, size),
        "": "",
        "rri": f"{reg()}, {reg()}, {_imm(rng)}",
        "rmi": f"{reg()}, {_x86_mem(rng, size)}, {_imm(rng)}",
        "r1": f"{reg()}, 1",
        "rcl": f"{reg()}, cl",
        "sym": rng.choice([".Lb", ".Lf", "glob", "undef", "undef@PLT"]),
    }[shape]
    if name in ("movzx", "movsx", "movsxd") and shape in ("rr", "rm"):
        src = rng.choice([8, 16, 32])
        ops = f"{rng.choice(GPR[rng.choice([16, 32, 64])])}, {reg(src) if shape == 'rr' else _x86_mem(rng, src)}"
    lock = (
        "lock "
        if name in ("add", "xadd", "cmpxchg", "or", "and", "xor", "sub", "inc", "dec")
        and shape in ("mr", "mi")
        and rng.random() < 0.3
        else ""
    )
    return f"{lock}{name} {ops}".strip()


def _a64_options(rng: random.Random, name: str, form: str, vector: bool) -> list[str]:
    """One line per operand shape (a fixed list: index k is a shape), random registers and values."""

    def x(sp: bool = False) -> str:
        k = rng.randrange(32)
        return ("sp" if sp else "xzr") if k == 31 else f"x{k}"

    def w(sp: bool = False) -> str:
        k = rng.randrange(32)
        return ("wsp" if sp else "wzr") if k == 31 else f"w{k}"

    def g(sixty: bool, sp: bool = False) -> str:
        return x(sp) if sixty else w(sp)

    def mem() -> str:
        base = rng.choice(["sp", *(f"x{k}" for k in (0, 1, 7, 19, 29, 30))])
        return rng.choice(
            [
                f"[{base}]",
                f"[{base}, #{rng.choice([0, 1, 4, 8, 16, 255, 256, -256, -8, 4088, 32760, 16380, 4095, 65520])}]",
                f"[{base}, #{rng.choice([8, 16, -16, -64, 248, -256])}]!",
                f"[{base}], #{rng.choice([8, 16, -16, 255, -256])}",
                f"[{base}, x{rng.randrange(31)}]",
                f"[{base}, x{rng.randrange(31)}, lsl #{rng.choice([0, 1, 2, 3, 4])}]",
                f"[{base}, w{rng.randrange(31)}, {rng.choice(['sxtw', 'uxtw'])}"
                + f"{rng.choice(['', ' #0', ' #2', ' #3'])}]",
                f"[{base}, :lo12:{rng.choice(['glob', 'undef', '.Lr'])}]",
            ]
        )

    def imm() -> str:
        return f"#{_imm(rng)}"

    if vector:
        arr = rng.choice(["8b", "16b", "4h", "8h", "2s", "4s", "2d", "1d", "1q"])

        def v(a: str = arr) -> str:
            return f"v{rng.randrange(32)}.{a}"

        def f() -> str:
            return f"{rng.choice('bhsdq')}{rng.randrange(32)}"

        def el() -> str:
            return f"v{rng.randrange(32)}.{rng.choice('bhsd')}[{rng.randrange(16)}]"

        options = [
            f"{v()}, {v()}, {v()}",
            f"{v()}, {v()}",
            f"{f()}, {f()}, {f()}",
            f"{f()}, {f()}",
            f"{f()}, {v()}",
            f"{v()}, {v()}, #{rng.randrange(64)}",
            f"{v()}, {v(rng.choice(['8b', '4h', '2s', '16b', '8h', '4s']))}, #{rng.randrange(33)}",
            f"{v()}, {el()}",
            f"{el()}, {el()}",
            f"{x()}, {el()}",
            f"{w()}, {el()}",
            f"{el()}, {x()}",
            f"{v()}, {x()}",
            f"{v()}, {w()}",
            f"{f()}, {el()}",
            f"{f()}, {x()}",
            f"{x()}, {f()}",
            f"{f()}, {w()}",
            f"{w()}, {f()}",
            f"{v()}, #{rng.choice([0, 1, 255, 0xFF00, 0xFF00FF00FF00FF00])}",
            f"{v()}, #{rng.randrange(256)}, lsl #{rng.choice([0, 8, 16, 24])}",
            f"{f()}, #{rng.choice(['1.0', '-2.5', '0.125', '31.0', '0.1', '1.5'])}",
            f"{v()}, #{rng.choice(['1.0', '-0.5'])}",
            f"{v()}, {{{v('16b')}}}, {v()}",
            f"{v()}, {{{v('16b')}, {v('16b')}}}, {v()}",
            f"{v()}, {v()}, {v()}, #{rng.randrange(16)}",
            f"{f()}, {f()}, {f()}, {f()}",
            f"{f()}, {f()}, {f()}, {rng.choice(['eq', 'ne', 'mi', 'gt', 'lo', 'hs'])}",
            f"{f()}, #0.0",
            f"{v()}, {v()}, #0",
        ]
        return [f"{name} {o}" for o in options]
    sixty = rng.random() < 0.6
    cond = rng.choice(["eq", "ne", "hs", "lo", "mi", "pl", "vs", "vc", "hi", "ls", "ge", "lt", "gt", "le", "cs", "cc"])
    label = rng.choice([".Lb", ".Lf", "glob", "undef", "loc"])
    shift = rng.choice(["lsl", "lsr", "asr", "ror"]) + f" #{rng.randrange(64 if sixty else 32)}"
    extend = rng.choice(["uxtw", "sxtw", "uxtb", "sxth", "uxtx", "lsl"]) + f" #{rng.randrange(5)}"
    options = [
        f"{g(sixty, True)}, {g(sixty, True)}, {imm()}",
        f"{g(sixty)}, {g(sixty)}, {g(sixty)}",
        f"{g(sixty)}, {g(sixty)}, {g(sixty)}, {shift}",
        f"{g(sixty, True)}, {g(sixty, True)}, {g(sixty)}, {extend}",
        f"{g(sixty)}, {imm()}",
        f"{g(sixty, True)}, {g(sixty)}",
        f"{g(sixty)}, {g(sixty)}, {shift}",
        f"{g(sixty)}, {imm()}, lsl #{rng.choice([0, 16, 32, 48])}",
        f"{g(sixty)}, {g(sixty)}, {g(sixty)}, {g(sixty)}",
        f"x{rng.randrange(31)}, w{rng.randrange(31)}, w{rng.randrange(31)}",
        f"x{rng.randrange(31)}, w{rng.randrange(31)}, w{rng.randrange(31)}, x{rng.randrange(31)}",
        f"{g(sixty)}, {g(sixty)}, {g(sixty)}, {cond}",
        f"{g(sixty)}, {cond}",
        f"{g(sixty)}, {g(sixty)}, {cond}",
        f"{g(sixty)}, {g(sixty)}, #{rng.randrange(64)}, #{rng.randrange(1, 65)}",
        f"{g(sixty)}, w{rng.randrange(31)}",
        f"{g(sixty)}, {g(sixty)}, {g(sixty)}, #{rng.randrange(64)}",
        label,
        f"{g(sixty)}, {label}",
        f"{g(sixty)}, #{rng.randrange(64)}, {label}",
        f"x{rng.randrange(31)}",
        "",
        f"x{rng.randrange(31)}, {label}",
        f"{g(sixty)}, {mem()}",
        f"{g(sixty)}, {g(sixty)}, {mem()}",
        f"{f'w{rng.randrange(31)}'}, {g(sixty)}, [x{rng.randrange(31)}]",
        f"#{rng.randrange(65536)}",
        rng.choice(["sy", "ish", "ishld", "ishst", "ld", "st"]),
        f"x{rng.randrange(31)}, {rng.choice(['tpidr_el0', 'cntvct_el0', 'fpcr', 'nzcv'])}",
        f"{rng.choice(['tpidr_el0', 'fpcr'])}, x{rng.randrange(31)}",
        f"{rng.choice(['pldl1keep', 'pldl2keep', 'pstl1keep'])}, {mem()}",
        f"{rng.choice('sdq')}{rng.randrange(32)}, {mem()}",
        f"{rng.choice('sdq')}{rng.randrange(32)}, {rng.choice('sdq')}{rng.randrange(32)}, {mem()}",
    ]
    if form == "j":
        return [f"b.{cond} {label}"]
    return [f"{name} {o}".strip() for o in options]


def _a64_lines(rng: random.Random, source: str, tmp: Path) -> list[str]:
    """The shapes gas takes for each mnemonic, probed twice each, then LINES lines drawn among them."""
    probe: dict[str, tuple[str, str, bool, int]] = {}
    for vector, table in ((False, _table(source, "fn a64_mnemonic")), (True, _table(source, "fn a64_vector"))):
        for row in table:
            for _ in range(2):
                for k, line in enumerate(_a64_options(rng, row[0], row[1], vector)):
                    probe.setdefault(line, (row[0], row[1], vector, k))
    shapes = sorted({probe[line] for line in _accepted(AARCH64, list(probe), tmp)})
    lines = []
    for _ in range(LINES):
        name, form, vector, k = rng.choice(shapes)
        lines.append(_a64_options(rng, name, form, vector)[k])
    return lines


def _usable(target: Target) -> bool:
    return shutil.which(target.assemble[0]) is not None


@pytest.fixture(scope="module")
def elfas(tmp_path_factory: pytest.TempPathFactory) -> Path:
    exe = tmp_path_factory.mktemp("elf") / "elfas"
    res = CliRunner().invoke(app, ["build", str(ROOT / "bootstrap" / "elfas.cl"), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    return exe


C_LOCALE = {**os.environ, "LC_ALL": "C"}  # gas's messages in English: "file:12: Error"
HEAD = {
    "x86_64": "    .intel_syntax noprefix\n    .text\n    .globl glob\n.Lb:\n",
    "aarch64": "    .text\n    .globl glob\n.Lb:\n",
}
TAIL = ".Lf:\nloc:\nglob:\n    ret\n    .section .rodata\n.Lr:\n.Ld:\n    .quad 0\n"


def _accepted(target: Target, lines: list[str], tmp: Path) -> list[str]:
    """The lines gas assembles alone (its errors name their lines: drop them, until none)."""
    for _ in range(8):
        source = tmp / "gas.s"
        head = HEAD[target.name]
        source.write_text(head + "".join(f"    {line}\n" for line in lines) + TAIL)
        got = subprocess.run(
            [*target.assemble, str(source), "-o", str(tmp / "gas.o")],
            capture_output=True,
            text=True,
            check=False,
            env=C_LOCALE,
        )
        bad = {
            int(m) - head.count("\n") - 1 for m in re.findall(r":(\d+): (?:Error|Warning|Internal error)", got.stderr)
        }
        if not bad and got.returncode == 0:
            return lines
        lines = [line for k, line in enumerate(lines) if k not in bad]
    pytest.fail("gas refuse encore des lignes")


def _text(path: Path) -> tuple[bytes, list[tuple[int, int, str, int]]]:
    sections, relocs, _ = _object(path)
    return sections[".text"][3], relocs.get(".text", [])


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("target", [X86_64, AARCH64], ids=lambda t: t.name)
def test_every_encoded_instruction_is_gas_s(elfas: Path, target: Target, seed: int, tmp_path: Path) -> None:
    if not _usable(target):
        pytest.skip(f"as {target.name} absent")
    rng = random.Random(f"{target.name}{seed}")
    if target is X86_64:
        source = (ASM / "x64.cl").read_text()
        found = re.search(r'"(add or adc [^"]*)"', source)
        assert found is not None
        ints = found.group(1).split()
        vec = _table(source, "fn x64_vfind")
        lines = [_x86_line(rng, ints, vec) for _ in range(LINES)]
    else:
        lines = _a64_lines(rng, (ASM / "a64.cl").read_text(), tmp_path)
    lines = _accepted(target, lines, tmp_path)
    head = HEAD[target.name]
    # elfas stops at the first line it refuses: drop it, assemble again
    refused: list[str] = []
    while True:
        source_s = tmp_path / "t.s"
        source_s.write_text(head + "".join(f"    {line}\n" for line in lines) + TAIL)
        got = subprocess.run(
            [str(elfas), str(source_s), "-o", str(tmp_path / "el.o"), "--target", target.name],
            capture_output=True,
            text=True,
            check=False,
        )
        if got.returncode == 0:
            break
        m = re.match(r"elfas : ligne (\d+) : ", got.stderr)
        assert got.returncode == 3 and m, got.stderr
        k = int(m.group(1)) - head.count("\n") - 1
        assert 0 <= k < len(lines), got.stderr
        refused.append(lines.pop(k))
    assert len(lines) > 2 * len(refused), refused[:20]
    subprocess.run([*target.assemble, str(source_s), "-o", str(tmp_path / "as.o")], check=True, capture_output=True)
    want, ours = _text(tmp_path / "as.o"), _text(tmp_path / "el.o")
    if want != ours:  # the first line that differs, alone
        for line in lines:
            one = tmp_path / "one.s"
            one.write_text(head + f"    {line}\n" + TAIL)
            subprocess.run([*target.assemble, str(one), "-o", str(tmp_path / "a1.o")], check=True, capture_output=True)
            subprocess.run([str(elfas), str(one), "-o", str(tmp_path / "e1.o"), "--target", target.name], check=True)
            assert _text(tmp_path / "a1.o") == _text(tmp_path / "e1.o"), line
        assert want == ours
