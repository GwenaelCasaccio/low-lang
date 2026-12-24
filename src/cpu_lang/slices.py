"""Slices `slice<T>`, rewritten into (pointer, length) pairs before anything else.

A slice is two values and nothing more: `a: slice<f32>` is the two parameters `a_ptr: ptr<f32>`
and `a_len: u64`, in two consecutive registers (rdi:rsi, x0:x1): the platform's C ABI for a
`struct { float *ptr; size_t len; }`, so an `extern fn` taking one is called as C expects.

- `a.ptr`, `a.len`: the two variables (`a.len` read-only); `a[i]` is `a_ptr[i]`, unchecked.
- `a[lo..hi]`, `a[lo..]`, `a[..hi]`, `a[..]`: `&a_ptr[lo]` and `hi - lo`; on a `ptr<T>` the end
  is required, on an array `[T; N]` (local or global) it defaults to N.
- `slice(p, n)`, a string literal (its length is a constant).
- a slice result is the pair (`-> (ptr<T>, u64)`: rax:rdx); `var s: slice<T> = f(x)` receives it.
- a local slice that is never reassigned and whose length is a constant keeps no length
  variable: `s.len` is that constant everywhere (the loop knows its trip count).
- `@data(a.len = 1024)`, `@data(a = uniform(0, 9))`, `@data(a.offset = 4)`: the pair's parts.
- a call may still give a slice as its two parts, `f(p, n)` for `f(a: slice<u8>)`, when the
  number of arguments says so: the same registers, so a function moved to slices keeps its
  callers (std.str).

In memory, a slice is the struct `{ ptr, len }`, 16 bytes: a field of a struct, the variant of a
union (`Result<slice<u8>, Fail>`). `s = p[i].name` reads the two words, `p[i].name = s` writes
them, `p[i].name.len` is one of them. `Option<slice<T>>` in registers is a slice, whose address is
0 for None (regunions.py).

No conversion is implicit: a slice where a pointer is expected (or the reverse) is an error.

`@bounds(check)` on a function, `bounds(check) { }` / `bounds(off) { }` on a block: each `a[i]`
is first compared to `a.len`, `@cold if (i >= a.len) { ud2 }` (cmp + jae, macro-fused, to a
trap after the function's code; brk on aarch64). Under `cpu-lang test` the trap is a call to
the harness's `cl_bounds(line, i, a.len)`, which says where and with what. The branch is
declared never taken (BranchProfile.bounds): the metric `checks_per_iter` counts them.
A sub-slice `a[lo..hi]` of a slice or an array is checked too: `hi <= a.len`, then `lo <= hi`
(an hi that wrapped is below lo), each proven or tested (#696).
"""

from __future__ import annotations

import contextlib
import re
import typing
from dataclasses import dataclass, field, replace
from typing import Any

from cpu_lang import iterators, refine
from cpu_lang import syntax as s

U64 = "u64"
U64_MAX = (1 << 64) - 1
LEN_MAX = (1 << 62) - 1  # a slice describes memory: its length (elements of 1 byte at least) stays below 2^62
_SLICE = re.compile(r"slice<(.+)>")
_ARRAY = re.compile(r"\[(\w+);\s*(\w+)\]")
_VECTOR = re.compile(r"[iuf](?:8|16|32|64)x(\d+)")


class SliceError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def elem(kind: str | None) -> str | None:
    m = _SLICE.fullmatch(kind or "")
    return m.group(1) if m else None


def ptr_name(name: str) -> str:
    return f"{name}_ptr"


def len_name(name: str) -> str:
    return f"{name}_len"


def split(name: str) -> tuple[str, str]:
    """`a.len` -> (a, len), `a` -> (a, ''): a itself may hold dots (`words.1.a`, a fused generator)."""
    base, dot, part = name.rpartition(".")
    return (base, part) if dot and part in ("ptr", "len") else (name, "")


def rewrite(module: s.Module) -> s.Module:
    """Every slice of the module as its two parts. Raises SliceError (the first error found)."""
    sigs = module.signatures()
    if not _uses_slices(module):
        return module
    structs = {st.name: dict(st.fields) for st in module.structs}
    arrays = {g.name: (g.kind, g.count if g.count is not None else g.size) for g in module.globals if g.count or g.size}
    arrays[iterators.PERMUTATIONS] = ("i32", 2048)
    for f in module.externs:  # its preconditions are proven by its callers here, as any (#696)
        if f.ret_where and f.ret is not None and f.ret.startswith("ptr<") and sized(f) is None:
            what = f"{f.name} -> {f.ret_name}: {{ {' && '.join(map(str, f.ret_where))} }}"
            raise SliceError(f"{what} : sur un pointeur, seulement {f.ret_name}.len == n, ses éléments", f.line)
        if f.ret_where and f.ret is not None and not f.ret.startswith("ptr<") and f.ret not in refine.UNSIGNED:
            what = f"{f.name} -> {f.ret_name}: {{ {' && '.join(map(str, f.ret_where))} }}"
            raise SliceError(f"{what} : un raffinement porte sur un entier non signé, pas {f.ret}", f.line)
    functions = [_Fn(f, sigs, arrays, structs).function() for f in module.functions]
    externs = [replace(f, params=_params(f), ret=_ret(f)) for f in module.externs]
    tests = [replace(t, body=_Fn(_as_function(t), sigs, arrays, structs).body()) for t in module.tests]
    globals_ = list(module.globals)
    table = iterators.PERMUTATIONS
    used = any(isinstance(n, s.Index) and n.base == table for n in _nodes(functions))
    if used and all(g.name != table for g in globals_):  # compact(..., via = permute): 8 KiB of .rodata
        globals_.append(s.Global(table, "i32", 2048, iterators.permutation_table(), True, 0, align=32))
    return replace(
        module, functions=functions, externs=externs, tests=tests, globals=globals_, structs=_laid_out(module.structs)
    )


def in_memory(e: str) -> str:
    """The struct a slice of `e` is in memory: slice__u8."""
    return "slice__" + re.sub(r"\W+", "_", e).strip("_")


def _laid_out(structs: list[s.Struct]) -> list[s.Struct]:
    """The fields that are slices, as structs { ptr, len }, declared once per element type."""
    made: dict[str, s.Struct] = {}
    out: list[s.Struct] = []
    for st in structs:
        fields_: list[tuple[str, str]] = []
        for name, kind in st.fields:
            if (e := elem(kind)) is None or st.params:
                fields_.append((name, kind))
                continue
            parts = (("ptr", f"ptr<{e}>"), ("len", U64))
            made.setdefault(in_memory(e), s.Struct(in_memory(e), parts, st.line, instance=kind))
            fields_.append((name, in_memory(e)))
        out.append(replace(st, fields=tuple(fields_)))
    return [*made.values(), *out]


def sized(f: s.Function) -> s.Expr | None:
    """`-> r: ptr<T> { r.len == n }` (#696): the number of elements its result points to, admitted
    under @trusted (unsafes.py gives it to the caller's pointer as its origin)."""
    if f.ret is None or not f.ret.startswith("ptr<") or f.ret_name is None:
        return None
    match f.ret_where:
        case (s.Cond(s.Name(r), "==", size),) if r == f"{f.ret_name}.len":
            return size
    return None


def contracted(p: s.Param) -> s.Expr | None:
    """`p: ptr<T> { p.len >= n }` (#696): the number of elements p points to at least, proven by each
    caller (a pointer of known origin), known in the function (unsafes.py gives p its origin)."""
    if not p.kind.removeprefix("mut ").startswith("ptr<") or len(p.where) != 1:
        return None
    match p.where[0]:
        case s.Cond(s.Name(x), ">=", n) if x == f"{p.name}.len":
            return n
        case s.Cond(n, "<=", s.Name(x)) if x == f"{p.name}.len":
            return n
    return None


def _uses_slices(module: s.Module) -> bool:
    for f in [*module.functions, *module.externs]:
        if elem(f.ret) or f.ret_where or any(elem(p.kind) or p.where for p in f.params):
            return True
    if any(elem(kind) for st in module.structs if not st.params for _, kind in st.fields):
        return True
    return any(
        isinstance(n, (s.Range, s.BoundsMode))
        or (isinstance(n, s.VarDecl) and (elem(n.kind) or n.where))
        or (isinstance(n, (s.ForEach, s.Reduction)) and n.source is not None)
        for n in _nodes(module)
    )


def _as_function(t: s.Test) -> s.Function:
    return s.Function(f"test {t.name}", (), t.body, t.line)


def _params(f: s.Function) -> tuple[s.Param, ...]:
    out: list[s.Param] = []
    for p in f.params:
        e = elem(p.kind)
        if e is None:
            out.append(p)
            continue
        if p.pin is not None:
            msg = f"{p.name}: {p.kind} in {p.pin} : une tranche occupe deux registres, l'ABI les choisit"
            raise SliceError(msg, p.line)
        if p.length is not None:  # slice<T, n>: its length is n, the pointer passes alone (refine.py)
            out.append(replace(p, name=ptr_name(p.name), kind=f"ptr<{e}>", length=None))
            continue
        out += [
            replace(p, name=ptr_name(p.name), kind=f"ptr<{e}>"),
            s.Param(len_name(p.name), U64, p.line),
        ]
    return tuple(out)


def _ret(f: s.Function) -> str | None:
    e = elem(f.ret)
    return f"(ptr<{e}>, {U64})" if e is not None else f.ret


def _data(f: s.Function, names: set[str]) -> tuple[Any, Any]:
    lengths = {p.name: p.length for p in f.params if p.length is not None}

    def key(k: str) -> str:
        base, _, part = k.partition(".")
        if base not in names:
            return k
        if part == "len":
            return lengths.get(base) or len_name(base)
        return ptr_name(base) + (f".{part}" if part else "")

    data = tuple((key(k), v) for k, v in f.data)
    contents = tuple((key(k), replace(d, symbol=key(d.symbol)) if d.symbol in names else d) for k, d in f.contents)
    return data, contents


@dataclass
class _Hoisting:
    """A while / for whose body runs each of its statements on every turn (no jump): the tests
    of the obligations of those statements whose sides it never writes go before it (#676)."""

    loop: s.While | s.For
    top: set[int]  # id of the statements of the body itself
    tests: list[s.Stmt] = field(default_factory=list)

    def invariant(self, name: str) -> bool:
        step = (self.loop.step,) if isinstance(self.loop, s.For) else ()
        return not _writes((*self.loop.body, *step), split(name)[0])


@dataclass
class _Fn:
    f: s.Function
    sigs: dict[str, s.Function]
    arrays: dict[str, tuple[str, int | str | None]]
    structs: dict[str, dict[str, str]]
    slices: dict[str, str] = field(default_factory=dict)  # name -> element type
    kinds: dict[str, str] = field(default_factory=dict)  # every declared name -> its type
    constant: dict[str, s.Expr] = field(default_factory=dict)  # local slice -> its constant length
    modes: list[str] = field(default_factory=lambda: ["off"])  # bounds(...): the innermost last
    proven: dict[int, str] = field(default_factory=dict)  # id(a[i]) -> the rule that removes its check
    kept: dict[int, str] = field(default_factory=dict)  # id(a[i]) -> why its check stays
    sites: list[tuple[int, str, str]] = field(default_factory=list)  # (line, access, what was done)
    fields: int = 0  # slices written to memory so far: their temporaries
    by_iter: dict[tuple[str, str], str] = field(default_factory=dict)  # (slice, index) of an iterator -> rule
    facts: list[refine.Fact] = field(default_factory=list)  # true where we are (refine.py), innermost last
    counters: set[str] = field(default_factory=set)  # the variables of `for i in lo..hi`: u64
    # a loop test's fact on a variable its body writes (#676): true until the first write, id(fact) ->
    # the names written; then dead (still in facts, not used)
    fragile: dict[int, set[str]] = field(default_factory=dict)
    entry: dict[str, s.Expr] = field(default_factory=dict)  # var i: u64 = 0, i not written since (counted)
    invariant: dict[int, list[s.Cond]] = field(default_factory=dict)  # a while (id) -> true at each test of it
    dead: set[int] = field(default_factory=set)
    hoisting: list[_Hoisting] = field(default_factory=list)  # the loops around, innermost last
    held: int = 0  # the slices held for a call (#722): __s<line>_<k>
    refined_vars: dict[str, tuple[s.Cond, ...]] = field(default_factory=dict)  # var k: { k < n } (#677)
    result: str | None = None  # -> r: { r < a.len }: r (#677)
    fresh: dict[str, str] = field(default_factory=dict)  # a call's result named in a proof -> its type

    def __post_init__(self) -> None:
        for p in self.f.params:
            self.kinds[p.name] = p.kind
        if self.f.ret in self.structs:
            self.kinds["ret_out"] = f"ptr<{self.f.ret}>"  # return Result.Ok(s[1..]), written there (memunions.py)
        for n in _nodes(self.f.body):
            if isinstance(n, s.VarDecl):
                self.kinds[n.name] = n.kind
        self.slices = {name: e for name, kind in self.kinds.items() if (e := elem(kind)) is not None}
        for name in self.slices:
            for part in (ptr_name(name), len_name(name)):
                if part in self.kinds:
                    raise SliceError(f"'{part}' : ce nom est réservé à la tranche {name}", self.f.line)
        reassigned = {
            n.target.ident for n in _nodes(self.f.body) if isinstance(n, s.Assign) and isinstance(n.target, s.Name)
        }
        self.refined()
        for n in _nodes(self.f.body):  # a function's address: its calls through it would prove nothing
            g = self.sigs.get(n.ident) if isinstance(n, s.Name) and n.ident not in self.kinds else None
            if g is not None and _is_refined(g):
                what = f"l'adresse de {g.name} : ses paramètres raffinés ne seraient pas prouvés"
                raise self.error(self.f.line, what)
        self.counters = {n.var for n in _nodes(self.f.body) if isinstance(n, (s.ForEach, s.Reduction))}
        for n in _nodes(self.f.body):
            local = isinstance(n, s.VarDecl) and n.name in self.slices and n.name not in reassigned
            if local and n.init is not None and not self.returns_slice(n.init):
                _, length = self.value(n.init, n.line)
                if isinstance(length, s.Imm):
                    self.constant[n.name] = length

    def error(self, line: int, msg: str) -> SliceError:
        return SliceError(f"{self.f.name}: {msg}", line)

    def function(self) -> s.Function:
        names = {p.name for p in self.f.params if elem(p.kind)}
        data, contents = _data(self.f, names)
        body = self.body()
        return replace(
            self.f, params=_params(self.f), ret=_ret(self.f), body=body, data=data, contents=contents,
            sites=(*self.f.sites, *self.sites),
        )  # fmt: skip

    def body(self) -> tuple[s.Stmt, ...]:
        kinds = (s.Range, s.FnCall, s.BoundsMode, s.Iter)
        held = any(elem(k) for fields_ in self.structs.values() for k in fields_.values())
        refined = self.refined_vars or (self.f.ret_where and sized(self.f) is None)
        if not self.slices and not held and not refined and not any(isinstance(n, kinds) for n in _nodes(self.f.body)):
            return self.f.body
        return self.block(self.f.body)

    # statements

    def block(self, stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        """The statements; what an `if` that always leaves, or `var m: u64 = n`, says holds for the rest."""
        out: list[s.Stmt] = []
        depth = len(self.facts)
        for k, st in enumerate(stmts):
            exit_ = self.exited(st)  # before it: i's value on entry
            held = self.invariants(st)
            if isinstance(st, (*_LOOPS, s.Goto, s.Label)):  # written on a later turn of it: before it
                self.written(st)
            out += self.statement(st)
            self.written(st)
            for name, value in list(self.entry.items()):  # i, or a name of its value, written: unknown
                if any(_writes(st, split(n)[0]) for n in {name, *refine.names((value,))}):
                    del self.entry[name]
            if (
                isinstance(st, s.VarDecl)
                and st.init is not None
                and _valued(init := self.normal(st.init))
                and all(self.unsigned(n) for n in refine.names((init,)))
            ):
                self.entry[st.name] = init
            rest = stmts[k + 1 :]
            after = ([exit_] if exit_ is not None else []) + held
            if after and rest:  # true until rest writes their names (edge -= 1: shifted, written())
                self.facts += self.tested(after, rest, until_written=True)
            if isinstance(st, s.If) and not st.orelse and not st.comptime and self.leaves(st.then):
                self.facts += self.tested(refine.contrary(st.cond), rest)
            elif isinstance(st, s.VarDecl) and st.init is not None and st.kind in refine.UNSIGNED and rest:
                copy = s.Cond(s.Name(st.name), "==", st.init, line=st.line)
                self.facts += self.tested([copy], rest) if not _writes(rest, st.name) else []
            made = self.made(st) if isinstance(st, s.VarDecl) and rest else None
            if isinstance(st, s.VarDecl) and made is not None and not _writes(rest, st.name):  # (#696)
                self.facts += self.tested([s.Cond(s.Name(f"{st.name}.len"), "==", made, line=st.line)], rest)
            if isinstance(st, s.VarDecl) and st.where:  # each write proves it: true to the end of the block
                self.facts += [self.fact(c) for c in st.where]
            if rest and (got := self.received(st)) is not None:  # var x = find(a): x < a.len
                name, call, callee = got
                for f in self.result_facts(call, callee, s.Name(name)):
                    if not any(_writes(rest, split(n)[0]) for n in refine.names((f.lhs, f.rhs))):
                        self.facts.append(f)
        self.drop(depth)
        return tuple(out)

    def made(self, st: Any) -> s.Expr | None:
        """`var s: slice<T> = slice(p, n)` or `= a[lo..hi]`: its length, n or hi - lo (#696)."""
        if not (isinstance(st, s.VarDecl) and elem(st.kind) is not None):
            return None
        if not (isinstance(st.init, s.Range) or (isinstance(st.init, s.FnCall) and st.init.fn == "slice")):
            return None
        with contextlib.suppress(SliceError):
            length = self.value(st.init, st.line)[1]
            return length if _plain(length) else None
        return None

    def drop(self, depth: int) -> None:
        """The facts past depth forgotten (their ids may come again)."""
        for f in self.facts[depth:]:
            self.fragile.pop(id(f), None)
            self.dead.discard(id(f))
        del self.facts[depth:]

    def written(self, st: Any) -> None:
        """The fragile facts st writes a name of are dead. `i += 1` after `i < n` (n not written by
        the loop): i <= n (i < n <= 2^64 - 1, no wrap), fragile in its turn (#676). `x -= k`, x >= k
        known: each fact on x holds of x + k (#696)."""
        shift: tuple[str, int] | None = None
        match st:
            case s.Assign(s.Name(x), "-", s.Imm(k)) if self.unsigned(x) and self.holds(
                refine.Fact(s.Name(x), ">=", s.Imm(k))
            ):
                shift = (x, k)
        for f in [f for f in self.facts if id(f) in self.fragile and id(f) not in self.dead]:
            names = self.fragile[id(f)]
            if not any(_writes(st, n) for n in names):
                continue
            self.dead.add(id(f))
            match st, f:
                case s.Assign(s.Name(i), "+", s.Imm(1)), refine.Fact(s.Name(v), "<", hi) if v == i and names == {i}:
                    after = refine.Fact(s.Name(i), "<=", hi)
                    self.facts.append(after)
                    self.fragile[id(after)] = {i}
                    continue
            if shift is not None and shift[0] in names and not any(_writes(st, n) for n in names - {shift[0]}):
                x, k = shift
                old = s.BinOp("+", s.Name(x), s.Imm(k))
                moved = refine.Fact(_put(f.lhs, x, old), f.op, _put(f.rhs, x, old))
                self.facts.append(moved)
                self.fragile[id(moved)] = names

    def leaves(self, body: tuple[s.Stmt, ...]) -> bool:
        """body never reaches its end: return, break, continue, a trap."""
        last = body[-1] if body else None
        match last:
            case s.Return() | s.Break() | s.Continue():
                return True
            case s.Instr(mnemonic) if mnemonic in ("ud2", "brk"):
                return True
            case s.CallStmt(s.FnCall(fn)) if (g := self.sigs.get(fn)) is not None and g.ret == "noreturn":
                return True
        return False

    def scoped(self, st: Any, name: str, block: tuple[s.Stmt, ...]) -> list[refine.Fact]:
        """The facts the tests of st give its block `name`."""
        match st:
            case s.If(cond=c) if not st.comptime:
                conds = refine.conjuncts(c) if name == "then" else refine.contrary(c)
                return self.tested(conds, block, until_written=True)  # true until the arm writes it (#677)
            case s.While(cond=c) if name == "body":
                counted = self.counted(c, block)
                self.facts += counted
                try:
                    conds = (refine.conjuncts(c) or []) + self.invariant.get(id(st), [])
                    return counted + self.tested(conds, block, until_written=True)
                finally:
                    del self.facts[len(self.facts) - len(counted) :]
            case s.For(cond=c) if name == "body":
                return self.tested(refine.conjuncts(c), block, until_written=True)
            case s.ForEach(var=v, lo=lo, hi=hi, source=None) if name == "body":
                return self.tested([s.Cond(s.Name(v), ">=", lo, st.line), s.Cond(s.Name(v), "<", hi, st.line)], block)
        return []

    def statement(self, st: s.Stmt) -> list[s.Stmt]:
        line = getattr(st, "line", self.f.line)
        if (held := self.held_slices(st, line)) is not None:  # write_str(&w, name(k)): name(k) first (#722)
            return [x for one in held for x in self.statement(one)]
        if isinstance(st, s.BoundsMode):
            if st.mode == "end":
                self.modes.pop()
            else:
                self.modes.append(st.mode)
            return []
        if isinstance(st, (s.ForEach, s.Reduction)) and st.source is not None:
            return list(self.block(self.iterate(st, line)))
        checks = self.checks(st, line) if self.modes[-1] == "check" else []
        depth = len(self.facts)
        if isinstance(st, s.Reduction):  # sum(i in lo..hi) get(a, i): lo <= i < hi in its body
            counted = [s.Cond(s.Name(st.var), ">=", st.lo, line), s.Cond(s.Name(st.var), "<", st.hi, line)]
            self.facts += self.tested(counted, ())
        obligations = self.obligations(st, line)
        self.drop(depth)
        hoisting = self.hoistable(st)
        if hoisting is not None:
            self.hoisting.append(hoisting)
        try:
            new = self.rewritten(st, line)
        finally:
            if hoisting is not None:
                self.hoisting.pop()
        if hoisting is not None and hoisting.tests:
            new = self.hoisted(new, hoisting.tests)
        return [*checks, *obligations, *new]

    def hoistable(self, st: s.Stmt) -> _Hoisting | None:
        """A while / for under bounds(check) whose body has no jump: each of its statements runs on
        every turn."""
        if self.modes[-1] != "check" or not isinstance(st, (s.While, s.For)):
            return None
        if isinstance(st, s.While) and st.vectorize:
            return None
        if any(isinstance(n, (s.Break, s.Continue, s.Return, s.Goto, s.Label)) for n in _nodes(st.body)):
            return None
        return _Hoisting(st, {id(x) for x in st.body})

    def hoisted(self, new: list[s.Stmt], tests: list[s.Stmt]) -> list[s.Stmt]:
        """`if (c) { tests ; do { body } while (c) }`, as ranged.py: the tests run only if the loop does."""
        match new:
            case [s.While(cond, body, expects, at, _, threaded)]:
                return [s.If(cond, (*tests, s.Loop(body, cond, expects, at, threaded=threaded)), (), None, at)]
            case [s.For(init, cond, step, body, expects, at)]:
                return [init, s.If(cond, (*tests, s.Loop(body, cond, expects, at, latch=(step,))), (), None, at)]
        return [*tests, *new]  # not reached: a while / for stays one

    def iterate(self, st: s.ForEach | s.Reduction, line: int) -> tuple[s.Stmt, ...]:
        """An iterator unfolded into its index loop (iterators.py); zip's equal lengths tested
        before it under bounds(check). Its elements need no check (R1). zip_shortest of lengths
        proven equal is zip: no min."""
        shortest = ""
        src = st.source
        assert src is not None
        if src.kind == "zip_shortest" and all(self.same_length(o, src.seqs[0]) for o in src.seqs[1:]):
            st = replace(st, source=replace(src, kind="zip"))
            shortest = ", zip_shortest sans min"
        try:
            result = self.kinds.get(st.target) if isinstance(st, s.Reduction) else None
            u = iterators.unfold(st, self.slices, result, self.kinds)
        except iterators.IterError as e:
            raise self.error(e.line, str(e)) from None
        assert st.source is not None
        check = self.modes[-1] == "check"
        tests: list[s.Stmt] = []
        first = st.source.seqs[0]
        typed = [o for o in u.equal if self.same_length(o, first)]
        for other in u.equal:
            if check and other not in typed:
                differ = s.Cond(s.Name(f"{other}.len"), "!=", s.Name(f"{first}.len"), line)
                length = self.expr(s.Name(f"{other}.len"), line)
                tests.append(self.check(differ, length, first, line, other=length))
        lengths = "testées avant la boucle" if check else "supposées (bounds(check) les teste)"
        if typed and len(typed) == len(u.equal):
            lengths = f"prouvées ({', '.join(f'{o}.len == {first}.len' for o in typed)})"
        note = (f", longueurs égales {lengths}" if u.equal else "") + shortest
        for req in u.requires:
            if check:
                tests.append(self.shape(req, line))
            note += f", {req.text} " + ("testé avant la boucle" if check else "supposé (bounds(check) le teste)")
        self.sites.append((line, str(st.source), u.report + note))
        rule = f"R1 : itérateur, {u.var} < {u.n}" + (", longueurs égales" if u.equal else "")
        for seq in st.source.seqs:
            self.by_iter[(seq, u.var)] = rule
        for seq, index in u.proven:
            self.by_iter[(seq, index)] = rule
        return (*u.before, *tests, *u.loop)

    def shape(self, req: iterators.Require, line: int) -> s.If:
        """A length the iterator needs, tested before the loop: chunks<k> without a tail, the
        room of compact's output. Under cpu-lang test the harness prints both numbers."""
        a, b = self.expr(req.a, line), self.expr(req.b, line)
        if "cl_shape" in self.sigs:
            trap: s.Stmt = s.CallStmt(s.FnCall("cl_shape", (s.Imm(line), s.Imm(req.what), a, b)), line)
        else:
            trap = s.Instr("ud2", (), line)
        fails = s.Cond(self.expr(req.fails.lhs, line), req.fails.op, self.expr(req.fails.rhs, line), line)
        return s.If(fails, (trap,), (), s.BranchProfile(taken=0.0, bounds=True), line, cold=True)

    def iterated(self, e: s.Index) -> str | None:
        return self.by_iter.get((e.base, e.index.ident)) if isinstance(e.index, s.Name) else None

    def rewritten(self, st: s.Stmt, line: int) -> list[s.Stmt]:
        match st:
            case s.VarDecl(name, kind, _, init=init) if (e := elem(kind)) is not None:
                if st.pin is not None:
                    raise self.error(line, f"var {name}: {kind} in {st.pin} : une tranche occupe deux registres")
                ptr = s.VarDecl(ptr_name(name), f"ptr<{e}>", line)
                length = s.VarDecl(len_name(name), U64, line)
                if name in self.constant:
                    p, _ = self.value(init, line)
                    return [replace(ptr, init=self.expr(p, line))]
                if init is None:
                    return [ptr, length]
                if self.returns_slice(init):
                    return [ptr, length, self.receive(name, init, line)]
                p, n = self.value(init, line)
                return [replace(ptr, init=self.expr(p, line)), replace(length, init=self.expr(n, line))]
            case s.Assign(s.Name(name), op, value, _) if name in self.slices:
                if op != "":
                    raise self.error(line, f"{name} {op}= ... : une tranche se remplace entière (a = a[1..])")
                if self.returns_slice(value):
                    return [self.receive(name, value, line)]
                p, n = self.value(value, line)
                return [  # the pointer first: the length never reads it
                    s.Assign(s.Name(ptr_name(name)), "", self.expr(p, line), line),
                    s.Assign(s.Name(len_name(name)), "", self.expr(n, line), line),
                ]
            case s.Assign((s.Name() | s.Index()) as place, op, value, _) if self.field(place) is not None:
                return self.write(place, op, value, line)
            case s.Assign(s.Name(target), _, _, _) if self.part(target) is not None:
                if target.endswith(".len"):
                    raise self.error(line, f"{target} : la longueur d'une tranche se lit seulement (a = a[..n])")
            case s.Return(value, _) if elem(self.f.ret) is not None:
                if value is None:
                    raise self.error(line, f"return : {self.f.name} renvoie une tranche {self.f.ret}")
                if self.returns_slice(value):
                    return [s.Return(self.expr(value, line), line)]
                p, n = self.value(value, line)
                return [s.Return(s.Values((self.expr(p, line), self.expr(n, line))), line)]
        return [self.nested(st, line)]

    def nested(self, st: Any, line: int) -> Any:
        """st with its inner blocks rewritten, then its expressions."""
        from dataclasses import fields, is_dataclass  # noqa: PLC0415

        changed: dict[str, Any] = {}
        for fld in fields(st):
            old = getattr(st, fld.name)
            if _is_block(old):
                depth = len(self.facts)
                self.facts += self.scoped(st, fld.name, old)
                changed[fld.name] = self.block(old)
                self.drop(depth)
            elif isinstance(old, tuple) and old and all(isinstance(a, s.Arm) for a in old):
                changed[fld.name] = tuple(replace(a, body=self.block(a.body)) for a in old)
            elif isinstance(old, s.Assign) and isinstance(st, s.For) and self.returns_slice(old.value):
                (changed[fld.name],) = self.rewritten(old, line)  # for (line = f(a); ...; line = f(a))
            elif fld.name not in ("line", "expects") and (is_dataclass(old) or isinstance(old, tuple)):
                changed[fld.name] = self.expr(old, getattr(st, "line", line))
        return replace(st, **changed) if changed else st

    # refinements (refine.py)

    def refined(self) -> None:
        """slice<T, n>: a.len is n; { i < n }: facts everywhere in the function. Their names stay fixed."""
        params = {p.name: p for p in self.f.params}
        for p in self.f.params:
            if p.length is not None:
                n = p.length
                if n.isdigit():
                    self.constant[p.name] = s.Imm(int(n))
                elif n in params and params[n].kind in refine.UNSIGNED and params[n].length is None:
                    self.constant[p.name] = s.Name(n)
                else:
                    what = f"{p.name}: slice<{elem(p.kind)}, {n}> : {n}, un paramètre u64 ou un entier"
                    raise self.error(p.line, what)
                self.fixed(n, f"{n} est la longueur de {p.name}")
        for p in self.f.params:
            if not p.where:
                continue
            if p.kind.removeprefix("mut ").startswith("ptr<"):  # p: ptr<T> { p.len >= n } (#696)
                held = contracted(p)
                if held is None:
                    raise self.error(p.line, f"{p.name}: {p.kind} {{ ... }} : seulement {p.name}.len >= n")
                for name in refine.names(held):
                    if name not in params or params[name].kind not in refine.UNSIGNED:
                        raise self.error(p.line, f"{p.name}.len >= {held} : {name} n'est pas un paramètre entier")
                    self.fixed(name, f"{p.name}.len >= {held} en dépend")
                continue
            if p.kind not in refine.UNSIGNED:
                raise self.error(p.line, f"{p.name}: {p.kind} {{ ... }} : un raffinement porte sur un entier non signé")
            for c in p.where:
                for name in refine.names(c):
                    base, part = split(name)
                    if part == "len" and base in params and elem(params[base].kind) is not None:
                        continue
                    if name not in params or elem(params[name].kind) is not None:
                        raise self.error(p.line, f"{p.name}: {{ {c} }} : {name} n'est ni un paramètre entier ni a.len")
                    self.fixed(name, f"{p.name}: {{ {c} }} en dépend")
                self.facts.append(self.fact(c))
        self.refined_result(params)
        for n in _nodes(self.f.body):
            if isinstance(n, s.VarDecl) and n.where:
                self.refined_local(n, params)
        for n in _nodes(self.f.body):  # each write a proof: an assignment, never through an address
            if (why := self.unproven_write(n)) is not None:
                raise self.error(getattr(n, "line", self.f.line), why)

    def unproven_write(self, n: Any) -> str | None:
        """n writes a refined local otherwise than by an assignment: what, else None."""
        hit = [k for k in self.refined_vars if _writes(n, k)]
        if not hit:
            return None
        k = hit[0]
        match n:
            case s.Assign(target=s.Values()):
                return f"{n} : {k} est raffinée, elle s'écrit seule, sa preuve à chaque écriture"
            case s.Ref():
                return f"&{k} : {k} est raffinée, une écriture par adresse ne serait pas prouvée"
            case s.Instr():
                return f"{n} : {k} est raffinée, une instruction ne prouve pas ce qu'elle écrit"
            case s.For(init=init, step=step) if _writes((init, step), k):
                return f"for : {k} est raffinée, écris-la dans le corps de la boucle"
            case s.Reduction() | s.ForEach() if k in (n.var, getattr(n, "target", None)):
                return f"{k} est raffinée : une variable de boucle ne la prouverait pas"
        return None

    def refined_local(self, d: s.VarDecl, params: dict[str, s.Param]) -> None:
        """var k: { k < n } = e: an unsigned integer; n a parameter that stays fixed, a.len, k itself."""
        what = f"var {d.name}: {{ {' && '.join(map(str, d.where))} }}"
        if d.kind not in refine.UNSIGNED:
            raise self.error(d.line, f"{what} : un raffinement porte sur un entier non signé, pas {d.kind}")
        if d.name in self.refined_vars:
            raise self.error(d.line, f"{what} : {d.name} est déjà déclarée raffinée")
        for c in d.where:
            for name in refine.names(c):
                if name != d.name and not self.fixed_name(name, params, f"{what} en dépend"):
                    raise self.error(d.line, f"{what} : {name} n'est ni {d.name}, ni un paramètre entier, ni a.len")
        self.refined_vars[d.name] = d.where

    def refined_result(self, params: dict[str, s.Param]) -> None:
        """-> r: { r < a.len }: r, the result, not a parameter; the other names fixed."""
        if not self.f.ret_where or self.f.ret_name is None:
            return
        r = self.f.ret_name
        what = f"-> {r}: {{ {' && '.join(map(str, self.f.ret_where))} }}"
        if self.f.ret is not None and self.f.ret.startswith("ptr<"):  # a block of n elements (#696)
            if sized(self.f) is None:
                raise self.error(self.f.line, f"{what} : sur un pointeur, seulement {r}.len == n, ses éléments")
            if self.f.trusted is None:
                why = f'{what} : ne se prouve pas, il faut @trusted("raison") devant fn'
                raise self.error(self.f.line, why)
            names = {n for c in self.f.ret_where for n in refine.names(c)} - {f"{r}.len"}
            for name in names:
                if not self.fixed_name(name, params, f"{what} en dépend"):
                    raise self.error(self.f.line, f"{what} : {name} n'est ni un paramètre entier ni a.len")
            return
        if self.f.ret not in refine.UNSIGNED:
            raise self.error(self.f.line, f"{what} : un raffinement porte sur un entier non signé, pas {self.f.ret}")
        if r in params:
            raise self.error(self.f.line, f"{what} : {r} est un paramètre, le résultat prend un autre nom")
        self.result = r
        names = {n for c in self.f.ret_where for n in refine.names(c)}
        for name in names - {r}:
            if not self.fixed_name(name, params, f"{what} en dépend"):
                raise self.error(self.f.line, f"{what} : {name} n'est ni un paramètre entier ni a.len")

    def fixed_name(self, name: str, params: dict[str, s.Param], why: str) -> bool:
        """name, in a refinement, is a.len of a slice parameter or an integer parameter (then fixed)."""
        base, part = split(name)
        if part == "len" and base in params and elem(params[base].kind) is not None:
            return True
        if name not in params or elem(params[name].kind) is not None:
            return False
        self.fixed(name, why)
        return True

    def same_length(self, a: str, b: str) -> bool:
        return self.holds(refine.Fact(self.length(a), "==", self.length(b))) is not None

    def show(self, x: object) -> str:
        """x as written: a_len is a.len."""
        text = str(x)
        for a in self.slices:
            text = re.sub(rf"\b{re.escape(len_name(a))}\b", f"{a}.len", text)
        return text

    def fixed(self, name: str, why: str) -> None:
        if _writes(self.f.body, name):
            raise self.error(self.f.line, f"{name} s'écrit dans {self.f.name} : {why}, il reste fixe")

    def normal(self, e: Any) -> Any:
        """a.len as the length it is (n, a constant, a_len): the same atom everywhere."""
        match e:
            case s.Name(ident) if (p := self.part(ident)) is not None and p[1] == "len":
                return self.length(p[0])
            case s.Name(ident) if ident.endswith("_len") and ident.removesuffix("_len") in self.slices:
                return self.length(ident.removesuffix("_len"))  # in a body, a.len is written a_len
            case s.BinOp(op, lhs, rhs):
                return s.BinOp(op, self.normal(lhs), self.normal(rhs))
        return e

    def fact(self, c: s.Cond) -> refine.Fact:
        return refine.Fact(self.normal(c.lhs), c.op, self.normal(c.rhs))

    def unsigned(self, name: str) -> bool:
        if self.kinds.get(name) in refine.UNSIGNED or name in self.counters or name in self.fresh:
            return True
        return any(self.length(a) == s.Name(name) for a in self.slices) or name.endswith("_len")

    def tested(self, conds: list[s.Cond] | None, block: Any, until_written: bool = False) -> list[refine.Fact]:
        """The facts of tests the program runs, true in `block`: atoms (no wrap), unsigned, not written
        there. `until_written` (a loop's body, an arm of an if): one whose names the block writes is
        true until the first write (fragile, block() then kills it), unless a label or a goto makes
        the order of the text not the order of execution."""
        out: list[refine.Fact] = []
        jumps = until_written and any(isinstance(n, (s.Goto, s.Label)) for n in _nodes(block))
        for test in conds or []:
            c = test
            if c.op == "!=" and not c.signed and c.rhs == s.Imm(0):  # unsigned x != 0: x >= 1
                c = s.Cond(c.lhs, ">=", s.Imm(1), line=c.line)
            elif c.op == "!=" and not c.signed:  # i != n, i <= n known: i < n
                f = self.fact(c)
                if self.holds(refine.Fact(f.lhs, "<=", f.rhs)):
                    c = s.Cond(c.lhs, "<", c.rhs, line=c.line)
                elif self.holds(refine.Fact(f.lhs, ">=", f.rhs)):
                    c = s.Cond(c.lhs, ">", c.rhs, line=c.line)
            f = self.fact(c)
            if c.signed or c.op == "!=":
                continue
            if not all(refine.atom(x) or self.exact(x) for x in (f.lhs, f.rhs)):  # i + w <= n: if it cannot wrap
                continue
            used = [n for x in (f.lhs, f.rhs) for n in refine.names(x)]
            if not all(self.unsigned(n) for n in used):
                continue
            written = {split(n)[0] for n in refine.names(c) if _writes(block, split(n)[0])}
            if not written:
                out.append(f)
            elif until_written and not jumps:
                out.append(f)
                self.fragile[id(f)] = written
        return out

    def known(self) -> list[refine.Fact]:
        return [f for f in self.facts if id(f) not in self.dead]

    def holds(self, goal: refine.Fact) -> str | None:
        """goal on the integers, its sides >= 0 and <= 2^64 - 1 (computed without wrap: refine.py):
        by what ("Fourier-Motzkin", "SMT"), else None. A call whose result is refined (-> r: { r < a.len })
        is a name its refinement speaks of (#677)."""
        extra: list[refine.Fact] = []
        goal = refine.Fact(self.called(goal.lhs, extra), goal.op, self.called(goal.rhs, extra))
        known = [*self.known(), *extra]
        names = set().union(*(refine.names(x) for x in (goal.lhs, goal.rhs, *known)))
        nonneg = [n for n in names if self.unsigned(n)]
        by: set[str] = set()
        for side in (goal.lhs, goal.rhs):
            if not refine.atom(side):
                if not (low := refine.proves(known, refine.Fact(side, ">=", s.Imm(0)), nonneg)):
                    return None
                by.add(low)
        big = goal.lhs if goal.op in (">", ">=") else goal.rhs  # the other side is below it: below 2^64 too
        if not refine.atom(big):
            most = {n: self.top(n) for n in nonneg}
            if not (high := refine.proves(known, refine.Fact(big, "<=", s.Imm(U64_MAX)), nonneg, most)):
                return None
            by.add(high)
        if not (main := refine.proves(known, goal, nonneg)):
            return None
        return "SMT" if "SMT" in by | {main} else main

    def top(self, name: str) -> int:
        """The largest value of name: its type's; a slice's length, LEN_MAX (#696)."""
        if any(self.length(a) == s.Name(name) for a in self.slices) or split(name)[1] == "len":
            return LEN_MAX
        kind = self.fresh.get(name) or self.kinds.get(name)
        return {"u8": 0xFF, "u16": 0xFFFF, "u32": 0xFFFF_FFFF}.get(kind or "", U64_MAX)

    def exact(self, e: Any) -> bool:
        """e (+ - * of unsigned names and constants) computed without wrap, by the facts known now:
        0 <= e <= 2^64 - 1. A test on it is then a fact on the integers (#696)."""
        names = refine.names(e)
        if not all(self.unsigned(n) for n in names):
            return False
        known = self.known()
        nonneg = sorted({*names, *(n for f in known for n in refine.names((f.lhs, f.rhs)) if self.unsigned(n))})
        most = {n: self.top(n) for n in nonneg}
        low = refine.proves(known, refine.Fact(e, ">=", s.Imm(0)), nonneg)
        return bool(low) and bool(refine.proves(known, refine.Fact(e, "<=", s.Imm(U64_MAX)), nonneg, most))

    def counted(self, c: Any, body: tuple[s.Stmt, ...]) -> list[refine.Fact]:
        """`while (i + w <= L && ...)`, i written once a turn as `i += k` (k constant, not in an inner
        loop), w and L not written, i <= L on entry: i <= L + k on each test (a turn passes it, then
        adds k), so i + w stays far below 2^64 when L and w are lengths (#696)."""
        out: list[refine.Fact] = []
        if any(isinstance(n, (s.Goto, s.Label)) for n in _nodes(body)):
            return out
        for x in refine.conjuncts(c) or []:
            if not isinstance(x, s.Cond) or x.signed or x.op not in ("<", "<=") or refine.atom(x.lhs):
                continue  # i < n needs nothing: an atom does not wrap
            terms = _summands(x.lhs)
            counters = [t.ident for t in terms if isinstance(t, s.Name) and self.stepped(t.ident, body) is not None]
            if not counters:
                continue
            i = counters[0]
            k = self.stepped(i, body)
            assert k is not None
            others = {split(n)[0] for n in refine.names((x.lhs, x.rhs))} - {i}
            if any(_writes(body, n) for n in others):
                continue
            bound = self.normal(x.rhs)
            start = self.entry.get(i, s.Name(i))  # var i: u64 = 0 just before: i is written by the loop
            if not self.holds(refine.Fact(start, "<=", bound)):
                continue
            out.append(refine.Fact(s.Name(i), "<=", self.normal(s.BinOp("+", bound, s.Imm(k)))))
        return out

    def invariants(self, st: Any) -> list[s.Cond]:
        """A while whose body (no break, continue, goto of its own) writes y and x once a turn, each
        in a statement of its own (not in an if, not in an inner loop): y by `y += 1`, `y < hi` a
        side of its condition (no wrap), x by `x += d`, 0 <= d <= 1. x <= y on entry stays true at
        each test and at the end, and both stay at least their values on entry. A counter only
        lowered (lowered()) stays at most its value on entry. Kept in self.invariant for the body
        (#696)."""
        if not isinstance(st, s.While) or _leaves_turn(st.body):
            return []
        steps = {name: d for name, d in self.steps(st.body).items() if name in self.entry}
        out: list[s.Cond] = []
        tested = {
            c.lhs.ident
            for c in refine.conjuncts(st.cond) or []
            if isinstance(c, s.Cond) and not c.signed and c.op == "<" and isinstance(c.lhs, s.Name)
        }
        for y in [y for y in steps if steps[y] == (1, 1) and y in tested]:  # y < hi tested: y + 1 <= hi
            below = [y]
            for x, (_, x_hi) in steps.items():  # x <= y, x += 1 at most: x + 1 <= y + 1, no wrap either
                if x != y and x_hi <= 1 and self.holds(refine.Fact(self.entry[x], "<=", self.entry[y])):
                    out.append(s.Cond(s.Name(x), "<=", s.Name(y), line=st.line))
                    below.append(x)
            out += [  # only up, never past 2^64 - 1: at least where it started
                s.Cond(s.Name(x), ">=", self.entry[x], line=st.line)
                for x in below
                if self.holds(refine.Fact(s.Name(x), ">=", self.entry[x])) is None
            ]
        # n / 2 <= n: the bound without its division, linear
        out += [s.Cond(s.Name(x), "<=", _above(self.entry[x]), line=st.line) for x in self.lowered(st)]
        self.invariant[id(st)] = out
        return out

    def lowered(self, st: s.While) -> list[str]:
        """The names the loop only lowers: one write `x -= k` (k > 0, not in an inner loop), the first
        statement of the loop's body or of an arm of an if in it, where the conditions around it
        (the loop's, the ifs') prove x >= k: no wrap, so x <= its value on entry (#696)."""
        out: list[str] = []
        for x in self.entry:
            writes = [n for n in _nodes(st.body) if isinstance(n, s.Assign) and n.target == s.Name(x)]
            others = [n for n in _nodes(st.body) if isinstance(n, (s.Ref, s.Instr, s.Values)) and _writes(n, x)]
            if len(writes) != 1 or others or not self.unsigned(x):
                continue
            w = writes[0]
            if w.op != "-" or not isinstance(w.value, s.Imm) or w.value.value <= 0:
                continue
            guards = _guards(st.body, w, refine.conjuncts(st.cond) or [])
            if guards is None:
                continue
            facts = [self.fact(c) for c in guards if not c.signed and c.op != "!="]
            names = sorted({n for f in facts for n in refine.names((f.lhs, f.rhs))} | {x})
            if refine.proves(facts, refine.Fact(s.Name(x), ">=", w.value), names):
                out.append(x)
        return out

    def steps(self, body: tuple[s.Stmt, ...]) -> dict[str, tuple[int, int]]:
        """The unsigned names body writes once, by a statement `x += d` of its own: d's least and
        largest values (a constant; u64(c), c a condition: 0 or 1; 1 - u64(c))."""
        out: dict[str, tuple[int, int]] = {}
        for st in body:
            match st:
                case s.Assign(s.Name(x), "+", d) if self.unsigned(x) and (r := self.span(d)) is not None:
                    writes = [n for n in _nodes(body) if isinstance(n, s.Assign) and n.target == s.Name(x)]
                    others = [n for n in _nodes(body) if isinstance(n, (s.Ref, s.Instr, s.Values)) and _writes(n, x)]
                    if len(writes) == 1 and not others:
                        out[x] = r
        return out

    def span(self, d: Any) -> tuple[int, int] | None:
        """d's least and largest values, when they are known without the facts."""
        match d:
            case s.Imm(v) if v >= 0:
                return (v, v)
            case s.Convert("u64", c) if self.boolean(c):
                return (0, 1)
            case s.BinOp("-", s.Imm(1), s.Convert("u64", c)) if self.boolean(c):
                return (0, 1)
        return None

    def boolean(self, c: Any) -> bool:
        return isinstance(c, (s.Cond, s.BoolOp, s.Not)) or (isinstance(c, s.Name) and self.kinds.get(c.ident) == "bool")

    def exited(self, st: Any) -> s.Cond | None:
        """After `while (i < hi && ...) { ... i += 1 ... }` (i written only there, hi not written,
        i <= hi on entry, no goto): i <= hi. Each turn starts with i < hi and adds 1 at most; a
        break leaves it smaller (#696)."""
        if not isinstance(st, s.While) or any(isinstance(n, (s.Goto, s.Label)) for n in _nodes(st.body)):
            return None
        for x in refine.conjuncts(st.cond) or []:
            if not (isinstance(x, s.Cond) and not x.signed and x.op == "<" and isinstance(x.lhs, s.Name)):
                continue
            i = x.lhs.ident
            if not refine.atom(x.rhs) or self.stepped(i, st.body) != 1:
                continue
            if any(_writes(st.body, split(n)[0]) for n in refine.names(x.rhs)):
                continue
            if self.holds(refine.Fact(self.entry.get(i, s.Name(i)), "<=", self.normal(x.rhs))):
                return s.Cond(s.Name(i), "<=", x.rhs, line=x.line)
        return None

    def stepped(self, name: str, body: tuple[s.Stmt, ...]) -> int | None:
        """k when the only write of name in body is one `name += k` (k > 0), outside any inner loop."""
        writes = [n for n in _nodes(body) if isinstance(n, s.Assign) and n.target == s.Name(name)]
        if len(writes) != 1 or not self.unsigned(name):
            return None
        w = writes[0]
        if w.op != "+" or not isinstance(w.value, s.Imm) or w.value.value <= 0:
            return None
        if any(isinstance(n, _LOOPS) and w in list(_nodes(n.body)) for n in _nodes(body)):
            return None
        others = [n for n in _nodes(body) if isinstance(n, (s.Ref, s.Instr, s.Values)) and _writes(n, name)]
        return None if others else w.value.value

    def called(self, e: Any, extra: list[refine.Fact]) -> Any:
        """e, each call to a function whose result is refined a fresh name, its facts in extra."""
        match e:
            case s.FnCall(fn) if (g := self.sigs.get(fn)) is not None and g.ret_where and sized(g) is None:
                name = f"{fn}#r{len(self.fresh)}"
                self.fresh[name] = g.ret or U64
                extra += self.result_facts(e, g, s.Name(name))
                return s.Name(name)
            case s.BinOp(op, lhs, rhs):
                return s.BinOp(op, self.called(lhs, extra), self.called(rhs, extra))
        return e

    def received(self, st: Any) -> tuple[str, s.FnCall, s.Function] | None:
        """var x = find(a) / x = find(a), find's result refined (-> r: { r < a.len }): (x, the call, find)."""
        match st:
            case s.VarDecl(name=name, init=s.FnCall(fn) as call) | s.Assign(s.Name(name), "", s.FnCall(fn) as call):
                g = self.sigs.get(fn)
                if g is not None and g.ret_where and sized(g) is None and len(call.args) == len(g.params):
                    return name, call, g
        return None

    def result_facts(self, call: s.FnCall, callee: s.Function, r: s.Expr) -> list[refine.Fact]:
        """The refinement of callee's result, r in place of it, the arguments in place of its
        parameters: those whose arguments are atoms (a value the caller still holds as it was)."""
        if len(call.args) != len(callee.params):
            return []
        args = dict(zip((p.name for p in callee.params), call.args, strict=True))
        lengths: dict[str, s.Expr] = {}
        for p in callee.params:
            if elem(p.kind) is not None:
                with contextlib.suppress(SliceError):
                    lengths[p.name] = self.normal(self.value(args[p.name], self.f.line)[1])

        def put(e: Any) -> Any | None:
            match e:
                case s.Name(ident) if ident in args:
                    value = self.normal(args[ident])
                    return value if refine.atom(value) else None
                case s.Name(ident) if split(ident)[1] == "len" and split(ident)[0] in args:
                    length = lengths.get(split(ident)[0])
                    return length if length is not None and refine.atom(length) else None
                case s.Name(ident) if ident == callee.ret_name:
                    return r
                case s.BinOp(op, lhs, rhs):
                    x, y = put(lhs), put(rhs)
                    return None if x is None or y is None else s.BinOp(op, x, y)
            return e

        out: list[refine.Fact] = []
        for c in callee.ret_where:
            lhs, rhs = put(c.lhs), put(c.rhs)
            if lhs is not None and rhs is not None:
                out.append(refine.Fact(lhs, c.op, rhs))
        return out

    def whence(self, goal: refine.Fact) -> str:
        """The facts that speak of the goal's names, for the report."""
        names = refine.names((goal.lhs, goal.rhs))
        near = [str(f) for f in self.known() if refine.names((f.lhs, f.rhs)) & names]
        for n in _nodes((goal.lhs, goal.rhs)):  # find(a) < a.len: find -> r: { r < n }
            if isinstance(n, s.FnCall) and (g := self.sigs.get(n.fn)) is not None and g.ret_where:
                near.insert(0, f"{g.name} -> {g.ret_name}: {{ {' && '.join(map(str, g.ret_where))} }}")
        return f" ({', '.join(dict.fromkeys(map(self.show, near)))})" if near else ""

    def obligations(self, st: s.Stmt, line: int) -> list[s.Stmt]:
        """Each call of st to a function with refinements: what it must prove, proven, else tested
        before the call under bounds(check), else an error."""
        fields_ = [getattr(st, f) for f in getattr(st, "__dataclass_fields__", {}) if f not in ("line", "expects")]
        own = [x for x in fields_ if not _is_block(x) and not _arms(x)]
        calls = [n for n in _nodes(own) if isinstance(n, s.FnCall) and (g := self.sigs.get(n.fn)) and _is_refined(g)]
        todo: list[tuple[str, list[refine.Fact], str, str]] = []  # (what, its goals, to make it testable, where)
        for call in reversed(calls):  # _nodes: the last first
            callee = self.sigs[call.fn]
            if len(call.args) != len(callee.params):
                raise self.error(line, f"{call} : {callee.name} a des paramètres raffinés, une tranche par argument")
            todo.append((str(call), self.goals(call, callee, line), "range l'argument dans une variable", "l'appel"))
        todo += self.written_goals(st)
        if not todo:
            return []
        looped = isinstance(st, (s.While, s.Loop, s.For))
        out: list[s.Stmt] = []
        for at, goals, untestable, before in todo:
            for goal in goals:
                if by := self.holds(goal):
                    smt = " par le SMT" if by == "SMT" else ""
                    self.sites.append((line, at, f"obligation {self.show(goal)} : prouvée{smt}{self.whence(goal)}"))
                    continue
                split_ = _unwrapped(goal)  # k + n <= len: n <= len, then k <= len - n (no wrap, #696)
                testable = ((refine.atom(goal.lhs) and refine.atom(goal.rhs)) or split_ is not None) and not looped
                if self.modes[-1] != "check" or not testable:
                    how = untestable if not testable else "@bounds(check) la teste"
                    what = f"obligation {self.show(goal)} non prouvée{self.whence(goal)} ; {how}"
                    raise self.error(line, f"{at} : {what}")
                around = self.hoisting[-1] if self.hoisting else None
                names = refine.names((goal.lhs, goal.rhs))
                if around is not None and id(st) in around.top and all(around.invariant(n) for n in names):
                    what = f"obligation {self.show(goal)} : testée avant la boucle (ne change pas dans la boucle)"
                    self.sites.append((line, at, what))
                    around.tests += [self.trap_unless(g, line) for g in split_ or [goal]]
                    continue
                self.sites.append((line, at, f"obligation {self.show(goal)} : testée avant {before}"))
                out += [self.trap_unless(g, line) for g in split_ or [goal]]
        return out

    def written_goals(self, st: s.Stmt) -> list[tuple[str, list[refine.Fact], str, str]]:
        """var k: { k < n } = e, k = e, k += e: { e < n } ; return e under -> r: { r < a.len }: { e < a.len }."""
        value = "range la valeur dans une variable"
        match st:
            case s.VarDecl(name=k, init=e) if k in self.refined_vars and e is not None:
                return [(f"var {k} = {e}", self.put_in(self.refined_vars[k], k, e), value, "l'écriture")]
            case s.Assign(s.Name(k), op, e) if k in self.refined_vars:
                new = e if op == "" else s.BinOp(op, s.Name(k), e)
                return [(f"{k} = {new}", self.put_in(self.refined_vars[k], k, new), value, "l'écriture")]
            case s.Return(value=e) if self.result is not None and e is not None:
                goals = self.put_in(self.f.ret_where, self.result, e)
                return [(f"return {e}", goals, "range le résultat dans une variable", "le return")]
        return []

    def put_in(self, where: tuple[s.Cond, ...], name: str, value: s.Expr) -> list[refine.Fact]:
        """The refinement, value in place of name."""

        def put(e: Any) -> Any:
            match e:
                case s.Name(ident) if ident == name:
                    return self.normal(value)
                case s.BinOp(op, lhs, rhs):
                    return s.BinOp(op, put(lhs), put(rhs))
            return self.normal(e)

        return [refine.Fact(put(c.lhs), c.op, put(c.rhs)) for c in where]

    def goals(self, call: s.FnCall, callee: s.Function, line: int) -> list[refine.Fact]:
        """The refinements of callee, its arguments in place of its parameters."""
        args = dict(zip((p.name for p in callee.params), call.args, strict=True))
        lengths: dict[str, s.Expr] = {}
        for p in callee.params:
            if elem(p.kind) is not None:
                lengths[p.name] = self.normal(self.value(args[p.name], line)[1])

        def put(e: Any) -> Any:
            match e:
                case s.Name(ident) if ident in args:
                    return self.normal(args[ident])
                case s.Name(ident) if split(ident)[1] == "len" and split(ident)[0] in lengths:
                    return lengths[split(ident)[0]]
                case s.BinOp(op, lhs, rhs):
                    return s.BinOp(op, put(lhs), put(rhs))
            return e

        out: list[refine.Fact] = []
        for p in callee.params:
            if (n := contracted(p)) is not None:  # p: ptr<T> { p.len >= n }: the argument's slice (#696)
                goal = self.within(args[p.name], put(n), line)
                if goal is not None and (self.modes[-1] == "check" or self.holds(goal)):
                    out.append(goal)  # elsewhere, as a[i] under bounds(off): proven, or not checked
                continue
            if p.length is not None:
                n = s.Imm(int(p.length)) if p.length.isdigit() else put(s.Name(p.length))
                out.append(refine.Fact(lengths[p.name], "==", n))
            out += [refine.Fact(put(c.lhs), c.op, put(c.rhs)) for c in p.where]
        return out

    def within(self, arg: s.Expr, n: s.Expr, line: int) -> refine.Fact | None:
        """`&a[k]` or `a.ptr` given for p: ptr<T> { p.len >= n }: k + n <= a.len. None for another
        pointer: unsafes.py made the call a raw operation, or wrote its origin here (bounds(check))."""
        match arg:
            case s.Ref(s.Index(base, k, None)) if elem(self.kinds.get(base.removesuffix(".ptr"), "")) is not None:
                a, at = base.removesuffix(".ptr"), k
            case s.Name(name) if name.endswith(".ptr") and elem(self.kinds.get(name[:-4], "")) is not None:
                a, at = name[:-4], s.Imm(0)
            case _:
                return None
        length = self.normal(self.value(s.Name(a), line)[1])
        need = n if at == s.Imm(0) else s.BinOp("+", at, n)
        return refine.Fact(self.normal(need), "<=", length)

    def trap_unless(self, goal: refine.Fact, line: int) -> s.If:
        """@cold if (!(goal)) { trap }; under cpu-lang test the harness says both sides (cl_shape)."""
        lhs, rhs = self.expr(goal.lhs, line), self.expr(goal.rhs, line)
        trap: s.Stmt = s.Instr("ud2", (), line)
        if "cl_shape" in self.sigs:
            trap = s.CallStmt(s.FnCall("cl_shape", (s.Imm(line), s.Imm(refine.SHAPE_REFINE), lhs, rhs)), line)
        fails = s.Cond(lhs, refine.FLIP[goal.op], rhs, line)
        return s.If(fails, (trap,), (), s.BranchProfile(taken=0.0, bounds=True), line, cold=True)

    # bounds checks

    def checks(self, st: s.Stmt, line: int) -> list[s.Stmt]:
        """`@cold if (i >= a.len) { trap }` for each a[i] the statement itself evaluates (not its
        inner blocks: their own statements get theirs), inner indices first; none for an access
        proven in bounds (R1, R2, R3). A loop also gets the tests R2 hoists before it."""
        match st:
            case s.Loop(cond=c) | s.While(cond=c) if _accesses(c, self.slices) and not self.conditioned(
                c, line, report=True
            ):
                raise self.error(line, "bounds(check) : a[i] dans la condition d'une boucle, range-le d'abord")
            case s.If(cond=c) if (
                not isinstance(c, s.Cond) and _accesses(c, self.slices) and not self.conditioned(c, line)
            ):
                raise self.error(line, "bounds(check) : a[i] dans une condition composée (&&, ||), range-le d'abord")
            case s.Reduction(var=var, lo=lo, hi=hi, body=body) | s.ForEach(var=var, lo=lo, hi=hi, body=body):
                return self.generated(var, lo, hi, _accesses(body, self.slices), line)
            case s.While(cond=c, body=body):
                return self.loop(c, body, None, line)
            case s.For(init=init, cond=c, body=body):
                return self.loop(c, body, init, line)
            case s.Loop(body=body):  # do-while: the first iteration runs before any test
                for e in _accesses(body, self.slices):
                    self.kept.setdefault(id(e), "do-while : le premier tour n'est pas testé")
        own = [getattr(st, f) for f in getattr(st, "__dataclass_fields__", {}) if f not in ("line", "expects")]
        found = _accesses([x for x in own if not _is_block(x)], self.slices)
        wide = self.wide(st)
        out: list[s.Stmt] = []
        seen: set[str] = set()
        for access in found:
            e = access
            if (w := wide.get(id(e), 1)) > 1:  # w lanes from a[i]: a[i + w - 1] is the last one read (#710)
                i = e.index
                last = s.Imm(i.value + w - 1) if isinstance(i, s.Imm) else s.BinOp("+", i, s.Imm(w - 1))
                e = s.Index(e.base, self.normal(last))
            if str(e) in seen:
                continue
            seen.add(str(e))
            if w == 1 and (rule := self.proven.get(id(e)) or self.iterated(e)) is not None:
                self.site(line, e, rule)
                continue
            length = self.constant.get(e.base)
            if isinstance(e.index, s.Imm) and isinstance(length, s.Imm):  # R3: decided now
                if e.index.value >= length.value:
                    raise self.error(line, f"{e} hors de la tranche : {e.base}.len vaut {length.value}")
                self.site(line, e, f"R3 : {e.index.value} < {length.value}, vérifié à la compilation")
                continue
            if (rule := self.ranged(e, length)) is not None:
                self.site(line, e, rule)
                continue
            goal = refine.Fact(self.normal(e.index), "<", self.length(e.base))
            if by := self.holds(goal):  # R5: the refinements and the tests around it (refine.py)
                smt = " par le SMT" if by == "SMT" else ""
                self.site(line, e, f"R5 : {self.show(goal)} prouvé{smt}{self.whence(goal)}, aucune vérification")
                continue
            self.site(line, e, f"gardée : {self.kept.get(id(e), 'hors d’une boucle sur la tranche')}")
            index = self.expr(e.index, line)
            out.append(self.check(s.Cond(index, ">=", self.length(e.base), line), index, e.base, line))
            if refine.atom(e.index):  # past the test: e.index < len, until one of them is written (#696)
                past = refine.Fact(self.normal(e.index), "<", self.length(e.base))
                self.facts.append(past)
                self.fragile[id(past)] = {split(n)[0] for n in refine.names((e.index,))} | {e.base}
        for r in _ranges([x for x in own if not _is_block(x)]):
            if str(r) not in seen and (end := self.end(r.base)) is not None:
                seen.add(str(r))
                out += self.subslice(r, end, line)
        return out

    def wide(self, st: Any) -> dict[int, int]:
        """The accesses of st read or written as vectors: a[i] where a vector is wanted
        (`var v: f32x8 = a[i]`, `a[i] = v`, `return a[i]` from a function that returns one) reads
        the lanes from a[i] on (#710). A call's arguments have their own types: not searched."""
        out: dict[int, int] = {}

        def lanes(kind: str | None) -> int:
            m = _VECTOR.fullmatch(kind or "")
            return int(m.group(1)) if m else 1

        def typed(e: Any) -> int:
            match e:
                case s.Name(name):
                    return lanes(self.kinds.get(name))
                case s.BinOp(_, lhs, rhs):
                    return max(typed(lhs), typed(rhs))
                case s.FnCall(fn) if (g := self.sigs.get(fn)) is not None:
                    return lanes(g.ret)
            return 1

        def mark(e: Any, w: int) -> None:
            match e:
                case s.Index(base) if base in self.slices and w > 1 and lanes(self.slices[base]) == 1:
                    out[id(e)] = w
                case s.BinOp(_, lhs, rhs):
                    mark(lhs, w)
                    mark(rhs, w)

        match st:
            case s.VarDecl(kind=kind, init=init) if init is not None:
                mark(init, lanes(kind))
            case s.Assign(target=s.Index() as target, value=value):
                w = typed(value)
                mark(target, w)
                mark(value, w)
            case s.Assign(target=s.Name(name), value=value):
                mark(value, lanes(self.kinds.get(name)))
            case s.Return(value=value) if value is not None:
                mark(value, lanes(self.f.ret))
        return out

    def end(self, base: str) -> s.Expr | None:
        """The length a[lo..hi] must stay within: a slice's, an array's; None for a pointer (#696)."""
        if base in self.slices:
            return self.length(base)
        if (m := _ARRAY.fullmatch(self.kinds.get(base, "") or self.inside(base))) is not None:
            return _number(m.group(2))
        if base in self.arrays and self.arrays[base][1] is not None:
            return _number(str(self.arrays[base][1]))
        return None

    def subslice(self, r: s.Range, end: s.Expr, line: int) -> list[s.Stmt]:
        """a[lo..hi] under bounds(check) (#696): hi <= a.len, then lo <= hi (an hi that wrapped is
        below lo), each proven (refine.py) or tested; the trap reports hi, or lo."""
        hi = r.hi if r.hi is not None else end
        goals = [] if r.hi in (None, s.Imm(0)) else [(refine.Fact(self.normal(r.hi), "<=", end), r.hi, ">")]
        if r.lo is not None and r.lo != s.Imm(0):
            goals.append((refine.Fact(self.normal(r.lo), "<=", self.normal(hi)), r.lo, "<"))
        out: list[s.Stmt] = []
        why: list[str] = []
        for goal, shown, op in goals:
            if isinstance(goal.lhs, s.Imm) and isinstance(goal.rhs, s.Imm):
                if goal.lhs.value > goal.rhs.value:
                    raise self.error(line, f"{r} hors de la tranche : {self.show(goal)} est faux")
                why.append(f"{self.show(goal)} vérifié à la compilation")
                continue
            if by := self.holds(goal):
                why.append(f"{self.show(goal)} prouvé{' par le SMT' if by == 'SMT' else ''}{self.whence(goal)}")
                continue
            why.append(f"{self.show(goal)} testé")
            value = self.expr(shown, line)
            other = self.expr(hi, line) if op == "<" else end
            cond = s.Cond(value, ">", other, line) if op == ">" else s.Cond(self.expr(hi, line), "<", value, line)
            out.append(self.check(cond, value, r.base, line))
        if why:
            self.sites.append((line, str(r), "sous-tranche : " + ", ".join(why)))
        return out

    def ranged(self, e: s.Index, length: s.Expr | None) -> str | None:
        """R4: a[k], k an index<lo..hi> (ranged.py) and hi <= a.len, a constant."""
        if not isinstance(e.index, s.Name) or not isinstance(length, s.Imm):
            return None
        for name, _, hi in self.f.ranges:
            if name == e.index.ident and hi <= length.value:
                return f"R4 : {name}: index<..{hi}>, {hi} <= {e.base}.len ({length.value}), aucune vérification"
        return None

    def length(self, base: str) -> s.Expr:
        return self.constant.get(base, s.Name(len_name(base)))

    def check(self, cond: s.CondExpr, index: s.Expr, base: str, line: int, other: s.Expr | None = None) -> s.If:
        """The test and its trap; `other`: zip's equal lengths, a.len against other."""
        if other is not None and "cl_lengths" in self.sigs:
            trap: s.Stmt = s.CallStmt(s.FnCall("cl_lengths", (s.Imm(line), self.length(base), other)), line)
        elif "cl_bounds" in self.sigs:  # cpu-lang test: the harness says where, and with what
            trap = s.CallStmt(s.FnCall("cl_bounds", (s.Imm(line), index, self.length(base))), line)
        else:
            trap = s.Instr("ud2", (), line)
        return s.If(cond, (trap,), (), s.BranchProfile(taken=0.0, bounds=True), line, cold=True)

    def site(self, line: int, e: s.Index, what: str) -> None:
        self.sites.append((line, str(e), what))

    def is_len(self, hi: Any, base: str) -> bool:
        if isinstance(hi, s.Name) and hi.ident in (f"{base}.len", len_name(base)):
            return True
        return base in self.constant and hi == self.constant[base]

    def hoist(self, ks: dict[str, int], start: Any, hi: Any, line: int) -> list[s.Stmt]:
        """R2: tests before the loop, `if (start < hi) { if (hi + k > a.len) trap }` with the
        largest k of each slice: the loop runs and its last index would be past the end. The
        trap reports that last index."""
        if not ks:
            return []
        checks: list[s.Stmt] = []
        for base, k in ks.items():
            top = hi if k == 0 else s.BinOp("+", hi, s.Imm(k))
            last = s.BinOp("-", top, s.Imm(1))
            past = s.Cond(self.expr(top, line), ">", self.length(base), line)
            checks.append(self.check(past, self.expr(last, line), base, line))
        runs = s.Cond(self.expr(start, line), "<", self.expr(hi, line), line)
        return [s.If(runs, tuple(checks), (), None, line)]

    def conditioned(self, c: Any, line: int, report: bool = False) -> bool:
        """R6 (#696): each a[i] of a condition no test fits in (a loop's, a && chain) proven, the
        comparisons before it in its && chain as facts: `i < n && a[i] != x` reads a[i] once i < n
        holds. False when one is not: the caller refuses it, as before. Each proof goes in self.proven,
        which an if's own accesses read; `report` (a loop: its condition is not read again) says it here."""
        proven: list[tuple[s.Index, str]] = []

        def walk(c: Any, facts: list[refine.Fact]) -> bool:
            match c:
                case s.BoolOp("&&", lhs, rhs):
                    return walk(lhs, facts) and walk(rhs, facts + self.holding(lhs))
                case s.BoolOp(_, lhs, rhs):
                    return walk(lhs, facts) and walk(rhs, facts)
                case s.Not(inner):
                    return walk(inner, facts)
            for e in _accesses(c, self.slices):
                goal = refine.Fact(self.normal(e.index), "<", self.length(e.base))
                self.facts += facts
                try:
                    by = self.holds(goal)
                finally:
                    del self.facts[len(self.facts) - len(facts) :]
                if not by:
                    return False
                said = ", ".join(self.show(f) for f in facts)
                proven.append((e, f"R6 : {self.show(goal)} prouvé{f' ({said})' if said else ''}, aucune vérification"))
            return True

        if not walk(c, []):
            return False
        for e, rule in proven:
            self.proven[id(e)] = rule
            if report:
                self.site(line, e, rule)
        return True

    def holding(self, c: Any) -> list[refine.Fact]:
        """The comparisons true once c is (each side of a && chain): atoms, no wrap."""
        match c:
            case s.BoolOp("&&", lhs, rhs):
                return self.holding(lhs) + self.holding(rhs)
            case s.Cond(lhs, op, rhs) if not c.signed and op in ("<", "<=", ">", ">=", "=="):
                fact = self.fact(c)
                return [fact] if refine.atom(fact.lhs) and refine.atom(fact.rhs) else []
        return []

    def loop(self, cond: Any, body: tuple[s.Stmt, ...], init: Any, line: int) -> list[s.Stmt]:
        """R1, R2 for the accesses of a `while (i < hi)` / `for (i = lo; i < hi; ...)` body; in a && chain
        (`while (i < n && a[i] != x)`), its first `i < hi`: the body runs only when each side holds."""
        accesses = _accesses(body, self.slices)
        if not accesses:
            return []
        if isinstance(cond, s.BoolOp) and cond.op == "&&":
            cond = next((x for x in _conjuncts(cond) if isinstance(x, s.Cond) and x.op == "<"), cond)
        why = None
        start: Any = None
        if not (isinstance(cond, s.Cond) and cond.op == "<" and not cond.signed and isinstance(cond.lhs, s.Name)):
            why = "condition de boucle autre que i < n"
        else:
            var, hi = cond.lhs.ident, cond.rhs
            start = cond.lhs
            if init is not None:
                start = init.value if isinstance(init, s.Assign) and init.target == cond.lhs and not init.op else None
            names = {split(n.ident)[0] for n in _nodes(hi) if isinstance(n, s.Name)}
            if any(_writes(body, n) for n in names):
                why = f"{hi} change dans la boucle"
            before = _before_write(body, var)
            if before is None:
                why = f"{var} écrit dans une boucle intérieure, ou son adresse prise"
        if why is not None:
            for e in accesses:
                self.kept.setdefault(id(e), why)
            return []
        assert before is not None
        ks: dict[str, int] = {}
        for e in accesses:
            if self.iterated(e) is not None:
                continue
            if id(e) not in before:
                self.kept.setdefault(id(e), f"après l'écriture de {var} dans le tour")
                continue
            k = _offset(e.index, var)
            if k is None:
                self.kept.setdefault(id(e), f"indice non affine en {var} ({e.index})")
            elif k == 0 and self.is_len(hi, e.base):
                self.proven[id(e)] = f"R1 : {var} < {e.base}.len, aucune vérification"
            elif start is None:
                self.kept.setdefault(id(e), f"début de {var} inconnu")
            else:
                ks[e.base] = max(ks.get(e.base, 0), k)
                bound = f"{hi} + {k}" if k else str(hi)
                self.proven[id(e)] = f"R2 : un test avant la boucle ({bound} <= {e.base}.len)"
        return self.hoist(ks, start, hi, line)

    def generated(self, var: str, lo: Any, hi: Any, found: list[s.Index], line: int) -> list[s.Stmt]:
        """A generated loop (sum, for i in lo..hi) gets no check inside: a[var] with hi = a.len
        needs none (R1), a[var + k] one test before the loop (R2); any other access is refused."""
        ks: dict[str, int] = {}
        for e in found:
            if (rule := self.iterated(e)) is not None:
                self.site(line, e, rule)
                continue
            k = _offset(e.index, var)
            if k is None:
                what = f"{e} dans une boucle générée, seul {e.base}[{var} + k] est accepté"
                raise self.error(line, f"bounds(check) : {what}")
            if k == 0 and self.is_len(hi, e.base):
                self.site(line, e, f"R1 : {var} < {e.base}.len, aucune vérification")
                continue
            ks[e.base] = max(ks.get(e.base, 0), k)
            bound = f"{hi} + {k}" if k else str(hi)
            self.site(line, e, f"R2 : un test avant la boucle ({bound} <= {e.base}.len)")
        return self.hoist(ks, lo, hi, line)

    def fills_a_pair(self, callee: s.Function, args: tuple[Any, ...]) -> bool:
        """sum(f32, xs), here sum__f32(xs): an instance of a generic called with fewer arguments
        than it has parameters, a slice in the place of a pair `a: ptr<T>, n: u64` (generics.py
        has checked which)."""
        return callee.instance is not None and len(args) < len(callee.params) and any(
            isinstance(a, (s.Range, s.StrLit)) or (isinstance(a, s.FnCall) and a.fn == "slice")
            or (isinstance(a, s.Name) and a.ident in self.slices)
            for a in args
        )  # fmt: skip

    def pairs(self, call: s.FnCall, callee: s.Function, line: int) -> s.FnCall:
        """Each slice as the pointer and the length it is, where the parameters are `ptr<T>, u64`."""
        params = callee.params
        out: list[s.Expr] = []
        for a in call.args:
            k = len(out)
            pair = k + 1 < len(params) and params[k].kind.startswith("ptr<") and params[k + 1].kind == "u64"
            slice_ = isinstance(a, (s.Range, s.StrLit, s.Name)) and (
                not isinstance(a, s.Name) or a.ident in self.slices
            )
            if pair and (slice_ or (isinstance(a, s.FnCall) and a.fn == "slice")):
                p, n = self.value(a, line)
                out += [self.expr(p, line), self.expr(n, line)]
            else:
                out.append(self.expr(a, line))
        return replace(call, args=tuple(out))

    def receive(self, name: str, call: s.Expr, line: int) -> s.Assign:
        return s.Assign(s.Values((s.Name(ptr_name(name)), s.Name(len_name(name)))), "", self.expr(call, line), line)

    def held_slices(self, st: s.Stmt, line: int) -> list[s.Stmt] | None:
        """A statement whose call takes, for a slice<T> parameter, the slice another call returns:
        that call first, into its variable, `var __s<line>_<k>: slice<T> = name(k)`, then the
        statement with the variable (#722). None when there is none."""
        match st:
            case s.CallStmt(call=s.FnCall() as call):
                where = "call"
            case s.VarDecl(init=s.FnCall() as call):
                where = "init"
            case s.Assign(value=s.FnCall() as call) | s.Return(value=s.FnCall() as call):
                where = "value"
            case _:
                return None
        callee = self.sigs.get(call.fn)
        if callee is None or not _takes_slices(callee) or len(call.args) != len(callee.params):
            return None
        decls: list[s.Stmt] = []
        args: list[s.Expr] = []
        for param, a in zip(callee.params, call.args, strict=True):
            if elem(param.kind) is not None and self.returns_slice(a):
                assert isinstance(a, s.FnCall)
                name = f"__s{line}_{self.held}"
                self.held += 1
                ret = self.sigs[a.fn].ret
                assert ret is not None
                self.kinds[name] = ret
                self.slices[name] = elem(ret) or ""
                decls.append(s.VarDecl(name, ret, line, init=a))
                args.append(s.Name(name))
            else:
                args.append(a)
        if not decls:
            return None
        made: dict[str, Any] = {where: replace(call, args=tuple(args))}
        return [*decls, replace(st, **made)]

    def returns_slice(self, e: Any) -> bool:
        if not isinstance(e, s.FnCall) or e.fn == "slice":
            return False
        callee = self.sigs.get(e.fn)
        return callee is not None and elem(callee.ret) is not None

    # a slice in memory: the field of a struct

    def field(self, e: Any) -> str | None:
        """The element type of `v.name`, `p[i].name`, a field that is a slice."""
        match e:
            case s.Name(ident) if "." in ident and ident not in self.slices:
                base, *steps = ident.split(".")
                kind = self.kinds.get(base, "")
            case s.Index(base, _, path) if path:
                steps = path.split(".")
                kind = self.kinds.get(base, "") or f"ptr<{self.arrays.get(base, ('',))[0]}>"
                if base in self.slices:
                    kind = self.slices[base]
                elif kind.startswith("ptr<"):
                    kind = kind[4:-1]
                elif kind.startswith("["):
                    kind = kind[1:].split(";")[0].strip()
            case _:
                return None
        for step in steps:
            kind = self.structs.get(kind, {}).get(step, "")
        return elem(kind)

    @staticmethod
    def word(place: s.Name | s.Index, which: str) -> s.Name | s.Index:
        if isinstance(place, s.Name):
            return s.Name(f"{place.ident}.{which}")
        return replace(place, field=f"{place.field}.{which}")

    def write(self, place: s.Name | s.Index, op: str, value: Any, line: int) -> list[s.Stmt]:
        """p[i].name = a slice: its two words, read before the first is written (p[i].name = p[i].name[1..])."""
        if op not in ("", "copy"):
            raise self.error(line, f"{place} {op}= ... : une tranche se remplace entière")
        self.fields += 1
        held = f"__s{self.fields}"
        ptr, length = s.Name(ptr_name(held)), s.Name(len_name(held))
        out: list[s.Stmt] = [
            s.VarDecl(ptr.ident, f"ptr<{self.field(place)}>", line),
            s.VarDecl(length.ident, U64, line),
        ]
        if self.returns_slice(value):
            out.append(s.Assign(s.Values((ptr, length)), "", self.expr(value, line), line))
        else:
            p, n = (self.expr(x, line) for x in self.value(value, line))
            out = [replace(out[0], init=p), replace(out[1], init=n)]
        where = self.expr(self.word(place, "ptr"), line), self.expr(self.word(place, "len"), line)
        return [*out, s.Assign(where[0], "", ptr, line), s.Assign(where[1], "", length, line)]

    def part(self, name: str) -> tuple[str, str] | None:
        base, part = split(name)
        return (base, part) if part and base in self.slices else None

    # slice values: (pointer expression, length expression)

    def value(self, e: Any, line: int) -> tuple[s.Expr, s.Expr]:
        match e:
            case s.Name(name) if name in self.slices:
                return s.Name(ptr_name(name)), self.constant.get(name, s.Name(len_name(name)))
            case s.Name() | s.Index() if self.field(e) is not None:
                return self.word(e, "ptr"), self.word(e, "len")
            case s.Range(base, lo, hi):
                return self.range(base, lo, hi, line)
            case s.FnCall("slice", args):
                if len(args) != 2:
                    raise self.error(line, f"{e} : slice(pointeur, longueur)")
                return args[0], args[1]
            case s.StrLit(text):
                return e, s.Imm(len(text.encode()))
        raise self.error(line, f"'{e}' n'est pas une tranche (a[lo..hi], slice(p, n), une variable slice<T>)")

    def inside(self, name: str) -> str:
        """The type of `r.pos.data`, r a struct held by value; "" when it is not one."""
        root, *path = name.split(".")
        kind = self.kinds.get(root, "")
        for part in path:
            kind = self.structs.get(kind, {}).get(part, "")
        return kind if path else ""

    def range(self, base: str, lo: Any, hi: Any, line: int) -> tuple[s.Expr, s.Expr]:
        if base in self.slices:
            ptr: str = ptr_name(base)
            end: s.Expr | None = self.constant.get(base, s.Name(len_name(base)))
        elif self.kinds.get(base, "").startswith("ptr<"):
            ptr, end = base, None
        elif (m := _ARRAY.fullmatch(self.kinds.get(base, ""))) is not None:
            ptr, end = base, _number(m.group(2))
        elif base in self.arrays:
            count = self.arrays[base][1]
            ptr, end = base, (_number(str(count)) if count is not None else None)
        elif (m := _ARRAY.fullmatch(self.inside(base))) is not None:  # r.data[..], an array in a struct
            ptr, end = base, _number(m.group(2))
        else:
            what = f"de type {self.kinds[base]}" if base in self.kinds else "inconnu"
            raise self.error(line, f"{base}[..] : '{base}' {what}, ni tranche, ni ptr<T>, ni tableau")
        if hi is None:
            if end is None:
                start = lo if lo is not None else ""
                raise self.error(line, f"{base}[{start}..] : la fin est nécessaire sur un pointeur")
            hi = end
        if lo is None or lo == s.Imm(0):
            if ptr == base and not self.kinds.get(base, "").startswith("ptr<"):  # an array: its first element
                return s.Ref(s.Index(base, s.Imm(0))), hi
            return s.Name(ptr), hi
        length = s.Imm(hi.value - lo.value) if isinstance(hi, s.Imm) and isinstance(lo, s.Imm) else s.BinOp("-", hi, lo)
        return s.Ref(s.Index(ptr, lo)), length

    # expressions

    def expr(self, e: Any, line: int) -> Any:
        if isinstance(e, tuple):
            return tuple(self.expr(x, line) for x in e)
        match e:
            case s.FnCall(fn, args) if (callee := self.sigs.get(fn)) is not None and _takes_slices(callee):
                pairs = sum(1 for p in callee.params if elem(p.kind) is not None and p.length is None)
                if pairs and len(args) == len(callee.params) + pairs:  # each slice as (pointer, length): the old form
                    return replace(e, args=tuple(self.expr(a, line) for a in args))
                out: list[s.Expr] = []
                for j, a in enumerate(args):
                    if j < len(callee.params) and elem(callee.params[j].kind) is not None:
                        if self.returns_slice(a):
                            raise self.error(line, f"{a} : range d'abord la tranche dans une variable")
                        p, n = self.value(a, line)
                        if callee.params[j].length is not None:  # slice<T, n>: its pointer, its length proven
                            out.append(self.expr(p, line))
                        else:
                            out += [self.expr(p, line), self.expr(n, line)]
                    else:
                        out.append(self.expr(a, line))
                return replace(e, args=tuple(out))
            case s.FnCall(fn, args) if (callee := self.sigs.get(fn)) is not None and self.fills_a_pair(callee, args):
                return self.pairs(e, callee, line)
            case s.FnCall("slice", _) if "slice" not in self.sigs:
                raise self.error(line, f"{e} : une tranche, seulement dans var, =, return ou un argument slice<T>")
            case s.Range():
                raise self.error(line, f"{e} : une tranche, seulement dans var, =, return ou un argument slice<T>")
            case s.Name(name) if name in self.slices:
                raise self.error(line, f"'{name}' est une tranche : {name}.ptr, {name}.len ou {name}[i]")
            case s.Name() | s.Index() if self.field(e) is not None:
                raise self.error(
                    line, f"'{e}' est une tranche : {e}.ptr, {e}.len, ou var t: slice<{self.field(e)}> = {e}"
                )
            case s.Chained(inner=inner) if (of := self.field(inner)) is not None:
                if self.modes[-1] == "check":
                    raise self.error(line, f"bounds(check) : {e} : range d'abord {inner} dans une variable slice<{of}>")
                return replace(e, inner=self.expr(self.word(inner, "ptr"), line), index=self.expr(e.index, line))  # type: ignore[arg-type]
            case s.Name(name) if (part := self.part(name)) is not None:
                base, which = part
                if which == "len":
                    return self.constant.get(base, s.Name(len_name(base)))
                return s.Name(ptr_name(base))
            case s.Index(base, index, path) if (of := self.field(s.Name(base))) is not None:  # v.text[i]
                inner = s.Name(base)
                if self.modes[-1] == "check":
                    raise self.error(line, f"bounds(check) : {e} : range d'abord {inner} dans une variable slice<{of}>")
                return s.Chained(self.expr(self.word(inner, "ptr"), line), self.expr(index, line), path)
            case s.Index(base, index, _):
                b = self.part(base)
                if base in self.slices or (b is not None and b[1] == "ptr"):
                    return replace(e, base=ptr_name(base if b is None else b[0]), index=self.expr(index, line))
            case s.MemTerm(name=name) if name is not None and (part := self.part(name)) is not None:
                base, which = part
                if which == "len":
                    raise self.error(line, f"[{name}] : {name} n'est pas une adresse")
                return replace(e, name=ptr_name(base))
        from dataclasses import fields, is_dataclass  # noqa: PLC0415

        if is_dataclass(e) and not isinstance(e, type):
            changed = {}
            for fld in fields(e):
                old = getattr(e, fld.name)
                if is_dataclass(old) or isinstance(old, tuple):
                    new = self.expr(old, line)
                    if new is not old and new != old:
                        changed[fld.name] = new
            return replace(e, **changed) if changed else e
        return e


def _guards(body: tuple[s.Stmt, ...], target: Any, around: list[Any]) -> list[Any] | None:
    """The conditions true where target runs, when it is the first statement of body or of an arm
    of an if (no loop in between): around, and each if's condition (or its contrary, else arm)."""
    if body and body[0] is target:
        return around
    for st in body:
        if isinstance(st, s.If) and not st.comptime:
            then = _guards(st.then, target, around + (refine.conjuncts(st.cond) or []))
            if then is not None:
                return then
            other = _guards(st.orelse, target, around + (refine.contrary(st.cond) or []))
            if other is not None:
                return other
    return None


def _leaves_turn(body: tuple[s.Stmt, ...]) -> bool:
    """body may end a turn early: a break or continue of its own (not an inner loop's), a goto, a
    label."""
    if any(isinstance(n, (s.Goto, s.Label)) for n in _nodes(body)):
        return True

    def own(node: Any) -> bool:
        match node:
            case s.Break() | s.Continue():
                return True
            case _ if isinstance(node, _LOOPS):
                return False
            case tuple() | list():
                return any(own(x) for x in node)
            case s.If():
                return own(node.then) or own(node.orelse)
        return False

    return own(body)


def _above(e: Any) -> Any:
    """A value at least e (unsigned) without / or >> by a constant: e / c <= e."""
    match e:
        case s.BinOp("/" | ">>", lhs, s.Imm()):
            return _above(lhs)
    return e


def _valued(e: Any) -> bool:
    """Names, constants, + - * and / or >> by a constant: a value the facts can speak of."""
    match e:
        case s.Name() | s.Imm():
            return True
        case s.BinOp("+" | "-" | "*", lhs, rhs):
            return _valued(lhs) and _valued(rhs)
        case s.BinOp("/" | ">>", lhs, s.Imm()):
            return _valued(lhs)
    return False


def _put(e: Any, name: str, value: Any) -> Any:
    """e, value in place of the name."""
    match e:
        case s.Name(n) if n == name:
            return value
        case s.BinOp(op, lhs, rhs):
            return s.BinOp(op, _put(lhs, name, value), _put(rhs, name, value))
    return e


def _unwrapped(goal: refine.Fact) -> list[refine.Fact] | None:
    """`k + n <= len` (atoms) as two tests that cannot wrap: n <= len, then k <= len - n."""
    match goal:
        case refine.Fact(s.BinOp("+", k, n), "<=", top) if refine.atom(k) and refine.atom(n) and refine.atom(top):
            return [refine.Fact(n, "<=", top), refine.Fact(k, "<=", s.BinOp("-", top, n))]
    return None


def _summands(e: Any) -> list[Any]:
    """The terms of a sum (a + b + c)."""
    if isinstance(e, s.BinOp) and e.op == "+":
        return _summands(e.lhs) + _summands(e.rhs)
    return [e]


def _conjuncts(c: Any) -> list[Any]:
    """The sides of a && chain, left to right."""
    if isinstance(c, s.BoolOp) and c.op == "&&":
        return _conjuncts(c.lhs) + _conjuncts(c.rhs)
    return [c]


def _accesses(node: Any, slices: dict[str, str]) -> list[s.Index]:
    """The elements of slices read or written in node, inner ones first (a[b[i]]: b[i], then a[...])."""
    out: list[s.Index] = []

    def visit(n: Any) -> None:
        if isinstance(n, (tuple, list)):
            for x in n:
                visit(x)
        elif hasattr(n, "__dataclass_fields__") and not isinstance(n, type):
            for k in n.__dataclass_fields__:
                visit(getattr(n, k))
            if isinstance(n, s.Index) and n.base in slices:
                out.append(n)

    visit(node)
    return out


def _plain(e: Any) -> bool:
    """Names, constants, + - *: a length that is a fact on the integers."""
    match e:
        case s.Name() | s.Imm():
            return True
        case s.BinOp(op, lhs, rhs):
            return op in ("+", "-", "*") and _plain(lhs) and _plain(rhs)
    return False


def _ranges(node: Any) -> list[s.Range]:
    """The sub-slices a[lo..hi] taken in node."""
    return [n for n in _nodes(node) if isinstance(n, s.Range)]


def _offset(index: Any, var: str) -> int | None:
    """k when index is var + k (k >= 0), else None."""
    match index:
        case s.Name(ident) if ident == var:
            return 0
        case s.BinOp("+", s.Name(ident), s.Imm(k)) | s.BinOp("+", s.Imm(k), s.Name(ident)) if ident == var and k >= 0:
            return k
    return None


def _writes(node: Any, name: str) -> bool:
    """node may change the variable (or the slice) `name`: assigned, its address taken, named
    by an instruction, or a loop variable."""
    for n in _nodes(node):
        match n:
            case s.Assign(target=s.Name(ident)) if ident == name:
                return True
            case s.Assign(target=s.Values(items)) if s.Name(name) in items:
                return True
            case s.Ref(s.Name(ident)) if ident == name:
                return True
            case s.Instr(operands=ops) if s.Name(name) in ops:
                return True
            case s.Reduction(target=t) if t == name:
                return True
            case s.Reduction(var=v) | s.ForEach(var=v) if v == name:
                return True
            case s.VarDecl(name=v) if v == name:
                return True
    return False


_LOOPS = (s.Loop, s.While, s.For, s.ForEach, s.Reduction, s.ComptimeFor)


def _before_write(body: tuple[s.Stmt, ...], var: str) -> set[int] | None:
    """The ids of the slice accesses a loop body evaluates before its first write of var (there,
    var still satisfies the loop condition). None when var is written inside an inner loop,
    or through a label or a goto (the order of the text is not the order of execution)."""
    out: set[int] = set()
    written = False

    def walk(stmts: tuple[s.Stmt, ...]) -> bool:
        nonlocal written
        for st in stmts:
            if isinstance(st, (*_LOOPS, s.Goto, s.Label)) and _writes(st, var):
                return False
            fields_ = [getattr(st, f) for f in getattr(st, "__dataclass_fields__", {})]
            own = [x for x in fields_ if not _is_block(x) and not isinstance(x, tuple | list)]
            own += [x for x in fields_ if isinstance(x, tuple) and not _is_block(x) and not _arms(x)]
            if not written:
                out.update(id(n) for n in _nodes(own) if isinstance(n, s.Index))
            for x in fields_:
                if _is_block(x) and not walk(x):
                    return False
                if _arms(x) and not all(walk(a.body) for a in x):
                    return False
            blocks = any(_is_block(x) or _arms(x) for x in fields_)
            if not blocks and _writes(st, var):  # the blocks' own writes: seen by walk
                written = True
        return True

    return out if walk(body) else None


def _arms(x: Any) -> bool:
    return isinstance(x, tuple) and bool(x) and all(isinstance(a, s.Arm) for a in x)


def _is_refined(f: s.Function) -> bool:
    return any(p.length is not None or p.where for p in f.params)


def _takes_slices(f: s.Function) -> bool:
    return any(elem(p.kind) for p in f.params)


def _number(text: str) -> s.Expr:
    return s.Imm(int(text)) if text.isdigit() else s.Name(text)


def _is_block(x: Any) -> bool:
    return isinstance(x, tuple) and bool(x) and isinstance(x[0], _STMTS)


def _nodes(node: Any) -> list[Any]:
    out: list[Any] = []
    stack = [node]
    while stack:
        n = stack.pop()
        out.append(n)
        if isinstance(n, (tuple, list)):
            stack.extend(n)
        elif hasattr(n, "__dataclass_fields__") and not isinstance(n, type):
            stack.extend(getattr(n, k) for k in n.__dataclass_fields__)
    return out


_STMTS: tuple[type, ...] = typing.get_args(s.Stmt.__value__)  # every kind of statement
