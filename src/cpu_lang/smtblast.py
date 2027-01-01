"""The questions of `--validate` answered (#931): a term of smtterm true for some values, or for none.

    solver = Solver(budget)       solver.add(t)       solver.check(assumed...)   -> sat, unsat, unknown
    solver.push() / pop()         solver.model().eval(t)

A question goes through three steps, each deciding when it can:

1. the rewriting done as the terms are built (smtterm): false, or true;
2. every variable, byte and unknown result 0, or the last model the bits gave: true there, sat;
3. the bits: each bit-vector a list of literals (the lowest first), each operation its circuit (Tseitin:
   one literal per gate, shared when the same gate comes back), then the CDCL of smtsat within its
   budget of conflicts, the assertions and the terms assumed as the literals it assumes. The circuits
   and what the solver learnt stay from one question to the next: every clause is a definition (a
   gate) or true whatever the values (Ackermann's), never an assertion.

The memories and the unknown functions become bits by Ackermann's reduction: a byte read is a fresh
byte, and two reads of the same memory at addresses that may be equal get a clause `same address =>
same byte`; two calls of the same unknown function, `same operands => same result`. A memory an extern
made (smtterm.app_memory) is taken as its own, without this: two of them from the same extern on operands
not written the same are not known equal, so a `sat` there may be wrong: it says unknown, with why."""

from __future__ import annotations

from cpu_lang import smtterm as t
from cpu_lang.smtsat import FALSE, SAT, TRUE, UNKNOWN, UNSAT, Sat

__all__ = ["SAT", "UNKNOWN", "UNSAT", "Model", "Solver"]


class Model:
    def __init__(self, values: t.Values) -> None:
        self.values = values

    def eval(self, term: int) -> int:
        return t.evaluate(term, self.values)


class Solver:
    def __init__(self, budget: int) -> None:
        self.budget = budget
        self.assertions: list[int] = []
        self.marks: list[int] = []
        self.reason = ""  # why the last answer was unknown
        self.conflicts = 0  # of the last question
        self._model: t.Values | None = None
        self.bits: _Blaster | None = None  # kept from one question to the next: what it learnt too
        self.last: t.Values | None = None  # the last model the bits gave: often one of the next question

    def add(self, *terms: int) -> None:
        self.assertions += terms

    def push(self) -> None:
        self.marks.append(len(self.assertions))

    def pop(self) -> None:
        del self.assertions[self.marks.pop() :]

    def model(self) -> Model:
        assert self._model is not None
        return Model(self._model)

    def check(self, *assumed: int) -> str:
        question = t.and_(*self.assertions, *assumed)
        self.reason, self.conflicts, self._model = "", 0, None
        if t.is_false(question):
            return UNSAT
        for tried in (t.Values(), self.last):  # all zeros, then the last model found
            if tried is not None and t.evaluate(question, tried) == 1:
                self._model = tried
                return SAT
        if self.bits is None:
            self.bits = _Blaster()
        bits = self.bits
        lits = [bits.truth(x) for x in (*self.assertions, *assumed)]
        sat, cone = bits.solver(lits)
        answer = sat.solve(self.budget, tuple(cone.lit(x) for x in lits))
        self.conflicts = sat.conflicts
        if answer == UNKNOWN:
            self.reason = f"pas de conclusion en {self.budget} conflits"
        elif answer == SAT:
            self._model = self.last = bits.values(sat, cone)
            assert t.evaluate(question, self._model) == 1, "a model that does not hold"
            if bits.loose:
                self.reason = bits.loose
                return UNKNOWN
        return answer

    def smallest(self, symbols: list[int]) -> Model:
        """The smallest model of the assertions (sat): each symbol in its order, its bits from the highest
        made 0 when they can be; the same values whatever the solver. A bit the budget does not decide
        stops there. The values are tried first (the bit and those below it made 0, then the bit alone):
        the SAT solver is asked only when they no longer hold."""
        question = t.and_(*self.assertions)
        zeros = t.Values()
        if t.evaluate(question, zeros) == 1:
            return Model(zeros)
        if self.bits is None:
            self.bits = _Blaster()
        bits = self.bits
        root = bits.truth(question)
        words = [bits.word(x) for x in symbols]
        sat, cone = bits.solver([root, *(lit for word in words for lit in word)])
        sat.add([cone.lit(root)])
        words = [[cone.lit(lit) for lit in word] for word in words]
        now = self._model
        if now is None or t.evaluate(question, now) != 1:
            if sat.solve(self.budget) != SAT:
                return Model(now or zeros)
            now = bits.values(sat, cone)
        for x, word in zip(symbols, words, strict=True):
            for k in reversed(range(len(word))):
                value = t.evaluate(x, now)
                if value >> k & 1:  # 1 in the model: can it be 0?
                    found = _cleared(question, x, k, value, now)
                    if found is None:
                        answer = sat.solve(self.budget, (word[k] ^ 1,))
                        if answer == UNKNOWN:
                            return Model(now)
                        if answer == SAT:
                            found = bits.values(sat, cone)
                    now = found or now
                sat.add([word[k] if t.evaluate(x, now) >> k & 1 else word[k] ^ 1])  # 0 in a model: 0 it stays
        return Model(now)


def _cleared(question: int, x: int, k: int, value: int, now: t.Values) -> t.Values | None:
    """A model with bit k of the variable x at 0 (and those below it, if it can), the rest as `now`."""
    if t.op(x) != t.VAR:
        return None
    for made in (value & ~((2 << k) - 1), value & ~(1 << k)):
        tried = t.Values({**now.variables, x: made}, now.bytes, now.calls)
        if t.evaluate(question, tried) == 1:
            return tried
    return None


class _Cone:
    """The variables of a question, numbered again for its own SAT solver."""

    def __init__(self, order: list[int]) -> None:
        self.number = {v: k + 2 for k, v in enumerate(order)}  # variable 1 is true in both
        self.number[1] = 1

    def lit(self, lit: int) -> int:
        return 2 * self.number[lit >> 1] | lit & 1

    def has(self, lit: int) -> bool:
        return lit >> 1 in self.number


class _Blaster:
    """The circuits of the terms, kept from one question to the next. Each question gets a SAT solver
    of its own, with the clauses of the variables it depends on only (its cone)."""

    def __init__(self) -> None:
        self.n = 1  # variables; 1 is true
        self.clauses: list[list[list[int]]] = [[], []]  # a variable: the clauses that define it
        self.out: dict[int, list[int]] = {}  # a term: its bits (a truth value: one)
        self.gates: dict[tuple[int, int, int], int] = {}
        self.reads: dict[int, list[int]] = {}  # a memory: its SELECT rows
        self.calls: dict[tuple[str, int], list[int]] = {}  # (name, operands): its APP rows
        self.variables: list[int] = []
        self.deps: list[list[int]] = [[], []]  # a variable: those its value follows from (gates, pairs)
        self.loose = ""

    # --- gates

    def fresh(self, *inputs: int) -> int:
        """A new literal; `inputs`: the literals it is a function of (the cone of a question)."""
        self.n += 1
        self.deps.append([x >> 1 for x in inputs])
        self.clauses.append([])
        return 2 * self.n

    def solver(self, lits: list[int]) -> tuple[Sat, _Cone]:
        """A SAT solver for the literals: the variables they depend on through the gates, and the pairs
        of reads of a memory (calls of a function) they make: `same address => same byte` for each
        two of them, its test with its own cone, until no read is new."""
        seen: set[int] = {1}
        order: list[int] = []
        used: list[tuple[int, int, int]] = []

        def reach(todo: list[int]) -> None:
            k = len(order)
            for v in todo:
                if v not in seen:
                    seen.add(v)
                    order.append(v)
            while k < len(order):
                for w in self.deps[order[k]]:
                    if w not in seen:
                        seen.add(w)
                        order.append(w)
                k += 1

        reach(sorted({x >> 1 for x in lits}))
        paired: set[tuple[int, int]] = set()
        grown = True
        while grown:
            grown = False
            for group in [*self.reads.values(), *self.calls.values()]:
                inside = [x for x in group if any(lit >> 1 in seen for lit in self.out[x])]
                for j, y in enumerate(inside):
                    for x in inside[:j]:
                        if (x, y) in paired:
                            continue
                        paired.add((x, y))
                        when = self.tied(x, y)
                        if when == FALSE:
                            continue
                        used.append((x, y, when))
                        reach(sorted({when >> 1} | {lit >> 1 for lit in (*self.out[x], *self.out[y])}))
                        grown = True
        self.loose = ""
        made: dict[str, int] = {}
        for base, group in self.reads.items():
            reached = t.op(base) == t.APPM and any(lit >> 1 in seen for x in group for lit in self.out[x])
            if reached and made.setdefault(t.name(base), base) != base:
                self.loose = f"deux appels de {t.name(base).split(' ')[0]} aux opérandes écrits autrement"
        cone = _Cone(order)
        number = cone.number
        clauses = [[2 * number[x >> 1] | x & 1 for x in c] for v in order for c in self.clauses[v]]
        for x, y, when in used:
            for p, q in zip(self.out[x], self.out[y], strict=True):
                clauses.append([cone.lit(when ^ 1), cone.lit(p ^ 1), cone.lit(q)])
                clauses.append([cone.lit(when ^ 1), cone.lit(p), cone.lit(q ^ 1)])
        sat = Sat()
        sat.load(len(order), clauses)
        return sat, cone

    def and2(self, a: int, b: int) -> int:
        if FALSE in (a, b) or a == b ^ 1:
            return FALSE
        if a in (TRUE, b):
            return b
        if b == TRUE:
            return a
        key = (0, min(a, b), max(a, b))
        g = self.gates.get(key)
        if g is None:
            g = self.gates[key] = self.fresh(a, b)
            self.clauses[g >> 1].append([g ^ 1, a])
            self.clauses[g >> 1].append([g ^ 1, b])
            self.clauses[g >> 1].append([g, a ^ 1, b ^ 1])
        return g

    def or2(self, a: int, b: int) -> int:
        return self.and2(a ^ 1, b ^ 1) ^ 1

    def xor2(self, a: int, b: int) -> int:
        sign = (a & 1) ^ (b & 1)
        a, b = a & ~1, b & ~1
        if a == TRUE:
            return b ^ sign ^ 1
        if b == TRUE:
            return a ^ sign ^ 1
        if a == b:
            return FALSE ^ sign
        key = (1, min(a, b), max(a, b))
        g = self.gates.get(key)
        if g is None:
            g = self.gates[key] = self.fresh(a, b)
            self.clauses[g >> 1].append([g ^ 1, a, b])
            self.clauses[g >> 1].append([g ^ 1, a ^ 1, b ^ 1])
            self.clauses[g >> 1].append([g, a ^ 1, b])
            self.clauses[g >> 1].append([g, a, b ^ 1])
        return g ^ sign

    def mux(self, c: int, x: int, y: int) -> int:
        if c == TRUE or x == y:
            return x
        if c == FALSE:
            return y
        return self.or2(self.and2(c, x), self.and2(c ^ 1, y))

    def all_of(self, lits: list[int]) -> int:
        g = TRUE
        for x in lits:
            g = self.and2(g, x)
        return g

    def any_of(self, lits: list[int]) -> int:
        g = FALSE
        for x in lits:
            g = self.or2(g, x)
        return g

    # --- words (the lowest bit first)

    def added(self, a: list[int], b: list[int], carry: int = FALSE) -> list[int]:
        out = []
        for x, y in zip(a, b, strict=True):
            half = self.xor2(x, y)
            out.append(self.xor2(half, carry))
            carry = self.or2(self.and2(x, y), self.and2(carry, half))
        return out

    def negated(self, a: list[int]) -> list[int]:
        return self.added([x ^ 1 for x in a], [FALSE] * len(a), TRUE)

    def subtracted(self, a: list[int], b: list[int]) -> list[int]:
        return self.added(a, [y ^ 1 for y in b], TRUE)

    def multiplied(self, a: list[int], b: list[int]) -> list[int]:
        w = len(a)
        out = [FALSE] * w
        for i, y in enumerate(b):
            if y == FALSE:
                continue
            row = [FALSE] * i + [self.and2(x, y) for x in a[: w - i]]
            out = self.added(out, row)
        return out

    def below(self, a: list[int], b: list[int]) -> int:
        """a < b, unsigned."""
        less = FALSE
        for x, y in zip(a, b, strict=True):
            less = self.or2(self.and2(x ^ 1, y), self.and2(self.xor2(x, y) ^ 1, less))
        return less

    def same(self, a: list[int], b: list[int]) -> int:
        return self.all_of([self.xor2(x, y) ^ 1 for x, y in zip(a, b, strict=True)])

    def shifted(self, kind: int, a: list[int], s: list[int]) -> list[int]:
        w = len(a)
        fill = a[-1] if kind == t.ASHR else FALSE
        now = a
        over: list[int] = []
        for k, bit in enumerate(s):
            step = 1 << k
            if step >= w:
                over.append(bit)
                continue
            moved = [FALSE] * step + now[: w - step] if kind == t.SHL else now[step:] + [fill] * step
            now = [self.mux(bit, m, x) for m, x in zip(moved, now, strict=True)]
        beyond = self.any_of(over)
        return [self.mux(beyond, fill, x) for x in now]

    def divided(self, a: list[int], b: list[int]) -> tuple[list[int], list[int]]:
        """Quotient and remainder, unsigned (restoring); by 0: all ones and a, as SMT-LIB says."""
        w = len(a)
        r = [FALSE] * w
        q = [FALSE] * w
        wide = [*b, FALSE]
        for i in reversed(range(w)):
            longer = [a[i], *r]
            fits = self.below(longer, wide) ^ 1
            less = self.subtracted(longer, wide)
            r = [self.mux(fits, x, y) for x, y in zip(less[:w], longer[:w], strict=True)]
            q[i] = fits
        return q, r

    def signed_divided(self, kind: int, a: list[int], b: list[int]) -> list[int]:
        sa, sb = a[-1], b[-1]
        q, r = self.divided(self.absolute(a), self.absolute(b))
        if kind == t.SDIV:
            flip = self.xor2(sa, sb)
            return [self.mux(flip, x, y) for x, y in zip(self.negated(q), q, strict=True)]
        return [self.mux(sa, x, y) for x, y in zip(self.negated(r), r, strict=True)]

    def absolute(self, a: list[int]) -> list[int]:
        return [self.mux(a[-1], x, y) for x, y in zip(self.negated(a), a, strict=True)]

    # --- terms

    def truth(self, term: int) -> int:
        return self.word(term)[0]

    def word(self, term: int) -> list[int]:
        """The bits of term, its arguments first (no recursion: long chains of ifs)."""
        todo = [term]
        while todo:
            x = todo[-1]
            if x in self.out:
                todo.pop()
                continue
            inner = () if t.op(x) in (t.SELECT, t.APP) else t.args(x)  # an address: only when compared
            pending = [y for y in inner if y not in self.out]
            if pending:
                todo += pending
                continue
            todo.pop()
            self.out[x] = self.made(x)
        return self.out[term]

    def made(self, x: int) -> list[int]:
        o, w = t.op(x), max(t.width(x), 1)
        a = [self.out[y] for y in t.args(x)] if o not in (t.SELECT, t.APP) else []
        match o:
            case t.CONST:
                return [TRUE if t.num(x) >> k & 1 else FALSE for k in range(w)]
            case t.VAR:
                self.variables.append(x)
                return [self.fresh() for _ in range(w)]
            case t.NOT:
                return [a[0][0] ^ 1]
            case t.AND:
                return [self.all_of([y[0] for y in a])]
            case t.OR:
                return [self.any_of([y[0] for y in a])]
            case t.ITE:
                return [self.mux(a[0][0], p, q) for p, q in zip(a[1], a[2], strict=True)]
            case t.EQ:
                return [self.same(a[0], a[1])]
            case t.ADD:
                total = a[0]
                for y in a[1:]:
                    total = self.added(total, y)
                return total
            case t.MUL if t.op(t.args(x)[0]) == t.CONST:  # by a constant: its bits, or those of its opposite
                k = t.num(t.args(x)[0])
                if (-k & ((1 << w) - 1)).bit_count() < k.bit_count():
                    return self.negated(self.multiplied(a[1], [TRUE if -k >> i & 1 else FALSE for i in range(w)]))
                return self.multiplied(a[1], a[0])
            case t.MUL:
                return self.multiplied(a[0], a[1])
            case t.BAND | t.BOR | t.BXOR:
                gate = {t.BAND: self.and2, t.BOR: self.or2, t.BXOR: self.xor2}[o]
                return [gate(p, q) for p, q in zip(a[0], a[1], strict=True)]
            case t.BNOT:
                return [p ^ 1 for p in a[0]]
            case t.SHL | t.LSHR | t.ASHR:
                return self.shifted(o, a[0], a[1])
            case t.UDIV | t.UREM:
                q, r = self.divided(a[0], a[1])
                return q if o == t.UDIV else r
            case t.SDIV | t.SREM:
                return self.signed_divided(o, a[0], a[1])
            case t.ULT | t.ULE:
                return [self.below(a[0], a[1]) if o == t.ULT else self.below(a[1], a[0]) ^ 1]
            case t.SLT | t.SLE:
                p, q = [*a[0][:-1], a[0][-1] ^ 1], [*a[1][:-1], a[1][-1] ^ 1]
                return [self.below(p, q) if o == t.SLT else self.below(q, p) ^ 1]
            case t.EXTRACT:
                return a[0][t.num(x) : t.num(x) + w]
            case t.CONCAT:
                return [bit for y in reversed(a) for bit in y]
            case t.SEXT:
                return a[0] + [a[0][-1]] * t.num(x)
            case t.SELECT:
                base = t.args(x)[0]
                self.reads.setdefault(base, []).append(x)
                return [self.fresh() for _ in range(8)]
            case t.APP:
                self.calls.setdefault((t.name(x), len(t.args(x))), []).append(x)
                return [self.fresh() for _ in range(w)]
        raise t.SortError(f"pas de bits pour {t.NAMES[o]}")

    def tied(self, x: int, y: int) -> int:
        """The literal of `same address` (same operands) of two reads (calls)."""
        if t.op(x) == t.SELECT:
            sameness = t.eq(t.args(x)[1], t.args(y)[1])
        else:
            sameness = t.and_(*(t.eq(p, q) for p, q in zip(t.args(x), t.args(y), strict=True)))
        return FALSE if t.is_false(sameness) else self.truth(sameness)

    def values(self, sat: Sat, cone: _Cone) -> t.Values:
        """The model: the variables, the bytes read, the unknown results, from the literals of the cone
        (a bit out of it: nothing holds it, 0)."""

        def number(bits: list[int]) -> int:
            return sum(1 << k for k, lit in enumerate(bits) if cone.has(lit) and sat.true(cone.lit(lit)))

        found = t.Values()

        def decided(x: int) -> bool:
            return any(cone.has(lit) for lit in self.out[x])

        for x in self.variables:
            if decided(x):
                found.variables[x] = number(self.out[x])
        atoms = [x for reads in self.reads.values() for x in reads] + [x for xs in self.calls.values() for x in xs]
        atoms = [x for x in atoms if decided(x)]
        for _ in range(len(atoms) + 1):  # an address read from memory: the byte it reads known at a later round
            before = (dict(found.bytes), dict(found.calls))
            found.bytes, found.calls = {}, {}
            for x in atoms:
                memo: dict[int, int] = {}
                if t.op(x) == t.SELECT:
                    base, at = t.args(x)
                    key = (base, t.evaluate(at, t.Values(found.variables, before[0], before[1]), memo))
                    found.bytes[key] = number(self.out[x])
                else:
                    operands = tuple(
                        t.evaluate(y, t.Values(found.variables, before[0], before[1]), memo) for y in t.args(x)
                    )
                    found.calls[t.name(x), operands] = number(self.out[x])
            if (found.bytes, found.calls) == before:
                break
        return found
