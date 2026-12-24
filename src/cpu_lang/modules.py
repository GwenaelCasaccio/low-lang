"""`import std.mem` : modules.

A module is a .cl file. `import a.b` looks for a/b.cl next to the importing file, then in the
library shipped with cpu-lang (cpu_lang/lib: the standard library, `std.*`). Its functions,
schedules (`schedule sum_f32 = sum(T = f32)`), externs, structs and globals join the program
under their own names (one flat namespace, as in C): a name defined twice is an error.
`import std.mem as mem` keeps them apart: its functions and globals are `mem.alloc_f32`,
`mem.X` (also inside the module), only its externs (C
symbols: malloc) and structs stay global. Its tests are not imported, nor the globals only they
use. Each module is checked on its own first, so that an error in it is reported in its own
file. Of the imported functions and globals, only those the file reaches are compiled (`reached`);
`sim` only analyzes the loops of the file it is given (`-f` names an imported one).
"""

from __future__ import annotations

import dataclasses
from dataclasses import fields, is_dataclass, replace
from pathlib import Path

from cpu_lang import syntax as s
from cpu_lang.comptime import constant_names, used_names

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


def resolve(
    module: s.Module,
    base: Path | None,
    *,
    _seen: tuple[Path, ...] = (),
    _loaded: dict[Path, s.Module] | None = None,
) -> s.Module:
    """`module` with its imports (and theirs) merged in. Not expanded yet. `_loaded`: the modules
    already read and checked for this program; std.mem, reached by five paths, is checked once."""
    from cpu_lang import parser, sema  # noqa: PLC0415  (parser calls this module)
    from cpu_lang.ir import Level  # noqa: PLC0415

    loaded = {} if _loaded is None else _loaded
    done: set[tuple[Path, str | None]] = set()
    for name, line, alias in module.imports:
        path = find(name, base)
        if path is None:
            raise ModuleError(f"import {name} : module introuvable ({Path(*name.split('.'))}.cl)", line)
        path = path.resolve()
        if path in _seen:
            raise ModuleError(f"import {name} : import circulaire ({path.name})", line)
        if (path, alias) in done:
            continue
        done.add((path, alias))
        if path not in loaded:
            try:
                sub = parser.parse(
                    path.read_text(), expand=False, base=path.parent, _seen=(*_seen, path), _loaded=loaded
                )
            except parser.ParseError as e:
                raise ModuleError(f"import {name} : {path}:{e.line}: {e.message}", line) from None
            _, diags = sema.analyze(
                parser.expand_module(replace(sub, impls=list(sub.impls)))
            )  # its methods are renamed in place
            errors = [d for d in diags if d.level is Level.ERROR]
            if errors:
                raise ModuleError(f"import {name} : {path}:{errors[0].line}: {errors[0].message}", line)
            loaded[path] = sub
        sub = loaded[path]
        if alias is not None:
            sub = _prefixed(sub, alias)
            # mem.free(p): an extern of the module is its C symbol, reached through the alias too
            c_names = {f"{alias}.{e.name}": e.name for e in sub.externs}
            module.functions[:] = [_renamed(f, c_names, frozenset()) for f in module.functions]
            module.tests[:] = [_renamed(x, c_names, frozenset()) for x in module.tests]
        _merge(module, sub, name, line, path)
    return module


def _prefixed(sub: s.Module, alias: str) -> s.Module:
    """The module's functions and globals under `alias.` : declarations, calls, uses (a local
    variable of the same name hides a global, and is left alone)."""
    from cpu_lang.comptime import local_names  # noqa: PLC0415

    names = {f.name: f"{alias}.{f.name}" for f in sub.functions}
    names |= {sc.name: f"{alias}.{sc.name}" for sc in sub.schedules}
    types = {x.name for x in sub.structs} | {x.name for x in sub.enums}  # global, and the tags with them: Option.None
    names |= {g.name: f"{alias}.{g.name}" for g in sub.globals if g.name.rpartition(".")[0] not in types}
    functions = [
        replace(_renamed(f, names, local_names(f)), name=names[f.name], module=f.module or alias) for f in sub.functions
    ]
    globals_ = [replace(g, name=names.get(g.name, g.name)) for g in sub.globals]
    tests = [_renamed(t, names, frozenset()) for t in sub.tests]
    schedules = [replace(sc, name=names[sc.name], function=names.get(sc.function, sc.function)) for sc in sub.schedules]
    return replace(sub, functions=functions, schedules=schedules, globals=globals_, tests=tests)


def _renamed[T](node: T, names: dict[str, str], local: frozenset[str] | set[str]) -> T:
    """node with the names of `names` replaced, where they designate the module's own."""
    match node:
        case s.Name(ident) if ident in names and ident not in local:
            return s.Name(names[ident])  # type: ignore[return-value]
        case s.FnCall(fn, args):
            renamed = dataclasses.replace(node, fn=names.get(fn, fn), args=_renamed(args, names, local))
            return renamed
        case s.Index(base, index, field) if base in names and base not in local:
            return s.Index(names[base], _renamed(index, names, local), field)  # type: ignore[return-value]
        case s.MemTerm(name=n) if n in names and n not in local:
            return replace(node, name=names[n])
        case s.AddrOf(symbol) if symbol in names:
            return s.AddrOf(names[symbol])  # type: ignore[return-value]
        case tuple():
            return tuple(_renamed(x, names, local) for x in node)  # type: ignore[return-value]
        case list():
            return [_renamed(x, names, local) for x in node]  # type: ignore[return-value]
    if is_dataclass(node) and not isinstance(node, type):
        changes = {}
        for f in fields(node):
            value = getattr(node, f.name)
            new = _renamed(value, names, local)
            if new is not value:
                changes[f.name] = new
        return replace(node, **changes) if changes else node
    return node


def _c_signature(f: s.Function) -> tuple[object, ...]:
    """What a C symbol is: its parameter types, variadic or not, its result. Not the names nor the
    lines of its parameters: two modules may declare the same extern (#756)."""
    return tuple(p.kind for p in f.params), f.variadic, f.ret


def _merge(into: s.Module, sub: s.Module, name: str, line: int, path: Path) -> None:
    def clash(kind: str, what: str) -> ModuleError:
        return ModuleError(f"import {name} : {kind} '{what}' est déjà défini(e)", line)

    functions = {f.name for f in into.functions}
    schedules = {sc.name for sc in into.schedules}
    for f in sub.functions:
        if f.name in schedules:
            raise clash("la fonction", f.name)
        origin = f.module or name
        if any(g.name == f.name and g.module == origin and g.only == f.only for g in into.functions):
            continue  # the same module reached twice (this file imports std.mem, and so does b)
        if f.name in functions and not any(g.name == f.name and g.module == origin for g in into.functions):
            raise clash("la fonction", f.name)
        into.functions.append(replace(f, module=origin, source=f.source or str(path)))
    for sc in sub.schedules:
        if sc in into.schedules:
            continue  # the same module reached twice
        if sc.name in functions or sc.name in schedules:
            raise clash("la fonction", sc.name)
        into.schedules.append(replace(sc, module=sc.module or name))
    externs = {f.name: f for f in into.externs}
    for f in sub.externs:
        if f.name in functions:
            raise clash("la fonction", f.name)
        if f.name in externs:
            if _c_signature(externs[f.name]) != _c_signature(f):
                raise clash("l'extern", f.name)
            continue
        into.externs.append(f)
    structs = {t.name for t in into.structs}
    for t in sub.structs:
        if t.name not in structs:
            into.structs.append(t)
        elif t not in into.structs:
            raise clash("la struct", t.name)
    for impl in sub.impls:  # its methods, functions of the module like the others
        methods = tuple(replace(f, module=f.module or name, source=f.source or str(path)) for f in impl.functions)
        if (impl := replace(impl, functions=methods)) not in into.impls:
            into.impls.append(impl)
    for attr in ("interfaces", "generic_uses"):  # declarations: appended, their clashes found by generics.py
        getattr(into, attr).extend(x for x in getattr(sub, attr) if x not in getattr(into, attr))
    distincts = {d.name for d in into.distincts}
    for d in sub.distincts:
        if d.name not in distincts:
            into.distincts.append(d)
        elif d not in into.distincts:
            raise clash("le type", d.name)
    enums = {e.name for e in into.enums}
    for e in sub.enums:
        if e.name not in enums:
            into.enums.append(e)
        elif e not in into.enums:
            raise clash("l'enum", e.name)
    # the data of the module's tests stays in the module
    used = set(used_names(sub.functions)) | {n for g in sub.globals if g.size for n in constant_names(g.size)}
    used |= {n for k in _array_kinds(sub.functions) for n in constant_names(k)}  # var t: [u8; N * 2]
    # the tags of an enum or a union follow their type (`Option.Some(x)` is a call, not a name used)
    types = {x.name for x in sub.structs} | {x.name for x in sub.enums}
    test_only = {n for n in used_names(sub.tests) if n not in used and n.rpartition(".")[0] not in types}
    globals_ = {g.name for g in into.globals}
    for g in sub.globals:
        if g.name in test_only:
            continue
        if g.name not in globals_:
            into.globals.append(replace(g, module=g.module or name))
        elif g not in into.globals:
            raise clash("la globale", g.name)


def reached(module: s.Module, keep: frozenset[str] = frozenset()) -> s.Module:
    """The expanded module without the imported functions and globals that nothing written in the
    file leads to: calls, addresses, names. `keep`: imported functions wanted all the same
    (`sim -f sum_f32`). What the file itself defines always stays."""
    by_name = {f.name: f for f in module.functions}
    todo = [f for f in module.functions if f.module is None or f.own or f.name in keep]
    seen = {f.name for f in todo}
    names: set[str] = set()
    while todo:
        f = todo.pop()
        new = _mentioned(f) - names
        names |= new
        for n in new - seen:
            if n in by_name:
                seen.add(n)
                todo.append(by_name[n])
    return replace(
        module,
        functions=[f for f in module.functions if f.name in seen],
        globals=[g for g in module.globals if g.module is None or not g.symbol or g.name in names],
    )


def _array_kinds(node: object) -> set[str]:
    """The array sizes written in a piece of syntax: `var t: [u8; N * 2]` -> {"N * 2"}."""
    found: set[str] = set()
    todo = [node]
    while todo:
        x = todo.pop()
        if isinstance(x, (tuple, list)):
            todo.extend(x)
        elif is_dataclass(x) and not isinstance(x, type):
            if isinstance(x, s.VarDecl) and x.kind.startswith("["):
                found.add(x.kind[1:-1].rpartition("; ")[2])
            todo.extend(getattr(x, f.name) for f in fields(x))
    return found


def _mentioned(f: s.Function) -> set[str]:
    """The functions and globals f may name. More at worst (a field named like a function)."""
    from cpu_lang.comptime import local_names  # noqa: PLC0415

    called: set[str] = set()
    words: set[str] = set()

    def walk(node: object) -> None:
        if isinstance(node, str):
            words.add(node)
        elif isinstance(node, (tuple, list)):
            for x in node:
                walk(x)
        elif is_dataclass(node) and not isinstance(node, type):
            if isinstance(node, s.FnCall):
                called.add(node.fn)
            if isinstance(node, s.AddrOf):  # a tls var read becomes a local of its name, `x = &x` (#204)
                called.add(node.symbol)
            for x in fields(node):
                walk(getattr(node, x.name))

    walk((f.body, f.same_as, f.expects))
    return (words - local_names(f)) | called
