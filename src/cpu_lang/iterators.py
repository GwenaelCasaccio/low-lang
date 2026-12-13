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
i < n <= a.len: no bounds check inside (R1).

A name is a value: `x = ...` is an error that proposes `&x`.
"""

from __future__ import annotations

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


def unfold(st: s.ForEach | s.Reduction, slices: set[str]) -> Unfolded:
    it = st.source
    assert it is not None
    line = st.line
    for name in it.seqs:
        if name not in slices:
            raise IterError(f"{it} : '{name}' n'est pas une tranche (slice<T>)", line)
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
    elements = it.binds[1:] if it.kind == "enumerate" else it.binds
    seqs = it.seqs if it.kind != "each" else it.seqs * len(elements)
    places = {name for name, place in elements if place}
    values = {name for name, place in elements if not place}
    if it.kind == "enumerate":
        values.add(var)
    at = {name: s.Index(seq, s.Name(var)) for (name, _), seq in zip(elements, seqs, strict=True)}
    equal = it.seqs[1:] if it.kind == "zip" else ()
    if isinstance(st, s.Reduction):
        body = _substitute(st.body, at)
        red = replace(st, var=var, lo=s.Imm(0), hi=n, body=body, source=None)
        return Unfolded(tuple(before), (red,), var, n, equal, f"{st.kind}({it}) : {st.kind}({var} in 0..{n})")
    body_stmts = tuple(_written(st.body, values, places, line))
    body_stmts = _substitute(body_stmts, at)
    elementwise = body_stmts and all(isinstance(x, s.Assign) and isinstance(x.target, s.Index) for x in body_stmts)
    if elementwise:
        loop = replace(st, var=var, lo=s.Imm(0), hi=n, body=body_stmts, source=None)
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
    return Unfolded(
        tuple(before), tuple(loop_stmts), var, n, equal, f"for {it} : boucle scalaire for ({var} = 0; {var} < {n})"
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


def _substitute(node: Any, at: dict[str, s.Index]) -> Any:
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
