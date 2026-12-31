"""Code layout: byte offset and length of each instruction of a loop.

The function is assembled by elfas (the assembler of cpu-lang, cpu_lang.elfas: the bytes of GNU
`as`), with a local label before each loop instruction; `-L` keeps those labels in the symbol
table, which gives exact offsets, including the size of jumps after relaxation (rel8 or rel32)
and the alignment padding.

Functions are aligned on 64 bytes and loops on 16 bytes, as the code generator does.
"""

from __future__ import annotations

import bisect
import functools
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from cpu_lang import codegen, elfas
from cpu_lang.ir import IrFunction, IrInstr, IrLoop
from cpu_lang.target import X86_64

CACHE_LINE = 64


class LayoutError(Exception):
    pass


@dataclass(frozen=True)
class Layout:
    """Offsets from the start of the code section; the first `loop` instructions are the loop."""

    offsets: tuple[int, ...]
    lengths: tuple[int, ...]
    loop: int

    @property
    def start(self) -> int:
        return self.offsets[0] if self.offsets else 0

    @property
    def size(self) -> int:
        """Bytes of the loop body."""
        if not self.loop:
            return 0
        return self.offsets[self.loop - 1] + self.lengths[self.loop - 1] - self.start

    def lines(self) -> int:
        """64-byte lines the loop body touches."""
        if not self.loop:
            return 0
        return (self.start + self.size - 1) // CACHE_LINE - self.start // CACHE_LINE + 1


def available() -> bool:
    """nm, and elfas or what builds it (as)."""
    return shutil.which("nm") is not None and (elfas.ready() or shutil.which("as") is not None)


def code_layout(functions: list[IrFunction], instrs: list[IrInstr], loop: int) -> Layout:
    """Layout of `instrs` (found in `functions`), the first `loop` of them being the loop body."""
    names: dict[int, str] = {}

    def mark(i: IrInstr) -> str:
        return names.setdefault(id(i), f".Lcl_{len(names)}")

    if functions and functions[0].target == "aarch64":
        return _fixed_layout(functions, instrs, loop)
    source = codegen.functions_asm(functions, mark) + ".Lcl_end:\n"
    symbols = _assemble(source)
    order = sorted({symbols[n] for n in [*names.values(), ".Lcl_end"]})
    offsets = [symbols[names[id(i)]] for i in instrs]
    lengths = [order[bisect.bisect_right(order, off)] - off for off in offsets]  # next marker
    return Layout(tuple(offsets), tuple(lengths), loop)


A64_INSTR = 4  # aarch64: every instruction is 4 bytes
FUNCTION_ALIGN = 64  # .p2align 6 before each function


def _fixed_layout(functions: list[IrFunction], instrs: list[IrInstr], loop: int) -> Layout:
    """aarch64: no assembler needed, the offset of an instruction is 4 times its rank."""
    at: dict[int, int] = {}
    start = 0
    for f in functions:
        code = f.code()[0]
        for k, i in enumerate(code):
            at[id(i)] = start + A64_INSTR * k
        start = -(-(start + A64_INSTR * len(code)) // FUNCTION_ALIGN) * FUNCTION_ALIGN
    offsets = tuple(at[id(i)] for i in instrs)
    return Layout(offsets, (A64_INSTR,) * len(instrs), loop)


def loop_layout(fn: IrFunction, loop: IrLoop) -> Layout:
    instrs = loop.instrs()
    return code_layout([fn], instrs, len(instrs))


@functools.lru_cache(maxsize=256)
def _assemble(source: str) -> dict[str, int]:
    if not available():
        raise LayoutError("nm, ou elfas et as pour le bâtir, introuvables (paquet binutils)")
    with tempfile.TemporaryDirectory(prefix="cpu-lang-") as tmp:
        text, obj = Path(tmp) / "f.s", Path(tmp) / "f.o"
        text.write_text(source)
        try:
            asm = elfas.assemble(X86_64, text, obj, keep_labels=True)
        except elfas.ElfasError as e:
            raise LayoutError(str(e)) from e
        if asm.returncode != 0:
            raise LayoutError(f"elfas a refusé le code: {asm.stderr.strip().splitlines()[:1]}")
        nm = subprocess.run(["nm", "--defined-only", str(obj)], capture_output=True, text=True, check=True)
    symbols: dict[str, int] = {}
    for line in nm.stdout.splitlines():
        parts = line.split()
        if len(parts) == 3:
            symbols[parts[2]] = int(parts[0], 16)
    return symbols
