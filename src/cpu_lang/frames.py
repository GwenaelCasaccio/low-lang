"""Addresses in a function's frame that would outlive it: `return &t[0]`, `return tail g(&t[0])`.

A local array, a struct by value or `&x` lives in the frame, given back by the epilogue: the
caller, or the function a tail call jumps to, would read memory that is no longer ours. Both are
errors, on every target (sema.front, before @inline: the functions as written).

Each pointer is followed to what it may point into: a local (`var p = &t[0]`, `q = &p[1]`, a slice,
an Option, a field of a local struct), or a parameter. What a function returns is summed up by
the parameters its result may come from, so `id(&t[0])` is &t[0] again, and small_as_slice(&s)
of a local s is an address in s. The order of the statements is not followed: a pointer that
receives a local address anywhere holds it everywhere.

Not followed: an address kept in memory (through a pointer, in a global), one computed from a
u64 variable, the results of extern functions and of indirect calls."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any

from cpu_lang import exprs
from cpu_lang import syntax as s
from cpu_lang.structcalls import RET

type Origins = frozenset[str]  # "t": the local t of this function ; "@p": what its parameter p points to
type Summary = dict[int, frozenset[int]]  # result k -> the parameters it may come from (OUT: ret_out)
type Error = tuple[int, str, s.Function]

NOWHERE: Origins = frozenset()
OUT = -1  # the struct written through ret_out, as a result


def _pointer(kind: str) -> bool:
    return kind == "ptr" or kind.startswith("ptr<")


def _overlap(a: str | None, b: str | None) -> bool:
    """Two fields of one struct (None: the whole of it) share bytes: pos and pos.x do."""
    return a is None or b is None or a == b or a.startswith(f"{b}.") or b.startswith(f"{a}.")


@dataclass
class _Body:
    f: s.Function
    summaries: dict[str, Summary]
    functions: dict[str, s.Function]
    kinds: dict[str, str] = field(default_factory=dict)
    holds: dict[str, Origins] = field(default_factory=dict)  # pointer variable -> where it may point
    fields: dict[tuple[str, str | None], Origins] = field(default_factory=dict)  # (local array, field) -> same

    def __post_init__(self) -> None:
        self.kinds = {p.name: p.kind for p in self.f.params}
        self.holds = {p.name: frozenset({f"@{p.name}"}) for p in self.f.params if _pointer(p.kind)}
        self.kinds |= {st.name: st.kind for st in exprs.walk(self.f.body) if isinstance(st, s.VarDecl)}
        before = None
        while before != (before := (dict(self.holds), dict(self.fields))):
            for st in exprs.walk(self.f.body):
                self._statement(st)

    def _array(self, name: str) -> bool:
        return self.kinds.get(name, "").startswith("[")

    def _statement(self, st: s.Stmt) -> None:
        match st:
            case s.VarDecl(name=name, init=init) if init is not None:
                self._give(s.Name(name), init, 0)
            case s.Assign(target=s.Values(items), value=value):
                for k, target in enumerate(items):
                    self._give(target, value, k)
            case s.Assign(target=target, value=value):
                self._give(target, value, 0)
            case s.CallStmt(call) if self._fills(call) and (where := self._struct(call.args[0])) is not None:
                self._add(self.fields, (where, None), self._result(call, OUT))

    def _fills(self, call: s.FnCall) -> bool:
        """A struct result: written through the hidden first argument."""
        callee = self.functions.get(call.fn)
        return callee is not None and bool(callee.params) and callee.params[0].name == RET and bool(call.args)

    def _struct(self, e: Any) -> str | None:
        match e:
            case s.Ref(s.Name(name)) | s.Ref(s.Index(base=name)) | s.Name(name) if self._array(name):
                return name
        return None

    def _give(self, target: Any, value: Any, k: int) -> None:
        item = value.items[k] if isinstance(value, s.Values) else value
        origins = self._result(item, k) if isinstance(item, s.FnCall) else self.origins(item)
        match target:
            case s.Name(name) if _pointer(self.kinds.get(name, "")):
                self._add(self.holds, name, origins)
            case s.Index(base=base, field=name) if self._array(base):
                self._add(self.fields, (base, name), origins)

    @staticmethod
    def _add[K](table: dict[K, Origins], key: K, origins: Origins) -> None:
        if origins:
            table[key] = table.get(key, NOWHERE) | origins

    def _result(self, call: s.FnCall, k: int) -> Origins:
        given = self.summaries.get(call.fn, {}).get(k, frozenset()) if call.via is None else frozenset()
        return NOWHERE.union(*(self.origins(call.args[j]) for j in given if j < len(call.args)))

    def origins(self, e: Any) -> Origins:
        """Where the address e may point: the locals and the parameters it is computed from."""
        match e:
            case s.Name(name):
                return frozenset({name}) if self._array(name) else self.holds.get(name, NOWHERE)
            case s.Ref(s.Index(base=base)):
                return self.origins(s.Name(base))
            case s.Ref(s.Name(name)):
                return frozenset({name}) if name in self.kinds else NOWHERE
            case s.Index(base=base, field=name):  # a load: known in our own arrays and structs only
                held = [o for (b, n), o in self.fields.items() if b == base and _overlap(n, name)]
                return NOWHERE.union(*held)
            case s.FnCall():
                return self._result(e, 0)
            case s.BinOp(op="-", lhs=lhs):  # p - q: q is taken away, p - 8 stays in p
                return self.origins(lhs)
            case s.Mem() | s.Cond() | s.BoolOp() | s.Not():  # a load, a test: not an address
                return NOWHERE
        if isinstance(e, tuple):
            return NOWHERE.union(*(self.origins(x) for x in e))
        if dataclasses.is_dataclass(e) and not isinstance(e, type):
            return NOWHERE.union(*(self.origins(getattr(e, fld.name)) for fld in dataclasses.fields(e)))
        return NOWHERE

    def results(self) -> list[tuple[int, int, Origins, Any]]:
        """(result, line, where it may point, the expression) of each address the function gives back."""
        out: list[tuple[int, int, Origins, Any]] = []
        kinds = exprs.ret_kinds(self.f.ret) or [self.f.ret or ""]
        for st in exprs.walk(self.f.body):
            match st:
                case s.Return(value, line) if value is not None:
                    for k, kind in enumerate(kinds):
                        if _pointer(kind):
                            item = value.items[k] if isinstance(value, s.Values) else value
                            found = self._result(item, k) if isinstance(item, s.FnCall) else self.origins(item)
                            out.append((k, line, found, item))
                case s.Assign(target=s.Index(base=base), value=value, line=line) if base == RET:
                    out.append((OUT, line, self.origins(value), value))
                case s.CallStmt(call, line) if self._fills(call) and call.args[0] == s.Name(RET):
                    out.append((OUT, line, self._result(call, OUT), call))
        return out


def _tails(body: tuple[s.Stmt, ...]) -> list[tuple[s.FnCall, int]]:
    return [
        (st.value, st.line)
        for st in exprs.walk(body)
        if isinstance(st, s.Return) and isinstance(st.value, s.FnCall) and st.value.mode == "tail"
    ]


def check(module: s.Module) -> list[Error]:
    """The addresses in a frame that leave it, by a result or by a tail call."""
    functions = {f.name: f for f in module.functions}
    summaries: dict[str, Summary] = {}
    bodies: dict[str, _Body] = {}
    pending = True
    while pending:  # callees and callers, recursion included: the summaries only grow
        pending = False
        for f in module.functions:
            body = bodies[f.name] = _Body(f, summaries, functions)
            at = {f"@{p.name}": j for j, p in enumerate(f.params)}
            summary: Summary = {}
            for k, _, origins, _ in body.results():
                summary[k] = summary.get(k, frozenset()) | {at[o] for o in origins if o in at}
            if summary != summaries.get(f.name, {}):
                summaries[f.name] = summary
                pending = True
    errors: list[Error] = []
    for f in module.functions:
        body = bodies[f.name]
        for _, line, origins, value in body.results():
            if name := _local(origins):
                shown = str(value).replace(f"{RET}, ", "")
                msg = (
                    f"{f.name} renvoie une adresse locale ({shown}) : {name} est dans son cadre, rendu au retour. "
                    "Écris dans une mémoire donnée par l'appelant (un paramètre), ou prise à un tas"
                )
                errors.append((line, msg, f))
        for call, line in _tails(f.body):
            arg = next((a for a in call.args if _local(body.origins(a))), None)
            if arg is None:
                continue
            why = "notre cadre disparaît avant le saut"
            if call.fn == f.name:
                why = (
                    "dans la boucle, l'itération suivante réutiliserait la même mémoire, la récursion en aurait eu "
                    "une neuve"
                )
            errors.append((line, f"return tail {call.fn}(...) : une adresse locale en argument ({arg}) : {why}", f))
    return errors


def _local(origins: Origins) -> str | None:
    return next((o for o in sorted(origins) if not o.startswith("@")), None)
