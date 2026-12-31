"""Random `@comptime` programs in the subset of the bootstrap's interpreter and JIT (#258).

Each program has a few constants (negative ones too), `@comptime` functions of two `u64` parameters
returning any integer type, each filling a table `= |i| f(...)` that a plain function reads (so the
table's values are in `cpu-lang ir`'s output). The bodies use `u64` variables, `if`/`else`, `for`
loops with `break` and `continue`, compound assignments, divisions by a variable or a constant (one
`x = a / b` statement, as the compiler wants them), conversions to every width and sign, shifts,
`min`/`max`, comparisons with `&&`, `||` and `!`, and calls to the functions written before (no
recursion: evaluate.py stops at 150 nested calls, the bootstrap at its stack). The bootstrap must fill
every table as `evaluate.py` does: values, and the element where an error stops it.

    python -m cpu_lang.fuzzcomptime SEED      # the program on stdout
"""

from __future__ import annotations

import random
import sys

KINDS = ("u64", "i64", "u32", "i32", "u16", "i16", "u8", "i8")
ARITH = ("+", "-", "*", "&", "|", "^")
COMPARE = ("<", "<=", ">", ">=", "==", "!=")
LITERALS = (0, 1, 2, 3, 7, 31, 63, 64, 100, 255, 256, 1000, 32767, 32768, 65535, 2147483647, 2147483648,
            4294967295, 9223372036854775807, 9223372036854775808, 18446744073709551615)  # fmt: skip


class _Gen:
    def __init__(self, seed: int) -> None:
        self.r = random.Random(seed)
        self.consts: list[str] = []  # all the constants: divisors
        self.positive: list[str] = []  # those a u64 expression can read
        self.fns: list[tuple[str, str]] = []
        self.ret = "u64"
        self.var = 0
        self.lines: list[str] = []

    # --- expressions: each of a given type, as the compiler's checks want them

    def literal(self, kind: str) -> str:
        bits = int(kind[1:])
        low, high = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if kind[0] == "i" else (0, (1 << bits) - 1)
        picks = [v for v in LITERALS if low <= v <= high] + [high]
        if low < 0:
            picks += [low, -1, -2, -3, -100]
        return str(self.r.choice(picks))

    def atom(self, kind: str, names: list[str]) -> str:
        r = self.r.random()
        if kind == "u64":
            if r < 0.6 and names:
                return self.r.choice(names)
            if r < 0.7 and self.positive:
                return self.r.choice(self.positive)
            return self.literal(kind)
        if r < 0.6 and names:
            return f"{kind}({self.r.choice(names)})"
        return self.literal(kind)

    def expr(self, kind: str, names: list[str], depth: int) -> str:
        e = self.compute(kind, names, depth)
        if int(kind[1:]) < 64 and not e.startswith(kind):  # narrow: its lost bits dropped before use
            return f"{kind}({e})"
        return e

    def compute(self, kind: str, names: list[str], depth: int) -> str:
        r = self.r
        if depth <= 0 or r.random() < 0.2:
            return self.atom(kind, names)
        c = r.random()
        if c < 0.38:
            return f"({self.expr(kind, names, depth - 1)} {r.choice(ARITH)} {self.expr(kind, names, depth - 1)})"
        if c < 0.58:
            return f"{kind}({self.expr(r.choice(KINDS), names, depth - 1)})"
        if c < 0.7:
            count = str(r.randint(0, 70)) if r.random() < 0.6 else f"({self.expr(kind, names, depth - 1)} & 63)"
            return f"({self.expr(kind, names, depth - 1)} {r.choice(('<<', '>>'))} {count})"
        if c < 0.8:
            pick = r.choice(("min", "max"))
            return f"{pick}({self.expr(kind, names, depth - 1)}, {self.expr(kind, names, depth - 1)})"
        if c < 0.92 and self.fns:
            f, ret = r.choice(self.fns)
            call = f"{f}({self.expr('u64', names, depth - 1)}, {self.expr('u64', names, depth - 1)})"
            return call if ret == kind else f"{kind}({call})"
        return self.atom(kind, names)

    def side(self, kind: str, names: list[str]) -> str:
        return self.expr(kind, names, 2)

    def cond(self, names: list[str], depth: int) -> str:
        r = self.r
        c = r.random()
        if depth > 0 and c < 0.15:
            return f"{self.cond(names, depth - 1)} {r.choice(('&&', '||'))} {self.cond(names, depth - 1)}"
        if depth > 0 and c < 0.22:
            return f"!({self.cond(names, depth - 1)})"
        kind = r.choice(("u64", "u64", *KINDS))
        return f"{self.side(kind, names)} {r.choice(COMPARE)} {self.side(kind, names)}"

    def value(self, names: list[str], depth: int) -> str:
        """A u64 value, maybe computed in another type first."""
        kind = self.r.choice(("u64", "u64", *KINDS))
        e = self.expr(kind, names, depth)
        return e if kind == "u64" else f"u64({e})"

    # --- statements

    def block(self, names: list[str], indent: int, budget: int, loops: int) -> list[str]:
        """Statements; names grows with the variables declared (visible after, as in the interpreter's
        environment, but only those declared at this level are used after the block)."""
        r = self.r
        pad = "    " * indent
        out: list[str] = []
        for _ in range(r.randint(1, budget)):
            c = r.random()
            if c < 0.25 or len(names) < 3:
                v = f"v{self.var}"
                self.var += 1
                out.append(f"{pad}var {v}: u64 = {self.value(names, 3)}")
                names.append(v)
            elif c < 0.45:
                v = r.choice([n for n in names if n.startswith("v")] or names)
                if v in ("a", "b"):
                    continue
                op = r.choice(("", "+", "-", "*", "&", "|", "^", "<<", ">>"))
                value = self.value(names, 3)
                out.append(f"{pad}{v} {op}= {value}" if op else f"{pad}{v} = {value}")
            elif c < 0.55:
                vs = [n for n in names if n.startswith("v")]
                if not vs:
                    continue
                d = f"d{self.var}"
                self.var += 1
                nonzero = " | 1" if r.random() < 0.9 else ""  # else maybe zero: an error, at the same element
                out.append(f"{pad}var {d}: u64 = {self.value(names, 2)}{nonzero}")
                divisor = d if r.random() < 0.7 or not self.consts else r.choice(self.consts)  # -3 too
                out.append(f"{pad}{r.choice(vs)} = {r.choice(vs)} {r.choice(('/', '%'))} {divisor}")
                names.append(d)
            elif c < 0.7 and indent < 4:
                out.append(f"{pad}if ({self.cond(names, 2)}) {{")
                out.extend(self.block(list(names), indent + 1, max(1, budget - 2), loops))
                if r.random() < 0.5:
                    out.append(f"{pad}}} else {{")
                    out.extend(self.block(list(names), indent + 1, max(1, budget - 2), loops))
                out.append(f"{pad}}}")
            elif c < 0.82 and indent < 4:
                k = f"k{self.var}"
                self.var += 1
                out.append(f"{pad}for (var {k}: u64 = 0; {k} < {r.randint(1, 9)}; {k} += 1) {{")
                inner = [*names, k]
                body = self.block(inner, indent + 1, max(1, budget - 2), loops + 1)
                if r.random() < 0.4:  # at the end of the body: the names it reads are declared
                    body.append(f"{pad}    if ({self.cond(inner, 1)}) {{")
                    body.append(f"{pad}        {r.choice(('break', 'continue'))}")
                    body.append(f"{pad}    }}")
                out.extend(body)
                out.append(f"{pad}}}")
            elif c < 0.9 and indent > 1:
                out.append(f"{pad}if ({self.cond(names, 1)}) {{")
                out.append(f"{pad}    return {self.expr(self.ret, names, 2)}")
                out.append(f"{pad}}}")
        return out

    def function(self, n: int) -> None:
        r = self.r
        name = f"f{n}"
        ret = r.choice(KINDS)
        self.ret = ret
        self.var = 0
        self.lines.append("@comptime")
        self.lines.append(f"fn {name}(a: u64, b: u64) -> {ret} {{")
        names = ["a", "b"]
        self.lines.extend(self.block(names, 1, 6, 0))
        self.lines.append(f"    return {self.expr(ret, names, 3)}")
        self.lines.append("}")
        self.lines.append("")
        count = r.choice((4, 8, 16, 32))
        m = r.choice(("1", "3", "77", "4096", "1000003", "0x9E3779B97F4A7C15"))
        elem = ret if r.random() < 0.85 else r.choice(KINDS)  # narrower: an element may not fit
        self.lines.append(f"const T{n}: [{elem}; {count}] = |i| {name}(i * {m}, i ^ {r.randint(0, 99)})")
        self.lines.append(f"fn use{n}(k: u64) -> u64 {{")
        self.lines.append(f"    return u64(T{n}[k & {count - 1}])")
        self.lines.append("}")
        self.lines.append("")
        self.fns.append((name, ret))

    def program(self) -> str:
        r = self.r
        for k in range(r.randint(1, 3)):
            value = r.choice(LITERALS[1:])
            sign = "-" if r.random() < 0.4 and value < 2**63 else ""
            self.lines.append(f"const C{k} = {sign}{value}")
            self.consts.append(f"C{k}")
            if not sign:
                self.positive.append(f"C{k}")
        self.lines.append("")
        for n in range(r.randint(1, 4)):
            self.function(n)
        return "\n".join(self.lines)


def program(seed: int) -> str:
    """The program of a seed."""
    return _Gen(seed).program()


if __name__ == "__main__":
    print(program(int(sys.argv[1]) if len(sys.argv) > 1 else 1))
