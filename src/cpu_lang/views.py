"""Pointers that only name a place relative to another one, folded into the accesses.

    var e: ptr<f32> = ptr<f32>(u64(p) + n - 16)
    var b: f32x4 = e[0]                          // vmovups xmm, [p + n - 16]

`e` then needs no register and no instruction. `e[k]` becomes an access relative to `p`, its index in
bytes; the element type goes to the field, as `@f32` (exprs.Lowerer.element reads it back).

Folded only when nothing can change in between: e, p and n are written once (or are parameters never
written). With an index (n), only outside loops and without calls: in a loop an address with two
registers costs more than one with a single register, and across a call n would need a second register."""

import dataclasses
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from cpu_lang import exprs
from cpu_lang import syntax as s


@dataclass(frozen=True)
class _View:
    root: str
    elem: str  # the type of e[k]
    index: str | None  # n, times `scale` bytes
    scale: int
    disp: int

    def __str__(self) -> str:
        index = f" + {self.index}" + (f" * {self.scale}" if self.scale > 1 else "") if self.index else ""
        return self.root + index + (f" {'-' if self.disp < 0 else '+'} {abs(self.disp)}" if self.disp else "")


def fold(f: s.Function, *, single: bool = False) -> tuple[s.Function, dict[str, str]]:
    """The function without these pointers, and what each one was: e -> "p + n - 16" (bytes).
    `single`: aarch64, whose addresses hold a register and a constant, or two registers; then
    only what costs less there (_cheap)."""
    folded: dict[str, str] = {}
    if any(isinstance(st, (s.Instr, s.Label, s.Goto, s.OverflowMode)) for st in _statements(f.body)):
        return f, folded
    while True:  # a view of a view: one level at a time
        views = _views(f, single=single)
        if not views:
            return f, folded
        folded |= {n: str(v) for n, v in views.items()}
        f = dataclasses.replace(f, body=_without(f.body, views))


GLOBAL = "&"  # the root of a view on a global array: G[k] read at [rip + G + k bytes]


def globals_at(f: s.Function, arrays: set[str]) -> s.Function:
    """`var X: ptr<T> = &G` (comptime gives one to each global array a function reads, inlining
    one per inlined function), X never written again and read only at constant indexes: X[k]
    becomes `&G[bytes].@T`, read at [rip + G + bytes]; X, its lea and its register are gone.
    std.json: `vpcmpeqb` against 2 constant vectors per string, 3 instructions less each time."""
    writes: dict[str, int] = {p.name: 2 for p in f.params}
    found: dict[str, _View] = {}
    for st in _statements(f.body):
        match st:
            case s.VarDecl(name=name, kind=kind, init=s.AddrOf(symbol, tls=False)) if (
                symbol in arrays and st.pin is None
            ):
                writes[name] = writes.get(name, 0) + 1
                if (elem := _scalar(kind)) is not None:
                    found[name] = _View(GLOBAL + symbol, elem, None, 1, 0)
            case s.VarDecl(name=name):
                writes[name] = writes.get(name, 0) + 1
            case s.Assign(target=s.Name(name)):
                writes[name] = writes.get(name, 0) + 2
            case s.Assign(target=s.Values(items)):
                for item in items:
                    if isinstance(item, s.Name):
                        writes[item.ident] = writes.get(item.ident, 0) + 2
    addressed = exprs.address_taken(f)
    found = {n: v for n, v in found.items() if writes[n] == 1 and n not in addressed}
    if not found:
        return f
    f = dataclasses.replace(f, body=_placed(f.body, {n: v.root[1:] for n, v in found.items()}))
    uses = _Uses(found, calls=False)
    uses.visit(f.body, loop=False)
    good = {
        n: v
        for n, v in found.items()
        if n not in uses.refused
        and all((form := exprs.affine(k)) is not None and not any(form[0].values()) for k in uses.at.get(n, []))
    }
    return dataclasses.replace(f, body=_without(f.body, good)) if good else f


def _placed[T](node: T, symbols: dict[str, str]) -> T:
    """`[X + 32]` written in an instruction, X the address of G: `[rip + G + 32]`."""
    if isinstance(node, tuple):
        return tuple(_placed(x, symbols) for x in node)  # type: ignore[return-value]
    if isinstance(node, s.Mem) and node.symbol is None:
        named = [t for t in node.terms if t.name is not None]
        if len(named) == 1 and named[0].name in symbols and named[0].scale == 1:
            rest = tuple(t for t in node.terms if t.name is None)
            return s.Mem(rest, node.size, symbols[named[0].name])  # type: ignore[return-value]
        return node
    if not dataclasses.is_dataclass(node) or isinstance(node, type):
        return node
    changed = {}
    for fl in dataclasses.fields(node):
        old = getattr(node, fl.name)
        new = _placed(old, symbols)
        if new is not old and new != old:
            changed[fl.name] = new
    return dataclasses.replace(node, **changed) if changed else node


def aliases(f: s.Function) -> tuple[s.Function, dict[str, tuple[str, str]]]:
    """`var d: ptr<u64> = ptr<u64>(dst)`, neither written again: the function without these
    declarations, and d -> (dst, the type of d): one register for both (aarch64)."""
    if any(isinstance(st, (s.Instr, s.Label, s.Goto)) for st in _statements(f.body)):
        return f, {}
    same = {n: v for n, v in _candidates(f)[0].items() if v.index is None and v.disp == 0}
    if not same:
        return f, {}
    kinds = {st.name: st.kind for st in _statements(f.body) if isinstance(st, s.VarDecl)}
    out: dict[str, tuple[str, str]] = {}
    for name, v in same.items():
        root = v.root
        while root in same:
            root = same[root].root
        out[name] = (root, kinds[name])
    return dataclasses.replace(f, body=_undeclared(f.body, set(same))), out


def _statements(node: object) -> Iterator[object]:
    """Every node, the bodies of while and for included (aarch64 keeps them; exprs.walk does not enter)."""
    if isinstance(node, (tuple, list)):
        for x in node:
            yield from _statements(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        yield node
        for fl in dataclasses.fields(node):
            yield from _statements(getattr(node, fl.name))


def _undeclared[T](node: T, names: set[str]) -> T:
    if isinstance(node, tuple):
        kept = [x for x in node if not (isinstance(x, s.VarDecl) and x.name in names)]
        return tuple(_undeclared(x, names) for x in kept)  # type: ignore[return-value]
    if not isinstance(node, (s.Loop, s.While, s.For, s.If, s.Match, s.Arm)):
        return node
    changed: dict[str, Any] = {}
    for fl in dataclasses.fields(node):
        old = getattr(node, fl.name)
        if isinstance(old, tuple) and (new := _undeclared(old, names)) != old:
            changed[fl.name] = new
    return dataclasses.replace(node, **changed) if changed else node


def _candidates(f: s.Function) -> tuple[dict[str, _View], set[str]]:
    """The pointers relative to another one, when none of the names involved is written again."""
    kinds = {p.name: p.kind for p in f.params}
    writes = dict.fromkeys(kinds, 1)
    inits: dict[str, s.Expr] = {}
    for st in _statements(f.body):
        match st:
            case s.VarDecl(name=name, kind=kind, init=init):
                writes[name] = writes.get(name, 0) + (1 if init is not None and name not in kinds else 2)
                kinds[name] = kind
                if init is not None and st.pin is None:
                    inits[name] = init
            case s.Assign(target=s.Name(name)):
                writes[name] = writes.get(name, 0) + 1
            case s.Assign(target=s.Values(items)):
                for item in items:
                    if isinstance(item, s.Name):
                        writes[item.ident] = writes.get(item.ident, 0) + 1
    addressed = exprs.address_taken(f)
    once = {n for n, k in writes.items() if k == 1 and n not in addressed}
    fixed = {n for n in once if exprs.type_of(kinds.get(n, "")) is not None}  # a global is in `writes` only
    top = {st.name for st in f.body if isinstance(st, s.VarDecl)} | {p.name for p in f.params}
    found: dict[str, _View] = {}
    for name, init in inits.items():
        view = _view(kinds[name], init, kinds) if name in fixed and name not in f.hot else None
        if view is None or not {view.root, *([view.index] if view.index else [])} <= fixed & top:
            continue
        found[name] = view
    return found, fixed


def _views(f: s.Function, *, single: bool) -> dict[str, _View]:
    found, _ = _candidates(f)
    if not found:
        return found
    calls = any(c.mode != "tail" for c in exprs.fn_calls(f))
    uses = _Uses(found, calls=calls)
    uses.visit(f.body, loop=False)
    good = {n: v for n, v in found.items() if n not in uses.refused}
    if single:
        good = {n: v for n, v in good.items() if _cheap(v, uses.at.get(n, []))}
    return {n: v for n, v in good.items() if v.root not in good}  # its root first


def _cheap(v: _View, at: list[s.Expr]) -> bool:
    """On aarch64: p + 16 read at constant places, [p, #16]; p + n - 16 read once, sub then
    [p, x9] instead of add, sub, [x9] (read more often, its own register is cheaper)."""
    if not all(isinstance(k, s.Imm) for k in at):
        return False
    if v.index is None:
        return 0 < v.disp < 4096 and v.disp % 16 == 0
    return v.scale == 1 and len(at) == 1


def _view(kind: str, init: s.Expr, kinds: dict[str, str]) -> _View | None:
    """init as root + index * scale + disp bytes."""
    elem = _scalar(kind)
    if elem is None:
        return None
    if isinstance(init, s.Convert) and init.kind == kind:
        init = init.arg
    if isinstance(init, s.Name):
        return _View(init.ident, elem, None, 1, 0) if _scalar(kinds.get(init.ident, "")) else None
    if isinstance(init, s.Ref) and isinstance(init.target, s.Index) and init.target.field is None:  # &p[i]
        root, size = init.target.base, exprs.ELEM_SIZE.get(_scalar(kinds.get(init.target.base, "")) or "")
        form = exprs.affine(init.target.index)
        if size is None or form is None:
            return None
        names, disp = {n: c * size for n, c in form[0].items() if c}, form[1] * size
    else:
        roots: list[str] = []
        form = exprs.affine(_integers(init, roots))
        if len(roots) != 1 or form is None or _scalar(kinds.get(roots[0], "")) is None:
            return None
        root = roots[0]
        names, disp = {n: c for n, c in form[0].items() if c}, form[1]
        if names.pop(root, 0) != 1:
            return None
    if len(names) > 1 or any(kinds.get(n) not in ("u64", "i64") or c not in (1, 2, 4, 8) for n, c in names.items()):
        return None
    index, scale = next(iter(names.items()), (None, 1))
    return _View(root, elem, index, scale, disp)


def _scalar(kind: str) -> str | None:
    """T of a ptr<T> whose elements are numbers."""
    t = exprs.type_of(kind)
    return t.pointee if t is not None and t.pointee in exprs.TYPES and t.pointee in exprs.ELEM_SIZE else None


def _integers(e: s.Expr, roots: list[str]) -> s.Expr:
    """u64(p) + n - 16, with u64(p) read as the name p (noted in `roots`)."""
    match e:
        case s.Convert("u64", s.Name(p) as name):
            roots.append(p)
            return name
        case s.BinOp(op, lhs, rhs):
            return s.BinOp(op, _integers(lhs, roots), _integers(rhs, roots))
    return e


def _moved(e: s.Index, v: _View) -> s.Index | None:
    """e[k] relative to the root of e, None if it does not fit in one address."""
    byte = exprs.view_elem(e.field)
    if e.field is not None and byte is None:
        return None
    form = exprs.affine(e.index)
    if form is None:
        return None
    size = 1 if byte is not None else exprs.ELEM_SIZE[v.elem]
    names = {n: c * size for n, c in form[0].items() if c}
    if v.index is not None:
        names[v.index] = names.get(v.index, 0) + v.scale
        if any(c not in (1, 2, 4, 8) for c in names.values()):
            return None
    disp = form[1] * size + v.disp
    if len(names) > 1 or not exprs.fits32(disp):
        return None
    index: s.Expr = s.Imm(disp)
    for n, c in names.items():
        index = s.Name(n) if c == 1 else s.BinOp("*", s.Name(n), s.Imm(c))
        if disp:
            index = s.BinOp("+" if disp > 0 else "-", index, s.Imm(abs(disp)))
    return s.Index(v.root, index, exprs.VIEW + (byte or v.elem))


class _Uses:
    """Refuses the views used other than as the base of an access that fits in one address."""

    def __init__(self, views: dict[str, _View], *, calls: bool) -> None:
        self.views, self.calls = views, calls
        self.refused: set[str] = set()
        self.at: dict[str, list[s.Expr]] = {}  # the index of each access

    def visit(self, node: object, *, loop: bool) -> None:
        if isinstance(node, (tuple, list)):
            for x in node:
                self.visit(x, loop=loop)
            return
        if not dataclasses.is_dataclass(node) or isinstance(node, type):
            return
        match node:
            case s.Index(base=base) if base in self.views:
                v = self.views[base]
                self.at.setdefault(base, []).append(node.index)
                if (v.index is not None and (loop or self.calls)) or _moved(node, v) is None:
                    self.refused.add(base)
                self.visit(node.index, loop=loop)
                return
            case s.Loop() | s.While() | s.For():
                loop = True
        for fl in dataclasses.fields(node):
            value = getattr(node, fl.name)
            if isinstance(value, str):  # a name elsewhere: an argument, a mask, the variable of a call
                declared = isinstance(node, s.VarDecl) and fl.name == "name"
                symbol = isinstance(node, (s.AddrOf, s.Mem)) and fl.name == "symbol"  # a global, not the variable
                if value in self.views and not declared and not symbol:
                    self.refused.add(value)
            else:
                self.visit(value, loop=loop)


def _without[T](node: T, views: dict[str, _View]) -> T:
    """The same code, its accesses relative to the roots and the views' declarations gone."""
    if isinstance(node, tuple):
        kept = [x for x in node if not (isinstance(x, s.VarDecl) and x.name in views)]
        return tuple(_without(x, views) for x in kept)  # type: ignore[return-value]
    if not dataclasses.is_dataclass(node) or isinstance(node, type):
        return node
    if isinstance(node, s.Index) and node.base in views:
        moved = _moved(node, views[node.base])
        assert moved is not None
        return moved  # type: ignore[return-value]
    changed = {}
    for fl in dataclasses.fields(node):
        old = getattr(node, fl.name)
        new = _without(old, views)
        if new is not old and new != old:
            changed[fl.name] = new
    return dataclasses.replace(node, **changed) if changed else node
