"""`cpu-lang advise`: rewrites of the source, proposed with their simulated gain, checked.

Like the passes of an optimizing compiler, but nothing changes without the user: each rewrite is
a diff of the source, applied with `--apply N`. Among them:
  - a loop invariant (`k * m + 3` in the loop, k and m never assigned there) computed once
    before the loop;
  - a repeated load (`a[i]` read twice, no store in between) read once into a variable;
  - the fields of a struct ordered by size, largest first (C's padding gone);
  - `@inline` on a function a loop calls;
  - `tail` on a `return f(x)` that can be a tail call (tailcall.py): to the function itself, the
    recursion becomes a loop (no loop before to compare with: the loop's cost is shown); to
    another function, a jmp instead of call + ret (the gain: that of the loops calling it).
  - one line above a loop, `@opt(licm, strength_reduce)`: the passes of opt.py that apply to it, the
    loop left as it is written.

Each rewrite is compiled and its loops simulated beside those of the source as written: the gain
is that of the model. Then it is checked on the machine: the file's tests, and each function
with @data called on the same data in both versions (result and buffers compared). A rewrite is
proposed only if it compiles; one that changes a result is shown as such, never applied.

Rewrites edit whole lines. A statement is rewritten only when it is alone on its line, written as
the syntax tree prints it (`str(stmt)`): a line written differently is left alone."""

from __future__ import annotations

import dataclasses
import difflib
import itertools
import multiprocessing
import os
import re
import struct
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from cpu_lang import alias, bench, benchrun, codegen, dataflow, effects, exprs, parser, reprint, sema, testing, variants
from cpu_lang import syntax as s
from cpu_lang.ir import IrFunction, LabelOp, Level, Program
from cpu_lang.sim import analyze_loop, layout
from cpu_lang.sim.analysis import spill_accesses
from cpu_lang.target import TARGETS, select
from cpu_lang.uarch import Uarch

SIMULATED = 200
SCALARS = {"u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64", "f32", "f64"}
INTEGER_KINDS = {"u32", "u64", "i32", "i64"}  # a cmov: 32 or 64 bits
PURE_OPS = {"+", "-", "*", "&", "|", "^", "<<", ">>", "min", "max"}  # no / or %: a division can trap


SAFE, HYPOTHESIS, EXPLANATION = "sûre", "hypothèse", "explication"


class AdviseError(Exception):
    pass


@dataclass
class Rewrite:
    kind: str  # invariant, chargement, struct, inline, tail, déroulage, prefetch...
    title: str
    function: str | None  # the function whose loops it changes (None: all of them)
    text: str  # the whole source, rewritten
    inserted: list[int] = field(default_factory=list)  # lines of the source before which a line was added
    layout: bool = False  # changes the layout of memory: the @data bytes no longer mean the same
    loop: tuple[str, int] | None = None  # a loop it creates (function, line): return tail to itself
    removed: list[int] = field(default_factory=list)  # lines from which the source moved up one
    unrolled: tuple[str, int, int] | None = None  # (function, line, factor): its cycles per element
    diagnostic: str | None = None  # not to apply: what would have to be rewritten by hand, and why
    rounding: bool = False  # a float sum cut in parts: the float result compared within a tolerance
    explanation: bool = False  # no diff: what the compiler already does, in one line (title)
    moved: dict[int, int] = field(default_factory=dict)  # a loop now on another line: old -> new
    assumption: str | None = None  # legal under this hypothesis only (noalias, ...): confirmed by --apply
    fused: tuple[int, int] | None = None  # two loops made one: (kept loop's line, merged loop's line)
    compared: int | None = None  # only this loop's cost tells the gain (the others change trip count)
    copy: str | None = None  # the loops' new cost is read in this function (a versioned copy)
    split: tuple[int, int] | None = None  # one loop made two: their lines (compared to the loop before)
    callee: tuple[str, int] | None = None  # the loop became a call: (std function, bytes per element)

    @property
    def level(self) -> str:
        """sûre: checked by the tests and @data byte for byte; hypothèse: by the tests only (the
        layout of memory changes) or within a tolerance (floats reassociated); explication:
        nothing to apply."""
        if self.explanation:
            return EXPLANATION
        return HYPOTHESIS if self.layout or self.rounding or self.assumption else SAFE

    def new_line(self, line: int) -> int:
        return line + sum(1 for at in self.inserted if at <= line) - sum(1 for at in self.removed if at <= line)


@dataclass
class LoopCost:
    function: str
    line: int
    cycles: float


@dataclass
class Advice:
    rewrite: Rewrite
    before: LoopCost | None = None
    after: float | None = None
    checked: str = ""  # what was checked, or why not
    ok: bool | None = None  # None: not checked
    error: str | None = None  # did not compile
    created: LoopCost | None = None  # the loop the rewrite creates, its cycles per iteration

    @property
    def gain(self) -> float:
        if self.before is None or self.after is None or self.before.cycles <= 0:
            return 0.0
        return 1 - self.after / self.before.cycles


# --- source ------------------------------------------------------------------


def _code(line: str) -> str:
    return line.split("//", 1)[0].strip()


def _indent(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _alone(lines: list[str], st: s.Stmt) -> bool:
    """The statement is alone on its line, written as the tree prints it."""
    line = getattr(st, "line", 0)
    return 0 < line <= len(lines) and _code(lines[line - 1]) == str(st)


def _nodes(node: object) -> Iterator[object]:
    yield node
    if isinstance(node, (tuple, list)):
        for x in node:
            yield from _nodes(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for f in dataclasses.fields(node):
            yield from _nodes(getattr(node, f.name))


def _replace(node: object, old: object, new: object) -> object:
    if node == old and type(node) is type(old):
        return new
    if isinstance(node, tuple):
        return tuple(_replace(x, old, new) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        changes = {f.name: _replace(getattr(node, f.name), old, new) for f in dataclasses.fields(node)}
        return dataclasses.replace(node, **changes)
    return node


def _kinds(f: s.Function) -> dict[str, str]:
    """Each local and parameter of f, its declared type."""
    kinds = {p.name: p.kind for p in f.params}
    for n in _nodes(f.body):
        if isinstance(n, s.VarDecl):
            kinds.setdefault(n.name, n.kind)
    return kinds


def _fresh(f: s.Function, stem: str, taken: set[str]) -> str:
    names = {n.ident for n in _nodes(f.body) if isinstance(n, s.Name)} | set(_kinds(f)) | taken
    k = 0
    while f"{stem}{k}" in names:
        k += 1
    taken.add(f"{stem}{k}")
    return f"{stem}{k}"


Looping = s.Loop | s.For | s.While


def _loops(body: tuple[s.Stmt, ...]) -> Iterator[Looping]:
    for n in _nodes(body):
        if isinstance(n, (s.Loop, s.For, s.While)):
            yield n


def _own_functions(module: s.Module) -> list[s.Function]:
    return [f for f in module.functions if f.module is None and f.source is None and not f.extern]


def _edit(lines: list[str], changes: dict[int, list[str]], inserted: dict[int, list[str]]) -> str:
    """Lines replaced (line -> its new lines) and lines inserted before others."""
    out: list[str] = []
    for k, line in enumerate(lines, start=1):
        out += inserted.get(k, [])
        out += changes.get(k, [line])
    return "\n".join(out) + "\n"


# --- rewrites ----------------------------------------------------------------


def _assigned(loop: Looping) -> set[str] | None:
    """Names a loop writes; None when it cannot be known (raw instructions)."""
    return effects.written(loop)


def _invariant(e: object, kinds: dict[str, str], written: set[str]) -> bool:
    match e:
        case s.Imm():
            return True
        case s.Name(ident):
            return ident in kinds and ident not in written and kinds[ident] in SCALARS
        case s.BinOp(op, lhs, rhs):
            return op in PURE_OPS and _invariant(lhs, kinds, written) and _invariant(rhs, kinds, written)
        case s.Convert(_, arg):
            return _invariant(arg, kinds, written)
    return False


def _maximal(e: object, kinds: dict[str, str], written: set[str]) -> Iterator[s.Expr]:
    """The largest invariant computations inside e (not a lone name or constant)."""
    if isinstance(e, (s.BinOp, s.Convert)) and _invariant(e, kinds, written):
        if any(isinstance(n, s.Name) for n in _nodes(e)):
            yield e
        return
    if isinstance(e, (s.Name, s.Imm)) or not dataclasses.is_dataclass(e):
        return
    for f in dataclasses.fields(e):
        value = getattr(e, f.name)
        for v in value if isinstance(value, tuple) else (value,):
            yield from _maximal(v, kinds, written)


def _simple(body: tuple[s.Stmt, ...]) -> Iterator[s.Assign | s.VarDecl]:
    """Assignments and declarations of a body, inside its ifs too (not inside inner loops)."""
    for st in body:
        if isinstance(st, (s.Assign, s.VarDecl)):
            yield st
        elif isinstance(st, s.If):
            yield from _simple(st.then)
            yield from _simple(st.orelse)


def _value(st: s.Assign | s.VarDecl) -> object:
    return st.value if isinstance(st, s.Assign) else st.init


def invariants(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    for f in _own_functions(module):
        if any(isinstance(n, s.OverflowMode) and n.mode == "check" for n in _nodes(f.body)):
            continue  # a hoisted + would trap where the loop never runs
        if effects.of(f.body).addresses:
            continue  # &x: a call could write x
        kinds = _kinds(f)
        for loop in _loops(f.body):
            written = _assigned(loop)
            if written is None:
                continue
            body = (*loop.body, *(loop.latch if isinstance(loop, s.Loop) else ()))
            found: dict[s.Expr, list[s.Assign | s.VarDecl]] = {}
            for st in _simple(body):
                if _alone(lines, st):
                    for e in _maximal(_value(st), kinds, written):
                        found.setdefault(e, []).append(st)
            for e, users in found.items():
                leaves = {kinds[n.ident] for n in _nodes(e) if isinstance(n, s.Name)}
                if len(leaves) != 1:
                    continue
                (kind,) = leaves
                if isinstance(e, s.Convert):
                    kind = e.kind
                name = _fresh(f, "inv", set())
                at = loop.line  # its first @expect, if any: the declaration goes above
                indent = _indent(lines[at - 1])
                changes = {st.line: [_indent(lines[st.line - 1]) + str(_replace(st, e, s.Name(name)))] for st in users}
                text = _edit(lines, changes, {at: [f"{indent}var {name}: {kind} = {e}"]})
                yield Rewrite(
                    "invariant",
                    f"sortir {e} de la boucle ligne {loop.line} (calculé une fois, avant)",
                    f.name,
                    text,
                    [at],
                )


def _hoistable(name: str, module: s.Module, summary: dict[str, effects.Summary]) -> str | None:
    """Can a call to name leave a loop: "const" (reads no memory, no global), "pure" (reads
    memory: only if the loop writes none), None. Pure, no trap, and certain to end (neither
    recursive nor with a loop, it and what it calls): run before a loop that may not turn, it
    must not trap nor hang."""
    own = {f.name: f for f in _own_functions(module)}
    if name not in own or name not in summary:
        return None
    sm = summary[name]
    reached = {name, *sm.effects.calls}
    if not sm.pure or sm.effects.traps or name in sm.effects.calls or own[name].ret not in SCALARS:
        return None
    if any(c not in own or next(_loops(own[c].body), None) is not None for c in reached):
        return None
    globals_ = {g.name for g in module.globals if not g.const}
    reads_globals = any(isinstance(n, s.Name) and n.ident in globals_ for c in reached for n in _nodes(own[c].body))
    return "const" if sm.const and not reads_globals else "pure"


def _same_pointer(e: object, kinds: dict[str, str], written: set[str]) -> bool:
    """A pointer the loop never changes (what it points to may change: `calm` decides)."""
    return isinstance(e, s.Name) and e.ident not in written and kinds.get(e.ident, "").startswith("ptr")


def pure_calls(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """`g(k, m)` in a loop, g pure (effects.py: no store, no global written, no assembly), its
    arguments unchanged by the loop: called once, before. A g that reads memory (or a global)
    only from a loop that writes none (no store, no call that could, no global assigned)."""
    summary = effects.function_effects(module)
    globals_ = {g.name for g in module.globals}
    own = {f.name: f for f in _own_functions(module)}
    for f in own.values():
        if effects.of(f.body).addresses:
            continue  # &x: a call could write x
        kinds = _kinds(f)
        for loop in _loops(f.body):
            written = _assigned(loop)
            if written is None:
                continue
            e = effects.of(loop)
            calm = (
                not (e.stores or e.raw or e.opaque)
                and all(summary.get(c) is not None and summary[c].pure for c in e.calls)
                and not written & globals_
            )
            body = (*loop.body, *(loop.latch if isinstance(loop, s.Loop) else ()))
            found: dict[s.FnCall, list[s.Assign | s.VarDecl]] = {}
            for st in _simple(body):
                if not _alone(lines, st):
                    continue
                for n in _nodes(_value(st)):
                    if (
                        isinstance(n, s.FnCall)
                        and n.via is None
                        and n.mode is None
                        and all(_invariant(a, kinds, written) or _same_pointer(a, kinds, written) for a in n.args)
                        and (kind := _hoistable(n.fn, module, summary)) is not None
                        and (kind == "const" or calm)
                    ):
                        found.setdefault(n, []).append(st)
            for call, users in found.items():
                name = _fresh(f, f"{call.fn}_v", set())
                at = loop.line
                indent = _indent(lines[at - 1])
                ret = own[call.fn].ret
                changes = {
                    st.line: [_indent(lines[st.line - 1]) + str(_replace(st, call, s.Name(name)))] for st in users
                }
                text = _edit(lines, changes, {at: [f"{indent}var {name}: {ret} = {call}"]})
                title = f"appeler {call} une fois, avant la boucle ligne {loop.line} ({call.fn} est pure)"
                yield Rewrite("appel pur", title, f.name, text, [at])


def _element_kind(base: str, fld: str | None, kinds: dict[str, str], module: s.Module) -> str | None:
    """The type a[i] (or a[i].field) reads: a pointer's pointee, an array's element."""
    kind = kinds.get(base) or next((g.kind for g in module.globals if g.name == base and g.count), None)
    if kind is None:
        return None
    if m := re.fullmatch(r"ptr<(\w+)>|\[(\w+);.*\]", kind):
        kind = m.group(1) or m.group(2)
    elif base not in kinds:
        pass  # a global array: its kind is the element's
    else:
        return None
    if fld is None:
        return kind if kind in SCALARS else None
    struct = next((st for st in module.structs if st.name == kind and not st.union), None)
    found = dict(struct.fields).get(fld) if struct is not None else None
    return found if found in SCALARS else None


def invariant_loads(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """`a[k]` (or `p[k].len`) read in a loop, k and a unchanged there, and no write of the loop
    can reach it (alias.py: every store's pointer `non`), no call that could write memory:
    read once, before. Safe when the alias analysis proves it; a hypothesis when a `noalias`
    does, or when the loop may not turn (a while: the read now happens even then, and could
    read past the end of a buffer)."""
    summary = effects.function_effects(module)
    for f in _own_functions(module):
        if effects.of(f.body).addresses:
            continue
        kinds = _kinds(f)
        for loop in _loops(f.body):
            written = _assigned(loop)
            e = effects.of(loop)
            if written is None or e.raw or e.opaque:
                continue
            if any(c not in summary or not summary[c].pure for c in e.calls):
                continue  # a call could write the memory read
            stores: set[str] = set()
            for n in _nodes(loop):
                if isinstance(n, s.Atomic) or (isinstance(n, s.Assign) and isinstance(n.target, (s.Mem, s.Masked))):
                    stores.add("")  # unknown address
                elif isinstance(n, s.Assign) and isinstance(n.target, s.Index):
                    stores.add(n.target.base)
            if "" in stores:
                continue
            body = (*loop.body, *(loop.latch if isinstance(loop, s.Loop) else ()))
            found: dict[s.Index, list[s.Assign | s.VarDecl]] = {}
            reasons: dict[s.Index, list[str]] = {}
            for st in _simple(body):
                if not _alone(lines, st):
                    continue
                for n in _nodes(_value(st)):
                    if (
                        not isinstance(n, s.Index)
                        or n.base in written
                        or not _invariant(n.index, kinds, written)
                        or _element_kind(n.base, n.field, kinds, module) is None
                    ):
                        continue
                    answers = [alias.may_alias(f, module, n.base, b) for b in stores]
                    if any(a.may for a in answers):
                        continue
                    users = found.setdefault(n, [])
                    if st not in users:
                        users.append(st)
                    reasons[n] = [a.reason for a in answers]
            if not found:
                continue
            taken: set[str] = set()  # _fresh adds each name it gives
            names = {load: _fresh(f, "load", taken) for load in found}
            at = loop.line
            indent = _indent(lines[at - 1])
            users = list(dict.fromkeys(st for us in found.values() for st in us))
            changes = {}
            for st in users:
                new: object = st
                for load, name in names.items():
                    new = _replace(new, load, s.Name(name))
                changes[st.line] = [_indent(lines[st.line - 1]) + str(new)]
            decls = [
                f"{indent}var {name}: {_element_kind(load.base, load.field, kinds, module)} = {load}"
                for load, name in names.items()
            ]
            text = _edit(lines, changes, {at: decls})
            why = (
                "; ".join(dict.fromkeys(r for rs in reasons.values() for r in rs)) or "la boucle n'écrit pas en mémoire"
            )
            # proofs: distinct objects, a local array, no store; noalias and distinct element
            # types are what the signature (or C's strict aliasing) assumes, not a proof
            hypotheses = list(
                dict.fromkeys(r for rs in reasons.values() for r in rs if "noalias" in r or "types d'éléments" in r)
            )
            if not (isinstance(loop, s.Loop) and all(st in loop.body for st in users)):
                hypotheses.append("lues même si la boucle ne tourne pas")
            what = ", ".join(str(load) for load in found)
            title = f"lire {what} une fois, avant la boucle ligne {loop.line} ({why})"
            yield Rewrite(
                "lecture invariante", title, f.name, text, [at] * len(decls), assumption=", ".join(hypotheses) or None
            )


CONSTANT_KINDS = ("u64", "i64")  # 64 bits: a constant takes the type of the other operand, the same


def constants(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """A value that never changes, written as one that can: `var d: u64 = 10` never assigned
    again (dataflow.py: its only definition, its address never taken) becomes `comptime d = 10`;
    `global G: u64 = 5` that no function of the module writes becomes `const G = 5`. The
    compiler then writes the value into the instructions (`add rax, 10`, a division by a
    constant: a multiplication) instead of keeping it in a register, or in memory."""
    for f in _own_functions(module):
        du = dataflow.analyze(f)
        if not du.exact:
            continue
        for st in f.body:
            if not (
                isinstance(st, s.VarDecl)
                and isinstance(st.init, s.Imm)
                and st.kind in CONSTANT_KINDS
                and st.pin is None
                and st.name not in du.escaped
                and _alone(lines, st)
            ):
                continue
            if sum(1 for d in du.defs if d.var == st.name) != 1 or not any(u.var == st.name for u in du.uses):
                continue  # assigned again, or read nowhere (code mort's business)
            text = _edit(lines, {st.line: [f"{_indent(lines[st.line - 1])}comptime {st.name} = {st.init}"]}, {})
            title = f"{st.name} ne change jamais : comptime {st.name} = {st.init} (ligne {st.line})"
            yield Rewrite("constante", title, f.name, text)
    bodies = [f.body for f in _own_functions(module)] + [test.body for test in module.tests]
    if any(effects.of(body).raw for body in bodies):
        return  # assembly could write any global
    written = set().union(*(effects.of(body).writes for body in bodies)) if bodies else set()
    referenced = {
        n.target.ident for body in bodies for n in _nodes(body) if isinstance(n, s.Ref) and isinstance(n.target, s.Name)
    }
    for g in module.globals:
        if g.const or g.count is not None or g.size is not None or g.kind not in CONSTANT_KINDS or len(g.values) != 1:
            continue
        if g.name in written or g.name in referenced or not 0 < g.line <= len(lines):
            continue
        (value,) = g.values
        if _code(lines[g.line - 1]) != f"global {g.name}: {g.kind} = {value}":
            continue
        text = _edit(lines, {g.line: [f"const {g.name} = {value}"]}, {})
        title = f"{g.name} : aucune fonction ne l'écrit, const {g.name} = {value} (ligne {g.line})"
        yield Rewrite("constante", title, None, text, assumption="aucun code C lié au programme ne l'écrit")


def noaliases(module: s.Module, lines: list[str], path: Path) -> Iterator[Rewrite]:
    """`noalias` on a pointer parameter whose @data buffer no other parameter shares, when it
    lets a rewrite through that the alias analysis held back (a load read again each turn,
    a store in the loop possibly reaching it): both proposed together, the noalias as the
    hypothesis. noalias alone changes no instruction: what it unlocks is the gain."""
    held = {r.title for r in (*invariant_loads(module, lines), *repeated_loads(module, lines))}
    for f in _own_functions(module):
        if not f.data:
            continue  # no @data: nothing says the buffers are apart
        shared = {name for name, dist in f.contents if dist.kind == "global"}
        shared |= {dist.symbol for name, dist in f.contents if dist.kind == "global" and dist.symbol}
        pointers = [p for p in f.params if p.kind.startswith("ptr") and not p.noalias and p.name not in shared]
        stored = {n.target.base for n in _nodes(f.body) if isinstance(n, s.Assign) and isinstance(n.target, s.Index)}
        pointers.sort(key=lambda p: p.name not in stored)  # the one written to first: the destination
        seen: set[str] = set()
        for p in pointers:
            if p.align is not None or not 0 < p.line <= len(lines):
                continue
            line = lines[p.line - 1]
            decl = f"{p.name}: {p.kind}"
            spots = [m.start() for m in re.finditer(rf"\b{re.escape(decl)}(?=\s*[,)])", line)]
            if len(spots) != 1:
                continue
            k = spots[0] + len(decl)
            changed = [*lines[: p.line - 1], line[:k] + " noalias" + line[k:], *lines[p.line :]]
            try:
                other = parser.parse("\n".join(changed) + "\n", expand=False, base=path.parent)
            except parser.ParseError:
                continue
            for rw in (*invariant_loads(other, changed), *repeated_loads(other, changed)):
                what = rw.title.split(" (")[0]  # without the reason, which names the noalias pointer
                if rw.function != f.name or rw.title in held or what in seen:
                    continue
                seen.add(what)
                assumption = f"{p.name} : aucun autre paramètre n'atteint sa mémoire (ses @data n'en partagent pas)"
                if rw.assumption and "noalias" not in rw.assumption:
                    assumption += ", " + rw.assumption
                title = f"{p.name} noalias, puis : {rw.title}"
                yield dataclasses.replace(rw, kind="noalias", title=title, assumption=assumption)


SCALAR_SLOTS = 16  # at most this many variables from one local array


def _slot(array: str, count: int, k: int, fld: str | None) -> str:
    """The variable for array[k] (.fld): `acc_sum` (one element), `acc_1_sum`, `t_2`."""
    if fld is None:
        return f"{array}_{k}"
    return f"{array}_{fld}" if count == 1 else f"{array}_{k}_{fld}"


def scalar_replacements(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """SROA: a local array read and written only at constant indices (`acc[0].sum`, `t[2]`), its
    name never passed on (an argument, `&acc`): each slot a variable (`acc_sum`, `t_2`), held in
    a register instead of the stack, read and written back each turn."""
    structs = {st.name: st for st in module.structs if not st.union}
    for f in _own_functions(module):
        names = set(_kinds(f)) | {n.ident for n in _nodes(f.body) if isinstance(n, s.Name)}
        for decl in _nodes(f.body):
            if not isinstance(decl, s.VarDecl) or decl.init is not None or not _alone(lines, decl):
                continue
            m = re.fullmatch(r"\[(\w+); (\d+)\]", decl.kind)
            if m is None:
                continue
            elem, count = m.group(1), int(m.group(2))
            if elem in SCALARS:
                fields: list[tuple[str | None, str]] = [(None, elem)]
            elif elem in structs and all(k in SCALARS for _, k in structs[elem].fields):
                fields = [(name, k) for name, k in structs[elem].fields]
            else:
                continue
            if count * len(fields) > SCALAR_SLOTS:
                continue
            a = decl.name
            if s.Name(a) in list(_nodes(f.body)):
                continue  # passed on, or its address taken
            uses = [n for n in _nodes(f.body) if isinstance(n, s.Index) and n.base == a]
            if any(not isinstance(n.index, s.Imm) or not 0 <= n.index.value < count for n in uses):
                continue
            if any((n.field is None) != (fields[0][0] is None) for n in uses):
                continue
            statements = [
                st
                for st in _nodes(f.body)
                if isinstance(st, (s.Assign, s.VarDecl, s.Return))
                and st is not decl
                and any(isinstance(n, s.Index) and n.base == a for n in _nodes(st))
            ]
            covered = sum(1 for st in statements for n in _nodes(st) if isinstance(n, s.Index) and n.base == a)
            if covered != len(uses) or not all(_alone(lines, st) for st in statements):
                continue  # read in a condition, or a statement written another way

            slots = [(_slot(a, count, k, fld), kind) for k in range(count) for fld, kind in fields]
            if any(name in names for name, _ in slots):
                continue
            pad = _indent(lines[decl.line - 1])
            zero = {k: "0.0" if k.startswith("f") else "0" for _, k in slots}
            changes = {decl.line: [f"{pad}var {name}: {kind} = {zero[kind]}" for name, kind in slots]}
            for st in statements:
                new: object = st
                for n in {n for n in _nodes(st) if isinstance(n, s.Index) and n.base == a}:
                    assert isinstance(n.index, s.Imm)
                    new = _replace(new, n, s.Name(_slot(a, count, n.index.value, n.field)))
                changes[st.line] = [_indent(lines[st.line - 1]) + str(new)]
            text = _edit(lines, changes, {})
            grown = len(slots) - 1
            title = f"{a} : {len(slots)} variable(s) au lieu d'un tableau en pile ({', '.join(n for n, _ in slots)})"
            yield Rewrite("sroa", title, f.name, text, [decl.line + 1] * grown)


TABLE_SPAN = 256  # at most this many entries: a lookup table that stays in a few cache lines


def _braced(lines: list[str], start: int) -> int | None:
    """The line closing the block opened on line `start` (counting braces); None if a comment or
    a character literal is in the way."""
    depth = 0
    for k in range(start - 1, len(lines)):
        code = lines[k]
        if "//" in code or "'" in code or '"' in code:
            return None
        depth += code.count("{") - code.count("}")
        if depth == 0:
            return k + 1
    return None


def _constant_arms(m: s.Match) -> tuple[s.Name | None, dict[int, int], int] | None:
    """Each arm only gives a constant to the same variable (`c = 3`), or returns one: the variable
    (None for returns), value -> constant, and the else's constant."""
    target: s.Name | None = None
    table: dict[int, int] = {}
    otherwise: int | None = None
    returns: set[bool] = set()
    for arm in m.arms:
        if len(arm.body) != 1:
            return None
        (st,) = arm.body
        if isinstance(st, s.Assign) and st.op == "" and isinstance(st.target, s.Name) and isinstance(st.value, s.Imm):
            if target is not None and st.target != target:
                return None
            target, value = st.target, st.value.value
            returns.add(False)
        elif isinstance(st, s.Return) and isinstance(st.value, s.Imm):
            value = st.value.value
            returns.add(True)
        else:
            return None
        if not arm.values:
            otherwise = value
        for v in arm.values:
            if not isinstance(v, s.Imm) or v.value < 0 or v.value in table:
                return None
            table[v.value] = value
    if otherwise is None or len(returns) != 1 or not table or max(table) >= TABLE_SPAN:
        return None  # no else: a value no arm names leaves the variable as it was
    return (None if True in returns else target), table, otherwise


def lookup_tables(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """A match whose every arm gives a constant (`0 => { c = 3 }`, an else too): a `const` table
    read at `min(op, N)`, its last entry the else's value. A load instead of a jump table's
    indirect jump (or a chain of compares): no branch for the predictor to miss. LLVM's
    switch-to-lookup."""
    taken = {g.name for g in module.globals} | {f.name for f in module.functions}
    for f in _own_functions(module):
        kinds = _kinds(f)
        for m in _nodes(f.body):
            if not isinstance(m, s.Match) or m.enum is not None:
                continue
            found = _constant_arms(m)
            if found is None or not isinstance(m.value, s.Name) or kinds.get(m.value.ident) != "u64":
                continue
            target, values, otherwise = found
            kind = f.ret if target is None else kinds.get(target.ident)
            if kind not in INTEGER_KINDS | {"u8", "u16", "i8", "i16"}:
                continue
            end = _braced(lines, m.line)
            if end is None or _code(lines[m.line - 1]) != f"match ({m.value}) {{":
                continue
            size = max(values) + 1
            entries = [values.get(k, otherwise) for k in range(size)] + [otherwise]
            k = 0
            while f"{f.name.upper()}_TABLE{k}" in taken:
                k += 1
            name = f"{f.name.upper()}_TABLE{k}"
            taken.add(name)
            key = _fresh(f, "key", set())
            pad = _indent(lines[m.line - 1])
            read = f"{name}[{key}]"
            body = [
                f"{pad}var {key}: u64 = min({m.value}, {size})",
                pad + (f"return {read}" if target is None else f"{target} = {read}"),
            ]
            top = f.line
            while top > 1 and lines[top - 2].lstrip().startswith("@"):
                top -= 1  # above the function's annotations
            table = [f"const {name}: [{kind}; {len(entries)}] = [{', '.join(map(str, entries))}]", ""]
            out = [*lines[: top - 1], *table, *lines[top - 1 : m.line - 1], *body, *lines[end:]]
            text = "\n".join(out) + "\n"
            removed = [end + 1] * (end - m.line + 1 - len(body))
            title = f"match ligne {m.line} : une table de {len(entries)} constantes, lue sans branchement"
            yield Rewrite("table", title, f.name, text, [top] * len(table), removed=removed)


def _header(f: s.Function, name: str, params: tuple[s.Param, ...]) -> str:
    args = ", ".join(f"{q.name}: {q.kind}" for q in params)
    return f"fn {name}({args})" + (f" -> {f.ret}" if f.ret else "") + " {"


def specializations(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """`f(x, 4)` called in a loop, the 4 a constant at every call of this site, f's parameter
    never written in f: a copy `f_4` with `comptime d = 4` in place of the parameter. The
    compiler folds what d takes part in (a division by d: a multiplication; d * 8: a shift).
    Like a constexpr / const-generic argument; only this call site changes."""
    functions = {f.name: f for f in _own_functions(module)}
    taken = {g.name for g in module.globals} | set(functions)
    seen: set[tuple[str, int, int]] = set()
    for g in _own_functions(module):
        for loop in _loops(g.body):
            for st in _simple(loop.body):
                calls = [n for n in _nodes(_value(st)) if isinstance(n, s.FnCall) and n.via is None]
                if len(calls) != 1 or not _alone(lines, st):
                    continue
                (call,) = calls
                f = functions.get(call.fn)
                if f is None or f is g or f.inline or f.only or f.expects or f.hot or f.data:
                    continue
                if any(isinstance(n, s.FnCall) and n.fn == f.name for n in _nodes(f.body)):
                    continue  # recursive
                if _code(lines[f.line - 1]) != _header(f, f.name, f.params):
                    continue  # pins, noalias, align: written another way
                end = _braced(lines, f.line)
                if end is None:
                    continue
                written = effects.written(f) or set()
                addressed = {
                    n.target.ident for n in _nodes(f.body) if isinstance(n, s.Ref) and isinstance(n.target, s.Name)
                }
                for k, (arg, p) in enumerate(zip(call.args, f.params, strict=False)):
                    if not isinstance(arg, s.Imm) or p.kind not in INTEGER_KINDS | {"u8", "u16", "i8", "i16"}:
                        continue
                    if p.name in written or p.name in addressed or (f.name, k, arg.value) in seen:
                        continue
                    seen.add((f.name, k, arg.value))
                    name = f"{f.name}_{arg.value}"
                    while name in taken:
                        name += "_"
                    rest = tuple(q for q in f.params if q is not p)
                    body = lines[f.line : end]  # its statements and the closing brace
                    pad = _indent(lines[f.line]) if f.line < end - 1 else "    "
                    copy = ["", _header(f, name, rest), f"{pad}comptime {p.name} = {arg.value}", *body]
                    new = _replace(st, call, s.FnCall(name, tuple(a for j, a in enumerate(call.args) if j != k)))
                    changes = {st.line: [_indent(lines[st.line - 1]) + str(new)]}
                    out = _edit(lines, changes, {})
                    added = out.rstrip("\n").split("\n")
                    added[end:end] = copy
                    text = "\n".join(added) + "\n"
                    title = f"{name} : {f.name} avec {p.name} = {arg.value} à la compilation, appelée ligne {st.line}"
                    yield Rewrite("spécialisation", title, g.name, text, [end + 1] * len(copy))


def devirtualized_params(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """`apply(h: fn(u64) -> u64, ...)` whose every call in the file passes the same function
    (`apply(&twice, a, n)`), h only called in apply (never written, passed on nor stored): a copy
    `apply_twice` without h, its calls `h(x)` become `twice(x)`, and the calls go to the copy.
    The loop is then compared in the copy (Rewrite.copy)."""
    functions = {f.name: f for f in _own_functions(module)}
    taken = {g.name for g in module.globals} | {f.name for f in module.functions}
    regions = _containers(module, lines)
    for f in functions.values():
        if f.inline or f.only or f.expects or f.hot or f.data:
            continue
        header = _fn_line(lines, f)
        end = None if header is None else _braced(lines, header)
        if header is None or end is None:
            continue
        if re.sub(r"\s+", "", _code(lines[header - 1])) != re.sub(r"\s+", "", _header(f, f.name, f.params)):
            continue  # pins, noalias, align: written another way
        for k, p in enumerate(f.params):
            if not p.kind.startswith("fn("):
                continue
            uses = [n for n in _nodes(f.body) if isinstance(n, s.Name) and n.ident == p.name]
            calls = [n for n in _nodes(f.body) if isinstance(n, s.FnCall) and n.fn == p.name]
            if uses or not calls or p.name in (effects.written(f.body) or {p.name}):
                continue  # h passed on, stored, written: its value is not only called
            sites = [
                (line, start, stop, given)
                for _, at, last in regions
                if (at, last) != (header, end)
                for line in range(at, last + 1)
                for start, stop, given in _calls_in(lines[line - 1], f.name)
            ]
            passed = {given[k].strip() if k < len(given) else "" for *_, given in sites}
            if len(passed) != 1:
                continue  # no call, or two functions passed: one copy would not do
            (arg,) = passed
            m = re.fullmatch(r"&(\w+)", arg)
            if m is None or m.group(1) not in functions or m.group(1) == f.name:
                continue
            target = m.group(1)
            name = f"{f.name}_{target}"
            while name in taken:
                name += "_"
            rest = tuple(
                dataclasses.replace(q, kind=q.kind.replace(")->", ") -> ")) for q in f.params if q is not p
            )  # fmt: skip
            body = [re.sub(rf"\b{re.escape(p.name)}\(", f"{target}(", x) for x in lines[header:end]]
            copy = ["", _header(f, name, rest), *body]
            changes: dict[int, list[str]] = {}
            for line, *_ in sites:
                text = changes.get(line, [lines[line - 1]])[0]
                for start, stop, given in reversed(list(_calls_in(text, f.name))):
                    args = [a.strip() for j, a in enumerate(given) if j != k]
                    text = text[: start - len(f.name) - 1] + f"{name}(" + ", ".join(args) + text[stop:]
                changes[line] = [text]
            out = _edit(lines, changes, {}).rstrip("\n").split("\n")
            out[end:end] = copy
            moved = {
                loop.line: end + 2 + loop.line - header
                for loop in _nodes(f.body)
                if isinstance(loop, (s.While, s.Loop))
            }
            count = len(sites)
            title = (
                f"{name} : {f.name} sans {p.name}, ses appels {p.name}(...) deviennent {target}(...) ; "
                f"{count} appel(s) changé(s)"
            )
            yield Rewrite(
                "dévirtualisation", title, f.name, "\n".join(out) + "\n", [end + 1] * len(copy),
                moved=moved, copy=name,
            )  # fmt: skip


def devirtualizations(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """`var h: fn(u64) -> u64 = &twice`, h never assigned again nor its address taken: its calls
    `h(x)` become `twice(x)`, a direct call. The compiler then knows which registers the callee
    writes (an unknown callee clobbers every caller-saved one), and the predictor has no
    indirect target to guess. A direct call can also be inlined next (`@inline`)."""
    functions = {f.name for f in module.functions}
    for f in _own_functions(module):
        du = dataflow.analyze(f)
        if not du.exact:
            continue
        for decl in _nodes(f.body):
            if not (
                isinstance(decl, s.VarDecl)
                and decl.kind.startswith("fn(")
                and isinstance(decl.init, s.Ref)
                and isinstance(decl.init.target, s.Name)
                and decl.init.target.ident in functions
                and decl.name not in du.escaped
            ):
                continue
            if sum(1 for d in du.defs if d.var == decl.name) != 1:
                continue  # h = &other somewhere
            h, target = decl.name, decl.init.target.ident
            if any(isinstance(n, s.Name) and n.ident == h for n in _nodes(f.body)):
                continue  # h passed on, or stored: its value leaves the function
            statements = [
                st
                for st in _nodes(f.body)
                if isinstance(st, (s.Assign, s.VarDecl, s.Return, s.CallStmt))
                and any(isinstance(n, s.FnCall) and n.fn == h for n in _nodes(st))
            ]
            if not statements or not all(_alone(lines, st) for st in statements):
                continue
            changes = {}
            for st in statements:
                new: object = st
                for call in {n for n in _nodes(st) if isinstance(n, s.FnCall) and n.fn == h}:
                    new = _replace(new, call, dataclasses.replace(call, fn=target, via=None))
                changes[st.line] = [_indent(lines[st.line - 1]) + str(new)]
            text = _edit(lines, changes, {})
            where = ", ".join(str(st.line) for st in statements)
            title = f"{h}(...) appelle toujours {target} : un appel direct (ligne {where})"
            yield Rewrite("dévirtualisation", title, f.name, text)


def _lanewise(e: object, i: str, elem: str, kinds: dict[str, str], written: set[str]) -> set[str] | None:
    """The arrays an expression reads at [i], if it computes lane by lane: + - * /, min/max,
    float constants, unchanged float scalars; None otherwise."""
    match e:
        case s.FloatLit():
            return set()
        case s.Name(ident):
            return set() if kinds.get(ident) == elem and ident not in written else None
        case s.Index(base=base, index=s.Name(j), field=None) if j == i and kinds.get(base) == f"ptr<{elem}>":
            return {base}
        case s.BinOp(op=op, lhs=lhs, rhs=rhs) if op in ("+", "-", "*", "/", "min", "max"):
            a, b = _lanewise(lhs, i, elem, kinds, written), _lanewise(rhs, i, elem, kinds, written)
            return None if a is None or b is None else a | b
    return None


def _counter_loop(
    block: tuple[s.Stmt, ...], k: int, loops: tuple[type, ...] = (s.While,)
) -> tuple[str, s.Expr, s.Assign] | None:
    """block[k] a `while (i < n) { ... i += 1 }` (or, among `loops`, a `do { ... } while (i <
    n)`) whose i starts at 0 just before it (a `var i: u64 = 0` or `i = 0`): (i, n, its step)."""
    loop = block[k]
    if not isinstance(loop, (s.While, s.Loop)) or not isinstance(loop, loops) or k == 0 or len(loop.body) < 2:
        return None
    first, step = block[k - 1], loop.body[-1]
    if isinstance(first, s.VarDecl) and first.init == s.Imm(0) and first.kind == "u64":
        i = first.name
    elif (
        isinstance(first, s.Assign) and first.op == "" and isinstance(first.target, s.Name) and first.value == s.Imm(0)
    ):
        i = first.target.ident
    else:
        return None
    if step != s.Assign(s.Name(i), "+", s.Imm(1), step.line):
        return None
    cond = loop.cond
    if not (isinstance(cond, s.Cond) and cond.lhs == s.Name(i) and cond.op == "<"):
        return None
    return i, cond.rhs, step


def _same_index(body: tuple[s.Stmt, ...], i: str) -> bool:
    """Every element the statements touch is at [i] (lane by lane), no if, call or inner loop."""
    for st in body:
        if not isinstance(st, (s.Assign, s.VarDecl)):
            return False
        for n in _nodes(st):
            if isinstance(n, (s.FnCall, s.Mem, s.Masked)):
                return False
            if isinstance(n, s.Index) and n.index != s.Name(i):
                return False
    return True


def fusions(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """Two loops in a row over the same 0..n, each element touched at [i] only, the second
    reading no scalar the first one computes (a sum over the whole first loop): one loop.
    Each element is read once instead of twice, one loop's overhead goes. Rust's iterator
    fusion, written out. Legal by the dependence test: everything at [i], nothing carried
    from one loop to the other but elements of the same turn."""
    for f in _own_functions(module):
        for block in _blocks(f.body):
            for k in range(len(block) - 2):
                one = _counter_loop(block, k + 1) if k + 1 < len(block) else None
                two = _counter_loop(block, k + 3) if k + 3 < len(block) else None
                if one is None or two is None:
                    continue
                (i, n, step1), (j, m, _) = one, two
                l1, l2 = block[k + 1], block[k + 3]
                assert isinstance(l1, s.While) and isinstance(l2, s.While)
                if n != m or not isinstance(n, s.Name):
                    continue
                body1, body2 = l1.body[:-1], l2.body[:-1]
                if not (_same_index(body1, i) and _same_index(body2, j)):
                    continue
                w1, w2 = effects.written(l1) or set(), effects.written(l2) or set()
                if n.ident in w1 | w2:
                    continue
                read2 = {x.ident for st in body2 for x in _nodes(st) if isinstance(x, s.Name)}
                read1 = {x.ident for st in body1 for x in _nodes(st) if isinstance(x, s.Name)}
                decl1 = {st.name for st in body1 if isinstance(st, s.VarDecl)}
                decl2 = {st.name for st in body2 if isinstance(st, s.VarDecl)}
                if (w1 - {i} - decl1) & read2 or (w2 - {j} - decl2) & (read1 | w1) or decl1 & decl2:
                    continue  # a scalar from the first loop, or written by both
                if any(s.Name(j) in _nodes(st) for st in block[k + 4 :]) and j != i:
                    continue
                between = block[k + 2]
                if not all(_alone(lines, st) for st in (*body2, step1, between, block[k + 3 - 1])):
                    continue
                end2 = _braced(lines, l2.line)
                if end2 is None or _code(lines[l2.line - 1]) != f"while ({l2.cond}) {{":
                    continue
                arrays1 = {x.base for st in body1 for x in _nodes(st) if isinstance(x, s.Index)}
                arrays2 = {x.base for st in body2 for x in _nodes(st) if isinstance(x, s.Index)}
                stored1 = {
                    st.target.base for st in body1 if isinstance(st, s.Assign) and isinstance(st.target, s.Index)
                }
                stored2 = {
                    st.target.base for st in body2 if isinstance(st, s.Assign) and isinstance(st.target, s.Index)
                }
                pairs = [
                    (a, b) for x, others in ((stored1, arrays2), (stored2, arrays1)) for a in x for b in others - {a}
                ]
                hypotheses = [
                    f"{min(a, b)} et {max(a, b)} ne se chevauchent pas décalés"
                    for a, b in sorted(pairs)
                    if alias.may_alias(f, module, a, b).may
                ]
                pad = _indent(lines[step1.line - 1])
                moved = [pad + str(_replace(st, s.Name(j), s.Name(i))) for st in body2]
                changes: dict[int, list[str]] = {step1.line: [*moved, lines[step1.line - 1]]}
                changes[between.line] = []  # the second counter's reset or declaration
                for line in range(l2.line, end2 + 1):
                    changes[line] = []
                text = _edit(lines, changes, {})
                removed = [between.line + 1] + [end2 + 1] * (end2 - l2.line + 1)
                title = f"fusionner les boucles lignes {l1.line} et {l2.line} : un seul parcours de 0..{n}"
                yield Rewrite(
                    "fusion", title, f.name, text, [step1.line] * len(moved), removed=removed,
                    fused=(l1.line, l2.line), assumption=", ".join(dict.fromkeys(hypotheses)) or None,
                )  # fmt: skip


def _strided(body: tuple[s.Stmt, ...], var: str) -> bool:
    """var multiplied by a constant of 2 or more somewhere in the body: a stride, an element a
    row further at each step of var."""
    for n in (n for st in body for n in _nodes(st)):
        if isinstance(n, s.BinOp) and n.op == "*":
            for a, b in ((n.lhs, n.rhs), (n.rhs, n.lhs)):
                if a == s.Name(var) and isinstance(b, s.Imm) and b.value >= 2:
                    return True
    return False


def interchanges(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """Two nested counted loops whose inner one walks a column (`k = 256 * i + j`, i the inner
    counter: a row further each turn, a new cache line), the body writing no memory, only sums
    and locals: the loops swapped, the inner one now walks a row. Legal: no store, the sums
    only change order (exact on integers; on floats the rounding: a hypothesis). The bounds
    must not depend on each other."""
    for f in _own_functions(module):
        kinds = _kinds(f)
        for block in _blocks(f.body):
            for k in range(1, len(block)):
                outer = _counter_loop(block, k)
                if outer is None:
                    continue
                j, m, ostep = outer
                lo = block[k]
                assert isinstance(lo, s.While)
                if len(lo.body) != 3:
                    continue
                inner = _counter_loop(lo.body, 1)
                if inner is None or not isinstance(lo.body[0], s.VarDecl):
                    continue
                i, n, istep = inner
                li = lo.body[1]
                assert isinstance(li, s.While)
                body = li.body[:-1]
                if s.Name(j) in _nodes(n) or s.Name(i) in _nodes(m) or not isinstance(block[k - 1], s.VarDecl):
                    continue
                if any(not isinstance(st, (s.Assign, s.VarDecl)) for st in body):
                    continue
                if any(isinstance(st, s.Assign) and not isinstance(st.target, s.Name) for st in body):
                    continue  # a store: its order could matter
                if any(isinstance(x, (s.FnCall, s.Mem, s.Masked)) for st in body for x in _nodes(st)):
                    continue
                decls = {st.name for st in body if isinstance(st, s.VarDecl)}
                sums = [st for st in body if isinstance(st, s.Assign)]
                if any(st.op != "+" or not isinstance(st.target, s.Name) or st.target.ident in decls for st in sums):
                    continue  # only sums carried from turn to turn
                if not _strided(body, i) or _strided(body, j):
                    continue
                if any(s.Name(x) in _nodes(st) for st in block[k + 1 :] for x in (i, j)):
                    continue
                ends = (_braced(lines, li.line), _braced(lines, lo.line))
                if None in ends or not all(_alone(lines, st) for st in (block[k - 1], lo.body[0], istep, ostep)):
                    continue
                if (
                    _code(lines[lo.line - 1]) != f"while ({lo.cond}) {{"
                    or _code(lines[li.line - 1]) != f"while ({li.cond}) {{"
                ):
                    continue
                oi, ii = block[k - 1], lo.body[0]
                assert isinstance(oi, s.VarDecl) and isinstance(ii, s.VarDecl)

                def at(line: int, text: str) -> list[str]:
                    return [_indent(lines[line - 1]) + text]

                changes = {
                    oi.line: at(oi.line, str(ii)),
                    lo.line: at(lo.line, f"while ({li.cond}) {{"),
                    ii.line: at(ii.line, str(oi)),
                    li.line: at(li.line, f"while ({lo.cond}) {{"),
                    istep.line: at(istep.line, str(ostep)),
                    ostep.line: at(ostep.line, str(istep)),
                }
                text = _edit(lines, changes, {})
                floats = any(isinstance(st.target, s.Name) and kinds.get(st.target.ident) in FLOATS for st in sums)
                title = (
                    f"échanger les boucles lignes {lo.line} et {li.line} : la boucle intérieure "
                    f"parcourt une ligne (sur {j}) au lieu d'une colonne (sur {i})"
                )
                yield Rewrite("échange", title, f.name, text, rounding=floats, compared=li.line)


def _extents(f: s.Function) -> tuple[dict[str, s.Expr], set[str]] | None:
    """How many elements each pointer parameter is touched over, as an expression of the
    parameters (`n`, `n + 1`, `3`), and the bounds of do-while loops (run once even at 0);
    None if one access is beyond that (an index computed, a counter not bounded by a parameter)."""
    params = {p.name for p in f.params}
    pointers = {p.name for p in f.params if p.kind.startswith("ptr")}
    counters: dict[str, str] = {}
    once: set[str] = set()
    for block in _blocks(f.body):
        for k in range(len(block)):
            found = _counter_loop(block, k, (s.While, s.Loop))
            if found is None:
                continue
            i, n, _ = found
            if not isinstance(n, s.Name) or n.ident not in params or i in counters:
                return None
            counters[i] = n.ident
            if isinstance(block[k], s.Loop):
                once.add(n.ident)
    written = effects.written(f.body)
    if written is None or any(c in written for c in counters.values()):
        return None
    reach: dict[str, tuple[str | None, int]] = {}  # pointer -> (bound or None, constant)
    for node in _nodes(f.body):
        if isinstance(node, s.Name) and node.ident in pointers:
            return None  # the pointer itself used (passed on, compared): its reach unknown
        if not isinstance(node, s.Index) or node.base not in pointers:
            continue
        index = node.index
        bound: str | None
        if isinstance(index, s.Imm):
            bound, extra = None, index.value + 1
        elif isinstance(index, s.Name) and index.ident in counters:
            bound, extra = counters[index.ident], 0
        elif (
            isinstance(index, s.BinOp)
            and index.op == "+"
            and isinstance(index.lhs, s.Name)
            and index.lhs.ident in counters
            and isinstance(index.rhs, s.Imm)
        ):
            bound, extra = counters[index.lhs.ident], index.rhs.value
        else:
            return None
        old = reach.get(node.base)
        if old is not None and old[0] is not None and bound is not None and old[0] != bound:
            return None
        if old is not None:
            bound, extra = bound or old[0], max(extra, old[1])
        reach[node.base] = (bound, extra)
    out: dict[str, s.Expr] = {}
    for name, (bound, extra) in reach.items():
        if bound is None:
            out[name] = s.Imm(extra)
        else:
            out[name] = s.Name(bound) if extra == 0 else s.BinOp("+", s.Name(bound), s.Imm(extra))
    return out, once


def _fn_line(lines: list[str], f: s.Function) -> int | None:
    """The line of `fn name(... {`, from f.line (its first decorator) on; None if the header
    takes more than one line."""
    for k in range(f.line, min(f.line + 8, len(lines)) + 1):
        code = _code(lines[k - 1])
        if code.startswith(f"fn {f.name}("):
            return k if code.endswith("{") else None
    return None


def versions(module: s.Module, lines: list[str], path: Path) -> Iterator[Rewrite]:
    """Loop versioning (LLVM's): what `noalias` would let through, without the hypothesis. A
    copy of the function with the noalias and what it unlocks (`f_apart`), called when a test
    at run time finds the buffers apart (`&out[n] <= k || &k[3] <= out`, each pointer against
    the others, over the elements the loops touch); the original body otherwise. One test per
    call; the gain is the copy's loop."""
    for rw in noaliases(module, lines, path):
        f = next((g for g in _own_functions(module) if g.name == rw.function), None)
        if f is None or not f.body or not _alone(lines, f.body[0]):
            continue
        header = _fn_line(lines, f)
        if header is None:
            continue
        reach = _extents(f)
        if reach is None:
            continue
        extents, once = reach
        target = rw.title.split(" noalias", 1)[0]
        if target not in extents or len(extents) < 2:
            continue
        name = f"{f.name}_apart"
        if name in {g.name for g in module.functions}:
            continue
        other = parser.parse(rw.text, expand=False, base=path.parent)
        g = next(g for g in _own_functions(other) if g.name == f.name)
        new_lines = rw.text.split("\n")
        new_header = _fn_line(new_lines, g)
        if new_header is None:
            continue
        end = _braced(new_lines, new_header)
        old_end = _braced(lines, header)
        if end is None or old_end is None:
            continue
        copy = new_lines[new_header - 1 : end]
        copy[0] = copy[0].replace(f"fn {f.name}(", f"fn {name}(", 1)
        tests = [
            f"&{target}[{extents[target]}] <= {q} || &{q}[{extents[q]}] <= {target}"
            for q in sorted(extents)
            if q != target
        ]
        guard = " && ".join(f"({c})" if len(tests) > 1 else c for c in tests)
        if once:
            guard = " && ".join([*(f"{n} > 0" for n in sorted(once)), f"({guard})" if len(tests) == 1 else guard])
        pad = _indent(lines[f.body[0].line - 1])
        args = ", ".join(p.name for p in f.params)
        call = [f"{pad}return {name}({args})"] if f.ret else [f"{pad}{name}({args})", f"{pad}return"]
        head = [f"{pad}if ({guard}) {{", *("    " + c for c in call), f"{pad}}}"]
        changes = {
            header: [lines[header - 1], *head],
            old_end: [lines[old_end - 1], "", *copy],
        }
        text = _edit(lines, changes, {})
        shift = len(head)
        start = old_end + shift + 2  # the copy's first line
        moved = {}
        for loop in (x for x in _nodes(f.body) if isinstance(x, (s.While, s.Loop))):
            moved[loop.line] = rw.new_line(loop.line) - new_header + start
        extra = rw.assumption.split(", ", 1)[1] if rw.assumption and ", " in rw.assumption else None
        what = rw.title.split(" noalias, puis : ", 1)[1]
        title = f"{name} : {what}, appelée si {target} ne chevauche pas {', '.join(sorted(set(extents) - {target}))}"
        yield Rewrite(
            "version", title, f.name, text, [header + 1] * shift + [old_end + 1] * (len(copy) + 1),
            moved=moved, assumption=extra, copy=name,
        )  # fmt: skip


INVERSE = {">": "<=", "<=": ">", "<": ">=", ">=": "<", "==": "!=", "!=": "=="}
SEARCH_KINDS = {"f32", "f64", "i32", "u32", "u8", "i8"}


def _search_key(cond: object, i: str, kinds: dict[str, str]) -> tuple[str, str, str] | None:
    """`a[i] OP x` (x a variable of a's element type, or b[i]) that @vectorize accepts: (a, OP,
    the key as written); None otherwise."""
    if not (isinstance(cond, s.Cond) and not cond.signed):
        return None
    lhs, rhs = cond.lhs, cond.rhs
    if not (isinstance(lhs, s.Index) and lhs.index == s.Name(i) and lhs.field is None):
        return None
    elem = kinds.get(lhs.base, "").removeprefix("ptr<").removesuffix(">")
    if elem not in SEARCH_KINDS or (elem not in FLOATS and cond.op not in ("==", "!=")):
        return None
    if isinstance(rhs, s.Name) and kinds.get(rhs.ident) == elem:
        return lhs.base, cond.op, rhs.ident
    same = isinstance(rhs, s.Index) and kinds.get(rhs.base) == kinds.get(lhs.base)
    if same and isinstance(rhs, s.Index) and rhs.index == s.Name(i) and rhs.field is None:
        return lhs.base, cond.op, str(rhs)
    return None


def searches(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """A search written by hand: `while (i < n && a[i] OP x) { i += 1 }` without @vectorize, or
    `while (i < n) { if (a[i] OP x) { break } i += 1 }`: `@vectorize while (i < n && a[i] OP' x)`,
    a vector of elements per test (vcmpps / vpcmpeq + vmovmskps + tzcnt), the last ones by the
    scalar loop: nothing read after n. From the break form on floats, a NaN now stops the search
    (the opposite comparison is not its negation): a hypothesis."""
    for f in _own_functions(module):
        kinds = _kinds(f)
        for block in _blocks(f.body):
            for loop in block:
                if not isinstance(loop, s.While) or loop.vectorize or loop.threaded:
                    continue
                cond, body = loop.cond, loop.body
                if isinstance(cond, s.BoolOp) and cond.op == "&&" and len(body) == 1:
                    head, test, step = cond.lhs, cond.rhs, body[0]
                    form = "while"
                elif isinstance(cond, s.Cond) and len(body) == 2 and isinstance(body[0], s.If):
                    exit_ = body[0]
                    if len(exit_.then) != 1 or not isinstance(exit_.then[0], s.Break) or exit_.orelse or exit_.cold:
                        continue
                    head, test, step = cond, exit_.cond, body[1]
                    form = "break"
                else:
                    continue
                if not (isinstance(head, s.Cond) and isinstance(head.lhs, s.Name) and head.op == "<"):
                    continue
                i = head.lhs.ident
                if kinds.get(i) != "u64" or step != s.Assign(s.Name(i), "+", s.Imm(1), step.line):
                    continue
                key = _search_key(test, i, kinds)
                if key is None:
                    continue
                a, op, x = key
                if form == "break":
                    op = INVERSE[op]
                end = _braced(lines, loop.line)
                if end is None or not _code(lines[loop.line - 1]).startswith("while ("):
                    continue
                top = loop.line
                while top > 1 and lines[top - 2].lstrip().startswith("@"):
                    top -= 1  # its @expect lines: @vectorize goes before them
                pad = _indent(lines[loop.line - 1])
                if form == "while":
                    changes = {top: [f"{pad}@vectorize", lines[top - 1]]}
                    inserted = [top]
                    removed: list[int] = []
                else:
                    changes = {
                        loop.line: [f"{pad}@vectorize", f"{pad}while ({head} && {a}[{i}] {op} {x}) {{"],
                        **{k: [] for k in range(loop.line + 1, end)},
                    }
                    changes[end - 1] = [f"{pad}    {i} += 1"]
                    inserted = [loop.line]
                    removed = [loop.line + 2] * (end - loop.line - 2)
                elem = kinds.get(a, "").removeprefix("ptr<").removesuffix(">")
                lanes = {"f32": 8, "f64": 4, "i32": 8, "u32": 8, "u8": 32, "i8": 32}[elem]
                text = _edit(lines, changes, {})
                title = f"la recherche ligne {loop.line} en @vectorize while : {lanes} éléments {elem} par test"
                hypothesis = (
                    f"aucun NaN dans {a} (la recherche vectorisée s'arrête sur un NaN)"
                    if form == "break" and elem in FLOATS
                    else None
                )
                yield Rewrite(
                    "vectorisation", title, f.name, text, inserted, removed=removed, assumption=hypothesis,
                )  # fmt: skip


def fissions(module: s.Module, lines: list[str], original: Compiled) -> Iterator[Rewrite]:
    """A loop that spills (stack slots read or written each turn) and whose body splits into
    independent groups: statements sharing no variable written in the loop, and no array that
    one of them writes. Two loops over 0..n, the counter set back to 0 between them: each holds
    fewer values at once, in registers. The opposite of the fusion; legal for the same reason
    (everything at [i], nothing carried from one group to the other)."""
    spilled = {
        (fn.name, loop.line)
        for fn in original.program.functions
        for loop in fn.loops()
        if loop.is_innermost and spill_accesses(loop) > 0
    }
    for f in _own_functions(module):
        for block in _blocks(f.body):
            for k in range(len(block)):
                found = _counter_loop(block, k)
                if found is None or (f.name, block[k].line) not in spilled:
                    continue
                i, _, step = found
                loop = block[k]
                assert isinstance(loop, s.While)
                body = loop.body[:-1]
                if len(body) < 2 or not _same_index(body, i) or not all(_alone(lines, st) for st in loop.body):
                    continue
                end = _braced(lines, loop.line)
                if end is None or end != step.line + 1 or _code(lines[loop.line - 1]) != f"while ({loop.cond}) {{":
                    continue
                written = effects.written(loop) or set()
                stored = {st.target.base for st in body if isinstance(st, s.Assign) and isinstance(st.target, s.Index)}

                def links(st: s.Stmt, written: set[str] = written, stored: set[str] = stored, i: str = i) -> set[str]:
                    names = {x.ident for x in _nodes(st) if isinstance(x, s.Name)} - {i}
                    if isinstance(st, s.VarDecl):
                        names.add(st.name)
                    arrays = {x.base for x in _nodes(st) if isinstance(x, s.Index)}
                    if isinstance(st, s.Assign) and isinstance(st.target, s.Index):
                        arrays.add(st.target.base)
                    return (names & written) | {f"[]{a}" for a in arrays & stored}

                group = list(range(len(body)))  # union-find over the statements

                def root(x: int, group: list[int] = group) -> int:
                    while group[x] != x:
                        x = group[x]
                    return x

                seen: dict[str, int] = {}
                for j, st in enumerate(body):
                    for key in links(st):
                        if key in seen:
                            group[root(j)] = root(seen[key])
                        else:
                            seen[key] = j
                roots = list(dict.fromkeys(root(j) for j in range(len(body))))
                if len(roots) < 2:
                    continue
                first: set[int] = set()
                for r in roots:  # whole groups, in order, up to half of the statements
                    if first and len([j for j in range(len(body)) if root(j) in first]) >= len(body) / 2:
                        break
                    first.add(r)
                one = [st for j, st in enumerate(body) if root(j) in first]
                two = [st for j, st in enumerate(body) if root(j) not in first]
                pad = _indent(lines[loop.line - 1])
                head, tail, close = lines[loop.line - 1], lines[step.line - 1], lines[end - 1]
                new = [
                    head, *(lines[st.line - 1] for st in one), tail, close,
                    f"{pad}{i} = 0",
                    head, *(lines[st.line - 1] for st in two), tail, close,
                ]  # fmt: skip
                changes = {loop.line: new, **{x: [] for x in range(loop.line + 1, end + 1)}}
                text = _edit(lines, changes, {})
                second = loop.line + len(one) + 4
                title = (
                    f"couper la boucle ligne {loop.line} en deux ({len(one)} et {len(two)} instruction(s)) : "
                    f"elle déborde des registres"
                )
                yield Rewrite(
                    "fission", title, f.name, text, [loop.line + 1] * 4, moved={loop.line: loop.line},
                    split=(loop.line, second),
                )  # fmt: skip


def vectorizations(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """A while over float arrays whose body only writes elements at [i] (`out[i] = a[i] * k +
    b[i]`) from elements at [i]: `for i in 0..n`, which the language generates vectorized (8 f32
    or 4 f64 per turn). The language never vectorizes behind your back; this says where it
    could. Arrays that may overlap shifted (out = a + 1) would give another result: then a
    hypothesis, unless alias.py proves them apart."""
    for f in _own_functions(module):
        kinds = _kinds(f)
        for block in _blocks(f.body):
            for k, loop in enumerate(block):
                if not isinstance(loop, s.While) or k == 0 or len(loop.body) < 2:
                    continue
                first, step = block[k - 1], loop.body[-1]
                if not (isinstance(first, s.VarDecl) and first.init == s.Imm(0) and first.kind == "u64"):
                    continue
                i = first.name
                if step != s.Assign(s.Name(i), "+", s.Imm(1), step.line):
                    continue
                cond = loop.cond
                if not (isinstance(cond, s.Cond) and cond.lhs == s.Name(i) and cond.op == "<"):
                    continue
                if not isinstance(cond.rhs, s.Name) or any(s.Name(i) in _nodes(st) for st in block[k + 1 :]):
                    continue
                written = _assigned(loop) or set()
                stores, reads, elem = [], set(), None
                for st in loop.body[:-1]:
                    if not (isinstance(st, s.Assign) and st.op == "" and isinstance(st.target, s.Index)):
                        break
                    tgt = st.target
                    kind = kinds.get(tgt.base, "")
                    if tgt.index != s.Name(i) or tgt.field is not None or kind not in ("ptr<f32>", "ptr<f64>"):
                        break
                    elem = elem or kind[4:-1]
                    found = _lanewise(st.value, i, elem, kinds, written) if kind[4:-1] == elem else None
                    if found is None or not _alone(lines, st):
                        break
                    stores.append(tgt.base)
                    reads |= found
                else:
                    if not stores or _code(lines[loop.line - 1]) != f"while ({cond}) {{":
                        continue
                    hypotheses = []
                    for out in dict.fromkeys(stores):
                        for other in sorted((reads | set(stores)) - {out}):
                            answer = alias.may_alias(f, module, out, other)
                            if answer.may:
                                hypotheses.append(f"{out} et {other} ne se chevauchent pas décalés")
                    pad = _indent(lines[loop.line - 1])
                    changes = {first.line: [], loop.line: [f"{pad}for {i} in 0..{cond.rhs} {{"], step.line: []}
                    if not _alone(lines, first):
                        continue
                    text = _edit(lines, changes, {})
                    lanes = 8 if elem == "f32" else 4
                    title = (
                        f"la boucle ligne {loop.line} en for {i} in 0..{cond.rhs} : vectorisée, "
                        f"{lanes} éléments par tour"
                    )
                    yield Rewrite(
                        "vectorisation", title, f.name, text, removed=[first.line + 1, step.line + 1],
                        assumption=", ".join(dict.fromkeys(hypotheses)) or None,
                    )  # fmt: skip


def _idiom(st: s.Stmt, i: str, kinds: dict[str, str]) -> tuple[str, str, str, str] | None:
    """The one statement of a loop over a[i], a reduction written by hand: (form, array, the
    variable it updates, the filter or the min/max). count: `if (a[i] > c) { k += 1 }`;
    sum: `s += a[i]`; max / min: `m = max(m, a[i])`."""

    def element(e: object, ints: tuple[str, ...] = ()) -> str | None:
        """An element a[i] of a float array (or of one of these integer types)."""
        if isinstance(e, s.Index) and e.index == s.Name(i) and e.field is None:
            kind = kinds.get(e.base, "")
            if kind in ("ptr<f32>", "ptr<f64>", *(f"ptr<{k}>" for k in ints)):
                return e.base
        return None

    match st:
        case s.If(
            cond=s.Cond(lhs=lhs, op=op, rhs=rhs), then=(s.Assign(target=s.Name(k), op="+", value=s.Imm(1)),), orelse=()
        ):
            a = element(lhs, ("u64", "i64", "u32", "i32"))  # integers: vpcmpgtq / vpcmpgtd (comptime._int_count)
            if a is None or op not in ("<", "<=", ">", ">=") or s.Name(i) in _nodes(rhs) or isinstance(rhs, s.Index):
                return None
            if not (isinstance(rhs, (s.Imm, s.FloatLit)) or (isinstance(rhs, s.Name) and rhs.ident != k)):
                return None
            return "count", a, k, f"x {op} {rhs}"
        case s.Assign(target=s.Name(v), op="+", value=value) if (a := element(value, ("u64", "i64"))) is not None:
            return "sum", a, v, ""  # u64 / i64: in i64x4 lanes (vpaddq)
        case s.Assign(target=s.Name(v), op="+", value=value) if (
            kinds.get(v) in ("u64", "i64") and (a := element(value, ("u32", "i32"))) is not None
        ):
            return "sum", a, v, ""  # u32 / i32 into 64 bits: widened in i64x4 lanes (comptime._int32_sum)
        case s.Assign(target=s.Name(v), op="", value=s.BinOp(op=("max" | "min") as op, lhs=s.Name(w), rhs=value)) if (
            w == v and (a := element(value, ("u64", "i64", "u32", "i32"))) is not None
        ):
            return op, a, v, ""  # integers: compare and blend in lanes (comptime._int_extreme)
    return None


def idioms(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """A loop over an array written by hand that one of the language's reductions does: count
    (`if (a[i] > c) { k += 1 }`), sum (`s += a[i]`), max / min (`m = max(m, a[i])`). The
    reduction is generated vectorized (8 f32 or 4 f64 per turn, masks for a filter; integers:
    4 u64 / i64 or 8 u32 / i32 in integer lanes, a sum of u64 / i64 only), on a slice
    `slice(a, n)`. A float sum adds in another order: the rounding changes (a hypothesis)."""
    for f in _own_functions(module):
        kinds = _kinds(f)
        for block in _blocks(f.body):
            for k, loop in enumerate(block):
                if not isinstance(loop, s.While) or k == 0 or len(loop.body) != 2:
                    continue
                first = block[k - 1]
                step = loop.body[-1]
                if not (isinstance(first, s.VarDecl) and first.init == s.Imm(0) and first.kind == "u64"):
                    continue
                i = first.name
                if step != s.Assign(s.Name(i), "+", s.Imm(1), step.line):
                    continue
                cond = loop.cond
                if not (
                    isinstance(cond, s.Cond)
                    and cond.lhs == s.Name(i)
                    and cond.op == "<"
                    and isinstance(cond.rhs, s.Name)
                ):
                    continue
                n = cond.rhs.ident
                found = _idiom(loop.body[0], i, kinds)
                if found is None:
                    continue
                form, a, v, extra = found
                elem = kinds[a][4:-1]
                widened = form == "sum" and elem in ("u32", "i32") and kinds.get(v) in ("u64", "i64")
                if form != "count" and kinds.get(v) != elem and not widened:
                    continue
                if any(s.Name(i) in _nodes(st) for st in block[k + 1 :]):
                    continue  # i read after the loop
                end = _braced(lines, loop.line)
                if end is None or _code(lines[loop.line - 1]) != f"while ({cond}) {{":
                    continue
                taken: set[str] = set()
                xs, r = _fresh(f, "xs", taken), _fresh(f, form, taken)
                pad = _indent(lines[loop.line - 1])
                kind = "u64" if form == "count" else kinds[v] if widened else elem
                zero = "0" if form == "count" or elem not in ("f32", "f64") else "0.0"
                call = {
                    "count": f"count(x in {xs} if {extra})",
                    "sum": f"sum(x in {xs}) x",
                    "max": f"max(x in {xs}) x",
                    "min": f"min(x in {xs}) x",
                }[form]
                join = f"{v} += {r}" if form in ("count", "sum") else f"{v} = {form}({v}, {r})"
                new = [
                    f"var {xs}: slice<{elem}> = slice({a}, {n})",
                    f"var {r}: {kind} = {zero}",
                    f"{r} = {call}",
                    join,
                ]
                out = [*lines[: loop.line - 1], *(pad + x for x in new), *lines[end:]]
                text = "\n".join(out) + "\n"
                grown = len(new) - (end - loop.line + 1)
                inserted = [loop.line + 1] * grown if grown > 0 else []
                removed = [end + 1] * -grown if grown < 0 else []
                lanes = 8 if elem in ("f32", "u32", "i32") else 4
                checked = any(isinstance(n, s.OverflowMode) and n.mode == "check" for n in _nodes(f.body))
                one_by_one = checked and form == "sum" and elem in ("u64", "i64")  # comptime._checked_sum
                speed = "chaque addition vérifiée" if one_by_one else f"{lanes} éléments par tour"
                title = f"la boucle ligne {loop.line} est un {form} : {call}, {speed}"
                yield Rewrite(
                    "idiome", title, f.name, text, inserted, removed=removed,
                    rounding=form == "sum" and elem in ("f32", "f64"),
                    moved={loop.line: loop.line + 2},
                )  # fmt: skip


def _bit_count(loop: s.While, kinds: dict[str, str]) -> tuple[str, str] | None:
    """`while (x != 0)` that counts the bits of x into c, x unsigned: (x, c). Two statements, in
    either order: `c += x & 1` and `x >>= 1` (bit by bit), or `x &= x - 1` and `c += 1`
    (Kernighan: one turn per bit set)."""
    cond = loop.cond
    if not (isinstance(cond, s.Cond) and cond.op == "!=" and cond.rhs == s.Imm(0) and isinstance(cond.lhs, s.Name)):
        return None
    x = cond.lhs.ident
    if kinds.get(x) not in ("u32", "u64") or len(loop.body) != 2:
        return None
    one, xx = s.Imm(1), s.Name(x)
    count: str | None = None
    steps = 0
    for st in loop.body:
        match st:
            case s.Assign(target=s.Name(c), op="+", value=s.BinOp("&", a, b)) if c != x and {a, b} == {xx, one}:
                count, steps = c, steps | 1
            case s.Assign(target=s.Name(v), op=">>", value=s.Imm(1)) if v == x:
                steps |= 2
            case s.Assign(target=s.Name(v), op="&", value=s.BinOp("-", s.Name(w), s.Imm(1))) if v == w == x:
                steps |= 4
            case s.Assign(target=s.Name(c), op="+", value=s.Imm(1)) if c != x:
                count, steps = c, steps | 8
            case _:
                return None
    if count is None or steps not in (1 | 2, 4 | 8):
        return None
    if not (kinds.get(count) in ("u64", "i64") or kinds.get(count) == kinds[x]):
        return None  # popcount(x) gives x's width: a narrower counter would need a conversion
    return x, count


def bit_counts(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """A loop that counts the bits of an integer by hand becomes `c += popcount(x)`: one popcnt
    (x86), or cnt + addv (aarch64), instead of a turn per bit and a branch that mispredicts when
    the number of bits varies. x is 0 after the loop: `x = 0` follows when it is read again."""
    for f in _own_functions(module):
        kinds = _kinds(f)
        for block in _blocks(f.body):
            for k, loop in enumerate(block):
                if not isinstance(loop, s.While) or (found := _bit_count(loop, kinds)) is None:
                    continue
                x, c = found
                end = _braced(lines, loop.line)
                if end is None or _code(lines[loop.line - 1]) != f"while ({loop.cond}) {{":
                    continue
                declared_here = any(isinstance(st, s.VarDecl) and st.name == x for st in block[:k])
                read_after = any(s.Name(x) in _nodes(st) for st in block[k + 1 :])
                pad = _indent(lines[loop.line - 1])
                new = [f"{pad}{c} += popcount({x})"]
                if read_after or not declared_here:
                    new.append(f"{pad}{x} = 0")  # what the loop left in it
                text = _edit(lines, {loop.line: new} | {j: [] for j in range(loop.line + 1, end + 1)}, {})
                gone = end - loop.line + 1 - len(new)
                title = f"la boucle ligne {loop.line} compte les bits de {x} : {c} += popcount({x})"
                yield Rewrite("idiome", title, f.name, text, removed=[end + 1] * gone)


COPIES = {  # std.mem: element -> the call (b, a, n), the element's size; f32: std.vec has a copy_f32 already
    "u8": ("copy_u8", "copy_u8({b}, {a}, {n})", 1),
    "u64": ("copy_u64", "copy_u64({b}, {a}, {n})", 8),
    "f32": ("copy_u8", "copy_u8(ptr<u8>({b}), ptr<u8>({a}), {n} << 2)", 4),
}


def copies(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """`while (i < n) { b[i] = a[i] ; i += 1 }` (i from 0, not read after) becomes
    `copy_u64(b, a, n)` from std.mem: 32 bytes per vector (ymm on x86, two q registers on
    aarch64) instead of one element per turn. Like memcpy, the two blocks must not overlap: the
    same base or `@data(b = a)` (alias.py: certain) and nothing is proposed; when they may (two
    parameters), it is a hypothesis; when they cannot, it is safe. `import std.mem` is added."""
    defined = {f.name for f in module.functions if f.module is None}
    imported = any(name == "std.mem" for name, _, _ in module.imports)
    shared = {g.name: (f"[{g.kind}; {g.count}]" if g.count is not None else g.kind) for g in module.globals}
    for f in _own_functions(module):
        kinds = shared | _kinds(f)
        for block in _blocks(f.body):
            for k, loop in enumerate(block):
                if not isinstance(loop, s.While) or k == 0 or len(loop.body) != 2:
                    continue
                first, (st, step) = block[k - 1], loop.body
                if not (isinstance(first, s.VarDecl) and first.init == s.Imm(0) and first.kind == "u64"):
                    continue
                i = first.name
                cond = loop.cond
                if step != s.Assign(s.Name(i), "+", s.Imm(1), step.line) or not (
                    isinstance(cond, s.Cond) and cond.lhs == s.Name(i) and cond.op == "<"
                ):
                    continue
                if not (isinstance(cond.rhs, (s.Name, s.Imm)) and isinstance(st, s.Assign) and not st.op):
                    continue
                dst, src = st.target, st.value
                if not (isinstance(dst, s.Index) and isinstance(src, s.Index)):
                    continue
                if dst.index != s.Name(i) or src.index != s.Name(i) or dst.field or src.field:
                    continue
                elem = _elem_kind(kinds.get(dst.base, ""))
                if elem not in COPIES or _elem_kind(kinds.get(src.base, "")) != elem or dst.base == src.base:
                    continue
                name, form, size = COPIES[elem]
                if name in defined or any(s.Name(i) in _nodes(other) for other in block[k + 1 :]):
                    continue  # a function of that name already; i read after the loop
                answer = alias.may_alias(f, module, dst.base, src.base)
                if answer.kind == alias.CERTAIN:
                    continue  # they overlap: memcpy's order is not the loop's
                end = _braced(lines, loop.line)
                if end is None or _code(lines[loop.line - 1]) != f"while ({cond}) {{":
                    continue
                call = form.format(b=dst.base, a=src.base, n=cond.rhs)
                changes = {loop.line: [f"{_indent(lines[loop.line - 1])}{call}"]}
                changes |= {j: [] for j in range(loop.line + 1, end + 1)}
                added: dict[int, list[str]] = {}
                if not imported:  # before the first import, or after the target / uarch lines, or on top
                    heads = [
                        n for n, line in enumerate(lines, start=1) if re.match(r"(import|target|uarch)\b", _code(line))
                    ]
                    imports = [n for n in heads if _code(lines[n - 1]).startswith("import")]
                    at = imports[0] if imports else (heads[-1] + 1 if heads else 1)
                    added = {at: ["import std.mem"]}
                title = f"la boucle ligne {loop.line} copie {dst.base} ← {src.base} : {call} (std.mem, par vecteurs)"
                apart = f"{dst.base} et {src.base} ne se chevauchent pas"
                assumption = None if answer.kind == alias.NON else apart
                yield Rewrite(
                    "idiome", title, f.name, _edit(lines, changes, added), list(added),
                    removed=[end + 1] * (end - loop.line), compared=loop.line, callee=("copy_u8", size),
                    assumption=assumption,
                )  # fmt: skip


RARE = 0.05  # an if true at most once in 20 turns: its block is the cold path


def cold_paths(module: s.Module, lines: list[str], original: Compiled) -> Iterator[Rewrite]:
    """An if in a loop whose block the @data rarely run (the simulator's count: at most once in
    20 turns), more than one statement or a call: `@cold` before it. The block moves after the
    function, the loop runs straight through (a not-taken jump), its registers are not kept for
    the rare call. Like C++'s [[unlikely]] or Rust's #[cold], said from the measured share."""
    for f in _own_functions(module):
        for loop in _loops(f.body):
            inner = {id(n) for other in _loops(loop.body) for n in _nodes(other)}
            for st in _nodes(loop.body):
                if not isinstance(st, s.If) or id(st) in inner or st.cold or st.orelse or st.expects:
                    continue
                if st.profile is not None or (f.name, st.line) not in original.taken:
                    continue
                share = original.taken[(f.name, st.line)]
                calls = any(isinstance(n, (s.FnCall, s.CallStmt)) for n in _nodes(st.then))
                if share > RARE or (len(st.then) < 2 and not calls):
                    continue
                code = _code(lines[st.line - 1]) if 0 < st.line <= len(lines) else ""
                above = _code(lines[st.line - 2]) if st.line > 1 else ""
                if not code.startswith("if (") or above.startswith("@"):
                    continue
                text = _edit(lines, {}, {st.line: [_indent(lines[st.line - 1]) + "@cold"]})
                title = f"@cold sur le if ligne {st.line} : vrai {share:.1%} des tours sur les @data"
                yield Rewrite("froid", title, f.name, text, [st.line])


MISSED = 0.02  # mispredicts per iteration from which a branch costs more than a cmov's latency


def _select(st: s.If, kinds: dict[str, str]) -> s.Assign | None:
    """`if (x > m) { m = x }` -> `m = max(m, x)`; `if (x > lim) { x = lim }` -> `x = min(x, lim)`.
    The other value a name or a constant: computed every turn now, it must not trap."""
    if st.orelse or st.expects or st.cold or len(st.then) != 1 or not isinstance(st.cond, s.Cond):
        return None
    (a,) = st.then
    if not (isinstance(a, s.Assign) and a.op == "" and isinstance(a.target, s.Name)):
        return None
    v, e, c = a.target, a.value, st.cond
    kind = kinds.get(v.ident)
    if kind not in INTEGER_KINDS or not isinstance(e, (s.Name, s.Imm)):
        return None
    if isinstance(e, s.Name) and kinds.get(e.ident) != kind:
        return None
    if c.lhs == e and c.rhs == v:  # x > m: m grows to x
        op = {">": "max", ">=": "max", "<": "min", "<=": "min"}.get(c.op)
    elif c.lhs == v and c.rhs == e:  # m > lim: m falls to lim
        op = {">": "min", ">=": "min", "<": "max", "<=": "max"}.get(c.op)
    else:
        return None
    return None if op is None else s.Assign(v, "", s.BinOp(op, v, e), st.line)


def _checked_lines(fn: object) -> set[int]:
    """Lines of a function whose integer + - * jumps to the overflow trap (@overflow(check))."""
    out: set[int] = set()
    for i in fn.code()[0]:  # type: ignore[attr-defined]
        if i.operands and isinstance(i.operands[0], LabelOp) and i.operands[0].label.endswith("_overflow"):
            out.add(i.line)
    return out


def ranges(module: s.Module, lines: list[str], original: Compiled) -> Iterator[Rewrite]:
    """Under @overflow(check), a loop counter `i += 1` checked although it cannot overflow: in
    `while (i < n) { ... i += 1 }` (or do-while), i starting at 0, written by that step only,
    n of i's type and unchanged by the loop, i < n holds before the step, so i + 1 <= n fits.
    The step in `overflow(wrap) { i += 1 }`: one jump less per turn, proved, not assumed."""
    checked = {fn.name: _checked_lines(fn) for fn in original.program.functions}
    for f in _own_functions(module):
        lines_checked = checked.get(f.name, set())
        if not lines_checked:
            continue
        kinds = _kinds(f)
        for block in _blocks(f.body):
            for k in range(len(block)):
                found = _counter_loop(block, k, (s.While, s.Loop))
                if found is None:
                    continue
                i, n, step = found
                loop = block[k]
                assert isinstance(loop, (s.While, s.Loop))
                cond = loop.cond
                assert isinstance(cond, s.Cond)
                if step.line not in lines_checked or not _alone(lines, step):
                    continue
                kind = kinds.get(i)
                if kind not in ("u64", "i64", "u32", "i32") or cond.signed != kind.startswith("i"):
                    continue
                if isinstance(n, s.Name):
                    if kinds.get(n.ident) != kind:
                        continue  # a wider bound: i < n does not keep i + 1 within i's type
                    bound = n.ident
                elif not isinstance(n, s.Imm):
                    continue
                else:
                    bound = str(n.value)
                body_writes = [
                    st for st in _nodes(loop.body)
                    if isinstance(st, (s.Assign, s.VarDecl))
                    and (st.name if isinstance(st, s.VarDecl) else getattr(st.target, "ident", None)) in (i, bound)
                ]  # fmt: skip
                if body_writes != [step]:
                    continue  # i written elsewhere, or the bound changes
                if any(isinstance(x, (s.Instr, s.FnCall)) for x in _nodes(loop.body)):
                    continue  # raw code or a call could write them through a register or a pointer
                if _code(lines[step.line - 1]) != f"{i} += 1":
                    continue
                pad = _indent(lines[step.line - 1])
                text = _edit(lines, {step.line: [f"{pad}overflow(wrap) {{ {i} += 1 }}"]}, {})
                title = f"{i} += 1 ligne {step.line} ne déborde pas ({i} < {bound} juste avant) : sans vérification"
                yield Rewrite("plage", title, f.name, text)


def range_checks(module: s.Module, lines: list[str], original: Compiled) -> Iterator[Rewrite]:
    """Under @overflow(check), an assignment whose + - * cannot leave its type, by the value
    ranges of intervals.py (constants, types, masks, conversions, the tests of if and of loops,
    the number of turns of a counted loop): a sum of bytes over a bounded loop, `i + 1` under
    `i < n - 1`, a step of 4 under `i + 4 <= n`, a product of masked values. The statement in
    `overflow(wrap) { }`: its checks go, proved. A parameter's @data value used as its upper
    bound when that is what proves it (a hypothesis: `n <= 4096`). The loop counters of
    `ranges` (#34) are left to it."""
    from cpu_lang import intervals  # noqa: PLC0415

    checked = {fn.name: _checked_lines(fn) for fn in original.program.functions}
    counters = {(r.function, line) for r in ranges(module, lines, original) for line in _changed(r.text, lines)}
    for f in _own_functions(module):
        lines_checked = checked.get(f.name, set())
        if not lines_checked:
            continue
        kinds = _kinds(f)
        data = {p: v for p, v in f.data if type_range_of(kinds.get(p)) and v >= 0}
        proofs: list[tuple[intervals.Ranges, dict[str, int] | None]] = [(intervals.Ranges(f, kinds), None)]
        if data:
            proofs.append((intervals.Ranges(f, kinds, data), data))
        for st in _nodes(f.body):
            if (
                not isinstance(st, (s.Assign, s.VarDecl))
                or st.line not in lines_checked
                or (f.name, st.line) in counters
            ):
                continue
            if isinstance(st, s.Assign) and not isinstance(st.target, s.Name):
                continue
            if not _alone(lines, st) or sum(1 for n in _nodes(f.body) if getattr(n, "line", None) == st.line) != 1:
                continue
            kind = st.kind if isinstance(st, s.VarDecl) else kinds.get(st.target.ident)  # type: ignore[union-attr]
            value = st.init if isinstance(st, s.VarDecl) else (
                st.value if not st.op else s.BinOp(st.op, st.target, st.value)
            )  # fmt: skip
            if value is None:
                continue
            for proof, assumed in proofs:  # noqa: B007  (assumed: the proof found, read after the loop)
                env = proof.ranges.get(id(st))
                if env is None or proof.modes.get(id(st)) != "check":
                    continue
                ops = list(proof.operations(value, env))
                if ops and all(r is not None and intervals.fits(r, kind) for _, r in ops):
                    break
            else:
                continue
            pad = _indent(lines[st.line - 1])
            code = _code(lines[st.line - 1])
            if isinstance(st, s.VarDecl):  # a declaration stays visible after the block
                new = [f"{pad}overflow(wrap) {{", f"{pad}    {code}", f"{pad}}}"]
            else:
                new = [f"{pad}overflow(wrap) {{ {code} }}"]
            text = _edit(lines, {st.line: new}, {})
            inserted = [st.line + 1] * (len(new) - 1)  # added after the line: before the next one
            widest = max((r for _, r in ops if r is not None), key=lambda r: r[1])
            title = f"ligne {st.line} : {code} reste dans {kind} (au plus {widest[1]}) : sans vérification"
            used = {n.ident for n in _nodes(f.body) if isinstance(n, s.Name)}
            hypothesis = None
            if assumed is not None:
                hypothesis = ", ".join(f"{p} <= {v}" for p, v in assumed.items() if p in used) + " (valeurs de @data)"
            yield Rewrite("plage", title, f.name, text, inserted, assumption=hypothesis)


def type_range_of(kind: str | None) -> bool:
    from cpu_lang import intervals  # noqa: PLC0415

    return intervals.type_range(kind) is not None


def _changed(text: str, lines: list[str]) -> set[int]:
    """Lines of `lines` a rewrite's text changes (same number of lines)."""
    new = text.splitlines()
    return {k + 1 for k, (a, b) in enumerate(zip(lines, new, strict=False)) if a != b}


FETCH_BLOCK = 32  # bytes the front-end fetches per cycle (Gracemont: 32-byte windows)


def alignments(module: s.Module, lines: list[str], original: Compiled) -> Iterator[Rewrite]:
    """`@align_loops(32)` on a function whose innermost loop, on its default 16-byte boundary,
    touches one 32-byte fetch block more than its size needs: each turn the front-end fetches
    a block for a few bytes. Aligned, the loop takes the fewest blocks."""
    if original.program.target == "aarch64":
        return
    by_name = {f.name: f for f in _own_functions(module)}
    for fn in original.program.functions:
        f = by_name.get(fn.name)
        if f is None or f.align_loops is not None or fn.loop_align >= FETCH_BLOCK:
            continue
        worst: tuple[int, int, int, int] | None = None  # (line, size, blocks, needed)
        for loop in fn.loops():
            if not loop.is_innermost:
                continue
            try:
                lay = layout.loop_layout(fn, loop)
            except layout.LayoutError:
                return
            if not lay.size:
                continue
            blocks = (lay.start + lay.size - 1) // FETCH_BLOCK - lay.start // FETCH_BLOCK + 1
            needed = -(-lay.size // FETCH_BLOCK)
            if blocks > needed and worst is None:
                worst = (loop.line, lay.size, blocks, needed)
        at = _fn_line(lines, f)
        if worst is None or at is None:
            continue
        line, size, blocks, needed = worst
        text = _edit(lines, {}, {at: [f"{_indent(lines[at - 1])}@align_loops(32)"]})
        title = (
            f"@align_loops(32) sur {f.name} : la boucle ligne {line} ({size} octets) touche {blocks} blocs "
            f"de 32 octets au lieu de {needed}"
        )
        yield Rewrite("alignement", title, f.name, text, [at])


def if_conversions(module: s.Module, lines: list[str], original: Compiled) -> Iterator[Rewrite]:
    """An if that only keeps the larger (or smaller) of two values, in a loop whose branches the
    simulated predictor misses on the @data: max / min instead, a cmp and a cmov, no branch.
    Not when the predictor guesses right: the cmov puts the compare on the dependency chain,
    a well-predicted branch does not (a running maximum: it rarely changes)."""
    for f in _own_functions(module):
        kinds = _kinds(f)
        for loop in _loops(f.body):
            missed = original.misses.get((f.name, loop.line), 0.0)
            if missed < MISSED:
                continue
            inner = {id(n) for other in _loops(loop.body) for n in _nodes(other)}
            for st in _nodes(loop.body):
                if not isinstance(st, s.If) or id(st) in inner:
                    continue
                new = _select(st, kinds)
                at = reprint.span(lines, st)
                if new is None or at is None:
                    continue
                out = reprint.replace(lines, at, (new,))
                if out is None:
                    continue
                text, inserted, removed = out
                title = (
                    f"{new} sans branchement (ligne {st.line}) : la boucle ligne {loop.line} "
                    f"rate {missed:.2f} prédiction(s) par tour"
                )
                yield Rewrite("sans branchement", title, f.name, text, inserted, removed=removed)


LEA_SCALES = (1, 2, 3, 4, 5, 8, 9)  # i * c the address or a lea computes for free


def _induction(loop: Looping) -> s.Assign | None:
    """The loop's counter step `i += step`, run once per turn: the last statement of its body,
    or a for's step. None when a continue could skip the body's end, or in a generated loop."""
    if isinstance(loop, s.Loop) and loop.latch:
        return None
    if any(isinstance(n, s.Continue) for n in _nodes(loop.body)):
        return None
    last = loop.step if isinstance(loop, s.For) else loop.body[-1] if loop.body else None
    if isinstance(last, s.Assign) and isinstance(last.target, s.Name) and last.op in ("+", "-"):
        return last
    return None


def _scaled(e: object, i: str, kinds: dict[str, str], written: set[str]) -> s.Expr | None:
    """The factor c of `i * c` (or `c * i`), c unchanged by the loop and not a lea scale."""
    if not (isinstance(e, s.BinOp) and e.op == "*"):
        return None
    for a, b in ((e.lhs, e.rhs), (e.rhs, e.lhs)):
        if a == s.Name(i) and _invariant(b, kinds, written) and not (isinstance(b, s.Imm) and b.value in LEA_SCALES):
            return b
    return None


def _replaced_test(
    f: s.Function,
    loop: Looping,
    lines: list[str],
    *,
    step: s.Assign,
    reduced: dict[int, object],
    changes: dict[int, list[str]],
    names: dict[s.Expr, str],
    products: dict[s.Expr, s.BinOp],
    kinds: dict[str, str],
    written: set[str],
) -> Rewrite | None:
    """LFTR: i read only by `while (i < n)` and its step once the products are reduced: the test
    on the reduced variable instead, `ix0 < end0` with end0 = n * c, and i's step gone. Equal
    when c > 0 and n * c does not wrap: the hypothesis (a constant c, the loop a plain while)."""
    if not isinstance(loop, s.While) or len(names) != 1 or step.op != "+" or step.value != s.Imm(1):
        return None
    ((c, name),) = names.items()
    cond, i = loop.cond, step.target.ident  # type: ignore[union-attr]
    if not (isinstance(c, s.Imm) and c.value > 0 and isinstance(cond, s.Cond) and cond.op == "<"):
        return None
    if cond.lhs != s.Name(i) or not _invariant(cond.rhs, kinds, written):
        return None
    if _code(lines[loop.line - 1]) != f"while ({cond}) {{":
        return None
    others = [st for st in _simple(loop.body) if st is not step and st.line not in reduced]
    if any(s.Name(i) in _nodes(st) for st in [*others, *reduced.values()]):
        return None  # i still read in the loop
    if any(isinstance(st, (s.If, s.Loop, s.While, s.For)) and s.Name(i) in _nodes(st) for st in loop.body):
        return None  # read in a condition, or an inner loop
    outside = [n for st in f.body if st is not loop for n in _nodes(st)]
    if s.Name(i) in outside:
        return None  # i read after the loop (or before it, in another way)
    bound = _fresh(f, "end", set(names.values()))
    pad = _indent(lines[loop.line - 1])
    kind = kinds[i]
    decls = [f"{pad}var {name}: {kind} = {products[c]}", f"{pad}var {bound}: {kind} = {cond.rhs} * {c}"]
    tested = dict(changes)
    tested[loop.line] = [f"{pad}while ({name} < {bound}) {{"]
    tested[step.line] = [_indent(lines[step.line - 1]) + f"{name} += {c}"]
    text = _edit(lines, tested, {loop.line: decls})
    title = f"{products[c]} : une addition par tour, et le test sur {name} (i disparaît, boucle ligne {loop.line})"
    return Rewrite(
        "réduction de force", title, f.name, text, [loop.line] * 2, assumption=f"{cond.rhs} * {c} ne déborde pas"
    )


def strength_reductions(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """`i * k` (or `a[16*i]`) in a loop whose counter steps `i += 1`: a multiplication each turn.
    A variable `ik = i * k` set before the loop and stepped by `k` with i does it with an add.
    Wrapping arithmetic: (i + 1) * k = i * k + k, modulo 2^64 too."""
    for f in _own_functions(module):
        if any(isinstance(n, s.OverflowMode) and n.mode == "check" for n in _nodes(f.body)):
            continue  # i * k checked would trap where ik += k does not, or the reverse
        if effects.of(f.body).addresses:
            continue
        kinds = _kinds(f)
        for loop in _loops(f.body):
            step = _induction(loop)
            written = _assigned(loop)
            if step is None or written is None:
                continue
            if not isinstance(loop, s.For) and not _alone(lines, step):
                continue
            end = reprint.span(lines, loop.body[-1]) if isinstance(loop, s.For) and loop.body else None
            if isinstance(loop, s.For) and end is None:
                continue  # where the body ends: the steps go there, before the for's own
            assert isinstance(step.target, s.Name)
            i = step.target.ident
            if kinds.get(i) not in CONSTANT_KINDS or not _invariant(step.value, kinds, written):
                continue
            if sum(1 for n in _nodes(loop) if isinstance(n, s.Assign) and n.target == s.Name(i)) != 1:
                continue  # i written elsewhere too
            body = loop.body
            products: dict[s.Expr, s.BinOp] = {}
            users: list[s.Assign | s.VarDecl] = []
            for st in _simple(body):
                if st is step or not _alone(lines, st):
                    continue
                mine = [n for n in _nodes(_value(st)) if isinstance(n, s.BinOp) and _scaled(n, i, kinds, written)]
                if isinstance(st, s.Assign) and isinstance(st.target, s.Index):
                    mine += [
                        n for n in _nodes(st.target.index) if isinstance(n, s.BinOp) and _scaled(n, i, kinds, written)
                    ]
                for n in mine:
                    products.setdefault(_scaled(n, i, kinds, written), n)  # type: ignore[arg-type]
                if mine:
                    users.append(st)
            if not products:
                continue
            taken: set[str] = set()
            names = {c: _fresh(f, f"{i}x", taken) for c in products}
            changes: dict[int, list[str]] = {}
            reduced: dict[int, object] = {}
            for st in users:
                new: object = st
                for c, name in names.items():
                    new = _replace(new, s.BinOp("*", s.Name(i), c), s.Name(name))
                    new = _replace(new, s.BinOp("*", c, s.Name(i)), s.Name(name))
                reduced[st.line] = new
                changes[st.line] = [_indent(lines[st.line - 1]) + str(new)]
            steps = [
                f"{name} {step.op}= {c if step.value == s.Imm(1) else s.BinOp('*', step.value, c)}"
                for c, name in names.items()
            ]
            pad = _indent(lines[loop.line - 1])
            start = {}
            for c, name in names.items():
                first: object = products[c]
                if isinstance(loop, s.For):  # i is declared by the for: its first value
                    assert isinstance(loop.init, s.VarDecl)
                    first = _replace(first, s.Name(i), loop.init.init)
                start[name] = "0" if isinstance(loop, s.For) and loop.init.init == s.Imm(0) else str(first)  # type: ignore[union-attr]
            decls = [f"{pad}var {name}: {kinds[i]} = {start[name]}" for name in names.values()]
            what = ", ".join(str(p) for p in products.values())
            title = f"{what} : une addition par tour au lieu d'une multiplication (boucle ligne {loop.line})"
            if isinstance(loop, s.For):
                assert end is not None
                inside = _indent(lines[loop.body[-1].line - 1])
                inserted = {loop.line: decls, end.end + 1: [inside + x for x in steps]}
                text = _edit(lines, changes, inserted)
                yield Rewrite(
                    "réduction de force", title, f.name, text, [loop.line] * len(decls) + [end.end + 1] * len(steps)
                )
                continue
            pad_step = _indent(lines[step.line - 1])
            changes[step.line] = [pad_step + x for x in (str(step), *steps)]
            text = _edit(lines, changes, {loop.line: decls})
            yield Rewrite("réduction de force", title, f.name, text, [loop.line] * len(decls))
            tested = _replaced_test(
                f, loop, lines, step=step, reduced=reduced, changes=changes, names=names, products=products,
                kinds=kinds, written=written,
            )  # fmt: skip
            if tested is not None:
                yield tested


NAMED = ("licm", "cse", "strength_reduce", "lftr")  # the passes of @opt that do what is proposed here


def named_passes(module: s.Module, lines: list[str], path: Path, ua: Uarch, original: Compiled) -> Iterator[Rewrite]:
    """The same gains without rewriting the loop: one line above it, `@opt(licm, strength_reduce)`.
    The passes are tried on each nest of loops; those that apply are named. `if_convert` is
    proposed where the simulated predictor misses, as if_conversions does."""
    for f in _own_functions(module):
        if any(isinstance(n, s.OptMode) for n in _nodes(f.body)):
            continue  # its passes are chosen already
        inside = {id(x) for loop in _loops(f.body) for x in _loops(loop.body)}
        for loop in _loops(f.body):
            if id(loop) in inside:
                continue
            missed = max(original.misses.get((f.name, x.line), 0.0) for x in (loop, *_loops(loop.body)))
            for tried in (NAMED, ("if_convert",) if missed >= MISSED else ()):
                above = _indent(lines[loop.line - 1]) + "@opt({})"
                wanted = above.format(", ".join(f"try({p})" for p in tried))
                said = _applied(_edit(lines, {}, {loop.line: [wanted]}), path, ua, f.name) if tried else {}
                if not said:
                    continue
                text = _edit(lines, {}, {loop.line: [above.format(", ".join(said))]})
                what = re.sub(r" \(boucle ligne \d+\)", "", " ; ".join(said.values()))
                title = f"@opt({', '.join(said)}) au-dessus de la boucle ligne {loop.line} : {what}"
                yield Rewrite("annotation", title, f.name, text, [loop.line])


def _applied(text: str, path: Path, ua: Uarch, function: str) -> dict[str, str]:
    """pass -> what it did, for the passes of @opt that could be applied to a function."""
    try:
        module = parser.parse(text, expand=False, base=path.parent)
        machine = select(module.target, None)
        module, _ = parser.select_variants(module, variants.Machine(machine.name, ua.key))
        program, _ = sema.analyze(parser.expand_module(module), avx512=ua.avx512, target=machine)
    except parser.ParseError:
        return {}
    return {a.what: a.effect for a in program.applied if a.done and a.function == function}


def _computations(e: object, kinds: dict[str, str]) -> list[s.Expr]:
    """The pure computations inside e, the operations within them included (`a * b` in
    `a * b + 1`): candidates to be shared."""
    out: list[s.Expr] = []
    addressing = {id(n.index) for n in _nodes(e) if isinstance(n, s.Index)}
    for top in _maximal(e, kinds, set()):
        if id(top) in addressing:
            continue  # a[i + 4]: folded into the address ([a + i*8 + 32]), free
        out += [
            n
            for n in _nodes(top)
            if isinstance(n, (s.BinOp, s.Convert)) and any(isinstance(x, s.Name) for x in _nodes(n))
        ]
    return out


def common_subexpressions(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """The same pure computation (`+ - * & | ^ << >> min max`, conversions, on scalars) written
    twice in a block, none of its variables written in between: computed once, into a variable
    declared before its first use. Statements alone on their lines; any other statement (an if,
    a loop, a call) in between ends the search (the block is cut there)."""
    for f in _own_functions(module):
        if effects.of(f.body).addresses:
            continue  # &x: a call or a store could write x
        kinds = _kinds(f)
        taken: set[str] = set()
        for block in _blocks(f.body):
            groups = _shared(block, lines, kinds)
            repeated = dict(groups)
            for e, users in groups:
                if any(
                    other != e
                    and any(n == e for n in _nodes(other))
                    and sum(_count(st, other) for st in repeated[other]) == sum(_count(st, e) for st in users)
                    for other in repeated
                ):
                    continue  # inside a larger repeated computation: that one is shared
                leaves = {kinds[n.ident] for n in _nodes(e) if isinstance(n, s.Name)}
                kind = e.kind if isinstance(e, s.Convert) else (leaves.pop() if len(leaves) == 1 else None)
                if kind is None:
                    continue
                name = _fresh(f, "cse", taken)
                taken.add(name)
                first = users[0]
                changes = {st.line: [_indent(lines[st.line - 1]) + str(_replace(st, e, s.Name(name)))] for st in users}
                text = _edit(
                    lines, changes, {first.line: [f"{_indent(lines[first.line - 1])}var {name}: {kind} = {e}"]}
                )
                count = sum(_count(st, e) for st in users)
                title = f"calculer {e} une fois ({count} fois, ligne {', '.join(str(st.line) for st in users)})"
                yield Rewrite("sous-expression", title, f.name, text, [first.line])


type _Users = list[s.Assign | s.VarDecl]


def _shared(block: tuple[s.Stmt, ...], lines: list[str], kinds: dict[str, str]) -> list[tuple[s.Expr, _Users]]:
    """The computations a block writes twice or more, none of their variables written between
    (each with the statements that write it). Cut at any statement but an assignment alone."""
    groups: list[tuple[s.Expr, _Users]] = []
    live: dict[s.Expr, _Users] = {}

    def close(e: s.Expr) -> None:
        users = live.pop(e)
        if sum(_count(st, e) for st in users) >= 2:
            groups.append((e, users))

    for st in block:
        if not isinstance(st, (s.Assign, s.VarDecl)) or not _alone(lines, st):
            for e in list(live):
                close(e)
            continue
        for e in dict.fromkeys(_computations(_value(st), kinds)):
            users = live.setdefault(e, [])
            if st not in users:
                users.append(st)
        written = effects.written(st) or set()
        for e in [e for e in live if any(isinstance(n, s.Name) and n.ident in written for n in _nodes(e))]:
            close(e)
    for e in list(live):
        close(e)
    return groups


def _count(st: s.Assign | s.VarDecl, e: s.Expr) -> int:
    return sum(1 for n in _nodes(_value(st)) if n == e)


def _reads(node: object) -> list[s.Index]:
    return [n for n in _nodes(node) if isinstance(n, s.Index)]


def _breaks(st: s.Stmt) -> bool:
    """A store, a call, raw code: the memory may change."""
    return effects.changes_memory(st)


def _element(module: s.Module, kinds: dict[str, str], idx: s.Index) -> str | None:
    kind = kinds.get(idx.base, "")
    if (m := re.fullmatch(r"ptr<(\w+)>", kind)) or (m := re.fullmatch(r"\[(\w+);.*\]", kind)):
        elem = m.group(1)
    else:
        return None
    if idx.field is None:
        return elem if elem in SCALARS else None
    for st in module.structs:
        if st.name == elem and not st.union:
            fields = dict(st.fields)
            return fields.get(idx.field) if fields.get(idx.field) in SCALARS else None
    return None


def repeated_loads(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    for f in _own_functions(module):
        kinds = _kinds(f)
        for loop in _loops(f.body):
            yield from _runs(module, f, kinds, loop.body, lines)


def _runs(
    module: s.Module, f: s.Function, kinds: dict[str, str], body: tuple[s.Stmt, ...], lines: list[str]
) -> Iterator[Rewrite]:
    """In one block: a load read twice or more with nothing in between that could change it."""
    open_: dict[s.Index, list[s.Assign | s.VarDecl]] = {}
    counts: dict[s.Index, int] = {}
    done: list[tuple[s.Index, list[s.Assign | s.VarDecl], int]] = []

    def close(keys: list[s.Index]) -> None:
        done.extend((k, open_.pop(k), counts.pop(k)) for k in keys)

    for st in body:
        if isinstance(st, (s.Assign, s.VarDecl)) and _alone(lines, st):
            for idx in _reads(_value(st)):
                if idx.base in kinds and _element(module, kinds, idx) is not None:
                    users = open_.setdefault(idx, [])
                    if st not in users:
                        users.append(st)
                    counts[idx] = counts.get(idx, 0) + 1
            if _breaks(st):
                close(list(open_))
                continue
            written = (
                {st.name}
                if isinstance(st, s.VarDecl)
                else {t.ident for t in _nodes(st.target) if isinstance(t, s.Name)}
            )
            close([k for k in open_ if written & {n.ident for n in _nodes(k.index) if isinstance(n, s.Name)}])
        else:
            close(list(open_))
    close(list(open_))
    for idx, users, count in done:
        if count < 2:
            continue
        name = _fresh(f, "ld", set())
        first = users[0]
        indent = _indent(lines[first.line - 1])
        kind = _element(module, kinds, idx)
        changes = {st.line: [_indent(lines[st.line - 1]) + str(_replace_reads(st, idx, s.Name(name)))] for st in users}
        text = _edit(lines, changes, {first.line: [f"{indent}var {name}: {kind} = {idx}"]})
        yield Rewrite(
            "chargement", f"lire {idx} une fois ({count} lectures, ligne {first.line})", f.name, text, [first.line]
        )


def _replace_reads(st: s.Assign | s.VarDecl, idx: s.Index, name: s.Name) -> s.Stmt:
    if isinstance(st, s.Assign):
        return dataclasses.replace(st, value=_replace(st.value, idx, name))  # type: ignore[arg-type]
    return dataclasses.replace(st, init=_replace(st.init, idx, name))  # type: ignore[arg-type]


def _layout(fields: tuple[tuple[str, str], ...]) -> int:
    offset, align = 0, 1
    for _, kind in fields:
        size = exprs.ELEM_SIZE.get(kind, 8)
        offset = -(-offset // size) * size + size
        align = max(align, size)
    return -(-offset // align) * align


def struct_orders(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    structs = {st.name for st in module.structs}
    for st in module.structs:
        if st.union or any(
            kind in structs or not (kind in SCALARS or kind.startswith("ptr<")) for _, kind in st.fields
        ):
            continue
        ordered = tuple(sorted(st.fields, key=lambda fk: -exprs.ELEM_SIZE.get(fk[1], 8)))
        before, after = _layout(st.fields), _layout(ordered)
        if after >= before:
            continue
        changes = _struct_lines(lines, st, ordered)
        if changes is None:
            continue
        names = ", ".join(n for n, _ in ordered)
        yield Rewrite(
            "struct",
            f"struct {st.name} : champs du plus grand au plus petit ({names}), {before} → {after} octets",
            None,
            _edit(lines, changes, {}),
            layout=True,
        )


def _struct_lines(lines: list[str], st: s.Struct, ordered: tuple[tuple[str, str], ...]) -> dict[int, list[str]] | None:
    head = lines[st.line - 1]
    if "}" in _code(head):  # one line: struct P { a: u8, b: u64 }
        start, end = head.index("{"), head.rindex("}")
        if _code(head[start + 1 : end]).replace(" ", "") != ",".join(f"{n}:{k}" for n, k in st.fields):
            return None
        body = ", ".join(f"{n}: {k}" for n, k in ordered)
        return {st.line: [f"{head[: start + 1]} {body} {head[end:]}"]}
    where: dict[str, int] = {}
    for k in range(st.line, min(len(lines), st.line + 4 * len(st.fields) + 4)):
        code = _code(lines[k])
        if code == "}":
            break
        if m := re.fullmatch(r"(\w+)\s*:\s*([\w<>\[\]; ]+)", code):
            where[m.group(1)] = k + 1
        elif code:
            return None  # `x, y: f32`, a comment-only line kept in place: left alone
    if set(where) != {n for n, _ in st.fields}:
        return None
    slots = sorted(where.values())
    return {slot: [lines[where[name] - 1]] for slot, (name, _) in zip(slots, ordered, strict=True)}


def _field_reads(line: str, p: str, renamed: dict[str, str], keep: bool = False) -> str | None:
    """`p[expr].f` -> `p_f[expr]` in a line (`p_hot[expr].f` with keep: the field stays); None
    when p is used otherwise (p alone, p[i] whole, a field not in `renamed`)."""
    out, k = [], 0
    for m in re.finditer(rf"\b{re.escape(p)}\b", line):
        if m.start() < k:
            continue
        out.append(line[k : m.start()])
        j = m.end()
        if j >= len(line) or line[j] != "[":
            return None
        depth, e = 0, j
        while e < len(line):
            depth += {"[": 1, "]": -1}.get(line[e], 0)
            if depth == 0:
                break
            e += 1
        field = re.match(r"\.(\w+)", line[e + 1 :])
        if depth or field is None or field.group(1) not in renamed:
            return None
        out.append(f"{renamed[field.group(1)]}{line[j : e + 1]}" + (field.group(0) if keep else ""))
        k = e + 1 + field.end()
    return "".join(out) + line[k:]


def _split_args(text: str) -> list[str] | None:
    """`a, f(b, c), d` -> its top-level arguments; None when the brackets do not balance."""
    out, depth, cur = [], 0, ""
    for ch in text:
        depth += 1 if ch in "([" else -1 if ch in ")]" else 0
        if depth < 0:
            return None
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return [*out, cur] if depth == 0 else None


def _calls_in(line: str, name: str) -> Iterator[tuple[int, int, list[str]]]:
    """Each `name(args)` in a line: (start of the arguments, their end, the arguments)."""
    for m in re.finditer(rf"\b{re.escape(name)}\(", line):
        depth, e = 1, m.end()
        while e < len(line) and depth:
            depth += {"(": 1, ")": -1}.get(line[e], 0)
            e += 1
        args = _split_args(line[m.end() : e - 1]) if not depth else None
        if args is not None:
            yield m.end(), e - 1, args


def _containers(module: s.Module, lines: list[str]) -> list[tuple[str, int, int]]:
    """(name, first line, line of its closing brace) of each function and test of the file."""
    out = []
    for g in _own_functions(module):
        at = next((k for k in range(g.line, len(lines) + 1) if f"fn {g.name}(" in lines[k - 1]), None)
        end = None if at is None else _end_of(lines, at)
        if at is not None and end is not None:
            out.append((g.name, at, end))
    for test in module.tests:
        end = _end_of(lines, test.line)
        if end is not None:
            out.append((f"test « {test.name} »", test.line, end))
    return out


def _callers(
    module: s.Module,
    lines: list[str],
    f: s.Function,
    index: int,
    st: s.Struct,
    *,
    read: list[str],
    skip: tuple[int, int],
    groups: dict[str, tuple[str, list[str]]] | None = None,
) -> dict[int, list[str]] | str:
    """The callers of f rewritten: each array of S it receives (a local `var a: [S; N]` or a
    `global a: [S; N]`) becomes one array per field (`a_value: [u64; N]`), `a[i].value` becomes
    `a_value[i]`, and the call passes the arrays of the fields f reads. With groups (suffix ->
    struct, its fields), one array per group instead (`a_hot: [SampleHot; N]`, `a[i].value` ->
    `a_hot[i].value`), and the call passes the group of `read[0]`. The line changes, or why not."""
    kind = dict(st.fields)
    group_of = {fld: sfx for sfx, (_, flds) in (groups or {}).items() for fld in flds}
    changes: dict[int, list[str]] = {}
    shape = re.compile(rf"(\s*)(var|global) (\w+): \[{re.escape(st.name)}; ([^\]]+)\]")
    globals_ = {g.name for g in module.globals if g.kind == st.name and g.count is not None}
    words = set(re.findall(r"\w+", "\n".join(lines)))

    def split(a: str) -> dict[str, str] | str:
        names = {fld: f"{a}_{group_of[fld] if groups else fld}" for fld, _ in st.fields}
        taken = [n for n in set(names.values()) if n in words]
        return f"{taken[0]} existe déjà" if taken else names

    renamed: dict[str, dict[str, str]] = {}  # array -> field -> its array
    for g in globals_:
        r = split(g)
        if isinstance(r, str):
            return r
        renamed[g] = r
    regions = [list(range(at, end + 1)) for _, at, end in _containers(module, lines) if (at, end) != skip]
    inside = {k for r in regions for k in r} | set(range(skip[0], skip[1] + 1))
    top = [k for k in range(1, len(lines) + 1) if k not in inside]
    for region in [top, *regions]:  # the globals first: the functions use them
        local: dict[str, dict[str, str]] = {}
        for k in region:
            m = shape.fullmatch(lines[k - 1].split("//")[0].rstrip())
            if m is None or (m.group(2) == "var") == (k in top):
                continue
            arr = m.group(3)
            r = split(arr)
            if isinstance(r, str):
                return r
            (renamed if m.group(2) == "global" else local)[arr] = r
            if groups:
                changes[k] = [
                    f"{m.group(1)}{m.group(2)} {arr}_{sfx}: [{name}; {m.group(4)}]" for sfx, (name, _) in groups.items()
                ]
            else:
                changes[k] = [f"{m.group(1)}{m.group(2)} {r[fld]}: [{kind[fld]}; {m.group(4)}]" for fld, _ in st.fields]
        arrays = renamed | local
        for k in region:
            if k in changes:
                continue
            line = lines[k - 1]
            for start_, stop, given in reversed(list(_calls_in(line, f.name))):
                passed = given[index].strip() if index < len(given) else ""
                if passed not in arrays:
                    return f"{f.name} reçoit autre chose qu'un tableau de {st.name} du fichier ({passed})"
                listed = arrays[passed][read[0]] if groups else ", ".join(arrays[passed][fld] for fld in read)
                rewritten = [*given[:index], " " * (index > 0) + listed, *given[index + 1 :]]
                line = line[:start_] + ",".join(rewritten) + line[stop:]
            for arr, fields in arrays.items():
                new = _field_reads(line, arr, fields, bool(groups)) if re.search(rf"\b{arr}\b", line) else line
                if new is None:
                    return f"{arr} sert autrement qu'à lire ou écrire {arr}[i].champ (ligne {k})"
                line = new
            if line != lines[k - 1]:
                changes[k] = [line]
    return changes


def arrays(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """A parameter `p: ptr<S>` of which the function reads only some fields: each cache line
    brings whole elements, the other fields too. One array per field read (`p_value: ptr<u64>`),
    and its callers rewritten (_callers) when every one passes an array of S of the file; else a
    diagnostic, simulated with the function alone."""
    structs = {st.name: st for st in module.structs if not st.union}
    own = _own_functions(module)
    for f in own:
        start = next((k for k in range(f.line, len(lines) + 1) if f"fn {f.name}(" in lines[k - 1]), None)
        end = None if start is None else _end_of(lines, start)  # f.line: its first annotation
        if start is None or end is None:
            continue
        data = {name for name, _ in f.data} | {name for name, _ in f.contents}
        for index, prm in enumerate(f.params):
            st = structs.get(prm.kind.removeprefix("ptr<").removesuffix(">")) if prm.kind.startswith("ptr<") else None
            if st is None or prm.pin or prm.align or prm.noalias or prm.name in data:
                continue
            if any(kind not in SCALARS for _, kind in st.fields):
                continue
            uses = [n for n in _nodes(f.body) if isinstance(n, s.Index) and n.base == prm.name]
            used = {n.field for n in uses}
            if not uses or None in used or len(used) == len(st.fields):
                continue
            fields = [(name, kind) for name, kind in st.fields if name in used]
            taken: set[str] = set()
            renamed = {name: _fresh(f, f"{prm.name}_{name}", taken).removesuffix("0") for name, _ in fields}
            head = lines[start - 1]
            decl = re.search(rf"\b{re.escape(prm.name)}\s*:\s*{re.escape(prm.kind)}", head)
            if decl is None:
                continue
            params = ", ".join(f"{renamed[name]}: ptr<{kind}>" for name, kind in fields)
            changes = {start: [head[: decl.start()] + params + head[decl.end() :]]}
            for k in range(start + 1, end):
                new = _field_reads(lines[k - 1], prm.name, renamed)
                if new is None:
                    break
                if new != lines[k - 1]:
                    changes[k] = [new]
            else:
                size = _layout(st.fields)
                useful = sum(exprs.ELEM_SIZE.get(kind, 8) for _, kind in fields)
                read = ", ".join(name for name, _ in fields)
                title = (
                    f"{prm.name} : {len(fields)} champ(s) sur {len(st.fields)} lu(s) ({read}), {useful} octets utiles "
                    f"sur {size} par élément : un tableau par champ"
                )
                callers = _callers(module, lines, f, index, st, read=[name for name, _ in fields], skip=(start, end))
                count = (
                    sum(len(list(_calls_in(lines[k - 1], f.name))) for k in callers) if isinstance(callers, dict) else 0
                )
                if isinstance(callers, dict) and not count:
                    callers = f"aucun appel de {f.name} dans le fichier : ses appelants sont ailleurs"
                if isinstance(callers, dict):
                    title += f", {f.name} et {count} appel(s) réécrits"
                    yield Rewrite("tableaux", title, f.name, _edit(lines, changes | callers, {}), layout=True)
                    continue
                alone = _edit(lines, changes, {})
                if any(isinstance(n, s.FnCall) and n.fn == f.name for g in own if g is not f for n in _nodes(g.body)):
                    alone = ""  # a caller in a function would not compile: nothing to simulate
                why = f"à faire à la main ({callers}) : {f.name} reçoit un tableau par champ, ses appelants aussi"
                if alone:
                    yield Rewrite("tableaux", title, f.name, alone, layout=True, diagnostic=why)


def hot_colds(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """A parameter `p: ptr<S>` of which the function reads two fields or more, not all: S split
    in two structs, the fields read (`SampleHot`, largest first) and the others (`SampleCold`).
    The function receives the hot one, its body unchanged; its callers' arrays of S become two
    arrays (_callers with groups). A cache line brings only hot fields. One field read: that is
    an array per field (arrays). The tests check it; the @data mean something else (layout)."""
    structs = {st.name: st for st in module.structs if not st.union}
    names = {st.name for st in module.structs}
    for f in _own_functions(module):
        start = _fn_line(lines, f)
        end = None if start is None else _end_of(lines, start)
        if start is None or end is None:
            continue
        data = {name for name, _ in f.data} | {name for name, _ in f.contents}
        for index, prm in enumerate(f.params):
            st = structs.get(prm.kind.removeprefix("ptr<").removesuffix(">")) if prm.kind.startswith("ptr<") else None
            if st is None or prm.pin or prm.align or prm.noalias or prm.name in data:
                continue
            if any(kind not in SCALARS for _, kind in st.fields):
                continue
            uses = [n for n in _nodes(f.body) if isinstance(n, s.Index) and n.base == prm.name]
            used = {n.field for n in uses}
            if not uses or None in used or len(used) < 2 or len(used) == len(st.fields):
                continue
            hot = sorted(
                (fk for fk in st.fields if fk[0] in used), key=lambda fk: -exprs.ELEM_SIZE.get(fk[1], 8)
            )  # fmt: skip
            cold = sorted(
                (fk for fk in st.fields if fk[0] not in used), key=lambda fk: -exprs.ELEM_SIZE.get(fk[1], 8)
            )  # fmt: skip
            hot_name, cold_name = f"{st.name}Hot", f"{st.name}Cold"
            if {hot_name, cold_name} & names:
                continue
            head = lines[start - 1]
            decl = re.search(rf"\b{re.escape(prm.name)}\s*:\s*{re.escape(prm.kind)}", head)
            at = next((k for k in range(1, len(lines) + 1) if _code(lines[k - 1]) == f"struct {st.name} {{"), None)
            close = None if at is None else _braced(lines, at)
            if decl is None or close is None:
                continue
            groups = {"hot": (hot_name, [n for n, _ in hot]), "cold": (cold_name, [n for n, _ in cold])}
            callers = _callers(
                module, lines, f, index, st, read=[hot[0][0]], skip=(start, end), groups=groups
            )  # fmt: skip
            if isinstance(callers, str) or not callers or close in callers:
                continue
            new_structs = [""]
            for name, flds in ((hot_name, hot), (cold_name, cold)):
                new_structs += [f"struct {name} {{", *(f"    {n}: {k}" for n, k in flds), "}", ""]
            changes = {
                start: [head[: decl.start()] + f"{prm.name}: ptr<{hot_name}>" + head[decl.end() :]],
                close: [lines[close - 1], *new_structs[:-1]],
            }
            text = _edit(lines, changes | callers, {})
            inserted = [k + 1 for k, new in (changes | callers).items() for _ in range(len(new) - 1)]
            size, hot_size = _layout(st.fields), _layout(tuple(hot))
            read = ", ".join(n for n, _ in hot)
            title = (
                f"{prm.name} : {st.name} en {hot_name} ({read}, {hot_size} octets) et {cold_name} "
                f"({', '.join(n for n, _ in cold)}), au lieu de {size} octets par élément"
            )
            yield Rewrite("chaud/froid", title, f.name, text, inserted, layout=True)


FLAG_KINDS = {"u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64"}


def _spare(enum: s.Enum) -> int | None:
    """A value the enum's type holds but none of its variants names: after the largest, or the
    first hole below it."""
    bits = 8 * exprs.ELEM_SIZE.get(enum.base, 8)
    values = {v for _, v in enum.variants}
    above = max(values, default=-1) + 1
    if above < 2**bits:
        return above
    return next((v for v in range(2**bits) if v not in values), None)


def _scopes(module: s.Module) -> Iterator[tuple[tuple[s.Stmt, ...], dict[str, str]]]:
    """Each function and test body of the file, with the declared type of each name it sees."""
    shared = {g.name: (f"[{g.kind}; {g.count}]" if g.count is not None else g.kind) for g in module.globals}
    for f in _own_functions(module):
        yield f.body, shared | _kinds(f)
    for t in module.tests:
        local = {n.name: n.kind for n in _nodes(t.body) if isinstance(n, s.VarDecl)}
        yield t.body, shared | local


def _flag_uses(module: s.Module, struct: str, flag: str, field_: str) -> int | None:
    """How many times `flag` of a `struct` is written or tested in the file. None if one use is
    neither `x.flag = 0|1` nor `x.flag ==|!= 0|1`, or if a write of 1 is not beside a write of
    `x.field_` in the same block: that write gives the value that says the element is there."""

    def element(e: object, kinds: dict[str, str]) -> object | None:
        match e:
            case s.Index(base, index, f) if f == flag and _elem_kind(kinds.get(base, "")) == struct:
                return (base, index)
            case s.Name(n) if n.count(".") == 1 and n.split(".")[1] == flag:
                return n.split(".")[0] if kinds.get(n.split(".")[0]) == struct else None
        return None

    def written(st: object, kinds: dict[str, str], name: str) -> object | None:
        if not isinstance(st, s.Assign) or st.op:
            return None
        match st.target:
            case s.Index(base, index, f) if f == name and _elem_kind(kinds.get(base, "")) == struct:
                return (base, index)
            case s.Name(n) if n.count(".") == 1 and n.split(".")[1] == name:
                return n.split(".")[0] if kinds.get(n.split(".")[0]) == struct else None
        return None

    count = 0
    for body, kinds in _scopes(module):
        uses = [n for n in _nodes(body) if element(n, kinds) is not None]
        allowed: list[object] = []
        for n in _nodes(body):
            if isinstance(n, s.Assign) and written(n, kinds, flag) is not None:
                if not isinstance(n.value, s.Imm) or n.value.value not in (0, 1):
                    return None
                allowed.append(n.target)
            elif isinstance(n, s.Cond) and n.op in ("==", "!="):
                for side, other in ((n.lhs, n.rhs), (n.rhs, n.lhs)):
                    if element(side, kinds) is not None and isinstance(other, s.Imm) and other.value in (0, 1):
                        allowed.append(side)
        if len(allowed) != len(uses):
            return None  # a use in an expression, an argument, a value other than 0 or 1
        count += len(uses)
        for block in _blocks(body):
            for st in block:
                who = written(st, kinds, flag)
                if (
                    isinstance(st, s.Assign)
                    and who is not None
                    and st.value == s.Imm(1)
                    and not any(written(other, kinds, field_) == who for other in block)
                ):
                    return None
    return count


def _elem_kind(kind: str) -> str:
    """The struct of `ptr<S>` or `[S; n]`; the kind itself otherwise."""
    if kind.startswith("ptr<") and kind.endswith(">"):
        return kind[4:-1]
    if kind.startswith("[") and ";" in kind:
        return kind[1:].split(";", maxsplit=1)[0].strip()
    return kind


def niches(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """A struct with a 0/1 flag (`used: u8`) beside a field of an enum that leaves values free
    (`op: Op`, 4 variants in a u8): the flag goes, and `op` takes a value no variant has to say
    the element is absent (`const OP_NONE = 4`). Rust's niche: `Option<Op>` is one byte. Every
    use of the flag must be a write of 0 or 1 or a test against 0 or 1; a write of 1 is beside a
    write of the enum field, which then says the element is there. `x.used == 1 && x.op == Op.Add`
    becomes `x.op == Op.Add`: one load and one test less. The layout changes (the tests check)."""
    enums = {e.name: e for e in module.enums if "#" not in e.name}
    taken = {g.name for g in module.globals} | {e.name for e in module.enums}
    for st in module.structs:
        if st.union:
            continue
        for field_, kind in st.fields:
            enum = enums.get(kind)
            spare = None if enum is None else _spare(enum)
            if enum is None or spare is None:
                continue
            for flag, flag_kind in st.fields:
                if flag_kind not in FLAG_KINDS:
                    continue
                uses = _flag_uses(module, st.name, flag, field_)
                if not uses:
                    continue
                const = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", enum.name).upper() + "_NONE"
                if const in taken:
                    continue
                rw = _niche_rewrite(
                    lines, st, flag=flag, field_=field_, enum=enum, spare=spare, const=const, count=uses
                )
                if rw is not None:
                    yield rw


def _niche_rewrite(
    lines: list[str], st: s.Struct, *, flag: str, field_: str, enum: s.Enum, spare: int, const: str, count: int
) -> Rewrite | None:
    elem = r"(?<![\w.])(\w+(?:\[[^\[\]]*\])?)"
    absent, present = f"{elem}\\.{flag}\\s*(?:==\\s*0|!=\\s*1)\\b", f"{elem}\\.{flag}\\s*(?:==\\s*1|!=\\s*0)\\b"
    constant = rf"{re.escape(enum.prefix or enum.name)}\.\w+"
    changes: dict[int, list[str]] = {}
    removed: list[int] = []
    found = 0
    for k, line in enumerate(lines, start=1):
        if k == st.line or not re.search(rf"\.{flag}\b", line):
            continue
        code = _code(line)
        if m := re.fullmatch(rf"{elem}\.{flag}\s*=\s*([01])", code):
            found += 1
            if m.group(2) == "1":
                changes[k] = []
                removed.append(k + 1)
            else:
                changes[k] = [f"{_indent(line)}{m.group(1)}.{field_} = {const}"]
            continue
        new, n_absent = re.subn(absent, rf"\1.{field_} == {const}", line)
        new, n_present = re.subn(present, rf"\1.{field_} != {const}", new)
        # x.op != NONE && x.op == Op.Add: the second test says it alone (no variant is NONE)
        new = re.sub(rf"{elem}\.{field_} != {const} && \1\.{field_} == ({constant})\b", rf"\1.{field_} == \2", new)
        new = re.sub(rf"{elem}\.{field_} == ({constant}) && \1\.{field_} != {const}\b", rf"\1.{field_} == \2", new)
        found += n_absent + n_present
        if new != line:
            changes[k] = [new]
    if found != count:
        return None  # a use written in a way the lines above do not recognize: left alone
    decl = _without_field(lines, st, flag)
    if decl is None:
        return None
    changes |= decl[0]
    removed += decl[1]
    close = decl[2]
    note = f"const {const} = {spare}  // {st.name}.{flag} == 0 : une valeur qu'aucune variante de {enum.name} n'a"
    changes[close] = [*changes.get(close, [lines[close - 1]]), "", note]
    based = tuple((n, enum.base if k == enum.name else k) for n, k in st.fields)  # Op: its base type, u8
    before, after = _layout(based), _layout(tuple(fk for fk in based if fk[0] != flag))
    title = (
        f"struct {st.name} : {flag} rangé dans les valeurs libres de {field_} "
        f"({const} = {spare} : absent), {before} → {after} octets"
    )
    return Rewrite(
        "niche", title, None, _edit(lines, changes, {}), [close + 1, close + 1], layout=True, removed=removed
    )


def _without_field(lines: list[str], st: s.Struct, name: str) -> tuple[dict[int, list[str]], list[int], int] | None:
    """The struct declared without one field: (line changes, lines moved up, closing line)."""
    head = lines[st.line - 1]
    rest = tuple(fk for fk in st.fields if fk[0] != name)
    if "}" in _code(head):  # one line: struct S { used: u8, op: Op }
        start, end = head.index("{"), head.rindex("}")
        if _code(head[start + 1 : end]).replace(" ", "") != ",".join(f"{n}:{k}" for n, k in st.fields):
            return None
        body = ", ".join(f"{n}: {k}" for n, k in rest)
        return {st.line: [f"{head[: start + 1]} {body} {head[end:]}"]}, [], st.line
    close = _braced(lines, st.line)
    if close is None:
        return None
    at = [k for k in range(st.line + 1, close) if re.fullmatch(rf"{name}\s*:\s*\w+", _code(lines[k - 1]))]
    if len(at) != 1:
        return None
    return {at[0]: []}, [at[0] + 1], close


def inlines(module: s.Module, lines: list[str], program: Program) -> Iterator[Rewrite]:
    own = {f.name: f for f in _own_functions(module)}
    seen: set[str] = set()
    for fn in program.functions:
        for loop in fn.loops():
            for i in loop.instrs():
                if i.mnemonic != "call" or not i.operands or not isinstance(i.operands[0], LabelOp):
                    continue
                callee = own.get(i.operands[0].label)
                if callee is None or callee.inline or callee.name in seen or callee.name == fn.name:
                    continue
                if any(isinstance(n, s.FnCall) and n.fn == callee.name for n in _nodes(callee.body)):
                    continue  # recursive
                at = next(
                    (k for k in range(callee.line, 0, -1) if re.match(rf"\s*fn\s+{callee.name}\b", lines[k - 1])), 0
                )
                if not at:
                    continue
                seen.add(callee.name)
                text = _edit(lines, {}, {at: [f"{_indent(lines[at - 1])}@inline"]})
                yield Rewrite(
                    "inline",
                    f"@inline sur {callee.name}, appelée dans la boucle ligne {loop.line}",
                    fn.name,
                    text,
                    [at],
                )


def _blocks(node: object) -> Iterator[tuple[s.Stmt, ...]]:
    """Every block of statements: a function's body, the branches of an if, a loop's body..."""
    if isinstance(node, tuple):
        if node and all(dataclasses.is_dataclass(x) and hasattr(x, "line") for x in node):
            yield node
        for x in node:
            yield from _blocks(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for f in dataclasses.fields(node):
            yield from _blocks(getattr(node, f.name))


def _terminal_calls(f: s.Function) -> Iterator[tuple[s.Stmt, s.FnCall, int | None]]:
    """(statement, call, line of a `return` that follows it, to drop): `return f(x)`; and in a
    function without result, `f(x)` last in the body or followed by `return`."""
    for block in _blocks(f.body):
        for k, st in enumerate(block):
            if isinstance(st, s.Return) and isinstance(st.value, s.FnCall):
                yield st, st.value, None
            elif f.ret is None and isinstance(st, s.CallStmt) and isinstance(st.call, s.FnCall):
                after = block[k + 1] if k + 1 < len(block) else None
                if after is None and block is f.body:
                    yield st, st.call, None
                elif isinstance(after, s.Return) and after.value is None:
                    yield st, st.call, after.line


def _stack_bytes(f: s.Function) -> int:
    """Bytes of stack arguments f receives (x86-64: the integers beyond the 6th)."""
    try:
        places = exprs.arg_locations(f.params)
    except Exception:  # a parameter without a type: raw code, its own ABI
        return 1 << 30
    return max((place for place in places.values() if isinstance(place, int)), default=0)


def tails(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """Calls that tailcall.py would take as `return tail f(x)`."""
    own = {f.name: f for f in _own_functions(module)}
    known = {f.name: f for f in module.functions}
    for f in own.values():
        outer = {id(n) for n in _nodes(f.body)} - {id(n) for loop in _loops(f.body) for n in _nodes(loop)}
        arrays = {n.name for n in _nodes(f.body) if isinstance(n, s.VarDecl) and n.kind.startswith("[")}
        for st, call, drop in _terminal_calls(f):
            callee = known.get(call.fn)
            if call.mode is not None or callee is None or call.via is not None or callee.ret != f.ret:
                continue
            if not _alone(lines, st) or (drop is not None and _code(lines[drop - 1]) != "return"):
                continue
            if len(call.args) != len(callee.params) or any(
                isinstance(n, s.Ref) or (isinstance(n, s.Name) and n.ident in arrays) for n in _nodes(call.args)
            ):
                continue
            itself = callee.name == f.name
            if itself and any(p.pin is not None for p in f.params):
                continue
            if not itself and _stack_bytes(callee) > _stack_bytes(f):  # their place: our own stack arguments
                continue
            new = s.Return(dataclasses.replace(call, mode="tail"), st.line)
            changes = {st.line: [f"{_indent(lines[st.line - 1])}{new}"]} | ({drop: []} if drop else {})
            text = _edit(lines, changes, {})
            removed = [drop + 1] if drop else []  # the lines below move up one: see new_line
            if itself and id(st) in outer:
                title = f"return tail {f.name}(...) ligne {st.line} : la récursion devient une boucle"
                yield Rewrite("tail", title, f.name, text, removed=removed, loop=(f.name, f.line))
            else:
                title = f"return tail {call.fn}(...) ligne {st.line} : jmp au lieu de call + ret"
                yield Rewrite("tail", title, None, text, removed=removed)


UNROLL_FACTORS = (2, 4)
INTEGERS = SCALARS - {"f32", "f64"}
FLOATS = {"f32", "f64"}


SPLIT = {"+": "+", "-": "+", "^": "^", "|": "|"}  # accumulator op -> how the partial ones join
# relative gap allowed on a float result when a sum is cut in parts: n elements in another order
# round with an error up to about n * epsilon (f32: 6e-8 per addition, f64: 1e-16)
TOLERANCE = {"f32": 1e-4, "f64": 1e-10}


def _counted(loop: s.While, kinds: dict[str, str]) -> tuple[str, s.Expr] | None:
    """(i, n) when the loop is `while (i < n) { ...; i += 1 }`, i an integer written only there,
    n a constant or a name the loop does not write."""
    c, body = loop.cond, loop.body
    if not isinstance(c, s.Cond) or c.op != "<" or not isinstance(c.lhs, s.Name) or not body:
        return None
    i, last = c.lhs.ident, body[-1]
    if kinds.get(i) not in INTEGERS or not isinstance(last, s.Assign) or last.target != s.Name(i):
        return None
    if last.op != "+" or last.value != s.Imm(1):
        return None
    written = _assigned(loop)
    if written is None or not (isinstance(c.rhs, s.Imm) or (isinstance(c.rhs, s.Name) and c.rhs.ident not in written)):
        return None
    if any(isinstance(st, s.Assign) and st.target == s.Name(i) for st in body[:-1]):
        return None
    return i, c.rhs


def _end_of(lines: list[str], start: int) -> int | None:
    """The line of the `}` closing the block opened on line `start`."""
    ind = _indent(lines[start - 1])
    for k in range(start, len(lines)):
        if _indent(lines[k]) == ind and _code(lines[k]) == "}":
            return k + 1
        if _code(lines[k]) and len(_indent(lines[k])) <= len(ind):
            return None
    return None


def _accumulators(body: tuple[s.Stmt, ...], kinds: dict[str, str], floats: bool = False) -> dict[str, str]:
    """Names only accumulated in the body (`s += e`, read nowhere else): name -> op. Integers;
    floats too (`+`, `-`) when `floats`: a sum cut in parts rounds otherwise."""
    out: dict[str, str] = {}
    for st in body:
        if isinstance(st, s.Assign) and isinstance(st.target, s.Name) and st.op in SPLIT:
            name = st.target.ident
            kind = kinds.get(name)
            if (kind in INTEGERS or (floats and kind in FLOATS and st.op in "+-")) and name not in out:
                out[name] = st.op
            else:
                out.pop(name, None)
    for name in list(out):
        uses = [n for st in body for n in _nodes(st) if n == s.Name(name)]
        if len(uses) != 1:  # read elsewhere, or accumulated twice
            del out[name]
    return out


def unrolls(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """`while (i < n) { body; i += 1 }`, a body of assignments alone on their lines: the body
    written U times (copy k reads i + k), then the loop as it was for the last elements. An
    integer accumulated (`s += e`) gets U partial sums, joined after: U chains of dependency
    instead of one."""
    for f in _own_functions(module):
        kinds = _kinds(f)
        for loop in _loops(f.body):
            if not isinstance(loop, s.While) or loop.expects or loop.vectorize or loop.threaded:
                continue
            counted = _counted(loop, kinds)
            body = loop.body[:-1]
            if counted is None or not body or not all(isinstance(st, (s.Assign, s.VarDecl)) for st in body):
                continue
            if (
                not all(_alone(lines, st) for st in loop.body)
                or _code(lines[loop.line - 1]) != f"while ({loop.cond}) {{"
            ):
                continue
            if (e := effects.of(body)).calls or e.opaque or e.raw:
                continue  # a call is not repeated: inline it first
            end = _end_of(lines, loop.line)
            if end is None:
                continue
            i, _ = counted
            cond = loop.cond
            assert isinstance(cond, s.Cond)  # _counted
            exact = _accumulators(body, kinds)
            rounded = _accumulators(body, kinds, floats=True)
            local = [st.name for st in body if isinstance(st, s.VarDecl)]
            ind, inner = _indent(lines[loop.line - 1]), _indent(lines[body[0].line - 1])
            ways = [(exact, False)] + ([(rounded, True)] if rounded != exact else [])
            for (accs, rounding), factor in itertools.product(ways, UNROLL_FACTORS):
                taken: set[str] = set()
                parts = {a: [_fresh(f, f"{a}_", taken) for _ in range(factor - 1)] for a in accs}
                zero = {a: "0.0" if kinds[a] in FLOATS else "0" for a in accs}
                decls = [f"{ind}var {p}: {kinds[a]} = {zero[a]}" for a, ps in parts.items() for p in ps]
                main = [f"{ind}while ({dataclasses.replace(cond, lhs=s.BinOp('+', s.Name(i), s.Imm(factor - 1)))}) {{"]
                for k in range(factor):
                    names = {v: _fresh(f, f"{v}_", taken) for v in local}  # the loop below keeps v
                    names |= {a: ps[k - 1] for a, ps in parts.items()} if k else {}
                    for st in body:
                        copy: object = _replace(st, s.Name(i), s.BinOp("+", s.Name(i), s.Imm(k))) if k else st
                        for old, new in names.items():
                            copy = _replace(copy, s.Name(old), s.Name(new))
                        if isinstance(copy, s.VarDecl) and copy.name in names:
                            copy = dataclasses.replace(copy, name=names[copy.name])
                        main.append(f"{inner}{copy}")
                main += [f"{inner}{i} += {factor}", f"{ind}}}"]
                joins = [f"{ind}{a} {SPLIT[op]}= {f' {SPLIT[op]} '.join(parts[a])}" for a, op in accs.items()]
                text = _edit(lines, {end: [lines[end - 1], *joins]}, {loop.line: decls + main})
                # the line numbers: the declarations before the loop, which keeps its line in the main
                # loop; the rest of the main loop and the joins shift what follows
                inserted = [loop.line] * len(decls) + [loop.line + 1] * len(main) + [end + 1] * len(joins)
                split = f", {len(accs)} somme(s) en {factor} parties" if accs else ""
                split += " (flottante : l'arrondi change)" if rounding else ""
                title = f"déroulage ×{factor} de la boucle ligne {loop.line}{split}"
                yield Rewrite(
                    "déroulage", title, f.name, text, inserted=inserted, unrolled=(f.name, loop.line, factor),
                    rounding=rounding,
                )  # fmt: skip


# --- compile, simulate, check --------------------------------------------------


@dataclass
class Compiled:
    program: Program
    asm: str
    costs: dict[tuple[str, int], float]  # (function, loop line) -> cycles per iteration
    harness: dict[str, tuple[list[int], list[int], list[tuple[str, bytes, int]]] | str]  # per @data function
    misses: dict[tuple[str, int], float] = field(default_factory=dict)  # -> mispredicts per iteration
    taken: dict[tuple[str, int], float] = field(default_factory=dict)  # (function, if line) -> share true


def _compile(
    text: str, path: Path, ua: Uarch, functions: set[str] | None, reference: Compiled | None = None
) -> Compiled:
    """Parsed, analyzed, its loops simulated (those of `functions`, all if None), its assembly: all
    of it now, before another version is parsed (the struct layouts are global). `reference`: the
    original; a function whose code is the same there keeps its costs, not simulated again."""
    module = parser.parse(text, expand=False, base=path.parent)
    machine = select(module.target, None)
    module, _ = parser.select_variants(module, variants.Machine(machine.name, ua.key))
    keep = frozenset(functions or ())
    program, diags = sema.analyze(parser.expand_module(module), avx512=ua.avx512, target=machine, keep=keep)
    errors = [d for d in diags if d.level is Level.ERROR]
    if errors:
        raise AdviseError(f"ligne {errors[0].line} : {errors[0].message}")
    costs: dict[tuple[str, int], float] = {}
    misses: dict[tuple[str, int], float] = {}
    taken: dict[tuple[str, int], float] = {}
    asm = codegen.generate(program)
    same = _same_code(reference.asm, asm) if reference is not None else set()
    for fn in program.functions:
        if (fn.module is not None and functions is None) or (functions is not None and fn.name not in functions):
            continue  # a function of an imported module: only when named (a call that replaces a loop)
        if reference is not None and fn.name in same and _reused(reference, fn, costs, misses, taken):
            continue
        for loop in fn.loops():
            try:
                r = analyze_loop(fn, loop, ua, SIMULATED, program=program)
            except Exception:  # a loop the model cannot simulate: no gain to show for it
                continue
            role = getattr(loop, "role", "")
            if "reste" in role and (fn.name, loop.line) in costs:
                continue  # a generated loop's remainder: its main loop speaks for the line
            per = max(getattr(loop, "elements", 0), 1) if role and "reste" not in role else 1
            costs[(fn.name, loop.line)] = r.cycles_per_iter / per  # a vector loop: per element
            misses[(fn.name, loop.line)] = r.mispredicts_per_iter / per
            for b in r.branches:
                if b.kind == "if":
                    taken[(fn.name, b.line)] = max(taken.get((fn.name, b.line), 0.0), b.condition_true)
    harness: dict[str, tuple[list[int], list[int], list[tuple[str, bytes, int]]] | str] = {}
    for fn in program.functions:
        if fn.data and fn.module is None and fn.name != "main":
            try:
                harness[fn.name] = bench._harness_args(fn)
            except Exception as e:
                harness[fn.name] = str(e)
    return Compiled(program, asm, costs, harness, misses, taken)


def _reused(
    reference: Compiled,
    fn: IrFunction,
    costs: dict[tuple[str, int], float],
    misses: dict[tuple[str, int], float],
    taken: dict[tuple[str, int], float],
) -> bool:
    """A function with the same code as in the reference: its costs taken from there, their lines
    moved by the function's own shift (its loops must sit at the same places in it)."""
    old = reference.program.function(fn.name)
    if old is None:
        return False
    delta = fn.line - old.line
    if [loop.line for loop in old.loops()] != [loop.line - delta for loop in fn.loops()]:
        return False
    for mine, theirs in ((costs, reference.costs), (misses, reference.misses), (taken, reference.taken)):
        mine.update({(name, line + delta): v for (name, line), v in theirs.items() if name == fn.name})
    return True


def _outcomes(path: Path, text: str) -> list[tuple[str, bool]] | str:
    try:
        outcomes, diags, _ = testing.run(path, text=text)
    except testing.TestError as e:
        return str(e).splitlines()[0] if str(e) else "les tests ne compilent pas"
    if any(d.level is Level.ERROR for d in diags):
        return "les tests ne compilent pas"
    return [(o.name, o.ok) for o in outcomes]


_BLOCK = re.compile(r"^\s*\.globl (\S+)\n(?:.*\n)*?\s*\.size \1, \.-\1\n", re.MULTILINE)
_COMMENT = re.compile(r"\s*(?:#|//) .*$", re.MULTILINE)


def _same_code(old: str, new: str) -> set[str]:
    """The functions whose code is the same in both assemblies, and that of every function they
    name (calls, addresses), comments aside (they carry the source lines, shifted by a rewrite):
    called on the same data, they give the same result. Empty when anything else differs (the
    data sections, a global's contents)."""

    def split(asm: str) -> tuple[dict[str, str], str]:
        blocks = {m.group(1): _COMMENT.sub("", m.group(0)) for m in _BLOCK.finditer(asm)}
        return blocks, _COMMENT.sub("", _BLOCK.sub("", asm))

    (a, rest_a), (b, rest_b) = split(old), split(new)
    if rest_a != rest_b:
        return set()
    changed = {name for name in a.keys() | b.keys() if a.get(name) != b.get(name)}
    names = re.compile(r"\b(" + "|".join(map(re.escape, sorted(a, key=len, reverse=True))) + r")\b") if a else None
    uses = {name: set(names.findall(block)) - {name} if names else set() for name, block in a.items()}
    while True:  # a function naming a changed one changes too
        more = {name for name, used in uses.items() if name not in changed and used & changed}
        if not more:
            break
        changed |= more
    return set(a) - changed


def _differ(old: Compiled, new: Compiled, name: str, rounding: bool = False) -> str | None:
    """The function called in both versions on its @data: None if they agree, else what differs.
    `rounding`: a float result may differ by TOLERANCE (relative); the gap seen, "≈ 3.1e-07"."""
    a, b = old.harness.get(name), new.harness.get(name)
    if isinstance(a, str) or isinstance(b, str) or a is None or b is None:
        return None if a is None else f"non comparée ({a if isinstance(a, str) else b})"
    fn = old.program.function(name)
    assert fn is not None
    kinds, _, buffers = a
    if 1 in kinds or fn.data.get("threads", 1) > 1:
        return "non comparée (une globale en argument, ou plusieurs threads)"
    if not TARGETS[fn.target].native:
        return "non comparée (une autre cible)"
    reports = []
    with tempfile.TemporaryDirectory(prefix="cpu-lang-advise-") as tmp:
        for tag, compiled in (("a", old), ("b", new)):
            mine = compiled.program.function(name)
            assert mine is not None
            (work := Path(tmp) / tag).mkdir()
            try:
                whole = bench.build_whole(compiled.program, mine, work, text=compiled.asm)
            except bench.BenchError as e:
                return f"non comparée ({str(e)[:200]})"
            try:
                reports.append(benchrun.returned(whole.run(benchrun.VALUES, 1, 1, timeout=120), whole.call))
            except bench.BenchError as e:
                return f"plantage ({e})"
    (ours, buffers_a), (theirs, buffers_b) = reports
    gap = 0.0
    if fn.ret:
        tolerance = TOLERANCE.get(fn.ret, 0.0) if rounding else 0.0
        size = exprs.ELEM_SIZE.get(fn.ret, 8)
        x, y = ours[0][:size], theirs[0][:size]
        if x != y and tolerance > 0.0:  # a float sum cut in parts rounds otherwise
            kind = "<f" if fn.ret == "f32" else "<d"
            u, v = struct.unpack(kind, x)[0], struct.unpack(kind, y)[0]
            gap = abs(u - v) / (abs(u) if abs(u) > 1e-300 else 1.0)
            if not gap <= tolerance:
                return f"résultat {u:.17g}, réécrit {v:.17g} (écart relatif {gap:.1e})"
        elif x != y:
            return f"résultat {int.from_bytes(x, 'little')}, réécrit {int.from_bytes(y, 'little')}"
    if buffers_a != buffers_b:
        at = next(k for k, (u, v) in enumerate(zip(buffers_a, buffers_b, strict=True)) if u != v)
        u, v = buffers_a[at], buffers_b[at]
        which = 0
        while at >= len(buffers[which][1]):
            at -= len(buffers[which][1])
            which += 1
        return f"tampon {which}, octet {at} : {u}, réécrit {v}"
    return f"≈ {gap:.1e}" if gap > 0.0 else None


def _invariant_cond(c: object, kinds: dict[str, str], written: set[str]) -> bool:
    """A test that gives the same answer at each turn: scalars the loop never writes, constants,
    pure operations (no load, no call, no division)."""
    match c:
        case s.Cond(lhs=lhs, rhs=rhs):
            return _invariant_cond(lhs, kinds, written) and _invariant_cond(rhs, kinds, written)
        case s.BoolOp(lhs=lhs, rhs=rhs):
            return _invariant_cond(lhs, kinds, written) and _invariant_cond(rhs, kinds, written)
        case s.Not(cond=inner):
            return _invariant_cond(inner, kinds, written)
        case s.Imm() | s.FloatLit():
            return True
        case _:
            return _invariant(c, kinds, written)


def unswitches(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """A loop whose body tests a condition no turn changes (`if (mode == 1)`, mode a parameter):
    the test once, before, and a copy of the loop in each branch, without it. The branch goes,
    and each copy is simpler (only the code of its side). The loop and the if must print back
    as they are written (reprint.py): no comment inside, no annotation."""
    for f in _own_functions(module):
        if effects.of(f.body).addresses:
            continue  # &x: a call in the loop could change what the test reads
        kinds = _kinds(f)
        for loop in _loops(f.body):
            written = _assigned(loop)
            at = reprint.span(lines, loop)
            if written is None or at is None:
                continue
            for k, st in enumerate(loop.body):
                if not isinstance(st, s.If) or not _invariant_cond(st.cond, kinds, written):
                    continue
                before, after = loop.body[:k], loop.body[k + 1 :]
                then = dataclasses.replace(loop, body=(*before, *st.then, *after))
                other: object = dataclasses.replace(loop, body=(*before, *st.orelse, *after))
                taken: set[str] = set()
                for decl in [n for n in _nodes(other) if isinstance(n, s.VarDecl)]:
                    fresh = _fresh(f, f"{decl.name}_", taken)  # a function's locals: one name each
                    other = _replace(
                        _replace(other, s.Name(decl.name), s.Name(fresh)), decl, dataclasses.replace(decl, name=fresh)
                    )
                assert isinstance(other, (s.Loop, s.For, s.While))
                split = dataclasses.replace(st, then=(then,), orelse=(other,))
                out = reprint.replace(lines, at, (split,))
                if out is None:
                    continue
                text, inserted, removed = out
                title = f"tester {st.cond} une fois, avant la boucle ligne {loop.line} (une copie par branche)"
                yield Rewrite(
                    "unswitching", title, f.name, text, inserted, removed=removed, moved={loop.line: at.start + 1}
                )
                break  # one at a time: the next is proposed once this one is applied


def _harmless(e: object) -> bool:
    """Computing e changes nothing but its value: no store, call, raw code, nor trap."""
    x = effects.of(e)
    return not (x.memory or x.traps)


def _dead_writes(f: s.Function, lines: list[str], shared: set[str]) -> dict[int, str]:
    """Writes no read can see (dataflow.py), line -> what goes there ("" removed, else the line
    rewritten: `var x: u64 = e` whose value nobody reads becomes `var x: u64`). To a fixed point:
    a write read only by removed statements is dead too (`x = a[i] * 3` read by `t = x * x`
    alone, t read by nobody)."""
    du = dataflow.analyze(f)
    if not du.exact:
        return {}

    def removable(d: dataflow.Def) -> bool:
        st = d.node
        if d.var in du.escaped or d.var in shared or not _alone(lines, st):  # type: ignore[arg-type]
            return False  # &x, or a global: read elsewhere
        if isinstance(st, s.Assign):
            return isinstance(st.target, s.Name) and st.op in ("", *PURE_OPS) and _harmless(st.value)
        return (
            isinstance(st, s.VarDecl)
            and st.init is not None
            and st.kind in SCALARS
            and st.pin is None
            and _harmless(st.init)
        )

    candidates = [d for d in du.defs if removable(d)]
    gone: set[int] = set()  # id() of the statements whose reads disappear
    dead: list[dataflow.Def] = []
    changed = True
    while changed:
        changed = False
        for d in candidates:
            if d not in dead and all(id(u.stmt) in gone for u in du.uses_of(d)):
                dead.append(d)
                gone.add(id(d.node))
                changed = True
    out: dict[int, str] = {}
    for d in dead:
        st = d.node
        if isinstance(st, s.Assign):
            out[st.line] = ""
            continue
        assert isinstance(st, s.VarDecl)
        unused = all(id(u.stmt) in gone for u in du.uses if u.var == st.name)
        others_gone = all(o in dead for o in du.defs if o.var == st.name and o is not d)
        if unused and others_gone:
            out[st.line] = ""
        elif not isinstance(st.init, (s.Imm, s.FloatLit)):  # `var x: u64 = 0`: costs nothing, kept
            out[st.line] = _indent(lines[st.line - 1]) + str(dataclasses.replace(st, init=None))
    return out


def _unreachable(f: s.Function, lines: list[str]) -> dict[int, str] | None:
    """Statements after a return, break or continue in the same block: never run. None when
    one of them does not print back as written (its lines are not known)."""
    out: dict[int, str] = {}
    for n in _nodes(f.body):
        if not isinstance(n, tuple) or not n or not all(hasattr(x, "line") for x in n):
            continue
        ends = [k for k, st in enumerate(n) if isinstance(st, (s.Return, s.Break, s.Continue))]
        for st in n[ends[0] + 1 :] if ends else ():
            at = reprint.span(lines, st)
            if at is None:
                return None
            out |= dict.fromkeys(range(at.start, at.end + 1), "")
    return out


def dead_code(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """A write whose value nobody reads (`x = a * b`, x overwritten before any read), computed
    for nothing: removed when computing it changes nothing else (no store, call, assembly, nor
    division that could trap). Statements after a return, a break or a continue: removed. One
    proposal per function; removing a write can make another one dead: proposed next time."""
    for f in _own_functions(module):
        if any(isinstance(n, (s.OverflowMode, s.Label, s.Goto)) for n in _nodes(f.body)):
            continue  # a + that could trap; code reached by a goto
        writes = _dead_writes(f, lines, {g.name for g in module.globals})
        never = _unreachable(f, lines) or {}
        changes = never | {k: v for k, v in writes.items() if k not in never}
        if not changes:
            continue
        parts = []
        if dead := sorted(k for k in writes if k not in never):
            parts.append(f"{len(dead)} écriture(s) morte(s) (ligne {', '.join(map(str, dead))})")
        if never:
            parts.append(f"{len(never)} ligne(s) jamais exécutée(s) (après return / break / continue)")
        gone = sorted(k for k, v in changes.items() if not v)
        text = _edit(lines, {k: [v] if v else [] for k, v in changes.items()}, {})
        yield Rewrite("code mort", f"{f.name} : " + ", ".join(parts), f.name, text, removed=[k + 1 for k in gone])


def _indirect(body: tuple[s.Stmt, ...], i: str, kinds: dict[str, str]) -> Iterator[tuple[str, str]]:
    """(a, idx) of each read `a[j]` of the body after `var j = idx[i]` (j not written again):
    an element of a, at an index read from idx."""
    held = {
        st.name: st.init.base
        for st in body
        if isinstance(st, s.VarDecl) and isinstance(st.init, s.Index) and st.init.field is None
        and st.init.index == s.Name(i)
    }  # fmt: skip
    again = {st.target.ident for st in _nodes(body) if isinstance(st, s.Assign) and isinstance(st.target, s.Name)}
    seen: set[tuple[str, str]] = set()
    for n in _nodes(body):
        if not isinstance(n, s.Index) or n.field is not None:
            continue
        if not isinstance(n.index, s.Name) or n.index.ident not in held or n.index.ident in again:
            continue
        pair = (n.base, held[n.index.ident])
        if pair not in seen:
            seen.add(pair)
            yield pair


def prefetches(module: s.Module, lines: list[str], original: Compiled, ua: Uarch) -> Iterator[Rewrite]:
    """A read `a[j]`, `j = idx[i]`, in a counted loop: its line comes from wherever idx points, the hardware
    prefetchers cannot guess it. A `prefetcht0` of the element D iterations ahead asks for it
    early: it retires at once, its fill buffer waits for the line. D: the memory latency over the
    loop's simulated cycles per iteration (a power of two, 8 to 64). Guarded by `D < n - i`: idx
    is never read past n (and the test cannot wrap: i < n); the prefetch of any address is
    harmless (no fault). x86-64 only (prefetcht0)."""
    if module.target not in (None, "x86_64") or ua.isa != "x86_64":
        return
    for f in _own_functions(module):
        kinds = _kinds(f)
        for loop in _loops(f.body):
            if not isinstance(loop, s.While) or not loop.body:
                continue
            counted = _counted(loop, kinds)
            written = _assigned(loop)
            if counted is None or written is None:
                continue
            i, n = counted
            cycles = original.costs.get((f.name, loop.line))
            first = getattr(loop.body[0], "line", 0)
            if not cycles or not 0 < first <= len(lines):
                continue
            for a, idx in _indirect(loop.body, i, kinds):
                elem, index = kinds.get(a, ""), kinds.get(idx, "")
                if not (elem.startswith("ptr<") and index.startswith("ptr<")) or {a, idx} & written:
                    continue
                size = exprs.ELEM_SIZE.get(elem[4:-1])
                kind = index[4:-1]
                if size is None or kind not in INTEGERS:
                    continue  # a struct element (no lea scale), or an index that is not an integer
                distance = 8
                while distance < 64 and distance * cycles < ua.dram_latency:
                    distance *= 2
                ahead = _fresh(f, "suivant", set())
                read = f"{idx}[{i} + {distance}]"
                indent = _indent(lines[first - 1])
                inner = indent + "    "
                block = [
                    f"{indent}if ({distance} < {n} - {i}) {{",
                    f"{inner}var {ahead}: u64 = " + (read if kind in ("u64", "i64") else f"u64({read})"),
                    f"{inner}prefetcht0 [{a} + {ahead}*{size}]",
                    f"{indent}}}",
                ]
                yield Rewrite(
                    "prefetch",
                    f"précharger {a}[{idx}[{i}]] {distance} itérations en avance (boucle ligne {loop.line})",
                    f.name,
                    _edit(lines, {}, {first: block}),
                    [first] * len(block),
                )


def divisions(module: s.Module, lines: list[str]) -> Iterator[Rewrite]:
    """An unsigned division by a constant in a loop: nothing to rewrite, the compiler already
    multiplies by the inverse (Granlund-Montgomery: mul, shr) or shifts (a power of two). Said
    in one line, so that nobody writes the multiplication by hand."""
    text = "\n".join(lines) + "\n"
    for f in _own_functions(module):
        kinds = _kinds(f)
        seen: set[int] = set()
        for loop in _loops(f.body):
            for st in _nodes(loop.body):
                if not isinstance(st, s.Assign) or st.line in seen or not isinstance(st.target, s.Name):
                    continue
                match st.value:
                    case s.BinOp(op=("/" | "%") as op, rhs=s.Imm(value=d)) if d > 1:
                        pass
                    case _:
                        continue
                kind = kinds.get(st.target.ident, "")
                if not kind.startswith(("u", "i")):
                    continue
                seen.add(st.line)
                if kind.startswith("i") and d & (d - 1) == 0:
                    k = d.bit_length() - 1
                    how = f"un décalage (sar {k}) après avoir ajouté {d - 1} à un nombre négatif"
                    how += ", puis une soustraction" if op == "%" else ""
                elif d & (d - 1) == 0:
                    how = f"un décalage (shr {d.bit_length() - 1})" if op == "/" else f"un masque (and {d - 1})"
                else:
                    how = "une multiplication par l'inverse (mul, shr)" + (
                        ", puis une soustraction" if op == "%" else ""
                    )
                title = f"`{st}` ({f.name}:{st.line}) : déjà {how}, pas de div"
                yield Rewrite("division", title, f.name, text, explanation=True)


def evaluate(path: Path, ua: Uarch, *, kinds: set[str] | None = None) -> list[Advice]:
    """Every rewrite found in the file, compiled, simulated and checked; best gain first."""
    text = path.read_text()
    lines = text.splitlines()
    original = _compile(text, path, ua, None)
    module = parser.parse(text, expand=False, base=path.parent)
    found: list[Rewrite] = [
        *invariants(module, lines),
        *repeated_loads(module, lines),
        *struct_orders(module, lines),
        *inlines(module, lines, original.program),
        *tails(module, lines),
        *unrolls(module, lines),
        *arrays(module, lines),
        *hot_colds(module, lines),
        *niches(module, lines),
        *pure_calls(module, lines),
        *common_subexpressions(module, lines),
        *invariant_loads(module, lines),
        *constants(module, lines),
        *strength_reductions(module, lines),
        *if_conversions(module, lines, original),
        *noaliases(module, lines, path),
        *lookup_tables(module, lines),
        *scalar_replacements(module, lines),
        *cold_paths(module, lines, original),
        *specializations(module, lines),
        *devirtualizations(module, lines),
        *devirtualized_params(module, lines),
        *idioms(module, lines),
        *bit_counts(module, lines),
        *copies(module, lines),
        *vectorizations(module, lines),
        *searches(module, lines),
        *fusions(module, lines),
        *fissions(module, lines, original),
        *interchanges(module, lines),
        *versions(module, lines, path),
        *alignments(module, lines, original),
        *ranges(module, lines, original),
        *range_checks(module, lines, original),
        *unswitches(module, lines),
        *dead_code(module, lines),
        *divisions(module, lines),
        *prefetches(module, lines, original, ua),
        *named_passes(module, lines, path, ua, original),
    ]
    found = [r for r in found if kinds is None or r.kind in kinds]
    tests = _outcomes(path, text) if module.tests else None
    global _JOB  # noqa: PLW0603 (read by the forked workers: nothing to send them)
    _JOB = (found, path, ua, original, tests)
    workers = min(len(found), _workers())
    if workers > 1:  # each rewrite compiled, simulated and checked alone: in parallel
        with multiprocessing.get_context("fork").Pool(workers) as pool:
            out = pool.map(_evaluate_one, range(len(found)), chunksize=1)
    else:
        out = [_evaluate_one(k) for k in range(len(found))]
    _JOB = None
    out.sort(key=lambda a: (a.rewrite.explanation, a.error is not None, a.ok is False, -a.gain))
    return out


type _Job = tuple[list[Rewrite], Path, Uarch, Compiled, list[tuple[str, bool]] | str | None]
_JOB: _Job | None = None


def _workers() -> int:
    """Processes for the rewrites: CPU_LANG_JOBS, or the CPUs this process may run on."""
    if (jobs := os.environ.get("CPU_LANG_JOBS")) is not None:
        return max(1, int(jobs))
    return len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1


def _evaluate_one(k: int) -> Advice:
    """The k-th rewrite of the current evaluation, compiled, simulated and checked."""
    assert _JOB is not None
    found, path, ua, original, tests = _JOB
    rw = found[k]
    advice = Advice(rw)
    if rw.explanation:
        return advice  # nothing compiled, nothing checked
    try:
        named = None if rw.function is None else {rw.function, rw.copy or rw.function}
        if named is not None and rw.callee is not None:
            named |= {rw.callee[0], COPY_LONG}
        new = _compile(rw.text, path, ua, named, original)
    except (AdviseError, parser.ParseError) as e:
        advice.error = str(e)
        return advice
    advice.before, advice.after = _best(original, new, rw)
    if rw.callee is not None:
        advice.before, advice.after = _called(original, new, rw, ua)
    if rw.loop is not None and (cycles := new.costs.get(rw.loop)) is not None:
        advice.created = LoopCost(*rw.loop, cycles)
    if rw.diagnostic is not None:
        advice.checked = "diagnostic, non vérifié"
        return advice
    _check(advice, path, original, new, tests)
    return advice


COPY_LONG = "_copy_long"
COPY_UNIT = {"x86_64": 64, "aarch64": 32}  # bytes per turn of std.mem.copy_u8's first loop


def _called(old: Compiled, new: Compiled, rw: Rewrite, ua: Uarch) -> tuple[LoopCost | None, float | None]:
    """A loop replaced by a call to a std function: the loop's cycles per element before, the
    callee's main loop (its first) brought back to one element of the loop after."""
    assert rw.callee is not None and rw.function is not None and rw.compared is not None
    name, size = rw.callee
    before = old.costs.get((rw.function, rw.compared))
    if not any(fn == name for fn, _ in new.costs):  # x86: its long path, where the loop is
        name = COPY_LONG
    lines = sorted(line for fn, line in new.costs if fn == name)
    if before is None or not lines:
        return None, None
    after = new.costs[(name, lines[0])] * size / COPY_UNIT[ua.isa]
    return LoopCost(rw.function, rw.compared, before), after


def _best(old: Compiled, new: Compiled, rw: Rewrite) -> tuple[LoopCost | None, float | None]:
    """The loop the rewrite changes most (its cycles per iteration before, after)."""
    best: tuple[LoopCost | None, float | None] = (None, None)
    for (name, line), cycles in old.costs.items():
        if rw.function is not None and name != rw.function:
            continue
        if rw.compared is not None and line != rw.compared:
            continue
        after = new.costs.get((rw.copy or name, rw.moved.get(line, rw.new_line(line))))
        if after is None or (rw.kind == "tail" and abs(after - cycles) < 1e-9):
            continue  # a tail call changes only the loops on the way to it: not the others
        if rw.unrolled is not None and (name, line) == rw.unrolled[:2]:
            after /= rw.unrolled[2]  # an iteration does `factor` elements: compared per element
        if rw.split is not None and (name, line) == (rw.function, rw.split[0]):
            after = sum(new.costs.get((name, k), 0.0) for k in rw.split)  # the two loops after, one before
        if rw.fused is not None and (name, line) == (rw.function, rw.fused[0]):
            cycles = cycles + old.costs.get((name, rw.fused[1]), 0.0)  # noqa: PLW2901 (two loops before, one after)
        if best[0] is None or abs(cycles - after) > abs(best[0].cycles - (best[1] or 0.0)):
            best = (LoopCost(name, line, cycles), after)
    return best


def _check(
    advice: Advice, path: Path, old: Compiled, new: Compiled, tests: list[tuple[str, bool]] | str | None
) -> None:
    done: list[str] = []
    if tests is not None:
        after = _outcomes(path, advice.rewrite.text)
        if isinstance(tests, str) or isinstance(after, str):
            done.append(f"tests non exécutés ({after if isinstance(after, str) else tests})")
        else:
            broken = [n for (n, ok), (_, ok2) in zip(tests, after, strict=False) if ok and not ok2]
            if broken:
                advice.ok, advice.checked = False, f"✘ test « {broken[0]} »"
                return
            done.append(f"{len(after)} test(s)")
    if not advice.rewrite.layout:
        compared = 0
        gaps: list[str] = []
        same = _same_code(old.asm, new.asm)
        for name in old.harness:
            why = None if name in same else _differ(old, new, name, advice.rewrite.rounding)
            if why is not None and why.startswith("≈"):
                gaps.append(f"{name} {why}")
                why = None
            if why is not None and not why.startswith("non comparée"):
                advice.ok, advice.checked = False, f"✘ {name} : {why}"
                return
            compared += why is None
        if compared:
            unchanged = len(same & old.harness.keys())
            done.append(
                f"{compared} fonction(s) sur leurs @data" + (f" ({unchanged} au même code)" if unchanged else "")
            )
        if gaps:
            done.append("écart relatif " + ", ".join(gaps))
    advice.ok = bool(done) or None
    advice.checked = "✔ " + ", ".join(done) if done else "non vérifiée (ni test, ni @data)"
    if advice.rewrite.layout and not done:
        advice.checked = "non vérifiée : sans test (la disposition change le sens des octets de @data)"


def diff(path: Path, advice: Advice) -> list[str]:
    old = path.read_text().splitlines()
    new = advice.rewrite.text.splitlines()
    return list(difflib.unified_diff(old, new, f"{path.name}", f"{path.name} (réécrit)", n=1, lineterm=""))
