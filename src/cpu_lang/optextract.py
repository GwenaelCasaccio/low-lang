"""`@opt(extract)`: the forms the solver chooses, where the source asks for them (#682).

    @opt(extract)
    while (i < n) { x = x * 3 + 1 ... }

Each integer computation of the scope, an assignment or a declaration whose value is arithmetic
(+ - * & | ^ << >>, names, constants, loads), goes into an e-graph saturated by the equalities
`arith` of advise.rules (egraph.py), and extract.py chooses its cheapest form for the core of
the file (`uarch ...`, or the target's default). An assignment that reads its target inside a
loop carries a chain from one turn to the next: its latency is in the cost. The form replaces
the value only when it is cheaper as written (extract.written); otherwise the value stays.

Never in silence: the solver decides at compile time only here, where the source names the
pass. Each statement says what was chosen and why, the constraint that bounds it, in the
assembly (a comment above the function, both targets) and in `cpu-lang asm --passes`:

    # @opt(extract) ligne 6 : x * 3 + 1 → x + x + x + 1 (la chaîne portée par x sature : ...)

Refused: under overflow(check) (a form that wraps where the original traps, or the reverse),
no computation to choose in the scope, and no solver (uv sync --extra solve).
"""

from __future__ import annotations

from functools import partial
from typing import Any, cast

from cpu_lang import egraph, extract, rules
from cpu_lang import syntax as s
from cpu_lang.optmotion import Motion, fields_changed
from cpu_lang.optscope import Body, OptError, Scope

WHOLE = frozenset({"u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64"})  # the equalities hold on them
ROUNDS, LIMIT = 6, 600  # the saturation, as advise's
FORMS = 6  # the solver's best forms, recosted as written


def extract_pass(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
    if p.args or p.limits:
        raise OptError("sans argument")
    m = Motion(scope, body)
    if m.checked:
        raise OptError("sous overflow(check), une autre forme peut déborder où l'originale ne déborde pas")
    chooser = _Chooser(scope, m)
    after = chooser.block(body, in_loop=False)
    if not chooser.notes:
        raise OptError("aucun calcul entier à choisir dans la portée")
    return after, "\n".join(chooser.notes)


def uarch_of(scope: Scope) -> Any:
    """The core of the file, if it is one of the target's; else the target's default."""
    from cpu_lang.uarch import DEFAULTS, UARCHS  # noqa: PLC0415  (the models import ir)

    written = scope.module.uarch
    key = written if written in UARCHS and UARCHS[written].isa == scope.target.name else DEFAULTS[scope.target.name]
    return UARCHS[key]


class _Chooser:
    def __init__(self, scope: Scope, m: Motion) -> None:
        self.scope, self.m, self.ua = scope, m, uarch_of(scope)
        self.notes: list[str] = []
        self.chosen: dict[str, tuple[object, str]] = {}  # text and carried -> the form, why

    def block(self, stmts: Body, *, in_loop: bool) -> Body:
        out: list[s.Stmt] = []
        for st in stmts:
            if isinstance(st, (s.Assign, s.VarDecl)) and (new := self.statement(st, in_loop=in_loop)) is not None:
                out.append(new)
            else:
                inside = partial(self.block, in_loop=in_loop or isinstance(st, s.Loop))
                out.append(fields_changed(st, inside))
        return tuple(out)

    def statement(self, st: s.Assign | s.VarDecl, *, in_loop: bool) -> s.Stmt | None:
        value = st.value if isinstance(st, s.Assign) else st.init
        if not isinstance(value, s.BinOp) or not _arithmetic(value):
            return None
        if isinstance(st, s.Assign):
            if st.op or not isinstance(st.target, s.Name):
                return None
            target: str | None = st.target.ident
            kind = self.m.kinds.vars.get(st.target.ident)
        else:
            target, kind = None, st.kind
        if kind not in WHOLE or self.m.type_of(value) != kind:
            return None
        reads = any(isinstance(n, s.Name) and n.ident == target for n in _nodes(value))
        carried = target if in_loop and reads else None
        form, why = self.choose(value, carried)
        self.notes.append(
            f"ligne {st.line} : {value} → {form} ({why})"
            if form is not value
            else f"ligne {st.line} : {value} gardée ({why})"
        )
        if form is value:
            return st
        new = cast("s.Expr", form)  # to_expr gives cpu-lang expressions
        return (
            s.Assign(st.target, "", new, st.line)
            if isinstance(st, s.Assign)
            else s.VarDecl(st.name, st.kind, st.line, st.pin, new)
        )

    def choose(self, value: s.BinOp, carried: str | None) -> tuple[object, str]:
        key = f"{extract.canonical(value)} {carried}"
        if key not in self.chosen:
            self.chosen[key] = solve(value, self.ua, carried)
        form, why = self.chosen[key]
        return (form if str(form) != str(value) else value), why


def solve(value: object, ua: Any, carried: str | None) -> tuple[object, str]:
    """The cheapest form of value as written, and the constraints that bound it."""
    before = extract.written(value, ua, carried)
    g = egraph.EGraph()
    root = g.add_expr(value)
    g.saturate(rules.equality_file("advise.rules")["arith"], rounds=ROUNDS, limit=LIMIT)
    try:
        found = extract.extract(g, root, ua, FORMS, carried=carried)
    except extract.SolverMissingError as e:
        raise OptError(str(e)) from None
    best = before
    for c in found.choices:
        after = extract.written(c.expr, ua, carried)
        if (after.cycles, after.uops) < (best.cycles, best.uops):
            best = after
    proven = "" if all(c.proven for c in found.choices) else ", limite de temps : la meilleure trouvée"
    return best.expr, f"{best.explanation}{proven}"


def _arithmetic(e: object) -> bool:
    """Only what the e-graph knows: no call, no leaf it would keep whole."""
    return all(egraph.operation(n)[0][0] != "leaf" for n in _nodes(e))


def _nodes(e: object) -> list[object]:
    out = [e]
    _, kids = egraph.operation(e)
    for kid in kids:
        out += _nodes(kid)
    return out
