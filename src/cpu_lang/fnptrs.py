"""Function addresses: `&f` and calls through a variable of type `fn(u64) -> u64`.

`var h: fn(u64) -> u64 = &double` takes the address of a function of the program
(`lea rax, [rip + double]`); `h(x)` calls it indirectly (`call rax`): the callee is unknown to
the compiler, so every caller-saved register is lost, as with the libc. A table of functions
is an array of such addresses (`global PRIMS: [fn(u64, u64) -> u64; 4]`).

Here, before lowering: calls through a variable are marked (FnCall.via, its type), `&f` of a
function becomes its address (AddrOf), and the obvious mismatches are reported (`h = &f`
with f of another signature).
"""

from __future__ import annotations

from dataclasses import replace

from cpu_lang import syntax as s
from cpu_lang.comptime import map_nodes
from cpu_lang.exprs import walk

type Error = tuple[int, str, s.Function]


def signature(f: s.Function) -> str:
    return f"fn({','.join(p.kind for p in f.params)})" + (f"->{f.ret}" if f.ret else "")


def rewrite(module: s.Module) -> tuple[s.Module, list[Error]]:
    funcs = {f.name: f for f in module.functions}
    externs = {f.name for f in module.externs}
    global_kinds = {g.name: g.kind for g in module.globals}
    errors: list[Error] = []
    out = []
    for f in module.functions:
        kinds = dict(global_kinds)
        kinds |= {p.name: p.kind for p in f.params}
        kinds |= {st.name: st.kind for st in walk(f.body) if isinstance(st, s.VarDecl)}
        local = {p.name for p in f.params} | {st.name for st in walk(f.body) if isinstance(st, s.VarDecl)}

        def error(line: int, msg: str, f: s.Function = f) -> None:
            errors.append((line, msg, f))

        def check(line: int, want: str, value: s.Expr, error=error) -> None:  # type: ignore[no-untyped-def]
            if isinstance(value, s.Ref) and isinstance(value.target, s.Name) and value.target.ident in funcs:
                have = signature(funcs[value.target.ident])
                if have != want:
                    error(line, f"&{value.target.ident} est {have}, la variable attend {want}")

        for st in walk(f.body):
            match st:
                case s.VarDecl(_, kind, line, init=init) if kind.startswith("fn(") and init is not None:
                    check(line, kind, init)
                case s.Assign(s.Name(v), "", value, line) if kinds.get(v, "").startswith("fn("):
                    check(line, kinds[v], value)
                case s.Assign(s.Index(base, _, None), "", value, line) if kinds.get(base, "").startswith("fn("):
                    check(line, kinds[base], value)

        def call(c: s.FnCall, kinds: dict[str, str] = kinds, local: set[str] = local) -> s.FnCall:
            kind = kinds.get(c.fn, "")
            # a parameter or a variable hides a function of the same name (std.work's f, #204)
            return replace(c, via=kind) if kind.startswith("fn(") and (c.fn in local or c.fn not in funcs) else c

        def ref(r: s.Ref, local: set[str] = local, error=error, f: s.Function = f) -> s.Expr:  # type: ignore[no-untyped-def]
            if isinstance(r.target, s.Name) and r.target.ident not in local:
                name = r.target.ident
                if name in funcs:
                    return s.AddrOf(name)
                if name in externs:
                    error(f.line, f"&{name} : l'adresse d'une fonction de la libc passe par la GOT, non gérée ici")
            return r

        body = map_nodes(f.body, s.FnCall, call)
        body = map_nodes(body, s.Ref, ref)
        out.append(replace(f, body=body))
    return replace(module, functions=out), errors
