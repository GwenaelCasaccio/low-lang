"""What a statement, an expression or a function may do, for the passes that move code (advise).

An `Effects` is a summary, conservative: what may happen, never what must.

- `writes`: the variables assigned (`x = ...`, `var x`, `a, b = ...`);
- `stores`: memory written (`a[i] = ...`, `[p + 8] = ...`, an atomic);
- `loads`: memory read (`a[i]`, `p[i].f`, `[p + 8]`, an atomic);
- `calls`: the functions called (by name; an indirect call is `opaque`);
- `raw`: raw instructions (`mov rax, ...`): anything may happen, registers and memory;
- `opaque`: something whose effects are unknown here (an indirect call, an extern function);
- `traps`: may stop the program (a division, `ud2`, an overflow check, a bounds check);
- `addresses`: takes the address of a variable (`&x`): a call or a store may then write it.

`function_effects(module)` gives each function its own effects with those of the functions it
calls: a fixed point, written in Datalog (RULES; recursion converges). A function is `pure` when it neither stores, nor
runs raw code, nor calls something opaque, nor writes a global: called twice with the same
arguments and the same memory, it gives the same result, and calling it or not changes
nothing else. `const`: pure, and it reads no memory either (only its arguments).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from dataclasses import dataclass

from cpu_lang import datalog
from cpu_lang import syntax as s

DIVIDES = frozenset({"/", "%"})


@dataclass(frozen=True)
class Effects:
    writes: frozenset[str] = frozenset()
    stores: bool = False
    loads: bool = False
    calls: frozenset[str] = frozenset()
    raw: bool = False
    opaque: bool = False
    traps: bool = False
    addresses: bool = False

    def __or__(self, other: Effects) -> Effects:
        return Effects(
            self.writes | other.writes,
            self.stores or other.stores,
            self.loads or other.loads,
            self.calls | other.calls,
            self.raw or other.raw,
            self.opaque or other.opaque,
            self.traps or other.traps,
            self.addresses or other.addresses,
        )

    @property
    def memory(self) -> bool:
        """May change memory: a store, a call, raw code (what ends a run of identical loads)."""
        return self.stores or bool(self.calls) or self.raw or self.opaque

    @property
    def known(self) -> bool:
        """Every write is in `writes` (no raw code)."""
        return not self.raw


NONE = Effects()


def _nodes(node: object) -> Iterator[object]:
    yield node
    if isinstance(node, tuple):
        for x in node:
            yield from _nodes(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for f in dataclasses.fields(node):
            yield from _nodes(getattr(node, f.name))


def of(node: object) -> Effects:
    """The effects of a statement, an expression, or a tuple of them (a body)."""
    writes: set[str] = set()
    calls: set[str] = set()
    stores = loads = raw = opaque = traps = addresses = False
    for n in _nodes(node):
        match n:
            case s.Assign(target=target):
                for t in target.items if isinstance(target, s.Values) else (target,):
                    if isinstance(t, s.Name):
                        writes.add(t.ident)
                    else:
                        stores = True  # a[i], [p + 8], a masked element
            case s.VarDecl(name=name):
                writes.add(name)
            case s.Index() | s.Mem():
                loads = True  # a store's target is counted here too: harmless, it is conservative
            case s.Atomic():
                stores = loads = True
            case s.FnCall(fn=fn, via=via):
                if via is not None:
                    opaque = True  # through a function pointer: unknown here
                else:
                    calls.add(fn)
            case s.Instr(mnemonic=m):
                raw = True
                traps |= m == "ud2"
            case s.BinOp(op=op) if op in DIVIDES:
                traps = True
            case s.OverflowMode(mode="check") | s.BoundsMode(mode="check"):
                traps = True
            case s.Ref():
                addresses = True
    return Effects(frozenset(writes), stores, loads, frozenset(calls), raw, opaque, traps, addresses)


def written(node: object) -> set[str] | None:
    """The variables a statement or body writes; None when it cannot be known (raw code)."""
    e = of(node)
    return None if e.raw else set(e.writes)


def changes_memory(st: s.Stmt) -> bool:
    """A statement after which a value read from memory may have changed: a store, a call,
    raw code, an address used directly (`[p + 8]`), or a statement that is not a plain
    assignment or declaration (a loop, an if: what it does is not looked into here)."""
    if not isinstance(st, (s.Assign, s.VarDecl)):
        return True
    e = of(st)
    return e.memory or any(isinstance(n, (s.Mem, s.Atomic)) for n in _nodes(st))


@dataclass(frozen=True)
class Summary:
    """A function's effects, those of the functions it calls included."""

    effects: Effects
    globals_written: frozenset[str]

    @property
    def pure(self) -> bool:
        e = self.effects
        return not (e.stores or e.raw or e.opaque or self.globals_written)

    @property
    def const(self) -> bool:
        return self.pure and not self.effects.loads


FLAGS = ("stores", "loads", "raw", "opaque", "traps", "addresses")

RULES = datalog.Program(
    """
    % every function a call may run, through the functions of the module
    runs(F, G) :- calls(F, G).
    runs(F, H) :- runs(F, G), defined(G), calls(G, H).
    % what a function may do: its own effects, those of what it runs; something not defined
    % here is opaque
    may(F, K) :- local(F, K).
    may(F, K) :- runs(F, G), local(G, K).
    may(F, opaque) :- runs(F, G), !defined(G).
    % the globals it writes, by itself or through what it runs
    global_write(F, X) :- writes_global(F, X).
    global_write(F, X) :- runs(F, G), writes_global(G, X).
    """
)


def function_effects(module: s.Module) -> dict[str, Summary]:
    """Each function of the module, with what its callees do (RULES). An extern function, or
    one not in the module, is opaque."""
    globals_ = {g.name for g in module.globals if not g.const}
    own = {f.name: f for f in module.functions}
    local = {name: of(f.body) for name, f in own.items()}
    declared = {name: {p.name for p in f.params} | _declared(f.body) for name, f in own.items()}
    found = RULES.run(
        {
            "defined": [(name,) for name in own],
            "calls": [(name, callee) for name, e in local.items() for callee in e.calls],
            "local": [(name, k) for name, e in local.items() for k in FLAGS if getattr(e, k)],
            "writes_global": [(name, x) for name, e in local.items() for x in (e.writes - declared[name]) & globals_],
        }
    )
    by: dict[str, dict[str, set[datalog.Value]]] = {rel: {} for rel in ("may", "runs", "global_write")}
    for rel, rows in by.items():
        for f, x in found[rel]:
            rows.setdefault(str(f), set()).add(x)
    out: dict[str, Summary] = {}
    for name, e in local.items():
        flags = by["may"].get(name, set())
        runs = frozenset(map(str, by["runs"].get(name, ())))
        has = {k: k in flags for k in FLAGS}
        total = Effects(
            e.writes,
            has["stores"],
            has["loads"],
            e.calls | runs,
            has["raw"],
            has["opaque"],
            has["traps"],
            has["addresses"],
        )
        out[name] = Summary(total, frozenset(map(str, by["global_write"].get(name, ()))))
    return out


def _declared(body: object) -> set[str]:
    return {n.name for n in _nodes(body) if isinstance(n, s.VarDecl)}
