"""Whether a write through one pointer may reach a read through another (advise): "non" (they
cannot), "peut" (they may), "certain" (they do), with the reason.

The bases are a function's pointer parameters, the module's global arrays and the function's
local arrays (and its pointer variables, about which nothing is assumed). In this order:

- the same base: certain;
- `@data(b = a)`: b inside a's buffer: certain (in the simulated and tested runs; `noalias`
  on either is then an error, sema.check_noalias);
- two distinct objects (two globals, two local arrays, a global and a local array): non;
- a parameter and a local array of the function: non (the array is born after the call);
- `noalias` on either parameter: non (the hypothesis the signature writes, checked against
  @data by sema);
- elements of distinct types (`ptr<f32>` and `ptr<u64>`): non, as C's strict aliasing and Rust's
  typed references assume; `ptr<u8>` and an untyped `ptr` may reach anything;
- a local pointer variable: what it points to, by an Andersen analysis in Datalog (#690,
  `points_to`), then the rules above between those objects and the other side; nothing known
  (a pointer loaded from memory, returned by a call, its address taken): peut;
- otherwise: peut (a parameter may point into a global, two parameters into one buffer).

The points-to analysis is Andersen's, inside one function, without a model of the heap: each
definition of a variable gives facts (dataflow.py lists them), and four rules close them:

    pts(V, O) :- addr(V, O).            p = &b[i], p = b (an array, a parameter: itself)
    pts(V, O) :- copy(V, W), pts(W, O).  p = q, p = ptr<u8>(u64(q) + n), x = u64(q)
    unknown(V) :- opaque(V).            loaded, returned, written by raw code, address taken
    unknown(V) :- copy(V, W), unknown(W).

An integer added to an address is an offset: it keeps the object of the pointer, as C's
provenance (`ptr<u8>(u64(a) + n)` points into a, whatever n). Without a pointer in it, an
expression passes on the objects of its names (`x = u64(q)`, then `ptr<u64>(x)`), and one that
also loads or calls is opaque. A variable with no object, or unknown, may point anywhere.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from cpu_lang import dataflow, datalog
from cpu_lang import syntax as s

POINTS_TO = datalog.Program("""
pts(V, O) :- addr(V, O).
pts(V, O) :- copy(V, W), pts(W, O).
unknown(V) :- opaque(V).
unknown(V) :- copy(V, W), unknown(W).
""")

NON, PEUT, CERTAIN = "non", "peut", "certain"
ANY = ("u8", "i8", None)  # bytes, or an untyped ptr: may reach any memory


@dataclass(frozen=True)
class Answer:
    kind: str  # non, peut, certain
    reason: str

    @property
    def may(self) -> bool:
        return self.kind != NON


@dataclass(frozen=True)
class _Base:
    name: str
    where: str  # param, global, local, pointer (a local pointer variable)
    elem: str | None  # the element type (None: untyped ptr)
    noalias: bool = False


def _elem(kind: str) -> str | None:
    if m := re.fullmatch(r"ptr<(.+)>", kind):
        return m.group(1)
    if m := re.fullmatch(r"\[(\w+);.*\]", kind):
        return m.group(1)
    return None


def bases(f: s.Function, module: s.Module) -> dict[str, _Base]:
    out: dict[str, _Base] = {}
    for g in module.globals:
        if g.count is not None or g.size is not None:
            out[g.name] = _Base(g.name, "global", g.kind)
    for n in _decls(f.body):
        if n.name in out:
            continue  # the parser's `var G: ptr<u64>` for a global used here: the global itself
        if re.fullmatch(r"\[\w+;.*\]", n.kind):
            out[n.name] = _Base(n.name, "local", _elem(n.kind))
        elif n.kind == "ptr" or n.kind.startswith("ptr<"):
            out[n.name] = _Base(n.name, "pointer", _elem(n.kind))
    for p in f.params:
        if p.kind == "ptr" or p.kind.startswith("ptr<"):
            out[p.name] = _Base(p.name, "param", _elem(p.kind), p.noalias)
    return out


def _decls(body: object) -> list[s.VarDecl]:
    return [n for n in _walk(body) if isinstance(n, s.VarDecl)]


def _walk(body: object) -> list[object]:
    out: list[object] = []
    stack = [body]
    while stack:
        n = stack.pop()
        out.append(n)
        if isinstance(n, tuple):
            stack.extend(n)
        elif hasattr(n, "__dataclass_fields__") and not isinstance(n, type):
            stack.extend(getattr(n, k) for k in n.__dataclass_fields__)
    return out


def may_alias(f: s.Function, module: s.Module, a: str, b: str) -> Answer:
    if a == b:
        return Answer(CERTAIN, f"{a} : le même pointeur")
    known = bases(f, module)
    if a not in known or b not in known:
        missing = a if a not in known else b
        return Answer(PEUT, f"{missing} : une adresse dont on ne sait rien")
    x, y = known[a], known[b]
    answer = _pair(f, x, y)
    if answer.may and "pointer" in (x.where, y.where):  # the rules first: points-to only sharpens a peut
        return _pointed(f, module, x, y) or answer
    return answer


def _pointed(f: s.Function, module: s.Module, x: _Base, y: _Base) -> Answer | None:
    """The answer between the objects a local pointer variable points to and the other side;
    None when one of them may point anywhere."""
    targets = points_to(f, module)
    objects = _objects(f, module)
    sides: list[list[_Base]] = []
    for side in (x, y):
        if side.where != "pointer":
            sides.append([side])
            continue
        found = targets.get(side.name)
        if not found or any(o not in objects for o in found):
            return None
        sides.append([objects[o] for o in sorted(found)])
    said = " ; ".join(
        f"{side.name} ne vise que {', '.join(o.name for o in objs)}"
        for side, objs in zip((x, y), sides, strict=True)
        if side.where == "pointer"
    )
    answers = [
        _pair(f, o1, o2) if o1.name != o2.name else Answer(PEUT, f"{o1.name} : le même objet")
        for o1 in sides[0]
        for o2 in sides[1]
    ]
    worst = next((a for a in answers if a.may), answers[0])
    return Answer(PEUT if worst.may else NON, f"{said} : {worst.reason}")


def _objects(f: s.Function, module: s.Module) -> dict[str, _Base]:
    """What a pointer can point to: the bases, and the variables and globals whose address is
    taken (`&x`, the slot of x)."""
    out = {name: b for name, b in bases(f, module).items() if b.where != "pointer"}
    kinds = {n.name: n.kind for n in _decls(f.body)}
    for node in _walk(f.body):
        if isinstance(node, s.Ref) and isinstance(node.target, s.Name) and node.target.ident not in out:
            name = node.target.ident
            out[name] = _Base(name, "local", kinds.get(name))
        elif isinstance(node, s.AddrOf) and node.symbol not in out:
            g = next((g for g in module.globals if g.name == node.symbol), None)
            out[node.symbol] = _Base(node.symbol, "global", g.kind if g else None)
    return out


_POINTS: dict[int, tuple[s.Function, dict[str, frozenset[str] | None]]] = {}


def points_to(f: s.Function, module: s.Module) -> dict[str, frozenset[str] | None]:
    """The objects each variable of f may point to (None: anywhere), by Andersen's rules."""
    hit = _POINTS.get(id(f))
    if hit is not None and hit[0] is f:
        return hit[1]
    known = bases(f, module)
    pointerish = set(known)  # a source of this kind wins over an integer: the offset rule
    facts = dataflow.analyze(f)
    addr: set[tuple[str, str]] = set()
    copy: set[tuple[str, str]] = set()
    opaque: set[tuple[str]] = {(v,) for v in facts.escaped}
    for name, b in known.items():
        if b.where != "pointer":
            addr.add((name, name))  # an array, a parameter: the object it is (or points to)
    for d in facts.defs:
        node = d.node
        if isinstance(node, s.Param):
            if d.var not in known:
                opaque.add((d.var,))  # an integer parameter may be an address: nothing known
            continue
        if isinstance(node, s.VarDecl):
            value = node.init
        elif isinstance(node, s.Assign) and isinstance(node.target, s.Name):
            value = node.value
        else:
            opaque.add((d.var,))  # a binding (for, several results...): not followed
            continue
        if value is None:
            continue  # declared without a value: zero, or written before it is read
        names, objects, loads = _sources(value)
        strong = {n for n in names if n in pointerish} | objects
        if isinstance(node, s.Assign) and node.op:
            copy.add((d.var, d.var))  # p += n: an offset, the same object
        if strong:
            copy |= {(d.var, n) for n in names if n in pointerish}
            addr |= {(d.var, o) for o in objects}
        elif loads:
            opaque.add((d.var,))
        else:
            copy |= {(d.var, n) for n in names}
    if not facts.exact:  # raw code may write any variable
        opaque |= {(v,) for v in {d.var for d in facts.defs}}
    found = POINTS_TO.run({"addr": addr, "copy": copy, "opaque": opaque})
    lost = {str(v) for (v,) in found["unknown"]}
    pointed: dict[str, set[str]] = {}
    for v, o in found["pts"]:
        pointed.setdefault(str(v), set()).add(str(o))
    out: dict[str, frozenset[str] | None] = {v: frozenset(objs) for v, objs in pointed.items() if v not in lost}
    out |= dict.fromkeys(lost)
    _POINTS[id(f)] = (f, out)
    return out


def _sources(e: object) -> tuple[set[str], set[str], bool]:
    """What an expression's value comes from: the names it reads (not inside a load), the
    objects whose address it takes, and whether it loads or calls."""
    names: set[str] = set()
    objects: set[str] = set()
    loads = False
    stack = [e]
    while stack:
        n = stack.pop()
        match n:
            case s.Name(ident):
                names.add(ident)
            case s.Ref(s.Index(base)):
                names.add(base)  # &b[i]: inside what b points to (b itself, an array)
            case s.Ref(s.Name(ident)):
                objects.add(ident)  # &x: the slot of x

            case s.AddrOf(symbol):
                objects.add(symbol)
            case s.Convert(_, arg):
                stack.append(arg)
            case s.BinOp(_, lhs, rhs):
                stack += [lhs, rhs]
            case s.Imm() | s.FloatLit():
                pass
            case _:
                loads = True  # a load, a call, anything else: a value from memory or elsewhere
    return names, objects, loads


def _pair(f: s.Function, x: _Base, y: _Base) -> Answer:
    a, b = x.name, y.name
    for name, dist in f.contents:
        if dist.kind == "global" and {name, dist.symbol} == {a, b}:
            return Answer(CERTAIN, f"@data({name} = {dist.symbol}) : {name} est dans le tampon de {dist.symbol}")
    objects = {"global", "local"}
    if x.where in objects and y.where in objects:
        return Answer(NON, f"{a} et {b} : deux objets distincts")
    if {x.where, y.where} == {"param", "local"}:
        local = a if x.where == "local" else b
        return Answer(NON, f"{local} : un tableau local, né après l'appel : aucun paramètre ne l'atteint")
    if x.noalias or y.noalias:
        which = a if x.noalias else b
        return Answer(NON, f"{which} : noalias")
    if x.elem not in ANY and y.elem not in ANY and x.elem != y.elem:
        return Answer(NON, f"types d'éléments distincts ({x.elem}, {y.elem})")
    if "pointer" in (x.where, y.where):
        return Answer(PEUT, f"{a if x.where == 'pointer' else b} : un pointeur calculé, il peut viser n'importe où")
    return Answer(PEUT, f"{a} et {b} peuvent viser la même mémoire")
