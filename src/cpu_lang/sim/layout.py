"""Code layout: byte offset and length of each instruction of a loop.

The function is assembled with GNU `as` (the generated code is valid GAS),
with a local label before each loop instruction; `--keep-locals` keeps those
labels in the symbol table, which gives exact offsets, including the size of
jumps after relaxation (rel8 or rel32) and the alignment padding.

Hypothesis: the function starts on a 64-byte boundary (the code generator
aligns loops on 16 bytes only).
"""

from __future__ import annotations

import functools
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from cpu_lang import codegen
from cpu_lang.ir import IrFunction, IrInstr, IrLoop

CACHE_LINE = 64


class LayoutError(Exception):
    pass


@dataclass(frozen=True)
class Layout:
    offsets: tuple[int, ...]  # per loop instruction, from the start of the function
    lengths: tuple[int, ...]

    @property
    def start(self) -> int:
        return self.offsets[0] if self.offsets else 0

    @property
    def size(self) -> int:
        return self.offsets[-1] + self.lengths[-1] - self.start if self.offsets else 0

    def lines(self) -> int:
        """64-byte lines the loop touches."""
        if not self.offsets:
            return 0
        return (self.start + self.size - 1) // CACHE_LINE - self.start // CACHE_LINE + 1


def available() -> bool:
    return shutil.which("as") is not None and shutil.which("nm") is not None


def loop_layout(fn: IrFunction, loop: IrLoop) -> Layout:
    names: dict[int, str] = {}

    def mark(i: IrInstr) -> str:
        return names.setdefault(id(i), f".Lcl_{len(names)}")

    source = codegen.function_asm(fn, mark) + ".Lcl_end:\n"
    symbols = _assemble(source)
    order = sorted(symbols[n] for n in [*names.values(), ".Lcl_end"])
    offsets = [symbols[names[id(i)]] for i in loop.instrs()]
    lengths = [min(o for o in order if o > off) - off for off in offsets]
    return Layout(tuple(offsets), tuple(lengths))


@functools.lru_cache(maxsize=256)
def _assemble(source: str) -> dict[str, int]:
    if not available():
        raise LayoutError("GNU as/nm introuvables (paquet binutils)")
    with tempfile.TemporaryDirectory(prefix="cpu-lang-") as tmp:
        obj = Path(tmp) / "f.o"
        asm = subprocess.run(
            ["as", "--64", "--keep-locals", "-o", str(obj), "-"],
            input=source, capture_output=True, text=True, check=False,
        )  # fmt: skip
        if asm.returncode != 0:
            raise LayoutError(f"as a refusé le code: {asm.stderr.strip().splitlines()[:1]}")
        nm = subprocess.run(["nm", "--defined-only", str(obj)], capture_output=True, text=True, check=True)
    symbols: dict[str, int] = {}
    for line in nm.stdout.splitlines():
        parts = line.split()
        if len(parts) == 3:
            symbols[parts[2]] = int(parts[0], 16)
    return symbols
