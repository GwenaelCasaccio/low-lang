"""`Drop` (#660): the release of an own<T> and of what it owns, deduced when it is not written.

    interface Drop { fn drop(x: own<Self>, h: ptr<Heap>) }      // std.alloc
    drop(Node, n, &h)                                           // T.drop(n, &h): a written call

`impl Drop for Node { ... }` writes it. A type given to a parameter bound by Drop (`drop(Node,
...)`, `vec_drop(Node, ...)`), and without that impl, gets one here, before own<T> is checked
(owns.py checks it as it checks the rest):

- a struct: each own<U> field by `U.drop(own(x[0].f), h)`, each ?own<U> field the same when it
  is not 0, each `Vec<own<U>>` or `Deque<own<U>>` field by vec_drop or deque_drop, then
  `dealloc_own(T, h, x, 1)`; U gets its own deduced impl when it has none;
- one ?own<T> field in T (a list): a loop that follows it, never a call per node;
- a type that is not a struct (u64, f32): `dealloc_own(T, h, x, 1)`.

Refused, with the field that stops it: two fields that lead back to T (a tree: its release is a
recursion as deep as the tree, written by hand in an impl), an own<T> field in T (a list without
end), a cycle between types, an own held where it cannot be followed (an array of own<U>, an
Option<own<U>>). A written impl that never names one of the own fields of its type is refused
too: what that field owns would leak.

Nothing is inserted at the end of a scope: the call is in the text, and `cpu-lang expand` shows
the deduced impl as an impl written by hand. The assembly is the same as that impl's."""

from __future__ import annotations

import dataclasses
import re

from cpu_lang import syntax as s

OWNING = re.compile(r"(?<![\w.])(?:own|\?own)<")


class DropError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _calls(node: object) -> list[s.FnCall]:
    found: list[s.FnCall] = []
    stack = [node]
    while stack:
        x = stack.pop()
        if isinstance(x, s.FnCall):
            found.append(x)
        if isinstance(x, tuple | list):
            stack.extend(x)
        elif dataclasses.is_dataclass(x) and not isinstance(x, type):
            stack.extend(getattr(x, f.name) for f in dataclasses.fields(x))
    return found


def _fields_named(node: object) -> set[str]:
    found: set[str] = set()
    stack = [node]
    while stack:
        x = stack.pop()
        if isinstance(x, s.Index) and x.field is not None:
            found.add(x.field.partition(".")[0])
        if isinstance(x, s.Name) and "." in x.ident:
            found.update(x.ident.split(".")[1:2])
        if isinstance(x, tuple | list):
            stack.extend(x)
        elif dataclasses.is_dataclass(x) and not isinstance(x, type):
            stack.extend(getattr(x, f.name) for f in dataclasses.fields(x))
    return found


def _inner(kind: str, head: str) -> str | None:
    """`own<Node>` with head `own<`: Node."""
    return kind[len(head) : -1] if kind.startswith(head) and kind.endswith(">") else None


class _Deriver:
    def __init__(self, module: s.Module) -> None:
        self.structs = {st.name: st for st in module.structs if not st.union and not st.params}
        self.written = {i.type: i for i in module.impls if i.interface == "Drop"}
        self.made: dict[str, s.Impl] = {}
        self.making: list[str] = []

    def need(self, kind: str, line: int) -> None:
        if kind in self.written or kind in self.made:
            return
        if kind in self.making:
            cycle = " -> ".join([*self.making[self.making.index(kind) :], kind])
            raise DropError(f"Drop pour {self.making[0]} : les types se possèdent en cycle ({cycle}) ; écris "
                            f"impl Drop for {kind}", line)  # fmt: skip
        self.making.append(kind)
        try:
            self.made[kind] = self.derive(kind, line)
        finally:
            self.making.pop()

    def derive(self, kind: str, line: int) -> s.Impl:
        st = self.structs.get(kind)
        if st is None:
            if OWNING.search(kind) or "<" in kind:
                raise DropError(f"Drop pour {kind} : ni impl Drop ni struct dont la libération se déduit ; écris "
                                f"impl Drop for {kind}", line)  # fmt: skip
            return self.parse(kind, ["dealloc_own(T, h, x, 1)"], line)
        mine = [(n, k) for n, k in st.fields if k in (f"own<{kind}>", f"?own<{kind}>")]
        if len(mine) > 1:
            names = ", ".join(n for n, _ in mine)
            raise DropError(f"Drop pour {kind} : {names} mènent tous à un {kind} : la libération serait une "
                            "récursion aussi profonde que la structure ; écris impl Drop for "
                            f"{kind} (une pile, ou une récursion voulue)", st.line)  # fmt: skip
        if mine and mine[0][1].startswith("own<"):
            raise DropError(f"Drop pour {kind} : le champ {mine[0][0]} est un own<{kind}>, jamais nul : la liste "
                            f"n'aurait pas de fin ; déclare-le ?own<{kind}>", st.line)  # fmt: skip
        link = mine[0][0] if mine else None
        base = "p" if link else "x"
        lines: list[str] = []
        for name, k in st.fields:
            if name == link:
                continue
            if (u := _inner(k, "own<")) is not None:
                self.need(u, st.line)
                lines.append(f"{u}.drop(own({base}[0].{name}), h)")
            elif (u := _inner(k, "?own<")) is not None:
                self.need(u, st.line)
                lines += [f"var c_{name}: ?ptr<{u}> = {base}[0].{name}",
                          f"if (c_{name} != 0) {{", f"    {u}.drop(own(c_{name}), h)", "}"]  # fmt: skip
            elif (u := _inner(k, "Vec<own<") or _inner(k, "Deque<own<")) is not None and u.endswith(">"):
                u, container = u[:-1], k.partition("<")[0].lower()
                self.need(u, st.line)
                lines.append(f"{container}_drop({u}, &{base}[0].{name}, h)")
            elif OWNING.search(k):
                raise DropError(f"Drop pour {kind} : le champ {name} ({k}) possède ce que la libération déduite ne "
                                f"sait pas suivre ; écris impl Drop for {kind}", st.line)  # fmt: skip
        if link is None:
            return self.parse(kind, [*lines, "dealloc_own(T, h, x, 1)"], st.line)
        body = [
            "var p: ?ptr<T> = raw(x)",
            "while (p != 0) {",
            "    var q: ptr<T> = p",
            *(f"    {x}" for x in (ln.replace("p[0].", "q[0].") for ln in lines)),
            f"    p = q[0].{link}",
            "    dealloc(T, h, q, 1)",
            "}",
        ]
        return self.parse(kind, body, st.line)

    def parse(self, kind: str, body: list[str], line: int) -> s.Impl:
        from cpu_lang.parser import parse  # noqa: PLC0415  (the parser imports this module)

        inner = "\n".join(f"        {x}" for x in body).replace("<T>", f"<{kind}>").replace("(T,", f"({kind},")
        text = f"impl Drop for {kind} {{\n    fn drop(x: own<{kind}>, h: ptr<Heap>) {{\n{inner}\n    }}\n}}\n"
        impl = parse(text, expand=False).impls[0]
        return _at(impl, line)

    def check_written(self) -> None:
        for kind, impl in self.written.items():
            st = self.structs.get(kind)
            if st is None:
                continue
            fn = next((f for f in impl.functions if f.name == "drop"), None)
            if fn is None:
                continue
            named = _fields_named(fn.body)
            for name, k in st.fields:
                if OWNING.search(k) and name not in named:
                    raise DropError(f"{kind}.drop (impl Drop) : le champ {name} ({k}) n'est jamais nommé : ce "
                                    "qu'il possède fuirait ; libère-le, ou écris leak", fn.line)  # fmt: skip


def _at[T](node: T, line: int) -> T:
    """The deduced impl at the line of its struct: an error in it points there."""
    if isinstance(node, tuple | list):
        return type(node)(_at(x, line) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        changed = {f.name: _at(getattr(node, f.name), line) for f in dataclasses.fields(node)}
        if "line" in changed:
            changed["line"] = line
        return dataclasses.replace(node, **changed)
    return node


def derive(module: s.Module) -> s.Module:
    """An impl Drop for each type given to a parameter bound by Drop that has none (before owns.py)."""
    bound = {
        f.name: [i for i, p in enumerate(f.params) if p.generic and p.kind == "Drop"]
        for f in module.functions
        if any(p.generic and p.kind == "Drop" for p in f.params)
    }
    d = _Deriver(module)
    if not bound and not d.written:
        return module
    d.check_written()
    places: list[tuple[s.Function | s.Test, set[str]]] = [
        (f, {p.name for p in f.params if p.generic}) for f in module.functions
    ]
    places += [(t, set()) for t in module.tests]
    places += [(f, {p.name for p in i.params}) for i in module.impls for f in i.functions]
    for owner, generic in places:
        for call in _calls(owner.body):
            for i in bound.get(call.fn, ()):
                if i < len(call.args) and isinstance(a := call.args[i], s.Name) and a.ident not in generic:
                    d.need(a.ident, owner.line)
    if not d.made:
        return module
    return dataclasses.replace(module, impls=[*module.impls, *d.made.values()])
