"""Surface syntax tree produced by the parser (names are not resolved yet)."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field, replace


@dataclass(frozen=True)
class Name:
    """A variable or a physical register, resolved by semantic analysis."""

    ident: str

    def __str__(self) -> str:
        return self.ident


@dataclass(frozen=True)
class Imm:
    value: int

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True)
class MemTerm:
    name: str | None  # None for a constant displacement
    scale: int = 1
    disp: int = 0


@dataclass(frozen=True)
class Mem:
    terms: tuple[MemTerm, ...]
    size: str | None = None
    symbol: str | None = None  # a global: [rip + symbol + disp]

    def __str__(self) -> str:
        parts: list[str] = [self.symbol] if self.symbol else []
        for t in self.terms:
            if t.name is None:
                text = str(abs(t.disp))
                sign = "-" if t.disp < 0 else "+"
            else:
                text = t.name if t.scale == 1 else f"{t.name}*{t.scale}"
                sign = "+"
            parts.append(text if not parts and sign == "+" else f"{sign} {text}")
        body = " ".join(parts)
        prefix = f"{self.size} " if self.size else ""
        return f"{prefix}[{body}]"


type Operand = Name | Imm | Mem


@dataclass(frozen=True)
class Index:
    """`a[i + 8]`: element of a typed pointer (`a: ptr<f32>`), lowered to `[a + i*4 + 32]`."""

    base: str
    index: Expr
    field: str | None = None  # p[i].x: a field of a struct element

    def __str__(self) -> str:
        if self.field is not None and self.field.startswith("@"):  # relative to another pointer (views.py)
            return f"{self.field[1:]}@{self.base}[{self.index}]"
        if self.field is not None and "[]" in self.field:  # an array held in a struct (arrayfields.py)
            return f"{self.base}[0].{self.field.replace('[]', f'[{self.index}]', 1)}"
        return f"{self.base}[{self.index}]" + (f".{self.field}" if self.field else "")


@dataclass(frozen=True)
class Call:
    """`hsum(v)`, `hmax(v)`, `splat(x)`: a built-in whose instruction sequence is fixed (exprs.py)."""

    fn: str
    arg: Expr

    def __str__(self) -> str:
        return f"{self.fn}({self.arg})"


# Binary operators of expressions, loosest first (C precedence).
PRECEDENCE = {"|": 1, "^": 2, "&": 3, "<<": 4, ">>": 4, "+": 5, "-": 5, "*": 6, "/": 6, "%": 6}
# Comparisons between floats, lane by lane: a mask (all ones where true). Only as a count body.
COMPARISONS = {"==": 0, "<": 1, "<=": 2, "!=": 4, ">=": 13, ">": 14}  # vcmpps predicates (C semantics)
PRECEDENCE |= dict.fromkeys(COMPARISONS, 0)
COMMUTATIVE = frozenset({"+", "*", "&", "|", "^"})
# Binary operators written as functions: max(a, b) -> vmaxps (lane by lane).
# r, o = add_overflow(a, b): the result, wrapped like `+`, and whether it overflowed (a bool, from
# the flags: seto / setc on x86, cset vs / hs / lo on aarch64). Signed or not by the type of r.
OVERFLOW = {"add_overflow": "+", "sub_overflow": "-", "mul_overflow": "*"}
FUNCTIONS = frozenset({"max", "min", "mulhi", *OVERFLOW})
# #631: one float (or a vector of them), one instruction. round: to nearest, ties to even
ROUNDINGS = {"floor": 9, "ceil": 10, "round": 8, "trunc": 11}  # vroundps immediates (exceptions off)
FLOAT_UNARY = frozenset({"sqrt", *ROUNDINGS})
# #381: bitcast(x), the bits of x read as the expression's type, of the same width (f64 <-> u64, f32x8 <-> i32x8)
FLOAT_LANES = r"f(32|64)|[fi](32|64)x\d+"  # select between these: a float compare, vblendv
# keep(c, x): x where the comparison c holds, else 0; made by a filtered reduction on integers
# (iterators.py), never written (a function of the program may be called keep): cmp + cmov from a
# zeroed register (x86), csel with xzr (aarch64).
# select(c, x, y): x where the comparison c holds, else y: select(c, pick(x, y)), on integers and
# pointers. Both are computed, then cmp + cmov (x86), csel (aarch64): never a jump.
INTERNAL = frozenset({"keep", "select", "pick"})
# Take rax and rdx (div, mul): computed alone, `q = a / b`, `h = mulhi(a, b)` (the high 64 bits of a * b).
DIVLIKE = frozenset({"/", "%", "mulhi"})


# Atomic operations on an element of memory, alone on their line (seq_cst: a full barrier):
#   atomic_add(c[i], v) / old = atomic_add(c[i], v) : lock add / lock xadd ; ldaddal
#   ok = cas(c[i], expected, new)                    : lock cmpxchg + sete ; casal + cmp + cset
#   x = atomic_load(c[i])                            : mov ; ldar
#   atomic_store(c[i], v)                            : lock xchg ; stlr
#   old = atomic_swap(c[i], v)                       : xchg (lock implicite) ; swpal
#   fence()                                          : mfence ; dmb ish
#   fence(acquire)                                   : rien (x86 garde l'ordre des loads) ; dmb ishld
#   fence(release)                                   : rien (x86 garde l'ordre des stores) ; dmb ish
#   pause()                                          : pause ; yield (in a spin-wait loop)
# A last argument gives a weaker order: atomic_store(c[i], v, release), atomic_load(c[i], acquire),
# atomic_add(c[i], 1, relaxed) (ldadd), cas(c[i], e, n, acquire) (casa)...
ATOMICS = {
    "atomic_add": 2,
    "cas": 3,
    "fence": 0,
    "atomic_load": 1,
    "atomic_store": 2,
    "pause": 0,
    "atomic_swap": 2,
    "rc_inc": 1,
    "rc_dec": 1,
}
# The counter of an rc<T> (std.rc, #99), counted by rc_ops_per_iter:
#   rc_inc(c[i])            : add qword [c], 1 ; ldr + add + str        (local: one thread at a time)
#   n = rc_dec(c[i])        : n, the count after : mov + sub + mov ; ldr + sub + str
#   rc_inc(c[i], shared)    : lock add ; ldadd (relaxed: taking a count orders nothing)
#   n = rc_dec(c[i], shared): lock xadd ; ldaddl (release: the writes before it, before the free)
RC_OPS = frozenset({"rc_inc", "rc_dec"})
ORDERS = ("relaxed", "acquire", "release", "seq_cst")
# atomic_load(slot[0], consume) (#97, RCU's rcu_dereference): a plain load (mov, ldr), ordered for
# the reads that go through the address it loaded (an address dependency: every processor here
# keeps it). Not an atomic for the cost model (atomics_per_iter), an acquire for the races (hb.py)
WORDS = (*ORDERS, "consume", "local", "shared")
ORDERS_OF = {  # the orders each operation takes (a load does not release, a store does not acquire)
    "atomic_add": ORDERS, "cas": ORDERS, "atomic_swap": ORDERS, "pause": ("seq_cst",),
    "fence": ("seq_cst", "acquire", "release"),
    "atomic_load": ("relaxed", "consume", "acquire", "seq_cst"), "atomic_store": ("relaxed", "release", "seq_cst"),
    "rc_inc": ("local", "shared"), "rc_dec": ("local", "shared"),
}  # fmt: skip


@dataclass(frozen=True)
class Atomic:
    fn: str
    args: tuple[Expr, ...]
    order: str = "seq_cst"
    role: str = ""  # lock(m[i]) { }: "acquire" (its cas), "release" (its store); the simulator times the section

    def __str__(self) -> str:
        args = [str(a) for a in self.args] + ([self.order] if self.order not in ("seq_cst", "local") else [])
        return f"{self.fn}({', '.join(args)})"


@dataclass(frozen=True)
class BinOp:
    op: str
    lhs: Expr
    rhs: Expr

    def __str__(self) -> str:
        if self.op == "select" and isinstance(self.rhs, BinOp) and self.rhs.op == "pick":
            return f"select({self.lhs}, {self.rhs.lhs}, {self.rhs.rhs})"
        if self.op == "fma" and isinstance(self.lhs, BinOp):  # #631: fma(a * b, c) as written
            return f"fma({self.lhs.lhs}, {self.lhs.rhs}, {self.rhs})"
        if self.op in FUNCTIONS or self.op in INTERNAL:
            return f"{self.op}({self.lhs}, {self.rhs})"

        def side(e: Expr, right: bool) -> str:
            if isinstance(e, BinOp) and e.op not in FUNCTIONS and e.op not in INTERNAL and e.op != "fma":
                inner, outer = PRECEDENCE[e.op], PRECEDENCE[self.op]
                if inner < outer or (right and inner == outer and self.op not in COMMUTATIVE):
                    return f"({e})"
            return str(e)

        return f"{side(self.lhs, False)} {self.op} {side(self.rhs, True)}"


@dataclass(frozen=True)
class FnCall:
    """`f(a, n)`: a call to a function of the program (System V arguments, result in rax / xmm0)."""

    fn: str
    args: tuple[Expr, ...]
    via: str | None = None  # h(x), h a variable `fn(u64) -> u64`: an indirect call, its type (fnptrs.py)
    mode: str | None = None  # `inline f(x)`, `noinline f(x)`: this call, whatever @inline says (inline.py)

    def __str__(self) -> str:
        mode = f"{self.mode} " if self.mode else ""
        return f"{mode}{self.fn}({', '.join(str(a) for a in self.args)})"


@dataclass(frozen=True)
class Try:
    """`parse(s)?`: the call's Ok (Some) value, or its Err (None) returned at once by a visible
    branch, `@branch(taken = 0.01)` unless written (regunions.py); never past it."""

    call: FnCall
    line: int
    profile: BranchProfile | None = None

    def __str__(self) -> str:
        return f"{self.call}?"


@dataclass(frozen=True)
class Closure:
    """`|x| x * 2`: passed to a `comptime f: fn(u64) -> u64`, copied in place of each `f(e)` of the
    instance (generics.py); never a value of its own."""

    params: tuple[str, ...]
    body: Expr
    line: int
    captures: tuple[str, ...] = ()  # `|x| [k] x * k`: the caller's variables it reads, copied

    def __str__(self) -> str:
        captures = f"[{', '.join(self.captures)}] " if self.captures else ""
        return f"|{', '.join(self.params)}| {captures}{self.body}"


@dataclass(frozen=True)
class Convert:
    """`f32(i)`, `u8(x)`, `i64(f)`: explicit conversion (cvtsi2ss, movzx, cvttss2si...).
    `ptr<f32>(p)`: the same address seen as other elements (no instruction).
    `at` (exprs.indexed): the type arg is computed in, found while its names still tell it."""

    kind: str
    arg: Expr
    at: object = None

    def __str__(self) -> str:
        return f"{self.kind}({self.arg})"


@dataclass(frozen=True)
class AddrOf:
    """Address of a global (`lea r, [rip + table]`): how a function reaches a global array."""

    symbol: str
    tls: bool = False  # a `tls var`: the thread's own copy, from fs / tpidr_el0 (#192)

    def __str__(self) -> str:
        return f"&{self.symbol}"


@dataclass(frozen=True)
class FloatLit:
    """`0.5` in an expression: a constant in .rodata, of the type of the expression (f32, f64,
    or a whole vector: vmulps ymm, ymm, [rip + .LC0])."""

    value: float
    kind: str | None = field(default=None, compare=False)  # a `comptime K: f32`: no other type takes it

    def __str__(self) -> str:
        return repr(self.value)


def too_big_for_f32(value: float) -> str | None:
    """Why value is no f32 literal: half way to 2^128 or beyond, it would round to infinity."""
    if abs(value) < 2.0**128 - 2.0**103:
        return None
    return f"{value!r} : trop grand pour un f32 (au plus 3.4028235e38)"


@dataclass(frozen=True)
class StrLit:
    """`"bonjour"` in an expression: an anonymous array in .rodata (bytes then 0), its address."""

    text: str

    def __str__(self) -> str:
        return '"' + self.text.encode("unicode_escape").decode("ascii").replace('"', '\\"') + '"'


@dataclass(frozen=True)
class Masked:
    """`a[i]` read or written only on the lanes of a mask (vmaskmovps): the last elements of a
    vectorized loop (`tail = mask`). The lanes off are neither read (no fault past the end of
    the array) nor written: 0 when read. `masked(a[i], on)` in the source."""

    value: Index | Mem | Chained  # Chained: until conditions.py
    mask: str

    def __str__(self) -> str:
        return f"{self.value}[masque {self.mask}]"


@dataclass(frozen=True)
class Values:
    """`(q, r)`: several results, returned together (`return (q, r)`: rax, rdx / xmm0, xmm1) or
    received together (`q, r = divmod(a, b)`)."""

    items: tuple[Expr, ...]

    def __str__(self) -> str:
        return f"({', '.join(str(x) for x in self.items)})"


@dataclass(frozen=True)
class Ref:
    """`&x`, `&p[i]`, `&p[i].f`: an address. A variable whose address is taken lives in memory
    (its slot in the frame); an element's address is the `lea` of its memory operand."""

    target: Expr

    def __str__(self) -> str:
        return f"&{self.target}"


@dataclass(frozen=True)
class Chained:
    """`p[i].next[j].x`: `inner` gives a pointer, loaded from memory, then indexed. Computed
    before the statement into a variable (conditions.py): each link is a dependent load."""

    inner: Expr
    index: Expr
    field: str | None = None

    def __str__(self) -> str:
        return f"{self.inner}[{self.index}]" + (f".{self.field}" if self.field else "")


@dataclass(frozen=True)
class Range:
    """`a[lo..hi]`, `a[lo..]`, `a[..hi]`, `a[..]`: a slice of a slice, a typed pointer or an array.
    Rewritten into a (pointer, length) pair before anything else (slices.py)."""

    base: str
    lo: Expr | None
    hi: Expr | None

    def __str__(self) -> str:
        return f"{self.base}[{self.lo if self.lo is not None else ''}..{self.hi if self.hi is not None else ''}]"


type Expr = (
    Operand
    | BinOp
    | Index
    | Call
    | FnCall
    | Convert
    | AddrOf
    | FloatLit
    | StrLit
    | Masked
    | Values
    | Ref
    | Chained
    | Atomic
    | Range
    | Closure  # only until generics.py
    | Try  # only until regunions.py
)


@dataclass(frozen=True)
class Assign:
    """`target = value` or `target op= value` (op is "" for a plain assignment)."""

    target: Name | Mem | Index | Masked | Values | Chained  # Chained: until conditions.py
    op: str
    value: Expr
    line: int

    def __str__(self) -> str:
        if self.op in FUNCTIONS:
            return f"{self.target} = {self.op}({self.target}, {self.value})"
        if isinstance(self.target, Values) and not self.target.items:  # atomic_add(c[i], 1), fence()
            return str(self.value)
        if isinstance(self.target, Values):  # q, r = divmod(a, b)
            return f"{', '.join(str(x) for x in self.target.items)} = {self.value}"
        if self.op == "copy":  # @copy: a whole struct
            return f"@copy {self.target} = {self.value}"
        return f"{self.target} {self.op}= {self.value}"


@dataclass(frozen=True)
class Instr:
    mnemonic: str
    operands: tuple[Operand, ...]
    line: int
    profile: BranchProfile | None = None  # free jcc: probability that the jump is taken
    mode: str | None = None  # `inline call f`, `noinline call f` (inline.py)

    def __str__(self) -> str:
        ops = ", ".join(str(o) for o in self.operands)
        mode = f"{self.mode} " if self.mode else ""
        return f"{mode}{self.mnemonic} {ops}".rstrip()


@dataclass(frozen=True)
class VarDecl:
    """`var i: rax` (a register), `var s: f32x8` (a type: the register is chosen by the allocator),
    `var s: f32x8 in ymm3` (a type and a register), optionally `= expr`."""

    name: str
    kind: str  # register or type name
    line: int
    pin: str | None = None
    init: Expr | None = None
    by_value: bool = (
        False  # `var it: Item`, a [Item; 1] by now (structvars.py): its fields may be variables (fields.py)
    )
    where: tuple[Cond, ...] = ()  # `var k: { k < n } = 0`: each write proves it, a fact in between (refine.py)

    def __str__(self) -> str:
        pin = f" in {self.pin}" if self.pin else ""
        return f"var {self.name}: {self.kind}{pin}" + (f" = {self.init}" if self.init is not None else "")


@dataclass(frozen=True)
class Expect:
    metric: str
    op: str
    value: float
    line: int
    word: str = ""  # symbolic value: @expect(bottleneck == ports)
    uarch: str = ""  # @expect(gracemont: ...): checked on this microarchitecture only
    arg: str = ""  # carried(acc): the variable the metric is about
    at: int = 0  # written before an `if`: the line of its condition (the branch it is about)
    per: str = ""  # before a scope, `per = n`: what the scope's total is divided by (#596)

    def __str__(self) -> str:
        core = f"{self.uarch}: " if self.uarch else ""
        if self.metric == "carries":
            return f"carries({', '.join(self.word.split(','))})"
        metric = f"{self.metric}({self.arg})" if self.arg else self.metric
        if self.metric == "in_register":
            return f"in_register({', '.join(self.word.split(','))})"
        if self.metric == "publishes":
            return "publishes({} before {})".format(*self.word.split(","))
        if not self.op:  # @expect(own_lines): a property
            return f"{core}{metric}"
        per = f", per = {self.per}" if self.per else ""
        return f"{core}{metric} {self.op} {self.word or f'{self.value:g}'}{per}"


@dataclass(frozen=True)
class Cond:
    lhs: Expr  # an expression: computed at the test (exprs.lower_cond_sides) or before (conditions.py)
    op: str
    rhs: Expr
    line: int
    signed: bool = False

    def __str__(self) -> str:
        return f"{'signed ' if self.signed else ''}{self.lhs} {self.op} {self.rhs}"


@dataclass(frozen=True)
class BoolOp:
    """`a < b && c != d`, `a < b || c != d`: evaluated left to right, stops as soon as it is decided."""

    op: str  # "&&" or "||"
    lhs: CondExpr
    rhs: CondExpr

    def __str__(self) -> str:
        return f"({self.lhs} {self.op} {self.rhs})"


@dataclass(frozen=True)
class Not:
    """`!(a < b)`: the comparison is inverted at compile time (no instruction)."""

    cond: CondExpr

    def __str__(self) -> str:
        return f"!({self.cond})" if isinstance(self.cond, Cond) else f"!{self.cond}"


type CondExpr = Cond | BoolOp | Not

# the test of the loop a `return tail` makes of its function (tailcall.py): none, left only by
# return or break, its back-edge a jmp. A `while (1 == 1)` written by hand is the same loop
ALWAYS = Cond(Imm(1), "==", Imm(1), -1)


_CONSTANT_TESTS = {
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
}


def is_always(c: object) -> bool:
    """A comparison of two constants that holds: `1 == 1`, and `while (1)`, which is `1 != 0`."""
    if not (isinstance(c, Cond) and isinstance(c.lhs, Imm) and isinstance(c.rhs, Imm)):
        return False
    test = _CONSTANT_TESTS.get(c.op)
    return test is not None and bool(test(c.lhs.value, c.rhs.value))


@dataclass(frozen=True)
class Bind:
    """`while (var x = next(&it))`, `if (var x = ...)`: the test of a While or an If, gone once the
    result's type is known (bindings.py)."""

    name: str
    call: FnCall
    line: int

    def __str__(self) -> str:
        return f"(var {self.name} = {self.call})"


@dataclass(frozen=True)
class Loop:
    body: tuple[Stmt, ...]
    cond: CondExpr
    expects: tuple[Expect, ...]
    line: int
    role: str = ""  # generated loops: "principale", "reste" (shown in the reports)
    elements: int = 0  # generated loops: elements handled per iteration (cost per element)
    latch: tuple[Stmt, ...] = ()  # `for (...; ...; i += 1)`: run before the test; `continue` comes here
    threaded: bool = False  # @threaded: the final match's dispatch copied at the end of each arm


@dataclass(frozen=True)
class Vectorized:
    """A `@vectorize while`, rewritten for both ISAs by comptime (the target is chosen after
    the parse): AVX2 (256 bits, vmovmskps) and NEON (128 bits, shrn + fmov). sema.analyze keeps
    the one of its target; nothing else sees this node."""

    x86: tuple[Stmt, ...]
    neon: tuple[Stmt, ...]
    line: int

    def __str__(self) -> str:
        return f"@vectorize (ligne {self.line})"


@dataclass(frozen=True)
class While:
    """`while (c) { ... }`: tested first. Lowered as `if (c) { do { ... } while (c) }`."""

    cond: CondExpr
    body: tuple[Stmt, ...]
    expects: tuple[Expect, ...]
    line: int
    vectorize: bool = False  # @vectorize: a search loop, 8 (f32) / 4 (f64) elements per test
    threaded: bool = False  # @threaded: ends with a match whose dispatch each arm repeats (threaded code)
    unroll: int = 1  # @vectorize(unroll = 4): four vectors per test


@dataclass(frozen=True)
class For:
    """`for (i = 0; i < n; i += 1) { ... }`: `init`, then like a while whose body ends with `step`."""

    init: Stmt
    cond: CondExpr
    step: Stmt
    body: tuple[Stmt, ...]
    expects: tuple[Expect, ...]
    line: int


@dataclass(frozen=True)
class Await:
    """In an `async fn` (asyncs.py): `await g(x)` and `y = await g(x)` run the async fn g, its
    frame inside this one, until it is done; `await until(c)` until c holds. Each one is a point
    where poll(&t) gives the hand back (pending), and resumes."""

    call: FnCall | None  # await g(x)
    cond: CondExpr | None  # await until(c)
    into: str | None  # y = await g(x): the variable that receives g's value
    line: int

    def __str__(self) -> str:
        what = f"until({self.cond})" if self.cond is not None else str(self.call)
        return f"{self.into} = await {what}" if self.into else f"await {what}"


@dataclass(frozen=True)
class Yield:
    """`yield e` in a `gen fn`: e handed to the loop that runs the generator (generators.py)."""

    value: Expr
    line: int

    def __str__(self) -> str:
        return f"yield {self.value}"


@dataclass(frozen=True)
class GenFor:
    """`for (x in range(0, n)) { ... }`: replaced by a copy of the generator's body, the loop's
    body at each of its yields (generators.py). Nothing after the parse sees it."""

    var: str
    call: FnCall
    body: tuple[Stmt, ...]
    expects: tuple[Expect, ...]
    line: int

    def __str__(self) -> str:
        return f"for ({self.var} in {self.call})"


@dataclass(frozen=True)
class Break:
    """Leaves the innermost loop (a jump after it)."""

    line: int

    def __str__(self) -> str:
        return "break"


@dataclass(frozen=True)
class Continue:
    """Next iteration of the innermost loop (a jump to its test, or to its step)."""

    line: int

    def __str__(self) -> str:
        return "continue"


@dataclass(frozen=True)
class BranchProfile:
    """Declared behaviour of a branch: `taken` probability (random) or a repeating `pattern` ("TTN")."""

    taken: float | None = None
    pattern: str | None = None
    expects: tuple[Expect, ...] = ()  # @branch(mispredict_rate <= 0.02): contracts on the branch
    bounds: bool = False  # a bounds check (slices.py): never taken while the indices stay in bounds
    measured: bool = False  # `taken` counted by cpu-lang pgo (pgo.py): only where the data do not decide

    def __str__(self) -> str:
        if self.measured:
            return f"pgo : {self.taken:.0%}"
        return f'pattern = "{self.pattern}"' if self.pattern else f"taken = {self.taken:.0%}"

    @property
    def declared(self) -> bool:
        """A behaviour is declared (taken or pattern), not only contracts."""
        return (self.taken is not None or self.pattern is not None) and not self.measured


@dataclass(frozen=True)
class Label:
    name: str
    line: int


@dataclass(frozen=True)
class BoundsMode:
    """Start (`check`, `off`) or `end` of a bounds(...) { } block, or @bounds(check) at the top of
    a function: whether a[i] on a slice is compared to a.len first. Consumed by slices.py."""

    mode: str
    line: int

    def __str__(self) -> str:
        return f"bounds({self.mode})"


@dataclass(frozen=True)
class OptPass:
    """`sroa(it)`, `inline(next, depth <= 3)`, `try(licm)`: a pass named in @opt(...), opt.py."""

    name: str
    args: tuple[Name | OptPass, ...] = ()  # names: renamed with the variables of a copied body
    limits: tuple[tuple[str, str, int], ...] = ()  # (depth, <=, 3)
    contracts: tuple[Expect, ...] = ()  # require(cycles_per_iter <= 2.5), optrequire.py
    made: str = ""  # already done, and what it did: flatten(g) of a generator (generators.py)

    def __str__(self) -> str:
        inside = [*(str(a) for a in self.args), *(f"{n} {op} {v}" for n, op, v in self.limits)]
        inside += [str(c) for c in self.contracts]
        return f"{self.name}({', '.join(inside)})" if inside else self.name


@dataclass(frozen=True)
class Limit:
    """`code_bytes <= +10%`, `statements <= 400`: a limit of @opt_budget(...), optrequire.py."""

    name: str
    op: str
    value: int
    relative: bool
    line: int

    def __str__(self) -> str:
        return f"{self.name} {self.op} " + (f"+{self.value}%" if self.relative else str(self.value))


@dataclass(frozen=True)
class OptMode:
    """`@opt(...)` on a function or a loop, `opt(...) { }`: from here to the matching end (or to the
    end of the function) these passes run, in this order. No passes: the end. Consumed by opt.py."""

    passes: tuple[OptPass, ...]
    line: int

    def __str__(self) -> str:
        return f"opt({', '.join(map(str, self.passes))})"


@dataclass(frozen=True)
class OverflowMode:
    """`@overflow(check)` on a function, `overflow(check) { ... }` around statements: from here
    each integer + - * jumps to a trap when it overflows (jo / jc, b.vs / b.hs / b.lo). `mode`:
    "check" or "wrap" (entered), "end" (back to the enclosing mode, at the end of a block)."""

    mode: str
    line: int


@dataclass(frozen=True)
class Goto:
    """`goto (op) [h_add, h_mul, h_halt]`: an indirect jump through a table of labels of the
    function (gcc's `goto *table[op]`). An index outside the table goes on after the goto."""

    value: Expr
    labels: tuple[str, ...]
    line: int
    table: str | None = None  # `goto (op) H`: the labels of `labels H = [...]` (parser.py)
    base: str | None = None  # `labels H = [...] else d`: H holds the address of the shared table
    default: str | None = None  # ... and d, where an index past the table goes


@dataclass(frozen=True)
class LabelTable:
    """`labels H = [a, b, c]`: a list of labels named once, for `goto (op) H` (removed by the parser)."""

    name: str
    labels: tuple[str, ...]
    line: int
    default: str | None = None  # `else d`: one table for every goto, H its address, d past the labels


MAX_TABLE = 4096  # entries of a jump table at most


def masked_entries(value: Expr) -> int | None:
    """`match (x & m)` / `goto (x & m)`, m = 2^n - 1: the value is below 2^n by construction, so a
    table of 2^n entries (the missing ones go to the default) needs no bound check (no cmp + ja,
    LuaJIT's dispatch). None for any other value."""
    if isinstance(value, BinOp) and value.op == "&" and isinstance(value.rhs, Imm):
        m = value.rhs.value
        if m > 0 and m & (m + 1) == 0 and m < MAX_TABLE:
            return m + 1
    return None


def table_symbol(function: str, table: str) -> str:
    """The shared table of `labels H = [...] else d` in `function` (absolute addresses)."""
    return f".L{function}_labels_{table}"


@dataclass(frozen=True)
class If:
    cond: CondExpr
    then: tuple[Stmt, ...]
    orelse: tuple[Stmt, ...]
    profile: BranchProfile | None
    line: int
    expects: tuple[Expect, ...] = ()  # @expect(mispredict_rate <= 0.02) before the if
    cold: bool = False  # @cold: `then` is rare, placed after the function's code
    comptime: bool = False  # `comptime if`: decided at compile time (comptime.decide), one branch kept
    refusal: str | None = None  # `comptime assert(cond, "message")`: a comptime if, empty; false, an error
    block: bool = False  # a block of its own made by the compiler (scope, sstack, comptime if): no test


@dataclass(frozen=True)
class Arm:
    """`1, 2 => { ... }` in a match; `else => { ... }`: no values."""

    values: tuple[Expr, ...]
    body: tuple[Stmt, ...]
    line: int
    runs: float | None = None  # its runs per call, from X.profile (pgo.py): the compares, most run first
    cold: bool = False  # (almost) never run (pgo.py): placed after the function, like a @cold block


@dataclass(frozen=True)
class Match:
    """`match (op) { 0 => { ... } 1, 2 => { ... } else => { ... } }`: one arm runs, no fall-through.
    Dense values: a jump table and one indirect jump; sparse ones: a chain of cmp / je."""

    value: Expr
    arms: tuple[Arm, ...]
    line: int
    # on an enum (or a union's tag), filled by enums.py before the constants are folded:
    enum: str | None = None  # its name, for the annotation and the messages
    total: int = 0  # number of variants
    missing: tuple[str, ...] = ()  # variants no arm names
    misuse: tuple[tuple[int, str], ...] = ()  # an arm reading another variant of a union: (line, message)
    # `match lower(tree) (op)`: the dispatch chosen, LOWERINGS; None: by the values (dense: a table).
    # Before planning.py, the name written (a comptime choice or one of LOWERINGS)
    lower: str | None = None
    assume: bool = False  # `match assume (op)`: op is one of the arms' values; no bound tested (#264)


@dataclass(frozen=True)
class Distribution:
    """Contents of a buffer: uniform(lo, hi), sorted(lo, hi), const(v), ramp(start, step)."""

    kind: str
    args: tuple[int, ...]
    symbol: str | None = None  # kind "global": `@data(code = PROG)`, the parameter points to PROG

    def __str__(self) -> str:
        if self.symbol is not None:
            return self.symbol
        return f"{self.kind}({', '.join(map(str, self.args))})"


@dataclass(frozen=True)
class ComptimeFor:
    var: str
    lo: Expr  # constant expressions (comptime.constant)
    hi: Expr
    body: tuple[Stmt, ...]
    line: int
    step: Expr = Imm(1)
    others: tuple[str, ...] = ()  # `(i, j) in [(0, 1), (2, 3)]`: j
    items: tuple[tuple[Expr, ...], ...] = ()  # over a list, lo and hi unused: a value per name
    of: str | None = None  # `f in fields(P)`: P, lo and hi unused (fieldloops.py)


@dataclass(frozen=True)
class ComptimeLet:
    name: str
    # a str: a name, a planning choice (`comptime D = tree`, planning.py) or a constant; an
    # expression (`8 * size_of(T)`): its value, as soon as it is known (comptime.settle)
    value: int | str | Expr
    line: int
    kind: str | None = None  # `comptime K: f32 = 2.5`, `comptime B: bool = U > 2`


@dataclass(frozen=True)
class Iter:
    """`x in a`, `(x, y) in zip(a, b)`, `(&o, x) in zip(c, a)`, `(i, x) in enumerate(a)`: what a
    `for` or a reduction runs over, unfolded into an index loop before anything else (slices.py)."""

    kind: str  # each, zip, zip_shortest, enumerate, rev, chunks
    seqs: tuple[str, ...]  # the slices
    binds: tuple[tuple[str, bool], ...]  # (name, is a place: &o)
    when: BinOp | None = None  # `if x > 0`: a comparison, the filter (a mask in a reduction)
    k: int = 0  # chunks<k>: the elements per vector

    def __str__(self) -> str:
        names = [("&" if place else "") + n for n, place in self.binds]
        bind = names[0] if len(names) == 1 else f"({', '.join(names)})"
        size = f"<{self.k}>" if self.kind == "chunks" else ""
        src = self.seqs[0] if self.kind == "each" else f"{self.kind}{size}({', '.join(self.seqs)})"
        return f"{bind} in {src}" + (f" if {self.when}" if self.when is not None else "")


@dataclass(frozen=True)
class Reduction:
    """`s = sum(i in 0..n, unroll = 4) expr` (or max, min): the loop is generated (comptime.py)."""

    target: str
    var: str
    lo: Operand
    hi: Operand
    options: tuple[tuple[str, int | str], ...]
    body: Expr
    line: int
    expects: tuple[Expect, ...] = ()
    kind: str = "sum"  # sum, max, min, count
    source: Iter | None = None  # sum(x in a) x: over an iterator (var, lo, hi unused until slices.py)

    def __str__(self) -> str:
        opts = "".join(f", {k} = {v}" for k, v in self.options)
        return f"{self.target} = {self.kind}({self.var} in {self.lo}..{self.hi}{opts}) {self.body}"


@dataclass(frozen=True)
class ForEach:
    """`for i in 0..n, unroll = 2 { c[i] = a[i] * b[i] }`: element-wise, the loop is generated."""

    var: str
    lo: Operand
    hi: Operand
    options: tuple[tuple[str, int | str], ...]
    body: tuple[Stmt, ...]
    line: int
    expects: tuple[Expect, ...] = ()
    source: Iter | None = None  # for x in a { }: over an iterator (var, lo, hi unused until slices.py)
    may_be_empty: bool = False  # from an iterator: hi - lo may be 0 (an empty slice), the loop guarded (#666)

    def __str__(self) -> str:
        opts = "".join(f", {k} = {v}" for k, v in self.options)
        return f"for {self.var} in {self.lo}..{self.hi}{opts}"


@dataclass(frozen=True)
class CallStmt:
    """`f(a, n)` alone on its line: the result, if any, is ignored."""

    call: FnCall
    line: int

    def __str__(self) -> str:
        return str(self.call)


@dataclass(frozen=True)
class Return:
    """`return expr` (or `return` in a function without result): value in rax / xmm0, then ret."""

    value: Expr | None
    line: int

    def __str__(self) -> str:
        return "return" if self.value is None else f"return {self.value}"


@dataclass(frozen=True)
class Scope:
    """`scope { ... }`: every thread spawned inside is joined at each exit of the block (#190).
    Rewritten by threads.py, before the defers: no other pass sees it."""

    body: tuple[Stmt, ...]
    line: int
    end: int
    expects: tuple[Expect, ...] = ()  # @expect(transfers_per_msg <= 0.2, per = n) before it (#596)

    def __str__(self) -> str:
        return "scope"


@dataclass(frozen=True)
class SStack:
    """`sstack { ... }`: the top of the thread's second stack marked at the entry, taken back at
    each exit of the block (#370). Rewritten by sstacks.py into a mark and a defer, before the
    defers: no other pass sees it."""

    body: tuple[Stmt, ...]
    line: int
    end: int

    def __str__(self) -> str:
        return "sstack"


@dataclass(frozen=True)
class Spawn:
    """`spawn(stack = 65536) f(a, &x)`: f runs in a thread of its own, joined at the end of the
    enclosing scope (threads.py)."""

    call: FnCall
    options: tuple[tuple[str, Expr], ...]
    line: int

    def __str__(self) -> str:
        shown = ", ".join(f"{k} = {v}" for k, v in self.options)
        return f"spawn({shown}) {self.call}"


@dataclass(frozen=True)
class Parallel:
    """`parallel(threads = 8, split = dynamic(4096), id = t) for (...) { }`: the loop cut between
    threads (#201); `parallel(threads = 4) for (&o, x) in zip(c, a) { }`, `for i in lo..hi { }`:
    each thread on its own sub-slices (#91). Rewritten by parallel.py into a scope and spawns,
    before threads.py."""

    options: tuple[tuple[str, Expr], ...]
    loop: For | ForEach
    line: int

    def __str__(self) -> str:
        shown = ", ".join(f"{k} = {v}" for k, v in self.options)
        return f"parallel({shown}) for"


@dataclass(frozen=True)
class SpawnSite:
    """A spawn, once threads.py wrote it as calls: what stacks.check needs."""

    line: int
    function: str
    stack: Expr
    source: str | None = None
    pin: str | None = None  # pin = pcore(...) / ecore(...): "pcore", "ecore" (#191) ; pin = auto: "auto" (#205)
    caller: str | None = None  # the function the spawn is in: its pin = auto threads are placed together


@dataclass(frozen=True)
class Defer:
    """`defer { ... }`, `defer f(x)`: the body runs at each exit of the enclosing block, the last
    deferred first. Copied before each exit by defer.py, before anything else sees it."""

    body: tuple[Stmt, ...]
    line: int

    def __str__(self) -> str:
        return "defer"


@dataclass(frozen=True)
class Assert:
    """`assert(s == 10)`, `assert(sum_u64(t, 4) == 10)` in a `test` block: the test fails (at
    this line) if the comparison is false (`assert(ok)`: if ok is 0)."""

    value: Expr
    line: int


type Stmt = (
    VarDecl
    | Instr
    | Assign
    | Label
    | Loop
    | If
    | ComptimeFor
    | ComptimeLet
    | Reduction
    | ForEach
    | CallStmt
    | Return
    | While
    | For
    | Break
    | Continue
    | Yield
    | Await
    | GenFor
    | Assert
    | Match
    | Goto
    | LabelTable
    | Vectorized
    | OverflowMode
    | OptMode
    | BoundsMode
    | Defer
    | Scope
    | SStack
    | Spawn
)


@dataclass(frozen=True)
class Param:
    """`p: rdi` (a register) or `p: ptr` / `n: i64` (a type: the System V ABI picks the register)."""

    name: str
    kind: str
    line: int
    pin: str | None = None
    align: int | None = None  # `a: ptr<f32> align 32`: hypothesis on the address, checked against @data
    noalias: bool = False  # `dst: ptr<f32> noalias`: no other parameter reaches its memory
    copy: bool = False  # `v: Big copy`: a struct the callee writes, copied at its entry on purpose
    check: bool = False  # `i: index<0..64> check`: an unproven argument is tested at the call (ranged.py)
    # `p: ptr<Sample> layout(L)`: aos (as written) or soa (a pointer per field), planning.py; before
    # it, the name written (a comptime choice, or aos / soa)
    layout: str | None = None
    generic: bool = False  # `comptime T: type`: a type given at the call, `sum(f32, a, n)` (generics.py)
    mut: bool = False  # `dst: mut ptr<f32>`: an exclusive borrow for the call (borrows.py): noalias, deduced
    length: str | None = None  # `a: slice<f32, n>`: its length is the parameter n, or a constant (refine.py)
    where: tuple[Cond, ...] = ()  # `i: { i < n }`: comparisons each call proves (refine.py)


@dataclass(frozen=True)
class Function:
    name: str
    params: tuple[Param, ...]
    body: tuple[Stmt, ...]
    line: int
    data: tuple[tuple[str, int], ...] = ()  # @data(n = 4096): parameter values for the simulation
    contents: tuple[tuple[str, Distribution], ...] = ()  # @data(a = uniform(0, 255)): buffer contents
    ret: str | None = None  # `-> f32`: type of the result (None: no result)
    extern: bool = False  # `extern fn puts(s: ptr<u8>) -> i32`: defined elsewhere (libc), no body
    variadic: bool = False  # `extern fn printf(f: ptr<u8>, ...) -> i32`
    module: str | None = None  # `import std.mem`: the module it comes from (None: this file)
    source: str | None = None  # ... and its file, for the diagnostics
    expects: tuple[Expect, ...] = ()  # @expect(in_register(pc)) before fn: checked at compile time
    hot: tuple[str, ...] = ()  # @hot(pc, op): never evicted, callee-saved registers first (checked)
    only: tuple[str, ...] = ()  # `fn f() for x86_64`: a variant, for these targets or cores (variants.py)
    scaled: tuple[str, tuple[int, ...]] | None = None  # @data(t = scaling(1, 2, 4, 8)) (#203, scaling.py)
    # the contracts written before its scopes (#596): (the scope's last line, the contract), threads.py
    scopes: tuple[tuple[int, Expect], ...] = ()
    inline: bool = False  # @inline: its calls are replaced by a copy of its body (inline.py)
    align_loops: int | None = None  # @align_loops(32): its loops start on that boundary (16 by default)
    same_as: str | None = None  # @same_as(dot_ref): its cost must be that of dot_ref (equivalence.py)
    sites: tuple[tuple[int, str, str], ...] = ()  # bounds(check): (line, a[i], rule or why kept), slices.py
    ret_where: tuple[Cond, ...] = ()  # `-> r: { r < a.len }`: each return proves it, each call knows it (refine.py)
    ret_name: str | None = None  # r
    ranges: tuple[tuple[str, int, int], ...] = ()  # (k, lo, hi): k an index<lo..hi>, now a u64 (ranged.py)
    instance: str | None = None  # `sum(T = f32)`: the generic and the types it is an instance of (generics.py)
    closure: bool = False  # `|x| [k] x * k` (generics.py): only copied by inline.py, then dropped
    fused: tuple[str, ...] = ()  # `for (x in range(0, n)) : fusionné, ...`: shown in the assembly
    generator: bool = False  # `gen fn`: its body runs only inside a `for (x in g(...))` (generators.py)
    asynchronous: bool = False  # `async fn`: run by poll(&t), a state machine with a frame (asyncs.py)
    comptime: bool = False  # @comptime: the compiler may run it, where a constant is expected (evaluate.py)
    entry: bool = False  # @entry: the kernel jumps here (argc, argv on the stack), never returns (#272)
    base_only: bool = False  # an instance no call names, the base of a schedule: dropped once it is made
    own: bool = False  # a schedule written in this file, even of an imported function: always compiled
    counts: tuple[float, ...] = ()  # runs of each block per call, from X.profile (pgo.py, #550)
    unsafe: bool = False  # @unsafe fn: its raw pointer operations are written on purpose (unsafes.py, #696)
    trusted: str | None = None  # @trusted("why"): its raw pointer operations admitted for that reason
    unsafe_blocks: tuple[tuple[int, int], ...] = ()  # unsafe { ... }: (first line, last line) of each block
    raw: tuple[tuple[int, str, bool], ...] = ()  # (line, p[i], inside unsafe): its raw pointer operations
    safety: bool = False  # @safety(ptr) in its file: its raw pointer operations outside unsafe are warnings


@dataclass(frozen=True)
class Schedule:
    """`schedule dot8 = dot(U = 8)`: dot with other values for its leading comptime constants."""

    name: str
    function: str
    args: tuple[tuple[str, int | str | float], ...]  # a str: a planning choice (`D = tree`)
    expects: tuple[Expect, ...]
    line: int
    only: tuple[str, ...] = ()  # `schedule ... for golden_cove`: a variant (variants.py)
    module: str | None = field(default=None, compare=False)  # the module it comes from (None: this file)


@dataclass(frozen=True)
class Test:
    """`test "somme de 4 éléments" { ... assert(s == 10) ... }`: compiled into a function,
    run on the machine by `cpu-lang test`; ignored otherwise."""

    name: str
    body: tuple[Stmt, ...]
    line: int


@dataclass
@dataclass(frozen=True)
class Global:
    """`const N = 64` (a compile-time constant), `const T: [u8; 4] = [1, 2, 3, 4]` and
    `const MSG = "salut"` (.rodata), `global hits: u64 = 0`, `global buf: [f32; 256]` (.data, .bss)."""

    name: str
    kind: str  # element type
    count: int | None  # None: a scalar
    values: tuple[int | float, ...]  # empty: zeros
    const: bool
    line: int
    text: str | None = None  # a string (bytes then a 0)
    size: str | None = None  # `[u8; N * 2]`: the expression giving count, computed by comptime
    align: int | None = None  # `align 64`: address multiple of 64 (default: see exprs.global_alignment)
    module: str | None = field(default=None, compare=False)  # `import std.mem`: where it comes from (None: this file)
    tls: bool = False  # `tls var x: u64`: one per thread, in .tbss (#192)
    guarded_by: str | None = None  # `guarded_by(m[0])`: named only under lock(m[0]) (guards.py, #87)
    sharing: str = "local"  # `shared global`: atomics only; `frozen global`: read only in threads (sharing.py, #89)

    @property
    def symbol(self) -> bool:
        """Lives in memory (everything but an integer `const` scalar, which is substituted)."""
        return not (self.const and self.count is None and self.kind not in ("f32", "f64"))


@dataclass(frozen=True)
class Struct:
    """`struct P { x: f32, y: f32, id: u32 }`: fields laid out like C (each aligned on its size)."""

    name: str
    fields: tuple[tuple[str, str], ...]  # (name, type)
    line: int
    expects: tuple[Expect, ...] = ()  # @expect(padding == 0): layout contracts
    union: bool = False  # `union V { A: i64, B: f64 }`: fields[0] is the tag, the others share one place
    params: tuple[str, ...] = ()  # `union Option(comptime T: type)`: generic, never laid out (generics.py)
    numbers: tuple[tuple[str, str], ...] = ()  # those of `params` that are values: `comptime N: u64` -> (N, u64)
    instance: str | None = None  # `Option<u64>`: the generic union this one is an instance of
    frame: tuple[str, tuple[tuple[str, str], ...]] | None = None  # a generator's frame: title, (field, why)
    niche: tuple[str, int] | None = None  # Option<ptr<T>>: no tag; (None, 0): the empty variant is a value (enums.py)


@dataclass(frozen=True)
class Distinct:
    """`type Meters = distinct f64`: a type of its own, with the bits and the instructions of
    `base`; mixed with another type only through a written conversion, Meters(x) or f64(m)."""

    name: str
    base: str
    line: int


@dataclass(frozen=True)
class Enum:
    """`enum Op { Add, Sub, Mul = 7 }` (`enum Op: u8 { ... }`): the constants Op.Add... and the
    type Op, an integer of `base`. A union's tag is one too (type `V#tag`, constants V.A...)."""

    name: str  # the type name
    base: str  # u64 by default
    variants: tuple[tuple[str, int], ...]
    line: int
    prefix: str = ""  # of the constants (the name by default; the union's name for a tag)
    shown: str = ""  # in messages (the name by default; `union V` for a tag)

    @property
    def constants(self) -> str:
        return self.prefix or self.name

    @property
    def display(self) -> str:
        return self.shown or self.name


@dataclass(frozen=True)
class Method:
    """`fn area(p: ptr<Self>, i: u64) -> f64` in an interface: a signature, Self the implementing type."""

    name: str
    params: tuple[Param, ...]
    ret: str | None
    line: int


@dataclass(frozen=True)
class Interface:
    """`interface Shape { fn area(p: ptr<Self>, i: u64) -> f64 }`: what `comptime T: Shape` may call,
    `T.area(p, i)`, resolved at compile time (generics.py)."""

    name: str
    methods: tuple[Method, ...]
    line: int
    params: tuple[str, ...] = ()  # `interface Iterator(comptime T: type)`, named `Iterator<u64>`


@dataclass(frozen=True)
class Impl:
    """`impl Shape for Circle { fn area(...) { ... } }`: the methods of Circle, as Circle__area."""

    interface: str
    type: str
    functions: tuple[Function, ...]
    line: int
    params: tuple[Param, ...] = ()  # `impl(comptime T: type) Iterator<T> for Vec<T>`


@dataclass(frozen=True)
class Applied:
    """A pass of @opt(...) in the report of `asm --passes`: where, what it did, or why not (`try`)."""

    function: str
    line: int
    what: str
    done: bool
    effect: str
    after: tuple[Stmt, ...]  # the scope once the pass has run
    cost: tuple[float, float] | None = None  # require(cycles_per_iter): with the passes, without them
    proof: str = ""  # --validate: proved, or why it was not checked (optproof.py)
    seconds: float = 0.0  # to run it: in the report only, never a condition


@dataclass
class Module:
    functions: list[Function] = field(default_factory=list)
    schedules: list[Schedule] = field(default_factory=list)
    target: str | None = None
    uarch: str | None = None
    globals: list[Global] = field(default_factory=list)
    structs: list[Struct] = field(default_factory=list)
    enums: list[Enum] = field(default_factory=list)
    externs: list[Function] = field(default_factory=list)
    imports: list[tuple[str, int, str | None]] = field(default_factory=list)  # (module, line, alias)
    tests: list[Test] = field(default_factory=list)  # `test "nom" { ... }`: run by `cpu-lang test`
    distincts: list[Distinct] = field(default_factory=list)  # `type Meters = distinct f64` (distinct.py)
    interfaces: list[Interface] = field(default_factory=list)  # `interface Shape { ... }` (generics.py)
    impls: list[Impl] = field(default_factory=list)  # `impl Shape for Circle { ... }` (generics.py)
    generic_uses: list[tuple[str, int]] = field(default_factory=list)  # Option<u64>: (Option, line), generics.py
    budget: tuple[Limit, ...] = ()  # @opt_budget(...): what the passes of the module may add
    applied: tuple[Applied, ...] = ()  # what the passes of @opt(...) did (opt.py)
    spawns: tuple[SpawnSite, ...] = ()  # spawn(stack = N) f(...): checked against f's stack (stacks.py)
    path: str | None = None  # the file it was read from, when known: its X.profile (pgo.py)

    def signatures(self) -> dict[str, Function]:
        """What a call may name: the functions, the externs, and the schedules, each with the
        signature of the function it comes from (it becomes one itself in comptime.expand)."""
        found = {f.name: f for f in (*self.functions, *self.externs)}
        for sc in self.schedules:
            if (base := found.get(sc.function)) is not None:
                found.setdefault(sc.name, replace(base, name=sc.name))
        return found


def misplaced_atomic(stmt: object) -> str | None:
    """Why an atomic operation is where it cannot be (inside an expression, a condition), if it is:
    it is a statement of its own, `x = atomic_add(c[i], 1)`, `ok = cas(...)`, or without result."""
    match stmt:
        case Assign(_, _, Atomic(_, args)):
            parts: list[object] = [stmt.target, *args]
        case Assign() | VarDecl() | Return() | CallStmt():
            parts = [stmt]
        case If(cond=c) | Loop(cond=c) | Match(value=c) | Goto(value=c):
            parts = [c]
        case _:
            return None
    while parts:
        node = parts.pop()
        if isinstance(node, Atomic):
            return f"'{node}' s'écrit seul sur sa ligne : `x = {node}`, ou sans résultat"
        if isinstance(node, (tuple, list)):
            parts.extend(node)
        elif dataclasses.is_dataclass(node) and not isinstance(node, type):
            parts.extend(getattr(node, fl.name) for fl in dataclasses.fields(node))
    return None
