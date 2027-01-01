"""The syntax tree as text (#250): the format the parser of the self-hosted compiler
(bootstrap/parse.cl) prints too, byte for byte.

One top-level item per line, as an S-expression: `(Class field field ...)`, its fields in their
order, a field left at its default skipped and the ones after it named (`init=...`). A string is
written between quotes with \\ \" \n escaped, a tuple between brackets, None `nil`, a bool `1` or
`0`. The tree is the one `parser.parse(..., expand=False, imports=False)` gives: the file's own
code, its comptime not expanded. The other fields of the module come after, one a line,
`name=value`, when not at their default (`target="x86_64"`, `generic_uses=[["Vec" 12]]`).
"""

from __future__ import annotations

import dataclasses
from typing import Any

from cpu_lang import syntax as s

_ITEMS = ("imports", "globals", "structs", "enums", "functions", "tests")


def _text(x: str) -> str:
    return '"' + x.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def node(x: Any) -> str:
    """One value as text."""
    if x is None:
        return "nil"
    if isinstance(x, bool):
        return "1" if x else "0"
    if isinstance(x, int):
        return str(x)
    if isinstance(x, str):
        return _text(x)
    if isinstance(x, tuple | list):
        return "[" + " ".join(node(e) for e in x) + "]"
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        parts = [type(x).__name__]
        named = False
        for f in dataclasses.fields(x):
            v = getattr(x, f.name)
            default = (
                f.default
                if f.default is not dataclasses.MISSING
                else (f.default_factory() if f.default_factory is not dataclasses.MISSING else dataclasses.MISSING)
            )
            if default is not dataclasses.MISSING and v == default:
                named = True
                continue
            parts.append(f"{f.name}={node(v)}" if named else node(v))
        return "(" + " ".join(parts) + ")"
    return _text(str(x))


def dump(module: s.Module) -> str:
    """The module's own items, one a line: imports, globals, structs, enums, functions, tests; then
    each other field not at its default, `name=value` (path aside: where the file was read)."""
    lines: list[str] = []
    for field in _ITEMS:
        lines += [node(x) for x in getattr(module, field)]
    for f in dataclasses.fields(module):
        if f.name in _ITEMS or f.name == "path":
            continue
        v = getattr(module, f.name)
        if f.name == "applied":  # the time a pass took: measured, not the same twice (irdump too)
            v = tuple(dataclasses.replace(a, seconds=0.0) for a in v)
        default = f.default if f.default is not dataclasses.MISSING else f.default_factory()  # type: ignore[operator]
        if v != default:
            lines.append(f"{f.name}={node(v)}")
    return "".join(f"{x}\n" for x in lines)
