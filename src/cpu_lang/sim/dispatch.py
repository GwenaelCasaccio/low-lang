"""dispatch_instrs: what an interpreter pays between two handlers, read from the code.

The compiler marks the instructions on the way from a handler to the next (`dispatch_part`):
- `goto (op) TABLE`: the opcode, the table bound, the table, the indirect jump;
- a `@threaded` match: the copy after each arm (latch, loop test, statements before the match,
  dispatch);
- a match loop: the jump to the end of the match, the latch, the loop test, then, at the top of
  the next iteration, the statements before the match and its dispatch.

A path ends at an indirect jump through a table. It is read backwards, over marked
instructions, up to the handler's own (or the previous indirect jump). For a match loop, it
continues from the end of the loop: the test and the latch run before the dispatch."""

from __future__ import annotations

from dataclasses import dataclass

from cpu_lang import isa
from cpu_lang.ir import IrInstr, IrLoop, LabelOp

_JUMPS = frozenset({"jmp", "b"})  # unconditional, to a label


@dataclass(frozen=True)
class DispatchPath:
    instrs: tuple[IrInstr, ...]  # in execution order, the indirect jump last

    @property
    def line(self) -> int:
        return self.instrs[-1].line

    @property
    def kind(self) -> str:
        if any(i.loop_test for i in self.instrs):
            return "@threaded"
        return "goto" if self.instrs[-1].dispatch else "match"

    def __len__(self) -> int:
        return len(self.instrs)

    @property
    def text(self) -> str:
        return f"{len(self)} ({self.kind} ligne {self.line} : {', '.join(i.mnemonic for i in self.instrs)})"


def _arm_exit(i: IrInstr) -> bool:
    return i.mnemonic in _JUMPS and bool(i.operands) and isinstance(i.operands[0], LabelOp)


def dispatch_paths(loop: IrLoop) -> list[DispatchPath]:
    """One path per indirect jump of the loop (a table: a match or a goto)."""
    code = loop.instrs()

    def run_before(end: int) -> list[IrInstr]:
        """The marked instructions just before code[end] (excluded), up to an unmarked one or
        an indirect jump (where the previous path ends)."""
        k = end
        while k > 0 and code[k - 1].dispatch_part and code[k - 1].table is None:
            k -= 1
        return code[k:end]

    out: list[DispatchPath] = []
    for k, i in enumerate(code):
        if i.table is None or i.mnemonic in isa.CALLS:
            continue
        path = [*run_before(k), i]
        if len(path) == k + 1:  # from the top of the loop: what ran before, at the end of it
            wrap = run_before(len(code))
            if wrap and not any(_arm_exit(j) for j in wrap):  # the last arm falls through: not the others
                wrap = [j for j in code if j.dispatch_part and _arm_exit(j)][:1] + wrap
            path = wrap + path
        out.append(DispatchPath(tuple(path)))
    return out
