"""The IR as text (#251): the format the self-hosted compiler prints too, byte for byte.

The first line, `cpu-lang-ir N`, is the version of the format (#260): it goes up when a field
is added, removed or written differently; irload reads back every version up to this one.
Version 2 adds, after the code, what the tools check and simulate it with (the meta fields):
the function's contracts (vs_c, scaling, scopes, memory, same_as, core) and the simulator's
inputs (@data, the pointees of its pointer parameters, the registers its parameters arrive in);
and the program's `applied=[...]` (the passes of @opt, their time left out). Version 3 adds
where the function comes from: `source` (the file of an imported function, relative: `std/...`
from the library's folder, another one from the compiled file's folder, `../` when outside it),
`variables` (its parameters and declarations, for the debugger) and `names` (variable ->
register). Version 4 adds what the safety checks admit: `unsafe_blocks` (the lines of each
unsafe { }), `unsafe` (@unsafe fn), `trusted` (@trusted("why")) and `borrows` (its `mut`
parameters). Version 5 adds `fused` (the generators copied into its loops, the state machines: the
notes of its assembly). `raw` and `sites` (the raw pointer operations, what bounds(check) did with
each access) stay out: analyses, recomputed from the source by `cpu-lang check`. Version 6 adds
where the allocator put each variable: `allocated` (variable -> register, `[rsp + 8]` or
`[x29, #16]` in the frame) and `frame_arrays` (aarch64: the offsets from x29 of its local arrays, a
range written [start stop]). Version 7 adds the program's `structs=[(Layout name size align
[[field type offset] ...]) ...]`, by name: every struct and union laid out, what a global of its
type takes and what DWARF shows of it (#922). `globals` is recomputed by irload. Version 8 adds, next
to `allocated`, the live ranges DWARF gives the debugger (x86-64): `spans` (variable -> [first last],
in statement positions) and `segments` (variable -> its runs [[start end] ...], holes where its
register serves another), for the function's `variables` only, in their order; absent when they
are not known (a goto) and on aarch64. Version 9 adds, under --validate only, `seconds=[...]`: the
time each pass of `applied=` took (Applied.seconds, one value each, in its order), which
`asm --validate` prints; a line left out of every comparison, measured, never the same twice (#931).

What the assembler is written from: for each function, its name, line, parameters, frame,
instructions (labels and loops in place), jump tables; then the globals and the externs. An
S-expression a line, the values written as in astdump (`(Class field ...)`, a field at its
default skipped and the ones after it named, a dict `[[key value] ...]`). The fields left out
(live ranges, the simulator's snapshot...) are analyses, recomputed by the tools.
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path
from typing import Any

from cpu_lang import astdump
from cpu_lang.ir import IrFunction, Program
from cpu_lang.modules import LIB

VERSION = 9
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
# version 3: where it comes from
SOURCE_FIELDS = ("source", "variables", "names")
# version 4: what the safety checks admitted (@safety(ptr))
SAFETY_FIELDS = ("unsafe_blocks", "unsafe", "trusted", "borrows")
# version 5: the generators copied into it (its assembly's comments); raw and sites are analyses,
# recomputed from the source (cpu-lang check)
REPORT_FIELDS = ("fused",)
# version 6: where the allocator put its variables; version 8: where they are live (DWARF)
LIVE_FIELDS = ("spans", "segments")
ALLOC_FIELDS = ("allocated", "frame_arrays", *LIVE_FIELDS)
FUNCTION_FIELDS = CODE_FIELDS + META_FIELDS + SOURCE_FIELDS + SAFETY_FIELDS + REPORT_FIELDS + ALLOC_FIELDS


def relative(source: str, base: Path | None) -> str:
    """The file of an imported function as the text writes it: `std/sys.cl` under the library,
    else from `base` (the compiled file's folder, the current one by default); one already
    relative (read back by irload) as it is."""
    if not Path(source).is_absolute():
        return source
    lib = LIB.resolve()
    if Path(source).is_relative_to(lib):
        return os.path.relpath(source, lib)
    return os.path.relpath(source, base if base is not None else Path.cwd())


def node(x: Any) -> str:
    """One value as text; a dict as a list of [key value] pairs, in its order."""
    if isinstance(x, dict):
        return "[" + " ".join(f"[{node(k)} {node(v)}]" for k, v in x.items()) + "]"
    if isinstance(x, list | tuple):
        return "[" + " ".join(node(e) for e in x) + "]"
    if isinstance(x, range):  # a step of 1 (frame_arrays)
        return f"[{x.start} {x.stop}]"
    return astdump.node(x)


def function(f: IrFunction, base: Path | None = None) -> str:
    """`(IrFunction field ...)`: a field at its default skipped, the ones after it named (the meta
    fields always); `source` relative (see `relative`)."""
    defaults = IrFunction(name="", body=[], line=0)
    parts = ["IrFunction"]
    named = False
    for name in FUNCTION_FIELDS:
        named = named or name == META_FIELDS[0]
        v = getattr(f, name)
        if name not in ("name", "body", "line") and v == getattr(defaults, name):
            named = True
            continue
        if name == "source":
            v = relative(v, base)
        parts.append(f"{name}={node(v)}" if named else node(v))
    return "(" + " ".join(parts) + ")"


def dump(program: Program, base: Path | None = None) -> str:
    """The version line, one function a line, then one global a line, then `externs=[...]`,
    `applied=[...]`, `seconds=[...]`, `structs=[...]` and `target=...`. `base`: the compiled file's
    folder (`source` is written from it)."""
    lines = [function(f, base) for f in program.functions]
    lines += [node(g) for g in program.globals]
    if program.externs:
        lines.append(f"externs={node(program.externs)}")
    if program.applied:  # the time a pass took: measured, not the same twice
        lines.append(f"applied={node(tuple(dataclasses.replace(a, seconds=0.0) for a in program.applied))}")
    if any(a.proof for a in program.applied):  # version 9: --validate, the times apart (#931)
        lines.append(f"seconds={node(tuple(a.seconds for a in program.applied))}")
    if program.structs:  # version 7: the structs laid out, by name (#922)
        lines.append(f"structs={node(program.structs)}")
    lines.append(f"target={node(program.target)}")
    return HEADER + "".join(f"{x}\n" for x in lines)
