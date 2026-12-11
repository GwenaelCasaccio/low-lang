"""A Lua subset, compiled to the bytecode of examples/luavm.cl.

    python examples/lua/luac.py fib.lua -o fib.lbc       # the bytecode, for luavm
    python examples/lua/luac.py fib.lua --cl FIB         # the same, as cpu-lang constants

The subset: numbers (doubles), nil, true, false, tables used as arrays (t[1..n], #t), local
variables, functions declared at the top (`local function f(a, b)`, called by name, recursion
included), if / elseif / else, while, numeric for, break, return, print(x). Operators: + - * /,
unary -, #, < <= > >= == ~=, `not`. No strings, globals, closures, varargs, `and` / `or`, `%`
or method calls: the compiler refuses them with the line.

The bytecode follows LuaJIT's (lj_bc.h): 32-bit words, `op | A << 8 | C << 16 | B << 24`, or
`op | A << 8 | D << 16`; the operands are slots of the frame (`base[A]`) or constants (`K[D]`).
A comparison (ISLT...) jumps when it holds; its target is the next word (LuaJIT: the JMP that
follows it, read by the same handler). A frame starts with its link: slot 0 holds the return
pc and, from bit 32, 8 × A; the parameters are slots 1..n (`CALL A D`: the callee's base is the
caller's base + A, so its slot 0 is the caller's slot A, where RET writes the result, as
LuaJIT's frame link; D is the callee's entry pc, the calls being static).

The file: 4 u32 (constants, functions, code words, largest frame), the constants (u64: a double,
or a tagged value), the functions (u32 entry pc), the code (u32), the entry is function 0.
"""

from __future__ import annotations

import argparse
import itertools
import math
import re
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

OPS = [
    "RET0", "RET1", "MOV", "KSET", "ADDVV", "SUBVV", "MULVV", "DIVVV", "ADDVN", "SUBVN", "MULVN", "DIVVN",
    "SUBNV", "DIVNV", "UNM", "ISLT", "ISGE", "ISLE", "ISGT", "ISEQ", "ISNE", "IST", "ISF", "JMP", "FORI",
    "FORL", "TNEW", "TGETV", "TSETV", "LEN", "CALL", "PRINT", "NOT",
    "ISLTN", "ISGEN", "ISLEN", "ISGTN", "ISEQN", "ISNEN",  # A op K[D]: a number, without KSET
]  # fmt: skip
OP = {name: k for k, name in enumerate(OPS)}

# NaN-boxing (as luavm.cl): a double is itself; above TAG_MIN, a tagged value
NIL = 0xFFFF_FFFF_FFFF_FFFF
FALSE = 0xFFFF_FFFF_FFFF_FFFE
TRUE = 0xFFFF_FFFF_FFFF_FFFD
MAX_SLOTS = 250  # A, B, C: 8 bits


def is_number(bits: int) -> bool:
    """A constant's bits: a double, not a tagged value (nil, false, true, a table)."""
    return bits < 0xFFF9_0000_0000_0000


class LuaError(Exception):
    def __init__(self, line: int, msg: str) -> None:
        super().__init__(f"ligne {line}: {msg}")


# --- lexer ---------------------------------------------------------------------------------

TOKEN = re.compile(
    r"(?P<ws>[ \t\r]+)|(?P<nl>\n)|(?P<comment>--[^\n]*)"
    r"|(?P<num>0[xX][0-9a-fA-F]+|(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?)"
    r"|(?P<name>[A-Za-z_]\w*)|(?P<op>==|~=|<=|>=|\.\.|[-+*/%#<>=(){}\[\],;.])"
)
KEYWORDS = {
    "and", "break", "do", "else", "elseif", "end", "false", "for", "function", "if", "in", "local", "nil",
    "not", "or", "repeat", "return", "then", "true", "until", "while",
}  # fmt: skip


@dataclass(frozen=True)
class Tok:
    kind: str  # num, name, kw, op, eof
    text: str
    line: int


def lex(src: str) -> list[Tok]:
    out: list[Tok] = []
    line, k = 1, 0
    while k < len(src):
        m = TOKEN.match(src, k)
        if m is None:
            raise LuaError(line, f"caractère inattendu {src[k]!r} (pas de chaînes dans ce sous-ensemble)")
        kind = m.lastgroup
        text = m.group()
        if kind == "nl":
            line += 1
        elif kind == "num":
            out.append(Tok("num", text, line))
        elif kind == "name":
            out.append(Tok("kw" if text in KEYWORDS else "name", text, line))
        elif kind == "op":
            out.append(Tok("op", text, line))
        k = m.end()
    out.append(Tok("eof", "", line))
    return out


# --- code generation, while parsing (one pass, as Lua's own compiler) -------------------------


@dataclass
class Func:
    name: str
    params: list[str]
    line: int
    code: list[int] = field(default_factory=list)
    scopes: list[dict[str, int]] = field(default_factory=list)
    free: int = 1  # the next free slot (0: the frame link)
    top: int = 1  # the largest frame
    breaks: list[list[int]] = field(default_factory=list)
    words: set[int] = field(default_factory=set)  # the target words of comparisons (not instructions)


class Compiler:
    def __init__(self, src: str) -> None:
        self.toks = lex(src)
        self.k = 0
        self.consts: list[int] = []
        self.const_at: dict[int, int] = {}
        self.funcs: list[Func] = []
        self.index: dict[str, int] = {}  # function name -> number
        self.arity: dict[str, int] = {}
        self.f = Func("main", [], 1)

    # tokens
    @property
    def tok(self) -> Tok:
        return self.toks[self.k]

    def next(self) -> Tok:
        t = self.toks[self.k]
        self.k += 1
        return t

    def check(self, text: str) -> bool:
        return self.tok.text == text and self.tok.kind in ("op", "kw")

    def accept(self, text: str) -> bool:
        if self.check(text):
            self.k += 1
            return True
        return False

    def expect(self, text: str) -> None:
        if not self.accept(text):
            raise LuaError(self.tok.line, f"attendu '{text}', trouvé '{self.tok.text or 'fin'}'")

    def at_function(self) -> bool:
        return self.check("function") or (self.check("local") and self.toks[self.k + 1].text == "function")

    def name(self) -> str:
        t = self.next()
        if t.kind != "name":
            raise LuaError(t.line, f"attendu un nom, trouvé '{t.text or 'fin'}'")
        return t.text

    # emission
    def emit_ad(self, op: str, a: int, d: int) -> int:
        assert 0 <= a < 256 and 0 <= d < 65536, (op, a, d)
        self.f.code.append(OP[op] | a << 8 | d << 16)
        return len(self.f.code) - 1

    def emit_abc(self, op: str, a: int, b: int, c: int) -> int:
        assert 0 <= a < 256 and 0 <= b < 256 and 0 <= c < 256, (op, a, b, c)
        self.f.code.append(OP[op] | a << 8 | c << 16 | b << 24)
        return len(self.f.code) - 1

    def emit_word(self, w: int) -> int:
        self.f.code.append(w)
        self.f.words.add(len(self.f.code) - 1)
        return len(self.f.code) - 1

    def const(self, bits: int) -> int:
        if bits not in self.const_at:
            self.const_at[bits] = len(self.consts)
            self.consts.append(bits)
        return self.const_at[bits]

    def slot(self, line: int) -> int:
        s = self.f.free
        self.f.free += 1
        if self.f.free > MAX_SLOTS:
            raise LuaError(line, f"{self.f.name} : plus de {MAX_SLOTS} emplacements")
        self.f.top = max(self.f.top, self.f.free)
        return s

    def lookup(self, name: str) -> int | None:
        for scope in reversed(self.f.scopes):
            if name in scope:
                return scope[name]
        return None

    # program
    def program(self) -> None:
        self.f.scopes.append({})
        while self.tok.kind != "eof":
            if self.at_function():
                self.function()
            else:
                self.statement()
        self.emit_ad("RET0", 0, 0)
        self.funcs.insert(0, self.f)

    def function(self) -> None:
        line = self.tok.line
        if self.f.name != "main" or len(self.f.scopes) != 1:
            raise LuaError(line, "une fonction se déclare au premier niveau (pas de fermetures)")
        self.accept("local")
        self.expect("function")
        name = self.name()
        if name in self.index:
            raise LuaError(line, f"fonction '{name}' déjà définie")
        self.expect("(")
        params: list[str] = []
        if not self.check(")"):
            params.append(self.name())
            while self.accept(","):
                params.append(self.name())
        self.expect(")")
        self.index[name] = len(self.funcs) + 1  # main is function 0
        self.arity[name] = len(params)
        outer, self.f = self.f, Func(name, params, line)
        self.f.scopes.append({p: self.slot(line) for p in params})
        self.block(("end",))
        self.expect("end")
        self.emit_ad("RET0", 0, 0)
        self.funcs.append(self.f)
        self.f = outer

    def block(self, ends: tuple[str, ...]) -> None:
        self.f.scopes.append({})
        free = self.f.free
        while not any(self.check(e) for e in ends):
            if self.tok.kind == "eof":
                raise LuaError(self.tok.line, f"attendu {' / '.join(ends)}")
            if self.at_function():
                raise LuaError(self.tok.line, "une fonction se déclare au premier niveau (pas de fermetures)")
            self.statement()
        self.f.scopes.pop()
        self.f.free = free

    def statement(self) -> None:
        t = self.tok
        line = t.line
        if self.accept(";"):
            return
        if self.accept("local"):
            name = self.name()
            if self.check(","):
                raise LuaError(line, "local a, b : une seule variable par déclaration")
            s = self.slot(line)
            if self.accept("="):
                self.exp_to(s)
            else:
                self.emit_ad("KSET", s, self.const(NIL))
            self.f.scopes[-1][name] = s  # visible after its initializer, as in Lua
        elif self.accept("if"):
            self.if_rest(line)
        elif self.accept("while"):
            top = len(self.f.code)
            exit_ = self.cond_false()
            self.expect("do")
            self.f.breaks.append([])
            self.block(("end",))
            self.expect("end")
            self.emit_ad("JMP", 0, top)
            self.patch([*exit_, *self.f.breaks.pop()], len(self.f.code))
        elif self.accept("for"):
            self.numeric_for(line)
        elif self.accept("break"):
            if not self.f.breaks:
                raise LuaError(line, "break hors d'une boucle")
            self.f.breaks[-1].append(self.emit_ad("JMP", 0, 0))
        elif self.accept("return"):
            if self.check("end") or self.check("else") or self.check("elseif") or self.tok.kind == "eof":
                self.emit_ad("RET0", 0, 0)
            else:
                free = self.f.free
                s = self.exp_any()
                self.emit_ad("RET1", s, 0)
                self.f.free = free
        elif self.accept("do"):
            self.block(("end",))
            self.expect("end")
        elif t.kind == "name" and t.text == "print" and self.lookup("print") is None:
            self.next()
            self.expect("(")
            free = self.f.free
            s = self.exp_any()
            self.expect(")")
            self.emit_ad("PRINT", s, 0)
            self.f.free = free
        elif t.kind == "name":
            self.assignment_or_call()
        else:
            raise LuaError(line, f"instruction inattendue '{t.text}'")

    def assignment_or_call(self) -> None:
        line = self.tok.line
        name = self.name()
        if self.check("("):
            free = self.f.free
            self.call(name, line)
            self.f.free = free
            return
        free = self.f.free
        if self.accept("["):
            t = self.var(name, line)
            key = self.exp_any()
            self.expect("]")
            self.expect("=")
            v = self.exp_any()
            self.emit_abc("TSETV", v, t, key)
        else:
            self.expect("=")
            s = self.var(name, line)
            self.exp_to(s)
        self.f.free = free

    def var(self, name: str, line: int) -> int:
        s = self.lookup(name)
        if s is None:
            raise LuaError(line, f"'{name}' : variable inconnue (pas de globales dans ce sous-ensemble)")
        return s

    def if_rest(self, line: int) -> None:
        to_end: list[int] = []
        while True:
            skip = self.cond_false()
            self.expect("then")
            self.block(("elseif", "else", "end"))
            if self.check("end"):
                self.patch(skip, len(self.f.code))
                break
            to_end.append(self.emit_ad("JMP", 0, 0))
            self.patch(skip, len(self.f.code))
            if self.accept("elseif"):
                continue
            self.expect("else")
            self.block(("end",))
            break
        self.expect("end")
        self.patch(to_end, len(self.f.code))

    def numeric_for(self, line: int) -> None:
        var = self.name()
        self.expect("=")
        free = self.f.free
        base = self.slot(line)  # idx, stop, step, the visible variable: LuaJIT's FORI layout
        for _ in range(3):
            self.slot(line)
        self.exp_to(base)
        self.expect(",")
        self.exp_to(base + 1)
        if self.accept(","):
            self.exp_to(base + 2)
        else:
            self.emit_ad("KSET", base + 2, self.const(bits_of(1.0)))
        self.expect("do")
        fori = self.emit_ad("FORI", base, 0)
        body = len(self.f.code)
        self.f.breaks.append([])
        self.f.scopes.append({var: base + 3})
        self.block(("end",))
        self.f.scopes.pop()
        self.expect("end")
        self.emit_ad("FORL", base, body)
        end = len(self.f.code)
        self.patch_d(fori, end)
        self.patch(self.f.breaks.pop(), end)
        self.f.free = free

    def patch(self, at: list[int], target: int) -> None:
        for k in at:
            w = self.f.code[k]
            if w & 255 == OP["JMP"]:
                self.patch_d(k, target)
            else:  # the word after a comparison
                self.f.code[k] = target

    def patch_d(self, k: int, target: int) -> None:
        assert target < 65536
        self.f.code[k] = self.f.code[k] & 0xFFFF | target << 16

    # conditions: jump when false, to be patched
    def cond_false(self) -> list[int]:
        free = self.f.free
        line = self.tok.line
        lhs = self.binary(1)
        rel = self.tok.text if self.tok.kind == "op" and self.tok.text in ("<", "<=", ">", ">=", "==", "~=") else ""
        if not rel:  # a value: false when nil or false
            s = self.to_slot(lhs, line)
            self.emit_ad("ISF", s, 0)
            at = [self.emit_word(0)]
        else:
            self.next()
            rhs = self.binary(1)
            if lhs[0] == "k" and rhs[0] == "slot":  # 2 < n: n > 2
                lhs, rhs = rhs, lhs
                rel = {"<": ">", "<=": ">=", ">": "<", ">=": "<="}.get(rel, rel)
            if lhs[0] == "slot" and rhs[0] == "k" and is_number(rhs[1]):  # against a constant: no KSET
                op = {"<": "ISGEN", "<=": "ISGTN", ">": "ISLEN", ">=": "ISLTN", "==": "ISNEN", "~=": "ISEQN"}[rel]
                self.emit_ad(op, lhs[1], self.const(rhs[1]))
                self.f.free = free
                return [self.emit_word(0)]
            a = self.to_slot(lhs, line)
            b = self.to_slot(rhs, line)
            op, x, y = {
                "<": ("ISGE", a, b), "<=": ("ISGT", a, b), ">": ("ISGE", b, a), ">=": ("ISGT", b, a),
                "==": ("ISNE", a, b), "~=": ("ISEQ", a, b),
            }[rel]  # fmt: skip
            self.emit_ad(op, x, y)
            at = [self.emit_word(0)]
        self.f.free = free
        return at

    # expressions: a value is ("slot", s) (a variable, or a temporary) or ("k", bits); the
    # intermediate results go to temporaries, the last instruction is then retargeted (exp_to)
    WRITES_A = frozenset(OP[n] for n in (
        "MOV", "KSET", "ADDVV", "SUBVV", "MULVV", "DIVVV", "ADDVN", "SUBVN", "MULVN", "DIVVN", "SUBNV", "DIVNV",
        "UNM", "TNEW", "TGETV", "LEN", "NOT",
    ))  # fmt: skip

    def exp_any(self) -> int:
        line = self.tok.line
        return self.to_slot(self.expr(), line)

    def exp_to(self, dest: int) -> None:
        free = self.f.free
        kind, x = self.expr()
        code = self.f.code
        if kind == "k":
            self.emit_ad("KSET", dest, self.const(x))
        elif x != dest:
            last = code[-1] if code else 0
            fresh = x >= free and len(code) - 1 not in self.f.words and (last >> 8) & 255 == x
            if fresh and last & 255 in self.WRITES_A:  # computed into a temporary: straight into dest
                code[-1] = last & ~0xFF00 | dest << 8
            else:
                self.emit_ad("MOV", dest, x)
        self.f.free = free

    def to_slot(self, v: tuple[str, int], line: int) -> int:
        kind, x = v
        if kind == "slot":
            return x
        s = self.slot(line)
        self.emit_ad("KSET", s, self.const(x))
        return s

    def expr(self) -> tuple[str, int]:
        line = self.tok.line
        v = self.binary(1)
        if self.tok.kind == "op" and self.tok.text in ("<", "<=", ">", ">=", "==", "~="):
            raise LuaError(line, "une comparaison n'est permise que dans if / while (pas de booléen calculé)")
        if self.check("and") or self.check("or"):
            raise LuaError(line, "and / or : pas dans ce sous-ensemble")
        return v

    PREC: ClassVar[dict[str, int]] = {"+": 1, "-": 1, "*": 2, "/": 2}

    def binary(self, level: int) -> tuple[str, int]:
        lhs = self.unary()
        while self.tok.kind == "op" and self.tok.text in self.PREC and self.PREC[self.tok.text] >= level:
            t = self.next()
            rhs = self.binary(self.PREC[t.text] + 1)
            lhs = self.arith(t.text, lhs, rhs, t.line)
        if self.check("%"):
            raise LuaError(self.tok.line, "% : pas dans ce sous-ensemble")
        return lhs

    def arith(self, op: str, a: tuple[str, int], b: tuple[str, int], line: int) -> tuple[str, int]:
        name = {"+": "ADD", "-": "SUB", "*": "MUL", "/": "DIV"}[op]
        if a[0] == "k" and b[0] == "k":  # folded, as Lua does
            x, y = float_of(a[1]), float_of(b[1])
            if op == "/" and y == 0:
                r = math.copysign(math.inf, x) if x else math.nan
            else:
                r = {"+": x + y, "-": x - y, "*": x * y, "/": x / y if y else 0.0}[op]
            return ("k", bits_of(r))
        free = self.f.free
        if b[0] == "k" and (kb := self.const(b[1])) < 256:
            form, args = "VN", (self.to_slot(a, line), kb)
        elif a[0] == "k" and (ka := self.const(a[1])) < 256:
            if op in "+*":  # commutative: VN with the operands swapped
                form, args = "VN", (self.to_slot(b, line), ka)
            else:
                form, args = "NV", (ka, self.to_slot(b, line))
        else:
            form, args = "VV", (self.to_slot(a, line), self.to_slot(b, line))
        self.f.free = free
        target = self.slot(line)
        self.emit_abc(name + form, target, *args)
        return ("slot", target)

    def unary(self) -> tuple[str, int]:
        line = self.tok.line
        if self.accept("-"):
            v = self.unary()
            if v[0] == "k":
                return ("k", bits_of(-float_of(v[1])))
            return self.unop("UNM", v, line)
        if self.accept("#"):
            return self.unop("LEN", self.unary(), line)
        if self.accept("not"):
            return self.unop("NOT", self.unary(), line)
        return self.primary()

    def unop(self, op: str, v: tuple[str, int], line: int) -> tuple[str, int]:
        free = self.f.free
        s = self.to_slot(v, line)
        self.f.free = free
        target = self.slot(line)
        self.emit_ad(op, target, s)
        return ("slot", target)

    def primary(self) -> tuple[str, int]:
        t = self.next()
        if t.kind == "num":
            return ("k", bits_of(float(int(t.text, 16)) if t.text.lower().startswith("0x") else float(t.text)))
        if t.kind == "kw" and t.text in ("nil", "true", "false"):
            return ("k", {"nil": NIL, "true": TRUE, "false": FALSE}[t.text])
        if t.kind == "op" and t.text == "(":
            v = self.expr()
            self.expect(")")
            return v
        if t.kind == "op" and t.text == "{":
            self.expect("}")
            target = self.slot(t.line)
            self.emit_ad("TNEW", target, 0)
            return ("slot", target)
        if t.kind != "name":
            raise LuaError(t.line, f"expression attendue, trouvé '{t.text or 'fin'}'")
        if self.check("("):
            return ("slot", self.call(t.text, t.line))
        s = self.var(t.text, t.line)
        if self.accept("["):
            free = self.f.free
            key = self.exp_any()
            self.expect("]")
            self.f.free = free
            target = self.slot(t.line)
            self.emit_abc("TGETV", target, s, key)
            return ("slot", target)
        return ("slot", s)

    def call(self, name: str, line: int) -> int:
        """CALL A D: A is the top of the frame (the callee's frame starts there, its link in
        A), the arguments in A+1.., the result in A."""
        if name not in self.index:
            raise LuaError(line, f"'{name}' : fonction inconnue (déclarée plus haut, au premier niveau)")
        a = self.slot(line)
        self.expect("(")
        n = 0
        if not self.check(")"):
            while True:
                s = self.slot(line)
                self.exp_to(s)
                self.f.free = s + 1
                n += 1
                if not self.accept(","):
                    break
        self.expect(")")
        if n != self.arity[name]:
            raise LuaError(line, f"{name} prend {self.arity[name]} argument(s), {n} donné(s)")
        self.emit_ad("CALL", a, self.index[name])
        self.f.free = a + 1
        return a


def bits_of(x: float) -> int:
    return int(struct.unpack("<Q", struct.pack("<d", x))[0])


def float_of(bits: int) -> float:
    if bits >= 0xFFF9_0000_0000_0000:
        raise ValueError("pas un nombre")
    return float(struct.unpack("<d", struct.pack("<Q", bits))[0])


@dataclass(frozen=True)
class Bytecode:
    consts: list[int]
    entries: list[int]
    code: list[int]
    frame: int

    def to_bytes(self) -> bytes:
        head = struct.pack("<4I", len(self.consts), len(self.entries), len(self.code), self.frame)
        return (head + struct.pack(f"<{len(self.consts)}Q", *self.consts)
                + struct.pack(f"<{len(self.entries)}I", *self.entries)
                + struct.pack(f"<{len(self.code)}I", *self.code))  # fmt: skip

    def to_cl(self, name: str) -> str:
        def rows(xs: list[int], fmt: str) -> str:
            return ",\n".join("    " + ", ".join(fmt.format(x) for x in xs[k : k + 8]) for k in range(0, len(xs), 8))

        return (f"const {name}_K: [u64; {len(self.consts)}] = [\n{rows(self.consts, '0x{:016x}')}\n]\n"
                f"const {name}_F: [u32; {len(self.entries)}] = [{', '.join(map(str, self.entries))}]\n"
                f"const {name}_CODE: [u32; {len(self.code)}] = [\n{rows(self.code, '0x{:08x}')}\n]\n"
                f"const {name}_FRAME = {self.frame}\n")  # fmt: skip


def compile_lua(src: str) -> Bytecode:
    c = Compiler(src)
    c.program()
    code: list[int] = []
    jumps = {OP["JMP"], OP["FORI"], OP["FORL"]}
    entries = [0, *itertools.accumulate(len(f.code) for f in c.funcs)][:-1]  # where each function starts
    for f, start in zip(c.funcs, entries, strict=True):  # jump targets made absolute; CALL: the callee's pc
        for k, w in enumerate(f.code):
            if k in f.words:
                code.append(w + start)
            elif w & 255 in jumps:
                code.append(w & 0xFFFF | ((w >> 16) + start) << 16)
            elif w & 255 == OP["CALL"]:
                code.append(w & 0xFFFF | entries[w >> 16] << 16)
            else:
                code.append(w)
    if len(code) >= 65536:
        raise LuaError(0, "programme trop long (65 536 mots)")
    return Bytecode(c.consts, entries, code, max(f.top for f in c.funcs))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("source", type=Path)
    ap.add_argument("-o", "--output", type=Path)
    ap.add_argument("--cl", metavar="NOM", help="écrire des constantes cpu-lang (NOM_K, NOM_F, NOM_CODE)")
    args = ap.parse_args(argv)
    try:
        bc = compile_lua(args.source.read_text())
    except LuaError as e:
        print(f"{args.source}: {e}", file=sys.stderr)
        return 1
    if args.cl:
        sys.stdout.write(bc.to_cl(args.cl))
    else:
        out = args.output or args.source.with_suffix(".lbc")
        out.write_bytes(bc.to_bytes())
    return 0


if __name__ == "__main__":
    sys.exit(main())
