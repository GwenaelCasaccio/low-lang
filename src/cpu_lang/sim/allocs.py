"""@expect(leaks == 0) and @expect(use_after_free == 0) before fn (#86): the function run once,
whole, with its @data, and each block it allocates followed.

The interpreter of the loops (interp.py) runs the function from its entry to its final `ret`,
calls followed. The allocators are not run but modelled at the call (their slow paths call
mmap, whose kernel code is not known, #638):

- std.alloc: `alloc(T, h, n)` and `alloc_or_exit(T, h, n)` give a new block of n * size_of(T)
  bytes, `dealloc(T, h, p, n)` frees it, `heap_init` and `heap_init_in` succeed, `heap_release(h)`
  frees the blocks of h that are not big ones (> 64 KiB: they stay allocated, as in std.alloc);
- std.pool: `pool_alloc(T, p)` a block of size_of(T), `pool_free(T, p, x)` frees it;
- the libc: `malloc(n)`, `calloc(k, n)` (its bytes at zero), `free(p)`.

std.arena runs as written (its block comes from alloc, goes back by dealloc); what
`arena_alloc` and `arena_bytes` hand out is followed as well, and `arena_reset(a)` or
`arena_free(a)` frees it: a pointer kept across the reset is a use after free.

A load or a store into a freed block (not handed out again since) is a use after free; a block
still allocated at the function's return is a leak. Each one is reported with the line of the
access, or of the allocation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from cpu_lang import isa, sizes
from cpu_lang.ir import IrFunction, IrInstr, LabelOp, Layout, Program, RegOp
from cpu_lang.sim.code import is_indirect_call
from cpu_lang.sim.interp import (
    MASK,
    MAX_CALL_DEPTH,
    STACK_TOP,
    InterpError,
    _Machine,
    _outcome,
    _ProfileDraw,
    setup,
)
from cpu_lang.syntax import Expect

METRICS = ("leaks", "use_after_free")
HEAP_BASE = 0x5000_0000_0000  # blocks: far from the buffers, the globals and the stack
GAP = 64  # between two blocks: an access just past the end reaches none
BIG = 65536  # std.alloc: above, a block of its own (mmap), which heap_release does not give back
MAX_STEPS = 5_000_000
ARGS = {"x86_64": ("rdi", "rsi", "rdx", "rcx", "r8", "r9"), "aarch64": tuple(f"x{k}" for k in range(8))}
RESULT = {"x86_64": "rax", "aarch64": "x0"}


@dataclass
class Block:
    start: int
    size: int
    line: int  # where it was allocated
    owner: int = 0  # the heap, pool or arena it comes from (its address; 0: the libc)
    freed: bool = False
    big: bool = False
    sub: bool = False  # handed out by an arena: freed with it, never a leak of its own


@dataclass
class MemoryRun:
    leaks: list[Block] = field(default_factory=list)
    uses: list[tuple[int, int]] = field(default_factory=list)  # use after free: (line, address)

    def value(self, metric: str) -> int:
        return len(self.leaks) if metric == "leaks" else len(self.uses)


@dataclass(frozen=True)
class MemoryCheck:
    contract: Expect
    value: int | None  # None: the run failed (why)
    ok: bool
    detail: str = ""


class _Blocks:
    def __init__(self) -> None:
        self.all: list[Block] = []
        self.next = HEAP_BASE

    def fresh(self, size: int, line: int, owner: int, *, big: bool = False) -> Block:
        b = Block(self.next, max(size, 1), line, owner, big=big)
        self.next += (b.size + GAP + 63) & ~63
        self.all.append(b)
        return b

    def handed(self, start: int, size: int, line: int, owner: int) -> None:
        """An arena's piece: the freed pieces it covers again are forgotten."""
        end = start + max(size, 1)
        self.all = [b for b in self.all if not (b.sub and b.freed and b.start < end and start < b.start + b.size)]
        self.all.append(Block(start, max(size, 1), line, owner, sub=True))

    def at(self, address: int) -> Block | None:
        return next((b for b in self.all if b.start == address and not b.freed and not b.sub), None)

    def freed_at(self, address: int, size: int) -> bool:
        """address..address+size in a freed block, and in none allocated. An arena's pieces
        first: they lie in its block, which stays allocated across a reset."""
        hit = [b for b in self.all if b.start < address + size and address < b.start + b.size]
        pieces = [b for b in hit if b.sub]
        return all(b.freed for b in pieces or hit) and bool(hit)


def _base(callee: IrFunction | None, name: str) -> tuple[str, str]:
    """(the name as written, the type T of a generic instance): alloc__Node -> (alloc, Node)."""
    if callee is not None and callee.instance:
        written, _, rest = callee.instance.partition("(")
        t = rest.removeprefix("T = ").partition(",")[0].partition(")")[0].strip()
        return written, t
    return name, ""


def _size_of(t: str, structs: Mapping[str, Layout]) -> int:
    """Bytes of an element of type T (alloc<T>), 8 when unknown."""
    try:
        return sizes.size(t, structs)
    except KeyError:
        return 8


def _target(instr: IrInstr) -> str | None:
    return next((op.label for op in instr.operands if isinstance(op, LabelOp)), None)


def run(program: Program, fn: IrFunction, data: dict[str, int]) -> MemoryRun:
    """fn from its entry to its return with `data` (its @data by default)."""
    regs, buffers = setup(fn, data)
    target = program.target
    if target == "aarch64":
        from cpu_lang.sim.interp_a64 import A64Machine  # noqa: PLC0415 - it builds on _Machine

        machine: _Machine = A64Machine(buffers)
    else:
        machine = _Machine(buffers)
    machine.place_functions([f.name for f in program.functions])
    for reg, value in regs.items():
        if reg.startswith(("zmm", "v")):
            machine.set_float(reg, float(value))
        else:
            machine.regs[reg] = value
    for name, offset in fn.stack_args.items():
        machine.stack[STACK_TOP + offset] = data[name] & MASK if name in data else None
    args, result = ARGS[target], RESULT[target]
    blocks = _Blocks()
    structs = sizes.table(program.structs)
    out = MemoryRun()
    draw = _ProfileDraw(1)
    # (code, labels, return pc, observed call: (written name, T, the arguments) or None)
    frames: list[tuple[list[IrInstr], dict[str, int], int, tuple[str, str, list[int | None]] | None]] = []
    instrs, labels = fn.code()
    current, owners = fn, [fn]  # the function running, and those of the frames
    root_line = fn.line  # the line of the call made by fn itself: where an imported callee's work is reported

    def where(line: int) -> int:
        return line if current.module == fn.module else root_line

    pc = labels.get(fn.name, 0)

    def arg(k: int) -> int | None:
        op = RegOp(args[k])
        return machine.read(op) if machine.known(op) else None

    def returned(value: int | None) -> None:
        machine.write(RegOp(result), value)

    def free(address: int | None, line: int) -> None:
        if address is None or address == 0:
            return
        b = blocks.at(address)
        if b is None:
            if blocks.freed_at(address, 1):
                out.uses.append((line, address))  # freed twice
            return
        b.freed = True

    def modelled(written: str, t: str, line: int, extern: bool) -> bool:
        """The call's effect, when it is an allocator's: True (not run)."""
        if extern:
            if written == "malloc":
                n = arg(0) or 0
                returned(blocks.fresh(n, line, 0).start)
            elif written == "calloc":
                n = (arg(0) or 0) * (arg(1) or 0)
                b = blocks.fresh(n, line, 0)
                for q in range(b.start, b.start + min(n, 1 << 16), 8):
                    machine.stack[q] = 0
                returned(b.start)
            elif written == "free":
                free(arg(0), line)
            else:
                return False
            return True
        if written in ("alloc", "alloc_or_exit"):
            n = (arg(1) or 0) * _size_of(t, structs)
            returned(blocks.fresh(n, line, arg(0) or 0, big=n > BIG).start)
        elif written == "dealloc":
            free(arg(1), line)
        elif written in ("heap_init", "heap_init_in"):
            returned(1)
        elif written == "heap_release":
            h = arg(0)
            for b in blocks.all:
                if b.owner == h and not b.big and not b.sub:
                    b.freed = True
        elif written == "pool_alloc":
            returned(blocks.fresh(_size_of(t, structs), line, arg(0) or 0).start)
        elif written == "pool_free":
            free(arg(1), line)
        elif written == "pool_release":
            pass
        else:
            return False
        return True

    for _ in range(MAX_STEPS):
        if pc >= len(instrs):
            raise InterpError("la fonction se termine sans ret")
        instr = instrs[pc]
        m = instr.mnemonic
        if m not in isa.CALLS and m not in {"push", "pop"}:
            for address, size, _store in machine.accesses_of(instr):
                if blocks.freed_at(address, size):
                    out.uses.append((where(instr.line), address))
        if instr.table is not None:
            pc = labels[machine.table_target(instr)]
            continue
        callee_name: str | None = None
        tail = False
        if m in isa.BRANCHES:
            if _outcome(machine, instr, pc, draw, always_taken=False):
                label = _target(instr)
                assert label is not None
                if label not in labels:
                    raise InterpError(f"ligne {instr.line}: saut vers {label}, hors de la fonction")
                pc = labels[label]
            else:
                pc += 1
            continue
        if m in isa.JUMPS:
            label = _target(instr)
            assert label is not None
            if label in labels:  # its own code (a loop, return tail to itself)
                pc = labels[label]
                continue
            callee_name, tail = label, True  # return tail g(x)
        elif m in isa.CALLS:
            callee_name = machine.callee(instr) if is_indirect_call(instr) else _target(instr)
        elif m in isa.SYSCALLS:
            raise InterpError(
                f"ligne {instr.line}: appel système exécuté : le noyau, dont le code n'est pas connu, n'est pas suivi"
            )
        elif m == "ret":
            if not frames:
                break
            machine.ret()
            instrs, labels, pc, observed = frames.pop()
            current = owners.pop()
            if observed is not None:
                written, t, values = observed
                got = machine.read(RegOp(result)) if machine.known(RegOp(result)) else None
                if got:
                    arena = values[0] or 0
                    size = (values[1] or 0) * (_size_of(t, structs) if written == "arena_alloc" else 1)
                    blocks.handed(got, size, where(instrs[pc - 1].line), arena)
            continue
        else:
            machine.execute(instr)
            pc += 1
            continue
        assert callee_name is not None
        callee = program.function(callee_name)
        extern = callee is None and callee_name in program.externs
        written, t = _base(callee, callee_name)
        if not frames:
            root_line = instr.line
        line = where(instr.line)
        if callee is not None and callee.module == "std.arena" and written in ("arena_reset", "arena_free"):
            a = arg(0)
            for b in blocks.all:
                if b.sub and b.owner == a:
                    b.freed = True
        if (callee is None or callee.module in ("std.alloc", "std.pool")) and modelled(written, t, line, extern):
            if tail:  # return tail dealloc(...): back to our caller
                if not frames:
                    break
                machine.ret()
                instrs, labels, pc, _ = frames.pop()
                current = owners.pop()
            else:
                pc += 1
            continue
        if callee is None:
            raise InterpError(f"ligne {line}: appel de '{callee_name}' (externe) : son code n'est pas connu")
        observed = None
        if callee.module == "std.arena" and written in ("arena_alloc", "arena_bytes"):
            observed = (written, t, [arg(0), arg(1)])
        if tail:
            if frames:
                old = frames[-1]
                frames[-1] = (old[0], old[1], old[2], old[3] or observed)
            instrs, labels = callee.code()
            pc = labels.get(callee.name, 0)
            current = callee
            continue
        if len(frames) >= MAX_CALL_DEPTH:
            raise InterpError(f"récursion de plus de {MAX_CALL_DEPTH} appels")
        machine.call()
        frames.append((instrs, labels, pc + 1, observed))
        owners.append(current)
        current = callee
        instrs, labels = callee.code()
        pc = labels.get(callee.name, 0)
    else:
        raise InterpError(f"plus de {MAX_STEPS} instructions : la fonction ne se termine pas avec ces données")
    out.leaks = [b for b in blocks.all if not b.freed and not b.sub]
    return out


def check(program: Program, fn: IrFunction, data: dict[str, int] | None = None) -> list[MemoryCheck]:
    """fn's contracts leaks and use_after_free, on one run with its @data (and `data`)."""
    try:
        got = run(program, fn, {**fn.data, **(data or {})})
    except InterpError as e:
        return [MemoryCheck(c, None, False, str(e)) for c in fn.memory]
    out = []
    for c in fn.memory:
        value = got.value(c.metric)
        ok = _holds(value, c.op, c.value)
        if c.metric == "leaks":
            detail = ", ".join(f"alloué ligne {b.line} ({b.size} o)" for b in got.leaks[:4])
        else:
            detail = ", ".join(f"ligne {line}" for line, _ in got.uses[:4])
        out.append(MemoryCheck(c, value, ok, detail))
    return out


def _holds(value: float, op: str, bound: float) -> bool:
    return {
        "==": value == bound,
        "!=": value != bound,
        "<": value < bound,
        "<=": value <= bound,
        ">": value > bound,
        ">=": value >= bound,
    }[op]
