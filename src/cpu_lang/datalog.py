"""A small Datalog: the fixed points of the analyses written as rules (#680).

    reach_out(N, D) :- def(N, D, _).
    reach_out(N, D) :- reach_in(N, D), var(D, V), !kills(N, V).
    reach_in(M, D) :- edge(N, M), reach_out(N, D).

A program is rules; the facts (the relations no rule derives) come from Python, as tuples:
`Program(text).run({"edge": [(1, 2), ...], ...})` gives every relation, facts and derived.

- A term is a variable (`N`, `Def2`: a capital first), `_` (any value, a new variable each
  time), an integer or a string (`"opaque"`, or a lowercase word: `opaque`).
- A body literal is an atom `rel(T, ...)`, a negated atom `!rel(T, ...)`, or a comparison
  `X = Y`, `X != Y`, `X < Y`, `X <= Y`. `%` or `//` starts a comment.
- A rule is safe: each variable of its head, of a negation or of a comparison appears in a
  positive atom of its body. The negation is stratified: no relation depends on its own
  negation, through other rules or not. Both are checked when the program is read.

Evaluation is semi-naive, stratum by stratum: each round joins one atom on what the previous
round found (the delta) and the others on everything known, until nothing new comes. A join
looks up an index on the columns already bound.
"""

from __future__ import annotations

import operator
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

Value = int | str
Row = tuple[Value, ...]


class DatalogError(Exception):
    pass


@dataclass(frozen=True)
class Var:
    name: str


Term = Var | int | str


@dataclass(frozen=True)
class Atom:
    rel: str
    args: tuple[Term, ...]
    negated: bool = False


@dataclass(frozen=True)
class Compare:
    op: str
    lhs: Term
    rhs: Term


Literal = Atom | Compare


@dataclass(frozen=True)
class Rule:
    head: Atom
    body: tuple[Literal, ...]
    line: int


COMPARE: dict[str, Callable[[Value, Value], bool]] = {
    "=": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
}

_TOKEN = re.compile(
    r"""\s*(?:(?P<comment>(?:%|//)[^\n]*)|(?P<str>"[^"\n]*")|(?P<int>-?\d+)|(?P<name>[A-Za-z_][A-Za-z0-9_]*)
    |(?P<op>:-|!=|<=|[(),.!=<]))""",
    re.VERBOSE,
)


def _tokens(text: str) -> list[tuple[str, str, int]]:
    out: list[tuple[str, str, int]] = []
    pos = 0
    while text[pos:].strip():
        m = _TOKEN.match(text, pos)
        if m is None:
            word = text[pos:].split(maxsplit=1)[0]
            raise DatalogError(f"ligne {text.count(chr(10), 0, pos + text[pos:].index(word)) + 1} : {word!r} inattendu")
        kind = m.lastgroup or ""
        if kind != "comment":
            out.append((kind, m.group(kind), text.count("\n", 0, m.start(kind)) + 1))
        pos = m.end()
    return out


class _Parser:
    def __init__(self, text: str) -> None:
        self.toks = _tokens(text)
        self.k = 0
        self.fresh = 0

    def peek(self) -> str:
        return self.toks[self.k][1] if self.k < len(self.toks) else ""

    def line(self) -> int:
        return self.toks[min(self.k, len(self.toks) - 1)][2] if self.toks else 1

    def take(self, want: str | None = None) -> tuple[str, str, int]:
        if self.k >= len(self.toks):
            raise DatalogError(f"ligne {self.line()} : fin du programme inattendue")
        tok = self.toks[self.k]
        if want is not None and tok[1] != want:
            raise DatalogError(f"ligne {tok[2]} : {want!r} attendu, {tok[1]!r} trouvé")
        self.k += 1
        return tok

    def rules(self) -> list[Rule]:
        out: list[Rule] = []
        while self.k < len(self.toks):
            line = self.line()
            head = self.atom()
            body: list[Literal] = []
            if self.peek() == ":-":
                self.take()
                body.append(self.literal())
                while self.peek() == ",":
                    self.take()
                    body.append(self.literal())
            self.take(".")
            out.append(Rule(head, tuple(body), line))
        return out

    def literal(self) -> Literal:
        if self.peek() == "!":
            self.take()
            a = self.atom()
            return Atom(a.rel, a.args, negated=True)
        if self.k + 1 < len(self.toks) and self.toks[self.k + 1][1] == "(":
            return self.atom()
        lhs = self.term()
        op = self.take()[1]
        if op not in COMPARE:
            raise DatalogError(f"ligne {self.line()} : comparaison {op!r} inconnue")
        return Compare(op, lhs, self.term())

    def atom(self) -> Atom:
        kind, rel, line = self.take()
        if kind != "name" or rel[0].isupper() or rel == "_":
            raise DatalogError(f"ligne {line} : nom de relation attendu, {rel!r} trouvé")
        self.take("(")
        args = [self.term()]
        while self.peek() == ",":
            self.take()
            args.append(self.term())
        self.take(")")
        return Atom(rel, tuple(args))

    def term(self) -> Term:
        kind, text, line = self.take()
        if kind == "int":
            return int(text)
        if kind == "str":
            return text[1:-1]
        if kind != "name":
            raise DatalogError(f"ligne {line} : terme attendu, {text!r} trouvé")
        if text == "_":
            self.fresh += 1
            return Var(f"_{self.fresh}")
        return Var(text) if text[0].isupper() else text


def _vars(terms: Iterable[Term]) -> set[str]:
    return {t.name for t in terms if isinstance(t, Var)}


def _check_safe(r: Rule) -> None:
    bound = set().union(*(_vars(lit.args) for lit in r.body if isinstance(lit, Atom) and not lit.negated))
    for part, terms in [("la tête", r.head.args)] + [
        (
            "une négation" if isinstance(lit, Atom) else "une comparaison",
            lit.args if isinstance(lit, Atom) else (lit.lhs, lit.rhs),
        )
        for lit in r.body
        if not (isinstance(lit, Atom) and not lit.negated)
    ]:
        free = sorted(v for v in _vars(terms) - bound if not v.startswith("_") or part == "la tête")
        if free:
            raise DatalogError(f"ligne {r.line} : {', '.join(free)} dans {part} sans être lié par un atome positif")


def _strata(rules: list[Rule]) -> list[list[Rule]]:
    """The rules by stratum, in the order they run: a relation after those it depends on, after
    all of those it negates. Tarjan's strongly connected components on the derived relations."""
    derived = {r.head.rel for r in rules}
    deps: dict[str, set[tuple[str, bool]]] = {rel: set() for rel in derived}
    for r in rules:
        for lit in r.body:
            if isinstance(lit, Atom) and lit.rel in derived:
                deps[r.head.rel].add((lit.rel, lit.negated))
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    comps: list[list[str]] = []

    def visit(v: str) -> None:  # the components come out with their dependencies first
        index[v] = low[v] = len(index)
        stack.append(v)
        on.add(v)
        for w, _ in sorted(deps[v]):
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            comps.append(comp)

    for rel in sorted(derived):
        if rel not in index:
            visit(rel)
    out: list[list[Rule]] = []
    for comp in comps:
        for rel in comp:
            for w, negated in deps[rel]:
                if negated and w == rel:
                    raise DatalogError(f"{rel} dépend de sa propre négation : pas de strate possible")
                if negated and w in comp:
                    raise DatalogError(
                        f"{rel} dépend de la négation de {w}, qui dépend de {rel} : pas de strate possible"
                    )
        out.append([r for r in rules if r.head.rel in comp])
    return out


Key = object  # an index key: the value of a column alone, a tuple of several, () for none


def _getter(cols: tuple[int, ...]) -> Callable[[Row], Key]:
    """The key of a row in the index on these columns (operator.itemgetter: one column gives
    its value, several a tuple)."""
    return operator.itemgetter(*cols) if cols else (lambda row: ())


@dataclass
class _Relation:
    rows: set[Row] = field(default_factory=set)
    indexes: dict[tuple[int, ...], tuple[Callable[[Row], Key], dict[Key, list[Row]]]] = field(default_factory=dict)

    def index(self, cols: tuple[int, ...]) -> dict[Key, list[Row]]:
        got = self.indexes.get(cols)
        if got is None:
            get = _getter(cols)
            idx: dict[Key, list[Row]] = {}
            for row in self.rows:
                idx.setdefault(get(row), []).append(row)
            got = self.indexes[cols] = (get, idx)
        return got[1]

    def add(self, rows: set[Row]) -> None:
        self.rows |= rows
        for get, idx in self.indexes.values():
            for row in rows:
                idx.setdefault(get(row), []).append(row)


Slot = tuple[bool, int | Value]  # (True, the slot of a bound variable) or (False, a constant)


@dataclass(frozen=True)
class _Step:
    """A positive atom of a plan: look its rows up by the bound columns, bind the free ones."""

    rel: str
    delta: bool  # on what the previous round found
    cols: tuple[int, ...]  # the columns already bound (a constant or a bound variable)
    key: tuple[Slot, ...]  # their values
    free: tuple[int, ...]  # the columns that bind a new variable, in slot order
    same: tuple[tuple[int, int], ...]  # (column, column) that hold the same new variable
    tests: tuple[_Test, ...]  # what can be checked once this atom is joined


@dataclass(frozen=True)
class _Test:
    rel: str  # "" for a comparison
    op: str
    args: tuple[Slot, ...]
    cols: tuple[int, ...] = ()  # a negation: the columns it looks at (not those of a `_`)


@dataclass(frozen=True)
class _Plan:
    """A rule compiled for one round: its atoms in the order they are joined (the delta first),
    the variables numbered in the order they are bound."""

    head: str
    steps: tuple[_Step, ...]
    tests: tuple[_Test, ...]  # those without variables
    out: tuple[Slot, ...]


def _plan(r: Rule, k: int) -> _Plan:
    order = list(r.body)
    if k >= 0:
        order.insert(0, order.pop(k))
    slots: dict[str, int] = {}

    def slot(t: Term) -> Slot:
        return (True, slots[t.name]) if isinstance(t, Var) else (False, t)

    pending = [lit for lit in order if not (isinstance(lit, Atom) and not lit.negated)]

    def ready() -> tuple[_Test, ...]:
        nonlocal pending
        out, still = [], []
        for lit in pending:
            terms = lit.args if isinstance(lit, Atom) else (lit.lhs, lit.rhs)
            if all(v in slots or v.startswith("_") for v in _vars(terms)):
                if isinstance(lit, Atom):
                    cols = tuple(
                        c for c, t in enumerate(lit.args) if not (isinstance(t, Var) and t.name.startswith("_"))
                    )
                    out.append(_Test(lit.rel, "!", tuple(slot(lit.args[c]) for c in cols), cols))
                else:
                    out.append(_Test("", lit.op, (slot(lit.lhs), slot(lit.rhs))))
            else:
                still.append(lit)
        pending = still
        return tuple(out)

    first = ready()
    steps: list[_Step] = []
    for pos, lit in enumerate(order):
        if not isinstance(lit, Atom) or lit.negated:
            continue
        cols = tuple(c for c, t in enumerate(lit.args) if not isinstance(t, Var) or t.name in slots)
        key = tuple(slot(lit.args[c]) for c in cols)
        free: list[int] = []
        same: list[tuple[int, int]] = []
        seen: dict[str, int] = {}
        for c, t in enumerate(lit.args):
            if isinstance(t, Var) and t.name not in slots:
                if t.name in seen:
                    same.append((seen[t.name], c))
                else:
                    seen[t.name] = c
                    free.append(c)
        for name, c in seen.items():
            slots[name] = len(slots)
            del c
        steps.append(_Step(lit.rel, k >= 0 and pos == 0, cols, key, tuple(free), tuple(same), ready()))
    return _Plan(r.head.rel, tuple(steps), first, tuple(slot(t) for t in r.head.args))


def _value(sl: Slot, env: tuple[Value, ...]) -> Value:
    return env[sl[1]] if sl[0] else sl[1]  # type: ignore[index]


class Program:
    def __init__(self, text: str) -> None:
        self.rules = _Parser(text).rules()
        for r in self.rules:
            _check_safe(r)
        arity: dict[str, int] = {}
        for r in self.rules:
            for a in (r.head, *(lit for lit in r.body if isinstance(lit, Atom))):
                if arity.setdefault(a.rel, len(a.args)) != len(a.args):
                    raise DatalogError(
                        f"ligne {r.line} : {a.rel} a {arity[a.rel]} arguments ailleurs, {len(a.args)} ici"
                    )
        self.arity = arity
        self.derived = {r.head.rel for r in self.rules}
        self.strata = _strata(self.rules)
        self.plans: list[tuple[set[str], list[_Plan], list[_Plan]]] = []  # per stratum: first round, the others
        for stratum in self.strata:
            here = {r.head.rel for r in stratum}
            again = [
                _plan(r, k)
                for r in stratum
                for k, lit in enumerate(r.body)
                if isinstance(lit, Atom) and not lit.negated and lit.rel in here
            ]
            self.plans.append((here, [_plan(r, -1) for r in stratum], again))

    def run(self, facts: dict[str, Iterable[Row]]) -> dict[str, set[Row]]:
        rels: dict[str, _Relation] = {}
        for rel, rows in facts.items():
            if rel in self.derived:
                raise DatalogError(f"{rel} est dérivée par les règles : pas de faits pour elle")
            got = _Relation(set(map(tuple, rows)))
            if rel in self.arity and any(len(row) != self.arity[rel] for row in got.rows):
                raise DatalogError(f"{rel} : des faits n'ont pas {self.arity[rel]} valeurs")
            rels[rel] = got
        for rel in self.arity:
            rels.setdefault(rel, _Relation())
        for here, first, again in self.plans:
            delta: dict[str, _Relation] = {rel: _Relation() for rel in here}
            for plan in first:
                delta[plan.head].add(self._fire(plan, rels, delta) - rels[plan.head].rows)
            while any(d.rows for d in delta.values()):
                for rel, d in delta.items():
                    rels[rel].add(d.rows)
                new: dict[str, _Relation] = {rel: _Relation() for rel in here}
                for plan in again:
                    if delta[plan.steps[0].rel].rows:
                        found = new[plan.head]
                        found.add(self._fire(plan, rels, delta) - rels[plan.head].rows - found.rows)
                delta = new
        return {rel: r.rows for rel, r in rels.items()}

    def _fire(self, plan: _Plan, rels: dict[str, _Relation], delta: dict[str, _Relation]) -> set[Row]:
        envs: list[tuple[Value, ...]] = [()]
        if plan.tests:
            envs = [e for e in envs if all(_holds(t, e, rels) for t in plan.tests)]
        for st in plan.steps:
            idx = (delta if st.delta else rels)[st.rel].index(st.cols)
            key, free, same = st.key, st.free, st.same
            out: list[tuple[Value, ...]] = []
            for env in envs:
                values = [env[v] if b else v for b, v in key]  # type: ignore[index]
                rows = idx.get(values[0] if len(values) == 1 else tuple(values), ())
                for row in rows:
                    if same and any(row[a] != row[b] for a, b in same):
                        continue
                    out.append(env + tuple([row[c] for c in free]))
            envs = out
            for t in st.tests:
                envs = [e for e in envs if _holds(t, e, rels)]
            if not envs:
                return set()
        return {tuple([e[v] if b else v for b, v in plan.out]) for e in envs}  # type: ignore[index]


def _holds(t: _Test, env: tuple[Value, ...], rels: dict[str, _Relation]) -> bool:
    if not t.rel:
        try:
            return COMPARE[t.op](_value(t.args[0], env), _value(t.args[1], env))
        except TypeError:
            return False  # an integer and a string: not ordered
    values = [_value(a, env) for a in t.args]
    return (values[0] if len(values) == 1 else tuple(values)) not in rels[t.rel].index(t.cols)
