"""The IR as text (#251): the format the self-hosted compiler prints too, byte for byte.

The first line, `cpu-lang-ir N`, is the version of the format (#260): it goes up when a field
is added, removed or written differently; irload reads back every version up to this one.
Version 2 adds, after the code, what the tools check and simulate it with (the meta fields):
the function's contracts (vs_c, scaling, scopes, memory, same_as, core) and the simulator's
inputs (@data, the pointees of its pointer parameters, the registers its parameters arrive in);
and the program's `applied=[...]` (the passes of @opt, their time left out).

What the assembler is written from: for each function, its name, line, parameters, frame,
instructions (labels and loops in place), jump tables; then the globals and the externs. An
S-expression a line, the values written as in astdump (`(Class field ...)`, a field at its
default skipped and the ones after it named, a dict `[[key value] ...]`). The fields left out
(live ranges, the simulator's snapshot...) are analyses, recomputed by the tools.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from cpu_lang import astdump
from cpu_lang.ir import IrFunction, Program

VERSION = 2
HEADER = f"cpu-lang-ir {VERSION}\n"

# the fields of a function that its code depends on, in this order
CODE_FIELDS = (
    "name", "line", "params", "stack_args", "ret", "stack", "body", "tables", "loop_align", "cold",
    "stack_arrays", "module", "instance",
)  # fmt: skip
# version 2: its contracts, then the simulator's inputs
META_FIELDS = (
    "vs_c", "scaling", "scaled", "scopes", "memory", "same_as", "core",
    "data", "contents", "elems", "pointees", "entry_regs", "aligns",
)  # fmt: skip
FUNCTION_FIELDS = CODE_FIELDS + META_FIELDS


def node(x: Any) -> str:
    """One value as text; a dict as a list of [key value] pairs, in its order."""
    if isinstance(x, dict):
        return "[" + " ".join(f"[{node(k)} {node(v)}]" for k, v in x.items()) + "]"
    if isinstance(x, list | tuple):
        return "[" + " ".join(node(e) for e in x) + "]"
    return astdump.node(x)


def function(f: IrFunction) -> str:
    """`(IrFunction field ...)`: a field at its default skipped, the ones after it named (the meta
    fields always)."""
    defaults = IrFunction(name="", body=[], line=0)
    parts = ["IrFunction"]
    named = False
    for name in FUNCTION_FIELDS:
        named = named or name == META_FIELDS[0]
        v = getattr(f, name)
        if name not in ("name", "body", "line") and v == getattr(defaults, name):
            named = True
            continue
        parts.append(f"{name}={node(v)}" if named else node(v))
    return "(" + " ".join(parts) + ")"


def dump(program: Program) -> str:
    """The version line, one function a line, then one global a line, then `externs=[...]`,
    `applied=[...]` and `target=...`."""
    lines = [function(f) for f in program.functions]
    lines += [node(g) for g in program.globals]
    if program.externs:
        lines.append(f"externs={node(program.externs)}")
    if program.applied:  # the time a pass took: measured, not the same twice
        lines.append(f"applied={node(tuple(dataclasses.replace(a, seconds=0.0) for a in program.applied))}")
    lines.append(f"target={node(program.target)}")
    return HEADER + "".join(f"{x}\n" for x in lines)
