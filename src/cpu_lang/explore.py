"""Explore schedules: one function, several values of its leading comptime constants.

    cpu-lang explore examples/expr.cl -f dot --set U=1,2,4,8 --per "8*U"

Each combination is expanded as a schedule, checked and simulated like any function;
the table compares the costs. The cost per element makes different unrollings comparable:
elements per iteration are known for a generated loop (sum, max...), otherwise given by
--per (a formula of the constants).

`--set rc.Table=shared,biased` compares how the references of a type are counted (#100,
std.rc): each `rc<Table, ...>` of the module takes that mode, `local` being `rc<Table>`;
`--apply` writes the best one in the types of the file.
"""

from __future__ import annotations

import ast
import dataclasses
import itertools
import operator
import re
from dataclasses import dataclass
from typing import Any

from cpu_lang import comptime, parser, planning, sema
from cpu_lang import syntax as s
from cpu_lang.ir import Level
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.target import TARGETS
from cpu_lang.uarch.model import Uarch


class ExploreError(Exception):
    pass


@dataclass
class Point:
    values: dict[str, int | str]  # a str: a planning choice (`D = tree`, planning.py)
    report: LoopReport | None = None
    error: str | None = None
    per: float | None = None  # elements per iteration

    @property
    def cycles_per_element(self) -> float | None:
        if self.report is None or not self.per:
            return None
        return self.report.cycles_per_iter / self.per


def parse_grid(items: list[str]) -> dict[str, list[int | str]]:
    """["U=1,2,4", "D=table,tree"] -> {"U": [1, 2, 4], "D": ["table", "tree"]}: integers, or
    the names of a planning choice."""
    grid: dict[str, list[int | str]] = {}
    for item in items:
        name, sep, values = item.partition("=")
        if not sep:
            raise ExploreError(f"--set {item}: attendu NOM=v1,v2,...")
        words = [v.strip() for v in values.split(",") if v.strip()]
        try:
            grid[name.strip()] = [int(v, 0) for v in words]
        except ValueError:
            if not all(w.isidentifier() for w in words):
                raise ExploreError(f"--set {item}: des entiers, ou des noms (table,tree,chain)") from None
            grid[name.strip()] = list(words)
    return grid


RC_MODES = ("local", "shared", "biased")


def _rc_kind(t: str, mode: str) -> str:
    return f"rc<{t}>" if mode == "local" else f"rc<{t}, {mode}>"


def rc_rewrite(text: str, modes: dict[str, str]) -> str:
    """Each rc<T>, rc<T, shared>, rc<T, biased> of a type in modes, with its mode (an immortal,
    rc<T, frozen>, stays as it is)."""
    for t, mode in modes.items():
        text = re.sub(rf"(?<![\w.])rc<{t}(?:, (?:shared|biased))?>", _rc_kind(t, mode), text)
    return text


def _rc_module(node: Any, modes: dict[str, str]) -> Any:
    if isinstance(node, str):
        return rc_rewrite(node, modes) if "rc<" in node else node
    if isinstance(node, tuple | list):
        items = [_rc_module(x, modes) for x in node]
        if all(a is b for a, b in zip(items, node, strict=True)):
            return node
        return tuple(items) if isinstance(node, tuple) else items
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        changed = {}
        for f in dataclasses.fields(node):
            old = getattr(node, f.name)
            new = _rc_module(old, modes)
            if new is not old:
                changed[f.name] = new
        return dataclasses.replace(node, **changed) if changed else node
    return node


def rc_modes(point: Point) -> dict[str, str]:
    """{type: mode} of the rc.T keys of a point."""
    return {k[3:]: str(v) for k, v in point.values.items() if k.startswith("rc.")}


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.FloorDiv: operator.floordiv}


def evaluate(formula: str, values: dict[str, int]) -> float:
    """A small arithmetic formula of the constants: "8*U", "U*V + 1"."""

    def ev(node: ast.expr) -> float:
        match node:
            case ast.Constant(value=int() | float() as v):
                return v
            case ast.Name(id=name) if name in values:
                return values[name]
            case ast.BinOp(left, op, right) if type(op) in _OPS:
                return float(_OPS[type(op)](ev(left), ev(right)))
        raise ExploreError(f"--per {formula}: seuls nombres, constantes ({', '.join(values)}) et + - * //")

    try:
        tree = ast.parse(formula, mode="eval")
    except SyntaxError as e:
        raise ExploreError(f"--per {formula}: formule invalide") from e
    return ev(tree.body)


def explore(
    module: s.Module, function: str, grid: dict[str, list[int | str]], ua: Uarch, *, per: str | None = None
) -> list[Point]:
    """`module` must not be expanded yet (parser.parse(..., expand=False))."""
    f = next((g for g in module.functions if g.name == function), None)
    if f is None:
        raise ExploreError(f"fonction inconnue '{function}'")
    settled = comptime.settle(module)  # comptime U = N * 2: a number, which the grid can change
    f = next(g for g in settled.functions if g.name == function)
    params = comptime.parameters(f)
    choices = planning.choices(f)
    structs = {st.name for st in module.structs}
    for key, values in grid.items():
        if not key.startswith("rc."):
            continue
        if key[3:] not in structs:
            raise ExploreError(f"--set {key} : {key[3:]} n'est pas une struct du module")
        wrong = [v for v in values if v not in RC_MODES]
        if wrong:
            raise ExploreError(f"--set {key} : {wrong[0]} n'est pas un comptage ({', '.join(RC_MODES)})")
    unknown = [k for k in grid if k not in params and k not in choices and not k.startswith("rc.")]
    if unknown:
        raise ExploreError(
            f"'{unknown[0]}' n'est pas une constante comptime en tête de {function} (paramètres: "
            f"{', '.join([*params, *choices]) or 'aucun'})"
        )
    for name, values in grid.items():
        named = [v for v in values if isinstance(v, str)]
        if name in params and named:
            raise ExploreError(f"'{name}' est une constante entière de {function}, pas un choix ({named[0]})")
        if name in choices and len(named) != len(values):
            raise ExploreError(f"'{name}' est un choix de {function} ({choices[name]}), pas un entier")
    names = list(grid)
    points: list[Point] = []
    for combo in itertools.product(*(grid[n] for n in names)):
        chosen = dict(zip(names, combo, strict=True))
        numbers = {**params, **{k: v for k, v in chosen.items() if isinstance(v, int)}}
        point = Point(chosen, per=evaluate(per, numbers) if per else None)
        points.append(point)
        variant = f"{function}__" + "_".join(f"{n.replace('.', '_')}{v}" for n, v in zip(names, combo, strict=True))
        planned = tuple((n, v) for n, v in zip(names, combo, strict=True) if not n.startswith("rc."))
        sched = s.Schedule(variant, function, planned, (), f.line)
        counted = _rc_module(module, rc_modes(point)) if rc_modes(point) else module
        try:  # the whole module (its structs, enums, distinct types), with this schedule alone
            expanded = parser.expand_module(dataclasses.replace(counted, schedules=[sched]))
        except parser.ParseError as e:
            point.error = e.message
            continue
        program, diags = sema.analyze(expanded, avx512=ua.avx512, target=TARGETS[ua.isa], keep=frozenset({variant}))
        errors = [d for d in diags if d.level is Level.ERROR]
        if errors:
            point.error = errors[0].message
            continue
        g = program.function(variant)
        assert g is not None
        loops = [lp for lp in g.loops() if lp.is_innermost]
        if not loops:
            point.error = "aucune boucle"
            continue
        point.report = analyze_loop(g, loops[0], ua, program=program)
        if point.per is None and loops[0].elements:
            point.per = loops[0].elements
    return points


def best(points: list[Point]) -> Point | None:
    """The cheapest, per element when that is known; the first of them: at equal cost, fewer registers."""
    per = any(p.per for p in points)

    def cost(p: Point) -> float:
        if p.report is None:
            return float("inf")
        return p.cycles_per_element if per and p.cycles_per_element is not None else p.report.cycles_per_iter

    found = min(points, key=cost, default=None)
    return found if found is not None and found.report is not None else None


def schedule_line(function: str, point: Point) -> str | None:
    """`schedule kernel_MR6_NR2 = kernel(MR = 6, NR = 2)`: the point as a line of the file (the
    rc.T keys go in the types, rc_rewrite; None when only they were explored)."""
    values = {n: v for n, v in point.values.items() if not n.startswith("rc.")}
    if not values:
        return None
    name = "_".join([function, *(f"{n}{v}" for n, v in values.items())])
    return f"schedule {name} = {function}({', '.join(f'{n} = {v}' for n, v in values.items())})"
