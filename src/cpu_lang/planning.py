"""Planning choices: what a function computes, apart from how (#56, the principle of `schedule`).

A choice is a leading `comptime` constant whose value is a name, `comptime D = table`, used
where the compiler would otherwise decide alone:

- `match lower(D) (op) { ... }`: the dispatch of a match, LOWERINGS (`table`: a jump table,
  `tree`: a binary search of compares, `chain`: one compare per value). `match lower(tree)`
  writes the choice in place, without a constant.
- `p: ptr<Sample> layout(L)`: LAYOUTS, `aos` (the structs side by side, as written) or `soa`:
  one array per field, the parameter replaced by one pointer per field in declaration order
  (`p_value: ptr<f64>, p_weight: ptr<f64>`), `p[i].value` read as `p_value[i]`. Nothing
  hidden: the signature says what the caller passes. Only field accesses: a whole struct,
  `p` passed on or moved, is refused there.

`schedule f_tree = f(D = tree)` is f with another choice, and `cpu-lang explore f --set
D=table,tree,chain` compares them, like the integer constants (`U = 8`). Resolved here, before
comptime: the choices leave the function, their uses carry the value."""

from __future__ import annotations

import dataclasses

from cpu_lang import syntax as s

LOWERINGS = ("table", "tree", "chain")
LAYOUTS = ("aos", "soa")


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


def apply(f: s.Function, overrides: dict[str, int | str], structs: dict[str, s.Struct] | None = None) -> s.Function:
    """f with its choices resolved (the schedule's values first), their constants removed;
    `structs`: the module's, for `layout(soa)`."""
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
    f = dataclasses.replace(f, body=body)
    for param in f.params:
        if param.layout is None:
            continue
        layout = values.get(param.layout, param.layout)
        if layout not in LAYOUTS:
            what = (
                f"'{param.layout}' vaut {layout}, pas une disposition connue"
                if param.layout in values
                else f"'{layout}' n'est ni un choix comptime de {f.name}, ni une disposition connue"
            )
            raise PlanningError(f"{param.name} layout({param.layout}) : {what} ({', '.join(LAYOUTS)})", param.line)
        f = _soa(f, param, structs or {}) if layout == "soa" else _resolved(f, param, layout)
    return f


def _resolved(f: s.Function, param: s.Param, layout: str) -> s.Function:
    params = tuple(dataclasses.replace(p, layout=layout) if p is param else p for p in f.params)
    return dataclasses.replace(f, params=params)


def _soa(f: s.Function, param: s.Param, structs: dict[str, s.Struct]) -> s.Function:
    """f with `param: ptr<S>` replaced by one pointer per field of S, its accesses moved."""
    from cpu_lang.comptime import used_names  # noqa: PLC0415

    name, where = param.name, f"{param.name} layout(soa)"
    kind = param.kind.removeprefix("ptr<").removesuffix(">")
    struct = structs.get(kind) if param.kind.startswith("ptr<") else None
    if struct is None or struct.union:
        raise PlanningError(f"{where} : un ptr<struct> attendu (ici {param.kind})", param.line)
    for field, ftype in struct.fields:
        if ftype in structs or ftype.startswith("["):
            raise PlanningError(
                f"{where} : le champ {field} de {struct.name} est {ftype} ; soa sépare des champs scalaires",
                param.line,
            )
    if param.pin is not None or param.copy or param.check:
        raise PlanningError(f"{where} : sans registre imposé, copy ni check", param.line)
    for key, _ in f.data:
        if key == name or key.startswith(f"{name}."):
            raise PlanningError(f"{where} : @data({key} = ...) ne dit pas lequel des tableaux", f.line)

    def moved(node: object) -> object:
        if isinstance(node, s.Index) and node.base == name and node.field is not None:
            field = node.field.split(".", 1)[0]
            if field not in dict(struct.fields) or "." in node.field:
                return node  # an unknown field: sema says so, on the original name
            return s.Index(f"{name}_{field}", moved(node.index), None)  # type: ignore[arg-type]
        if isinstance(node, tuple):
            return tuple(moved(x) for x in node)
        if dataclasses.is_dataclass(node) and not isinstance(node, type):
            changes = {fl.name: moved(getattr(node, fl.name)) for fl in dataclasses.fields(node)}
            return dataclasses.replace(node, **changes)
        return node

    body = moved(f.body)
    assert isinstance(body, tuple)
    for st in body:
        if name in set(used_names(st)):
            raise PlanningError(
                f"{where} : {name} n'est lu que champ par champ ({name}[i].champ) ; ici en entier",
                _line(st, name, f.line),
            )
    params: list[s.Param] = []
    for p in f.params:
        if p is not param:
            params.append(p)
            continue
        params += [
            s.Param(f"{name}_{field}", f"ptr<{ftype}>", p.line, align=p.align, noalias=p.noalias, layout="soa")
            for field, ftype in struct.fields
        ]
    contents = tuple(
        (f"{name}_{field}", dist) if key == name else (key, dist)
        for key, dist in f.contents
        for field in ([fld for fld, _ in struct.fields] if key == name else [""])
    )
    return dataclasses.replace(f, params=tuple(params), body=body, contents=contents)


def _line(st: object, name: str, default: int) -> int:
    """The line of the innermost statement of st that mentions `name`."""
    from cpu_lang.comptime import used_names  # noqa: PLC0415

    line = getattr(st, "line", default)
    if not dataclasses.is_dataclass(st) or isinstance(st, type):
        return line
    for fl in dataclasses.fields(st):
        value = getattr(st, fl.name)
        for child in value if isinstance(value, tuple) else (value,):
            if hasattr(child, "line") and name in set(used_names(child)):
                return _line(child, name, line)
    return line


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
