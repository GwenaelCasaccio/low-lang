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
calls (a fixed point: recursion converges). A function is `pure` when it neither stores, nor
runs raw code, nor calls something opaque, nor writes a global: called twice with the same
arguments and the same memory, it gives the same result, and calling it or not changes
nothing else. `const`: pure, and it reads no memory either (only its arguments).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from dataclasses import dataclass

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


def function_effects(module: s.Module) -> dict[str, Summary]:
    """Each function of the module, with what its callees do. An extern function, or one not
    in the module, is opaque."""
    globals_ = {g.name for g in module.globals if not g.const}
    own = {f.name: f for f in module.functions}
    local = {name: of(f.body) for name, f in own.items()}
    declared = {name: {p.name for p in f.params} | _declared(f.body) for name, f in own.items()}
    gwrites = {name: frozenset((e.writes - declared[name]) & globals_) for name, e in local.items()}
    total = dict(local)
    changed = True
    while changed:  # the callees' effects, up to a fixed point
        changed = False
        for name, e in total.items():
            merged = e
            for callee in e.calls:
                if callee in total:
                    merged = merged | dataclasses.replace(total[callee], writes=frozenset())
                else:
                    merged = merged | Effects(opaque=True)
            if merged != e:
                total[name] = merged
                changed = True
    out: dict[str, Summary] = {}
    for name in own:
        g = set(gwrites[name])
        for callee in _reachable(name, total):
            g |= gwrites.get(callee, frozenset())
        out[name] = Summary(total[name], frozenset(g))
    return out


def _declared(body: object) -> set[str]:
    return {n.name for n in _nodes(body) if isinstance(n, s.VarDecl)}


def _reachable(name: str, total: dict[str, Effects]) -> set[str]:
    seen: set[str] = set()
    todo = list(total[name].calls)
    while todo:
        f = todo.pop()
        if f in seen or f not in total:
            continue
        seen.add(f)
        todo.extend(total[f].calls)
    return seen
