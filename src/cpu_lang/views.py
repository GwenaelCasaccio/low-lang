"""Pointers that only name a place relative to another one, folded into the accesses (x86-64).

    var e: ptr<f32> = ptr<f32>(u64(p) + n - 16)
    var b: f32x4 = e[0]                          // vmovups xmm, [p + n - 16]

`e` then needs no register and no instruction. `e[k]` becomes an access relative to `p`, its index in
bytes; the element type goes to the field, as `@f32` (exprs.Lowerer.element reads it back).

Folded only when nothing can change in between: e, p and n are written once (or are parameters never
written). With an index (n), only outside loops and without calls: in a loop an address with two
registers costs more than one with a single register, and across a call n would need a second register."""

import dataclasses
from dataclasses import dataclass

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


def fold(f: s.Function) -> tuple[s.Function, dict[str, str]]:
    """The function without these pointers, and what each one was: e -> "p + n - 16" (bytes)."""
    folded: dict[str, str] = {}
    if any(isinstance(st, (s.Instr, s.Label, s.Goto, s.OverflowMode)) for st in exprs.walk(f.body)):
        return f, folded
    while True:  # a view of a view: one level at a time
        views = _views(f)
        if not views:
            return f, folded
        folded |= {n: str(v) for n, v in views.items()}
        f = dataclasses.replace(f, body=_without(f.body, views))


def _views(f: s.Function) -> dict[str, _View]:
    kinds = {p.name: p.kind for p in f.params}
    writes = dict.fromkeys(kinds, 1)
    inits: dict[str, s.Expr] = {}
    for st in exprs.walk(f.body):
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
    if not found:
        return found
    calls = any(c.mode != "tail" for c in exprs.fn_calls(f))
    uses = _Uses(found, calls=calls)
    uses.visit(f.body, loop=False)
    good = {n: v for n, v in found.items() if n not in uses.refused}
    return {n: v for n, v in good.items() if v.root not in good}  # its root first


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
                if (v.index is not None and (loop or self.calls)) or _moved(node, v) is None:
                    self.refused.add(base)
                self.visit(node.index, loop=loop)
                return
            case s.Loop():
                loop = True
        for fl in dataclasses.fields(node):
            value = getattr(node, fl.name)
            if isinstance(value, str):  # a name elsewhere: an argument, a mask, the variable of a call
                if value in self.views and not (isinstance(node, s.VarDecl) and fl.name == "name"):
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
