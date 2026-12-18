"""A bool read once, right after the comparison that made it: its reader takes the flags.

`var neg: bool = b < 0 ; return select(neg, l, m)` gives `cmp b, 0 ; setl al ; cmp rax, 0 ; cmovne`
(aarch64: `cmp ; cset ; cmp ; csel`). While nothing between the two comparisons writes the flags,
those of the first still hold: `cmp b, 0 ; cmovl`. The second comparison goes; the bool too, when
nothing else reads it. The same for the bool of add_overflow (`add ; jc`).

Only generated instructions change, never one written in the source. A call reads the registers of
its arguments; what is not known (an x86 instruction without a model, a jump out of the function)
reads every register: the bool stays, unless it is written again before.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Iterator
from itertools import pairwise

from cpu_lang import calls, exprs, isa
from cpu_lang import syntax as s
from cpu_lang.ir import ImmOp, IrInstr, IrLabel, IrLoop, IrNode, LabelOp, MemOp, RegOp
from cpu_lang.registers import A64_REGISTERS, FLAGS, REGISTERS, RegClass, reg_info
from cpu_lang.target import AARCH64, X86_64, Target

_PAIRS = [("o", "no"), ("b", "ae"), ("e", "ne"), ("be", "a"), ("s", "ns"), ("p", "np"), ("l", "ge"), ("le", "g")]
_PAIRS_A64 = [("eq", "ne"), ("hs", "lo"), ("mi", "pl"), ("vs", "vc"), ("hi", "ls"), ("ge", "lt"), ("gt", "le")]


def _opposites(pairs: list[tuple[str, str]]) -> dict[str, str]:
    return {a: b for x, y in pairs for a, b in ((x, y), (y, x))}


# one table per target: ge, le and ne are names of both, their opposites are not (jl, b.lt)
OPPOSITE = _opposites(_PAIRS)
OPPOSITE_A64 = _opposites(_PAIRS_A64)
_SAME = {"c": "b", "nc": "ae", "nae": "b", "nb": "ae", "z": "e", "nz": "ne"}

# x86: every flag written. Not the shifts (by 0, they leave the flags), nor inc and dec (they keep CF)
_X86_FLAGS = frozenset({"cmp", "test", "add", "sub", "and", "or", "xor", "mul", "imul", "vucomiss", "vucomisd"})

# aarch64: what an instruction does when it is one of these; any other stops the search
_A64_FLAGS = frozenset({"cmp", "tst", "fcmp", "adds", "subs"})
# operand 0 written, not read
_A64_RESULT = frozenset(
    {
        "add",
        "sub",
        "adds",
        "subs",
        "and",
        "orr",
        "eor",
        "mvn",
        "neg",
        "mov",
        "movz",
        "lsl",
        "lsr",
        "asr",
        "ror",
        "mul",
        "madd",
        "msub",
        "umulh",
        "smulh",
        "sdiv",
        "udiv",
        "sxtb",
        "sxth",
        "sxtw",
        "uxtb",
        "uxth",
        "ubfx",
        "clz",
        "rbit",
        "rev",
        "cset",
        "csel",
        "fmov",
        "umov",
        "adrp",
    }
)
_A64_LOADS = frozenset({"ldr", "ldrb", "ldrh", "ldrsb", "ldrsh", "ldrsw"})
_A64_PLAIN = frozenset({"str", "strb", "strh", "stp", "ldp", "movk", "prfm"}) | _A64_LOADS  # no flags

# every register and the flags: what a reader that is not known may read
_EVERY = frozenset({i.canonical for i in (*REGISTERS.values(), *A64_REGISTERS.values())} | {FLAGS})
_OUT = ""  # a jump to a place not known (no label has this name)


@dataclasses.dataclass(frozen=True)
class _Effect:
    reads: frozenset[str]
    kills: frozenset[str]  # fully written, whatever happens
    writes: frozenset[str]  # written, perhaps in part
    flags: bool  # the flags may be written


_UNKNOWN = _Effect(_EVERY, frozenset(), _EVERY, flags=True)


def _integers(params: Iterable[s.Param]) -> int | None:
    """How many of them arrive in integer registers; None when one names its register itself."""
    kinds = [exprs.type_of(p.kind) if p.pin is None else None for p in params]
    return None if None in kinds else sum(1 for t in kinds if t is not None and t.cls is RegClass.GPR)


def _passed(i: IrInstr, signatures: dict[str, s.Function], target: Target) -> frozenset[str]:
    """The argument registers a call reads: those of its signature, all of them when it is not known,
    variadic, or when the call is written by hand."""
    to = i.operands[0] if i.operands else None
    callee = signatures.get(to.label) if isinstance(to, LabelOp) else None
    if callee is None or callee.variadic or not i.origin or (n := _integers(callee.params)) is None:
        return target.arg_regs
    return frozenset(target.arg_gpr[:n])


def _given(i: IrInstr, signatures: dict[str, s.Function], target: Target) -> frozenset[str]:
    """The integer registers a call writes its result in, when its signature says so."""
    to = i.operands[0] if i.operands else None
    callee = signatures.get(to.label) if isinstance(to, LabelOp) and i.mnemonic in isa.CALLS else None
    if callee is None or callee.ret is None:
        return frozenset()
    kinds = [exprs.type_of(k) for k in exprs.ret_kinds(callee.ret) or [callee.ret]]
    n = sum(1 for t in kinds if t is not None and t.cls is RegClass.GPR)
    return frozenset((("x0", "x1") if target is AARCH64 else ("rax", "rdx"))[:n])


def _results(f: s.Function, target: Target) -> frozenset[str]:
    """The registers f returns its result in, for its caller; both of a pair when instructions written
    by hand may leave one there."""
    first, second = ("x0", "x1") if target is AARCH64 else ("rax", "rdx")
    if any(isinstance(st, s.Instr) for st in exprs.walk(f.body)):
        return frozenset({first, second})
    if f.ret is None:
        return frozenset()
    t = exprs.type_of(f.ret)
    if t is None:  # (u64, bool), or a struct
        return frozenset({first, second})
    return frozenset({first} if t.cls is RegClass.GPR else ())


def _effect(i: IrInstr, results: frozenset[str], signatures: dict[str, s.Function], *, a64: bool) -> _Effect:
    if i.tail or i.mnemonic in isa.CALLS or i.mnemonic in isa.SYSCALLS:
        # its arguments, the address of an indirect call. It writes its result; what else it
        # writes is left aside: a variable may stay in a register it is known not to write
        target = AARCH64 if a64 else X86_64
        passed = target.syscall_regs if i.mnemonic in isa.SYSCALLS else _passed(i, signatures, target)
        named = {o.info.canonical for o in i.operands if isinstance(o, RegOp)}
        named |= {r for o in i.operands if isinstance(o, MemOp) for r in _address(o)}
        given = _given(i, signatures, target)
        after = results if i.tail else frozenset()  # it returns to our caller
        return _Effect(frozenset({*passed, *named, *after}), frozenset({FLAGS}) | given, _EVERY, flags=True)
    if i.mnemonic == "ret":
        return _Effect(results, frozenset(), frozenset(), flags=False)
    return _effect_a64(i) if a64 else _effect_x86(i)


def _effect_x86(i: IrInstr) -> _Effect:
    sem = isa.semantics(i.mnemonic)
    if not sem.known:
        return _UNKNOWN
    reads, writes = calls.reads_writes(i)
    if sem.reads_flags:
        reads = reads | {FLAGS}
    kills = set(writes) - reads
    if i.mnemonic in _X86_FLAGS:
        kills.add(FLAGS)
    return _Effect(frozenset(reads), frozenset(kills), frozenset(writes), flags=sem.writes_flags)


def _address(mem: MemOp) -> set[str]:
    return {info.canonical for r in mem.address_regs if (info := reg_info(r) or A64_REGISTERS.get(r)) is not None}


def _effect_a64(i: IrInstr) -> _Effect:
    m = i.mnemonic
    reads: set[str] = set()
    kills: set[str] = set()
    based: set[str] = set()  # a base moved by the access: [x, #16]!
    if m in isa.JUMPS or m in isa.JCC_A64 or m in isa.CBZ_A64 or m == "br":
        reads |= {o.info.canonical for o in i.operands if isinstance(o, RegOp)}
        return _Effect(
            frozenset(reads | ({FLAGS} if m in isa.JCC_A64 else set())), frozenset(), frozenset(), flags=False
        )
    if m not in _A64_RESULT and m not in _A64_PLAIN and m not in _A64_FLAGS:
        # no model, but aarch64 names every register an instruction uses: all read, maybe the flags too
        named = {o.info.canonical for o in i.operands if isinstance(o, RegOp)}
        named |= {r for o in i.operands if isinstance(o, MemOp) for r in _address(o)}
        return _Effect(frozenset(named | {FLAGS}), frozenset(), frozenset(named), flags=True)
    results = 2 if m == "ldp" else int(m in _A64_RESULT or m in _A64_LOADS)
    for k, o in enumerate(i.operands):
        if isinstance(o, MemOp):
            reads.update(o.address_regs)
            if o.base is not None and (o.size == "!" or any(isinstance(x, ImmOp) for x in i.operands[k + 1 :])):
                based.add(o.base)
        elif isinstance(o, RegOp):
            (kills if k < results else reads).add(o.info.canonical)
    if m == "movk":
        based |= {i.operands[0].info.canonical}  # type: ignore[union-attr]
    writes = frozenset(kills | based)
    if m in ("cset", "csel"):
        reads.add(FLAGS)
    if m in _A64_FLAGS:
        kills.add(FLAGS)
    return _Effect(frozenset(reads), frozenset(kills - reads), writes, flags=m in _A64_FLAGS)


class _Live:
    """What is read later, after each instruction of the function (by identity)."""

    def __init__(
        self, nodes: list[IrNode], results: frozenset[str], signatures: dict[str, s.Function], *, a64: bool
    ) -> None:
        self.items = calls.flatten(nodes)
        self.effects = {id(i): _effect(i, results, signatures, a64=a64) for i in self.items if isinstance(i, IrInstr)}
        self.after: dict[int, frozenset[str]] = {}
        succ, lost = self._successors()
        n = len(self.items)
        before: list[frozenset[str]] = [frozenset()] * (n + 1)
        self._extended()
        before[n] = _EVERY  # running past the end: not known
        changed = True
        while changed:
            changed = False
            for k in range(n - 1, -1, -1):
                out = frozenset[str]().union(*(before[j] for j in succ[k])) | (_EVERY if lost[k] else frozenset())
                i = self.items[k]
                if isinstance(i, IrInstr):
                    self.after[id(i)] = out
                    e = self.effects[id(i)]
                    out = (out - e.kills) | e.reads
                if out != before[k]:
                    before[k], changed = out, True

    def _extended(self) -> None:
        """setl al then movzx eax, al: al written keeps the rest of rax, which the movzx drops; the
        two together read nothing of the old rax."""
        for i, n in pairwise(self.items):
            if not (isinstance(i, IrInstr) and isinstance(n, IrInstr) and i.mnemonic.startswith("set")):
                continue
            reg = _gpr(i.operands[0])
            if reg is not None and n.mnemonic == "movzx" and {_gpr(o) for o in n.operands} == {reg}:
                e = self.effects[id(i)]
                self.effects[id(i)] = dataclasses.replace(e, reads=e.reads - {reg}, kills=e.kills | {reg})

    def _successors(self) -> tuple[list[list[int]], list[bool]]:
        """For each item the next ones, and whether it may also go where this does not see."""
        labels = {i.name: k for k, i in enumerate(self.items) if isinstance(i, IrLabel)}
        succ: list[list[int]] = []
        lost: list[bool] = []
        for k, i in enumerate(self.items):
            to: list[str] = []
            falls = True
            if isinstance(i, IrInstr):
                if i.table is not None:
                    to, falls = list(i.table.targets), False
                elif i.tail:
                    falls = False
                elif i.mnemonic in isa.JUMPS or i.mnemonic in isa.BRANCHES:
                    to = [o.label for o in i.operands if isinstance(o, LabelOp)] or [_OUT]
                    falls = i.mnemonic in isa.BRANCHES
                elif i.mnemonic in ("ret", "ud2", "brk"):
                    falls = False
                elif i.mnemonic == "br":
                    to, falls = [_OUT], False
            succ.append([labels[t] for t in to if t in labels] + ([k + 1] if falls else []))
            lost.append(any(t not in labels for t in to))
        return succ, lost

    def dead(self, what: str, after: IrInstr) -> bool:
        return what not in self.after[id(after)]

    def keeps_flags(self, i: IrInstr) -> bool:
        return not self.effects[id(i)].flags

    def reads(self, what: str, i: IrInstr) -> bool:
        return what in self.effects[id(i)].reads

    def writes(self, what: str, i: IrInstr) -> bool:
        return what in self.effects[id(i)].writes


def _made(i: IrNode) -> bool:
    """Generated, not written in the source."""
    return isinstance(i, IrInstr) and (bool(i.origin) or (i.mnemonic in isa.BRANCHES and "<" in i.source))


def _gpr(op: object) -> str | None:
    return op.info.canonical if isinstance(op, RegOp) and op.info.cls is RegClass.GPR else None


def _opposite(cc: str, *, a64: bool) -> str:
    return (OPPOSITE_A64 if a64 else OPPOSITE)[cc]


def _condition(i: IrInstr) -> tuple[str, str] | None:
    """(what comes before the condition in the mnemonic, the condition) of a reader of the flags;
    aarch64's cset and csel name it in their last operand."""
    if i.mnemonic in ("cset", "csel"):
        last = i.operands[-1]
        return (i.mnemonic, last.label) if isinstance(last, LabelOp) else None
    if i.mnemonic in isa.JCC_A64:
        return "b.", i.mnemonic.removeprefix("b.")
    for start in ("cmov", "set", "j"):
        cc = i.mnemonic.removeprefix(start)
        cc = _SAME.get(cc, cc)
        if i.mnemonic.startswith(start) and cc in OPPOSITE:
            return start, cc
    return None


def _with(i: IrInstr, start: str, cc: str) -> IrInstr:
    if start in ("cset", "csel"):
        source = i.source.removesuffix(i.operands[-1].label) + cc  # type: ignore[union-attr]
        return dataclasses.replace(i, operands=(*i.operands[:-1], LabelOp(cc)), source=source)
    return dataclasses.replace(i, mnemonic=start + cc, source=start + cc + i.source.removeprefix(i.mnemonic))


def _zeroed(i: IrInstr) -> str | None:
    """r, of xor r, r or mov r, 0."""
    if i.mnemonic == "xor" and len(i.operands) == 2 and _gpr(i.operands[0]) == _gpr(i.operands[1]):
        return _gpr(i.operands[0])
    if i.mnemonic == "mov" and len(i.operands) == 2 and i.operands[1] == ImmOp(0):
        return _gpr(i.operands[0])
    return None


class _Block:
    """One list of nodes: the rewrites, applied together at the end."""

    def __init__(self, nodes: list[IrNode], live: _Live) -> None:
        self.nodes, self.live = nodes, live
        self.new: dict[int, IrInstr | None] = {}  # position -> in its place (None: nothing)
        self.gone: list[IrInstr] = []  # the setcc removed

    def instr(self, k: int) -> IrInstr | None:
        n = self.nodes[k] if 0 <= k < len(self.nodes) else None
        return n if isinstance(n, IrInstr) else None

    def run(self) -> None:
        for k in range(len(self.nodes)):
            i = self.instr(k)
            if i is None or k in self.new:
                continue
            if i.mnemonic == "cmp" and len(i.operands) == 2 and i.operands[1] == ImmOp(0):
                self.reread(k, _gpr(i.operands[0]))
            elif i.mnemonic in isa.CBZ_A64:
                self.reread(k, _gpr(i.operands[1]))

    def reread(self, at: int, reg: str | None) -> None:
        """The comparison of reg with 0 at `at`, gone if reg is a bool the flags still tell."""
        if reg is None:
            return
        test = self.instr(at)
        assert test is not None
        readers = [at] if test.mnemonic in isa.CBZ_A64 else self.readers(at)
        found = self.maker(at, reg)
        if not readers or found is None or not all(_made(self.nodes[k]) for k in readers):
            return
        made, between, zeros = found
        setter = self.instr(made)
        assert setter is not None
        cc = _condition(setter)
        if cc is None:
            return
        a64 = setter.mnemonic == "cset"
        for k in readers:
            i = self.instr(k)
            assert i is not None
            if i.mnemonic in isa.CBZ_A64:
                to = f"b.{cc[1] if i.mnemonic == 'cbnz' else _opposite(cc[1], a64=True)}"
                source = f"{to} {i.operands[0].label}"  # type: ignore[union-attr]
                self.new[k] = dataclasses.replace(i, mnemonic=to, operands=i.operands[:1], source=source)
                continue
            start, own = _condition(i) or ("", "")
            self.new[k] = _with(i, start, cc[1] if own == "ne" else _opposite(cc[1], a64=a64))
        if at not in readers:
            self.new[at] = None
        for k in zeros:  # xor r, r writes the flags, mov does not
            i = self.instr(k)
            assert i is not None
            name = i.source.split(",")[0].removeprefix("xor").strip()
            self.new[k] = dataclasses.replace(
                i, mnemonic="mov", operands=(i.operands[0], ImmOp(0)), source=f"mov {name}, 0"
            )
        if self.live.dead(reg, test):
            self.drop(made, between, at, reg)

    def readers(self, at: int) -> list[int]:
        """The readers of the flags of the comparison at `at`, all for == 0 or != 0; [] otherwise."""
        out: list[int] = []
        k = at
        i = self.instr(at)
        while i is not None and not self.live.dead(FLAGS, i):
            k += 1
            i = self.instr(k)
            if i is None or not self.live.keeps_flags(i):
                return []
            if self.live.reads(FLAGS, i):
                cc = _condition(i)
                if cc is None or cc[1] not in ("e", "ne", "eq"):
                    return []
                out.append(k)
        return out

    def maker(self, at: int, reg: str) -> tuple[int, list[int], list[int]] | None:
        """(the setcc / cset that gave reg its value, the movzx of reg after it, the xor r, r between
        them) when the flags it read are still there at `at`."""
        extended: list[int] = []
        zeros: list[int] = []
        for k in range(at - 1, -1, -1):
            i = self.instr(k)
            if i is None or i.mnemonic in isa.CONTROL:
                return None
            if (i.mnemonic.startswith("set") or i.mnemonic == "cset") and _gpr(i.operands[0]) == reg:
                return (k, extended, zeros) if _made(i) and k not in self.new else None
            if self.live.writes(reg, i):
                if i.mnemonic != "movzx" or _gpr(i.operands[1]) != reg or not _made(i):
                    return None
                extended.append(k)
            elif not self.live.keeps_flags(i):
                if _zeroed(i) is None or not _made(i):
                    return None
                if k not in self.new:
                    zeros.append(k)
        return None

    def drop(self, made: int, between: list[int], at: int, reg: str) -> None:
        """The bool at `made` is read by nothing after `at`: gone, with the zeroing before it, unless
        something reads it before."""
        for k in range(made + 1, at):
            i = self.instr(k)
            if k not in between and i is not None and self.live.reads(reg, i):
                return
        setter = self.instr(made)
        assert setter is not None
        self.gone.append(setter)
        for k in (made, *between):
            self.new[k] = None
        for k in range(made - 1, -1, -1):
            i = self.instr(k)
            if i is None or i.mnemonic in isa.CONTROL:
                return
            if _zeroed(i) == reg:
                if _made(i) and k not in self.new and (i.mnemonic == "mov" or self.live.dead(FLAGS, i)):
                    self.new[k] = None
                return
            if self.live.reads(reg, i) or self.live.writes(reg, i):
                return

    def result(self) -> Iterator[IrNode]:
        for k, n in enumerate(self.nodes):
            now = self.new.get(k, n)
            if now is not None:
                yield now


def _lists(nodes: list[IrNode]) -> Iterator[list[IrNode]]:
    yield nodes
    for n in nodes:
        if isinstance(n, IrLoop):
            yield from _lists(n.body)


def _candidate(nodes: list[IrNode]) -> bool:
    return any(
        isinstance(n, IrInstr) and (n.mnemonic == "cset" or n.mnemonic.startswith("set")) and n.origin for n in nodes
    )


def reuse(
    f: s.Function,
    nodes: list[IrNode],
    signatures: dict[str, s.Function],
    saved: Iterable[str] = (),
    *,
    a64: bool = False,
) -> list[IrInstr]:
    """The body of f, changed in place. `saved`: the registers its epilogue, not there yet,
    gives back to the caller. Returns the setcc / cset removed: their variable is nowhere."""
    if not any(_candidate(b) for b in _lists(nodes)):
        return []
    target = AARCH64 if a64 else X86_64
    results = _results(f, target) | (frozenset(target.callee_saved) - frozenset(saved))
    live = _Live(nodes, results, signatures, a64=a64)
    gone: list[IrInstr] = []
    for body in list(_lists(nodes)):
        if _candidate(body):
            block = _Block(body, live)
            block.run()
            body[:] = block.result()
            gone += block.gone
    return gone


# x86: after these, the flags are those of `cmp r, 0` on their result (CF = OF = 0; ZF, SF, PF of
# the result; only AF differs, and nothing generated reads it)
_AS_TEST_ZERO = frozenset({"and", "or", "xor"})


def drop_zero_compares(nodes: list[IrNode]) -> int:
    """x86: `and r, x ; cmp r, 0 ; jcc` -> `and r, x ; jcc`, the flags are already those of the cmp.
    The same register on both, so the same width: after `and r11d, esi`, SF would not be that of
    `cmp r11, 0`. Only generated code: the and of an expression, the jump of a condition (a cmp
    written in the source is followed by a jump written there too). Returns how many went."""
    gone = 0
    for body in _lists(nodes):
        keep: list[IrNode] = []
        for k, n in enumerate(body):
            prev = keep[-1] if keep else None
            after = body[k + 1] if k + 1 < len(body) else None
            if (
                isinstance(n, IrInstr)
                and isinstance(prev, IrInstr)
                and n.mnemonic == "cmp"
                and not n.loop_test
                and len(n.operands) == 2
                and isinstance(n.operands[0], RegOp)
                and n.operands[1] == ImmOp(0)
                and _made(prev)
                and prev.mnemonic in _AS_TEST_ZERO
                and prev.operands
                and prev.operands[0] == n.operands[0]
                and isinstance(after, IrInstr)
                and after.mnemonic in isa.BRANCHES
                and after.mnemonic != "jmp"
                and _made(after)
            ):
                gone += 1
                continue
            keep.append(n)
        body[:] = keep
    return gone
