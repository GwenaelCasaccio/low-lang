"""`sstack { ... }`: a block of the second stack (#370). Its top is marked at the entry and taken
back at each exit, the end, a return, a break that leaves it:

    sstack { body }   ->   { var sstack12.mark: u64 = sstack_mark()
                             defer sstack_release(sstack12.mark)
                             body }

Two `mov` and a `select`, through std.sstack (`import std.sstack`): the top is a tls var, one
per thread. What the body takes from the second stack (sstack_alloc, or a function that returns
what it took) is given back at once. Done in comptime.expand before the defers: no other pass
sees a sstack block.
"""

from __future__ import annotations

import dataclasses

from cpu_lang import syntax as s
from cpu_lang.comptime import map_nodes
from cpu_lang.threads import _block, _first


class SStackError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _rewritten(st: s.SStack) -> s.Stmt:
    mark = f"sstack{st.line}.mark"
    take_back = s.Defer((s.CallStmt(s.FnCall("sstack_release", (s.Name(mark),)), st.end),), st.line)
    body = map_nodes(st.body, s.SStack, _rewritten)
    return _block((s.VarDecl(mark, "u64", st.line, init=s.FnCall("sstack_mark", ())), take_back, *body), st.line)


def rewrite(module: s.Module) -> s.Module:
    """Each sstack block of the functions and tests as a mark and a defer."""
    found = _first((module.functions, module.tests), s.SStack)
    if found is None:
        return module
    if not any(f.name == "sstack_mark" for f in module.functions):
        raise SStackError("sstack { } : écris `import std.sstack`", found.line)
    functions = [dataclasses.replace(f, body=map_nodes(f.body, s.SStack, _rewritten)) for f in module.functions]
    tests = [dataclasses.replace(t, body=map_nodes(t.body, s.SStack, _rewritten)) for t in module.tests]
    return dataclasses.replace(module, functions=functions, tests=tests)


# --- ptr<T in sstack> (#372) ---------------------------------------------------------------------

SSTACK = " in sstack>"
_POINTER = ("ptr<", "slice<", "Option<ptr<", "Option<slice<")


def _manual(node: object) -> bool:
    """sstack_mark / sstack_release written by hand: the function manages its top itself."""
    if isinstance(node, s.FnCall) and node.fn in ("sstack_mark", "sstack_release"):
        return True
    if isinstance(node, tuple):
        return any(_manual(x) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_manual(getattr(node, fld.name)) for fld in dataclasses.fields(node))
    return False


class _Body:
    """The provenance of the values of one body. An origin is the depth of the sstack block where
    the memory was taken (0: outside any block of this body, so freed by the caller's block); a
    deeper block frees sooner. Locals get the origin of what they hold; a function's result has
    one only when its type says `in sstack`."""

    def __init__(self, name: str, *, sstack_ret: bool, manual: bool, ret_of: dict[str, str | None],
                 globals_: set[str], params: set[str]) -> None:  # fmt: skip
        self.name, self.sstack_ret, self.manual = name, sstack_ret, manual
        self.ret_of, self.globals = ret_of, globals_
        self.origin: dict[str, int | None] = {}
        self.declared: dict[str, int] = dict.fromkeys(params, 0)
        self.kinds: dict[str, str] = {}
        self.depth = 0

    def error(self, line: int, what: str) -> SStackError:
        return SStackError(f"{self.name} : {what}", line)

    def prov(self, e: object, line: int) -> int | None:
        match e:
            case s.Name(ident):
                base, _, field = ident.partition(".")
                return None if field == "len" else self.origin.get(base)
            case s.Ref(target=s.Index(base=base)):
                return self.origin.get(base)
            case s.Convert(kind, arg):
                return self.prov(arg, line) if kind.startswith(_POINTER) else None
            case s.BinOp(op="select", rhs=pick):
                return self.prov(pick, line)
            case s.BinOp(op="pick", lhs=a, rhs=b):
                return _deeper(self.prov(a, line), self.prov(b, line))
            case s.FnCall(fn="slice", args=(p, *_)):
                return self.prov(p, line)
            case s.FnCall(fn, args):
                ret = self.ret_of.get(fn)
                if ret is not None and SSTACK in ret:
                    if self.depth == 0 and not self.sstack_ret and not self.manual:
                        raise self.error(line, f"{fn}(...) prend sur la seconde pile hors d'un bloc sstack {{ }} : "
                                         "ouvre un bloc, ou déclare le résultat `-> ptr<T in sstack>` "
                                         "(le bloc de l'appelant le libère)")  # fmt: skip
                    return self.depth
                if ret is None or not ret.startswith(_POINTER):
                    return None
                found = None  # a pointer made from a pointer argument: it may be that one (a sub-slice)
                for a in args:
                    found = _deeper(found, self.prov(a, line))
                return found
        return None

    def assign(self, target: object, value: object, line: int) -> None:
        o = self.prov(value, line)
        match target:
            case s.Name(ident):
                base, _, field = ident.partition(".")
                if o is None:
                    if not field:
                        self.origin[base] = None
                    return
                if base in self.globals and base not in self.declared:
                    raise self.error(line, f"'{value}' vient de la seconde pile : rangé dans la globale '{base}', "
                                     "il survivrait au bloc sstack { } qui le libère")  # fmt: skip
                if self.declared.get(base, 0) < o:
                    raise self.error(line, f"'{value}' vient d'un bloc sstack {{ }} : rangé dans '{base}', déclaré "
                                     "hors du bloc, il survivrait au bloc qui le libère")  # fmt: skip
                self.origin[base] = _deeper(self.origin.get(base) if field else None, o)
            case s.Index(base=base) if self.kinds.get(base, "").startswith("[") and base in self.declared:
                if o is not None:  # an element of a local array: the array holds it
                    if self.declared[base] < o:
                        raise self.error(line, f"'{value}' vient d'un bloc sstack {{ }} : rangé dans '{base}', "
                                         "déclaré hors du bloc, il survivrait au bloc qui le libère")  # fmt: skip
                    self.origin[base] = _deeper(self.origin.get(base), o)
            case _:
                if o is not None:
                    raise self.error(line, f"'{value}' vient de la seconde pile : rangé en mémoire ({target}), "
                                     "il survivrait au bloc sstack { } qui le libère")  # fmt: skip

    def walk(self, body: tuple[object, ...]) -> None:
        for st in body:
            self.stmt(st)

    def stmt(self, st: object) -> None:
        match st:
            case s.VarDecl(name=name, kind=kind, line=line, init=init):
                self.declared[name], self.kinds[name] = self.depth, kind
                self.origin[name] = self.prov(init, line) if init is not None else None
            case s.Assign(target, "", value, line):
                self.assign(target, value, line)
            case s.Return(value, line) if value is not None:
                o = self.prov(value, line)
                if o is not None and not self.sstack_ret:
                    raise self.error(line, f"'{value}' vient de la seconde pile : rendu, il survivrait au bloc "
                                     "qui le libère ; déclare le résultat `-> ptr<T in sstack>` (ou slice<T in "
                                     "sstack>) : l'appelant le prend dans son bloc")  # fmt: skip
                if o is not None and o > 0:
                    raise self.error(line, f"'{value}' vient d'un bloc sstack {{ }} de {self.name} : rendu, il "
                                     "est libéré à la sortie du bloc")  # fmt: skip
            case s.SStack(body):
                inside = set(self.declared)
                self.depth += 1
                self.walk(body)
                self.depth -= 1
                for k in set(self.declared) - inside:
                    self.declared.pop(k)
                    self.origin.pop(k, None)
            case _ if dataclasses.is_dataclass(st):
                for fld in dataclasses.fields(st):
                    v = getattr(st, fld.name)
                    if isinstance(v, tuple) and v and dataclasses.is_dataclass(v[0]) and hasattr(v[0], "line"):
                        self.walk(v)
                if isinstance(st, s.CallStmt):
                    self.prov(st.call, st.line)


def _deeper(a: int | None, b: int | None) -> int | None:
    return b if a is None else a if b is None else max(a, b)


def _erase[T](node: T) -> T:
    """The same tree, `in sstack` gone from every type: what follows sees ptr<T> (no cost)."""
    return _erase_text(node, SSTACK, ">")


def _erase_text[T](node: T, old: str, new: str) -> T:
    """The same tree, `old` written `new` in every string but the program's own (a StrLit)."""
    if isinstance(node, str):
        return node.replace(old, new) if old in node else node  # type: ignore[return-value]
    if isinstance(node, s.StrLit):
        return node
    if isinstance(node, tuple | list):
        items = [_erase_text(x, old, new) for x in node]
        if all(a is b for a, b in zip(items, node, strict=True)):
            return node
        return tuple(items) if isinstance(node, tuple) else items  # type: ignore[return-value]
    if isinstance(node, dict):
        return {k: _erase_text(v, old, new) for k, v in node.items()}  # type: ignore[return-value]
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        changed = {}
        for fld in dataclasses.fields(node):
            before = getattr(node, fld.name)
            after = _erase_text(before, old, new)
            if after is not before:
                changed[fld.name] = after
        return dataclasses.replace(node, **changed) if changed else node
    return node


def check(module: s.Module) -> s.Module:
    """What comes from the second stack does not outlive its sstack block (#372): not stored in
    memory or in a global, not returned past its block, not kept in a variable of an outer block;
    a function that takes from it outside a block says so in its result (`-> slice<u8 in
    sstack>`), and its caller takes it in a block. Checked on the functions as written, then the
    `in sstack` of the types erased: no cost at run time."""
    if not any(f.name == "sstack_mark" for f in module.functions):
        return module
    ret_of = {f.name: f.ret for f in (*module.functions, *module.externs)}
    globals_ = {g.name for g in module.globals}
    for f in module.functions:
        sstack_ret = f.ret is not None and SSTACK in f.ret
        params = {p.name for p in f.params}
        _Body(f.name, sstack_ret=sstack_ret, manual=_manual(f.body), ret_of=ret_of, globals_=globals_,
              params=params).walk(f.body)  # fmt: skip
    for t in module.tests:
        _Body(f"test « {t.name} »", sstack_ret=False, manual=_manual(t.body), ret_of=ret_of, globals_=globals_,
              params=set()).walk(t.body)  # fmt: skip
    return _erase(module)
