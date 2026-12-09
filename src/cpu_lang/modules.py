"""`import std.mem` : modules.

A module is a .cl file. `import a.b` looks for a/b.cl next to the importing file, then in the
library shipped with cpu-lang (cpu_lang/lib: the standard library, `std.*`). Its functions,
externs, structs and globals join the program under their own names (one flat namespace, as in
C): a name defined twice is an error. Its tests are not imported, nor the globals only they
use. Each module is checked on its own first, so that an error in it is reported in its own
file. Imported functions are compiled and linked, but `sim` only
analyzes the loops of the file it is given (`-f` names an imported one).
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from cpu_lang import syntax as s
from cpu_lang.comptime import used_names

LIB = Path(__file__).parent / "lib"


class ModuleError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def find(name: str, base: Path | None) -> Path | None:
    rel = Path(*name.split(".")).with_suffix(".cl")
    for root in (base, LIB):
        if root is not None and (root / rel).is_file():
            return root / rel
    return None


def resolve(module: s.Module, base: Path | None, *, _seen: tuple[Path, ...] = ()) -> s.Module:
    """`module` with its imports (and theirs) merged in. Not expanded yet."""
    from cpu_lang import parser, sema  # noqa: PLC0415  (parser calls this module)
    from cpu_lang.ir import Level  # noqa: PLC0415

    done: set[Path] = set()
    for name, line in module.imports:
        path = find(name, base)
        if path is None:
            raise ModuleError(f"import {name} : module introuvable ({Path(*name.split('.'))}.cl)", line)
        path = path.resolve()
        if path in _seen:
            raise ModuleError(f"import {name} : import circulaire ({path.name})", line)
        if path in done:
            continue
        done.add(path)
        try:
            sub = parser.parse(path.read_text(), expand=False, base=path.parent, _seen=(*_seen, path))
        except parser.ParseError as e:
            raise ModuleError(f"import {name} : {path}:{e.line}: {e.message}", line) from None
        _, diags = sema.analyze(parser.expand_module(replace(sub)))
        errors = [d for d in diags if d.level is Level.ERROR]
        if errors:
            raise ModuleError(f"import {name} : {path}:{errors[0].line}: {errors[0].message}", line)
        _merge(module, sub, name, line, path)
    return module


def _merge(into: s.Module, sub: s.Module, name: str, line: int, path: Path) -> None:
    def clash(kind: str, what: str) -> ModuleError:
        return ModuleError(f"import {name} : {kind} '{what}' est déjà défini(e)", line)

    functions = {f.name for f in into.functions}
    for f in sub.functions:
        origin = f.module or name
        if any(g.name == f.name and g.module == origin for g in into.functions):
            continue  # the same module reached twice (this file imports std.mem, and so does b)
        if f.name in functions:
            raise clash("la fonction", f.name)
        into.functions.append(replace(f, module=origin, source=f.source or str(path)))
    externs = {f.name: f for f in into.externs}
    for f in sub.externs:
        if f.name in functions:
            raise clash("la fonction", f.name)
        if f.name in externs:
            if (externs[f.name].params, externs[f.name].ret) != (f.params, f.ret):
                raise clash("l'extern", f.name)
            continue
        into.externs.append(f)
    structs = {t.name for t in into.structs}
    for t in sub.structs:
        if t.name not in structs:
            into.structs.append(t)
        elif t not in into.structs:
            raise clash("la struct", t.name)
    # the data of the module's tests stays in the module
    used = set(used_names(sub.functions)) | {g.size for g in sub.globals if g.size}
    test_only = set(used_names(sub.tests)) - used
    globals_ = {g.name for g in into.globals}
    for g in sub.globals:
        if g.name in test_only:
            continue
        if g.name not in globals_:
            into.globals.append(g)
        elif g not in into.globals:
            raise clash("la globale", g.name)
