"""Distinct types, `type Meters = distinct f64` (#61): another type, the same bits, no cost.

A value of type Meters is an f64 for the machine (registers, instructions), and a type of its
own for the text: it is never mixed implicitly with an f64 or another distinct type. Each place
two types meet must agree, or say the conversion:

- `a + b`, `a < b` (any binary operator but the shifts): both sides of one type;
- `x = e`, `x += e`, `var x: T = e`, `return e`, an argument against its parameter;
- a literal (`2.0`, `0`) takes the type it meets.

`Meters(x)` turns an f64 (its base) into Meters, `f64(m)` the reverse: no instruction. Another
conversion (`f32(m)`, `u64(m)`) is the ordinary one, from the base. Between two distinct types
the way goes through the base, written: `Meters(f64(ft))`.

Checked before anything else (parser.expand_module), then every distinct type is replaced by its
base in every kind of the module (enums.Retype): what follows sees only base types."""

from __future__ import annotations

import dataclasses
from typing import Any, get_args

from cpu_lang import syntax as s
from cpu_lang.enums import Retype

STMTS = get_args(s.Stmt.__value__)
NO_MIX = ("<<", ">>")  # a shift count is not the value's type


class DistinctError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def resolve(module: s.Module) -> s.Module:
    """Check that no distinct type is mixed implicitly, then erase them (their base)."""
    if not module.distincts:
        return module
    bases = {d.name: d.base for d in module.distincts}
    for d in module.distincts:
        if any(st.name == d.name for st in module.structs) or any(e.name == d.name for e in module.enums):
            raise DistinctError(f"type {d.name} : déjà le nom d'une struct ou d'une enum", d.line)
    structs = {st.name: dict(st.fields) for st in module.structs}
    sigs = module.signatures()
    globals_ = {g.name: (f"[{g.kind}; {g.count}]" if g.count is not None else g.kind) for g in module.globals}
    functions = [_Fn(bases, structs, sigs, globals_, f).function() for f in module.functions]
    tests = []
    for t in module.tests:
        f = _Fn(bases, structs, sigs, globals_, s.Function(f"test {t.name}", (), t.body, t.line)).function()
        tests.append(dataclasses.replace(t, body=f.body))
    module = dataclasses.replace(module, functions=functions, tests=tests)
    return Retype(bases).module(module)


def _elem(kind: str | None) -> str | None:
    if kind is None:
        return None
    if kind.startswith("ptr<") and kind.endswith(">"):
        return kind[4:-1]
    if kind.startswith("[") and ";" in kind:
        return kind[1:].split(";", maxsplit=1)[0].strip()
    return None


class _Fn:
    def __init__(
        self,
        bases: dict[str, str],
        structs: dict[str, dict[str, str]],
        sigs: dict[str, s.Function],
        globals_: dict[str, str],
        f: s.Function,
    ) -> None:
        self.bases, self.structs, self.sigs, self.f = bases, structs, sigs, f
        self.kinds = dict(globals_) | {p.name: p.kind for p in f.params}
        stack: list[Any] = [f.body]
        while stack:
            n = stack.pop()
            if isinstance(n, (tuple, list)):
                stack.extend(n)
            elif dataclasses.is_dataclass(n) and not isinstance(n, type):
                if isinstance(n, s.VarDecl):
                    self.kinds[n.name] = n.kind
                stack.extend(getattr(n, fl.name) for fl in dataclasses.fields(n))
        self.line = f.line

    def function(self) -> s.Function:
        return dataclasses.replace(self.f, body=self.block(self.f.body))

    # --- statements ----------------------------------------------------------------------

    def block(self, body: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        return tuple(self.stmt(st) for st in body)

    def stmt(self, st: Any) -> Any:
        self.line = getattr(st, "line", self.line)
        match st:
            case s.VarDecl(name, kind, line, _, init) if init is not None:
                value, t = self.expr(init)
                self.agree(kind, t, f"var {name}: {kind} = {init}", line, (None, init))
                return dataclasses.replace(st, init=value)
            case s.Assign(target, op, value, line) if not isinstance(target, s.Values):
                new_target, held = self.expr(target)
                new_value, t = self.expr(value)
                if op not in NO_MIX:
                    self.agree(held, t, str(st), line, (None, value))
                return dataclasses.replace(st, target=new_target, value=new_value)
            case s.Return(value) if value is not None and not isinstance(value, s.Values):
                result, t = self.expr(value)
                self.agree(self.f.ret, t, str(st), st.line, (None, value))
                return dataclasses.replace(st, value=result)
        changes: dict[str, Any] = {}
        for fl in dataclasses.fields(st):
            old = getattr(st, fl.name)
            if fl.name in ("line", "expects"):
                continue
            if isinstance(old, tuple) and old and all(isinstance(x, (*STMTS, s.Arm)) for x in old):
                new: Any = tuple(self.stmt(x) for x in old)
            elif isinstance(old, s.Arm):
                new = self.stmt(old)
            else:
                new = self.expr(old)[0]
            if new is not old:
                changes[fl.name] = new
        return dataclasses.replace(st, **changes) if changes else st

    # --- expressions ---------------------------------------------------------------------

    def expr(self, e: Any) -> tuple[Any, str | None]:
        """e with its conversions to and from distinct types written as they compile (none),
        and its type (None: a literal, or not known here)."""
        match e:
            case s.Name(n):
                return e, self.name_kind(n)
            case s.Imm() | s.FloatLit():
                return e, None
            case s.FnCall(fn, (arg,), None) if fn in self.bases:
                new, t = self.expr(arg)
                if t is not None and t not in (fn, self.bases[fn]):
                    hint = f"{fn}({self.bases[fn]}({arg}))"
                    raise DistinctError(
                        f"{self.f.name} : {e} : {arg} est {t}, {fn} se fait depuis {self.bases[fn]} : écris {hint}",
                        self.line,
                    )
                return new, fn
            case s.Convert(kind, arg):
                new, t = self.expr(arg)
                if t is not None and self.bases.get(t) == kind:
                    return new, kind  # f64(m): the bits as they are
                return dataclasses.replace(e, arg=new), kind
            case s.BinOp(op, lhs, rhs):
                a, ta = self.expr(lhs)
                b, tb = self.expr(rhs)
                if op not in NO_MIX:
                    self.agree(ta, tb, str(e), self.line, (lhs, rhs))
                return dataclasses.replace(e, lhs=a, rhs=b), ta if op in NO_MIX else ta or tb
            case s.Cond(lhs, op, rhs):
                a, ta = self.expr(lhs)
                b, tb = self.expr(rhs)
                self.agree(ta, tb, str(e), self.line, (lhs, rhs))
                return dataclasses.replace(e, lhs=a, rhs=b), None
            case s.FnCall(fn, args, None):
                new_args = []
                g = self.sigs.get(fn)
                for k, arg in enumerate(args):
                    new, t = self.expr(arg)
                    if g is not None and k < len(g.params):
                        p = g.params[k]
                        self.agree(p.kind, t, f"{e} : {p.name}: {p.kind} reçoit {arg}", self.line, (None, arg))
                    new_args.append(new)
                return dataclasses.replace(e, args=tuple(new_args)), g.ret if g is not None else None
            case s.Index(base, index, field):
                new_index = self.expr(index)[0] if index is not None else None
                elem = _elem(self.name_kind(base))
                t = self.structs.get(elem or "", {}).get(field) if field is not None else elem
                return (dataclasses.replace(e, index=new_index) if new_index is not index else e), t
            case s.Chained(inner, index, field):  # r[0].data[i], p[i].next[j].x
                new_inner, held = self.expr(inner)
                new_index = self.expr(index)[0]
                elem = _elem(held)
                t = self.structs.get(elem or "", {}).get(field) if field is not None else elem
                return dataclasses.replace(e, inner=new_inner, index=new_index), t
            case s.Call(fn, arg):
                new, t = self.expr(arg)
                return dataclasses.replace(e, arg=new), t
        if isinstance(e, tuple):
            items = tuple(self.expr(x)[0] for x in e)
            return (items if any(a is not b for a, b in zip(items, e, strict=True)) else e), None
        if dataclasses.is_dataclass(e) and not isinstance(e, type) and not isinstance(e, STMTS):
            changes = {}
            for fl in dataclasses.fields(e):
                old = getattr(e, fl.name)
                new = self.expr(old)[0]
                if new is not old:
                    changes[fl.name] = new
            return (dataclasses.replace(e, **changes) if changes else e), None
        return e, None

    def name_kind(self, n: str) -> str | None:
        if n in self.kinds:
            return self.kinds[n]
        if "." in n:  # v.f, v a struct variable
            var, *path = n.split(".")
            kind = self.kinds.get(var)
            for part in path:
                kind = self.structs.get(kind or "", {}).get(part)
            return kind
        return None

    def agree(
        self, a: str | None, b: str | None, what: str, line: int, sides: tuple[object, object] = (None, None)
    ) -> None:
        """Two types that meet, the same or without a distinct type among them. `sides`: their
        expressions; a None first side receives the second (a variable, a result, a parameter):
        only the second is converted."""
        if a is None or b is None or a == b or (a not in self.bases and b not in self.bases):
            return
        lhs, rhs = sides
        if lhs is None or isinstance(lhs, str):  # b's value goes into a type a
            fix = self.conversion(b, a, rhs)
        else:  # either side may move
            fix = f"{self.conversion(b, a, rhs)}, ou {self.conversion(a, b, lhs)}"
        raise DistinctError(f"{self.f.name} : `{what}` mélange {a} et {b} : écris la conversion, {fix}", line)

    def conversion(self, have: str, want: str, e: object) -> str:
        """How a value e of type `have` is written as a `want`."""
        text = str(e) if e is not None else "x"
        if have in self.bases and want in self.bases:  # two distinct types: through the base
            return f"{want}({self.bases[have]}({text}))"
        if want in self.bases and have != self.bases[want]:
            return f"{want}({self.bases[want]}({text}))"
        return f"{want}({text})"
