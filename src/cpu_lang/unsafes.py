"""Raw pointer operations, and the `unsafe` that says they are written on purpose (#696, step 1).

A `ptr<T>` carries no length: `bounds(check)`, the refinements and `index<lo..hi>` see only slices.
Three operations reach memory the compiler knows nothing about:

- `p[i]` on a `ptr<T>`, and `&p[k]`: an element at any distance from p (`p[0]`, the value p points
  to, is not counted: it is as safe as p);
- `ptr<T>(e)` from a number: any address (`ptr<T>(0)`, the null pointer, is not counted).

Each is listed in f.raw with its line and whether it is inside `unsafe { ... }` or an `@unsafe fn`.
Outside, it is a warning in a file that declares `@safety(ptr)` (sema.front): opt-in for now, the
time for the std and the examples to move theirs into unsafe blocks, a file at a time; the default
later, then an error. `cpu-lang check` always lists the blocks and the accesses, the surface to
audit. A test is not checked: it pokes memory on purpose.

Checked on the functions as written, after generics.instantiate (a ptr<T> has its T) and before
the passes that build addresses of their own (parser.expand_module)."""

from __future__ import annotations

import dataclasses

from cpu_lang import pointers
from cpu_lang import syntax as s


def mark(module: s.Module) -> s.Module:
    """Each function with its raw pointer operations in f.raw."""
    structs = {st.name: dict(st.fields) for st in module.structs}
    results = {f.name: f.ret for f in [*module.functions, *module.externs]}
    outside = {g.name: f"[{g.kind}]" if g.count is not None or g.size is not None else g.kind for g in module.globals}
    functions = []
    for f in module.functions:
        if f.extern:
            functions.append(f)
            continue
        kinds = outside | {p.name: p.kind for p in f.params} | pointers._declared(f.body)
        found = _Raw(pointers._Checker(structs, results, kinds))
        found.visit(f.body, f.line)
        raw = tuple((line, text, f.unsafe or inside(f, line)) for line, text in dict.fromkeys(found.seen))
        functions.append(dataclasses.replace(f, raw=raw) if raw or f.raw else f)
    return dataclasses.replace(module, functions=functions)


def inside(f: s.Function, line: int) -> bool:
    """Whether the line is in one of f's unsafe { } blocks."""
    return any(lo <= line <= hi for lo, hi in f.unsafe_blocks)


def outside(f: s.Function) -> list[tuple[int, str]]:
    """f's raw pointer operations outside unsafe: the warnings."""
    return [(line, text) for line, text, safe in f.raw if not safe]


@dataclasses.dataclass
class _Raw:
    types: pointers._Checker
    seen: list[tuple[int, str]] = dataclasses.field(default_factory=list)

    def visit(self, node: object, line: int) -> None:
        at = getattr(node, "line", None)
        line = at if isinstance(at, int) and at > 0 else line
        match node:
            case s.Ref(s.Index(base, index) as e) if self.pointer(s.Name(base)) and not _zero(index):
                self.seen.append((line, f"&{e}"))
                self.visit(index, line)
                return
            case s.Index(base, index) if self.pointer(s.Name(base)) and not _zero(index):
                self.seen.append((line, str(node)))
            case s.Chained(inner, index) if self.pointer(inner) and not _zero(index):
                self.seen.append((line, str(node)))
            case s.Convert(kind, arg) if kind.startswith("ptr") and not _zero(arg) and not self.address(arg):
                self.seen.append((line, str(node)))
        for x in pointers._parts(node):
            self.visit(x, line)

    def pointer(self, e: object) -> bool:
        kind = self.types.kind(e) or ""
        return kind.startswith("ptr<") and kind.endswith(">")

    def address(self, e: object) -> bool:
        """Whether e is already an address (a pointer read otherwise is not a new address)."""
        kind = self.types.kind(e) or ""
        return kind == "ptr" or kind.startswith(("ptr<", "slice<", "[", "?ptr")) or isinstance(e, (s.Ref, s.StrLit))


def _zero(e: object) -> bool:
    return isinstance(e, s.Imm) and e.value == 0


def report(raw: tuple[tuple[int, str, bool], ...], blocks: tuple[tuple[int, int], ...], whole: bool) -> str | None:
    """What `cpu-lang check` says of a function: its unsafe blocks and its raw pointer operations."""
    if not raw and not blocks and not whole:
        return None
    parts = ["@unsafe"] if whole else []
    if blocks:
        lines = ", ".join(f"l. {lo}" if lo == hi else f"l. {lo}-{hi}" for lo, hi in blocks)
        parts.append(f"{len(blocks)} bloc{'s' * (len(blocks) > 1)} unsafe ({lines})")
    inside = sum(safe for *_, safe in raw)
    if inside:
        parts.append(f"{inside} opération{'s' * (inside > 1)} brute{'s' * (inside > 1)} dans unsafe")
    out = [(line, text) for line, text, safe in raw if not safe]
    if out:
        shown = ", ".join(f"l. {line} {text}" for line, text in out[:4]) + (", ..." if len(out) > 4 else "")
        parts.append(f"{len(out)} hors de unsafe : {shown}")
    return " ; ".join(parts)


def warnings(module: s.Module) -> list[tuple[int, str, s.Function]]:
    """The raw pointer operations outside unsafe in the functions of a file that declares @safety(ptr)."""
    out: dict[tuple[int, str], s.Function] = {}  # an instance of a generic: its lines once
    for f in module.functions:
        for line, text in outside(f) if f.safety else []:
            why = "une adresse faite d'un nombre" if text.startswith("ptr") else "un ptr<T> ne porte pas de longueur"
            out.setdefault((line, f"{text} hors de unsafe : {why}, rien ne le vérifie ; écris-le dans unsafe {{ }}"), f)
    return [(line, msg, f) for (line, msg), f in out.items()]
