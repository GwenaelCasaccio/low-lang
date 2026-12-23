"""Rewrite rules: a rewrite of the source written as a rule, not as code (#679).

A rule file (`advise.rules`, grammar in `rules.lark`) holds rules like this one:

    rule invariant
        kind "invariant"
        each F from functions() where not overflow_check(F)
        each L from loops(F)
        ...
        each E from value(S) maximal invariant(E, F, W) and isa(E, BinOp, Convert)
        group collect S
        rewrite
            insert before L `var INV: K = E`
            replace `E` by `INV` in S
    end

A rule is a query, then one or more rewrite blocks. The query binds metavariables, upper-case
names, clause after clause, each clause keeping or multiplying the bindings of the one before:

  - `each X from PY [maximal PY] [matching `p` | `q`] [where PY]`: one binding per element. With
    `maximal P`, the elements are the largest nodes of the tree for which P holds (not those
    inside them). With `matching`, an element must match one of the code patterns, tried in
    order; a pattern's free metavariables are bound by the match, a bound one must be equal.
  - `every X from PY matching ... [where PY] collect C, ...`: all elements must match, the other
    metavariables unified across them; C becomes the list of each element's C.
  - `let X = PY [where PY]`, `where PY`: a value, a condition.
  - `group collect S, ...`: the bindings equal apart from S made one, S the list of their S.
  - `order PY`: the bindings sorted by the value of PY (stable).
  - `each R from BLOCK along `p` when PY ... when PY `q` ? || ...`: a path pattern, R each run
    of statements of the block it matches: statements in a row (`_` for any, X the statement
    in its `when`), `...` as many as its `when` allows, `?` an optional step. Like a regular
    expression: leftmost first, `...` greedy, the next run searched after the end of one.
    On a control-flow graph (`flow(F)`, cfg.py) the path follows the branches and goes round
    the loops: one binding per path that matches, from each node, R the statements its steps
    took (`...` reaches every node it can through nodes satisfying its `when`).
  - `title PY`, `assume PY`: the rewrite's title and hypothesis (`advise.Rewrite`), f-strings.

Each rewrite block (`rewrite [NAME] [where PY]`) makes one rewrite of the source per binding, by
its edits:

  - `insert before X `line`...` / `insert at LINE [indent X] `line`...`: lines inserted, with the
    indentation of X's line (or of LINE);
  - `replace `p`, ... by `t` in S`: in each statement S, each node equal to p replaced by t, and
    the statement printed again on its line;
  - `replace line X by `line`...` / `replace span A to B by `line`...`: lines replaced.

Conditions and values are Python expressions (as Coccinelle's script rules are OCaml or
Python), evaluated with the metavariables, the syntax classes and the predicates a client
registers (`library`). Code is cpu-lang: a pattern is parsed by the language's parser, its
metavariables names; a template line is text where a bound metavariable stands for its printed
value and `{PY}` for the value of PY (`{{` for a brace). A metavariable bound to a list repeats
the template line once per element (lists zipped); in `replace`, the pairs are replaced in turn.

The rules decide nothing about the cost: advise compiles and simulates each rewrite as before."""

from __future__ import annotations

import builtins
import dataclasses
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from typing import Any

from lark import Lark, Token, Transformer
from lark.exceptions import VisitError

from cpu_lang import cfg, datalog, egraph, parser
from cpu_lang import syntax as s

Env = dict[str, Any]
META = re.compile(r"\b[A-Z][A-Z0-9_]*\b")
SKIPPED = {"line"}  # fields a pattern never compares: where the code is
SAFE = [
    "all",
    "any",
    "bool",
    "dict",
    "enumerate",
    "getattr",
    "hasattr",
    "int",
    "isinstance",
    "iter",
    "len",
    "list",
    "map",
    "max",
    "min",
]
SAFE += ["next", "range", "reversed", "set", "sorted", "str", "sum", "tuple", "type", "zip"]


class RuleError(Exception):
    pass


# --- the rule file -----------------------------------------------------------


@dataclass
class Expr:
    """A Python expression of a rule, compiled once."""

    text: str
    code: Any = field(repr=False)


@dataclass
class Pattern:
    text: str
    node: object


@dataclass
class Clause:
    op: str  # each, every, let, where, group, order, title, assume
    names: tuple[str, ...] = ()
    expr: Expr | None = None
    maximal: Expr | None = None
    patterns: tuple[Pattern, ...] = ()
    cond: Expr | None = None
    collect: tuple[str, ...] = ()
    paths: tuple[tuple[Item, ...], ...] = ()  # `along`: path patterns, tried in order


@dataclass
class Item:
    """One step of a path pattern: a statement (a pattern, `_` for any), or `...`."""

    pattern: Pattern | None  # None: `...`, any number of statements
    when: Expr | None = None  # each statement it takes (X) must satisfy this
    optional: bool = False


@dataclass
class Edit:
    op: str  # insert, replace, line, span
    at: Expr | None = None
    to: Expr | None = None
    indent: Expr | None = None
    before: bool = False
    patterns: tuple[Pattern, ...] = ()
    by: Pattern | None = None
    lines: tuple[str, ...] = ()
    value: bool = False  # `replace value ... in S`: in the value S computes, not in what it writes


@dataclass
class Block:
    name: str | None
    cond: Expr | None
    steps: list[Clause | Edit]


@dataclass
class Rule:
    name: str
    kind: str
    clauses: list[Clause]
    blocks: list[Block]


def _expr(text: str) -> Expr:
    text = text.strip()
    try:
        return Expr(text, compile(text, "<rule>", "eval"))
    except SyntaxError as e:
        raise RuleError(f"expression illisible : {text} ({e.msg})") from e


def pattern(text: str) -> Pattern:
    """A cpu-lang expression (read as `return E`) or statement, its metavariables names."""
    for source, expression in ((f"return {text}", True), (text, False)):
        try:
            body = parser.parse(f"fn __rule() {{\n    {source}\n}}\n", expand=False).functions[0].body
        except parser.ParseError:
            continue
        if len(body) == 1 and (not expression or isinstance(body[0], s.Return)):
            return Pattern(text, body[0].value if expression and isinstance(body[0], s.Return) else body[0])
    raise RuleError(f"motif illisible : `{text}`")


@dataclass(frozen=True)
class Datalog:
    """A `datalog NAME ... end` block of a rule file."""

    name: str
    program: datalog.Program


@dataclass(frozen=True)
class Equalities:
    """An `equalities NAME ... end` block of a rule file: the e-graph's equalities."""

    name: str
    items: list[egraph.Equality]


Entry = Rule | Datalog | Equalities


class _Build(Transformer[Token, list[Entry]]):
    def start(self, items: list[Entry]) -> list[Entry]:
        return items

    def equalities(self, items: list[Any]) -> Equalities:
        name, *eqs = items
        return Equalities(str(name), eqs)

    def equality(self, items: list[Token]) -> egraph.Equality:
        left, arrow, right = items
        text = f"{left[1:-1]} {arrow} {right[1:-1]}"
        try:
            lhs, rhs = (egraph.pattern(pattern(str(t)[1:-1]).node) for t in (left, right))
        except egraph.EGraphError as e:
            raise RuleError(f"ligne {left.line} : {text} : {e}") from None
        both = str(arrow) == "<=>"
        free = egraph.metavariables(rhs) - egraph.metavariables(lhs)
        if both:
            free |= egraph.metavariables(lhs) - egraph.metavariables(rhs)
        if free:
            raise RuleError(f"ligne {left.line} : {text} : {', '.join(sorted(free))} d'un seul côté")
        if isinstance(lhs, egraph.PVar) or (both and isinstance(rhs, egraph.PVar)):
            raise RuleError(f"ligne {left.line} : {text} : un côté seul métavariable s'appliquerait partout")
        return egraph.Equality(text, lhs, rhs, both)

    def datalog(self, items: list[Token]) -> Datalog:
        name, text = items
        try:
            return Datalog(str(name), datalog.Program(str(text)))
        except datalog.DatalogError as e:
            line = getattr(text, "line", 1)
            raise RuleError(f"datalog {name} : {e} (le bloc commence ligne {line})") from None

    def rule(self, items: list[Any]) -> Rule:
        name, *rest = items
        kinds = [c for c in rest if isinstance(c, str)]
        clauses = [c for c in rest if isinstance(c, Clause)]
        blocks = [b for b in rest if isinstance(b, Block)]
        return Rule(str(name), kinds[0] if kinds else str(name), clauses, blocks)

    def kind(self, items: list[Token]) -> str:
        return items[0][1:-1]

    def names(self, items: list[Token]) -> tuple[str, ...]:
        return tuple(map(str, items))

    def maximal(self, items: list[Token]) -> tuple[str, Expr]:
        return ("maximal", _expr(items[0]))

    def matching(self, items: list[Token]) -> tuple[str, tuple[Pattern, ...]]:
        return ("matching", tuple(pattern(t[1:-1]) for t in items))

    def cond(self, items: list[Token]) -> tuple[str, Expr]:
        return ("cond", _expr(items[0]))

    def when(self, items: list[Token]) -> Expr:
        return _expr(items[0])

    def item(self, items: list[Any]) -> Item:
        first, *rest = items
        when = next((x for x in rest if isinstance(x, Expr)), None)
        if first.type == "DOTS":
            return Item(None, when)
        return Item(pattern(first[1:-1]), when, any(isinstance(x, Token) and x.type == "OPTIONAL" for x in rest))

    def path(self, items: list[Item]) -> tuple[Item, ...]:
        return tuple(items)

    def along(self, items: list[tuple[Item, ...]]) -> tuple[str, tuple[tuple[Item, ...], ...]]:
        return ("along", tuple(items))

    def each(self, items: list[Any]) -> Clause:
        name, src, *opts = items
        c = Clause("each", (str(name),), _expr(src))
        for key, value in opts:
            if key == "maximal":
                c.maximal = value
            elif key == "matching":
                c.patterns = value
            elif key == "along":
                c.paths = value
            else:
                c.cond = value
        return c

    def every(self, items: list[Any]) -> Clause:
        name, src, (_, patterns), *rest = items
        collect = rest.pop()
        c = Clause("every", (str(name),), _expr(src), patterns=patterns, collect=collect)
        if rest:
            c.cond = rest[0][1]
        return c

    def let(self, items: list[Any]) -> Clause:
        names, value, *cond = items
        return Clause("let", names, _expr(value), cond=cond[0][1] if cond else None)

    def where(self, items: list[Token]) -> Clause:
        return Clause("where", expr=_expr(items[0]))

    def group(self, items: list[tuple[str, ...]]) -> Clause:
        return Clause("group", collect=items[0])

    def order(self, items: list[Token]) -> Clause:
        return Clause("order", expr=_expr(items[0]))

    def title(self, items: list[Token]) -> Clause:
        return Clause("title", expr=_expr(items[0]))

    def assume(self, items: list[Token]) -> Clause:
        return Clause("assume", expr=_expr(items[0]))

    def block(self, items: list[Any]) -> Block:
        name = str(items.pop(0)) if items and isinstance(items[0], Token) else None
        cond = items.pop(0)[1] if items and isinstance(items[0], tuple) else None
        return Block(name, cond, items)

    def before(self, items: list[Token]) -> tuple[Expr, None, bool]:
        return (_expr(items[0]), None, True)

    def indent(self, items: list[Token]) -> Expr:
        return _expr(items[0])

    def at(self, items: list[Any]) -> tuple[Expr, Expr | None, bool]:
        return (_expr(items[0]), items[1] if len(items) > 1 else None, False)

    def insert(self, items: list[Any]) -> Edit:
        (at, indent, before), *lines = items
        return Edit("insert", at=at, indent=indent, before=before, lines=tuple(t[1:-1] for t in lines))

    def replace(self, items: list[Any]) -> Edit:
        *codes, target = items
        value = codes[0].type == "VALUE"
        *olds, new = (pattern(t[1:-1]) for t in codes if t.type == "CODE")
        return Edit("replace", at=_expr(target), patterns=tuple(olds), by=new, value=value)

    def replace_line(self, items: list[Any]) -> Edit:
        target, *lines = items
        return Edit("line", at=_expr(target), lines=tuple(t[1:-1] for t in lines))

    def replace_span(self, items: list[Any]) -> Edit:
        first, last, *lines = items
        return Edit("span", at=_expr(first), to=_expr(last), lines=tuple(t[1:-1] for t in lines))


@cache
def _grammar() -> Lark:
    return Lark(files("cpu_lang").joinpath("rules.lark").read_text(), parser="lalr", lexer="contextual")


def _items(text: str) -> list[Entry]:
    try:
        tree = _grammar().parse(text if text.endswith("\n") else text + "\n")
    except Exception as e:
        raise RuleError(f"fichier de règles illisible : {e}") from e
    try:
        items: list[Entry] = _Build().transform(tree)
    except VisitError as e:
        raise e.orig_exc from None  # a pattern or an expression that does not read
    return items


def load(text: str) -> dict[str, Rule]:
    """The rules of a rule file, by name."""
    return {r.name: r for r in _items(text) if isinstance(r, Rule)}


def programs(text: str) -> dict[str, datalog.Program]:
    """The Datalog programs of a rule file, by name."""
    return {d.name: d.program for d in _items(text) if isinstance(d, Datalog)}


def equalities(text: str) -> dict[str, list[egraph.Equality]]:
    """The equalities of a rule file, by block."""
    return {e.name: e.items for e in _items(text) if isinstance(e, Equalities)}


@cache
def equality_file(name: str) -> dict[str, list[egraph.Equality]]:
    return equalities(files("cpu_lang").joinpath(name).read_text())


@cache
def rule_file(name: str) -> dict[str, Rule]:
    return load(files("cpu_lang").joinpath(name).read_text())


@cache
def program_file(name: str) -> dict[str, datalog.Program]:
    return programs(files("cpu_lang").joinpath(name).read_text())


class Query:
    """What a Datalog program of the rule file derives from some facts (ask): `Q("rel", A, B)`
    holds when (A, B) is in the relation. A node of the tree is its id() in the facts; an
    integer or a string is itself."""

    def __init__(self, found: dict[str, set[datalog.Row]]) -> None:
        self.found = found

    def __call__(self, rel: str, *args: object) -> bool:
        if rel not in self.found:
            raise RuleError(f"relation inconnue : {rel}")
        return tuple(a if isinstance(a, (int, str)) else id(a) for a in args) in self.found[rel]


# --- matching ----------------------------------------------------------------


def _meta(node: object) -> str | None:
    if isinstance(node, s.Name) and META.fullmatch(node.ident):
        return node.ident
    return None


def match(pat: object, node: object, env: Env) -> Env | None:
    """The bindings with which `pat` is `node`, extending env; None if it is not."""
    if pat == s.Name("_"):
        return env  # `_`: anything
    name = _meta(pat)
    if name is not None:
        if name in env and env[name] is not None:
            return env if env[name] == node else None
        return {**env, name: node}
    if isinstance(pat, tuple):
        if not isinstance(node, tuple) or len(pat) != len(node):
            return None
        out: Env | None = env
        for p, n in zip(pat, node, strict=True):
            out = match(p, n, out) if out is not None else None
        return out
    if dataclasses.is_dataclass(pat) and not isinstance(pat, type):
        if type(pat) is not type(node):
            return None
        out = env
        for f in dataclasses.fields(pat):
            if f.name in SKIPPED or not f.compare:
                continue
            out = match(getattr(pat, f.name), getattr(node, f.name), out) if out is not None else None
        return out
    return env if pat == node else None


def _value(v: object) -> object:
    """A bound value as a node: a name for a string, a constant for an integer."""
    if isinstance(v, str):
        return s.Name(v)
    if isinstance(v, int) and not isinstance(v, bool):
        return s.Imm(v)
    return v


@dataclass(frozen=True)
class _Grouped:
    """An expression printed with its grouping (extract.exact), in a statement's text."""

    expr: object

    def __str__(self) -> str:
        from cpu_lang import extract  # noqa: PLC0415  (extract reads rules: no cycle at import)

        return extract.exact(self.expr)


def instantiate(pat: object, env: Env) -> object:
    """The pattern with its metavariables replaced by their values."""
    name = _meta(pat)
    if name is not None and name in env:
        return _value(env[name])
    if isinstance(pat, tuple):
        return tuple(instantiate(p, env) for p in pat)
    if dataclasses.is_dataclass(pat) and not isinstance(pat, type):
        changes = {f.name: instantiate(getattr(pat, f.name), env) for f in dataclasses.fields(pat)}
        return dataclasses.replace(pat, **changes)
    return pat


def substitute(node: object, old: object, new: object) -> object:
    """Each part of node equal to old (of its type) replaced by new."""
    if node == old and type(node) is type(old):
        return new
    if isinstance(node, tuple):
        return tuple(substitute(x, old, new) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        changes = {f.name: substitute(getattr(node, f.name), old, new) for f in dataclasses.fields(node)}
        return dataclasses.replace(node, **changes)
    return node


def maximal(node: object, holds: Callable[[object], bool]) -> Iterator[object]:
    """The largest parts of node for which `holds` is true, in order; nothing inside them."""
    if holds(node):
        yield node
        return
    if isinstance(node, (s.Name, s.Imm)) or not dataclasses.is_dataclass(node) or isinstance(node, type):
        return
    for f in dataclasses.fields(node):
        value = getattr(node, f.name)
        for v in value if isinstance(value, tuple) else (value,):
            yield from maximal(v, holds)


# --- running -----------------------------------------------------------------


@dataclass
class Made:
    """One rewrite of the source: its fields for advise.Rewrite."""

    kind: str
    title: str
    function: str | None
    text: str
    inserted: list[int]
    removed: list[int]
    assumption: str | None


class Run:
    """A rule applied to one source: its library, its lines, the names it has given."""

    def __init__(
        self, lines: list[str], library: dict[str, Any], programs: dict[str, datalog.Program] | None = None
    ) -> None:
        self.lines = lines
        self.programs = programs or {}
        self.asked: dict[tuple[str, int], Query] = {}
        names = {k: getattr(s, k) for k in dir(s) if isinstance(getattr(s, k), type)}
        safe = {k: getattr(builtins, k) for k in SAFE if hasattr(builtins, k)}
        self.globals: dict[str, Any] = {
            "__builtins__": safe,
            **names,
            "substitute": substitute,
            "flow": cfg.build,
            "ask": self.ask,
            **library,
        }

    def ask(self, name: str, facts: dict[str, Any]) -> Query:
        """The Datalog program `name` of the rule file run on these facts (once per facts)."""
        if name not in self.programs:
            raise RuleError(f"programme datalog inconnu : {name}")
        key = (name, id(facts))
        if key not in self.asked:
            self.asked[key] = Query(self.programs[name].run(facts))
        return self.asked[key]

    def eval(self, e: Expr, env: Env) -> Any:
        try:
            return eval(e.code, {**self.globals, **env})  # the project's own rule files
        except RuleError:
            raise
        except Exception as x:
            raise RuleError(f"règle : {e.text} : {type(x).__name__}: {x}") from x

    def holds(self, e: Expr | None, env: Env) -> bool:
        return e is None or bool(self.eval(e, env))

    # the query

    def query(self, clauses: list[Clause], envs: Iterator[Env]) -> Iterator[Env]:
        for c in clauses:
            envs = self._clause(c, envs)
        return envs

    def _clause(self, c: Clause, envs: Iterator[Env]) -> Iterator[Env]:
        if c.op == "group":
            yield from self._group(c.collect, envs)
            return
        if c.op == "order":
            assert c.expr is not None
            key = c.expr
            yield from sorted(envs, key=lambda env: self.eval(key, env))
            return
        for env in envs:
            yield from self._one(c, env)

    def _one(self, c: Clause, env: Env) -> Iterator[Env]:
        match c.op:
            case "where":
                if self.holds(c.expr, env):
                    yield env
            case "let":
                assert c.expr is not None
                value = self.eval(c.expr, env)
                values = value if len(c.names) > 1 else (value,)
                new = {**env, **dict(zip(c.names, values, strict=True))}
                if self.holds(c.cond, new):
                    yield new
            case "title" | "assume":
                yield {**env, f"__{c.op}": c.expr}
            case "each":
                assert c.expr is not None
                (name,) = c.names
                src = self.eval(c.expr, env)
                if c.maximal is not None:
                    test = c.maximal
                    src = maximal(src, lambda n: bool(self.eval(test, {**env, name: n})))
                if c.paths and isinstance(src, cfg.Graph):
                    yield from self._along_graph(c, env, src)
                    return
                if c.paths:
                    yield from self._along(c, env, tuple(src))
                    return
                for x in src:
                    got = self._matched(c, {**env, name: x}, x)
                    if got is not None:
                        yield got
            case "every":
                yield from self._every(c, env)

    def _matched(self, c: Clause, env: Env, x: object) -> Env | None:
        """The first pattern x matches (and with which the condition holds)."""
        if not c.patterns:
            return env if self.holds(c.cond, env) else None
        for p in c.patterns:
            new = match(p.node, x, env)
            if new is not None and self.holds(c.cond, new):
                return new
        return None

    def _along(self, c: Clause, env: Env, seq: tuple[object, ...]) -> Iterator[Env]:
        """The runs of statements a path pattern matches, as regular expressions find them:
        leftmost first, `...` as long as it can, the next search after the end of a run."""
        k = 0
        while k < len(seq):
            for path in c.paths:
                found = self._path(path, seq, k, env)
                if found is not None and found[0] > k:
                    end, got = found
                    run = {**got, c.names[0]: seq[k:end]}
                    if self.holds(c.cond, run):
                        yield run
                        k = end
                        break
            else:
                k += 1

    def _path(self, items: tuple[Item, ...], seq: tuple[object, ...], k: int, env: Env) -> tuple[int, Env] | None:
        """Where the path ends when it starts at seq[k], and its bindings; None if it does not."""
        if not items:
            return k, env
        first, rest = items[0], items[1:]
        if first.pattern is None:
            end = k
            while end < len(seq) and self.holds(first.when, {**env, "X": seq[end]}):
                end += 1
            for stop in range(end, k - 1, -1):
                if (found := self._path(rest, seq, stop, env)) is not None:
                    return found
            return None
        got = match(first.pattern.node, seq[k], env) if k < len(seq) else None
        if got is not None and self.holds(first.when, {**got, "X": seq[k]}):
            found = self._path(rest, seq, k + 1, got)
            if found is not None:
                return found
        return self._path(rest, seq, k, env) if first.optional else None

    def _along_graph(self, c: Clause, env: Env, graph: cfg.Graph) -> Iterator[Env]:
        """On a control-flow graph: each path a pattern matches, from each node in the order of
        the source (there is one), R the statements its steps took (not those of `...`)."""
        seen: set[tuple[object, ...]] = set()
        for start in graph.nodes:
            for path in c.paths:
                for taken, got in self._walk(path, start, env, ()):
                    key = (tuple(map(id, taken)), *((k, _key(v)) for k, v in got.items()))
                    run = {**got, c.names[0]: tuple(n.stmt for n in taken)}
                    if taken and key not in seen and self.holds(c.cond, run):
                        seen.add(key)
                        yield run

    def _walk(
        self, items: tuple[Item, ...], node: cfg.Node, env: Env, taken: tuple[cfg.Node, ...]
    ) -> Iterator[tuple[tuple[cfg.Node, ...], Env]]:
        """The ways the steps match from this node on: what they took, their bindings."""
        if not items:
            yield taken, env
            return
        first, rest = items[0], items[1:]
        if first.pattern is None:  # `...`: every node reached through nodes satisfying when
            reached, todo = {id(node): node}, [node]
            while todo:
                n = todo.pop()
                if n.stmt is not None and self.holds(first.when, {**env, "X": n.code}):
                    for m in n.succ:
                        if id(m) not in reached:
                            reached[id(m)] = m
                            todo.append(m)
            for n in reached.values():
                yield from self._walk(rest, n, env, taken)
            return
        got = match(first.pattern.node, node.code, env) if node.stmt is not None else None
        if got is not None and self.holds(first.when, {**got, "X": node.code}):
            if not rest:
                yield (*taken, node), got
            for m in node.succ if rest else ():
                yield from self._walk(rest, m, got, (*taken, node))
        if first.optional:
            yield from self._walk(rest, node, env, taken)

    def _every(self, c: Clause, env: Env) -> Iterator[Env]:
        """Every element matches; the collected metavariables listed, the others unified (None
        when no element binds them)."""
        assert c.expr is not None
        free = {m for p in c.patterns for m in META.findall(p.text) if m not in env and m not in c.collect}
        out, lists = {**env, **dict.fromkeys(free)}, {m: list[object]() for m in c.collect}
        for x in self.eval(c.expr, env):
            got = self._matched(c, {**out, c.names[0]: x}, x)
            if got is None:
                return
            for m in c.collect:
                lists[m].append(got.pop(m, None))
            out = {k: v for k, v in got.items() if k != c.names[0]}
        yield {**out, **lists}

    def _group(self, collect: tuple[str, ...], envs: Iterator[Env]) -> Iterator[Env]:
        groups: dict[tuple[object, ...], Env] = {}
        for env in envs:
            key = tuple((k, _key(v)) for k, v in env.items() if k not in collect)
            if key not in groups:
                groups[key] = {**env, **{m: [] for m in collect}}
            for m in collect:
                groups[key][m].append(env[m])
        yield from groups.values()

    # the rewrites

    def rewrites(self, rule: Rule) -> Iterator[Made]:
        for env in self.query(rule.clauses, iter([{}])):
            for b in rule.blocks:
                if not self.holds(b.cond, env):
                    continue
                made = self._block(rule, b, env)
                if made is not None:
                    yield made

    def _block(self, rule: Rule, b: Block, env: Env) -> Made | None:
        clauses = [st for st in b.steps if isinstance(st, Clause)]
        found = next(self.query(clauses, iter([env])), None)
        if found is None:
            return None
        changes: dict[int, list[str]] = {}
        inserted: dict[int, list[str]] = {}
        made = Made(rule.kind, "", None, "", [], [], None)
        for e in b.steps:
            if isinstance(e, Edit):
                self._edit(e, found, changes, inserted, made)
        made.text = "".join(
            f"{x}\n" for k, line in enumerate(self.lines, 1) for x in [*inserted.get(k, []), *changes.get(k, [line])]
        )
        made.title = self.eval(found["__title"], found) if "__title" in found else rule.name
        made.assumption = self.eval(found["__assume"], found) if "__assume" in found else None
        function = found.get("F")
        made.function = function.name if isinstance(function, s.Function) else None
        return made

    def _line(self, v: object) -> int:
        return v if isinstance(v, int) else int(getattr(v, "line", 0))

    def _indent(self, v: object) -> str:
        if isinstance(v, str):
            return v
        line = self.lines[self._line(v) - 1]
        return line[: len(line) - len(line.lstrip())]

    def _edit(
        self, e: Edit, env: Env, changes: dict[int, list[str]], inserted: dict[int, list[str]], made: Made
    ) -> None:
        assert e.at is not None
        if e.op == "replace":
            assert e.by is not None
            targets = self.eval(e.at, env)
            for st in targets if isinstance(targets, list) else [targets]:
                new: object = st
                for one in _zipped([*e.patterns, e.by], env):
                    by = instantiate(e.by.node, one)
                    for p in e.patterns:
                        new = substitute(new, instantiate(p.node, one), by)
                if e.value:  # the value only: `a[i] = a[i] + 1` keeps what it writes
                    part = "value" if isinstance(st, s.Assign) else "init"
                    # written with its grouping: x + (x + 1 + x) is not ((x + x) + 1) + x, the
                    # same value but not the same instructions (an extracted form, #694)
                    new = dataclasses.replace(st, **{part: _Grouped(getattr(new, part))})
                changes[st.line] = [self._indent(st) + str(new)]
            return
        where = self.eval(e.at, env)
        at = self._line(where)
        pad = self._indent(self.eval(e.indent, env) if e.indent is not None else where)
        text = [pad + t if t else "" for t in self.render(e.lines, env)]
        if e.op == "insert":
            inserted.setdefault(at, []).extend(text)
            made.inserted += [at] * len(text)
        elif e.op == "line":
            changes[at] = text
        else:
            assert e.to is not None
            last = self._line(self.eval(e.to, env))
            changes[at] = text
            changes.update({k: [] for k in range(at + 1, last + 1)})
            made.removed += [last + 1] * (last - at + 1 - len(text))

    def render(self, templates: tuple[str, ...], env: Env) -> list[str]:
        """The template lines, metavariables and {expressions} replaced; a line with a list
        metavariable once per element."""
        out: list[str] = []
        for t in templates:
            fstring, used = _fstring(t, env)
            code = _expr("f" + repr(fstring))
            out += [self.eval(code, one) for one in _zipped_names(used, env)]
        return out


def _key(v: object) -> object:
    try:
        hash(v)
    except TypeError:
        return ("id", id(v))
    return v


def _fstring(template: str, env: Env) -> tuple[str, set[str]]:
    """The template as an f-string: each bound metavariable outside braces becomes {NAME}."""
    out, used, depth, k = [], set(), 0, 0
    while k < len(template):
        two = template[k : k + 2]
        if depth == 0 and two in ("{{", "}}"):
            out.append(two)
            k += 2
            continue
        ch = template[k]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif (m := META.match(template, k)) and depth == 0 and m.group() in env and not template[k - 1 : k].isalnum():
            out.append("{" + m.group() + "}")
            used.add(m.group())
            k = m.end()
            continue
        out.append(ch)
        k += 1
    return "".join(out), used


def _zipped_names(names: set[str], env: Env) -> Iterator[Env]:
    lists = [n for n in names if isinstance(env.get(n), list)]
    if not lists:
        yield env
        return
    for k in range(min(len(env[n]) for n in lists)):
        yield {**env, **{n: env[n][k] for n in lists}}


def _zipped(patterns: list[Pattern], env: Env) -> Iterator[Env]:
    return _zipped_names({m for p in patterns for m in META.findall(p.text)}, env)


def apply(file: str, name: str, lines: list[str], library: dict[str, Any]) -> Iterator[Made]:
    """The rewrites the rule `name` of `file` makes of these lines."""
    rules = rule_file(file)
    if name not in rules:
        raise RuleError(f"règle inconnue : {name}")
    yield from Run(lines, library, program_file(file)).rewrites(rules[name])
