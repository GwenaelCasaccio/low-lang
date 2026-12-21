"""Addresses in a function's frame that would outlive it: `return &t[0]`, `return tail g(&t[0])`.

A local array, a struct by value or `&x` lives in the frame, given back by the epilogue: the
caller, or the function a tail call jumps to, would read memory that is no longer ours. Both are
errors, on every target (sema.front, before @inline: the functions as written).

Each pointer is followed to what it may point into: a local (`var p = &t[0]`, `q = &p[1]`, a slice,
an Option, a field of a local struct), or a parameter. What a function returns is summed up by
the parameters its result may come from, so `id(&t[0])` is &t[0] again, and small_as_slice(&s)
of a local s is an address in s. The order of the statements is not followed: a pointer that
receives a local address anywhere holds it everywhere.

A local address stored where it outlives the frame is an error too (#80): in a global, or through
a pointer that may point out of the frame (a parameter, memory of the heap, a pointer of unknown
origin). Stored in a local variable, a local array or struct, or through a pointer into the frame,
it stays in it; `u64(&x)` is the same address. The one exception is the block a spawn's arguments
are written into (threads.py): its scope joins the thread before the frame goes.

Not followed: an address loaded back from memory, one computed from a u64 variable, the results of
extern functions and of indirect calls."""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass, field
from typing import Any

from cpu_lang import exprs
from cpu_lang import syntax as s
from cpu_lang.structcalls import RET

_SPAWN_BLOCK = re.compile(r"spawn\d+\.t")  # the block threads.py fills with a spawn's arguments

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
    globals: frozenset[str] = frozenset()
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

    def stores(self) -> list[tuple[int, str]]:
        """A local address stored where it outlives the frame: a global, memory reached through a
        pointer that may point out of the frame (a parameter's, the heap's, unknown)."""
        out: list[tuple[int, str]] = []
        for st in exprs.walk(self.f.body):
            if not isinstance(st, s.Assign) or st.op or isinstance(st.target, s.Values):
                continue
            value = st.value
            if isinstance(st.target, s.Index) and _SPAWN_BLOCK.fullmatch(st.target.base):
                continue  # a thread's arguments (threads.py): its scope joins it before the frame goes
            name = _local(self._result(value, 0) if isinstance(value, s.FnCall) else self.origins(value))
            if name is None:
                continue
            where = self._outside(st.target)
            if where is not None:
                out.append((st.line, f"{self.f.name} range une adresse locale ({value}) dans {where} : {name} est "
                            "dans son cadre, rendu au retour, et l'adresse y survivrait. Garde-la dans une variable "
                            "ou un tableau local, ou prends la mémoire à un tas"))  # fmt: skip
        return out

    def _local_name(self, name: str) -> bool:
        """A variable of this function: `t`, or a field of one (`w.p`, `it.1.pos` of a generated one)."""
        return name in self.kinds or any(name.startswith(f"{k}.") for k in self.kinds)

    def _outside(self, target: Any) -> str | None:
        """Where target lives, when it may outlive the frame; None: in the frame (or not known)."""
        match target:
            case s.Name(name) | s.Index(base=name) if not self._local_name(name):
                return f"la globale {name}" if name in self.globals else None
            case s.Index(base=base) if base in self.globals and base not in self.holds:
                return f"la globale {base}"  # a global array, through the address loaded for it
            case s.Name():
                return None
            case s.Index(base=base) if self._array(base):
                return None
            case s.Index(base=base):
                held = self.holds.get(base, NOWHERE)
                if held and not any(o.startswith("@") for o in held):
                    return None  # it points into our own frame
                params = sorted(o[1:] for o in held if o.startswith("@"))
                if params:
                    return f"la mémoire que pointe le paramètre {params[0]} (celle de l'appelant)"
                return f"la mémoire que pointe {base} (hors du cadre)"
            case s.Chained() | s.Mem():
                return f"la mémoire de {target}"
        return None


def _tails(body: tuple[s.Stmt, ...]) -> list[tuple[s.FnCall, int]]:
    return [
        (st.value, st.line)
        for st in exprs.walk(body)
        if isinstance(st, s.Return) and isinstance(st.value, s.FnCall) and st.value.mode == "tail"
    ]


def check(module: s.Module) -> list[Error]:
    """The addresses in a frame that leave it, by a result or by a tail call."""
    functions = {f.name: f for f in module.functions}
    globals_ = frozenset(g.name for g in module.globals)
    summaries: dict[str, Summary] = {}
    bodies: dict[str, _Body] = {}
    pending = True
    while pending:  # callees and callers, recursion included: the summaries only grow
        pending = False
        for f in module.functions:
            body = bodies[f.name] = _Body(f, summaries, functions, globals_)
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
        errors += [(line, msg, f) for line, msg in body.stores()]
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
