"""Planning choices: what a function computes, apart from how (#56, the principle of `schedule`).

A choice is a leading `comptime` constant whose value is a name, `comptime D = table`, used
where the compiler would otherwise decide alone:

- `match lower(D) (op) { ... }`: the dispatch of a match, LOWERINGS (`table`: a jump table,
  `tree`: a binary search of compares, `chain`: one compare per value). `match lower(tree)`
  writes the choice in place, without a constant.

`schedule f_tree = f(D = tree)` is f with another choice, and `cpu-lang explore f --set
D=table,tree,chain` compares them, like the integer constants (`U = 8`). Resolved here, before
comptime: the choices leave the function, their uses carry the value."""

from __future__ import annotations

import dataclasses

from cpu_lang import syntax as s

LOWERINGS = ("table", "tree", "chain")


class PlanningError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def choices(f: s.Function) -> dict[str, str]:
    """The leading comptime constants of f that are named values: its planning choices."""
    out: dict[str, str] = {}
    for st in f.body:
        if not isinstance(st, s.ComptimeLet):
            break
        if isinstance(st.value, str):
            out[st.name] = st.value
    return out


def apply(f: s.Function, overrides: dict[str, int | str]) -> s.Function:
    """f with its choices resolved (the schedule's values first), their constants removed."""
    own = choices(f)
    values = dict(own)
    for name, value in overrides.items():
        if name not in own:
            continue  # an integer constant: comptime's
        if not isinstance(value, str):
            raise PlanningError(f"{f.name} : '{name}' est un choix ({own[name]}), pas un entier ({value})", f.line)
        values[name] = value
    leading = 0
    for st in f.body:
        if not isinstance(st, s.ComptimeLet):
            break
        leading += 1
    head = tuple(st for st in f.body[:leading] if not (isinstance(st, s.ComptimeLet) and isinstance(st.value, str)))
    body = (*head, *_stmts(f.body[leading:], values, f.name))
    return dataclasses.replace(f, body=body)


def _stmts(body: tuple[s.Stmt, ...], values: dict[str, str], fn: str) -> tuple[s.Stmt, ...]:
    return tuple(_stmt(st, values, fn) for st in body)


def _stmt(st: s.Stmt, values: dict[str, str], fn: str) -> s.Stmt:
    if isinstance(st, s.ComptimeLet) and isinstance(st.value, str):
        raise PlanningError(f"choix comptime '{st.name}' : en tête de {fn}, avant toute instruction", st.line)
    if isinstance(st, s.Match):
        arms = tuple(dataclasses.replace(a, body=_stmts(a.body, values, fn)) for a in st.arms)
        lower = st.lower
        if lower is not None:
            lower = values.get(lower, lower)
            if lower not in LOWERINGS:
                known = ", ".join(LOWERINGS)
                what = (
                    f"'{st.lower}' vaut {lower}, pas une forme connue"
                    if st.lower in values
                    else f"'{lower}' n'est ni un choix comptime de {fn}, ni une forme connue"
                )
                raise PlanningError(f"match lower({st.lower}) : {what} ({known})", st.line)
        return dataclasses.replace(st, arms=arms, lower=lower)
    changes: dict[str, object] = {}
    for field in dataclasses.fields(st):
        value = getattr(st, field.name)
        if isinstance(value, tuple) and value and all(_is_stmt(x) for x in value):
            changes[field.name] = _stmts(value, values, fn)
        elif isinstance(value, tuple) and value and all(isinstance(x, s.Arm) for x in value):
            changes[field.name] = tuple(dataclasses.replace(a, body=_stmts(a.body, values, fn)) for a in value)
    return dataclasses.replace(st, **changes) if changes else st  # type: ignore[arg-type]


def _is_stmt(x: object) -> bool:
    return dataclasses.is_dataclass(x) and hasattr(x, "line") and not isinstance(x, s.Arm)
