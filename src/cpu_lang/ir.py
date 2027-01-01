"""Resolved program: every name is a physical register, loops carry their labels."""

from __future__ import annotations

import dataclasses
import functools
from dataclasses import dataclass, field
from enum import StrEnum

from cpu_lang import isa
from cpu_lang.registers import RegInfo, any_reg_info
from cpu_lang.syntax import Applied, BranchProfile, Distribution, Expect, Global

# @expect metrics. Numeric ones are compared to a number; `bottleneck` to the name of a bound.
METRICS = frozenset({
    "cycles_per_iter", "cycles_per_element", "uops_per_iter", "l1_misses_per_iter", "mispredicts_per_iter",
    "spills_per_iter", "footprint_kib", "calls_per_iter",
    "checks_per_iter",  # bounds checks executed per iteration (bounds(check), slices.py)
    "copies_per_iter",  # whole structs copied per iteration (@copy, a parameter `v: Big copy`)
    # calls and jumps through a register or memory: a function pointer, a match's table (call
    # rax / blr x9, jmp [table + rax*8] / br x16)
    "indirect_calls_per_iter",
    # what a construction costs, cycles per iteration: the loop simulated with it, then without
    # (sim/analysis.py): bounds tests, overflow tests, struct copies
    "checks_cycles_per_iter", "overflow_cycles_per_iter", "copies_cycles_per_iter",
    "branches_per_iter",  # conditional branches executed per iteration, the loop's own included
    # renaming: partial writes merged with the old register, inputs read only for their upper
    # bits (vcvtsi2ss x, x, rax without vxorps), uops removed at rename (zero idioms, moves)
    "merges_per_iter", "false_deps_per_iter", "eliminated_per_iter",
    # out of order: macro-fused pairs, iterations between rename and retire, cycles the ROB was
    # full, L1 misses overlapped (memory-level parallelism: 1 = one at a time)
    "fused_per_iter", "in_flight", "rob_full_per_iter", "mlp",
    "aliasing_4k_per_iter", "line_splits_per_iter", "useful_bytes_ratio",
    "dtlb_misses_per_iter", "page_walks_per_iter", "store_forwards_per_iter", "forward_fails_per_iter",
    "sharing_per_iter", "false_sharing_per_iter", "contended_per_iter",
    # several cores: accesses racing with another core's (one of them a plain store), atomic
    # operations executed (lock add, ldaddal, cas...)
    "races_per_iter", "atomics_per_iter",
    # rc<T> counter operations executed (rc_inc, rc_dec: std.rc, #99), what Perceus did not remove
    "rc_ops_per_iter",
    # lock(m[i]) { }: cycles from taking the lock to giving it back (simulated), lines holding
    # both a lock and data of its section
    "held", "lock_shared_lines",
    # barrier(b[i], n): cycles from the first arrival to the last one leaving (#198), simulated
    "barrier_cycles",
    # N cores: the throughput they reach together against one core alone (N = perfect)
    "scaling",
    "vector_bits", "packed_ops_per_iter", "scalar_fp_per_iter",
    # the code itself (the loop and the functions it calls), laid out by GNU as
    "code_lines", "code_uops", "branch_sites", "l1i_misses_per_iter",
    # an interpreter: the instructions from the end of a handler to the jump to the next one
    "dispatch_instrs",
})  # fmt: skip
# before fn (#86): blocks still allocated at its return, accesses to a freed block (sim/allocs.py)
MEMORY_METRICS = ("leaks", "use_after_free")
CODE_METRICS = frozenset({"code_lines", "code_uops", "branch_sites", "l1i_misses_per_iter"})
FRONTENDS = ("lsd", "dsb", "mite")  # @expect(frontend == lsd): where the uops come from
BOTTLENECKS = {  # name in @expect (ASCII) -> bound of the report
    "ports": "ports",
    "frontend": "front-end",
    "dependances": "dépendances",
    "memoire": "mémoire",
    "branchements": "branchements",
    "atomiques": "atomiques",  # lock add, ldaddal, mfence: serialized
    "bus": "bus",  # a link several cores share (@data(threads = N)): the DRAM, the L3 ring
    "smt": "smt",  # @data(smt = 2): the two threads of a core share its ports
}


@dataclass(frozen=True)
class RegOp:
    name: str

    @functools.cached_property
    def info(self) -> RegInfo:  # cached: the interpreter reads it for every executed instruction
        info = any_reg_info(self.name)
        assert info is not None, self.name
        return info


@dataclass(frozen=True)
class MemOp:
    base: str | None
    index: str | None
    scale: int = 1
    disp: int = 0
    size: str | None = None
    symbol: str | None = None  # [rip + symbol + disp]: a global; [base + x@tpoff]: a tls var (#192)
    segment: str | None = None  # fs:[0]: the thread pointer (x86, #192)

    @property
    def address_regs(self) -> tuple[str, ...]:
        return tuple(r for r in (self.base, self.index) if r is not None and r != "rip")


@dataclass(frozen=True)
class ImmOp:
    value: int


@dataclass(frozen=True)
class LabelOp:
    label: str
    extern: bool = False  # a function of another object (libc): `call puts@PLT`
    noreturn: bool = False  # `extern fn abort() -> noreturn`: the call does not come back
    results: tuple[str, ...] = ()  # `-> (u64, u64)`: the registers of the results (rax, rdx)


type IrOperand = RegOp | MemOp | ImmOp | LabelOp


@dataclass(frozen=True)
class BranchInfo:
    """Conditional jump generated from a source condition: `if` jumps when it is false (to the
    else), loop back-edges and `if (c) { break }` when it is true."""

    profile: BranchProfile | None
    jumps_when_true: bool  # False for `if` (jump to else/end), True for loop back-edges


@dataclass(frozen=True)
class JumpTable:
    """`jmp r` of a match: the entry number is in `index`, entry k goes to `targets[k]`. The
    table itself (`label`, .rodata) holds the offsets of the targets from its own address."""

    label: str
    targets: tuple[str, ...]
    index: str  # canonical register holding the entry number
    absolute: bool = False  # `labels H = [...] else d`: 64-bit addresses (.data.rel.ro), shared

    def target(self, k: int) -> str:
        return self.targets[k]


@dataclass(frozen=True)
class IrInstr:
    mnemonic: str
    operands: tuple[IrOperand, ...]
    line: int
    source: str  # as written by the user, with variable names
    branch: BranchInfo | None = None
    origin: str | None = None  # the expression statement this instruction was generated from
    table: JumpTable | None = None  # an indirect jump through a match's table
    dispatch: bool = False  # a goto's jump in a loop: each opcode handler is one iteration (simulator)
    loop_test: bool = False  # @threaded: a copy of the loop test (exits when taken; falling through = next iteration)
    # position of the statement it was generated for, as the allocator numbers them (its live
    # ranges); -1: none (a loop test, an epilogue); None: not from a statement (prologue)
    pos: int | None = None
    # an atomic access (atomic_load / atomic_store): on x86 a plain mov, on aarch64 ldar / stlr...;
    # the simulator does not count it as a data race
    atomic: bool = False
    # atomic_load(c[i], consume) (#97): a plain load for the cost (not counted by atomics_per_iter),
    # an acquire for the co-simulation's races (hb.py); never folded nor moved
    consume: bool = False
    section: str = ""  # lock(m[i]) { }: "acquire" (the cas that takes it), "release" (the store)
    # @expect(dispatch_instrs <= N): on the way from a handler to the next one (the opcode, the
    # table, the indirect jump; in a match loop, its test and the statements before the match)
    dispatch_part: bool = False
    # `return tail g(x)`: the jmp to g that replaces call + ret. The epilogue goes before it as
    # before a ret; g's ret returns to our caller (tailcall.py)
    tail: bool = False
    args: tuple[str, ...] = ()  # tail: the registers of g's arguments
    copy: int = 0  # the first load of a whole struct copy: its size in bytes (copies_per_iter)
    rc: bool = False  # the first instruction of an rc_inc / rc_dec (std.rc, #99): rc_ops_per_iter
    reads: tuple[str, ...] = ()  # read without being named, by this one alone (syscall: its arguments)


@dataclass(frozen=True)
class IrLabel:
    name: str


@dataclass
class IrLoop:
    label: str
    body: list[IrNode]
    expects: tuple[Expect, ...]
    line: int
    role: str = ""  # generated loops: "principale", "reste"
    elements: int = 0  # generated loops: elements per iteration (0: unknown)

    @property
    def title(self) -> str:
        return f"boucle ligne {self.line}" + (f" ({self.role})" if self.role else "")

    @property
    def is_innermost(self) -> bool:
        return not any(isinstance(n, IrLoop) for n in self.body)

    def instrs(self) -> list[IrInstr]:
        """The body as a straight list: an inner loop is flattened (its back-edge is an ordinary
        jump to its label), like the loop of a called function."""
        out: list[IrInstr] = []

        def walk(nodes: list[IrNode]) -> None:
            for n in nodes:
                if isinstance(n, IrInstr):
                    out.append(n)
                elif isinstance(n, IrLoop):
                    walk(n.body)

        walk(self.body)
        return out

    def labels(self) -> dict[str, int]:
        """Label -> index (in `instrs()`) of the instruction that follows it; the loop label is 0,
        an inner loop's label its first instruction."""
        out = {self.label: 0}
        k = 0

        def walk(nodes: list[IrNode]) -> None:
            nonlocal k
            for n in nodes:
                if isinstance(n, IrLabel):
                    out[n.name] = k
                elif isinstance(n, IrInstr):
                    k += 1
                else:
                    out[n.label] = k
                    walk(n.body)

        walk(self.body)
        return out

    def is_back_edge(self, instr: IrInstr) -> bool:
        """The jump back to the start: a jcc, or a jmp for a loop left only by return (tailcall.py)."""
        return (instr.mnemonic in isa.BRANCHES or instr.mnemonic in isa.JUMPS) and _target(instr) == self.label

    @property
    def has_branches(self) -> bool:
        """Control flow inside the body besides the back-edge: jumps, calls."""
        return any(i.mnemonic in isa.CONTROL and not self.is_back_edge(i) for i in self.instrs())


def _target(instr: IrInstr) -> str | None:
    op = instr.operands[0] if instr.operands else None
    return op.label if isinstance(op, LabelOp) else None


type IrNode = IrInstr | IrLoop | IrLabel


def mark_dispatch(nodes: list[IrNode], start: int = 0, stop: int | None = None) -> None:
    """The instructions of nodes[start:stop] are on a dispatch path (not the loops inside)."""
    for k in range(start, len(nodes) if stop is None else stop):
        n = nodes[k]
        if isinstance(n, IrInstr) and not n.dispatch_part:
            nodes[k] = dataclasses.replace(n, dispatch_part=True)


@dataclass(frozen=True)
class StackSlot:
    """A variable kept in memory (spill) or a local array: [rsp + disp] after the prologue."""

    name: str
    disp: int
    size: int
    kind: str  # "spill" or "array"
    type: str


@dataclass
class Frame:
    """The stack of a function as the allocator laid it out."""

    saved: list[str]  # callee-saved registers pushed at the entry
    frame: int  # sub rsp, frame (0: red zone below rsp)
    slots: list[StackSlot]
    dynamic: int = 0  # #373: `on stack` arrays below, at most these bytes; the frame from rbp

    def alignment(self, disp: int) -> int:
        """Alignment guaranteed for [rsp + disp]: rsp is 8 mod 16 at the entry (the call pushed
        the return address); each push takes 8; a frame makes rsp 16-aligned (System V)."""
        rsp = 0 if self.frame else (8 - 8 * len(self.saved)) % 16
        rest = (rsp + disp) % 16
        return 16 if rest == 0 else rest & -rest


@dataclass
class IrFunction:
    name: str
    body: list[IrNode]
    line: int
    names: dict[str, str] = field(default_factory=dict)  # variable -> register
    params: dict[str, str] = field(default_factory=dict)  # parameter -> register, in declaration order
    data: dict[str, int] = field(default_factory=dict)  # @data: parameter values for the simulation
    contents: dict[str, Distribution] = field(default_factory=dict)  # @data: buffer contents
    allocated: dict[str, str] = field(default_factory=dict)  # variable -> register chosen by the allocator
    folded: dict[str, str] = field(default_factory=dict)  # pointer folded into the addresses -> "p + n - 16"
    stack_args: dict[str, int] = field(default_factory=dict)  # parameter passed on the stack -> [rsp + k] at entry
    entry_regs: dict[str, str] = field(default_factory=dict)  # parameter copied at the entry -> its ABI register
    source: str | None = None  # file of an imported function (std/map.cl); None: the main file
    # parameters, then variables, as declared: (name, kind, line, is a parameter); for gdb (DWARF)
    variables: list[tuple[str, str, int, bool]] = field(default_factory=list)
    ret: str | None = None  # type of the result (`-> u64`), None: none or several
    spans: dict[str, tuple[int, int]] | None = None  # live range of each variable in statement positions
    segments: dict[str, tuple[tuple[int, int], ...]] | None = None  # ... exactly: runs, with holes
    globals: dict[str, Global] = field(default_factory=dict)  # globals of the program (for the interpreter)
    layouts: dict[str, Layout] = field(default_factory=dict)  # the program's structs by name (sizes.table)
    stack: Frame | None = None  # spills and local arrays (cpu-lang layout)
    frame_arrays: tuple[range, ...] = ()  # aarch64: the offsets from x29 of the local arrays
    # #373: the bytes its `on stack @max(N)` arrays take at most (0: none); the frame then holds
    # rbp (x86-64) or x29 (aarch64) for the whole function
    stack_arrays: int = 0
    module: str | None = None  # `import std.mem`: the module it comes from (None: the file itself)
    instance: str | None = None  # `sum(T = f32)`: an instance of a generic (generics.py)
    borrows: tuple[str, ...] = ()  # `dst: mut ptr<f32>`: noalias deduced from the borrow (borrows.py)
    fused: tuple[str, ...] = ()  # `for (x in range(0, n))`: the generators copied in (generators.py)
    # `a: ptr<f32> align 32`: parameter -> (where it is at the entry: register or [rsp + k], N, line)
    aligns: dict[str, tuple[str, int, int]] = field(default_factory=dict)
    sites: tuple[tuple[int, str, str], ...] = ()  # bounds(check): (line, a[i], rule or why kept), slices.py
    raw: tuple[tuple[int, str, bool], ...] = ()  # (line, p[i], inside unsafe): raw pointer operations (unsafes.py)
    unsafe_blocks: tuple[tuple[int, int], ...] = ()  # unsafe { ... }: (first line, last line) of each
    unsafe: bool = False  # @unsafe fn
    trusted: str | None = None  # @trusted("why")
    tables: list[JumpTable] = field(default_factory=list)  # jump tables of the match statements (.rodata)
    elems: dict[str, int] = field(default_factory=dict)  # pointer parameter -> element size (sim: byte loads)
    # profile: a pointer parameter's memory at the entry of the real run, in elements of elems[name]
    captured: dict[str, tuple[int, ...]] = field(default_factory=dict)
    loop_align: int = 16  # @align_loops(N): each loop starts on an N-byte boundary
    snapshot: object = None  # profile: the machine in the middle of the real run (sim.interp.Snapshot)
    pointees: dict[str, str] = field(default_factory=dict)  # pointer parameter -> pointed type (bench: f32 buffers)
    target: str = "x86_64"  # the instruction set of its code
    # @cold blocks, after the function's code: (first label, label after the block). The
    # simulator follows a loop's jump into one as part of the loop (it jumps back)
    cold: list[tuple[str, str]] = field(default_factory=list)
    same_as: str | None = None  # @same_as(dot_ref): the function whose cost it must have (equivalence.py)
    core: str | None = None  # spawn(pin = ecore(...)) of every thread running it: that core's model (#191)
    vs_c: tuple[Expect, ...] = ()  # @expect(vs_c <= 1.05) before fn: its call against its C reference (against.py)
    scaling: tuple[Expect, ...] = ()  # @expect(scaling(8) >= 6) before fn: its speedup at 8 threads (scaling.py)
    scaled: tuple[str, tuple[int, ...]] | None = None  # @data(t = scaling(1, 2, 4, 8)): the parameter, its values
    # @expect(transfers_per_msg <= 0.2, per = n) before a scope (#596): (its last line, the contract)
    scopes: tuple[tuple[int, Expect], ...] = ()
    memory: tuple[Expect, ...] = ()  # @expect(leaks == 0), @expect(use_after_free == 0) before fn (#86)

    def loops(self) -> list[IrLoop]:
        found: list[IrLoop] = []

        def walk(nodes: list[IrNode]) -> None:
            for n in nodes:
                if isinstance(n, IrLoop):
                    found.append(n)
                    walk(n.body)

        walk(self.body)
        return found

    def code(self) -> tuple[list[IrInstr], dict[str, int]]:
        """Straight instruction list of the function (loops flattened: a loop label marks its
        first instruction, its back-edge jumps there), and label -> instruction index.

        The function's own name labels its first instruction."""
        instrs: list[IrInstr] = []
        labels = {self.name: 0}

        def walk(nodes: list[IrNode]) -> None:
            for n in nodes:
                if isinstance(n, IrInstr):
                    instrs.append(n)
                elif isinstance(n, IrLabel):
                    labels[n.name] = len(instrs)
                else:
                    labels[n.label] = len(instrs)
                    walk(n.body)

        walk(self.body)
        return instrs, labels


@dataclass(frozen=True)
class Layout:
    """A struct or a union as laid out (exprs.register_structs): its size and alignment (a global of
    its type, sizes.py) and its fields, each at its offset (DWARF; a struct inside by itself, not
    its own fields). In the IR so that a program read back needs no compiler (#922)."""

    name: str
    size: int
    align: int
    fields: tuple[tuple[str, str, int], ...] = ()  # (name, type, offset), by offset


@dataclass
class Program:
    functions: list[IrFunction]
    globals: list[Global] = field(default_factory=list)
    externs: list[str] = field(default_factory=list)  # functions defined elsewhere (libc)
    target: str = "x86_64"
    applied: tuple[Applied, ...] = ()  # the passes of @opt(...), for `asm --passes`
    structs: tuple[Layout, ...] = ()  # every struct of the program, by name (#922)

    def function(self, name: str) -> IrFunction | None:
        return next((f for f in self.functions if f.name == name), None)


class Level(StrEnum):
    ERROR = "erreur"
    WARNING = "avertissement"


@dataclass(frozen=True)
class Diagnostic:
    level: Level
    line: int
    message: str
    file: str | None = None  # an imported module (None: the file being compiled)
