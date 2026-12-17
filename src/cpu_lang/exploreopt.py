"""Find the passes of `@opt(...)` for the loops of a function, and write them in the file (#366).

    cpu-lang explore prog.cl -f sum --opt            # what was tried, the best line for each loop
    cpu-lang explore prog.cl -f sum --opt --apply    # written above the loops

Each outermost loop is a scope. A plan is grown one pass at a time: a pass that is refused ends
there; of the plans that compile, the WIDTH cheapest are grown again, even those that gain nothing
yet (inline, then sroa). The cost is what `require(cycles_per_iter)` sees: cycles per turn of the loop
as written. Then each pass that the best plan does not need is taken out.

The result is a line of source: the next compilation runs these passes and nothing else. The
search never runs by itself.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from pathlib import Path

from cpu_lang import parser, sema, variants
from cpu_lang import syntax as s
from cpu_lang.exprs import callees, type_of
from cpu_lang.ir import Level
from cpu_lang.optrequire import same_source
from cpu_lang.optscope import nodes
from cpu_lang.target import select
from cpu_lang.uarch.model import Uarch

PLAIN = ("licm", "cse", "strength_reduce", "lftr", "if_convert", "fission")
LOOPS = (s.While, s.For, s.ForEach, s.GenFor, s.Loop, s.Reduction)
WIDTH = 3  # plans grown at each step
DEPTH = 6  # passes in a plan
ANY = 10**12  # a bound that always holds: the cost is wanted, not a check
GAIN = 0.01  # relative: less is rounding of the simulation, a shorter plan wins


@dataclasses.dataclass(frozen=True)
class Plan:
    passes: tuple[str, ...]
    cycles: float  # per turn of the loop as written
    after: str = dataclasses.field(default="", compare=False)  # the statements, to see two plans that give the same

    def __str__(self) -> str:
        return f"@opt({', '.join(self.passes)})" if self.passes else "sans passe"


@dataclasses.dataclass
class Explored:
    """The plans of one loop."""

    line: int  # where its annotation goes
    loop: int
    written: float
    plans: list[Plan]  # all those that compile, the cheapest first
    refused: int

    @property
    def best(self) -> Plan | None:
        """None: no plan is worth a line."""
        if not self.plans or self.plans[0].cycles >= self.written * (1 - GAIN):
            return None
        return self.plans[0]


class ExploreOptError(Exception):
    pass


def explore(
    text: str, path: Path, function: str, ua: Uarch, simulated: Callable[[Plan], None] = lambda p: None
) -> list[Explored]:
    """`simulated`: told of each plan as it is measured."""
    module = parser.parse(text, expand=False, base=path.parent)
    f = next((g for g in module.functions if g.name == function and g.source is None), None)
    if f is None:
        raise ExploreOptError(f"fonction inconnue '{function}'")
    if any(isinstance(n, s.OptMode) for n in nodes(f.body)):
        raise ExploreOptError(f"{function} a déjà un @opt(...) : enlève-le pour chercher à nouveau")
    loops = list(_outermost(f.body))
    if not loops:
        raise ExploreOptError(f"aucune boucle dans {function}")
    lines = text.splitlines()
    out = []
    for loop in loops:
        search = _Search(lines, path, function, ua, line=_above(lines, loop.line), simulated=simulated)
        with same_source():
            out.append(search.run(loop.line, _candidates(f, loop)))
    return out


def annotated(text: str, found: list[Explored]) -> str:
    """The source with the best plan of each loop written above it."""
    lines = text.splitlines()
    for e in sorted(found, key=lambda e: -e.line):
        if e.best is not None:
            lines.insert(e.line - 1, _indented(lines, e.line, str(e.best)))
    return "\n".join(lines) + "\n"


def _outermost(body: object) -> Iterator[s.Stmt]:
    if isinstance(body, LOOPS):
        yield body
    elif isinstance(body, tuple):
        for x in body:
            yield from _outermost(x)
    elif dataclasses.is_dataclass(body) and not isinstance(body, type):
        for field in dataclasses.fields(body):
            yield from _outermost(getattr(body, field.name))


def _candidates(f: s.Function, loop: s.Stmt) -> list[str]:
    """The passes worth trying: with the structs and frames of f that the loop names, and its callees."""
    named = {n.ident for n in nodes(loop) if isinstance(n, s.Name)}
    named |= {str(n.base) for n in nodes(loop) if isinstance(n, s.Index)}
    held = [
        d.name
        for d in nodes(f.body)
        if isinstance(d, s.VarDecl) and type_of(d.kind or "") is None and any(n.split(".")[0] == d.name for n in named)
    ]
    called = sorted(callees(dataclasses.replace(f, body=(loop,))))
    out = [f"flatten({v})" for v in held] + [f"sroa({v})" for v in held] + [f"inline({g})" for g in called]
    return [*dict.fromkeys(out), *PLAIN]


def _above(lines: list[str], line: int) -> int:
    """The first attribute of the loop (@expect, @cold...): @opt goes before them."""
    while line > 1 and lines[line - 2].lstrip().startswith("@"):
        line -= 1
    return line


def _indented(lines: list[str], line: int, text: str) -> str:
    at = lines[line - 1]
    return at[: len(at) - len(at.lstrip())] + text


class _Search:
    def __init__(
        self, lines: list[str], path: Path, function: str, ua: Uarch, *, line: int, simulated: Callable[[Plan], None]
    ) -> None:
        self.lines, self.path, self.function, self.ua, self.line = lines, path, function, ua, line
        self.simulated = simulated
        self.costs: dict[str, float] = {}  # statements -> cycles
        self.seen: dict[tuple[str, ...], Plan | None] = {}
        self.written = 0.0

    def run(self, loop: int, candidates: list[str]) -> Explored:
        start = self.plan(())
        assert start is not None  # plan raises when the loop as written cannot be simulated
        self.written = start.cycles
        wave = [start]
        kept: dict[str, Plan] = {}  # the shortest plan for each result
        for _ in range(DEPTH):
            grown = [self.plan((*p.passes, c)) for p in wave for c in candidates if c not in p.passes]
            new = []
            for p in sorted((p for p in grown if p is not None), key=_rank):
                if p.after != start.after and p.after not in kept:
                    kept[p.after] = p
                    new.append(p)
            wave = new[:WIDTH]
            if not wave:
                break
        plans = sorted(kept.values(), key=_rank)
        if plans:
            plans[0] = self.shortest(plans)
        refused = sum(p is None for p in self.seen.values())
        return Explored(self.line, loop, self.written, plans, refused)

    def shortest(self, plans: list[Plan]) -> Plan:
        """The best plan without the passes it does not need."""
        most = plans[0].cycles + GAIN * self.written
        best = min((p for p in plans if p.cycles <= most), key=lambda p: (len(p.passes), p.cycles))
        for k in reversed(range(len(best.passes))):
            fewer = self.plan(best.passes[:k] + best.passes[k + 1 :])
            if fewer is not None and fewer.cycles <= most:
                best = fewer
        return best

    def plan(self, passes: tuple[str, ...]) -> Plan | None:
        if passes not in self.seen:
            self.seen[passes] = self.measure(passes)
        return self.seen[passes]

    def measure(self, passes: tuple[str, ...]) -> Plan | None:
        """The plan compiled, then simulated if its code is new; None when a pass is refused."""
        after = ""
        if passes:
            if (done := self.compiled(passes)) is None:
                return None
            after = _statements(done)
            if after in self.costs:
                return Plan(passes, self.costs[after], after)
        if (done := self.compiled((*passes, f"require({self.ua.key}: cycles_per_iter <= {ANY})"))) is None:
            return None
        assert done.cost is not None
        after = _statements(done)
        self.costs[after] = done.cost[0]
        self.simulated(Plan(passes, done.cost[0], after))
        return Plan(passes, done.cost[0], after)

    def compiled(self, passes: tuple[str, ...]) -> s.Applied | None:
        """What the last pass left of the loop, None when one is refused."""
        lines = [*self.lines]
        lines.insert(self.line - 1, _indented(lines, self.line, f"@opt({', '.join(passes)})"))
        done, wrong = _compiled("\n".join(lines) + "\n", self.path, self.ua)
        if wrong is None:
            return [a for a in done if a.function == self.function][-1]
        if len(passes) == 1 and passes[0].startswith("require("):
            raise ExploreOptError(f"boucle ligne {self.line} : {wrong}")
        return None


def _compiled(text: str, path: Path, ua: Uarch) -> tuple[tuple[s.Applied, ...], str | None]:
    """What the passes of a source did, the first error."""
    try:
        module = parser.parse(text, expand=False, base=path.parent)
        machine = select(module.target, None)
        module, _ = parser.select_variants(module, variants.Machine(machine.name, ua.key))
        program, diags = sema.analyze(parser.expand_module(module), avx512=ua.avx512, target=machine)
    except parser.ParseError as e:
        return (), e.message
    return program.applied, next((d.message for d in diags if d.level is Level.ERROR), None)


def reproduced(text: str, path: Path, function: str, ua: Uarch, found: list[Explored]) -> bool:
    """The annotated source gives the loops that were simulated, statement for statement."""
    done, wrong = _compiled(text, path, ua)
    results = {_statements(a) for a in done if a.function == function}
    return wrong is None and all(e.best.after in results for e in found if e.best is not None)


def _statements(a: s.Applied) -> str:
    return "\n".join(str(st) for st in a.after)


def _rank(p: Plan) -> tuple[float, int]:
    return round(p.cycles, 2), len(p.passes)
