"""aarch64 (AAPCS64, Linux): instruction selection and assembly, for the portable core of the
language: 64-bit integers, functions and calls, if / while / do / for, && and ||.

A separate selection, not a translation of the x86 one: what the machine does differently is
what the language is there to show. Three-operand instructions (`add x9, x19, x20`), no flags
written by arithmetic (`cmp` + `b.lo`), `xzr` for a zero, a 64-bit constant built 16 bits at a
time (movz, movk), the remainder computed with `msub`, arguments in x0-x7, the return address in
x30 (saved by the callee that calls, `stp x29, x30`).

Variables live in callee-saved registers (x19-x28), then in the frame ([x29, #k]): they survive
calls without anything to do. Intermediate results go to x9-x15 (caller-saved), the most
demanding side of an expression first. Correct first (step 2 of the plan); the live ranges and
the reuse of registers come with the simulation.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from cpu_lang import syntax as s
from cpu_lang.ir import Diagnostic, ImmOp, IrFunction, IrInstr, IrLabel, IrNode, LabelOp, Level, MemOp, Program, RegOp
from cpu_lang.target import AARCH64

SCRATCH = "x16"  # the quotient of a remainder (udiv then msub): never live across a statement
TYPES = {"u64": False, "i64": True}  # type -> signed
_OPS = {"+": "add", "-": "sub", "*": "mul", "&": "and", "|": "orr", "^": "eor", "<<": "lsl"}
_CC = {"==": "eq", "!=": "ne", "<": "lo", "<=": "ls", ">": "hi", ">=": "hs"}
_CC_SIGNED = {"==": "eq", "!=": "ne", "<": "lt", "<=": "le", ">": "gt", ">=": "ge"}
_INVERSE = {"eq": "ne", "ne": "eq", "lo": "hs", "hs": "lo", "ls": "hi", "hi": "ls", "lt": "ge", "ge": "lt",
            "le": "gt", "gt": "le"}  # fmt: skip
MASK = (1 << 64) - 1


class UnsupportedError(Exception):
    def __init__(self, line: int, msg: str) -> None:
        super().__init__(msg)
        self.line = line


def _not_yet(line: int, what: str) -> UnsupportedError:
    return UnsupportedError(line, f"aarch64 : {what} pas encore pris en charge (entiers 64 bits, fonctions, boucles)")


@dataclass
class _Val:
    reg: str
    temp: bool  # a temporary to give back once used


@dataclass
class _Fn:
    f: s.Function
    signatures: dict[str, s.Function]
    homes: dict[str, str | int] = field(default_factory=dict)  # variable -> register, or [x29, #k]
    signed: dict[str, bool] = field(default_factory=dict)
    out: list[IrNode] = field(default_factory=list)
    free: list[str] = field(default_factory=lambda: list(AARCH64.pool_gpr))
    loops: list[tuple[str, str]] = field(default_factory=list)  # (break, continue) labels
    count: int = 0
    line: int = 0
    origin: str = ""
    frame: int = 16  # x29, x30 at [sp], then the saved registers, then the variables in memory
    saved: list[str] = field(default_factory=list)

    # --- output ---------------------------------------------------------------------------
    def emit(self, mnemonic: str, *ops: RegOp | ImmOp | MemOp | LabelOp) -> None:
        parts = [_operand(o) for o in ops]
        if mnemonic in {"movz", "movk"} and len(parts) == 3:  # movk x9, #43992, lsl #16
            parts[2] = f"lsl {parts[2]}"
        text = f"{mnemonic} {', '.join(parts)}".rstrip()
        self.out.append(IrInstr(mnemonic, ops, self.line, text, origin=self.origin))

    def label(self, what: str) -> str:
        self.count += 1
        return f".L{self.f.name}_{what}{self.count}"

    def place(self, name: str) -> None:
        self.out.append(IrLabel(name))

    # --- registers ------------------------------------------------------------------------
    def temp(self) -> str:
        if not self.free:
            msg = f"'{self.origin}' : plus de registre libre pour un résultat intermédiaire"
            raise UnsupportedError(self.line, msg)
        return self.free.pop(0)

    def release(self, v: _Val) -> None:
        if v.temp:
            self.free.insert(0, v.reg)

    def declare(self, name: str, kind: str, line: int) -> None:
        if name in self.homes:
            return
        if kind not in TYPES:
            raise _not_yet(line, f"le type {kind}")
        self.signed[name] = TYPES[kind]
        used = {h for h in self.homes.values() if isinstance(h, str)}
        reg = next((r for r in AARCH64.saved_gpr if r not in used), None)
        if reg is not None:
            self.homes[name] = reg
            self.saved.append(reg)
        else:
            self.homes[name] = len([h for h in self.homes.values() if isinstance(h, int)])  # a slot, placed later

    # --- expressions ----------------------------------------------------------------------
    def constant(self, value: int, dest: str) -> None:
        """movz, then a movk per other non-zero 16-bit chunk: up to 4 instructions."""
        value &= MASK
        chunks = [(value >> (16 * k)) & 0xFFFF for k in range(4)]
        first = next((k for k in range(4) if chunks[k]), 0)
        self.emit("movz", RegOp(dest), ImmOp(chunks[first]), *_lsl(16 * first))
        for k in range(first + 1, 4):
            if chunks[k]:
                self.emit("movk", RegOp(dest), ImmOp(chunks[k]), *_lsl(16 * k))

    def need(self, e: s.Expr) -> int:
        """Temporaries needed to compute e (Sethi-Ullman): the most demanding side goes first."""
        match e:
            case s.Name(n):
                return 0 if isinstance(self.homes.get(n), str) else 1
            case s.Imm(v):
                return 0 if v & MASK == 0 else 1
            case s.BinOp(op, lhs, rhs):
                left, right = self.need(lhs), 0 if _small(op, rhs) else self.need(rhs)
                return max(left, right, 1) if left != right else left + 1
        return 1

    def value(self, e: s.Expr, dest: str | None = None) -> _Val:
        """The register holding e; `dest`: computed there (a variable's own register)."""
        match e:
            case s.Name(n):
                home = self.home(n)
                if isinstance(home, str):
                    if dest is not None and dest != home:
                        self.emit("mov", RegOp(dest), RegOp(home))
                        return _Val(dest, False)
                    return _Val(home, False)
                reg = dest or self.temp()
                self.emit("ldr", RegOp(reg), _slot(self.slot(home)))
                return _Val(reg, dest is None)
            case s.Imm(v):
                if v & MASK == 0 and dest is None:
                    return _Val("xzr", False)
                reg = dest or self.temp()
                if v & MASK == 0:
                    self.emit("mov", RegOp(reg), RegOp("xzr"))
                else:
                    self.constant(v, reg)
                return _Val(reg, dest is None)
            case s.BinOp(op, lhs, rhs) if op in {*_OPS, ">>", "/", "%"}:
                return self.binop(op, lhs, rhs, dest)
            case s.FnCall():
                self.call(e)
                if dest is not None:
                    self.emit("mov", RegOp(dest), RegOp("x0"))
                    return _Val(dest, False)
                reg = self.temp()
                self.emit("mov", RegOp(reg), RegOp("x0"))
                return _Val(reg, True)
        raise _not_yet(self.line, f"l'expression '{e}'")

    def binop(self, op: str, lhs: s.Expr, rhs: s.Expr, dest: str | None) -> _Val:
        if isinstance(rhs, s.FnCall) or (isinstance(lhs, s.FnCall) and not _plain(rhs)):
            raise _not_yet(self.line, "un appel dans une expression")
        signed = self.is_signed(lhs) or self.is_signed(rhs)
        if _small(op, rhs):  # add x9, x19, #1 / lsl x9, x19, #3: the constant in the instruction
            assert isinstance(rhs, s.Imm)
            a = self.value(lhs)
            self.release(a)
            out = dest or self.temp()
            mnemonic = {"<<": "lsl", ">>": "asr" if signed else "lsr"}.get(op, _OPS.get(op, ""))
            amount = rhs.value & 63 if op in {"<<", ">>"} else rhs.value
            self.emit(mnemonic, RegOp(out), RegOp(a.reg), ImmOp(amount))
            return _Val(out, dest is None)
        if self.need(rhs) > self.need(lhs):
            b = self.value(rhs)
            a = self.value(lhs)
        else:
            a = self.value(lhs)
            b = self.value(rhs)
        self.release(a)
        self.release(b)
        out = dest or self.temp()  # may be a's or b's: the instruction reads them before writing
        match op:
            case ">>":
                self.emit("asr" if signed else "lsr", RegOp(out), RegOp(a.reg), RegOp(b.reg))
            case "/":
                self.emit("sdiv" if signed else "udiv", RegOp(out), RegOp(a.reg), RegOp(b.reg))
            case "%":  # a - (a / b) * b
                self.emit("sdiv" if signed else "udiv", RegOp(SCRATCH), RegOp(a.reg), RegOp(b.reg))
                self.emit("msub", RegOp(out), RegOp(SCRATCH), RegOp(b.reg), RegOp(a.reg))
            case _:
                self.emit(_OPS[op], RegOp(out), RegOp(a.reg), RegOp(b.reg))
        return _Val(out, dest is None)

    def is_signed(self, e: s.Expr) -> bool:
        match e:
            case s.Name(n):
                return self.signed.get(n, False)
            case s.BinOp(_, lhs, rhs):
                return self.is_signed(lhs) or self.is_signed(rhs)
        return False

    def home(self, name: str) -> str | int:
        if name not in self.homes:
            raise UnsupportedError(self.line, f"'{name}' inconnu (aarch64 : les registres x86 ne sont pas des noms)")
        return self.homes[name]

    def slot(self, k: int) -> int:
        return 16 + 8 * len(self.saved) + 8 * k

    def store(self, name: str, e: s.Expr) -> None:
        home = self.home(name)
        if isinstance(home, str):
            v = self.value(e, dest=home)
            if v.reg != home:  # xzr, or a variable's register
                self.emit("mov", RegOp(home), RegOp(v.reg))
            return
        v = self.value(e)
        self.emit("str", RegOp(v.reg), _slot(self.slot(home)))
        self.release(v)

    # --- calls ----------------------------------------------------------------------------
    def call(self, c: s.FnCall) -> None:
        """Arguments in x0-x7 (AAPCS64), each computed straight into its register: nothing else
        lives there meanwhile (variables in x19-x28, intermediate results in x9-x15)."""
        if c.via is not None:
            raise _not_yet(self.line, "un appel indirect")
        if len(c.args) > len(AARCH64.arg_gpr):
            raise _not_yet(self.line, "plus de 8 arguments (la pile)")
        for k, a in enumerate(c.args):
            if isinstance(a, s.FnCall):
                raise _not_yet(self.line, "un appel en argument")
            v = self.value(a, dest=AARCH64.arg_gpr[k])
            if v.reg != AARCH64.arg_gpr[k]:  # xzr
                self.emit("mov", RegOp(AARCH64.arg_gpr[k]), RegOp(v.reg))
        self.emit("bl", LabelOp(c.fn, extern=c.fn not in self.signatures or self.signatures[c.fn].extern))

    # --- conditions -----------------------------------------------------------------------
    def jump(self, c: s.CondExpr, target: str, when: bool) -> None:
        """Jumps to `target` when c is `when`; && and || stop as soon as the result is known."""
        match c:
            case s.Not(inner):
                self.jump(inner, target, not when)
            case s.BoolOp(op, lhs, rhs):
                if (op == "&&") == when:  # both must hold (&& true, || false)
                    skip = self.label("skip")
                    self.jump(lhs, skip, not when)
                    self.jump(rhs, target, when)
                    self.place(skip)
                else:
                    self.jump(lhs, target, when)
                    self.jump(rhs, target, when)
            case s.Cond(lhs, op, rhs, line, signed):
                self.line, self.origin = line, str(c)
                signed = signed or self.is_signed(lhs) or self.is_signed(rhs)
                a = self.value(lhs)
                if isinstance(rhs, s.Imm) and 0 <= rhs.value < 4096:
                    if a.reg == "xzr":  # register 31 is sp in `cmp #imm`: 0 needs a real register
                        a = _Val(self.temp(), True)
                        self.emit("mov", RegOp(a.reg), RegOp("xzr"))
                    self.emit("cmp", RegOp(a.reg), ImmOp(rhs.value))
                    self.release(a)
                else:
                    b = self.value(rhs)
                    self.emit("cmp", RegOp(a.reg), RegOp(b.reg))
                    self.release(a)
                    self.release(b)
                cc = (_CC_SIGNED if signed else _CC)[op]
                self.emit(f"b.{cc if when else _INVERSE[cc]}", LabelOp(target))

    # --- statements -----------------------------------------------------------------------
    def block(self, stmts: tuple[s.Stmt, ...]) -> None:
        for st in stmts:
            self.statement(st)

    def statement(self, st: s.Stmt) -> None:
        self.line = getattr(st, "line", self.line)
        self.origin = str(st) if not isinstance(st, (s.If, s.While, s.Loop, s.For)) else ""
        match st:
            case s.VarDecl(name, kind, line, pin, init):
                if pin is not None:
                    raise _not_yet(line, f"`in {pin}` (un registre x86)")
                self.declare(name, kind, line)
                if init is not None:
                    self.store(name, init)
            case s.Assign(s.Name(n), op, value) if op == "":
                self.store(n, value)
            case s.Assign(s.Name(n), op, value) if op in {*_OPS, ">>", "/", "%"}:
                self.store(n, s.BinOp(op, s.Name(n), value))
            case s.CallStmt(call):
                self.call(call)
            case s.Return(value):
                if value is not None:
                    self.value(value, dest="x0")
                self.emit("b", LabelOp(f".L{self.f.name}_ret"))
            case s.If(cond, then, orelse):
                other, end = self.label("else"), self.label("end")
                self.jump(cond, other if orelse else end, when=False)
                self.block(then)
                if orelse:
                    self.emit("b", LabelOp(end))
                    self.place(other)
                    self.block(orelse)
                self.place(end)
            case s.While(cond, body):  # if (c) do { ... } while (c): one branch per iteration
                self.loop(body, cond, (), first=cond)
            case s.Loop(body, cond, _, _, _, _, latch):
                self.loop(body, cond, latch)
            case s.For(init, cond, step, body):
                self.statement(init)
                self.loop(body, cond, (step,), first=cond)
            case s.Break():
                self.emit("b", LabelOp(self.loops[-1][0]))
            case s.Continue():
                self.emit("b", LabelOp(self.loops[-1][1]))
            case _:
                raise _not_yet(self.line, f"'{type(st).__name__.lower()}'")

    def loop(self, body: tuple[s.Stmt, ...], cond: s.CondExpr, latch: tuple[s.Stmt, ...],
             first: s.CondExpr | None = None) -> None:  # fmt: skip
        top, step, end = self.label("loop"), self.label("next"), self.label("done")
        if first is not None:
            self.jump(first, end, when=False)
        self.place(top)
        self.loops.append((end, step))
        self.block(body)
        self.loops.pop()
        self.place(step)
        self.block(latch)
        self.jump(cond, top, when=True)
        self.place(end)


def _operand(op: RegOp | ImmOp | MemOp | LabelOp) -> str:
    match op:
        case RegOp(name):
            return name
        case ImmOp(v):
            return f"#{v}"
        case MemOp(base, None, _, disp, size):
            inner = f"[{base}, #{disp}]" if disp else f"[{base}]"
            return inner + ("!" if size == "!" else "")
        case LabelOp(label):
            return label
    raise AssertionError(op)


def _lsl(shift: int) -> tuple[ImmOp, ...]:
    return (ImmOp(shift),) if shift else ()


def _slot(offset: int) -> MemOp:
    return MemOp("x29", None, disp=offset)


def _plain(e: s.Expr) -> bool:
    return isinstance(e, (s.Name, s.Imm))


def _small(op: str, rhs: s.Expr) -> bool:
    """An immediate the instruction can hold: add/sub #0-4095, a shift amount."""
    if not isinstance(rhs, s.Imm):
        return False
    return (op in {"+", "-"} and 0 <= rhs.value < 4096) or op in {"<<", ">>"}


def _walk(stmts: tuple[s.Stmt, ...]) -> list[s.VarDecl]:
    found: list[s.VarDecl] = []
    for st in stmts:
        if isinstance(st, s.VarDecl):
            found.append(st)
        for name in ("then", "orelse", "body", "latch"):
            found += _walk(getattr(st, name, ()))
        if isinstance(st, s.For):
            found += _walk((st.init, st.step))
    return found


def lower(f: s.Function, signatures: dict[str, s.Function]) -> IrFunction:
    fn = _Fn(f, signatures)
    if len(f.params) > len(AARCH64.arg_gpr):
        raise _not_yet(f.line, "plus de 8 paramètres (la pile)")
    for p in f.params:
        if p.pin is not None or p.kind not in TYPES:
            raise _not_yet(p.line, f"le paramètre '{p.name}: {p.kind}'")
        fn.declare(p.name, p.kind, p.line)
    for d in _walk(f.body):
        fn.declare(d.name, d.kind, d.line)
    if f.ret is not None and f.ret not in TYPES and f.ret not in {"i32", "u32"}:
        raise _not_yet(f.line, f"le résultat {f.ret}")
    slots = sum(isinstance(h, int) for h in fn.homes.values())
    fn.frame = (16 + 8 * len(fn.saved) + 8 * slots + 15) // 16 * 16
    body = fn.out
    # the prologue: the frame record (x29, x30), then the callee-saved registers it uses
    fn.line, fn.origin = f.line, ""
    fn.emit("stp", RegOp("x29"), RegOp("x30"), MemOp("sp", None, disp=-fn.frame, size="!"))
    fn.emit("mov", RegOp("x29"), RegOp("sp"))
    pairs = [fn.saved[k : k + 2] for k in range(0, len(fn.saved), 2)]
    for k, pair in enumerate(pairs):
        at = MemOp("sp", None, disp=16 + 16 * k)
        fn.emit("stp" if len(pair) == 2 else "str", *(RegOp(r) for r in pair), at)
    for k, p in enumerate(f.params):  # each parameter to its home
        home = fn.homes[p.name]
        if isinstance(home, str):
            fn.emit("mov", RegOp(home), RegOp(AARCH64.arg_gpr[k]))
        else:
            fn.emit("str", RegOp(AARCH64.arg_gpr[k]), _slot(fn.slot(home)))
    fn.block(f.body)
    fn.place(f".L{f.name}_ret")
    fn.line, fn.origin = f.line, ""
    for k, pair in enumerate(pairs):
        at = MemOp("sp", None, disp=16 + 16 * k)
        fn.emit("ldp" if len(pair) == 2 else "ldr", *(RegOp(r) for r in pair), at)
    fn.emit("ldp", RegOp("x29"), RegOp("x30"), MemOp("sp", None), ImmOp(fn.frame))
    fn.emit("ret")
    ir = IrFunction(f.name, body, f.line, source=f.source, module=f.module, ret=f.ret)
    ir.allocated = {v: (h if isinstance(h, str) else f"[x29, #{fn.slot(h)}]") for v, h in fn.homes.items()}
    ir.params = {p.name: AARCH64.arg_gpr[k] for k, p in enumerate(f.params)}
    return ir


def analyze(module: s.Module) -> tuple[Program, list[Diagnostic]]:
    from cpu_lang import sema  # noqa: PLC0415 - sema dispatches here

    module, diags = sema.front(module)
    if module.globals:
        msg = "aarch64 : les globales pas encore prises en charge"
        diags.append(Diagnostic(Level.ERROR, module.globals[0].line, msg))
    signatures = {f.name: f for f in [*module.externs, *module.functions]}
    functions: list[IrFunction] = []
    for f in module.functions:
        try:
            functions.append(lower(f, signatures))
        except UnsupportedError as e:
            diags.append(Diagnostic(Level.ERROR, e.line, str(e), file=f.source))
    externs = [f.name for f in module.externs]
    return Program(functions, [], externs, AARCH64.name), diags


def generate(program: Program, source_name: str = "<input>", *, debug: str | None = None) -> str:
    """GNU as (aarch64). `debug`: the source's path, for `.loc` (gdb-multiarch, perf)."""
    out = [f"// generated by cpu-lang from {source_name}", "    .text"]
    files: dict[str, int] = {}
    if debug is not None:
        for path in [debug, *(os.path.realpath(f.source) for f in program.functions if f.source)]:
            if path not in files:
                files[path] = len(files) + 1
                out.append(f'    .file {files[path]} "{path}"')
    for f in program.functions:
        out += ["", f"    .globl {f.name}", f"    .type {f.name}, %function", "    .p2align 6", f"{f.name}:"]
        number = files.get(os.path.realpath(f.source) if f.source else debug or "")
        last = None
        for n in f.body:
            if isinstance(n, IrLabel):
                out.append(f"{n.name}:")
                continue
            assert isinstance(n, IrInstr)
            if number is not None and n.line != last:
                out.append(f"    .loc {number} {n.line}")
                last = n.line
            comment = f"  // {n.line}: {n.origin}" if n.origin else ""
            out.append(f"    {n.source:<44}{comment}".rstrip())
        out.append(f"    .size {f.name}, .-{f.name}")
    out += ["", '    .section .note.GNU-stack,"",%progbits', ""]
    return "\n".join(out)
