"""Raw pointer operations, and the `unsafe` that says they are written on purpose (#696, step 1).

A `ptr<T>` carries no length: `bounds(check)`, the refinements and `index<lo..hi>` see only slices.
Three operations reach memory the compiler knows nothing about:

- `p[i]` on a `ptr<T>`, and `&p[k]`: an element at any distance from p (`p[0]`, the value p points
  to, is not counted: it is as safe as p);
- `ptr<T>(e)` from a number: any address (`ptr<T>(0)`, the null pointer, is not counted).

Each is listed in f.raw with its line and whether it is inside `unsafe { ... }` or an `@unsafe fn`.
Outside, it is a warning in a file that declares `@safety(ptr)` (sema.front): opt-in for now, the
time for the std and the examples to move theirs into unsafe blocks, a file at a time; the default
later, then an error. `cpu-lang check` always lists the blocks and the accesses, the surface to
audit. A test is not checked: it pokes memory on purpose.

A pointer of known origin is not raw (step 2): `var p: ptr<T> = &a[k]`, `&a.ptr[k]` or `a.ptr`,
a a slice of T, where p, a and the names of k are never written again; `a.ptr` itself, and
`slice(&a[k], n)` written in place. `p[i]` is then `a[k + i]`, `p[lo..hi]` is `a[k + lo..k + hi]`
and `slice(p, n)` is `a[k..k + n]`: under bounds(check) they are rewritten so, and slices.py
proves or tests them as its own (elsewhere the code stays as written, as a slice's accesses are
not checked there either). `slice(p, n)` and `p[lo..hi]` on a pointer of unknown origin are raw:
the length they give is believed.

Checked on the functions as written, after generics.instantiate (a ptr<T> has its T) and before
the passes that build addresses of their own (parser.expand_module)."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping

from cpu_lang import pointers, refine, slices
from cpu_lang import syntax as s


def mark(module: s.Module) -> s.Module:
    """Each function with its raw pointer operations in f.raw."""
    structs = {st.name: dict(st.fields) for st in module.structs}
    results = {f.name: f.ret for f in [*module.functions, *module.externs]}
    outside = {g.name: f"[{g.kind}]" if g.count is not None or g.size is not None else g.kind for g in module.globals}
    sizes = {g.name: g for g in [*module.functions, *module.externs] if slices.sized(g) is not None}
    marked = frozenset(f.name for f in module.functions if f.unsafe)  # a call to one is raw too
    contracts = _contracts(module)
    from cpu_lang import exprs  # noqa: PLC0415 (exprs imports the passes)

    # the sizes of the structs of this module, not those the process happened to lay out before (#930);
    # the unions wait for their tags (enums.resolve, later): a struct holding one has no size yet
    laid = _BASE_SIZES | exprs.struct_sizes([st for st in module.structs if not st.params and not st.union])
    functions = []
    for f in module.functions:
        if f.extern:
            functions.append(f)
            continue
        kinds = outside | {p.name: p.kind for p in f.params} | pointers._declared(f.body)
        origins, blocks = _origins(f, kinds, sizes)
        found = _Raw(pointers._Checker(structs, results, kinds), origins, marked, contracts, sizes=laid)
        found.visit(f.body, f.line)
        admitted = f.unsafe or f.trusted is not None
        raw = tuple((line, text, admitted or inside(f, line)) for line, text in dict.fromkeys(found.seen))
        held = {p.name for p in f.params if p.name in blocks}  # p: ptr<T> { p.len >= n }: p.block at bounds(check)
        derive = _Derive(origins, kinds, blocks, params=held, contracts=contracts)
        body = derive.block(f.body, ["off"]) if origins or _inline(f.body, kinds) or contracts else f.body
        changed = raw or f.raw or body is not f.body
        functions.append(dataclasses.replace(f, raw=raw, body=body) if changed else f)
    return dataclasses.replace(module, functions=functions)


type Origin = tuple[str, s.Expr]  # p = &a[k]: (a, k), a a slice


def _contracts(module: s.Module) -> dict[str, dict[int, s.Expr]]:
    """The functions with a parameter p: ptr<T> { p.len >= n } (#696): which ones, and n."""
    out: dict[str, dict[int, s.Expr]] = {}
    for g in [*module.functions, *module.externs]:
        held = {i: n for i, p in enumerate(g.params) if (n := slices.contracted(p)) is not None}
        if held:
            out[g.name] = held
    return out


def _slice(kinds: dict[str, str], name: str) -> str | None:
    """The element type of a slice variable."""
    kind = kinds.get(name, "")
    return kind[6:-1].split(",")[0].strip() if kind.startswith("slice<") and kind.endswith(">") else None


def origin(e: object, kinds: dict[str, str]) -> tuple[str, s.Expr, str] | None:
    """`&a[k]`, `&a.ptr[k]`, `a.ptr`, a a slice: (a, k, its element type)."""
    match e:
        case s.Ref(s.Index(base, k, None)) if _pure(k):
            a = base.removesuffix(".ptr")
            elem = _slice(kinds, a)
            return (a, k, elem) if elem is not None else None
        case s.Name(name) if name.endswith(".ptr") and (elem := _slice(kinds, name[:-4])) is not None:
            return name[:-4], s.Imm(0), elem
    return None


def root(base: str, origins: dict[str, Origin], kinds: dict[str, str]) -> Origin | None:
    """The slice a pointer variable comes from, and where in it: p = &a[k], or a.ptr itself."""
    if base in origins:
        return origins[base]
    return (base[:-4], s.Imm(0)) if base.endswith(".ptr") and _slice(kinds, base[:-4]) is not None else None


def _pure(k: object) -> bool:
    """Names, constants, + - *: a value that stays what it was while its names are not written."""
    match k:
        case s.Name() | s.Imm():
            return True
        case s.BinOp(op, lhs, rhs):
            return op in ("+", "-", "*") and _pure(lhs) and _pure(rhs)
    return False


def _origins(
    f: s.Function, kinds: dict[str, str], sizes: dict[str, s.Function]
) -> tuple[dict[str, Origin], dict[str, tuple[str, s.Expr]]]:
    """`var p: ptr<T> = &a[k]` (a a slice of T), where p, a and the names of k are never written
    again: p[i] is a[k + i] (#696, step 2). `var p: ptr<T> = alloc_or_exit(T, h, n)`, its result
    `-> r: ptr<T> { r.len == n }` under @trusted: p comes from the slice p.block = slice(p, n),
    declared after p under bounds(check) (blocks: p -> (T, n))."""
    written = _written(f.body)
    out: dict[str, Origin] = {}
    blocks: dict[str, tuple[str, s.Expr]] = {}
    for p in f.params:  # p: ptr<T> { p.len >= n }: p comes from p.block = slice(p, n), its callers prove it
        n = slices.contracted(p)
        if n is not None and p.name not in written and not ({x.split(".")[0] for x in refine.names(n)} & written):
            out[p.name] = (f"{p.name}.block", s.Imm(0))
            blocks[p.name] = (p.kind.removeprefix("mut ")[4:-1], n)
    for st in _all(f.body):
        if not (isinstance(st, s.VarDecl) and st.init is not None and st.name not in written):
            continue
        if isinstance(st.init, s.FnCall) and (g := sizes.get(st.init.fn)) is not None and st.kind == g.ret:
            size = _given(g, st.init)
            if size is not None and not ({n.split(".")[0] for n in refine.names(size)} & written):
                out[st.name] = (f"{st.name}.block", s.Imm(0))
                blocks[st.name] = (st.kind[4:-1], size)
            continue
        found = origin(st.init, kinds)
        if found is None or st.kind != f"ptr<{found[2]}>":
            continue
        a, k, _ = found
        if a not in written and not ({n.split(".")[0] for n in refine.names(k)} & written):
            out[st.name] = (a, k)
    return out, blocks


def _given(g: s.Function, call: s.FnCall) -> s.Expr | None:
    """g's size, `r.len == n`, with the call's arguments in place of g's parameters; None when an
    argument it needs is not a plain value."""
    size = slices.sized(g)
    if size is None or len(call.args) != len(g.params):
        return None
    args = {p.name: a for p, a in zip(g.params, call.args, strict=True)}

    def put(e: s.Expr) -> s.Expr | None:
        match e:
            case s.Name(name) if name in args:
                return args[name] if _pure(args[name]) else None
            case s.Name() | s.Imm():
                return None if isinstance(e, s.Name) else e
            case s.BinOp(op, lhs, rhs):
                x, y = put(lhs), put(rhs)
                return None if x is None or y is None else s.BinOp(op, x, y)
        return None

    return put(size)


def _written(body: object) -> set[str]:
    """The variables an assignment, an instruction, a loop or an address taken may change."""
    out: set[str] = set()
    for n in _all(body):
        match n:
            case s.Assign(target=s.Name(name)):
                out.add(name.split(".")[0])
            case s.Assign(target=s.Values(items)):
                out |= {x.ident.split(".")[0] for x in items if isinstance(x, s.Name)}
            case s.Instr(operands=ops):
                out |= {x.ident.split(".")[0] for x in ops if isinstance(x, s.Name)}
            case s.Ref(s.Name(name)):
                out.add(name.split(".")[0])
            case s.ForEach(var=var) | s.Reduction(var=var):
                out.add(var)
    return out


def _inline(body: object, kinds: dict[str, str]) -> bool:
    """Whether some slice(&a[k], n) takes its address straight from a slice."""
    return any(
        isinstance(n, s.FnCall) and n.fn == "slice" and len(n.args) == 2 and origin(n.args[0], kinds) is not None
        for n in _all(body)
    )


def _plus(k: s.Expr, x: s.Expr | None) -> s.Expr:
    if x is None or x == s.Imm(0):
        return k
    return x if k == s.Imm(0) else s.BinOp("+", k, x)


@dataclasses.dataclass
class _Derive:
    """Under bounds(check), the accesses through a pointer of known origin written on the slice
    it comes from: `p[i]` is `a[k + i]`, `slice(p, n)` is `a[k..k + n]`, so slices.py proves or
    tests them as its own. Elsewhere the code stays as it is."""

    origins: dict[str, Origin]
    kinds: dict[str, str]
    blocks: dict[str, tuple[str, s.Expr]] = dataclasses.field(default_factory=dict)
    declared: set[str] = dataclasses.field(default_factory=set)  # the p.block declared so far
    params: set[str] = dataclasses.field(default_factory=set)  # parameters whose p.block comes at bounds(check)
    contracts: dict[str, dict[int, s.Expr]] = dataclasses.field(default_factory=dict)

    def block(self, body: tuple[s.Stmt, ...], modes: list[str]) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        for st in body:
            if isinstance(st, s.BoundsMode):
                if st.mode == "end":
                    modes.pop()
                else:
                    modes.append(st.mode)
                out.append(st)
                if st.mode == "check":
                    out += [self.whole(p, st.line) for p in sorted(self.params - self.declared)]
                continue
            out.append(self.statement(st, modes))
            if isinstance(st, s.VarDecl) and st.name in self.blocks and modes[-1] == "check":
                out.append(self.whole(st.name, st.line))
        return tuple(out)

    def whole(self, name: str, line: int) -> s.VarDecl:
        """var p.block: slice<T> = slice(p, n): the block p points to, as a slice."""
        elem, size = self.blocks[name]
        self.declared.add(name)
        return s.VarDecl(f"{name}.block", f"slice<{elem}>", line, init=s.FnCall("slice", (s.Name(name), size)))

    def statement(self, st: s.Stmt, modes: list[str]) -> s.Stmt:
        if not dataclasses.is_dataclass(st):
            return st
        changes: dict[str, object] = {}
        for fld in dataclasses.fields(st):
            x = getattr(st, fld.name)
            y: object
            if isinstance(x, tuple) and x and all(dataclasses.is_dataclass(y) for y in x) and _stmts(x):
                y = self.block(x, modes)
            elif modes[-1] == "check":
                y = self.expr(x)
            else:
                continue
            if y is not x:
                changes[fld.name] = y
        return dataclasses.replace(st, **changes) if changes else st  # type: ignore[arg-type]

    def expr(self, e: object) -> object:
        match e:
            case s.Index(base, k, fld) if (o := self.root(base)) is not None:
                a, at = o
                return s.Index(a, _plus(at, self.expr(k)), fld)  # type: ignore[arg-type]
            case s.Range(base, lo, hi) if (o := self.root(base)) is not None and hi is not None:
                a, at = o
                return s.Range(a, _plus(at, self.expr(lo)), _plus(at, self.expr(hi)))  # type: ignore[arg-type]
            case s.FnCall("slice", (p, n)) if (o := self.of(p)) is not None:
                a, at = o
                return s.Range(a, None if at == s.Imm(0) else at, _plus(at, self.expr(n)))  # type: ignore[arg-type]
            case s.FnCall(fn, args) if fn in self.contracts:  # g(q), g(p: ptr<T> { p.len >= n }): g(&a.ptr[k])
                held = self.contracts[fn]
                given = tuple(self.given(x) if i in held else self.expr(x) for i, x in enumerate(args))
                return dataclasses.replace(e, args=given)  # type: ignore[arg-type]
        if isinstance(e, tuple):
            items = tuple(self.expr(x) for x in e)
            return items if any(x is not y for x, y in zip(items, e, strict=True)) else e
        if dataclasses.is_dataclass(e) and not isinstance(e, type):
            changes = {f.name: self.expr(getattr(e, f.name)) for f in dataclasses.fields(e)}
            changes = {k: v for k, v in changes.items() if v is not getattr(e, k)}
            return dataclasses.replace(e, **changes) if changes else e
        return e

    def given(self, x: s.Expr) -> s.Expr:
        """A pointer of known origin given for p: ptr<T> { p.len >= n }, written `&a.ptr[k]` (or a.ptr): the
        same address, no a[k] test of its own (k == a.len is fine for n == 0), slices.py proves k + n <= a.len."""
        if not isinstance(x, (s.Name, s.Ref)) or origin(x, self.kinds) is not None:
            return x  # &a[k], a.ptr: slices.py reads them as they are
        o = self.of(x)
        if o is None:
            return x
        a, at = o
        return s.Name(f"{a}.ptr") if at == s.Imm(0) else s.Ref(s.Index(f"{a}.ptr", at, None))

    def of(self, p: object) -> Origin | None:
        if isinstance(p, s.Name) and p.ident in self.origins:
            return self.usable(p.ident)
        if isinstance(p, s.Ref) and isinstance(p.target, s.Index) and p.target.field is None:  # &p[k], p known
            o = self.usable(p.target.base)
            if o is not None and _pure(p.target.index):
                return o[0], _plus(o[1], p.target.index)
        found = origin(p, self.kinds)
        return (found[0], found[1]) if found is not None else None

    def root(self, base: str) -> Origin | None:
        return self.usable(base) if base in self.origins else root(base, {}, self.kinds)

    def usable(self, name: str) -> Origin | None:
        """p's origin, once the slice it comes from exists here (p.block: declared after p)."""
        if name not in self.origins or (name in self.blocks and name not in self.declared):
            return None
        return self.origins[name]


def _stmts(x: tuple[object, ...]) -> bool:
    return isinstance(x[0], _STMT_LIKE)


def verdict(why: str) -> str | None:
    """What a site of slices.py (f.sites) says: "prouvé" (a proof, a rule: no check), "testé" (a test
    at run time, kept), None (said for the reader: how a find is vectorized)."""
    if "non prouvé" not in why and (re.search(r"\bprouvée?\b", why) or "aucune vérification" in why):
        return "prouvé"
    if re.search(r"\b(testée?|gardée?)\b", why) or "non prouvé" in why:
        return "testé"
    return None


def inside(f: s.Function, line: int) -> bool:
    """Whether the line is in one of f's unsafe { } blocks."""
    return any(lo <= line <= hi for lo, hi in f.unsafe_blocks)


def outside(f: s.Function) -> list[tuple[int, str]]:
    """f's raw pointer operations outside unsafe: the warnings."""
    return [(line, text) for line, text, safe in f.raw if not safe]


@dataclasses.dataclass
class _Raw:
    types: pointers._Checker
    origins: dict[str, Origin] = dataclasses.field(default_factory=dict)
    marked: frozenset[str] = frozenset()  # the @unsafe functions
    contracts: dict[str, dict[int, s.Expr]] = dataclasses.field(default_factory=dict)
    seen: list[tuple[int, str]] = dataclasses.field(default_factory=list)
    sizes: Mapping[str, int] = dataclasses.field(default_factory=dict)  # element type -> bytes (_size)

    def visit(self, node: object, line: int) -> None:
        at = getattr(node, "line", None)
        line = at if isinstance(at, int) and at > 0 else line
        match node:
            case s.Index(base) | s.Ref(s.Index(base)) | s.Range(base) if root(base, self.origins, self.types.kinds):
                pass  # p = &a[k]: p[i] is a[k + i], an element of a slice; a.ptr[i] is a[i]
            case s.Range(base) if self.pointer(s.Name(base)):
                self.seen.append((line, str(node)))
            case s.FnCall("slice", (p, _)) if self.pointer(p) and not self.derived(p):
                self.seen.append((line, str(node)))
            case s.FnCall(fn) if fn in self.marked:  # @unsafe is catching: its caller writes unsafe too
                self.seen.append((line, str(node)))
            case s.FnCall(fn, args) if fn in self.contracts and any(
                i < len(args) and not self.derived(args[i]) for i in self.contracts[fn]
            ):  # g(p: ptr<T> { p.len >= n }) given a pointer of unknown origin: nothing proves p.len >= n
                self.seen.append((line, str(node)))
            case s.Ref(s.Index(base, index) as e) if self.pointer(s.Name(base)) and not _zero(index):
                self.seen.append((line, f"&{e}"))
                self.visit(index, line)
                return
            case s.Index(base, index) if self.pointer(s.Name(base)) and not _zero(index):
                self.seen.append((line, str(node)))
            case s.Chained(inner, index) if self.pointer(inner) and not _zero(index):
                self.seen.append((line, str(node)))
            case s.Convert(kind, arg) if kind.startswith("ptr") and not _zero(arg) and not self.address(arg):
                self.seen.append((line, str(node)))
            case s.Convert(kind, arg) if self.widened(kind, arg):  # ptr<u64>(p), p: ptr<u8>: p[0] reads 8 bytes
                self.seen.append((line, str(node)))
        for x in pointers._parts(node):
            self.visit(x, line)

    def derived(self, p: object) -> bool:
        """p comes from a slice: a pointer of known origin, or &a[k] written there."""
        if isinstance(p, s.Ref) and isinstance(p.target, s.Index) and p.target.base in self.origins:
            return True  # &p[k], p of known origin
        return (isinstance(p, s.Name) and p.ident in self.origins) or origin(p, self.types.kinds) is not None

    def pointer(self, e: object) -> bool:
        kind = self.types.kind(e) or ""
        return kind.startswith("ptr<") and kind.endswith(">")

    def widened(self, kind: str, arg: object) -> bool:
        """`ptr<U>(p)`, p a ptr<T>, U larger than T (or either of unknown size): q[0] reads past what p
        points to. Same size (f32 as i32) or smaller (u64 as u8): the same bytes, or fewer (#696)."""
        were = self.types.kind(arg) or ""
        if not (kind.startswith("ptr<") and were.startswith("ptr<") and kind.endswith(">") and were.endswith(">")):
            return False
        new, old = _size(kind[4:-1], self.sizes), _size(were[4:-1], self.sizes)
        if new == 1:  # bytes: never past what p points to
            return False
        return kind != were and (new is None or old is None or new > old)

    def address(self, e: object) -> bool:
        """Whether e is already an address (a pointer read otherwise is not a new address)."""
        kind = self.types.kind(e) or ""
        return kind == "ptr" or kind.startswith(("ptr<", "slice<", "[", "?ptr")) or isinstance(e, (s.Ref, s.StrLit))


_LANES = re.compile(r"([iuf](?:8|16|32|64))x(\d+)")


# the numbers: their sizes never depend on what the process compiled before (exprs.ELEM_SIZE does)
_BASE_SIZES = {
    "u8": 1,
    "u16": 2,
    "u32": 4,
    "u64": 8,
    "i8": 1,
    "i16": 2,
    "i32": 4,
    "i64": 8,
    "f32": 4,
    "f64": 8,
    "bool": 1,
}


def _size(kind: str, sizes: Mapping[str, int]) -> int | None:
    """The size of an element type: a number, a vector, a struct of the module (`sizes`); None
    when unknown."""
    if (m := _LANES.fullmatch(kind)) is not None:
        lane = sizes.get(m.group(1))
        return None if lane is None else lane * int(m.group(2))
    return sizes.get(kind)


def _zero(e: object) -> bool:
    return isinstance(e, s.Imm) and e.value == 0


def report(
    raw: tuple[tuple[int, str, bool], ...], blocks: tuple[tuple[int, int], ...], unsafe: bool, trusted: str | None
) -> str | None:
    """What `cpu-lang check` says of a function: its unsafe blocks and its raw pointer operations."""
    if not raw and not blocks and not unsafe and trusted is None:
        return None
    parts = ["@unsafe"] if unsafe else []
    if trusted is not None:
        parts.append(f"@trusted (« {trusted} »)")
    if blocks:
        lines = ", ".join(f"l. {lo}" if lo == hi else f"l. {lo}-{hi}" for lo, hi in blocks)
        parts.append(f"{len(blocks)} bloc{'s' * (len(blocks) > 1)} unsafe ({lines})")
    inside = sum(safe for *_, safe in raw)
    if inside:
        where = "admise" if trusted is not None and not unsafe and not blocks else "dans unsafe"
        plural = "s" * (inside > 1)
        parts.append(f"{inside} opération{plural} brute{plural} {where}{plural if where == 'admise' else ''}")
    out = [(line, text) for line, text, safe in raw if not safe]
    if out:
        shown = ", ".join(f"l. {line} {text}" for line, text in out[:4]) + (", ..." if len(out) > 4 else "")
        parts.append(f"{len(out)} hors de unsafe : {shown}")
    return " ; ".join(parts)


def warnings(module: s.Module) -> list[tuple[int, str, s.Function]]:
    """The raw pointer operations outside unsafe in the functions of a file that declares @safety(ptr)."""
    out: dict[tuple[int, str], s.Function] = {}  # an instance of a generic: its lines once
    contracts = _contracts(module)
    for f in module.functions:
        for line, text in outside(f) if f.safety else []:
            why = _why(text, f, contracts)
            out.setdefault((line, f"{text} hors de unsafe : {why}, rien ne le vérifie ; écris-le dans unsafe {{ }}"), f)
    return [(line, msg, f) for (line, msg), f in out.items()]


def _why(text: str, f: s.Function, contracts: dict[str, dict[int, s.Expr]] | None = None) -> str:
    """Why a raw operation is one, for its warning."""
    if text.startswith("ptr<"):
        return "une adresse faite d'un nombre"
    if text.startswith("slice(") or ".." in text:
        return "une longueur crue sur parole"
    if (call := re.match(r"(\w+)\(", text)) is not None:
        if contracts and call.group(1) in contracts:
            return f"{call.group(1)} veut un pointeur de longueur connue (p.len >= n), venu d'une tranche"
        return f"{call.group(1)} est @unsafe"
    return "un ptr<T> ne porte pas de longueur"


_STMT_LIKE = (
    s.VarDecl, s.Assign, s.If, s.While, s.For, s.Loop, s.ForEach, s.Reduction, s.Return, s.CallStmt, s.Instr,
    s.BoundsMode, s.Break, s.Continue, s.Label, s.Goto, s.Match,
)  # fmt: skip


def _all(node: object) -> list[object]:
    """node and everything inside it."""
    out: list[object] = []
    stack = [node]
    while stack:
        n = stack.pop()
        out.append(n)
        stack.extend(pointers._parts(n))
    return out
