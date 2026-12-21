"""Iterators over slices, unfolded into index loops: nothing of them exists at run time.

    for x in a { ... }                      x is a[i]
    for (&o, x) in zip(c, a) { o = x * 2 }  o is the place c[i]: `o = ...` writes it
    for (i, x) in enumerate(a) { ... }      i is the index (a value)
    s = sum((x, y) in zip(a, b), unroll = 4) x * y

The forms, in this order (deterministic, one line of report per iterator):

- a reduction (sum, max, min, count): the generated reduction over `0..n`;
- a `for` whose body only assigns elements (`o = ...` on places): the vectorized element-wise
  loop `for i in 0..n` (its options: unroll, tail);
- any other `for`: a scalar loop `for (i = 0; i < n; i += 1)`, without options.

n is `a.len`. `zip` requires equal lengths: tested before the loop under bounds(check), assumed
otherwise; `zip_shortest` takes the smallest, once before the loop, without a branch
(`min`: cmp + cmov, csel on aarch64). Every element read or written is a[i] with
i < n <= a.len: no bounds check inside (R1). An empty slice runs no turn: the element-wise loop
without a rest is guarded by n != 0 (#666).

A name is a value: `x = ...` is an error that proposes `&x`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from cpu_lang import syntax as s


class IterError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


@dataclass(frozen=True)
class Unfolded:
    before: tuple[s.Stmt, ...]  # n = min(...) for zip_shortest
    loop: tuple[s.Stmt, ...]  # the loop itself (with its index declaration)
    var: str  # the index
    n: s.Name  # the number of elements: a.len, or the variable of zip_shortest
    equal: tuple[str, ...]  # zip: the slices whose length must equal seqs[0]'s
    report: str  # one line: the form chosen
    requires: tuple[Require, ...] = ()  # tested before the loop under bounds(check), assumed otherwise
    proven: tuple[tuple[str, str], ...] = ()  # (slice, index) read or written below its length


@dataclass(frozen=True)
class Require:
    """A condition on the lengths: `fails` holds when it does not (the trap's test). `what`:
    the harness's code (cl_shape), `a`, `b`: the two numbers it prints."""

    what: int
    fails: s.Cond
    a: s.Expr
    b: s.Expr
    text: str  # in the report: tested / assumed


SHAPE_CHUNKS, SHAPE_COMPACT = 1, 2


def unfold(
    st: s.ForEach | s.Reduction,
    slices: dict[str, str],
    result: str | None = None,
    kinds: dict[str, str] | None = None,
) -> Unfolded:
    """`slices`: each slice's element type; `result`: the type of a reduction's target;
    `kinds`: every declared name's type (chunks, tail = scalar: no vector in the body)."""
    it = st.source
    assert it is not None
    line = st.line
    for name in it.seqs:
        if name not in slices:
            raise IterError(f"{it} : '{name}' n'est pas une tranche (slice<T>)", line)
    _single_pass(st, it, line)
    var = it.binds[0][0] if it.kind == "enumerate" else f"it{line}.i"
    before: list[s.Stmt] = []
    lengths = [s.Name(f"{name}.len") for name in it.seqs]
    n = lengths[0]
    if it.kind == "zip_shortest":  # once, before the loop, without a branch: cmp + cmov (csel)
        smallest: s.Expr = lengths[0]
        for other in lengths[1:]:
            smallest = s.BinOp("min", smallest, other)
        n = s.Name(f"it{line}.n")
        before.append(s.VarDecl(n.ident, "u64", line, init=smallest))
    if it.kind == "chunks":
        return _chunks(st, it, n, before, slices, kinds=kinds or {})
    if isinstance(st, s.Reduction) and st.kind == "compact":
        return _compact(st, it, n, before, slices)
    elements = it.binds[1:] if it.kind == "enumerate" else it.binds
    seqs = it.seqs if it.kind not in ("each", "rev") else it.seqs * len(elements)
    places = {name for name, place in elements if place}
    values = {name for name, place in elements if not place}
    if it.kind == "enumerate":
        values.add(var)
    at = {name: s.Index(seq, s.Name(var)) for (name, _), seq in zip(elements, seqs, strict=True)}
    equal = it.seqs[1:] if it.kind == "zip" else ()
    when = _substitute(it.when, at) if it.when is not None else None
    if it.kind == "rev" and isinstance(st, s.Reduction) and st.kind == "find":
        return _find_last(st, it, at=at, n=n, var=var)
    if it.kind == "rev" and isinstance(st, s.Reduction) and st.kind in SEARCHES:  # any, all: the order is irrelevant
        it = replace(it, kind="each")
        st = replace(st, source=it)
    if it.kind == "rev" and isinstance(st, s.ForEach):
        return _reversed_for(st, it, at=at, n=n, when=when, values=values, places=places)
    if isinstance(st, s.Reduction) and st.kind in SEARCHES:
        return _search(st, it, at=at, n=n, before=before, equal=equal, slices=slices)
    if isinstance(st, s.Reduction) and st.kind == "fold":
        return _fold(st, it, at=at, n=n, when=when, before=before, equal=equal)
    if isinstance(st, s.Reduction):
        body = _substitute(st.body, at)
        how = ", rev : l'ordre ne change rien (réassocié de toute façon)" if it.kind == "rev" else ""
        if when is not None:
            body, masked = _masked(st.kind, when, body, result=result, it=it, line=line)
            how += masked
        red = replace(st, var=var, lo=s.Imm(0), hi=n, body=body, source=None)
        return Unfolded(tuple(before), (red,), var, n, equal, f"{st.kind}({it}) : {st.kind}({var} in 0..{n}){how}")
    body_stmts = tuple(_written(st.body, values, places, line))
    body_stmts = _substitute(body_stmts, at)
    elementwise = body_stmts and all(isinstance(x, s.Assign) and isinstance(x.target, s.Index) for x in body_stmts)
    if when is not None:  # a branch per element: no masked store generated
        if st.options:
            raise IterError(
                f"for {it} : un filtre suivi d'une écriture ne se vectorise pas (il faudrait un store masqué, ou "
                "compacter les éléments retenus) ; sans option, c'est une boucle scalaire avec un if",
                line,
            )
        assert isinstance(when, s.BinOp)
        body_stmts = (s.If(s.Cond(when.lhs, when.op, when.rhs, line), body_stmts, (), None, line),)
        elementwise = False
    if elementwise:
        loop = replace(st, var=var, lo=s.Imm(0), hi=n, body=body_stmts, source=None, may_be_empty=True)
        return Unfolded(tuple(before), (loop,), var, n, equal, f"for {it} : for {var} in 0..{n}, élément par élément")
    if st.options:
        opts = ", ".join(k for k, _ in st.options)
        raise IterError(
            f"for {it}, {opts} : les options demandent un corps qui n'affecte que des éléments (o = ...)", line
        )
    i = s.Name(var)
    loop_stmts: list[s.Stmt] = [s.VarDecl(var, "u64", line)]
    loop_stmts.append(
        s.For(
            s.Assign(i, "", s.Imm(0), line),
            s.Cond(i, "<", n, line),
            s.Assign(i, "+", s.Imm(1), line),
            body_stmts,
            st.expects,
            line,
        )
    )
    filtered = ", un if par élément (filtre)" if when is not None else ""
    return Unfolded(
        tuple(before),
        tuple(loop_stmts),
        var,
        n,
        equal,
        f"for {it} : boucle scalaire for ({var} = 0; {var} < {n}){filtered}",
    )


FLOATS = ("f32", "f64")
SEARCHES = ("find", "any", "all")
NEGATED = {"==": "!=", "!=": "==", "<": ">=", ">=": "<", ">": "<=", "<=": ">"}
SWAPPED = {"==": "==", "!=": "!=", "<": ">", ">": "<", "<=": ">=", ">=": "<="}
# The element types @vectorize compares by vectors (comptime.vectorized_while), and with what.
VECTOR_TESTS = {"f32": tuple(NEGATED), "f64": tuple(NEGATED)} | dict.fromkeys(("i32", "u32", "u8", "i8"), ("==", "!="))


def _search(
    st: s.Reduction,
    it: s.Iter,
    *,
    at: dict[str, s.Index],
    n: s.Name,
    before: list[s.Stmt],
    equal: tuple[str, ...],
    slices: dict[str, str],
) -> Unfolded:
    """find / any / all: a search loop, the one @vectorize turns into vectors where it can.

        k = find(x in a) x == c      k = 0 ; while (k < a.len && a[k] != c) { k += 1 }
        r = any(x in a) x == c       the same on an index of its own, then r = i < a.len
        r = all(x in a) x == c       while (i < a.len && a[i] == c) { i += 1 } ; r = i == a.len

    find gives a.len when nothing matches. The loop runs while the element does not match (find,
    any: the opposite comparison) or while it does (all). On floats the opposite of `x > 0` is
    `x <= 0`: a NaN stops the search as if it matched. The key (c) is a variable or the element
    of another slice (zip: a[k] == b[k], str_eq); a constant goes through a variable first."""
    line = st.line
    if it.when is not None:
        raise IterError(f"{st.kind}({it}) : un filtre s'écrit dans la comparaison (x > 0 && ...) : pas encore", line)
    if it.kind == "enumerate":
        raise IterError(f"{st.kind}({it}) : find donne déjà l'indice", line)
    body = _substitute(st.body, at)
    assert isinstance(body, s.BinOp)
    lhs, op, rhs = body.lhs, body.op, body.rhs
    mine = set(it.seqs)
    if not (isinstance(lhs, s.Index) and lhs.base in mine) and isinstance(rhs, s.Index) and rhs.base in mine:
        lhs, rhs, op = rhs, lhs, SWAPPED[op]
    if not isinstance(lhs, s.Index) or lhs.base not in mine:
        raise IterError(f"{st.kind}({it}) {st.body} : la comparaison lit un élément (x == c)", line)
    var = st.target if st.kind == "find" else f"it{line}.i"
    elem = slices[lhs.base]
    stmts = list(before)
    i = s.Name(var)
    if isinstance(rhs, s.Index):  # zip: the other slice's element, at the same index
        rhs = s.Index(rhs.base, i)
    elif not isinstance(rhs, s.Name):  # @vectorize takes a variable: the key, computed and broadcast once
        key = s.Name(f"it{line}.k")
        stmts.append(s.VarDecl(key.ident, elem, line, init=rhs))
        rhs = key
    if st.kind == "find":
        stmts.append(s.Assign(s.Name(var), "", s.Imm(0), line))
    else:
        stmts.append(s.VarDecl(var, "u64", line, init=s.Imm(0)))
    test = op if st.kind == "all" else NEGATED[op]
    vector = test in VECTOR_TESTS.get(elem, ())
    cond = s.BoolOp("&&", s.Cond(i, "<", n, line), s.Cond(s.Index(lhs.base, i), test, rhs, line))
    stmts.append(s.While(cond, (s.Assign(i, "+", s.Imm(1), line),), st.expects, line, vectorize=vector))
    if st.kind == "any":
        stmts.append(s.Assign(s.Name(st.target), "", s.BinOp("<", i, n), line))
    elif st.kind == "all":
        stmts.append(s.Assign(s.Name(st.target), "", s.BinOp("==", i, n), line))
    how = (
        "@vectorize while, un vecteur par test"
        if vector
        else f"while scalaire ({elem}, {test} : pas de comparaison vectorielle)"
    )
    report = f"{st.kind}({it}) : {how}, while ({var} < {n} && {lhs.base}[{var}] {test} {rhs})"
    return Unfolded((), tuple(stmts), var, n, equal, report)


def _fold(
    st: s.Reduction,
    it: s.Iter,
    *,
    at: dict[str, s.Index],
    n: s.Name,
    when: s.Expr | None,
    before: list[s.Stmt],
    equal: tuple[str, ...],
) -> Unfolded:
    """s = fold(x in a) s + x: the elements in their order, one by one, from the value s has
    before. Unlike sum, nothing is reassociated (no accumulators side by side, no vectors): the
    result is exactly the scalar loop's, and the chain through s is the loop's cost, visible as
    carried(s). Its options would reorder it: none."""
    line = st.line
    if st.options:
        opts = ", ".join(k for k, _ in st.options)
        raise IterError(
            f"fold({it}), {opts} : fold garde l'ordre des éléments ; sum réassocie (unroll : plusieurs "
            "accumulateurs, des vecteurs)",
            line,
        )
    var = f"it{line}.i"
    i = s.Name(var)
    body: tuple[s.Stmt, ...] = (s.Assign(s.Name(st.target), "", _substitute(st.body, at), line),)
    if when is not None:
        assert isinstance(when, s.BinOp)
        body = (s.If(s.Cond(when.lhs, when.op, when.rhs, line), body, (), None, line),)
    if it.kind == "rev":
        report = f"fold({it}) : boucle scalaire de la fin au début, une chaîne par {st.target}"
        return Unfolded(tuple(before), _downward(var, n, body, st.expects, line), var, n, equal, report)
    loop = s.For(
        s.Assign(i, "", s.Imm(0), line),
        s.Cond(i, "<", n, line),
        s.Assign(i, "+", s.Imm(1), line),
        body,
        st.expects,
        line,
    )
    report = f"fold({it}) : boucle scalaire dans l'ordre, une chaîne par {st.target} (carried({st.target}))"
    return Unfolded(tuple(before), (s.VarDecl(var, "u64", line), loop), var, n, equal, report)


def _masked(kind: str, when: s.BinOp, body: s.Expr, *, result: str | None, it: s.Iter, line: int) -> tuple[s.Expr, str]:
    """The body of a filtered reduction, without a branch: the comparison gives a mask (all ones
    where it holds), and the element is kept by an `and`.
      sum on floats : (x > 0) & x        vcmpps + vandps (vcmpss + vandps in the tail)
      sum on integers: keep(x > 0, x)    x loaded once, cmp, cmov of a zeroed register (csel)
      count          : (x > 0) & (body)  the two masks combined, then counted as before
    max and min have no neutral element to put in the lanes left out (-inf would need a load)."""
    if kind in ("max", "min"):
        raise IterError(
            f"{kind}({it}) : pas d'élément neutre pour les éléments écartés (il faudrait -inf / +inf en "
            "mémoire) ; pas encore",
            line,
        )
    if kind == "count":
        return s.BinOp("&", when, body), ", filtre : les deux masques combinés (vandps)"
    if result in FLOATS:
        return s.BinOp("&", when, body), ", filtre : masque vcmpps + vandps, sans branchement"
    return s.BinOp("keep", when, body), ", filtre : cmp + cmov depuis un registre à zéro, sans branchement"


def _single_pass(st: s.ForEach | s.Reduction, it: s.Iter, line: int) -> None:
    """A slice of the iterator passed whole to a call, in the body or the filter, would be read
    again at every element: a second pass hidden in the first."""
    parts: list[object] = [st.body]
    if it.when is not None:
        parts.append(it.when)
    for n in _nodes(parts):
        if isinstance(n, (s.FnCall, s.Call)):
            args = n.args if isinstance(n, s.FnCall) else (n.arg,)
            for a in args:
                if isinstance(a, s.Name) and a.ident in it.seqs:
                    shown = n.fn
                    raise IterError(
                        f"{it} : {shown}({a.ident}) lit toute la tranche à chaque élément (un double parcours) ; "
                        "calcule-le avant la boucle",
                        line,
                    )


def _written(body: tuple[s.Stmt, ...], values: set[str], places: set[str], line: int) -> tuple[s.Stmt, ...]:
    """The body, after refusing a write to a value."""
    for n in _nodes(body):
        target = n.target if isinstance(n, s.Assign) else None
        names = target.items if isinstance(target, s.Values) else (target,)
        for t in names:
            if isinstance(t, s.Name) and t.ident in values:
                where = getattr(n, "line", line)
                raise IterError(
                    f"{t.ident} = ... : {t.ident} est une valeur ; écris &{t.ident} pour écrire l'élément", where
                )
    return body


def _substitute(node: Any, at: Mapping[str, s.Index | s.Name]) -> Any:
    """Each bound name replaced by its element, a[i] (read or written)."""
    if isinstance(node, s.Name) and node.ident in at:
        return at[node.ident]
    if isinstance(node, tuple):
        return tuple(_substitute(x, at) for x in node)
    if hasattr(node, "__dataclass_fields__") and not isinstance(node, type):
        changed = {}
        for k in node.__dataclass_fields__:
            old = getattr(node, k)
            new = _substitute(old, at)
            if new is not old:
                changed[k] = new
        return replace(node, **changed) if changed else node
    return node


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


def _downward(
    var: str, n: s.Name, body: tuple[s.Stmt, ...], expects: tuple[s.Expect, ...], line: int
) -> tuple[s.Stmt, ...]:
    """i = n ; while (i > 0) { i -= 1 ; body }: from the last element to the first, i < n inside."""
    i = s.Name(var)
    step = s.Assign(i, "-", s.Imm(1), line)
    return (
        s.VarDecl(var, "u64", line, init=n),
        s.While(s.Cond(i, ">", s.Imm(0), line), (step, *body), expects, line),
    )


def _reversed_for(
    st: s.ForEach,
    it: s.Iter,
    *,
    at: dict[str, s.Index],
    n: s.Name,
    when: s.Expr | None,
    values: set[str],
    places: set[str],
) -> Unfolded:
    """for x in rev(a): a scalar loop from the end, the index decremented first (continue
    keeps working). No options: the vectorized forms go forward."""
    line = st.line
    if st.options:
        opts = ", ".join(k for k, _ in st.options)
        raise IterError(f"for {it}, {opts} : rev est une boucle scalaire, sans option", line)
    body = _substitute(tuple(_written(st.body, values, places, line)), at)
    if when is not None:
        assert isinstance(when, s.BinOp)
        body = (s.If(s.Cond(when.lhs, when.op, when.rhs, line), body, (), None, line),)
    var = f"it{line}.i"
    report = f"for {it} : boucle scalaire de la fin au début, while ({var} > 0) {{ {var} -= 1 ; ... }}"
    return Unfolded((), _downward(var, n, body, st.expects, line), var, n, (), report)


def _chunks(
    st: s.ForEach | s.Reduction,
    it: s.Iter,
    n: s.Name,
    before: list[s.Stmt],
    slices: dict[str, str],
    *,
    kinds: dict[str, str],
) -> Unfolded:
    """for (&o, v) in chunks<8>(c, a) { o = v * 2.0 }: whole vectors, k elements at a time.

        i = 0 ; while (i + k <= n) { v = a[i] (vmovups) ; o = c[i] ; body ; c[i] = o ; i += k }
        tail = mask (default): the last elements, fewer than k, once more under a mask:
            m = mask(n - i) ; v = a[i] masked (vmaskmovps: lanes off not read) ; body ;
            c[i] = o masked (lanes off not written)
        tail = scalar: the last elements one by one, the body on scalars (vmovss, vmulss):
            only when it reads and writes nothing but its names and scalars (no f32x8
            accumulator: its lanes would mix with a scalar)
        tail = none: n must be a multiple of k (tested under bounds(check), assumed otherwise)

    Each name is a vector variable (f32x8 for chunks<8> of f32): the body computes on whole
    vectors, its own accumulators included. Several slices advance together and must have
    the same length (like zip)."""
    line = st.line
    if not isinstance(st, s.ForEach):
        raise IterError(f"{st.kind}({it}) : chunks dans un for (le corps calcule sur des vecteurs)", line)
    elems = {slices[x] for x in it.seqs}
    if len(elems) != 1:
        raise IterError(f"for {it} : des tranches d'un même type ({', '.join(sorted(elems))})", line)
    (elem,) = elems
    vtype = f"{elem}x{it.k}"
    if vtype not in VECTORS:
        sizes = ", ".join(sorted(VECTORS))
        raise IterError(f"for {it} : pas de vecteur {vtype} ({sizes})", line)
    tail = "mask"
    for key, value in st.options:
        if key != "tail" or value not in ("mask", "scalar", "none"):
            raise IterError(f"for {it}, {key} = {value} : seulement tail = mask (défaut), scalar ou none", line)
        tail = str(value)
    for node in _nodes(st.body):
        if isinstance(node, (s.Break, s.Continue)):
            raise IterError(
                f"for {it} : break / continue dans chunks (le reste masqué refait le corps) : pas encore", line
            )
    var = f"it{line}.i"
    i = s.Name(var)
    names = {name: s.Name(f"it{line}.{name}") for name, _ in it.binds}
    values = {name for name, place in it.binds if not place}
    body = _substitute(tuple(_written(st.body, values, set(), line)), names)
    pairs = [(names[name], seq, place) for (name, place), seq in zip(it.binds, it.seqs, strict=True)]
    decls = [s.VarDecl(v.ident, vtype, line) for v, _, _ in pairs]

    def one(mask: str | None) -> tuple[s.Stmt, ...]:
        def at(seq: str) -> s.Index | s.Masked:
            e = s.Index(seq, i)
            return s.Masked(e, mask) if mask else e

        loads = tuple(s.Assign(v, "", at(seq), line) for v, seq, _ in pairs)
        stores = tuple(s.Assign(at(seq), "", v, line) for v, seq, place in pairs if place)
        return (*loads, *body, *stores)

    k = s.Imm(it.k)
    stmts: list[s.Stmt] = [*before, *decls, s.VarDecl(var, "u64", line, init=s.Imm(0))]
    main = s.While(s.Cond(s.BinOp("+", i, k), "<=", n, line), (*one(None), s.Assign(i, "+", k, line)), st.expects, line)
    stmts.append(main)
    requires: tuple[Require, ...] = ()
    if tail == "mask":
        rem, m = s.Name(f"it{line}.n"), f"it{line}.m"
        rest = (
            s.Assign(rem, "", s.BinOp("-", n, i), line),
            s.Assign(s.Name(m), "", s.Call("mask", rem), line),
            *one(m),
        )
        stmts += [s.VarDecl(rem.ident, "u64", line), s.VarDecl(m, vtype, line)]
        stmts.append(s.If(s.Cond(i, "<", n, line), rest, (), None, line))
        how = "reste masqué (vmaskmov : rien lu ni écrit après la fin)"
    elif tail == "scalar":
        bound = {name for name, _ in it.binds}
        for node in _nodes(st.body):
            if isinstance(node, s.Name) and node.ident not in bound and kinds.get(node.ident, "") in VECTORS:
                raise IterError(
                    f"for {it}, tail = scalar : le corps lit '{node.ident}' ({kinds[node.ident]}), un vecteur ; "
                    "un élément seul ne s'y combine pas : tail = mask",
                    line,
                )
        scalars = {name: s.Name(f"it{line}.{name}.e") for name, _ in it.binds}
        body_e = _substitute(tuple(_written(st.body, values, set(), line)), scalars)
        loads = tuple(
            s.Assign(scalars[name], "", s.Index(seq, i), line) for (name, _), seq in zip(it.binds, it.seqs, strict=True)
        )
        stores = tuple(
            s.Assign(s.Index(seq, i), "", scalars[name], line)
            for (name, place), seq in zip(it.binds, it.seqs, strict=True)
            if place
        )
        stmts += [s.VarDecl(v.ident, elem, line) for v in scalars.values()]
        one_by_one = (*loads, *body_e, *stores, s.Assign(i, "+", s.Imm(1), line))
        stmts.append(s.While(s.Cond(i, "<", n, line), one_by_one, (), line))
        how = "reste scalaire (un élément par tour)"
    else:
        odd = s.Cond(s.BinOp("&", n, s.Imm(it.k - 1)), "!=", s.Imm(0), line)
        requires = (Require(SHAPE_CHUNKS, odd, n, k, f"{n} multiple de {it.k}"),)
        how = f"sans reste ({n} multiple de {it.k})"
    report = f"for {it} : {vtype} par tour, while ({var} + {it.k} <= {n}), {how}"
    proven = tuple((seq, var) for seq in it.seqs)
    equal = it.seqs[1:]
    return Unfolded((), tuple(stmts), var, n, equal, report, requires, proven)


def _compact(st: s.Reduction, it: s.Iter, n: s.Name, before: list[s.Stmt], slices: dict[str, str]) -> Unfolded:
    """k = compact(x in a if x > lim, into = out): the elements that pass, packed at the start
    of out; k is how many. out needs a.len places (tested under bounds(check), assumed
    otherwise).

    Integers, without a branch: out[k] = x is written for every element, and k advances by
    the comparison (0 or 1: cmp + setcc + add); the next element overwrites a rejected one.
    Floats: a branch per element (an integer 0 / 1 from a float comparison is not generated)."""
    line = st.line
    if it.kind != "each":
        raise IterError(f"compact({it}) : d'une tranche (x in a if ...)", line)
    if it.when is None:
        raise IterError(f"compact({it}) : sans filtre c'est une copie (for (&o, x) in zip(out, a))", line)
    opts = dict(st.options)
    out = opts.pop("into", None)
    via = opts.pop("via", "scalar")
    if opts or not isinstance(out, str) or via not in ("scalar", "permute"):
        raise IterError(f"compact({it}, ...) : into = la tranche de sortie, via = scalar (défaut) ou permute", line)
    if out not in slices:
        raise IterError(f"compact({it}, into = {out}) : '{out}' n'est pas une tranche", line)
    seq = it.seqs[0]
    if slices[out] != slices[seq]:
        raise IterError(f"compact : '{out}' est de {slices[out]}, '{seq}' de {slices[seq]}", line)
    var = f"it{line}.i"
    i = s.Name(var)
    x = s.Name(f"it{line}.x")  # the element, loaded once: written and compared
    at = {it.binds[0][0]: x}
    when = _substitute(it.when, at)
    value = _substitute(st.body, at)
    k = s.Name(st.target)
    load = s.Assign(x, "", s.Index(seq, i), line)
    write = s.Assign(s.Index(out, k), "", value, line)
    if slices[seq] in FLOATS:
        body: tuple[s.Stmt, ...] = (
            load,
            s.If(s.Cond(when.lhs, when.op, when.rhs, line), (write, s.Assign(k, "+", s.Imm(1), line)), (), None, line),
        )
        how = "boucle scalaire, un if par élément (flottants)"
    else:
        body = (load, write, s.Assign(k, "+", when, line))
        how = "boucle scalaire sans branchement : out[k] écrit à chaque tour, k += (filtre)"
    vectors: tuple[s.Stmt, ...] = ()
    if via == "permute":
        if slices[seq] != "f32":
            raise IterError(f"compact({it}, via = permute) : des f32 (vcmpps, vpermps), ici {slices[seq]}", line)
        vectors = _permuted(st, it, seq, out, n=n, line=line)
        how = "8 par tour par la table de permutations (vcmpps, vmovmskps, vpermps, popcnt), le reste " + how
    step = s.Assign(i, "+", s.Imm(1), line)
    rest = s.While(s.Cond(i, "<", n, line), (*body, step), () if vectors else st.expects, line)
    stmts = (
        *before,
        s.Assign(k, "", s.Imm(0), line),
        s.VarDecl(x.ident, slices[seq], line),
        s.VarDecl(var, "u64", line, init=s.Imm(0)),
        *vectors,
        rest,
    )
    room = s.Name(f"{out}.len")
    short = s.Cond(room, "<", n, line)
    requires = (Require(SHAPE_COMPACT, short, n, room, f"{out}.len >= {n}"),)
    report = f"compact({it}, into = {out}) : {how}"
    return Unfolded((), stmts, var, n, (), report, requires, ((seq, var), (out, st.target)))


VECTORS = ("f32x4", "f32x8", "f64x2", "f64x4", "i32x4", "i32x8", "i64x2", "i64x4", "u8x16", "u8x32")


def _find_last(st: s.Reduction, it: s.Iter, *, at: dict[str, s.Index], n: s.Name, var: str) -> Unfolded:
    """k = find(x in rev(a)) x == c: the index of the last element that matches, a.len if none
    (as find). A scalar loop from the end that stops at the first match:
        k = a.len ; i = a.len ; while (i > 0) { i -= 1 ; if (a[i] == c) { k = i ; break } }
    The comparison is the one written (a NaN does not match), no vectors."""
    line = st.line
    if it.when is not None:
        raise IterError(f"find({it}) : un filtre s'écrit dans la comparaison : pas encore", line)
    body = _substitute(st.body, at)
    assert isinstance(body, s.BinOp)
    i, k = s.Name(var), s.Name(st.target)
    found = s.If(s.Cond(body.lhs, body.op, body.rhs, line), (s.Assign(k, "", i, line), s.Break(line)), (), None, line)
    stmts = (s.Assign(k, "", n, line), *_downward(var, n, (found,), st.expects, line))
    report = f"find({it}) : boucle scalaire de la fin au début, le premier trouvé est le dernier de {it.seqs[0]}"
    return Unfolded((), stmts, var, n, (), report)


PERMUTATIONS = "cl_compact_perm"  # 256 rows of 8 i32: for each 8-bit mask, the lanes kept, in order


def permutation_table() -> tuple[int, ...]:
    """Row b: the indices of the bits set in b, then zeros (lanes past the count are rewritten)."""
    rows: list[int] = []
    for b in range(256):
        kept = [lane for lane in range(8) if b >> lane & 1]
        rows += kept + [0] * (8 - len(kept))
    return tuple(rows)


def _permuted(st: s.Reduction, it: s.Iter, seq: str, out: str, *, n: s.Name, line: int) -> tuple[s.Stmt, ...]:
    """compact(..., via = permute) on f32, 8 elements a turn, without a branch:
        v = a[i] ; m = v OP key (vcmpps) ; b = movemask(m) ; c = popcnt(b)
        p = table[b * 8] (8 lane indices) ; v = vpermps(p, v): the kept lanes first
        out[k] = v (8 lanes written, the first c are the kept ones) ; k += c ; i += 8
    Writes up to out[k + 7] with k <= i and i + 8 <= a.len: within out.len >= a.len. The table
    is 8 KiB of .rodata (256 rows of 32 bytes): a load per turn that the cache must hold."""
    when = it.when
    assert when is not None
    mine = s.Name(it.binds[0][0])
    if st.body != mine:
        raise IterError(f"compact({it}, via = permute) {st.body} : les éléments eux-mêmes (le corps est x)", line)
    lhs, op, rhs = when.lhs, when.op, when.rhs
    if rhs == mine and lhs != mine:
        lhs, rhs, op = rhs, lhs, SWAPPED[op]
    if lhs != mine or mine in _nodes(rhs):
        raise IterError(f"compact({it}, via = permute) : un filtre x OP clé (x > lim)", line)
    tag = f"it{line}"
    i, k = s.Name(f"{tag}.i"), s.Name(st.target)
    v, keyv, m = s.Name(f"{tag}.v"), s.Name(f"{tag}.kv"), s.Name(f"{tag}.m")
    b, c, p = s.Name(f"{tag}.b"), s.Name(f"{tag}.c"), s.Name(f"{tag}.p")
    key = s.Name(f"{tag}.key")
    body: tuple[s.Stmt, ...] = (
        s.Assign(v, "", s.Index(seq, i), line),
        s.Assign(m, "", s.BinOp(op, v, keyv), line),
        s.Instr("vmovmskps", (b, m), line),
        s.Instr("popcnt", (c, b), line),
        s.Assign(b, "<<", s.Imm(3), line),
        s.Assign(p, "", s.Index(PERMUTATIONS, b), line),
        s.Instr("vpermps", (v, p, v), line),
        s.Assign(s.Index(out, k), "", v, line),
        s.Assign(k, "+", c, line),
        s.Assign(i, "+", s.Imm(8), line),
    )
    return (
        s.VarDecl(key.ident, "f32", line, init=rhs),
        s.VarDecl(keyv.ident, "f32x8", line, init=s.Call("splat", key)),
        s.VarDecl(v.ident, "f32x8", line),
        s.VarDecl(m.ident, "f32x8", line),
        s.VarDecl(p.ident, "i32x8", line),
        s.VarDecl(b.ident, "u64", line),
        s.VarDecl(c.ident, "u64", line),
        s.While(s.Cond(s.BinOp("+", i, s.Imm(8)), "<=", n, line), body, st.expects, line),
    )
