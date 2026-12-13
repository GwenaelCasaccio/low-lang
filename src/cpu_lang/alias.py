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
- otherwise: peut (a parameter may point into a global, two parameters into one buffer).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from cpu_lang import syntax as s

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
    out: list[s.VarDecl] = []
    stack = [body]
    while stack:
        n = stack.pop()
        if isinstance(n, s.VarDecl):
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
