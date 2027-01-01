"""Semantic analysis: name resolution, register checks, loop lowering."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from dataclasses import dataclass, field

from cpu_lang import (
    alignment,
    arrayfields,
    boolflags,
    calls,
    codegen,
    comptime,
    conditions,
    enums,
    exprs,
    fields,
    fnptrs,
    folds,
    frames,
    inline,
    isa,
    opt,
    pgo,
    placement,
    probes,
    products,
    sizes,
    stacks,
    structvars,
    tailcall,
    threads,
    unsafes,
    views,
)
from cpu_lang import syntax as s
from cpu_lang.comptime import local_names
from cpu_lang.ir import (
    BOTTLENECKS,
    FRONTENDS,
    MEMORY_METRICS,
    METRICS,
    BranchInfo,
    Diagnostic,
    Frame,
    ImmOp,
    IrFunction,
    IrInstr,
    IrLabel,
    IrLoop,
    IrNode,
    IrOperand,
    JumpTable,
    LabelOp,
    Level,
    MemOp,
    Program,
    RegOp,
    StackSlot,
    mark_dispatch,
)
from cpu_lang.registers import CALLEE_SAVED_SYSV, FLAGS, RegClass, needs_avx512, reg_info
from cpu_lang.target import X86_64, Target

# cmp lhs, rhs ; j<cc>. Unsigned by default, `signed` selects the signed condition codes.
COND_JUMP = {"<": "jb", "<=": "jbe", ">": "ja", ">=": "jae", "==": "je", "!=": "jne"}
INVERSE_JUMP = {"<": "jae", "<=": "ja", ">": "jbe", ">=": "jb", "==": "jne", "!=": "je"}
COND_JUMP_SIGNED = {"<": "jl", "<=": "jle", ">": "jg", ">=": "jge", "==": "je", "!=": "jne"}
INVERSE_JUMP_SIGNED = {"<": "jge", "<=": "jg", ">": "jle", ">=": "jl", "==": "jne", "!=": "je"}

# @data keys that are no parameter. compare = 0: bench --against does not compare the returned value
DATA_OPTIONS = ("page_kib", "threads", "smt", "keep", "compare")


def _jump(c: s.Cond, *, inverse: bool) -> str:
    if c.signed:
        return (INVERSE_JUMP_SIGNED if inverse else COND_JUMP_SIGNED)[c.op]
    return (INVERSE_JUMP if inverse else COND_JUMP)[c.op]


DISTRIBUTIONS = {"uniform": 2, "sorted": 2, "const": 1, "ramp": 2, "global": 0}


@dataclass
class _LoopLabels:
    end: str  # after the loop: break, and the exit of an && decided early
    next: str  # before the latch and the test: continue
    end_used: bool = False
    next_used: bool = False


@dataclass
class _Fn:
    name: str
    avx512: bool
    diags: list[Diagnostic]
    names: dict[str, str] = field(default_factory=dict)  # variable -> physical register
    owner: dict[str, str] = field(default_factory=dict)  # canonical register -> variable
    defined: set[str] = field(default_factory=set)  # canonical registers holding a value
    warned: set[str] = field(default_factory=set)
    uses_ymm: bool = False
    loop_count: int = 0
    if_count: int = 0
    functions: frozenset[str] = frozenset()
    labels: set[str] = field(default_factory=set)  # labels defined (source names)
    jumps: list[tuple[str, int]] = field(default_factory=list)  # labels used, with the line
    pushed: set[str] = field(default_factory=set)  # registers saved with push
    types: dict[str, exprs.Type] = field(default_factory=dict)  # variable -> type
    alloc: exprs.Allocation = field(default_factory=lambda: exprs.Allocation({}, set(), []))
    live_temps: set[str] = field(default_factory=set)  # canonical registers of temporaries in use
    spills: dict[str, s.Mem] = field(default_factory=dict)  # variable kept in memory -> its slot
    addresses: dict[str, str] = field(default_factory=dict)  # `G = &G`, never written again: G's symbol
    arrays: dict[str, int] = field(default_factory=dict)  # local array -> displacement from rsp
    readonly: set[str] = field(default_factory=set)  # const globals (in .rodata)
    signatures: dict[str, s.Function] = field(default_factory=dict)  # functions of the program
    pool: dict[tuple[str, int, float, str], s.Global] = field(default_factory=dict)  # float literals (.rodata)
    tables: list[JumpTable] = field(default_factory=list)  # jump tables of the match statements
    threads: dict[int, tuple[s.Loop, _LoopLabels]] = field(default_factory=dict)  # id(final match) -> its loop
    pos: int | None = None  # position of the statement being lowered (live ranges); None: unknown
    lent: set[str] = field(default_factory=set)  # temporaries in the register of a dead variable
    returned: set[str] | None = None  # at a return: the variables it reads
    spare: set[str] = field(default_factory=set)  # lendable now: the result of a call, while its arguments load
    loop_stack: list[_LoopLabels] = field(default_factory=list)  # enclosing loops: break / continue
    ret: exprs.Type | None = None  # `-> type`: type of the result
    rets: list[exprs.Type] | None = None  # `-> (u64, f64)`: types of the results
    aligned: alignment.Facts = field(default_factory=lambda: alignment.Facts({}, {}))  # vmovaps proofs
    overflow: list[str] = field(default_factory=lambda: ["wrap"])  # @overflow(check), overflow(check) { }
    trap_used: bool = False  # a checked operation jumps to the trap (ud2) at the end of the function
    cold_blocks: list[list[IrNode]] = field(default_factory=list)  # @cold: placed after the function's code

    @property
    def checked(self) -> bool:
        return self.overflow[-1] == "check"

    def unspill[E: (s.Expr, s.Name | s.Mem, s.Operand)](self, e: E) -> E:
        """Variables kept in memory become their memory slot."""
        match e:
            case s.Name(ident) if ident in self.spills:
                return self.spills[ident]
            case s.BinOp(op, lhs, rhs):
                return s.BinOp(op, self.unspill(lhs), self.unspill(rhs))  # type: ignore[return-value]
            case s.Call(name) if name in exprs.HORIZONTAL:
                return e  # hsum(v): v loaded there, whole (exprs.lanes_of)
            case s.Call(name, arg):
                return s.Call(name, self.unspill(arg))  # type: ignore[return-value]
            case s.Convert(kind, arg, at):
                return s.Convert(kind, self.unspill(arg), at)  # type: ignore[return-value]
        return e

    def label(self, name: str) -> str:
        return f".L{self.name}_{name}"

    def error(self, line: int, msg: str) -> None:
        self.diags.append(Diagnostic(Level.ERROR, line, msg))

    def warn(self, line: int, msg: str, key: str | None = None) -> None:
        if key is not None:
            if key in self.warned:
                return
            self.warned.add(key)
        self.diags.append(Diagnostic(Level.WARNING, line, msg))

    # --- names -------------------------------------------------------------
    def bind(self, name: str, reg: str, line: int) -> None:
        info = reg_info(reg)
        if info is None:
            self.error(line, f"'{reg}' n'est pas un registre x86-64")
            return
        if reg_info(name) is not None:
            self.error(line, f"'{name}' est un nom de registre, choisis un autre nom de variable")
            return
        if name in self.names:
            self.error(line, f"variable '{name}' déjà déclarée")
            return
        if info.canonical in self.owner:
            other = self.owner[info.canonical]
            # the allocator shares a register between variables that are never live together;
            # `rax` as owner only labels the result of an earlier return (display)
            shown_as_itself = reg_info(other) is not None and other not in self.names
            if not shown_as_itself and not (name in self.alloc.registers and other in self.alloc.registers):
                self.error(line, f"'{name}' et '{other}' partagent le registre {info.canonical}")
                return
        self.names[name] = info.name
        self.owner[info.canonical] = name

    def focus(self, names: Iterator[str]) -> None:
        """A register shared by several variables is shown under the name used here."""
        for n in names:
            if (reg := self.names.get(n)) is not None and (info := reg_info(reg)) is not None:
                self.owner[info.canonical] = n

    def declare(self, name: str, kind: str, pin: str | None, line: int) -> None:
        """`var name: kind [in pin]` or a parameter: kind is a type or a register."""
        if kind.startswith("["):  # a local array: on the stack, reached from rsp
            elem, count = kind[1:-1].split("; ")
            t = exprs.type_of(f"ptr<{elem}>")
            if t is None or not count.isdigit() or name not in self.alloc.arrays:
                self.error(line, f"'{name}': tableau [T; N] avec T parmi {', '.join(exprs.ELEM_SIZE)} et N entier")
                return
            self.arrays[name] = self.alloc.arrays[name]
            self.types[name] = t
            return
        t = exprs.type_of(kind)
        if t is None:
            info = reg_info(kind)
            if info is None:
                self.error(line, f"'{kind}' n'est ni un type ({exprs.TYPE_NAMES}) ni un registre x86-64")
                return
            if pin is not None:
                self.error(line, f"'{name}': `in {pin}` suit un type, pas un registre ({kind})")
                return
            self.bind(name, kind, line)
            if name in self.names:
                self.types[name] = exprs.register_type(info)
            return
        if name in self.alloc.spills:
            if name in self.names or name in self.spills:
                self.error(line, f"variable '{name}' déjà déclarée")
                return
            self.spills[name] = exprs.spill_slot(self.alloc.spills[name], t)
            self.types[name] = t
            return
        reg = pin if pin is not None else self.alloc.registers.get(name)
        if reg is None:
            return  # allocation failed, already reported
        info = reg_info(reg)
        if info is not None and (info.cls is not t.cls or info.bits != t.bits):
            self.error(line, f"'{name}': {reg} ne convient pas au type {t.name} ({t.bits} bits)")
            return
        self.bind(name, reg, line)
        if name in self.names:
            self.types[name] = t

    def var_type(self, name: str, line: int) -> exprs.Type | None:
        if name.startswith("&"):  # a global array read at a constant place (views.globals_at)
            return exprs.type_of("ptr<u8>")
        if name in self.types and (name in self.names or name in self.spills or name in self.arrays):
            return self.types[name]
        reg = self.resolve_reg(name, line)
        info = reg_info(reg) if reg is not None else None
        return exprs.register_type(info) if info is not None else None

    def temp(self, cls: RegClass, bits: int) -> str | None:
        """A register for an intermediate result: one free in the whole function, else the
        register of a variable that is dead at this statement (lent: shown under its own name)."""
        pool = exprs.POOL_GPR if cls is RegClass.GPR else [f"zmm{k}" for k in range(exprs.POOL_VEC)]
        busy = self.alloc.reserved | set(self.owner) | self.live_temps
        free = next((c for c in pool if c not in busy), None)
        if free is None and (dead := self._dead_here() | (self.spare - self.live_temps)):
            free = next((c for c in pool if c in dead), None)
            if free is not None:
                self.lent.add(free)
        if free is None:
            return None
        self.live_temps.add(free)
        return exprs.sized(free, cls, bits)

    def take(self, reg: str) -> bool:
        """This very register for an intermediate result, if nothing live is in it (given back by release)."""
        if reg in self.live_temps or reg in self.alloc.reserved:
            return False
        if reg in self.owner:
            if reg not in self._dead_here() | self.spare:
                return False
            self.lent.add(reg)
        self.live_temps.add(reg)
        return True

    def _dead_here(self) -> set[str]:
        """Registers of variables, none of which is live at the current statement."""
        if self.pos is None:
            return set()
        held: dict[str, bool] = {}  # canonical -> some variable in it is live here
        for name, reg in self.alloc.registers.items():
            info = reg_info(reg)
            if info is None:
                continue
            span = self.alloc.spans.get(name)
            pieces = self.alloc.segments.get(name) or ((span,) if span is not None else None)
            live = pieces is None or any(lo <= self.pos <= hi for lo, hi in pieces)
            if self.returned is not None:  # the function ends here: only what the return reads is live
                live = name in self.returned
            held[info.canonical] = held.get(info.canonical, False) or live
        return {c for c, live in held.items() if not live} - self.alloc.named - self.live_temps

    def release(self, reg: str) -> None:
        info = reg_info(reg)
        if info is not None:
            self.live_temps.discard(info.canonical)
            self.lent.discard(info.canonical)

    def typed_cond(self, c: s.Cond) -> s.Cond:
        """A comparison involving an i64 variable is signed."""
        signs = {t.signed for o in (c.lhs, c.rhs) if isinstance(o, s.Name) and (t := self.types.get(o.ident))}
        if True in signs and False in signs:
            self.warn(c.line, f"comparaison entre entiers signé et non signé ({c}): signée")
        return dataclasses.replace(c, signed=True) if True in signs else c

    def is_float_cond(self, c: s.Cond) -> bool:
        return any(
            isinstance(o, s.Name) and (t := self.types.get(o.ident)) is not None and t.name in ("f32", "f64")
            for o in (c.lhs, c.rhs)
        )

    def _own_index(self, m: s.Mem) -> str | None:
        """A 64-bit register of `m`'s address that is a temporary in use (`T[x].len`: x*3 aside),
        when `m` is a qword: it may receive the value read at that address."""
        if (m.size or "qword") != "qword":
            return None
        for term in m.terms:
            info = reg_info(term.name) if term.name is not None else None
            if info is not None and info.canonical in self.live_temps:
                return info.canonical
        return None

    def compare(self, c: s.Cond) -> list[s.Instr]:
        """cmp of a condition; a variable kept in memory is read in place (one side at most)."""
        assert not isinstance(c.lhs, s.Index) and not isinstance(c.rhs, s.Index)  # see exprs.lower_cond_sides
        assert isinstance(c.lhs, (s.Name, s.Imm, s.Mem)) and isinstance(c.rhs, (s.Name, s.Imm, s.Mem))
        lhs, rhs = self.unspill(c.lhs), self.unspill(c.rhs)
        kinds = {t.name for o in (c.lhs, c.rhs) if isinstance(o, s.Name) and (t := self.types.get(o.ident))}
        floats = kinds & {"f32", "f64"}
        if not floats:
            if isinstance(lhs, s.Mem) and isinstance(rhs, s.Mem):  # x86 compares one memory operand
                tmp = self.temp(RegClass.GPR, 64)
                if tmp is None and (own := self._own_index(rhs)) is not None:
                    # no register free: the element goes into its own index register (read by the
                    # load, free after it), then `cmp [lhs], reg`: the same flags as cmp lhs, rhs
                    load = s.Instr("mov", (s.Name(own), rhs), c.line)
                    return [load, s.Instr("cmp", (lhs, s.Name(own)), c.line)]
                if tmp is None:
                    self.error(c.line, f"({c}): deux opérandes en mémoire et plus de registre pour en charger un")
                    return []
                self.release(tmp)  # read by the cmp just below, free after
                bits = {"byte": 8, "word": 16, "dword": 32}.get(lhs.size or "qword", 64)
                reg = exprs.sized(reg_info(tmp).canonical, RegClass.GPR, bits)  # type: ignore[union-attr]
                load = s.Instr("mov", (s.Name(reg), lhs), c.line)
                return [load, s.Instr("cmp", (s.Name(reg), rhs), c.line)]
            return [s.Instr("cmp", (lhs, rhs), c.line)]
        # floats: vucomiss sets the flags as an unsigned cmp would, so jb/ja/je follow
        if len(kinds) > 1:
            self.error(c.line, f"({c}): les deux côtés doivent avoir le même type ({', '.join(sorted(kinds))})")
        if any(isinstance(o, s.Imm) for o in (c.lhs, c.rhs)):
            self.error(c.line, f"({c}): un flottant se compare à une variable (var k: f32 = 4.0), pas à un entier")
        if c.signed:
            self.error(c.line, f"({c}): 'signed' ne s'applique pas aux flottants")
        f32 = "f32" in floats
        out: list[s.Instr] = []
        if isinstance(lhs, s.Mem):  # in memory (spilled): vucomiss wants a register first
            tmp = self.temp(RegClass.VEC, 128)
            if tmp is None:
                self.error(c.line, f"({c}): plus de registre vecteur libre pour charger '{c.lhs}'")
                return []
            self.release(tmp)  # read by the vucomis just below, free after
            out.append(s.Instr("vmovss" if f32 else "vmovsd", (s.Name(tmp), lhs), c.line))
            lhs = s.Name(tmp)
        out.append(s.Instr("vucomiss" if f32 else "vucomisd", (lhs, rhs), c.line))
        return out

    def resolve_reg(self, name: str, line: int) -> str | None:
        if name in self.spills:
            self.error(
                line, f"'{name}' est en mémoire (spill): utilisable dans une expression ou une condition, pas ici"
            )
            return None
        reg = self.names.get(name, name)
        info = reg_info(reg)
        if info is None:
            self.error(line, f"nom inconnu '{name}' (ni variable ni registre)")
            return None
        if needs_avx512(info) and not self.avx512:
            self.error(line, f"{info.name} nécessite AVX-512, absent de cette microarchitecture")
        if info.bits == 256:
            self.uses_ymm = True
        return info.name

    def resolve_mem(self, mem: s.Mem, line: int) -> MemOp | None:
        if mem.symbol is not None:  # [rip + symbol + disp]: no index register in this form
            if any(term.name is not None for term in mem.terms):
                self.error(line, f"'{mem.symbol}': une adresse [rip + ...] ne prend pas de registre")
                return None
            return MemOp("rip", None, 1, sum(term.disp for term in mem.terms), mem.size, mem.symbol)
        base: str | None = None
        index: str | None = None
        scale = 1
        disp = 0
        for term in mem.terms:
            if term.name is None:
                disp += term.disp
                continue
            reg = self.resolve_reg(term.name, line)
            if reg is None:
                return None
            info = reg_info(reg)
            assert info is not None
            if info.cls is not RegClass.GPR or info.bits != 64:
                self.error(line, f"adresse: {term.name} ({reg}) doit être un registre 64 bits")
                return None
            if term.scale != 1 or base is not None:
                if index is not None:
                    self.error(line, "adresse: au plus une base et un index")
                    return None
                if term.scale not in (1, 2, 4, 8):
                    self.error(line, f"adresse: échelle {term.scale} invalide (1, 2, 4 ou 8)")
                    return None
                index, scale = reg, term.scale
            else:
                base = reg
        return MemOp(base, index, scale, disp, mem.size)

    def resolve(self, op: s.Operand, line: int) -> IrOperand | None:
        match op:
            case s.Name(ident):
                reg = self.resolve_reg(ident, line)
                return RegOp(reg) if reg is not None else None
            case s.Imm(value):
                return ImmOp(value)
            case s.Mem():
                return self.resolve_mem(op, line)

    # --- dataflow checks -------------------------------------------------------
    def track(self, instr: IrInstr) -> None:
        sem = isa.semantics(instr.mnemonic)
        regs = [o for o in instr.operands if isinstance(o, RegOp)]
        zero = (
            (sem.zero_idiom or sem.ones_idiom)
            and len(regs) == len(instr.operands) >= 2
            and len({r.info.canonical for r in regs[-2:]}) == 1
        )
        reads: list[str] = []
        for i, op in enumerate(instr.operands):
            if isinstance(op, MemOp):
                reads.extend(op.address_regs)
            elif isinstance(op, RegOp) and not zero and (i > 0 or sem.dest_read or op.info.merges):
                reads.append(op.info.canonical)
        if sem.reads_flags:
            reads.append(FLAGS)
        reads.extend(sem.implicit_reads)
        reads.extend(instr.reads)
        for reg in reads:
            canonical = reg_info(reg).canonical if reg != FLAGS else FLAGS  # type: ignore[union-attr]
            if canonical not in self.defined:
                who = self.owner.get(canonical, canonical)
                self.warn(instr.line, f"'{who}' est lu avant d'avoir reçu une valeur", key=f"undef:{canonical}")
                self.defined.add(canonical)
        if instr.mnemonic == "push" and regs:
            self.pushed.add(regs[0].info.canonical)
        if instr.mnemonic == "call":
            self.defined.update(("rax", "zmm0"))  # return value: integer or floating point
            if isinstance(label := instr.operands[0], LabelOp):  # -> (u64, u64): rdx, xmm1 too
                self.defined.update(reg_info(r).canonical for r in label.results)  # type: ignore[union-attr]
        if sem.dest_written and instr.operands and isinstance(instr.operands[0], RegOp):
            canonical = instr.operands[0].info.canonical
            self.defined.add(canonical)
            if canonical in CALLEE_SAVED_SYSV and canonical not in self.pushed:
                self.warn(
                    instr.line,
                    f"{canonical} est callee-saved (ABI System V): il doit être sauvegardé et restauré",
                    key=f"callee:{canonical}",
                )
        if sem.writes_flags:
            self.defined.add(FLAGS)
        self.defined.update(sem.implicit_writes)


def _check_shape(fn: _Fn, instr: s.Instr) -> None:
    sem = isa.semantics(instr.mnemonic)
    if not sem.known and isa.semantics("v" + instr.mnemonic).known:
        fn.warn(
            instr.line,
            f"'{instr.mnemonic}' : encodage SSE (sans VEX). Ses opérandes mémoire doivent être alignés sur "
            f"16 o (sinon faute, sauf movups/movdqu), il n'écrit que 128 bits et laisse le haut des ymm : "
            f"mélangé à de l'AVX, une transition d'état (ou une fausse dépendance sur le haut du registre). "
            f"Préférer 'v{instr.mnemonic}' (VEX), comme le code généré",
            key=f"sse:{instr.mnemonic}",
        )
    elif not sem.known:
        fn.warn(
            instr.line,
            f"'{instr.mnemonic}' inconnue du modèle ISA: on suppose que le 1er opérande est lu et écrit",
            key=f"unknown:{instr.mnemonic}",
        )
    elif len(instr.operands) not in sem.arity:
        expected = " ou ".join(str(a) for a in sem.arity)
        fn.error(instr.line, f"'{instr.mnemonic}' attend {expected} opérande(s), {len(instr.operands)} donné(s)")


_BY_CL = frozenset({"shl", "shr", "sar", "rol", "ror"})  # shlx, shrx, sarx: any register


def _lower_instr(fn: _Fn, instr: s.Instr) -> IrInstr | None:
    _check_shape(fn, instr)
    m = instr.mnemonic
    if instr.profile is not None and m not in isa.JCC:
        fn.error(instr.line, f"@branch ne s'applique qu'à un if ou à un saut conditionnel, pas à '{m}'")
    if m in isa.JCC or m in {"jmp", "call"}:
        return _lower_jump(fn, instr)
    ops = [fn.resolve(o, instr.line) for o in instr.operands]
    if any(o is None for o in ops):
        return None
    count = ops[1] if m in _BY_CL and len(ops) == 2 else None
    if isinstance(count, MemOp) or (isinstance(count, RegOp) and count.info.name != "cl"):
        by = {"shl": "x << k", "shr": "x >> k", "sar": "x >> k"}.get(m, f"rot{m[2]}(u64, x, k) (std.int)")
        fn.error(instr.line, f"'{m}' ne compte que par une constante ou par cl : écris {by}")
        return None
    if m == "vmovd":  # 32 bits: with rax the assembler would read vmovq, and copy 64
        ops = [
            RegOp(exprs.sized(o.info.canonical, RegClass.GPR, 32))
            if isinstance(o, RegOp) and o.info.cls is RegClass.GPR
            else o
            for o in ops
        ]
    ir = IrInstr(m, tuple(o for o in ops if o is not None), instr.line, str(instr))  # as written
    fn.track(ir)
    return ir


def _lower_jump(fn: _Fn, instr: s.Instr) -> IrInstr | None:
    m = instr.mnemonic
    if len(instr.operands) != 1 or not isinstance(instr.operands[0], s.Name):
        fn.error(instr.line, f"'{m}' attend un nom de label" + (" (de fonction)" if m == "call" else ""))
        return None
    name = instr.operands[0].ident
    if m == "call":
        if name not in fn.functions:
            fn.error(instr.line, f"call: fonction inconnue '{name}'")
            return None
        target = name
    else:
        fn.jumps.append((name, instr.line))
        target = fn.label(name)
    branch = BranchInfo(instr.profile, True) if m in isa.JCC else None
    extern = m == "call" and (sig := fn.signatures.get(name)) is not None and sig.extern
    ir = IrInstr(m, (LabelOp(target, extern),), instr.line, str(instr), branch)
    fn.track(ir)
    return ir


def _view32(reg: str) -> str:
    return exprs.sized(reg_info(reg).canonical, RegClass.GPR, 32)  # type: ignore[union-attr]


def _signed_vmovd(fn: _Fn, instr: s.Instr) -> list[IrNode]:
    """`vmovd y, x` with y an i32: its sign extended to 64 bits, as an i32 at rest always is."""
    if instr.mnemonic != "vmovd" or not isinstance(y := instr.operands[0], s.Name):
        return []
    t = fn.types.get(y.ident)
    if t is None or t.cls is not RegClass.GPR or not t.signed:
        return []
    to = fn.resolve(y, instr.line)
    assert isinstance(to, RegOp)
    ir = IrInstr("movsxd", (to, RegOp(_view32(to.info.name))), instr.line, str(instr))
    fn.track(ir)
    return [ir]


def _lower_spilled(fn: _Fn, instr: s.Instr) -> list[IrNode]:
    """An instruction, its integer variables kept in memory loaded before into a temporary (but the
    first, only written) and the first stored after: for those known to write nothing else."""
    inside = {o.ident for o in instr.operands if isinstance(o, s.Name) and o.ident in fn.spills}
    inside = {n for n in inside if (t := fn.types.get(n)) is not None and t.cls is RegClass.GPR and t.bits == 64}
    if not inside or instr.mnemonic not in isa.ONE_RESULT:
        ir = _lower_instr(fn, instr)
        return [ir, *_signed_vmovd(fn, instr)] if ir is not None else []
    held: dict[str, str] = {}
    for name in sorted(inside):
        reg = fn.temp(RegClass.GPR, 64)
        if reg is None:
            fn.error(instr.line, f"'{instr}': {SHORTAGE} charger '{name}' (en mémoire)")
            return []
        held[name] = reg
    moves = [s.Instr("mov", (s.Name(held[n]), fn.spills[n]), instr.line)
             for n in sorted(inside) if s.Name(n) in instr.operands[1:]]  # fmt: skip
    ops = tuple(s.Name(held[o.ident]) if isinstance(o, s.Name) and o.ident in held else o for o in instr.operands)
    moves.append(dataclasses.replace(instr, operands=ops))
    first = instr.operands[0]
    if instr.mnemonic == "vmovd" and isinstance(first, s.Name) and fn.types[first.ident].signed:
        moves.append(s.Instr("movsxd", (ops[0], s.Name(_view32(held[first.ident]))), instr.line))
    if isinstance(first, s.Name) and first.ident in held:
        moves.append(s.Instr("mov", (fn.spills[first.ident], s.Name(held[first.ident])), instr.line))
    out: list[IrNode] = [ir for move in moves if (ir := _lower_instr(fn, move)) is not None]
    for reg in held.values():
        fn.release(reg)
    return out


def _focus(fn: _Fn, stmt: s.Stmt) -> None:
    match stmt:
        case s.Instr(operands=ops):
            for o in ops:
                fn.focus(exprs.names_of(o))
        case s.Assign(target, _, value):
            fn.focus(exprs.names_of(target))
            fn.focus(exprs.names_of(value))
        case s.CallStmt(call):
            fn.focus(exprs.names_of(call))
        case s.Return(value):
            names = list(dict.fromkeys(exprs.names_of(value)))  # in their order: the same shown on every run
            fn.focus(iter(names))
            results = [exprs.return_register(fn.ret)] if fn.ret is not None else []
            if fn.rets is not None and isinstance(r := exprs.result_registers(fn.rets), list):
                results = r
            for result in results:  # the result register shows as itself, not as a dead variable
                c = reg_info(result).canonical  # type: ignore[union-attr]
                if fn.owner.get(c) not in names:
                    fn.owner[c] = result
        case s.If(cond=c) | s.Loop(cond=c):
            fn.focus(exprs.cond_names(c))
        case s.Goto(value=value, base=base):
            fn.focus(iter([*exprs.names_of(value), *([base] if base else [])]))
        case s.Match(value=value):
            fn.focus(exprs.names_of(value))


def constant_addresses(f: s.Function) -> dict[str, str]:
    """Variables that hold a global's address for the whole function (`var G: ptr<T> = &G` for a
    global array, never assigned again): kept in memory, their address is recomputed by
    `lea t, [rip + G]` instead of being reloaded from the stack (rematerialization)."""
    found: dict[str, str] = {}
    written: set[str] = set()
    stack: list[object] = [f.body]
    while stack:
        node = stack.pop()
        if isinstance(node, (tuple, list)):
            stack.extend(node)
            continue
        if dataclasses.is_dataclass(node) and not isinstance(node, type):
            stack.extend(getattr(node, fl.name) for fl in dataclasses.fields(node))
        match node:
            case s.VarDecl(name, init=s.AddrOf(symbol, tls=False)):
                found[name] = symbol
            case s.VarDecl(name):
                written.add(name)
            case s.Assign(target=s.Name(name)):
                written.add(name)
    return {n: sym for n, sym in found.items() if n not in written}


def _tag(nodes: list[IrNode], pos: int) -> None:
    """Instructions just generated for a statement at `pos` (gdb: where its variables are valid)."""
    for k, n in enumerate(nodes):
        if isinstance(n, IrInstr) and n.pos is None:
            nodes[k] = dataclasses.replace(n, pos=pos)
        elif isinstance(n, IrLoop):
            _tag(n.body, pos)


def _lower_block(fn: _Fn, stmts: tuple[s.Stmt, ...]) -> list[IrNode]:
    out: list[IrNode] = []
    for stmt in stmts:
        start = len(out)
        _tag_pos = fn.alloc.positions.get(id(stmt))
        # a loop's test runs at its end, not at its position: no position for it
        fn.pos = None if isinstance(stmt, s.Loop) else fn.alloc.positions.get(id(stmt))
        fn.returned = set(exprs.names_of(stmt.value)) if isinstance(stmt, s.Return) else None
        if not isinstance(stmt, s.Loop):
            _focus(fn, stmt)
        if (misplaced := s.misplaced_atomic(stmt)) is not None:
            fn.error(getattr(stmt, "line", 0), misplaced)
            continue
        saves = fn.alloc.cold_saves.get(id(stmt), [])
        out += _cold_save(fn, stmt, saves, restore=False)
        # their argument and result registers carry other values during the call: shown as registers
        lend = {c for _, c, _ in saves if c in X86_64.arg_regs or c in calls.RETURN_REGS} - fn.lent
        fn.lent |= lend
        match stmt:
            case s.VarDecl(name, kind, line, pin, init):
                fn.declare(name, kind, pin, line)
                if isinstance(init, s.FnCall) and (name in fn.names or name in fn.spills):
                    out.extend(exprs.lower_call(fn, init, line, str(stmt), s.Name(name)))
                elif init is not None and (name in fn.names or name in fn.spills):  # spilled: stored
                    out.extend(exprs.lower_assign(fn, s.Assign(s.Name(name), "", init, line)))
            case s.OverflowMode("end"):
                fn.overflow.pop()
            case s.OverflowMode(mode):
                fn.overflow.append(mode)
            case s.Assign(_, _, s.Atomic()):  # old = atomic_add(c[i], 1), ok = cas(...), fence()
                out.extend(exprs.lower_atomic(fn, stmt))
            case s.Assign(s.Values(), "", s.BinOp(op)) if op in s.OVERFLOW:  # r, o = add_overflow(a, b)
                out.extend(exprs.lower_overflow(fn, stmt))
            case s.Assign(s.Values() as target, op, value, line) if op or not isinstance(value, s.FnCall):
                fn.error(line, f"'{stmt}': plusieurs variables reçoivent les résultats d'un appel, `a, b = f(...)`")
            case s.Assign(target, op, s.FnCall() as call, line):
                if op or not isinstance(target, (s.Name, s.Values)):
                    fn.error(line, f"'{stmt}': un appel s'affecte à une variable (`x = f(...)`), sans opérateur")
                else:
                    out.extend(exprs.lower_call(fn, call, line, str(stmt), target))
            case s.Assign():
                out.extend(exprs.lower_assign(fn, stmt))
            case s.CallStmt(call, line):
                out.extend(exprs.lower_call(fn, call, line, str(stmt)))
            case s.Return():
                out.extend(exprs.lower_return(fn, stmt))
            case s.Instr():
                out.extend(_lower_spilled(fn, stmt))
            case s.Goto():
                out.extend(_lower_goto(fn, stmt))
            case s.Label(name, line):
                if name in fn.labels:
                    fn.error(line, f"label '{name}' déjà défini")
                fn.labels.add(name)
                out.append(IrLabel(fn.label(name)))
            case s.Loop():
                out.extend(_lower_loop(fn, stmt))
            case s.Break() | s.Continue():
                out.extend(_lower_break(fn, stmt))
            case s.If():
                out.extend(_lower_if(fn, stmt))
            case s.Match():
                out.extend(_lower_match(fn, stmt))
        fn.lent -= lend
        out += _cold_save(fn, stmt, saves, restore=True)
        tail = out[start:]
        _tag(tail, -1 if isinstance(stmt, s.Loop) or _tag_pos is None else _tag_pos)
        out[start:] = tail
    return out


def _cold_save(fn: _Fn, stmt: s.Stmt, saves: list[tuple[str, str, int]], *, restore: bool) -> list[IrNode]:
    """Around a call in a @cold block: the variables it would overwrite, kept in the frame
    (before the arguments are set up, back after the result is stored)."""
    out: list[IrNode] = []
    line = getattr(stmt, "line", 0)
    for name, canonical, disp in saves:
        reg = fn.alloc.registers.get(name, canonical)
        info = reg_info(reg)
        vec = info is not None and info.cls is not RegClass.GPR
        if vec:
            mov, size = "vmovups", ("ymmword" if info is not None and info.bits == 256 else "xmmword")
        else:
            mov, size, reg = "mov", "qword", canonical
        slot = MemOp("rsp", None, 1, disp, size)
        ops = (RegOp(reg), slot) if restore else (slot, RegOp(reg))
        what = f"rendu à '{name}' après l'appel" if restore else f"'{name}' gardé dans le cadre pendant l'appel"
        text = f"{mov} {name}, [rsp + {disp}]" if restore else f"{mov} [rsp + {disp}], {name}"
        out.append(IrInstr(mov, ops, line, text, origin=f"@cold : {what} (il vit dans {reg}, que l'appel écrit)"))
    return out


NEGATED = {"<": ">=", "<=": ">", ">": "<=", ">=": "<", "==": "!=", "!=": "=="}


def normalize(c: s.CondExpr, *, negate: bool = False) -> s.CondExpr:
    """No `!` left: an inverted comparison is the opposite comparison, De Morgan for && and ||."""
    match c:
        case s.Not(inner):
            return normalize(inner, negate=not negate)
        case s.BoolOp(op, lhs, rhs):
            new_op = {"&&": "||", "||": "&&"}[op] if negate else op
            return s.BoolOp(new_op, normalize(lhs, negate=negate), normalize(rhs, negate=negate))
        case s.Cond():
            return dataclasses.replace(c, op=NEGATED[c.op]) if negate else c
    raise AssertionError(c)


def _label(fn: _Fn, what: str) -> str:
    k = fn.if_count
    fn.if_count += 1
    return f".L{fn.name}_{what}{k}"


def _flags_set(before: list[IrNode], cmp: IrNode) -> bool:
    """`if ((q - 1) & b == 0)`: `and t, b ; cmp t, 0`. The and has set the flags the cmp would set (a
    logical operation clears CF and OF, sets ZF, SF and PF from its result): no cmp."""
    if not isinstance(cmp, IrInstr) or cmp.mnemonic != "cmp" or not before or not isinstance(before[-1], IrInstr):
        return False
    logic, (r, zero) = before[-1], (*cmp.operands, None)[:2]
    if logic.mnemonic not in ("and", "or", "xor") or len(logic.operands) != 2 or logic.origin is None:
        return False
    full = isinstance(r, RegOp) and r.info.cls is RegClass.GPR and r.info.bits == 64
    same = full and isinstance(logic.operands[0], RegOp) and logic.operands[0].info.canonical == r.info.canonical  # type: ignore[union-attr]
    return same and logic.operands[0].info.bits == 64 and isinstance(zero, ImmOp) and zero.value == 0  # type: ignore[union-attr]


def _cond_jumps(
    fn: _Fn,
    c: s.CondExpr,
    target: str,
    *,
    when: bool,
    text: str,
    profile: s.BranchProfile | None = None,
    skip: str | None = None,
) -> list[IrNode]:
    """Jumps to `target` when c is `when`, falls through otherwise; && and || stop as soon as the
    result is known (one cmp + jcc per comparison evaluated). `skip`: where the fall-through of
    an && decided early goes, when it must be outside (the exit of a loop)."""
    out: list[IrNode] = []
    match c:
        case s.Cond():
            lowered = exprs.lower_cond_sides(fn, fn.typed_cond(c))
            if lowered is None:
                return out
            out += lowered[0]
            tc, temps = lowered[1], lowered[2]
            floating = fn.is_float_cond(tc)
            if floating and tc.op in ("<", "<="):  # b > a: ja / jae are false on NaN, as in C
                tc = dataclasses.replace(tc, lhs=tc.rhs, rhs=tc.lhs, op={"<": ">", "<=": ">="}[tc.op])
            for instr in fn.compare(tc):
                if (cmp := _lower_instr(fn, instr)) is not None and not _flags_set(out, cmp):
                    out.append(cmp)
            for tmp in temps:  # read by the cmp: free again
                fn.release(tmp)
                fn.types.pop(tmp, None)

            def jump(jcc: str, to: str) -> None:
                ir = IrInstr(jcc, (LabelOp(to),), tc.line, f"{jcc} <{text}>", BranchInfo(profile, when))
                fn.track(ir)
                out.append(ir)

            if floating and tc.op in ("==", "!="):
                # unordered (NaN): ZF = PF = CF = 1. Equal means ZF = 1 and PF = 0.
                if (tc.op == "==") == when:  # jump if equal
                    skip = _label(fn, "nan")
                    jump("jp", skip)
                    jump("je", target)
                    out.append(IrLabel(skip))
                else:  # jump if not equal (or NaN)
                    jump("jne", target)
                    jump("jp", target)
            else:
                jump(_jump(tc, inverse=not when), target)
        case s.BoolOp(op, lhs, rhs) if (op == "&&") == when:  # && true / || false: both must hold
            other = skip or _label(fn, "cond")
            out += _cond_jumps(fn, lhs, other, when=not when, text=text)
            out += _cond_jumps(fn, rhs, target, when=when, text=text, skip=skip)
            if skip is None:
                out.append(IrLabel(other))
        case s.BoolOp(_, lhs, rhs):  # && false / || true: either one decides
            out += _cond_jumps(fn, lhs, target, when=when, text=text)
            out += _cond_jumps(fn, rhs, target, when=when, text=text, skip=skip)
        case _:
            raise AssertionError(c)
    return out


def _lower_if(fn: _Fn, stmt: s.If) -> list[IrNode]:
    """if (a op b) { then } else { orelse }  ->  cmp a, b ; j!op else ; then ; jmp end ; else: orelse ; end:"""
    k = fn.if_count
    fn.if_count += 1
    else_label, end_label = f".L{fn.name}_else{k}", f".L{fn.name}_endif{k}"
    if stmt.block and not stmt.orelse and not stmt.cold:
        return [*_lower_block(fn, stmt.then), IrLabel(end_label)]  # a block of its own: no test
    c = normalize(stmt.cond)
    if stmt.profile is not None and not isinstance(c, s.Cond):
        fn.error(stmt.line, "@branch s'applique à une comparaison simple (pas à && / ||)")
    if not stmt.orelse and len(stmt.then) == 1 and isinstance(stmt.then[0], (s.Break, s.Continue)) and fn.loop_stack:
        # if (c) { break }: one conditional jump to the exit (or to the test), not a jump over a jmp
        exits = fn.loop_stack[-1]
        if isinstance(stmt.then[0], s.Break):
            exits.end_used = True
            target, word = exits.end, "break"
        else:
            exits.next_used = True
            target, word = exits.next, "continue"
        return _cond_jumps(fn, c, target, when=True, text=f"{word} si ({stmt.cond})", profile=stmt.profile)
    if stmt.cold:  # jump out when true; the else (if any) stays on the way
        cold_label = f".L{fn.name}_cold{k}"
        out = _cond_jumps(fn, c, cold_label, when=True, text=f"froid si ({stmt.cond})", profile=stmt.profile)
        out += _lower_block(fn, stmt.orelse)
        out.append(IrLabel(end_label))
        block: list[IrNode] = [IrLabel(cold_label), *_lower_block(fn, stmt.then)]
        if not (isinstance(block[-1], IrInstr) and block[-1].mnemonic in {"jmp", "ret"}):
            block.append(IrInstr("jmp", (LabelOp(end_label),), stmt.line, "jmp <retour du bloc froid>"))
        block.append(IrLabel(f"{cold_label}_end"))
        fn.cold_blocks.append(block)
        return out
    target = else_label if stmt.orelse else end_label
    out = _cond_jumps(fn, c, target, when=False, text=f"si non ({stmt.cond})", profile=stmt.profile)
    then = _lower_block(fn, stmt.then)
    out += then
    if stmt.orelse:
        # a label at the end is reached by a jump (an inner if): the block falls through there
        last = then[-1] if then else None
        if not (isinstance(last, IrInstr) and last.mnemonic in {"jmp", "ret"}):  # else: never falls through
            out.append(IrInstr("jmp", (LabelOp(end_label),), stmt.line, "jmp <fin du if>"))
        out.append(IrLabel(else_label))
        out += _lower_block(fn, stmt.orelse)
    out.append(IrLabel(end_label))
    return out


def _lower_match(fn: _Fn, stmt: s.Match) -> list[IrNode]:
    """match: the dispatch (a jump table or compares, exprs.lower_match_dispatch), then each arm
    under its label, ending with a jump to the end (no fall-through)."""
    k = fn.if_count
    fn.if_count += 1
    base = f".L{fn.name}_match{k}"
    end = f"{base}_end"
    labels = [f"{base}_arm{j}" if arm.values else f"{base}_else" for j, arm in enumerate(stmt.arms)]
    out: list[IrNode] = list(exprs.lower_match_dispatch(fn, stmt, labels, end, f"{base}_table"))
    mark_dispatch(out)
    thread = fn.threads.pop(id(stmt), None)
    away = {j for j, arm in enumerate(stmt.arms) if arm.cold and thread is None}  # rare (pgo.py): after the function
    inline = [j for j in range(len(stmt.arms)) if j not in away]
    for j, (arm, label) in enumerate(zip(stmt.arms, labels, strict=True)):
        if j in away:
            block: list[IrNode] = [IrLabel(label), *_lower_block(fn, arm.body)]
            if not (isinstance(block[-1], IrInstr) and block[-1].mnemonic in {"jmp", "ret"}):
                block.append(IrInstr("jmp", (LabelOp(end),), arm.line, "jmp <retour du bras rare>"))
            block.append(IrLabel(f"{label}_end"))
            fn.cold_blocks.append(block)
            continue
        out.append(IrLabel(label))
        body = _lower_block(fn, arm.body)
        out += body
        last = body[-1] if body else None
        if thread is not None and not (isinstance(last, IrInstr) and last.mnemonic in {"jmp", "ret"}):
            tail = _thread_tail(fn, stmt, thread, labels, end, copy=(j, f"{base}_table{j}"))
            mark_dispatch(tail)
            out += tail
            continue
        final = j == (inline[-1] if inline else -1)  # the last arm on the way falls through to the end
        if not final and not (isinstance(last, IrInstr) and last.mnemonic in {"jmp", "ret"}):
            out.append(IrInstr("jmp", (LabelOp(end),), arm.line, "jmp <fin du match>", dispatch_part=True))
    out.append(IrLabel(end))
    return out


def _lower_goto(fn: _Fn, stmt: s.Goto) -> list[IrNode]:
    """goto (op) [a, b, c]: the jump table of a match whose arms are labels of the function;
    an index outside goes on after the goto. In a loop, each such jump starts an iteration
    for the simulator (one opcode handler per iteration, the jumps never reach the back-edge)."""
    k = fn.if_count
    fn.if_count += 1
    base = f".L{fn.name}_goto{k}"
    after = f"{base}_end"
    fn.jumps += [(n, stmt.line) for n in stmt.labels]
    arms = tuple(s.Arm((s.Imm(j),), (), stmt.line) for j in range(len(stmt.labels)))
    match = s.Match(stmt.value, arms, stmt.line)
    labels = [fn.label(n) for n in stmt.labels]
    if stmt.base is not None and stmt.default is not None:  # the shared table, its address in a variable
        fn.jumps.append((stmt.default, stmt.line))
        out: list[IrNode] = list(
            exprs.lower_match_dispatch(
                fn, match, labels, fn.label(stmt.default), s.table_symbol(fn.name, stmt.base), what="goto",
                dispatch=bool(fn.loop_stack), base=s.Name(stmt.base),
            )
        )  # fmt: skip
    else:
        out = list(
            exprs.lower_match_dispatch(
                fn, match, labels, after, f"{base}_table", what="goto", dispatch=bool(fn.loop_stack)
            )
        )
    mark_dispatch(out)
    out.append(IrLabel(after))
    return out


def _thread_tail(
    fn: _Fn,
    stmt: s.Match,
    thread: tuple[s.Loop, _LoopLabels],
    labels: list[str],
    end: str,
    *,
    copy: tuple[int, str],
) -> list[IrNode]:
    """@threaded: after an arm, the rest of the iteration and the start of the next one, copied
    here: the loop's latch, its test (exit when false), the statements before the match, and
    the dispatch itself. Each arm then has its own indirect jump, which the predictor learns
    separately: the opcode that follows this one (threaded code, `goto *table[op]` in C)."""
    loop, exits = thread
    j, table = copy

    def again(stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        """Lowered a second time: a declaration becomes the assignment of its value."""
        return tuple(
            s.Assign(s.Name(st.name), "", st.init, st.line) if isinstance(st, s.VarDecl) and st.init is not None else st
            for st in stmts
            if not (isinstance(st, s.VarDecl) and st.init is None)
        )

    out: list[IrNode] = list(_lower_block(fn, again(loop.latch)))
    fn.pos = None
    _focus(fn, loop)
    test = _cond_jumps(fn, normalize(loop.cond), exits.end, when=False, text="fin de boucle (test répliqué)")
    exits.end_used = True
    jumps = [k for k, n in enumerate(test) if isinstance(n, IrInstr) and n.mnemonic in isa.JCC]
    if jumps:  # falling through the last one: the next iteration starts here
        last = test[jumps[-1]]
        assert isinstance(last, IrInstr)
        test[jumps[-1]] = dataclasses.replace(last, loop_test=True)
    out += test
    out += _lower_block(fn, again(loop.body[:-1]))
    out += exprs.lower_match_dispatch(fn, stmt, labels, end, table, copy=j)
    return out


def _check_alignment(fn: _Fn, f: s.Function) -> None:
    """`align N` on a pointer: a power of two up to a page, and the placement given by @data
    (offset in a page-aligned buffer) must respect it."""
    data = dict(f.data)
    for p in f.params:
        if p.align is None:
            continue
        t = exprs.type_of(p.kind)
        if t is None or (t.name != "ptr" and t.pointee is None):
            fn.error(p.line, f"align: '{p.name}' n'est pas un pointeur (ptr, ptr<T>)")
        elif p.align < 1 or p.align > PAGE or p.align & (p.align - 1):
            fn.error(p.line, f"align {p.align}: une puissance de 2 entre 1 et {PAGE}")
        elif (offset := data.get(f"{p.name}.offset", 0)) % p.align:
            fn.error(
                f.line, f"@data: {p.name}.offset = {offset} contredit `{p.name}: ... align {p.align}` "
                f"({offset} n'est pas un multiple de {p.align})",
            )  # fmt: skip


PAGE = 4096


LINE = 64
# @expect(own_lines), @expect(publishes(data before flag)): no comparison, checked at compile time
PROPERTIES = frozenset({"own_lines", "publishes", "in_register"})


def _statements(node: object) -> Iterator[object]:
    """Every statement and expression under `node` (dataclasses, tuples), node included."""
    yield node
    if isinstance(node, tuple):
        for x in node:
            yield from _statements(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, (s.Expect, type)):
        for f in dataclasses.fields(node):
            yield from _statements(getattr(node, f.name))


def _writes(node: object) -> Iterator[tuple[s.Index, int]]:
    """The elements of memory a loop writes (`c[i] = ...`, `c[i] += ...`, atomic_add(c[i], ...)),
    with the line of the statement."""
    for st in _statements(node):
        if not isinstance(st, s.Assign):
            continue
        if isinstance(st.target, s.Index):
            yield st.target, st.line
        if isinstance(st.value, s.Atomic) and st.value.args and isinstance(st.value.args[0], s.Index):
            yield st.value.args[0], st.line


def in_register_expects(f: s.Function) -> Iterator[s.Expect]:
    """The @expect(in_register(...)) of f: before fn, or before one of its loops."""
    yield from (e for e in f.expects if e.metric == "in_register")
    for st in _statements(f.body):
        yield from (e for e in getattr(st, "expects", ()) if isinstance(e, s.Expect) and e.metric == "in_register")


@dataclass(frozen=True)
class RegisterClaim:
    """A variable that must stay in a register: named by @expect(in_register(...)) or @hot(...)."""

    line: int
    label: str  # "@expect(in_register(pc, op))" or "@hot(pc, op)": how the messages start
    name: str


def in_register_names(f: s.Function) -> tuple[list[RegisterClaim], list[tuple[int, str]]]:
    """The variables to check, and the errors for names that are not scalar or vector
    variables of f (an array, a global, an unknown name)."""
    kinds = {p.name: p.kind for p in f.params} | {
        st.name: st.kind for st in _statements(f.body) if isinstance(st, s.VarDecl)
    }
    groups = [(e.line, f"@expect({e})", e.word.split(",")) for e in in_register_expects(f)]
    if f.hot:
        groups.insert(0, (f.line, f"@hot({', '.join(f.hot)})", list(f.hot)))
    claims: list[RegisterClaim] = []
    errors: list[tuple[int, str]] = []
    for line, label, names in groups:
        for name in names:
            kind = kinds.get(name)
            if kind is None:
                errors.append((line, f"{label} : '{name}' n'est ni un paramètre ni une variable de {f.name}"))
            elif kind.startswith("["):
                errors.append((line, f"{label} : '{name}' est un tableau : il vit en mémoire"))
            else:
                claims.append(RegisterClaim(line, label, name))
    return claims, errors


def check_hot_count(f: s.Function, limits: dict[str, tuple[int, str]]) -> list[tuple[int, str]]:
    """@hot: refused when it names more variables of a class than the registers that can hold
    them for the whole function. `limits`: class ("entières", "flottantes", "vecteurs") ->
    (registers, which ones)."""
    kinds = {p.name: p.kind for p in f.params} | {
        st.name: st.kind for st in _statements(f.body) if isinstance(st, s.VarDecl)
    }
    count: dict[str, list[str]] = {}
    for name in f.hot:
        t = exprs.type_of(kinds.get(name, ""))
        if t is None:
            continue
        cls = "vecteurs" if t.cls is RegClass.VEC and not t.scalar else (
            "flottantes" if t.cls is RegClass.VEC else "entières")  # fmt: skip
        count.setdefault(cls, []).append(name)
    out: list[tuple[int, str]] = []
    for cls, names in count.items():
        regs, which = limits.get(cls, (0, ""))
        if len(names) > regs:
            out.append((f.line, f"@hot({', '.join(f.hot)}) : {len(names)} variables {cls} chaudes "
                                f"({', '.join(names)}) pour {regs} registres ({which})"))  # fmt: skip
    return out


HOT_LIMITS_X86 = {
    "entières": (len(exprs.POOL_GPR) + len(exprs.SAVED_GPR) - 1, "rsp exclu, un gardé pour les calculs"),
    "flottantes": (15, "xmm0 à xmm15, un gardé pour les calculs"),
    "vecteurs": (15, "ymm0 à ymm15, un gardé pour les calculs"),
}


def check_in_register(f: s.Function, alloc: exprs.Allocation) -> list[tuple[int, str]]:
    """@expect(in_register(a, b)) on x86: each one in a register for the whole function."""
    claims, out = in_register_names(f)
    pinned = {p.name for p in f.params if p.pin is not None} | {
        st.name for st in _statements(f.body) if isinstance(st, s.VarDecl) and (st.pin or reg_info(st.kind))
    }
    for c in claims:
        if c.name in pinned or c.name in alloc.registers:
            continue
        if c.name in alloc.spills:
            d = alloc.spills[c.name]
            where = f"[rsp {'+' if d >= 0 else '-'} {abs(d)}]"
            why = alloc.why.get(c.name, "")
            out.append((c.line, f"{c.label} : '{c.name}' évincée en pile ({where})" + (f" : {why}" if why else "")))
        elif c.name not in alloc.entry_moves:
            out.append((c.line, f"{c.label} : '{c.name}' n'a pas de registre (type sans registre)"))
    return out


def check_own_lines(f: s.Function, globals_: frozenset[str] = frozenset()) -> list[tuple[int, str]]:
    """@expect(own_lines) on a loop: with @data(threads = N), each core writes only lines of its
    own, no false sharing, no line passed from core to core. Decided from @data alone (no
    simulation): a written buffer has a stride, a multiple of 64, from a line boundary, and each
    element written lies within one core's stride."""
    out: list[tuple[int, str]] = []
    data = dict(f.data)
    threads = data.get("threads", 1)
    params = {p.name: p for p in f.params}
    for st in _statements(f.body):
        expects = getattr(st, "expects", ())
        e = next((e for e in expects if isinstance(e, s.Expect) and e.metric == "own_lines"), None)
        if e is None:
            continue
        if threads < 2:
            out.append((e.line, "@expect(own_lines) : n'a de sens qu'à plusieurs cœurs, @data(threads = N), N ≥ 2"))
            continue
        for cell, line in _writes(st):
            name = cell.base
            if name not in params:
                if name in globals_:
                    out.append((line, f"@expect(own_lines) : '{cell}' écrit le global '{name}', commun aux "
                                      f"{threads} cœurs"))  # fmt: skip
                continue  # a local array: on each core's stack
            stride = data.get(f"{name}.stride", 0)
            offset = data.get(f"{name}.offset", 0)
            where = f"@expect(own_lines) : '{cell}'"
            if not stride:
                out.append((line, f"{where} : les {threads} cœurs écrivent le même {name} (pas de {name}.stride) "
                                  "— une cellule commune, pas une ligne à soi"))  # fmt: skip
            elif stride % LINE:
                out.append((line, f"{where} : faux partage, {name}.stride = {stride} n'est pas un multiple de "
                                  f"{LINE} : les cœurs t et t + 1 se partagent une ligne"))  # fmt: skip
            elif offset % LINE:
                out.append((line, f"{where} : {name}.offset = {offset} n'est pas un multiple de {LINE} : le "
                                  "bloc de chaque cœur commence au milieu d'une ligne, que le cœur d'avant "
                                  "touche"))  # fmt: skip
            elif not isinstance(cell.index, s.Imm):
                out.append((line, f"{where} : indice variable, sa portée n'est pas connue à la "
                                  "compilation (false_sharing_per_iter et sharing_per_iter la mesurent en "
                                  "simulation)"))  # fmt: skip
            else:
                t = exprs.type_of(params[name].kind)
                pointee = t.pointee if t is not None and t.pointee else "u64"
                size, start = exprs.ELEM_SIZE.get(pointee, 8), cell.index.value * exprs.ELEM_SIZE.get(pointee, 8)
                if cell.field and (fld := exprs.field_at(pointee, cell.field)) is not None:
                    start, size = start + fld[1], exprs.ELEM_SIZE.get(fld[0], 8)
                if start < 0 or start + size > stride:
                    out.append((line, f"{where} : octets {start} à {start + size - 1}, au-delà de {name}.stride "
                                      f"= {stride} : dans le bloc du cœur suivant"))  # fmt: skip
    return out


def _stores(node: object) -> Iterator[tuple[str, str, int]]:
    """The memory writes and barriers of a loop body, in program order: (pointer written, how,
    line). how: "plain" (c[i] = v), "relaxed" / "acquire" / "release" / "seq_cst" (an atomic of
    that order), "fence" (fence(), pointer "")."""
    for st in _statements(node):
        if not isinstance(st, s.Assign):
            continue
        if isinstance(st.value, s.Atomic):
            a = st.value
            if a.fn == "fence":
                yield "", "fence", st.line
            elif a.fn != "atomic_load" and a.args and isinstance(a.args[0], s.Index):
                yield a.args[0].base, a.order, st.line
        elif isinstance(st.target, s.Index):
            yield st.target.base, "plain", st.line


def check_publishes(f: s.Function, *, tso: bool) -> list[tuple[int, str]]:
    """@expect(publishes(data before flag)) on a loop: a core that sees a store to flag also sees
    the stores to data written before it. On x86 (TSO, `tso`) every store keeps its order: a
    plain store to flag is enough (it still races, races_per_iter). On aarch64 stores do not
    keep their order: flag needs a release store (atomic_store(flag[i], v, release): stlr), a
    release atomic, or a fence() after the data."""
    out: list[tuple[int, str]] = []
    for st in _statements(f.body):
        for e in getattr(st, "expects", ()):
            if not isinstance(e, s.Expect) or e.metric != "publishes":
                continue
            data, flag = e.word.split(",")
            events = list(_stores(st))
            if not any(p == data for p, _, _ in events) or not any(p == flag for p, _, _ in events):
                missing = data if not any(p == data for p, _, _ in events) else flag
                out.append((e.line, f"@expect({e}) : la boucle n'écrit pas {missing}"))
                continue
            for k, (p, how, line) in enumerate(events):
                if p != flag:
                    continue
                before = [(q, h) for q, h, _ in events[:k]]
                if not any(q == data for q, _ in before):
                    out.append((line, f"@expect({e}) : {flag} est écrit avant tout store à {data}"))
                    continue
                last = max(i for i, (q, _) in enumerate(before) if q == data)
                fenced = any(h == "fence" for _, h in before[last + 1 :])
                if how in ("release", "seq_cst") or fenced or tso:
                    continue
                kind = "un store simple" if how == "plain" else f"un atomique {how}"
                out.append((line, f"@expect({e}) : {flag} écrit par {kind} ; sur aarch64 les stores ne gardent "
                                  f"pas leur ordre, un autre cœur peut voir {flag} avant {data}. "
                                  f"atomic_store({flag}[i], v, release) (stlr) ou fence() avant"))  # fmt: skip
    return out


def check_noalias(f: s.Function) -> list[tuple[int, str]]:
    """`noalias` on pointers only; `@data(b = a)` (b inside a's buffer, `b.offset` bytes on)
    must not give a noalias pointer a zone another parameter also reaches."""
    out: list[tuple[int, str]] = []
    params = {p.name: p for p in f.params}
    data = dict(f.data)
    for p in f.params:
        t = exprs.type_of(p.kind)
        if p.noalias and (t is None or (t.name != "ptr" and t.pointee is None)):
            out.append((p.line, f"noalias : '{p.name}' n'est pas un pointeur (ptr, ptr<T>)"))
    length = max(
        (v for k, v in data.items() if "." not in k and k not in DATA_OPTIONS),
        default=1 << 16,
    )
    for name, dist in f.contents:
        if dist.kind != "global" or dist.symbol not in params:
            continue
        target = params[dist.symbol]
        if dist.symbol == name or dict(f.contents).get(dist.symbol, dist).symbol in params:
            out.append((f.line, f"@data({name} = {dist.symbol}) : '{dist.symbol}' doit avoir son propre tampon"))
            continue
        gap = data.get(f"{name}.offset", 0) - data.get(f"{dist.symbol}.offset", 0)
        tt = exprs.type_of(target.kind)
        elem = exprs.ELEM_SIZE.get(tt.pointee or "u64", 8) if tt is not None else 8
        if abs(gap) < length * elem and (params[name].noalias or target.noalias):
            which = name if params[name].noalias else dist.symbol
            out.append((f.line, f"@data({name} = {dist.symbol}, {name}.offset = {gap}) : les zones de {name} et "
                                f"{dist.symbol} se chevauchent, alors que `{which}` est déclaré noalias"))  # fmt: skip
    return out


def _check_expect(fn: _Fn, e: s.Expect, loop: s.Loop) -> None:
    from cpu_lang.uarch import UARCHS  # noqa: PLC0415  (the models import ir, not sema)

    if e.uarch and e.uarch not in UARCHS:
        fn.error(e.line, f"@expect({e}): microarchitecture inconnue '{e.uarch}' ({', '.join(UARCHS)})")
    if e.metric == "bottleneck":
        if e.op not in ("==", "!=") or not e.word:
            fn.error(e.line, f"@expect(bottleneck {e.op} ...): attendu == ou != suivi d'un goulot")
        elif e.word not in BOTTLENECKS:
            fn.error(e.line, f"goulot inconnu '{e.word}' (connus: {', '.join(BOTTLENECKS)})")
    elif e.metric == "frontend":
        if e.op not in ("==", "!=") or e.word not in FRONTENDS:
            fn.error(e.line, f"@expect(frontend == ...): {' | '.join(FRONTENDS)} (LSD, uop cache, décodeurs)")
    elif e.metric == "carried":
        if not e.arg:
            fn.error(e.line, "@expect(carried(x) <= n): nomme la variable dont la chaîne est mesurée")
        elif e.word:
            fn.error(e.line, f"@expect({e}): carried(x) se compare à un nombre de cycles")
    elif e.metric == "carries":
        pass  # the names are checked by the simulator, once the loop's variables are known
    elif not e.op:  # @expect(own_lines): checked from @data (check_own_lines)
        if e.metric not in PROPERTIES:
            fn.error(e.line, f"@expect({e}): attendu une comparaison, ou une propriété ({', '.join(PROPERTIES)})")
    elif e.per:
        fn.error(e.line, f"@expect({e}) : per = ... ne se met que devant un scope (#596)")
    elif e.at:
        pass  # @branch(mispredict_rate <= 0.02): checked by the parser
    elif e.arg:
        fn.error(e.line, f"@expect({e}): seule carried(x) prend une variable")
    elif e.metric == "vs_c":
        fn.error(e.line, f"@expect({e}) : vs_c porte sur l'appel entier, il se place avant fn")
    elif e.metric not in METRICS:
        known = ", ".join(sorted(METRICS | {"bottleneck", "frontend"} | PROPERTIES))
        fn.error(e.line, f"métrique inconnue '{e.metric}' (connues: {known})")
    elif e.word:
        fn.error(e.line, f"@expect({e}): {e.metric} se compare à un nombre")
    elif e.metric == "cycles_per_element" and not loop.elements:
        fn.error(e.line, "cycles_per_element: seulement pour une boucle générée (sum, max, min, for)")


def _lower_loop(fn: _Fn, loop: s.Loop) -> list[IrNode]:
    """do { body } [next:] latch ; cmp + jcc back. `break` jumps after the loop, `continue` to
    `next` (the latch, then the test). The back-edge is the last jcc: a condition ending with
    || would need a second one, it is refused."""
    k = fn.loop_count
    label = f".L{fn.name}_loop{k}"
    fn.loop_count += 1
    for e in loop.expects:
        _check_expect(fn, e, loop)
    exits = _LoopLabels(f".L{fn.name}_end{k}", f".L{fn.name}_next{k}")
    fn.loop_stack.append(exits)
    if loop.threaded and loop.body and isinstance(loop.body[-1], s.Match):
        fn.threads[id(loop.body[-1])] = (loop, exits)
    body = _lower_block(fn, loop.body)
    fn.loop_stack.pop()
    switch = not loop.threaded and bool(loop.body) and isinstance(loop.body[-1], s.Match)
    if switch:  # a match loop: from an arm to the next, the statements before the match too
        first = next((k for k, n in enumerate(body) if isinstance(n, IrInstr) and n.dispatch_part), 0)
        mark_dispatch(body, 0, first)
    tail_start = len(body)
    if exits.next_used:
        body.append(IrLabel(exits.next))
    body += _lower_block(fn, loop.latch)
    fn.pos = None  # the test: at the end of the body, where any variable of the loop may be live
    if s.is_always(loop.cond):  # left by return or break only: an unconditional back-edge
        at = (
            loop.cond.line if isinstance(loop.cond, s.Cond) and loop.cond.line > 0 else loop.line
        )  # `while (1 == 1)`: its line
        back = IrInstr("jmp", (LabelOp(label),), at, "jmp <début de boucle>")
        fn.track(back)
        body.append(back)
        out_always: list[IrNode] = [IrLoop(label, body, loop.expects, loop.line, loop.role, loop.elements)]
        if exits.end_used:
            out_always.append(IrLabel(exits.end))
        return out_always
    c = normalize(loop.cond)
    last = c
    while isinstance(last, s.BoolOp) and last.op == "&&":
        last = last.rhs
    if isinstance(last, s.BoolOp):
        fn.error(loop.line, f"condition de boucle ({loop.cond}) : un || final ferait deux retours de boucle ; "
                 "écris la boucle avec if (...) { break }")  # fmt: skip
        return [IrLoop(label, body, loop.expects, loop.line, loop.role, loop.elements)]
    _focus(fn, loop)
    needs_exit = isinstance(c, s.BoolOp)
    body += _cond_jumps(fn, c, label, when=True, text="début de boucle", skip=exits.end)
    if switch:  # ... and the latch and the test
        mark_dispatch(body, tail_start)
    out: list[IrNode] = [IrLoop(label, body, loop.expects, loop.line, loop.role, loop.elements)]
    if exits.end_used or needs_exit:
        out.append(IrLabel(exits.end))
    return out


def _lower_break(fn: _Fn, stmt: s.Break | s.Continue) -> list[IrNode]:
    word = "break" if isinstance(stmt, s.Break) else "continue"
    if not fn.loop_stack:
        fn.error(stmt.line, f"{word} hors d'une boucle")
        return []
    exits = fn.loop_stack[-1]
    if isinstance(stmt, s.Break):
        exits.end_used = True
        target, text = exits.end, "jmp <break: après la boucle>"
    else:
        exits.next_used = True
        target, text = exits.next, "jmp <continue: test de la boucle>"
    ir = IrInstr("jmp", (LabelOp(target),), stmt.line, text, origin=word)
    fn.track(ir)
    return [ir]


def _with_frame(body: list[IrNode], size: int, line: int) -> list[IrNode]:
    """Reserve `size` bytes below rsp for spilled variables: `sub rsp` at the entry, `add rsp`
    before every ret."""
    origin = f"cadre de pile: {size} o pour les variables en mémoire"

    def frame(m: str) -> IrInstr:
        return IrInstr(m, (RegOp("rsp"), ImmOp(size)), line, f"{m} rsp, {size}", origin=origin)

    def walk(nodes: list[IrNode]) -> list[IrNode]:
        out: list[IrNode] = []
        for n in nodes:
            if isinstance(n, IrLoop):
                n.body = walk(n.body)
            elif isinstance(n, IrInstr) and (n.mnemonic == "ret" or n.tail):
                out.append(frame("add"))
            out.append(n)
        return out

    return [frame("sub"), *walk(body)]


def _with_frame_pointer(body: list[IrNode], alloc: exprs.Allocation, line: int) -> list[IrNode]:
    """#373, `on stack @max(N)` arrays: rsp moves down during the function. rbp = rsp once the frame
    is reserved; what the frame holds (spills, local arrays, cold saves, stack arguments) is
    addressed from rbp, the outgoing arguments of the calls from rsp (they go where it is); and
    mov rsp, rbp before every return gives the arrays back."""
    origin = f"cadre dynamique (tableaux sur la pile, {alloc.dynamic} o au plus) : rbp tient le cadre"

    def framed(i: IrInstr) -> IrInstr:
        ops = tuple(
            dataclasses.replace(o, base="rbp") if isinstance(o, MemOp) and o.base == "rsp" and o.disp >= alloc.outgoing
            else o for o in i.operands
        )  # fmt: skip
        if ops == i.operands:
            return i
        left = any(isinstance(o, MemOp) and o.base == "rsp" for o in ops)  # an outgoing argument still from rsp
        return dataclasses.replace(i, operands=ops, source=i.source if left else i.source.replace("[rsp", "[rbp"))

    def walk(nodes: list[IrNode]) -> list[IrNode]:
        out: list[IrNode] = []
        for n in nodes:
            if isinstance(n, IrLoop):
                n.body = walk(n.body)
            elif isinstance(n, IrInstr):
                if n.mnemonic == "ret" or n.tail:
                    out.append(IrInstr("mov", (RegOp("rsp"), RegOp("rbp")), n.line, "mov rsp, rbp", origin=origin))
                n = framed(n)  # noqa: PLW2901
            out.append(n)
        return out

    return [IrInstr("mov", (RegOp("rbp"), RegOp("rsp")), line, "mov rbp, rsp", origin=origin), *walk(body)]


def _with_saved(body: list[IrNode], saved: list[str], registers: dict[str, str], line: int) -> list[IrNode]:
    """Callee-saved registers taken by variables: `push` at the entry, `pop` (reverse order)
    before every ret."""
    owner = {reg_info(r).canonical: v for v, r in registers.items() if reg_info(r) is not None}  # type: ignore[union-attr]

    def save(m: str, reg: str) -> IrInstr:
        who = f"pris par '{owner[reg]}'" if reg in owner else "pris par le cadre dynamique" if reg == "rbp" else "pris"
        why = f"{reg} est callee-saved (ABI System V), {who}: sauvegardé à l'entrée"
        return IrInstr(m, (RegOp(reg),), line, f"{m} {reg}", origin=why)

    def walk(nodes: list[IrNode]) -> list[IrNode]:
        out: list[IrNode] = []
        for n in nodes:
            if isinstance(n, IrLoop):
                n.body = walk(n.body)
            elif isinstance(n, IrInstr) and (n.mnemonic == "ret" or n.tail):
                out.extend(save("pop", r) for r in reversed(saved))
            out.append(n)
        return out

    return [*(save("push", r) for r in saved), *walk(body)]


def _as_entry(body: list[IrNode], params: int, line: int) -> list[IrNode]:
    """@entry: the kernel jumped here, rsp on argc (then argv[], 0, envp[]). argc, argv, envp
    into the registers of the first parameters, then `push 0`: the stack of a call (rsp + 8
    aligned on 16, a null return address where gdb's backtrace stops). Nothing to return to:
    each ret becomes ud2, a trap."""
    shim = [
        IrInstr("mov", (RegOp("rdi"), MemOp("rsp", None, 1, 0, "qword")), line, "mov rdi, qword [rsp]",
                origin="@entry : argc, au sommet de la pile que le noyau a préparée"),
        IrInstr("lea", (RegOp("rsi"), MemOp("rsp", None, 1, 8)), line, "lea rsi, [rsp + 8]",
                origin="@entry : argv, les adresses des arguments, juste au-dessus"),
        IrInstr("lea", (RegOp("rdx"), MemOp("rsp", "rdi", 8, 16)), line, "lea rdx, [rsp + rdi*8 + 16]",
                origin="@entry : envp, après argv et son 0 final"),
    ][:params]  # fmt: skip
    shim.append(
        IrInstr("push", (ImmOp(0),), line, "push 0",
                origin="@entry : une adresse de retour nulle, la pile d'un appel (gdb s'arrête là)")
    )  # fmt: skip

    def walk(nodes: list[IrNode]) -> list[IrNode]:
        out: list[IrNode] = []
        for n in nodes:
            if isinstance(n, IrLoop):
                n.body = walk(n.body)
            elif isinstance(n, IrInstr) and n.mnemonic == "ret":
                why = "fin de @entry : personne où revenir ; un appel système exit doit venir avant"
                n = IrInstr("ud2", (), n.line, "ud2", origin=why)  # noqa: PLW2901
            out.append(n)
        return out

    return [*shim, *walk(body)]


def _with_stack_args(body: list[IrNode], alloc: exprs.Allocation, line: int) -> list[IrNode]:
    """Parameters passed on the stack that live in a register: loaded after the prologue."""
    loads: list[IrNode] = []
    for name, reg in alloc.registers.items():
        if name not in alloc.stack_args:
            continue
        mem = MemOp("rsp", None, 1, alloc.entry_offset(name), "qword")
        why = f"'{name}' : argument passé par la pile (System V, au-delà du 6e entier)"
        loads.append(IrInstr("mov", (RegOp(reg), mem), line, f"mov {name}, qword [rsp + {mem.disp}]", origin=why))
    if not loads:
        return body
    prologue = len(alloc.saved) + (1 if alloc.frame else 0)
    return [*body[:prologue], *loads, *body[prologue:]]


def _ends(stmts: tuple[s.Stmt, ...]) -> bool:
    """The last statement leaves the function (return, ret, jmp)."""
    while stmts and isinstance(stmts[-1], (s.OverflowMode, s.OptMode)):  # the end of an overflow(check) { } block
        stmts = stmts[:-1]
    if not stmts:
        return False
    last = stmts[-1]
    if isinstance(last, s.Loop) and s.is_always(last.cond):  # return tail: left by its returns only
        return not any(isinstance(n, s.Break) for n in _own_level(last.body))
    return isinstance(last, s.Return) or (isinstance(last, s.Instr) and last.mnemonic in {"ret", "jmp"})


def _own_level(stmts: tuple[s.Stmt, ...]) -> list[s.Stmt]:
    """The statements of a loop body, inside its ifs and matches, not inside inner loops."""
    out: list[s.Stmt] = []
    for st in stmts:
        out.append(st)
        if isinstance(st, s.If):
            out += _own_level(st.then) + _own_level(st.orelse)
        elif isinstance(st, s.Match):
            for arm in st.arms:
                out += _own_level(arm.body)
    return out


def _with_vzeroupper(fn: _Fn, body: list[IrNode]) -> list[IrNode]:
    """ymm registers used: vzeroupper before every ret that lacks one (no AVX/SSE transition
    penalty in the caller); not when the result is a 256-bit vector (ymm0 would lose it)."""
    if not fn.uses_ymm:
        return body
    keep = fn.ret is not None and fn.ret.cls is RegClass.VEC and fn.ret.bits > 128

    def walk(nodes: list[IrNode]) -> list[IrNode]:
        out: list[IrNode] = []
        for n in nodes:
            if isinstance(n, IrLoop):
                n.body = walk(n.body)
            elif isinstance(n, IrInstr) and (n.mnemonic == "ret" or n.tail):
                prev = next((p for p in reversed(out) if isinstance(p, IrInstr)), None)
                if prev is None or prev.mnemonic != "vzeroupper":
                    if keep:
                        fn.warn(
                            n.line, "résultat en ymm0: pas de vzeroupper (pénalité AVX/SSE possible chez l'appelant)"
                        )
                    else:
                        why = "ymm utilisés: vzeroupper implicite"
                        out.append(IrInstr("vzeroupper", (), n.line, "vzeroupper", origin=why))
            out.append(n)
        return out

    return walk(body)


_MEM_SIZE = {"byte": 1, "word": 2, "dword": 4, "qword": 8, "xmmword": 16, "ymmword": 32, "zmmword": 64}


def _frame(f: s.Function, fn: _Fn) -> Frame:
    kinds = {st.name: st.kind for st in exprs.walk(f.body) if isinstance(st, s.VarDecl)}
    slots: list[StackSlot] = []
    for name, disp in fn.alloc.spills.items():
        mem = fn.spills.get(name)
        size = _MEM_SIZE.get(mem.size or "qword", 8) if mem is not None else 8
        t = fn.types.get(name)
        slots.append(StackSlot(name, disp, size, "spill", t.name if t is not None else "?"))
    for name, disp in fn.alloc.arrays.items():
        elem, count = kinds[name][1:-1].split("; ")
        slots.append(StackSlot(name, disp, exprs.ELEM_SIZE[elem] * int(count), "array", kinds[name]))
    slots.sort(key=lambda sl: sl.disp)
    return Frame(list(fn.alloc.saved), fn.alloc.frame, slots, fn.alloc.dynamic)


def _declare_globals(fn: _Fn, globals_: list[s.Global]) -> None:
    """A global scalar is read and written in place ([rip + name]), like a spilled variable;
    a global array is reached through a pointer of the same name (set by comptime)."""
    for g in globals_:
        if g.name in fn.functions:
            fn.error(g.line, f"'{g.name}': une fonction porte déjà ce nom")
        if g.tls:  # a pointer of the same name (comptime._with_tls)
            continue
        if g.const and g.count is not None:
            fn.readonly.add(g.name)
        if not g.symbol or g.count is not None:
            continue
        t = exprs.type_of(g.kind)
        if t is None or t.pointee is not None or (t.cls is RegClass.VEC and not t.scalar):
            fn.error(g.line, f"'{g.name}': type de global inconnu '{g.kind}'")
            continue
        if t.cls is RegClass.GPR and t.width < 64:
            fn.error(g.line, f"'{g.name}': global {g.kind} : u64 / i64 (ou un tableau [{g.kind}; 1])")
            continue
        size = "qword" if t.cls is RegClass.GPR or t.elem == "f64" else "dword"
        fn.spills[g.name] = s.Mem((), size, g.name)
        fn.types[g.name] = t
        if g.const:
            fn.readonly.add(g.name)


def _with_entry_moves(
    body: list[IrNode], alloc: exprs.Allocation, fn: _Fn, line: int, params: tuple[s.Param, ...] = ()
) -> list[IrNode]:
    """Parameters copied out of their ABI register at the entry (a call or a div would
    overwrite it); narrow integer parameters extended to 64 bits (System V leaves the upper
    bits of a u8, u16, u32 argument undefined)."""
    moves: list[IrNode] = []
    for name, abi in alloc.entry_moves.items():
        src = RegOp(abi)
        t = fn.types.get(name)
        vec = src.info.cls is not RegClass.GPR
        mov = ("vmovapd" if t is not None and t.elem == "f64" else "vmovaps") if vec else "mov"
        why = f"'{name}' : copié hors de {abi}, écrit plus loin (appel ou div)"
        if name in alloc.addressed:
            why = f"'{name}' : son adresse est prise (&{name}) : copié de {abi} dans la pile"
        if name in alloc.registers:
            dest: RegOp | MemOp = RegOp(alloc.registers[name])
        elif name in alloc.spills:
            size = "qword" if not vec else ("ymmword" if src.info.bits == 256 else "xmmword")
            if t is not None and t.scalar:
                size, mov = exprs.SIZE_NAME[exprs.ELEM_SIZE[t.name]], "vmovsd" if t.name == "f64" else "vmovss"
            elif vec:
                mov = "vmovups"
            dest = MemOp("rsp", None, 1, alloc.spills[name], size)
        else:
            continue
        moves.append(IrInstr(mov, (dest, src), line, f"{mov} {name}, {abi}", origin=why))
    moves = list(_parallel([m for m in moves if isinstance(m, IrInstr)], line))
    for p in params:
        t = fn.types.get(p.name)
        reg = alloc.registers.get(p.name)
        if t is None or t.cls is not RegClass.GPR or t.width == 64 or reg is None:
            continue
        c = reg_info(reg).canonical  # type: ignore[union-attr]
        low, r32, r64 = (RegOp(exprs.sized(c, RegClass.GPR, b)) for b in (t.width, 32, 64))
        why = f"'{p.name}: {t.name}' : bits hauts indéfinis à l'appel (System V), étendu à 64 bits"
        if t.signed:
            m, ops = ("movsxd" if t.width == 32 else "movsx"), (r64, low)
        elif t.width == 32:
            m, ops = "mov", (r32, r32)
        else:
            m, ops = "movzx", (r32, low)
        moves.append(IrInstr(m, ops, line, f"{m} {p.name}, {p.name}", origin=why))
    if not moves:
        return body
    prologue = len(alloc.saved) + (1 if alloc.frame else 0)
    return [*body[:prologue], *moves, *body[prologue:]]


def _canon(op: IrOperand) -> str | None:
    return info.canonical if isinstance(op, RegOp) and (info := reg_info(op.name)) is not None else None


def _where(allocated: dict[str, str], name: str) -> str | None:
    info = reg_info(allocated.get(name, ""))
    return info.canonical if info is not None else None


def _parallel(moves: list[IrInstr], line: int) -> list[IrInstr]:
    """The entry copies happen at once: `p3: rcx -> r9` must wait until `p5: r9 -> r15` has
    read r9. A copy goes first when no copy still to do reads its destination; a cycle
    (rdi <-> rsi) is broken by an xchg (general registers; vectors take no part in one: their
    destinations are never argument registers of another vector parameter here)."""
    pending = list(moves)
    out: list[IrInstr] = []
    while pending:
        ready = next(
            (m for m in pending if (d := _canon(m.operands[0])) is None
             or all(_canon(o.operands[1]) != d for o in pending if o is not m)),
            None,
        )  # fmt: skip
        if ready is not None:
            out.append(ready)
            pending.remove(ready)
            continue
        m = pending.pop(0)  # a cycle: swap, then whoever read m's destination reads m's source
        dest, src = m.operands
        assert isinstance(dest, RegOp) and isinstance(src, RegOp) and m.mnemonic == "mov"
        out.append(IrInstr("xchg", (dest, src), line, f"xchg {dest.name}, {src.name}", origin=m.origin))
        pending = [
            dataclasses.replace(o, operands=(o.operands[0], src)) if _canon(o.operands[1]) == _canon(dest) else o
            for o in pending
        ]
        pending = [o for o in pending if _canon(o.operands[0]) != _canon(o.operands[1])]  # now in place
    return out


SHORTAGE = "plus de registre libre pour"  # a temporary missing (exprs, sema)


# Names gas (Intel syntax) reads as operators or keywords: `call shl` does not assemble (checked
# with GNU as; mul, add, div... are fine as symbols)
SEGMENTS = frozenset({"cs", "ds", "es", "fs", "gs", "ss"})  # `ss:` a prefix: `.size ss, ...` is not a constant
GAS_OPERATORS = frozenset(
    {"shl", "shr", "and", "or", "xor", "not", "mod", "eq", "ne", "lt", "le", "gt", "ge", "flat", "rip", "st"}
    | {"offset", "short", "near", "far"}
    | SEGMENTS
)


def _scaling(f: s.Function, fn: _Fn, ir: IrFunction) -> tuple[tuple[s.Expect, ...], tuple[str, tuple[int, ...]] | None]:
    """@expect(scaling(8) >= 6) (#203): N among the values of @data(t = scaling(...))."""
    contracts = tuple(e for e in f.expects if e.metric == "scaling")
    for e in contracts:
        if f.scaled is None:
            fn.error(e.line, f"@expect({e}) : écris le paramètre du nombre de threads, @data(t = scaling(1, 2, 4, 8))")
        elif int(e.arg) not in f.scaled[1]:
            fn.error(e.line, f"@expect({e}) : {e.arg} n'est pas dans scaling{f.scaled[1]}")
    return contracts, f.scaled


def _scope_contracts(f: s.Function, fn: _Fn) -> tuple[tuple[int, s.Expect], ...]:
    """@expect(transfers_per_msg <= 0.2, per = n) before a scope (#596): n a parameter given by
    @data, or a number; the co-simulation runs with @data."""
    from cpu_lang.uarch import UARCHS  # noqa: PLC0415  (the models import ir, not sema)

    data = dict(f.data)
    for _, e in f.scopes:
        if e.uarch and e.uarch not in UARCHS:
            fn.error(e.line, f"@expect({e}): microarchitecture inconnue '{e.uarch}' ({', '.join(UARCHS)})")
        if e.per and not e.per.isdigit() and e.per not in data:
            fn.error(e.line, f"@expect({e}) : per = {e.per}, un paramètre que @data donne, ou un nombre")
        if e.per.isdigit() and int(e.per) == 0:
            fn.error(e.line, f"@expect({e}) : per = 0")
    return f.scopes


def analyze(
    module: s.Module, *, avx512: bool = False, target: Target = X86_64, keep: frozenset[str] = frozenset()
) -> tuple[Program, list[Diagnostic]]:
    """Checks and lowers `module` for `target`: the functions of the file, and the imported ones they
    reach (or named in `keep`)."""
    module, diags = prepared(module, target=target, keep=keep)
    if target is not X86_64:
        from cpu_lang import aarch64  # noqa: PLC0415 - it uses front()

        return aarch64.lower_module(module, diags)
    return _x86(module, diags, avx512)


def prepared(
    module: s.Module, *, target: Target = X86_64, keep: frozenset[str] = frozenset()
) -> tuple[s.Module, list[Diagnostic]]:
    """The module as the lowering gets it: the functions reached, the instruction set chosen, then
    `front` (`cpu-lang ir --front` writes it: the self-hosted compiler checks its passes there)."""
    from cpu_lang.comptime import select_isa  # noqa: PLC0415  (comptime imports the parser)
    from cpu_lang.modules import reached  # noqa: PLC0415

    plan = pgo.INSTRUMENT.get()
    if plan is not None and any(f.name == "main" for f in module.functions):  # cpu-lang pgo
        module = pgo.wrap_main(module, target.name, plan.output)  # main writes the counters when it returns
    module = reached(select_isa(module, neon=target is not X86_64), keep)
    return front(module, target)


def check_same_as(module: s.Module) -> list[tuple[int, str, s.Function]]:
    """`@same_as(ref)`: ref is another function of the program that both run on the same @data
    (equivalence.py): as many parameters, of the same types in order. A parameter written as a
    register (`a: rdi`, a function written by hand) takes the place of the one facing it: the
    register where the ABI passes it. The result: the same type, or none declared on the side
    written in registers (it leaves it in rax)."""
    out: list[tuple[int, str, s.Function]] = []
    by_name = {f.name: f for f in module.functions}

    def sign(f: s.Function) -> str:
        return f"{f.name}({', '.join(p.kind for p in f.params)})" + (f" -> {f.ret}" if f.ret else "")

    def by_hand(f: s.Function) -> bool:
        return any(exprs.type_of(p.kind) is None for p in f.params)

    def place(where: str | int | None) -> str | None:
        info = reg_info(where) if isinstance(where, str) else None
        return info.canonical if info is not None else None

    def clash(f: s.Function, ref: s.Function) -> str | None:
        if len(f.params) != len(ref.params):
            return f"{len(f.params)} paramètre(s) contre {len(ref.params)}"
        abi = (exprs.arg_locations(f.params), exprs.arg_locations(ref.params))
        for p, q in zip(f.params, ref.params, strict=True):
            typed = (exprs.type_of(p.kind) is not None, exprs.type_of(q.kind) is not None)
            if typed == (True, True) and p.kind != q.kind:
                return f"{p.name}: {p.kind} contre {q.name}: {q.kind}"
            at = [abi[k].get(x.name) if typed[k] else x.kind for k, x in enumerate((p, q))]  # `a: rdi`: rdi
            if typed != (True, True) and place(at[0]) != place(at[1]):
                return f"{p.name} arrive dans {at[0]}, {q.name} dans {at[1]}"
        if f.ret != ref.ret and not (f.ret is None and by_hand(f)) and not (ref.ret is None and by_hand(ref)):
            return f"résultat {f.ret or 'aucun'} contre {ref.ret or 'aucun'}"
        return None

    for f in module.functions:
        if f.same_as is None:
            continue
        ref = by_name.get(f.same_as)
        where = f"@same_as({f.same_as})"
        if f.same_as == f.name:
            out.append((f.line, f"{where} : {f.name} se compare à une autre fonction, pas à elle-même", f))
        elif ref is None:
            out.append((f.line, f"{where} : pas de fonction '{f.same_as}'", f))
        elif (why := clash(f, ref)) is not None:
            out.append((f.line, f"{where} : {sign(f)} et {sign(ref)} ne prennent pas les mêmes @data ({why})", f))
    return out


def _calls_named(name: str, node: object) -> bool:
    """A call to `name` anywhere in node (a condition, an argument, a nested block)."""
    if isinstance(node, s.FnCall) and node.fn == name and node.via is None:
        return True
    if isinstance(node, (tuple, list)):
        return any(_calls_named(name, x) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_calls_named(name, getattr(node, f.name)) for f in dataclasses.fields(node))
    return False


def front(module: s.Module, target: Target = X86_64) -> tuple[s.Module, list[Diagnostic]]:
    """What every target shares: struct layouts, size_of, function pointers, structs by value,
    calls and divisions out of the conditions."""
    diags: list[Diagnostic] = [
        Diagnostic(Level.ERROR, line, msg) for line, msg in exprs.register_structs(module.structs)
    ]
    module = threads.tls_entries(module)  # tls var: each @entry sets up the main thread's block (#192)
    declared = {f.name for f in [*module.functions, *module.externs]}
    if "syscall" not in declared and _calls_named("syscall", (module.functions, module.tests)):
        module = dataclasses.replace(module, externs=[*module.externs, exprs.SYSCALL])  # the builtin
    if "cl_clone3" not in declared and _calls_named("cl_clone3", (module.functions, module.tests)):
        module = dataclasses.replace(module, externs=[*module.externs, exprs.CL_CLONE3])  # std.thread
    if "cl_tls_init" not in declared and _calls_named("cl_tls_init", (module.functions, module.tests)):
        module = dataclasses.replace(module, externs=[*module.externs, exprs.CL_TLS_INIT])  # @entry
    diags += [Diagnostic(Level.ERROR, line, msg, file=f.source) for line, msg, f in check_same_as(module)]
    diags += [Diagnostic(Level.WARNING, line, msg, file=f.source) for line, msg, f in unsafes.warnings(module)]
    diags += [Diagnostic(Level.ERROR, line, msg, file=f.source) for line, msg, f in enums.check_matches(module)]
    module, folded = exprs.fold_sizes(module)  # size_of(Node), align_of(Node): constants
    module = probes.insert(module, target, exprs.ELEM_SIZE)  # on stack @max(N) past the guard: probed (#375)
    for line, msg, f in folded:
        diags.append(Diagnostic(Level.ERROR, line, msg, file=f.source))
    module, arrays = arrayfields.rewrite(module)  # r[0].data[i]: one access
    for line, msg, f in arrays:
        diags.append(Diagnostic(Level.ERROR, line, msg, file=f.source))
    module, addresses = fnptrs.rewrite(module)  # &f, h(x) through a variable of type fn(...)
    for line, msg, f in addresses:
        diags.append(Diagnostic(Level.ERROR, line, msg, file=f.source))
    module, by_value = structvars.by_value(module)  # var it: Item -> a one-element array in the frame
    for line, msg, f in by_value:
        diags.append(Diagnostic(Level.ERROR, line, msg, file=f.source))
    module, hoisting = conditions.hoist(module)  # calls and divisions out of the conditions
    for line, msg, f in hoisting:
        diags.append(Diagnostic(Level.ERROR, line, msg, file=f.source))
    diags += [Diagnostic(Level.ERROR, line, msg, file=f.source) for line, msg, f in frames.check(module)]
    module, inlined = inline.inline(module)  # @inline: the calls are statements of their own by now
    diags.extend(inlined)
    module, tails = tailcall.tail_calls(module)  # return tail f(a): f itself, a loop
    diags.extend(tails)
    module, refused = opt.run(module, target)  # @opt(...): the passes named, in their order; nothing without it
    diags.extend(refused)
    if not any(d.level is Level.ERROR for d in diags):
        module = fields.promote(module)  # v.len of a local struct, in a loop: a variable
    plan = pgo.INSTRUMENT.get()
    if plan is not None and any(f.name == pgo.WRAPPED for f in module.functions):  # cpu-lang pgo
        module = pgo.instrument(module, plan)  # a counter in each block
    elif plan is None:  # X.profile next to the source: the runs of each block, for the allocator
        module, stale = pgo.apply(module, target.name)
        diags += [Diagnostic(Level.ERROR, line, msg, file=f.source) for line, msg, f in stale]
    return module, diags


def _x86(module: s.Module, diags: list[Diagnostic], avx512: bool) -> tuple[Program, list[Diagnostic]]:
    lowered: dict[str, IrFunction] = {}
    names = frozenset(f.name for f in [*module.functions, *module.externs])
    writes: dict[str, set[str]] = {}  # function -> registers a call to it may change

    def written(name: str) -> set[str]:
        return writes.get(name, set(exprs.POOL_GPR) | {f"zmm{k}" for k in range(32)})  # unknown: all caller-saved

    # callees first, so that the allocator of a caller knows the registers they write
    order: list[s.Function] = []
    by_name = {f.name: f for f in module.functions}
    signatures = {f.name: f for f in module.externs} | by_name
    pool: dict[tuple[str, int, float, str], s.Global] = {}  # shared: one constant per value and shape
    for f in [*module.functions, *module.externs]:
        if f.name in GAS_OPERATORS:  # `call shl`: an operator of gas's Intel syntax, not a symbol
            what = "un registre de segment" if f.name in SEGMENTS else "un opérateur de l'assembleur (syntaxe Intel)"
            msg = f"fonction '{f.name}' : {what}, `call {f.name}` ne s'assemble pas"
            diags.append(Diagnostic(Level.ERROR, f.line, msg, file=f.source))
        elif reg_info(f.name) is not None:  # `call rax` assembles: an indirect call through rax
            msg = f"fonction '{f.name}' : un nom de registre, `call {f.name}` serait un appel indirect par {f.name}"
            diags.append(Diagnostic(Level.ERROR, f.line, msg, file=f.source))
    for f in module.externs:
        if f.name in by_name:
            diags.append(Diagnostic(Level.ERROR, f.line, f"extern {f.name}: une fonction du programme porte ce nom"))
        if f.ret is not None and f.ret != exprs.NORETURN and exprs.type_of(f.ret) is None:
            diags.append(Diagnostic(Level.ERROR, f.line, f"extern {f.name}: type de retour inconnu '{f.ret}'"))
        for p in f.params:
            if exprs.type_of(p.kind) is None:
                msg = f"extern {f.name}: '{p.name}: {p.kind}' : un type (u64, ptr<u8>, f64...), l'ABI place l'argument"
                diags.append(Diagnostic(Level.ERROR, p.line, msg))
    noreturn = frozenset(f.name for f in module.externs if f.ret == exprs.NORETURN)
    state: dict[str, int] = {}

    def visit(f: s.Function) -> None:
        if state.get(f.name):
            return  # done, or in progress (recursion)
        state[f.name] = 1
        for callee in exprs.callees(f):
            if callee in by_name:
                visit(by_name[callee])
        state[f.name] = 2
        order.append(f)

    for f in module.functions:
        visit(f)

    arrays = {g.name for g in module.globals if g.count is not None and g.symbol and not g.tls}

    def lower_function(written_f: s.Function, held: int, hungry: dict[int, int] | None = None) -> IrFunction:
        f, folded = views.fold(written_f)  # pointers that only name a place: in the addresses. The checks: as written
        f = views.globals_at(f, arrays)
        clobbered = set().union(*(written(c) for c in exprs.callees(f) if c in by_name))
        typed = exprs.fn_calls(f)
        outgoing = 0
        call_writes: dict[str, frozenset[str]] = {}  # callee -> registers a call to it writes
        for call in typed:  # arguments and result of a typed call: written at each call
            callee = exprs.indirect_signature(call) if call.via is not None else signatures.get(call.fn)
            if callee is None:
                clobbered |= written(call.fn)
                continue
            if exprs.is_syscall(callee):  # the kernel keeps every register but these
                regs = set(X86_64.syscall_writes) | {reg_info(r).canonical for r in X86_64.syscall_regs}  # type: ignore[union-attr]
                call_writes[call.fn] = frozenset(regs)
                clobbered |= regs
                continue
            regs = set(written(call.fn)) | calls.RETURN_REGS  # extern: every caller-saved register
            regs |= {reg_info(r).canonical for r in exprs.results_of(callee.ret) or []}  # type: ignore[union-attr]
            for place in exprs.arg_locations(callee.params).values():
                if isinstance(place, str):
                    regs.add(reg_info(place).canonical)  # type: ignore[union-attr]
                else:
                    outgoing = max(outgoing, place)
            call_writes[call.fn] = frozenset(regs)
            clobbered |= regs
        alloc = exprs.allocate(
            f,
            clobbered,
            # return tail g(x): no call from our frame (jmp after the epilogue), nothing lives after it
            strict=any(call.mode != "tail" for call in typed),
            aligned=any(call.mode != "tail" and not exprs.is_syscall(signatures.get(call.fn)) for call in typed),
            outgoing=outgoing,
            call_writes=call_writes,
            noreturn=noreturn,
            held=held,
            hungry=hungry,
        )
        fn = _Fn(f.name, avx512, diags, functions=names, alloc=alloc, signatures=signatures, pool=pool)
        if f.ret == exprs.NORETURN:
            fn.error(f.line, "-> noreturn : seulement pour un extern (abort, exit) ; ici, le ret serait atteint")
        elif (kinds := exprs.ret_kinds(f.ret)) is not None:
            types = [exprs.type_of(k) for k in kinds]
            if any(t is None for t in types):
                fn.error(f.line, f"type de retour inconnu dans '{f.ret}' ({exprs.TYPE_NAMES})")
            elif isinstance(bad := exprs.result_registers(types), str):  # type: ignore[arg-type]
                fn.error(f.line, f"-> {f.ret} : {bad}")
            else:
                fn.rets = types  # type: ignore[assignment]
        elif f.ret is not None:
            fn.ret = exprs.type_of(f.ret)
            if fn.ret is None:
                fn.error(f.line, f"type de retour inconnu '{f.ret}' ({exprs.TYPE_NAMES})")
        for line, msg in fn.alloc.errors:
            fn.error(line, msg)
        fn.defined.add("rsp")
        fn.pushed |= set(fn.alloc.saved)  # saved by the prologue that _with_saved adds
        if fn.alloc.dynamic:
            fn.pushed.add("rsp")  # #373: moved by stack_alloc, given back by mov rsp, rbp (_with_frame_pointer)
        fn.aligned = alignment.facts(f)
        fn.addresses = constant_addresses(f)
        hidden = local_names(f)
        _declare_globals(fn, [g for g in module.globals if g.name not in hidden])
        for p in f.params:
            fn.declare(p.name, p.kind, p.pin, p.line)
            if (reg := fn.names.get(p.name)) is not None and (info := reg_info(reg)) is not None:
                fn.defined.add(info.canonical)
        body = _lower_block(fn, f.body)
        if not _ends(f.body):
            if fn.ret is not None or fn.rets is not None:
                fn.error(f.line, f"{f.name} renvoie {f.ret}: elle doit se terminer par return")
            else:  # implicit ret at the end of a function without result
                end = max((st.line for st in f.body if hasattr(st, "line")), default=f.line)
                body.append(IrInstr("ret", (), end, "ret", origin="fin de la fonction: ret implicite"))
        for block in fn.cold_blocks:  # @cold: after the function's code, off the lines of the hot path
            body += block
        if fn.trap_used:  # one trap per function, after its code: the jumps to it are never taken
            body.append(IrLabel(fn.label("overflow")))
            body.append(IrInstr("ud2", (), f.line, "ud2", origin="débordement : arrêt du programme (SIGILL)"))
        body = _with_vzeroupper(fn, body)
        for label, line in fn.jumps:
            if label not in fn.labels:
                fn.error(line, f"label inconnu '{label}' dans {f.name}")
        params = {p.name: fn.names[p.name] for p in f.params if p.name in fn.names}
        params |= {p.name: str(fn.spills[p.name]) for p in f.params if p.name in fn.spills}  # stack arguments
        for name, value in f.data:
            if name == "page_kib" and value not in (4, 2048):
                fn.error(f.line, f"@data(page_kib = {value}) : 4 (pages normales) ou 2048 (pages de 2 Mio)")
            if name == "threads" and not 1 <= value <= 16:
                fn.error(f.line, f"@data(threads = {value}) : de 1 à 16 cœurs")
        if (smt := dict(f.data).get("smt", 1)) != 1 and (smt != 2 or dict(f.data).get("threads", 1) != 2):
            fn.error(f.line, f"@data(smt = {smt}) : smt = 2 avec threads = 2, les deux threads d'un même cœur "
                             "(plusieurs cœurs à deux threads : pas encore)")  # fmt: skip
        for name, _ in (*f.data, *f.contents):
            base = name.removesuffix(".offset").removesuffix(".stride").removesuffix(".compare")
            if name not in DATA_OPTIONS and base not in params:
                fn.error(f.line, f"@data: '{name}' n'est pas un paramètre de {f.name}")
        _check_alignment(fn, f)
        for line, msg in check_noalias(written_f):
            fn.error(line, msg)
        for line, msg in check_hot_count(f, HOT_LIMITS_X86) or check_in_register(f, fn.alloc):
            fn.error(line, msg)
        for line, msg in check_own_lines(written_f, frozenset(g.name for g in module.globals)):
            fn.error(line, msg)
        for line, msg in check_publishes(written_f, tso=True):
            fn.error(line, msg)
        for _name, dist in f.contents:
            if dist.kind not in DISTRIBUTIONS:
                fn.error(f.line, f"@data: contenu '{dist.kind}' inconnu ({', '.join(DISTRIBUTIONS)})")
            elif dist.kind == "global" and dist.symbol in params:
                pass  # @data(b = a): b points into a's buffer (check_noalias)
            elif dist.kind == "global" and not any(g.name == dist.symbol and g.symbol for g in module.globals):
                fn.error(f.line, f"@data({_name} = {dist.symbol}) : '{dist.symbol}' n'est pas un tableau global")
            elif len(dist.args) != DISTRIBUTIONS[dist.kind]:
                fn.error(f.line, f"@data: {dist.kind} attend {DISTRIBUTIONS[dist.kind]} argument(s)")
        allocated = {v: r for v, r in fn.alloc.registers.items() if fn.names.get(v) == r}
        allocated |= {v: f"{fn.spills[v]} (pile)".split(" ", 1)[1] for v in fn.alloc.spills if v in fn.spills}
        body = products.one_multiplication(body)
        body = folds.fold_copies(body)
        unmade = boolflags.reuse(f, body, signatures, fn.alloc.saved)
        if fn.alloc.dynamic:
            body = _with_frame_pointer(body, fn.alloc, f.line)
        if fn.alloc.frame:
            body = _with_frame(body, fn.alloc.frame, f.line)
        if fn.alloc.saved:
            body = _with_saved(body, fn.alloc.saved, fn.alloc.registers, f.line)
        body = _with_stack_args(body, fn.alloc, f.line)
        body = _with_entry_moves(body, fn.alloc, fn, f.line, f.params)
        if f.entry:
            body = _as_entry(body, len(f.params), f.line)
        ir = IrFunction(f.name, body, f.line, dict(fn.names), params, dict(f.data), dict(f.contents), allocated)
        ir.folded = folded
        ir.loop_align = f.align_loops or 16  # codegen.LOOP_ALIGN_LOG2
        ir.same_as = f.same_as
        ir.vs_c = tuple(e for e in f.expects if e.metric == "vs_c")
        ir.scaling, ir.scaled = _scaling(f, fn, ir)
        ir.scopes = _scope_contracts(f, fn)
        ir.memory = tuple(e for e in f.expects if e.metric in MEMORY_METRICS)
        ir.sites = f.sites
        ir.raw, ir.unsafe_blocks, ir.unsafe, ir.trusted = f.raw, f.unsafe_blocks, f.unsafe, f.trusted
        ir.cold = [
            (b[0].name, b[-1].name) for b in fn.cold_blocks if isinstance(b[0], IrLabel) and isinstance(b[-1], IrLabel)
        ]
        ir.elems = {
            p.name: exprs.ELEM_SIZE.get(t.pointee, 8)
            for p in f.params
            if (t := exprs.type_of(p.kind)) is not None and t.pointee is not None
        }
        ir.pointees = {
            p.name: t.pointee for p in f.params if (t := exprs.type_of(p.kind)) is not None and t.pointee is not None
        }
        ir.module = f.module
        ir.instance = f.instance
        ir.borrows = tuple(p.name for p in f.params if p.mut)
        ir.fused = f.fused
        places = exprs.arg_locations(f.params)
        for p in f.params:
            where = p.pin or places.get(p.name)
            if p.align is not None and p.align > 1 and where is not None:
                entry = f"qword ptr [rsp + {where}]" if isinstance(where, int) else str(where)
                ir.aligns[p.name] = (entry, p.align, p.line)
        ir.stack_args = dict(fn.alloc.stack_args)
        ir.entry_regs = dict(fn.alloc.entry_moves)
        ir.source = f.source
        ir.ret = f.ret if f.ret is not None and not f.ret.startswith("(") else None
        ir.variables = [(p.name, p.kind, p.line, True) for p in f.params]
        declared = [d for d in exprs.walk(written_f.body) if isinstance(d, s.VarDecl)]
        ir.variables += [(d.name, d.kind, d.line, False) for d in declared]
        if fn.alloc.positions:  # else None: not known (goto)
            # the debugger's variables only, in their order (version 8 of the IR: what DWARF reads)
            spans = {v: fn.alloc.spans[v] for v, *_ in ir.variables if v in fn.alloc.spans}
            for i in unmade:  # a bool left in the flags is in no register: the debugger says so
                reg = _canon(i.operands[0])
                for v in [v for v, (lo, _) in spans.items() if lo == i.pos and _where(allocated, v) == reg]:
                    del spans[v]
            ir.spans = spans
            ir.segments = {v: fn.alloc.segments[v] for v in spans if v in fn.alloc.segments}
        ir.stack = _frame(f, fn)
        ir.stack_arrays = fn.alloc.dynamic
        ir.tables = list(fn.tables)
        return ir

    for f in order:
        first_diag = len(diags)
        ir = lower_function(f, 1)
        held = min(max(2, exprs.temp_need(f)), exprs.FIRST_HELD)  # the estimate can exceed the cap
        hungry: dict[int, int] = {}  # line -> registers its statement ran short of
        regional = True
        while any(SHORTAGE in d.message for d in diags[first_diag:]) and held <= exprs.MAX_HELD:
            # computations ran out of temporaries: again, with as many registers kept free
            # as the expressions need (more spills, but it compiles; rare, by design). The
            # estimate goes by the shape of the expressions; a spilled variable can need one
            # more (a shift count, the target of *=): then one more register, up to MAX_HELD.
            # Kept free only around the statements that need them (regional); if that still
            # falls short at the last count, once more kept free everywhere
            if held > min(max(2, exprs.temp_need(f)), exprs.FIRST_HELD) and regional:
                # the lines short of temporaries with registers kept regionally (not those of the
                # first attempt: its spills alone make every line short)
                for d in diags[first_diag:]:
                    if SHORTAGE in d.message:
                        hungry[d.line] = max(hungry.get(d.line, 0), held)
            del diags[first_diag:]
            ir = lower_function(f, held, hungry if regional else None)
            held += 1
            if held > exprs.MAX_HELD and regional and any(SHORTAGE in d.message for d in diags[first_diag:]):
                regional, held = False, min(max(2, exprs.temp_need(f)), exprs.FIRST_HELD)
        writes[f.name] = calls.written_by(ir, written)
        lowered[f.name] = ir
        if f.source is not None:  # imported: its lines are those of its own file
            diags[first_diag:] = [dataclasses.replace(d, file=f.source) for d in diags[first_diag:]]
    # recursion: what a function writes includes what its recursive calls write (fixed point)
    for name in lowered:
        writes[name] = set()
    changed = True
    while changed:
        changed = False
        for name, ir in lowered.items():
            new = calls.written_by(ir, lambda n: writes[n] if n in lowered else written(n))  # extern, indirect: all
            if new != writes[name]:
                writes[name], changed = new, True
    for ir in lowered.values():
        diags.extend(calls.check_calls(ir, written))
    diags.sort(key=lambda d: d.line)
    externs = [f.name for f in module.externs if not exprs.is_builtin(f)]  # syscall, cl_clone3: ours
    functions = [lowered[f.name] for f in module.functions]
    structs = exprs.layouts()  # the structs laid out, in the IR (#922)
    # the tls var: at the bottom of each thread's stack
    block = codegen.tls_block(module.globals, "x86_64", sizes.table(structs))
    diags += stacks.check(functions, module.spawns, comptime.constants(module), block.room if block else 0)
    globals_ = placement.decide(functions, module.spawns, [*module.globals, *pool.values()], X86_64.name)
    layouts = sizes.table(structs)
    for ir in functions:  # like aarch64: the program's globals in memory, the float literals included (#260)
        ir.globals = {g.name: g for g in globals_ if g.symbol}
        ir.layouts = layouts
    return Program(functions, globals_, externs, X86_64.name, module.applied, structs), diags
