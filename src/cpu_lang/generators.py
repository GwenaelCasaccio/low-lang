"""Stackless generators (#65, docs/conception-coroutines.md): `gen fn` and `yield`.

    gen fn range(a: u64, b: u64) -> u64 {        for (x in range(0, n)) {
        var i: u64 = a                               s += x
        while (i < b) {                          }
            yield i
            i += 1
        }
    }

`for (x in range(0, n))` is fused: the generator's body is copied in place of the loop, its
parameters become variables set from the arguments, its variables are renamed (`range.1.i`),
and each `yield e` becomes `x = e` followed by a copy of the loop's body. In that copy `break`
jumps past the whole generator, `continue` just after the yield; a `return` of the generator
(alone: it yields its values) jumps past it too. No frame, no state, no call: the loop is the
one written by hand, and the assembly says so. The loop's body is copied once per yield: the
cost shows in the assembly (`corps copié 3 fois`).

Done on the module as written (after generics, enums and distinct types: a yield's type is a
base type), before the comptime expansion. The generators themselves are then dropped: nothing
calls them. Their frames and `next(&g)` (a state machine) come later (steps 3 and 4)."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from cpu_lang import slices
from cpu_lang import syntax as s
from cpu_lang.inline import _declared, _renamed

PARTS = ("ptr", "len")  # of a slice: `a.len` is one name, renamed with a
MAX_COPIES = 4  # a generator with more yields copies the loop's body more: a warning past this


class GeneratorError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _walk(node: object) -> list[object]:
    out: list[object] = [node]
    if isinstance(node, tuple):
        for x in node:
            out += _walk(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for fl in dataclasses.fields(node):
            out += _walk(getattr(node, fl.name))
    return out


def _is_stmts(value: object) -> bool:
    return isinstance(value, tuple) and all(
        dataclasses.is_dataclass(x) and hasattr(x, "line") and not isinstance(x, (s.Expect, s.Cond)) for x in value
    )


def _map_bodies(
    st: s.Stmt, f: Callable[[tuple[s.Stmt, ...]], tuple[s.Stmt, ...]], into: Callable[[s.Stmt], bool]
) -> s.Stmt:
    """st with f applied to each block it holds (if, match arms, loop bodies), when into(st)."""
    if not into(st):
        return st
    changes: dict[str, object] = {}
    for fl in dataclasses.fields(st):
        v = getattr(st, fl.name)
        if fl.name == "arms":
            changes[fl.name] = tuple(dataclasses.replace(a, body=f(a.body)) for a in v)
        elif v and _is_stmts(v):
            changes[fl.name] = f(v)
    return dataclasses.replace(st, **changes) if changes else st  # type: ignore[arg-type]


def _everywhere(st: s.Stmt) -> bool:
    return True


LOOPS = (s.While, s.For, s.Loop, s.ForEach, s.GenFor, s.Defer)


def _same_loop(st: s.Stmt) -> bool:
    """A break or continue in here still belongs to the loop around: not in an inner loop."""
    return not isinstance(st, LOOPS)


@dataclass
class _Fuser:
    gens: dict[str, s.Function]
    structs: frozenset[str]
    copies: dict[str, int] = field(default_factory=dict)
    notes: list[tuple[int, str]] = field(default_factory=list)  # (line, what the assembly says)

    def body(self, body: tuple[s.Stmt, ...], stack: tuple[str, ...]) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        for st in body:
            if isinstance(st, s.GenFor):
                out += self.fuse(st, stack)
            else:
                out.append(_map_bodies(st, lambda b: self.body(b, stack), _everywhere))
        return tuple(out)

    def fuse(self, loop: s.GenFor, stack: tuple[str, ...]) -> list[s.Stmt]:
        name, line = loop.call.fn, loop.line
        g = self.gens.get(name)
        if g is None:
            raise GeneratorError(f"{loop} : {name} n'est pas un générateur (gen fn)", line)
        if name in stack:
            raise GeneratorError(f"{loop} : {name} se fusionne dans lui-même ; un générateur n'est pas récursif", line)
        if len(loop.call.args) != len(g.params):
            raise GeneratorError(f"{loop} : {name} attend {len(g.params)} arguments", line)
        if loop.expects:
            raise GeneratorError(f"{loop} : @expect se place devant une boucle du générateur {name}", line)
        k = self.copies[name] = self.copies.get(name, 0) + 1
        tag = f"{name}.{k}"
        names = {n: f"{tag}.{n}" for n in _declared(g.body) | {p.name for p in g.params}}
        kinds = {n.name: n.kind for n in _walk(g.body) if isinstance(n, s.VarDecl)} | {p.name: p.kind for p in g.params}
        names |= {f"{n}.{part}": f"{names[n]}.{part}" for n in kinds if slices.elem(kinds[n]) for part in PARTS}
        var, end = f"{tag}.{loop.var}", f"{tag}.fin"
        yields = [n for n in _walk(g.body) if isinstance(n, s.Yield)]
        state = {"yield": 0, "end": False, "var": False}
        written = any(  # x set or its address taken in the loop: x is a variable of its own
            (isinstance(n, s.Assign) and n.target == s.Name(loop.var)) or n == s.Ref(s.Name(loop.var))
            for n in _walk(loop.body)
        )

        def jump(label: str, at: int) -> s.Instr:
            return s.Instr("jmp", (s.Name(label),), at)

        def leave(body: tuple[s.Stmt, ...], after: str, used: set[str]) -> tuple[s.Stmt, ...]:
            """The loop's body: its own break and continue become jumps out of the generator."""
            out: list[s.Stmt] = []
            for st in body:
                if isinstance(st, s.Break):
                    used.add(end)
                    out.append(jump(end, st.line))
                elif isinstance(st, s.Continue):
                    used.add(after)
                    out.append(jump(after, st.line))
                else:
                    out.append(_map_bodies(st, lambda b: leave(b, after, used), _same_loop))
            return tuple(out)

        def at_yields(body: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
            out: list[s.Stmt] = []
            for st in body:
                if isinstance(st, s.Yield):
                    state["yield"] += 1
                    n = state["yield"]
                    after = f"{tag}.suite{n}"
                    own = {d: f"{d}.{n}" for d in _declared(loop.body)} if len(yields) > 1 else {}
                    if own:
                        declared_slices = [
                            d.name for d in _walk(loop.body) if isinstance(d, s.VarDecl) and slices.elem(d.kind)
                        ]
                        own |= {f"{d}.{part}": f"{own[d]}.{part}" for d in declared_slices for part in PARTS}
                    used: set[str] = set()
                    value = st.value
                    if isinstance(value, s.Name) and value.ident in names.values() and not written:
                        x, set_x = value.ident, []  # x is that variable of the generator: no copy
                    else:
                        x, set_x = var, [s.Assign(s.Name(var), "", value, st.line)]
                        state["var"] = True
                    parts = {f"{loop.var}.{part}": f"{x}.{part}" for part in PARTS if slices.elem(g.ret)}
                    copy = leave(_renamed(loop.body, {loop.var: x, **parts, **own}), after, used)
                    state["end"] = state["end"] or end in used
                    out += [*set_x, *copy]
                    if after in used:
                        out.append(s.Label(after, st.line))
                elif isinstance(st, s.Return):
                    state["end"] = True
                    out.append(jump(end, st.line))
                else:
                    out.append(_map_bodies(st, at_yields, _everywhere))
            return tuple(out)

        set_in_gen = {n.target.ident for n in _walk(g.body) if isinstance(n, s.Assign) and isinstance(n.target, s.Name)}
        bases = {n.base for n in _walk(g.body) if isinstance(n, (s.Index, s.Range))}
        constants = {  # a parameter never set, given a constant: the constant itself (cmp v, 500)
            names[p.name]: a
            for p, a in zip(g.params, loop.call.args, strict=True)
            if isinstance(a, s.Imm) and p.name not in set_in_gen and p.name not in bases
        }
        params = [
            s.VarDecl(names[p.name], p.kind, line, init=a)
            for p, a in zip(g.params, loop.call.args, strict=True)
            if names[p.name] not in constants
        ]
        body = _renamed(g.body, names)
        if constants:
            body = _rebuilt(body, lambda n: constants.get(n.ident) if isinstance(n, s.Name) else None)  # type: ignore[assignment]
        copied = self.body(at_yields(body), (*stack, name))
        if copied and copied[-1] == jump(end, copied[-1].line):
            copied = copied[:-1]  # the last return: the end follows
            state["end"] = any(isinstance(n, s.Instr) and n == jump(end, n.line) for n in _walk(copied))
        note = f"for ({loop.var} in {loop.call}) : fusionné, aucune frame"
        if len(yields) > 1:
            note += f" ; corps copié {len(yields)} fois (un par yield de {name})"
        if len(yields) > MAX_COPIES:
            note += f" ; au-delà de {MAX_COPIES}, next(&g) garde un seul corps (une frame, un appel)"
        self.notes.append((line, note))
        tail = [s.Label(end, line)] if state["end"] else []
        declared = [s.VarDecl(var, g.ret or "u64", line)] if state["var"] else []
        return [*params, *declared, *copied, *tail]


def fuse(module: s.Module) -> s.Module:
    """The module, each `for (x in g(...))` fused and the generators dropped; GeneratorError."""
    gens = {f.name: f for f in module.functions if f.generator}
    bodies = [(f.name, f.body, f.generator) for f in module.functions] + [(t.name, t.body, False) for t in module.tests]
    if not gens:
        _frames(module, gens)  # ptr<total.frame>, total not a generator
        for _, body, _ in bodies:
            for n in _walk(body):
                if isinstance(n, s.Yield):
                    raise GeneratorError(f"{n} : seulement dans le corps d'un gen fn", n.line)
                if isinstance(n, s.GenFor):
                    raise GeneratorError(f"{n} : {n.call.fn} n'est pas un générateur (gen fn)", n.line)
        return module
    structs = frozenset(st.name for st in module.structs)
    for g in gens.values():
        kind = g.ret or ""
        if kind.startswith("[") or kind in structs:
            raise GeneratorError(
                f"gen fn {g.name} -> {kind} : yield rend une valeur en registre ; rends un pointeur", g.line
            )
        for n in _walk(g.body):
            if isinstance(n, s.Return) and n.value is not None:
                raise GeneratorError(
                    f"{g.name} : un générateur rend ses valeurs par yield ; `return` seul le termine", n.line
                )
    for owner, body, generator in bodies:
        for st in _walk(body):
            if isinstance(st, s.Yield) and not generator:
                raise GeneratorError(
                    f"{st} : seulement dans le corps d'un gen fn (sans pile), pas dans {owner}", st.line
                )
        _no_plain_call(body, gens)
    module = dataclasses.replace(
        module,
        functions=[
            f if f.generator else dataclasses.replace(f, body=_flattened(f.body, gens)) for f in module.functions
        ],
    )
    fuser = _Fuser(gens, structs)
    functions = []
    for f in module.functions:
        if not f.generator:
            fuser.notes = []
            body = fuser.body(f.body, ())
            functions.append(dataclasses.replace(f, body=body, fused=tuple(n for _, n in fuser.notes)))
    tests = [dataclasses.replace(t, body=fuser.body(t.body, ())) for t in module.tests]
    module = dataclasses.replace(module, functions=functions, tests=tests)
    framed = _frames(module, gens)
    if not framed:
        return module
    machines: dict[str, _Machine] = {}
    for x in sorted(framed):
        g = gens[x]
        if slices.elem(g.ret):
            raise GeneratorError(
                f"gen fn {x} -> {g.ret} : next(&g) ne rend pas encore une tranche ; parcours-le par for", g.line
            )
        option = "Option__" + re.sub(r"\W+", "_", g.ret or "").strip("_")
        if option not in structs:
            raise GeneratorError(
                f"gen fn {x} : next(&g) rend un Option<{g.ret}> ; import std.option, et écris-le "
                f"(var r: Option<{g.ret}> = next(&g))",
                g.line,
            )
        machines[x] = _machine(g, fuser.body(g.body, (x,)), option)
    callers = _Callers(machines, gens, any(f.name == "next" for f in module.functions))
    functions = [
        dataclasses.replace(f, body=callers.body(f.body, {p.name: p.kind for p in f.params})) for f in module.functions
    ]
    tests = [dataclasses.replace(t, body=callers.body(t.body, {})) for t in module.tests]
    return dataclasses.replace(
        module,
        functions=[*functions, *(m.function for m in machines.values())],
        tests=tests,
        structs=[*module.structs, *(m.struct for m in machines.values())],
    )


def _flattened(body: tuple[s.Stmt, ...], gens: dict[str, s.Function]) -> tuple[s.Stmt, ...]:
    """`@opt(flatten(g))`, g the frame of a generator that one loop reads from its first value on:

        var g: range.frame = range(0, n)          for (x in range(0, n)) { ... }
        while (var x = next(&g)) { ... }

    the same values in the same order, so the loop on the right, fused. The frame made in the block
    of the loop, before it, and named nowhere else: otherwise left as it is, optflat.py says why."""
    asked = [
        a.ident
        for m in _walk(body)
        if isinstance(m, s.OptMode)
        for p in _walk(m)
        if isinstance(p, s.OptPass) and p.name == "flatten" and len(p.args) == 1 and not p.limits
        for a in p.args
        if isinstance(a, s.Name)
    ]
    for g in dict.fromkeys(asked):
        new = _read_by_one_loop(body, g, gens)
        if new is None:
            continue
        body, x = new
        made = f"{x} fondu dans la boucle, aucune frame"

        def done(n: object, g: str = g, made: str = made) -> object | None:
            mine = isinstance(n, s.OptPass) and n.name == "flatten" and n.args == (s.Name(g),)
            return dataclasses.replace(n, made=made) if mine else None  # type: ignore[type-var]

        body = _rebuilt(body, done)  # type: ignore[assignment]
    return body


def _read_by_one_loop(
    body: tuple[s.Stmt, ...], g: str, gens: dict[str, s.Function]
) -> tuple[tuple[s.Stmt, ...], str] | None:
    """The body with the loop that reads g written `for (x in gen(...))`, and the generator's name."""

    def mentions(node: object, v: str) -> int:
        if isinstance(node, tuple):
            return sum(mentions(x, v) for x in node)
        if isinstance(node, s.OptMode) or not dataclasses.is_dataclass(node):
            return 0
        here = {getattr(node, part, None) for part in ("ident", "base")}
        mine = any(isinstance(n, str) and (n == v or n.startswith(f"{v}.")) for n in here)
        return mine + sum(mentions(getattr(node, fl.name), v) for fl in dataclasses.fields(node))

    found: list[str] = []

    def block(stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        made = next((k for k, st in enumerate(stmts) if isinstance(st, s.VarDecl) and st.name == g), None)
        if made is None:
            return tuple(_map_bodies(st, block, _everywhere) for st in stmts)
        frame = stmts[made]
        assert isinstance(frame, s.VarDecl)
        call = frame.init
        if not (isinstance(call, s.FnCall) and call.fn in gens and frame.kind == f"{call.fn}.frame"):
            return stmts
        for k in range(made + 1, len(stmts)):
            loop = stmts[k]
            if not (isinstance(loop, s.For) and isinstance(got := loop.init, s.Assign) and loop.step == got):
                continue
            o = got.target
            if got.value != s.FnCall("next", (s.Ref(s.Name(g)),)) or not isinstance(o, s.Name) or loop.expects:
                continue
            option = next((j for j in range(made + 1, k) if getattr(stmts[j], "name", None) == o.ident), None)
            value = s.Name(f"{o.ident}.Some")
            uses = sum(n == value for n in _walk(loop.body))
            tested = isinstance(c := loop.cond, s.Cond) and c.lhs == s.Name(f"{o.ident}.tag") and c.op == "=="
            if (
                option is None
                or not tested
                or mentions(body, g) != 2  # the call before the loop, and the one at its end
                or mentions(loop.body, o.ident) != uses
                or mentions(body, o.ident) != uses + 3  # and the two results, the test
            ):
                return stmts
            params = gens[call.fn].params
            if len(params) != len(call.args):
                return stmts
            between = stmts[made + 1 : k]
            before, args = [], []
            for p, a in zip(params, call.args, strict=True):
                if isinstance(a, s.Imm) or (isinstance(a, s.Name) and not _changed(between, a.ident)):
                    args.append(a)
                else:  # computed where the frame was made
                    args.append(s.Name(f"{g}.{p.name}"))
                    before.append(s.VarDecl(f"{g}.{p.name}", p.kind, frame.line, init=a))
            x = o.ident.partition("__o")[0]
            if mentions(loop.body, x):  # another x, read in the loop
                x = f"{o.ident}.x"
            names = {value.ident: x}
            new = s.GenFor(x, dataclasses.replace(call, args=tuple(args)), _renamed(loop.body, names), (), loop.line)
            found.append(call.fn)
            kept = tuple(st for j, st in enumerate(stmts[made + 1 : k], made + 1) if j != option)
            return (*stmts[:made], *before, *kept, new, *stmts[k + 1 :])
        return stmts

    new = block(body)
    return (new, found[0]) if found else None


def _changed(stmts: tuple[s.Stmt, ...], v: str) -> bool:
    """v may change: assigned, its address taken, or a statement written by hand."""
    for n in _walk(stmts):
        if isinstance(n, s.Assign) and v in _reads(n.target) and not isinstance(n.target, s.Index):
            return True
        if n == s.Ref(s.Name(v)) or isinstance(n, s.Instr):
            return True
    return False


def _no_plain_call(body: tuple[s.Stmt, ...], gens: dict[str, s.Function]) -> None:
    """A generator is run by a for loop: called anywhere else, it is an error."""

    def visit(node: object, line: int) -> None:
        made = (  # var g: range.frame = range(0, n), g = range(0, n): a frame made (checked by _Callers)
            node.init if isinstance(node, s.VarDecl) and node.kind.endswith(".frame")
            else node.value if isinstance(node, s.Assign) and isinstance(node.target, s.Name) and node.op == ""
            else None
        )  # fmt: skip
        if isinstance(made, s.FnCall) and made.fn in gens:
            visit(made.args, line)
            return
        if isinstance(node, s.GenFor):
            for a in node.call.args:
                visit(a, node.line)
            visit(node.body, node.line)
            return
        line = getattr(node, "line", line) if isinstance(getattr(node, "line", None), int) else line
        if isinstance(node, s.FnCall) and node.fn in gens:
            raise GeneratorError(
                f"{node} : {node.fn} est un générateur ; il se parcourt, for (x in {node}) {{ ... }}", line
            )
        if isinstance(node, tuple):
            for x in node:
                visit(x, line)
        elif dataclasses.is_dataclass(node) and not isinstance(node, type):
            for fl in dataclasses.fields(node):
                visit(getattr(node, fl.name), line)

    visit(body, 0)


# --- frames and next(&g): a state machine (steps 3 and 4) ------------------------------------------

FRAME = "gen.frame"  # the parameter of X__next: the frame it resumes
STATE = "state"  # the frame's field holding where to resume: 0 start, k after yield k, past the table: done


@dataclass
class _Node:
    uses: set[str]
    defs: set[str]
    succ: list[int]


class _Liveness:
    """Backward liveness over the generator's body, statement by statement: which variables a
    yield must keep in the frame (live after it), and which the start needs (live at entry)."""

    def __init__(self, body: tuple[s.Stmt, ...], variables: set[str], name: str) -> None:
        self.vars, self.name = variables, name
        self.nodes: list[_Node] = []
        self.labels: dict[str, int] = {}
        self.yields: dict[int, int] = {}  # id(Yield) -> node
        self.exit = self.node(set(), set(), [])
        self.entry = self.block(body, self.exit, self.exit, self.exit)
        for label, k in self.labels.items():
            if not self.nodes[k].succ:
                raise GeneratorError(f"{name} : l'étiquette {label} n'est pas dans le corps", 0)
        self.live_in = [set[str]() for _ in self.nodes]
        changed = True
        while changed:
            changed = False
            for k in reversed(range(len(self.nodes))):
                n = self.nodes[k]
                out = set().union(*(self.live_in[j] for j in n.succ)) if n.succ else set()
                new = n.uses | (out - n.defs)
                if new != self.live_in[k]:
                    self.live_in[k], changed = new, True

    def live_out(self, k: int) -> set[str]:
        return set().union(*(self.live_in[j] for j in self.nodes[k].succ)) & self.vars

    def node(self, uses: set[str], defs: set[str], succ: list[int]) -> int:
        self.nodes.append(_Node(uses & self.vars, defs & self.vars, succ))
        return len(self.nodes) - 1

    def label(self, name: str) -> int:
        if name not in self.labels:
            self.labels[name] = self.node(set(), set(), [])
        return self.labels[name]

    def block(self, body: tuple[s.Stmt, ...], nxt: int, brk: int, cont: int) -> int:
        entry = nxt
        for st in reversed(body):
            entry = self.stmt(st, entry, brk, cont)
        return entry

    def stmt(self, st: s.Stmt, nxt: int, brk: int, cont: int) -> int:
        match st:
            case s.VarDecl():
                return self.node(_reads(st.init), {st.name}, [nxt])
            case s.Assign(target=s.Name(v)) if st.op == "":
                return self.node(_reads(st.value), {v}, [nxt])
            case s.Assign():
                return self.node(_reads(st.target) | _reads(st.value), set(), [nxt])
            case s.Yield():
                k = self.node(_reads(st.value), set(), [nxt])
                self.yields[id(st)] = k
                return k
            case s.Return():
                return self.node(_reads(st.value), set(), [self.exit])
            case s.Break():
                return self.node(set(), set(), [brk])
            case s.Continue():
                return self.node(set(), set(), [cont])
            case s.Label(name=n):
                k = self.label(n)
                self.nodes[k].succ = [nxt]
                return k
            case s.Instr(mnemonic="jmp", operands=(s.Name(target),)):
                return self.node(set(), set(), [self.label(target)])
            case s.If():
                then = self.block(st.then, nxt, brk, cont)
                orelse = self.block(st.orelse, nxt, brk, cont)
                return self.node(_reads(st.cond), set(), [then, orelse])
            case s.While():
                head = self.node(_reads(st.cond), set(), [])
                self.nodes[head].succ = [self.block(st.body, head, nxt, head), nxt]
                return head
            case s.For():
                head = self.node(_reads(st.cond), set(), [])
                step = self.stmt(st.step, head, nxt, head)
                self.nodes[head].succ = [self.block(st.body, step, nxt, step), nxt]
                return self.stmt(st.init, head, brk, cont)
            case s.Match():
                arms = [self.block(a.body, nxt, brk, cont) for a in st.arms]
                return self.node(_reads(st.value), set(), [*arms, nxt])
            case s.ComptimeFor():
                head = self.node(set(), set(), [])
                self.nodes[head].succ = [self.block(st.body, head, nxt, head), nxt]
                return head
            case s.CallStmt() | s.Instr() | s.OverflowMode() | s.BoundsMode() | s.OptMode() | s.ComptimeLet():
                return self.node(_reads(st), set(), [nxt])
        raise GeneratorError(f"{self.name} : {type(st).__name__.lower()} pas encore dans un générateur repris par next",
                             getattr(st, "line", 0))  # fmt: skip


def _reads(node: object) -> set[str]:
    out: set[str] = set()
    for n in _walk(node):
        if isinstance(n, s.Name):
            out.add(n.ident)
        elif isinstance(n, (s.Index, s.Range)):
            out.add(n.base)
    return out


def _in_frame(body: tuple[s.Stmt, ...], arrays: frozenset[str], frame: str = FRAME) -> tuple[s.Stmt, ...]:
    """`stack[top]` of an array kept in the frame: `gen.frame[0].stack[top]`, in place. Its address
    (passed to a function, &stack[k]) holds from one next to the other: a frame is never copied."""

    def visit(n: object) -> object | None:
        match n:
            case s.Index(base, index, field) if base in arrays:
                return s.Chained(s.Index(frame, s.Imm(0), base), index, field)
            case s.Name(v) if v in arrays:
                return s.Ref(s.Chained(s.Index(frame, s.Imm(0), v), s.Imm(0)))
        return None

    return _rebuilt(body, visit)  # type: ignore[return-value]


def _size(kind: str) -> int:
    from cpu_lang.exprs import ELEM_SIZE  # noqa: PLC0415

    return ELEM_SIZE.get(kind, 8)


@dataclass(frozen=True)
class Kind:
    """What a resumable function is: a generator resumed by next (Option.Some(v) at each yield,
    Option.None at the end) or an async fn polled by poll (asyncs.py: pending at each await, its
    value at the end)."""

    suffix: str  # range__next, read__poll
    frame: str  # the parameter: the frame it resumes
    suspend: Callable[[s.Yield], s.Expr]  # what it returns where it stops
    finish: Callable[[s.Expr | None], s.Expr]  # at a return (its value) or the end (None)
    past: s.Expr  # past the table: done already
    what: str  # "générateur", "async"
    point: str  # "yield", "await"


GENERATOR = Kind(
    "__next",
    FRAME,
    lambda y: s.FnCall("Option.Some", (y.value,)),
    lambda _: s.Name("Option.None"),
    s.Name("Option.None"),
    "générateur",
    "yield",
)


@dataclass
class _Machine:
    """X__next and the frame X.frame of one generator."""

    gen: s.Function
    fields: tuple[tuple[str, str], ...]  # (variable, type), the state, then the arrays
    entry: tuple[str, ...]  # what the start reads: the parameters set when the frame is made
    function: s.Function
    struct: s.Struct


def _machine(
    g: s.Function,
    body: tuple[s.Stmt, ...],
    option: str,
    kind: Kind = GENERATOR,
    extra: tuple[tuple[str, str, str], ...] = (),
) -> _Machine:
    """`extra`: fields of the frame the body reaches itself, after the others: (name, type, why)."""
    kinds = {p.name: p.kind for p in g.params}
    for n in _walk(body):
        if isinstance(n, s.VarDecl):
            if kinds.get(n.name, n.kind) != n.kind:
                raise GeneratorError(f"{g.name} : {n.name} déclarée deux fois, de deux types", n.line)
            kinds[n.name] = n.kind
    if STATE in kinds:
        raise GeneratorError(f"{g.name} : '{STATE}' nomme le champ d'état de la frame ; renomme la variable", g.line)
    live = _Liveness(body, set(kinds), g.name)
    yields = [n for n in _walk(body) if isinstance(n, s.Yield)]
    if len(yields) > 250:
        raise GeneratorError(f"{g.name} : plus de 250 {kind.point}, l'état tient dans un u8", g.line)
    saved = {id(y): live.live_out(live.yields[id(y)]) for y in yields}
    entry = live.live_in[live.entry] & set(kinds)
    kept = entry.union(*saved.values())
    addressed = {n.target.ident for n in _walk(body) if isinstance(n, s.Ref) and isinstance(n.target, s.Name)}
    for v in sorted(kept & addressed):
        raise GeneratorError(f"{g.name} : &{v}, mais {v} traverse un {kind.point} : son adresse ne survit pas à "
                             "la reprise", g.line)  # fmt: skip
    for v in sorted(kept):
        if kinds[v].startswith("slice<"):
            raise GeneratorError(f"{g.name} : {v}: {kinds[v]} traverse un {kind.point} ; la frame garde des "
                                 "scalaires et des tableaux, pas une tranche", g.line)  # fmt: skip
    arrays = sorted(v for v in kept if kinds[v].startswith("["))
    if arrays:  # in the frame all along: read and written there, never copied
        body = _in_frame(body, frozenset(arrays), kind.frame)
        saved = {
            id(y): saved[i] for y, i in zip((n for n in _walk(body) if isinstance(n, s.Yield)), saved, strict=True)
        }
        yields = [n for n in _walk(body) if isinstance(n, s.Yield)]
    order = sorted(kept - set(arrays), key=lambda v: (-_size(kinds[v]), [p.name for p in g.params].count(v) == 0, v))
    # the arrays last: the scalars and the state stay at short offsets
    fields = (*((v, kinds[v]) for v in order), (STATE, "u8"), *((v, kinds[v]) for v in arrays),
              *((v, k) for v, k, _ in extra))  # fmt: skip
    written = {n.target.ident for n in _walk(body) if isinstance(n, s.Assign) and isinstance(n.target, s.Name)}
    written |= {n.name for n in _walk(body) if isinstance(n, s.VarDecl)}

    def at(field: str) -> s.Index:
        return s.Index(kind.frame, s.Imm(0), field)

    def loads(names: set[str], line: int) -> list[s.Stmt]:
        return [s.Assign(s.Name(v), "", at(v), line) for v in order if v in names]

    def done(line: int, value: s.Expr | None = None) -> list[s.Stmt]:
        return [s.Assign(at(STATE), "", s.Imm(len(yields) + 1), line), s.Return(kind.finish(value), line)]

    count = {"k": 0}

    def lower(stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        for st in stmts:
            if isinstance(st, s.VarDecl):
                if st.init is not None and st.name not in arrays:
                    out.append(s.Assign(s.Name(st.name), "", st.init, st.line))
            elif isinstance(st, s.Yield):
                count["k"] += 1
                k, keep = count["k"], saved[id(st)]
                out += [s.Assign(at(v), "", s.Name(v), st.line) for v in order if v in keep and v in written]
                out += [
                    s.Assign(at(STATE), "", s.Imm(k), st.line),
                    s.Return(kind.suspend(st), st.line),
                    s.Label(f"{g.name}.reprise{k}", st.line),
                    *loads(keep, st.line),
                ]
            elif isinstance(st, s.Return):
                out += done(st.line, st.value)
            elif isinstance(st, s.For) and isinstance(st.init, s.VarDecl) and st.init.init is not None:
                head = s.Assign(s.Name(st.init.name), "", st.init.init, st.line)  # declared at the top
                out.append(_map_bodies(dataclasses.replace(st, init=head), lower, _everywhere))
            else:
                out.append(_map_bodies(st, lower, _everywhere))
        return tuple(out)

    lowered = lower(body)
    frame = f"{g.name}.frame"
    end = g.body[-1].line if g.body else g.line
    labels = (f"{g.name}.debut", *(f"{g.name}.reprise{k}" for k in range(1, len(yields) + 1)))
    decls = [s.VarDecl(v, k, g.line) for v, k in kinds.items() if v not in arrays]
    head = [
        *decls,
        s.Goto(at(STATE), labels, g.line),
        s.Return(kind.past, g.line),  # past the table: done
        s.Label(labels[0], g.line),
        *loads(entry, g.line),
    ]
    states = " · ".join(["0 début", *(f"{k} après le {kind.point} l.{y.line}" for k, y in enumerate(yields, 1)),
                         f"{len(yields) + 1} fini"])  # fmt: skip
    notes = (f"{kind.what} {g.name} : machine à états, {len(yields)} point(s) de reprise ; {frame}.{STATE} : {states}",)
    function = dataclasses.replace(
        g,
        name=f"{g.name}{kind.suffix}",
        params=(s.Param(kind.frame, f"ptr<{frame}>", g.line, mut=True),),
        body=(*head, *lowered, *done(end)),
        ret=option,
        generator=False,
        asynchronous=False,
        expects=(),
        fused=notes,
        inline=False,
    )
    lines = {id(y): y.line for y in yields}
    why = {}
    for v in [*order, *arrays]:
        at_lines = sorted(lines[i] for i, keep in saved.items() if v in keep)
        parts = (["paramètre, lu au début"] if v in entry else []) + (
            [f"vivante au {kind.point} l.{', l.'.join(map(str, at_lines))}"] if at_lines else []
        )
        why[v] = " ; ".join(parts)
    why[STATE] = states
    why |= {v: w for v, _, w in extra}
    dropped = sorted(set(kinds) - kept)
    title = f"frame {'du générateur' if kind is GENERATOR else 'de l’async fn'} {g.name} (ligne {g.line})" + (
        f" ; hors de la frame : {', '.join(dropped)}" if dropped else ""
    )
    struct = s.Struct(frame, fields, g.line, frame=(title, tuple(why.items())))
    return _Machine(g, fields, tuple(v for v in order if v in entry), function, struct)


def _rebuilt(node: object, f: Callable[[object], object | None]) -> object:
    """node with f applied bottom-up wherever it returns something (None: keep)."""
    if isinstance(node, tuple):
        return tuple(_rebuilt(x, f) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        changes = {}
        for fl in dataclasses.fields(node):
            v = getattr(node, fl.name)
            new = _rebuilt(v, f)
            if new is not v:
                changes[fl.name] = new
        if changes:
            node = dataclasses.replace(node, **changes)
    out = f(node)
    return node if out is None else out


def _frame_of(kind: str) -> str | None:
    """`range.frame`, `ptr<range.frame>`, `[range.frame; 4]`: range."""
    m = re.fullmatch(r"(?:ptr<|\[)?(\w+)\.frame(?:>|; *\w+\])?", kind)
    return m.group(1) if m else None


@dataclass
class _Callers:
    machines: dict[str, _Machine]
    gens: dict[str, s.Function]
    has_next: bool  # the program defines its own `next` (or `poll`): left alone
    verb: str = "next"
    suffix: str = "__next"
    what: str = "de générateur"

    def body(self, body: tuple[s.Stmt, ...], kinds: dict[str, str]) -> tuple[s.Stmt, ...]:
        for n in _walk(body):
            if isinstance(n, s.VarDecl):
                kinds[n.name] = n.kind
        out: list[s.Stmt] = []
        for st in body:
            out += self.stmt(st, kinds)
        return tuple(out)

    def create(self, v: str, x: str, call: s.FnCall, line: int) -> list[s.Stmt]:
        """`range(0, n)` into the frame v: its state 0, the parameters the start reads."""
        m = self.machines[x]
        if len(call.args) != len(m.gen.params):
            raise GeneratorError(f"{call} : {x} attend {len(m.gen.params)} arguments", line)
        args = {p.name: a for p, a in zip(m.gen.params, call.args, strict=True)}
        return [
            s.Assign(s.Name(f"{v}.{STATE}"), "", s.Imm(0), line),
            *(s.Assign(s.Name(f"{v}.{p}"), "", args[p], line) for p in m.entry),
        ]

    def stmt(self, st: s.Stmt, kinds: dict[str, str]) -> list[s.Stmt]:
        line = getattr(st, "line", 0)
        if isinstance(st, s.VarDecl) and (x := _frame_of(st.kind)) is not None and st.kind == f"{x}.frame":
            if st.init is None:
                return [st]
            if x not in self.machines:
                return [st]
            if not (isinstance(st.init, s.FnCall) and st.init.fn == x):
                raise GeneratorError(
                    f"var {st.name}: {st.kind} = {st.init} : une frame {self.what} ne se copie pas ; "
                    f"crée-la, {st.name} = {x}(...), et passe &{st.name}",
                    line,
                )
            return [dataclasses.replace(st, init=None), *self.create(st.name, x, self.calls(st.init, kinds), line)]
        if isinstance(st, s.Assign) and isinstance(st.target, s.Name) and st.target.ident in kinds:
            kind = kinds[st.target.ident]
            if (x := _frame_of(kind)) is not None and kind == f"{x}.frame" and x in self.machines:
                if st.op == "" and isinstance(st.value, s.FnCall) and st.value.fn == x:
                    return self.create(st.target.ident, x, self.calls(st.value, kinds), line)
                raise GeneratorError(f"{st} : {st.target.ident} est une frame {self.what}, elle ne se copie pas ; "
                                     f"passe &{st.target.ident}", line)  # fmt: skip
        st = _map_bodies(st, lambda b: self.body(b, kinds), _everywhere)
        return [self.calls(st, kinds, line)]

    def calls[T](self, node: T, kinds: dict[str, str], line: int = 0) -> T:
        def visit(n: object) -> object | None:
            if not (isinstance(n, s.FnCall) and n.fn == self.verb and not self.has_next):
                return None
            if len(n.args) != 1:
                raise GeneratorError(f"{n} : {self.verb} prend l'adresse d'une frame, {self.verb}(&g)", line)
            x = self.target(n.args[0], kinds)
            if x is None or x not in self.machines:
                raise GeneratorError(
                    f"{n} : {self.verb} prend l'adresse d'une frame {self.what}, {self.verb}(&g)", line
                )
            return dataclasses.replace(n, fn=f"{x}{self.suffix}")

        return _rebuilt(node, visit)  # type: ignore[return-value]

    def target(self, arg: s.Expr, kinds: dict[str, str]) -> str | None:
        match arg:
            case s.Ref(s.Name(v)) if v in kinds and kinds[v].endswith(".frame"):
                return _frame_of(kinds[v])
            case s.Name(v) if v in kinds and kinds[v].startswith("ptr<"):
                return _frame_of(kinds[v])
            case s.Ref(s.Index(base)) if base in kinds:
                return _frame_of(kinds[base])
        return None


def _frames(module: s.Module, gens: dict[str, s.Function]) -> set[str]:
    """The generators a frame kind names (`range.frame`, `ptr<range.frame>`), anywhere; an async
    fn's frame (asyncs.py) is left to it."""
    others = {f.name for f in module.functions if f.asynchronous}
    kinds = [p.kind for f in module.functions for p in f.params]
    bodies = [f.body for f in module.functions] + [t.body for t in module.tests]
    kinds += [n.kind for b in bodies for n in _walk(b) if isinstance(n, s.VarDecl)]
    kinds += [k for st in module.structs for _, k in st.fields] + [g.kind for g in module.globals]
    found = set()
    for k in kinds:
        for x in re.findall(r"(\w+)\.frame\b", k):
            if x in others:
                continue
            if x not in gens:
                raise GeneratorError(f"{k} : {x} n'est pas un générateur (gen fn) ni un async fn", 0)
            found.add(x)
    return found
