"""The extraction of a basic block: its values chosen together, shared between lines (#693).

A block is a run of integer assignments with no jump between them, of one type (u64, i32...):
`v = e`, `var v: T = e`, `v op= e`, `p[i] = e`. Each expression of the block enters one e-graph:

- the definitions are renamed as in SSA: a read of v is the class of its last definition in the
  block, or the variable itself (its value at the start) before any;
- a load is versioned by the stores before it: after `p[k] = e`, a load from p, or from any base
  alias.may_alias does not separate from p, is another node (`p@1[i]`), never merged with the
  loads before;
- the roots are the variables written in the block and still read after it (declared outside
  it, or read elsewhere in the function), and the stores, their index and their value.

The e-graph is saturated by the `arith` equalities of advise.rules, and extract_block chooses a
node in every root class at once: a value two roots read is computed once, in a variable. The
choice is then written back as statements (schedule): a variable for each shared value, before
its first reader; the roots in an order that keeps the meaning (a read of v's old value before
v is written, a load between the stores around it, the stores in their order); when the old
value of v is still needed after v is written, it is saved first (`var t: T = v`). A variable
of the block that nothing reads after it disappears.

The text written is then read back and rebuilt into the same e-graph: each root must land in its
class, each store in its place. A schedule that would change a value is never returned.

The cost compared is the cost as written (extract.tree_costs of each statement, the variables
in registers): what a line repeats is computed again. Exact copies and register pressure in the
model are #694; advise and @opt(extract) on blocks, #695.
"""

from __future__ import annotations

import dataclasses
import heapq
import itertools
from collections.abc import Iterator
from dataclasses import dataclass, field

from cpu_lang import alias, egraph, extract, parser, rules
from cpu_lang import syntax as s
from cpu_lang.conditions import Kinds
from cpu_lang.egraph import EGraph
from cpu_lang.uarch.model import Uarch

WHOLE = frozenset({"u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64"})  # the equalities hold on them
WIDTH = {k: 64 if k.endswith("64") else 32 for k in WHOLE}  # the registers they are computed in
REGISTERS = {"x86_64": 14, "aarch64": 24}  # general registers a value can take, one kept to evaluate a statement
PADDED = ("total", "counter", "bound")  # the variables compiled_loop's function has of its own
UPDATES = frozenset({"+", "-", "*", "&", "|", "^", "<<", ">>"})  # `v op= e`: v = v op e
ROUNDS, LIMIT = 6, 1200  # the saturation of a block: more nodes than an expression's
LOOPS = (s.Loop, s.For, s.While)


class IneligibleError(Exception):
    """A statement the block extraction does not take (another type, a call, a division...)."""


@dataclass(frozen=True)
class Block:
    """A run of statements of one body: what the extraction may rewrite together."""

    function: s.Function
    statements: tuple[s.Stmt, ...]
    kind: str  # the one integer type of its values
    in_loop: bool

    @property
    def lines(self) -> tuple[int, int]:
        return self.statements[0].line, self.statements[-1].line


@dataclass
class Rewritten:
    """A block written again: its statements as source text, and both costs."""

    block: Block
    text: list[str]  # one statement a line, no indentation
    before: extract.Choice
    after: extract.Choice
    choice: extract.BlockChoice
    temporaries: list[str] = field(default_factory=list)  # the variables it adds
    removed: list[str] = field(default_factory=list)  # the variables of the block it no longer computes


def blocks(f: s.Function, module: s.Module, *, smallest: int = 2) -> list[Block]:
    """The blocks of f: maximal runs of statements the extraction takes, at least `smallest` of
    them, at least one computing. None under overflow(check): a form changes where it traps."""
    if any(isinstance(n, s.OverflowMode) and n.mode == "check" for n in _walk(f.body)):
        return []
    kinds = Kinds(module, f.body, f.params)
    out: list[Block] = []

    def runs(body: tuple[s.Stmt, ...], in_loop: bool) -> None:
        run: list[s.Stmt] = []
        kind: str | None = None

        def close() -> None:
            if len(run) >= smallest and any(_computes(st) for st in run):
                assert kind is not None
                out.append(Block(f, tuple(run), kind, in_loop))
            run.clear()

        for st in body:
            got = _kind_of(st, kinds)
            if got is not None:
                if run and got != kind:
                    close()
                kind = got
                run.append(st)
                continue
            close()
            kind = None
            for inner, loop in _bodies(st):
                runs(inner, in_loop or loop)
        close()

    runs(f.body, False)
    return [b for b in out if not _bases_written(b)]


def rewrite(
    block: Block,
    module: s.Module,
    ua: Uarch,
    k: int = 1,
    *,
    seconds: float = extract.SECONDS,
    strict: bool = False,
) -> list[Rewritten]:
    """The k best sets of forms for the block, written back, each cheaper as written than the
    block itself (fewer cycles, or as many and fewer uops)."""
    g = EGraph()
    built = _Builder(g, block, module)
    built.statements(block.statements)
    live = _live_out(block)
    roots = built.roots(live)
    if not roots:
        return []
    g.saturate(rules.equality_file("advise.rules")["arith"], rounds=ROUNDS, limit=LIMIT)
    classes = [c for r in roots for c in r.classes()]
    chains = [(r.name, r.cls) for r in roots if r.kind == "var" and block.in_loop and r.name in built.read_first]
    into: list[str | None] = [x for r in roots for x in ([r.name] if r.kind == "var" else [extract.ADDRESS, None])]
    kinds = Kinds(module, block.function.body, block.function.params)
    around = _around(block, kinds, built)
    pressure = extract.Pressure(
        positions=tuple(r.position for r in roots for _ in r.classes()),
        lines=tuple(st.line for st in block.statements),
        live=len(around) + len(_held_before(block, built)),
        declared=tuple(r.position for r in roots if r.declared),
        registers=REGISTERS[ua.isa],
    )
    found = extract.extract_block(g, classes, ua, 2 * k, chains=chains, into=into, pressure=pressure, seconds=seconds)
    pads = max(0, len(around) - len(PADDED))
    before, written = _cost([_text(st) for st in block.statements], ua, block, kinds, live, pads)
    out: list[Rewritten] = []
    for choice in found.choices:
        try:
            text, temps = _Schedule(g, block, built, roots, choice).lines()
        except IneligibleError:
            continue
        if not _same(g, built, roots, text):
            if strict:  # the tests: a schedule that changes a value is a bug of ours
                raise AssertionError(f"{block.lines} : {text}")
            continue  # never a schedule that changes a value
        after, compiles = _cost(text, ua, block, kinds, live, pads)
        if not _cheaper(after, before) or (written and not compiles):
            continue  # a form the code generator refuses (no register left for a temporary): never
        declared = {st.name for st in block.statements if isinstance(st, s.VarDecl)}
        kept = {line.split(":")[0].removeprefix("var ").strip() for line in text if line.startswith("var ")}
        out.append(Rewritten(block, text, before, after, choice, temps, sorted(declared - kept - set(temps))))
        if len(out) >= k:
            break
    return out


def cost(block: Block, module: s.Module, ua: Uarch, text: list[str]) -> extract.Choice:
    """The cost as written of text in the place of the block, as rewrite costs its forms."""
    g = EGraph()
    built = _Builder(g, block, module)
    built.statements(block.statements)
    kinds = Kinds(module, block.function.body, block.function.params)
    pads = max(0, len(_around(block, kinds, built)) - len(PADDED))
    return _cost(text, ua, block, kinds, _live_out(block), pads)[0]


def proves(block: Block, module: s.Module, text: list[str]) -> bool:
    """Does text compute what the block computes, by the equalities `arith` (the same e-graph,
    the same saturation, no solver)? Each variable still read after it, each store in its place."""
    g = EGraph()
    built = _Builder(g, block, module)
    try:
        built.statements(block.statements)
    except IneligibleError:
        return False
    roots = built.roots(_live_out(block))
    g.saturate(rules.equality_file("advise.rules")["arith"], rounds=ROUNDS, limit=LIMIT)
    return _same(g, built, roots, text)


def live_after(block: Block) -> list[str]:
    """The variables the block writes that are still read after it: what its forms must keep."""
    return sorted(_live_out(block))


def text_of(st: s.Stmt) -> str:
    """A statement of a block as one line, with its grouping (extract.exact)."""
    return _text(st)


def parse(text: list[str]) -> tuple[s.Stmt, ...]:
    """Lines of a block read back as statements."""
    return _parse(text)


def apply(source: str, rewritten: Rewritten) -> str | None:
    """The source with the block's lines replaced by the rewritten ones, at the indentation of
    its first line. None if the block's statements are not alone on their consecutive lines."""
    lines = source.splitlines()
    first, last = rewritten.block.lines
    if [st.line for st in rewritten.block.statements] != list(range(first, last + 1)):
        return None
    line = lines[first - 1]
    indent = line[: len(line) - len(line.lstrip())]
    return "\n".join([*lines[: first - 1], *(indent + t for t in rewritten.text), *lines[last:]]) + "\n"


def _cheaper(after: extract.Choice, before: extract.Choice) -> bool:
    if abs(after.cycles - before.cycles) > 1e-9:
        return after.cycles < before.cycles
    return after.uops < before.uops


# --- the e-graph of a block -----------------------------------------------------------------


@dataclass(frozen=True)
class _Root:
    kind: str  # "var" or "store"
    name: str  # the variable, or the base of the store
    cls: int  # the variable's class, or the store's value
    index: int = -1  # the store's index class
    fld: str | None = None
    position: int = 0  # the statement it comes from
    declared: bool = False  # `var v: T = ...` in the block

    def classes(self) -> list[int]:
        return [self.cls] if self.kind == "var" else [self.index, self.cls]


class _Builder:
    """The expressions of a block into one e-graph, definitions renamed, loads versioned."""

    def __init__(self, g: EGraph, block: Block, module: s.Module) -> None:
        self.g = g
        self.block = block
        self.module = module
        self.constants = {
            c.name: c.values[0]
            for c in module.globals
            if c.const and c.count is None and len(c.values) == 1 and isinstance(c.values[0], int) and c.values[0] >= 0
        }
        self.env: dict[str, int] = {}  # variable -> the class of its last definition
        self.version: dict[str, int] = {}  # base -> the stores that may have written it so far
        self.bumps: dict[str, list[int]] = {}  # base -> the positions of those stores
        self.stores: list[tuple[str, str | None, int, int, int]] = []  # base, field, index, value, position
        self.defined: dict[str, int] = {}  # variable -> the position of its last definition
        self.read_first: set[str] = set()  # read in the block before any definition: the old value
        self.bases = sorted(
            {n.base for st in block.statements for n in _walk(st) if isinstance(n, s.Index)}
            | {st.target.base for st in block.statements if isinstance(st, s.Assign) and isinstance(st.target, s.Index)}
        )
        self.where = 0

    def value(self, e: object) -> int:
        g = self.g
        match e:
            case s.Name(v):
                if v in self.env:
                    return self.env[v]
                if v in self.constants:  # `const N = 64`: the value, as the code generator folds it
                    return g.add((("imm", self.constants[v]), ()))
                self.read_first.add(v)
                return g.add((("name", v), ()))
            case s.Imm(value):
                return g.add((("imm", value), ()))
            case s.Index(base, index, fld):
                at = self.version.get(base, 0)
                return g.add((("index", f"{base}@{at}" if at else base, fld), (self.value(index),)))
            case s.BinOp(op, lhs, rhs) if op in egraph.OPERATORS:
                return g.add(((op,), (self.value(lhs), self.value(rhs))))
        raise IneligibleError(f"{e}")

    def statements(self, body: tuple[s.Stmt, ...]) -> None:
        for at, st in enumerate(body):
            self.where = at
            match st:
                case s.VarDecl(name, _, _, None, init) if init is not None:
                    self.define(name, self.value(init))
                case s.Assign(s.Name(v), op, value):
                    self.define(v, self.value(s.BinOp(op, s.Name(v), value) if op else value))
                case s.Assign(s.Index(base, index, fld) as target, op, value):
                    where = self.value(index)
                    stored = self.value(s.BinOp(op, target, value) if op else value)
                    self.stores.append((base, fld, where, stored, at))
                    for other in self.bases:
                        if other == base or alias.may_alias(self.block.function, self.module, base, other).may:
                            self.version[other] = self.version.get(other, 0) + 1
                            self.bumps.setdefault(other, []).append(len(self.stores) - 1)
                case _:
                    raise IneligibleError(f"ligne {st.line}")

    def define(self, v: str, c: int) -> None:
        self.env[v] = c
        self.defined[v] = self.where

    def roots(self, live: set[str]) -> list[_Root]:
        declared = {st.name for st in self.block.statements if isinstance(st, s.VarDecl)}
        out = [
            _Root("var", v, self.env[v], position=self.defined[v], declared=v in declared)
            for v in sorted(self.env, key=lambda v: self.defined[v])
            if v in live
        ]
        out += [_Root("store", b, val, idx, fld, at) for b, fld, idx, val, at in self.stores]
        return out


def _live_out(block: Block) -> set[str]:
    """The variables written in the block and read after it: declared outside it, or read by a
    statement of the function outside the block."""
    inside = set(map(id, block.statements))
    declared = {st.name for st in block.statements if isinstance(st, s.VarDecl)}
    outside: set[str] = set()
    stack: list[object] = [block.function.body]
    while stack:
        n = stack.pop()
        if id(n) in inside:
            continue
        if isinstance(n, s.Name):
            outside.add(n.ident)
        elif isinstance(n, s.Index):
            outside.add(n.base)
        if isinstance(n, tuple | list):
            stack.extend(n)
        elif dataclasses.is_dataclass(n) and not isinstance(n, type):
            stack.extend(getattr(n, f.name) for f in dataclasses.fields(n))
    written = {st.target.ident for st in block.statements if isinstance(st, s.Assign) and isinstance(st.target, s.Name)}
    return {v for v in written | declared if v not in declared or v in outside}


# --- written back -----------------------------------------------------------------------------


@dataclass
class _Unit:
    kind: str  # "temp", "var", "store"
    cls: int  # the value it computes (a store: its value)
    name: str  # the variable it writes, or the base of the store
    position: float  # where it goes, all else equal: its root's statement, or its first reader's
    index: int = -1
    fld: str | None = None
    declared: bool = False


class _Schedule:
    """A BlockChoice as statements: shared values in variables, then an order that keeps the
    meaning, the old value of a variable saved when it is read after being written."""

    def __init__(self, g: EGraph, block: Block, built: _Builder, roots: list[_Root], choice: extract.BlockChoice):
        self.g, self.block, self.built, self.choice = g, block, built, choice
        self.nodes = {g.find(c): n for c, n in choice.nodes.items()}
        taken = {n.ident for n in _walk(block.function.body) if isinstance(n, s.Name)}
        taken |= {p.name for p in block.function.params} | {
            n.name for n in _walk(block.function.body) if isinstance(n, s.VarDecl)
        }
        taken |= {glob.name for glob in built.module.globals}
        self.fresh = (f"t{k}" for k in itertools.count() if f"t{k}" not in taken)
        self.saved: dict[str, str] = {}  # variable -> the temporary that holds its old value
        self.units: list[_Unit] = []
        self.named: dict[int, int] = {}  # class -> the unit that holds it in a variable
        first: dict[int, float] = {}
        for r in roots:  # the first root that reads each class: where a temporary goes
            for c in self._reach(r.classes()):
                first.setdefault(c, r.position - 0.5)
        for r in roots:
            if r.kind == "var":
                c = g.find(r.cls)
                if self.nodes[c] == (("name", r.name), ()):
                    continue  # v ends as it began: nothing to write
                unit = _Unit("var", c, r.name, r.position, declared=r.declared)
                self.named.setdefault(c, len(self.units))
            else:
                unit = _Unit("store", g.find(r.cls), r.name, r.position, g.find(r.index), r.fld)
            self.units.append(unit)
        for shared in choice.shared:
            c = g.find(shared)
            if c not in self.named and self.nodes[c][1]:
                self.named[c] = len(self.units)
                self.units.append(_Unit("temp", c, next(self.fresh), first.get(c, 0.0)))

    def _reach(self, classes: list[int]) -> list[int]:
        seen: list[int] = []
        todo = [self.g.find(c) for c in classes]
        while todo:
            c = todo.pop()
            if c not in seen:
                seen.append(c)
                todo += [self.g.find(k) for k in self.nodes[c][1]]
        return seen

    def _tree(self, u: int, c: int) -> tuple[object, set[int], set[str], set[tuple[str, int]]]:
        """The expression of class c for unit u: the classes other units hold are their names.
        With the units it reads, the old values it reads, the loads (base, version) it makes."""
        c = self.g.find(c)
        holder = self.named.get(c)
        if holder is not None and holder != u:
            return s.Name(self.units[holder].name), {holder}, set(), set()
        op, kids = self.nodes[c]
        if op[0] == "name":
            v = str(op[1])
            return s.Name(self.saved.get(v, v)), set(), ({v} if v not in self.saved else set()), set()
        units: set[int] = set()
        olds: set[str] = set()
        loads: set[tuple[str, int]] = set()
        parts = []
        for kid in kids:
            e, a, b, d = self._tree(u, kid)
            parts.append(e)
            units |= a
            olds |= b
            loads |= d
        if op[0] == "index":
            base, _, at = str(op[1]).partition("@")
            loads.add((base, int(at or 0)))
            return s.Index(base, parts[0], op[2]), units, olds, loads  # type: ignore[arg-type]
        return egraph.to_expr(op, parts), units, olds, loads

    def _needs(self, u: int) -> tuple[set[int], set[int]]:
        """The units that go before u, and those that go after it."""
        unit = self.units[u]
        tops = [unit.cls] if unit.kind != "store" else [unit.index, unit.cls]
        before: set[int] = set()
        after: set[int] = set()
        for c in tops:
            _, units, olds, loads = self._tree(u, c)
            before |= units
            for v in olds:  # its old value: read before v is written
                after |= {w for w, x in enumerate(self.units) if x.kind == "var" and x.name == v and w != u}
            for base, at in loads:  # between the store that wrote this version and the next
                bumps = self.built.bumps.get(base, [])
                stores = [w for w, x in enumerate(self.units) if x.kind == "store"]
                if at:
                    before.add(stores[bumps[at - 1]])
                if at < len(bumps) and stores[bumps[at]] != u:
                    after.add(stores[bumps[at]])
        if unit.kind == "store":  # the stores in their order
            stores = [w for w, x in enumerate(self.units) if x.kind == "store"]
            k = stores.index(u)
            if k:
                before.add(stores[k - 1])
        before.discard(u)
        after.discard(u)
        return before, after

    def lines(self) -> tuple[list[str], list[str]]:
        emitted: list[int] = []
        saves: list[str] = []
        temps = [x.name for x in self.units if x.kind == "temp"]
        while len(emitted) < len(self.units):
            preds = {u: set[int]() for u in range(len(self.units)) if u not in emitted}
            for u in range(len(self.units)):
                before, after = self._needs(u)
                if u in preds:
                    preds[u] |= {w for w in before if w not in emitted}
                for w in after:
                    if w in preds and u not in emitted:
                        preds[w].add(u)
            ready = [(self.units[u].position, self.units[u].kind != "temp", u) for u, p in preds.items() if not p]
            if not ready:  # a cycle: an old value read after it is overwritten; save it first
                blocked = sorted(
                    (x.position, x.name)
                    for u, x in enumerate(self.units)
                    if u in preds and x.kind == "var" and x.name not in self.saved
                )
                if not blocked:
                    raise IneligibleError("pas d'ordre")
                v = blocked[0][1]
                t = next(self.fresh)
                self.saved[v] = t
                saves.append(f"var {t}: {self.block.kind} = {v}")
                temps.append(t)
                continue
            heapq.heapify(ready)
            emitted.append(ready[0][2])
        return [*saves, *(self._line(u) for u in emitted)], temps

    def _line(self, u: int) -> str:
        unit = self.units[u]
        if unit.kind == "store":
            where = self._tree(u, unit.index)[0]
            target = s.Index(unit.name, where, unit.fld)  # type: ignore[arg-type]
            return f"{extract.exact(target)} = {extract.exact(self._tree(u, unit.cls)[0])}"
        value = extract.exact(self._tree(u, unit.cls)[0])
        if unit.kind == "var":  # the statement as it was written, when its value is the same text
            st = self.block.statements[int(unit.position)]
            if isinstance(st, s.Assign) and isinstance(st.target, s.Name) and st.target.ident == unit.name:
                if value == extract.exact(s.BinOp(st.op, st.target, st.value) if st.op else st.value):
                    return _text(st)
            elif (
                isinstance(st, s.VarDecl)
                and st.name == unit.name
                and st.init is not None
                and value == extract.exact(st.init)
            ):
                return _text(st)
        if unit.kind == "temp" or unit.declared:
            return f"var {unit.name}: {self.block.kind} = {value}"
        return f"{unit.name} = {value}"


def _same(g: EGraph, built: _Builder, roots: list[_Root], text: list[str]) -> bool:
    """The text read back and rebuilt into g: each root in its class, each store in its place."""
    try:
        body = _parse(text)
        again = _Builder(g, built.block, built.module)
        again.statements(body)
    except IneligibleError, parser.ParseError:
        return False
    for r in roots:
        if r.kind == "var" and g.find(again.env.get(r.name, g.add((("name", r.name), ())))) != g.find(r.cls):
            return False
    want = [(b, fld, g.find(i), g.find(v)) for b, fld, i, v, _ in built.stores]
    got = [(b, fld, g.find(i), g.find(v)) for b, fld, i, v, _ in again.stores]
    return want == got


def _parse(text: list[str]) -> tuple[s.Stmt, ...]:
    source = "fn block_() {\n" + "".join(f"    {line}\n" for line in text) + "}\n"
    module = parser.parse(source, expand=False)
    return module.functions[0].body


def _cost(  # noqa: PLR0917 (the block's terms, each named)
    text: list[str], ua: Uarch, block: Block, kinds: Kinds, live: set[str], pads: int = 0
) -> tuple[extract.Choice, bool]:
    """The cost as written of statements: the ports of each value's operations
    (extract.tree_costs, the variables in registers, what a line repeats computed again); on
    x86 the instructions and the copies of the statements compiled in a loop
    (extract.compiled_loop), else the copies extract.copies_of counts. pads: as many variables
    read in the loop after them, the function's live around the block: the stack accesses
    (spills) the statements add to the loop are reloads, a load each. With it, whether x86 compiled
    the statements (always true on aarch64: not compiled)."""
    body = _parse(text)
    costs: list[extract.NodeCost] = []
    for st in body:
        for e in _values(st, ua):
            costs += extract.tree_costs(e, ua, copies=False)
    slots = sum(c.slots for c in costs)
    copies = reloads = 0
    compiles = True
    if ua.isa != "aarch64":
        declared = {st.name for st in body if isinstance(st, s.VarDecl)}
        params = _params(body, block.kind, kinds, declared)
        used = sorted(
            live
            & (
                {st.target.ident for st in body if isinstance(st, s.Assign) and isinstance(st.target, s.Name)}
                | declared
            )
        )
        hot = tuple(next(v for k in itertools.count() if (v := f"pad{k}_{j}") not in params) for j in range(pads))
        loop = extract.compiled_loop(text, params | dict.fromkeys(hot, "u64"), used, block.kind, hot)
        bare = extract.compiled_loop([], dict.fromkeys(hot, "u64"), [], block.kind, hot) if pads else []
        if loop is not None and bare is not None:
            last = extract.LOOP_FIRST + len(text)
            compiled = [x for x in loop if x.line < last]
            slots = len(compiled)  # a load folded into its user (add r, [m]) is one instruction
            copies = sum(1 for x in compiled if extract.is_copy(x, WIDTH[block.kind]))
            reloads = max(0, sum(map(extract.is_reload, loop)) - sum(map(extract.is_reload, bare)))
            slots += reloads - sum(map(extract.is_reload, compiled))  # those on its lines are counted
        else:
            compiles = loop is not None
            copies = sum(extract.copies_of(*_into(st)) for st in body)
            slots += copies
        costs += [extract._copy(ua)] * copies
        costs += [extract.NodeCost((ua.load_ports,), ua.load_latency_gpr, "reload")] * reloads
    ports, saturated, load = extract.port_pressure(costs)
    cycles, bounds = extract._bounds(ua, ports, saturated, load, None, 0, None, None, slots)
    if reloads:
        bounds = (*bounds, extract.Bound("registres", f"les registres débordent : {reloads} accès à la pile par tour"))
    uops = sum(len(c.uops) for c in costs)
    choice = extract.Choice(
        None, {}, cycles, uops, saturated, load, ports, None, 0, bounds, slots=slots, copies=copies, reloads=reloads
    )
    return choice, compiles


def _around(block: Block, kinds: Kinds, built: _Builder) -> list[str]:
    """The function's variables live through the block, in registers, besides its own: defined
    before it (a parameter, a declaration above) and read after it, or anywhere in the loop
    around it (the next turn)."""
    f = block.function
    first = block.statements[0]
    inside = set(map(id, block.statements))
    region: object = _enclosing(f.body, first)
    if region is None:  # straight code: what comes after
        region = [n for n in _walk(f.body) if isinstance(getattr(n, "line", None), int) and n.line > block.lines[1]]  # type: ignore[attr-defined]
    read: set[str] = set()
    stack: list[object] = [region]
    while stack:
        n = stack.pop()
        if id(n) in inside:
            continue
        if isinstance(n, s.Name):
            read.add(n.ident)
        elif isinstance(n, s.Index):
            read.add(n.base)
        if isinstance(n, tuple | list):
            stack.extend(n)
        elif dataclasses.is_dataclass(n) and not isinstance(n, type):
            stack.extend(getattr(n, fl.name) for fl in dataclasses.fields(n))
    before = {p.name for p in f.params} | {
        d.name for d in _walk(f.body) if isinstance(d, s.VarDecl) and d.line < first.line and id(d) not in inside
    }
    own = {n.ident for n in _walk(block.statements) if isinstance(n, s.Name)}
    own |= {n.base for n in _walk(block.statements) if isinstance(n, s.Index)}
    gpr = {v for v in before if (kinds.vars.get(v) or "") in WHOLE or (kinds.vars.get(v) or "").startswith("ptr<")}
    return sorted((read & gpr) - own - set(built.constants))


def _held_before(block: Block, built: _Builder) -> set[str]:
    """The block's own variables that exist before it (read or written there), in registers:
    not those it declares, not the constants."""
    declared = {st.name for st in block.statements if isinstance(st, s.VarDecl)}
    own = {n.ident for n in _walk(block.statements) if isinstance(n, s.Name)}
    own |= {n.base for n in _walk(block.statements) if isinstance(n, s.Index)}
    return own - declared - set(built.constants)


def _enclosing(body: tuple[s.Stmt, ...], target: s.Stmt, loop: s.Stmt | None = None) -> s.Stmt | None:
    """The innermost loop whose body holds target, None if none does."""
    for st in body:
        for inner, _ in _bodies(st):
            here = st if isinstance(st, LOOPS) else loop
            if any(x is target for x in inner):
                return here
            if (found := _enclosing(inner, target, here)) is not None:
                return found
    return None


def _params(body: tuple[s.Stmt, ...], kind: str, kinds: Kinds, declared: set[str]) -> dict[str, str]:
    """The variables statements read or write without declaring them, with their types; an
    indexed base a pointer (a local array is passed as one)."""
    out: dict[str, str] = {}
    for n in _walk(body):
        if isinstance(n, s.Index) and n.base not in declared:
            out.setdefault(n.base, f"ptr<{kinds.of_field(n) or kind}>")
        elif isinstance(n, s.Name) and n.ident not in declared:
            out.setdefault(n.ident, kinds.vars.get(n.ident) or kind)
    return out


def _into(st: s.Stmt) -> tuple[object, str | None]:
    """A statement's value and the variable it is computed into (None: a register of its own)."""
    match st:
        case s.VarDecl(name, _, _, _, init):
            return init, name
        case s.Assign(s.Name(v), op, value):
            return (s.BinOp(op, s.Name(v), value) if op else value), v
        case s.Assign(_, op, value):
            return value, None
    return None, None


def _addressed(e: object, ua: Uarch) -> object:
    """e with each index an address mode takes in a placeholder: [a + i*8 - 8] computes i - 1 for
    free on x86; aarch64's [x0, x1, lsl #3] takes a register alone."""
    match e:
        case s.Index(base, index, fld):
            free = isinstance(index, s.Name | s.Imm) or (
                ua.isa != "aarch64"
                and isinstance(index, s.BinOp)
                and index.op in ("+", "-")
                and isinstance(index.lhs, s.Name)
                and isinstance(index.rhs, s.Imm)
            )
            return s.Index(base, s.Name("_") if free else _addressed(index, ua), fld)  # type: ignore[arg-type]
        case s.BinOp(op, lhs, rhs):
            return s.BinOp(op, _addressed(lhs, ua), _addressed(rhs, ua))  # type: ignore[arg-type]
    return e


def _values(st: s.Stmt, ua: Uarch) -> Iterator[object]:
    """What a statement computes, its addresses as the mode leaves them (_addressed)."""
    match st:
        case s.VarDecl(init=init) if init is not None:
            if not isinstance(init, s.Name):  # var t: T = v: a copy, no operation
                yield _addressed(init, ua)
        case s.Assign(s.Name(), op, value):
            yield _addressed(s.BinOp(op, s.Name("_"), value) if op else value, ua)
        case s.Assign(s.Index() as target, op, value):
            where = _addressed(target, ua)
            if isinstance(where, s.Index) and where.index != s.Name("_"):
                yield where.index  # what the store's address does not take
            yield _addressed(s.BinOp(op, target, value) if op else value, ua)


def _text(st: s.Stmt) -> str:
    match st:
        case s.VarDecl(name, kind, _, _, init):
            return f"var {name}: {kind} = {extract.exact(init)}"
        case s.Assign(target, op, value):
            written = extract.exact(target)
            return f"{written} {op}= {extract.exact(value)}" if op else f"{written} = {extract.exact(value)}"
    raise IneligibleError(f"ligne {st.line}")


# --- what a block takes ---------------------------------------------------------------------


def _kind_of(st: s.Stmt, kinds: Kinds) -> str | None:
    """The integer type of a statement the extraction takes, else None."""
    try:
        match st:
            case s.VarDecl(_, kind, _, None, init) if init is not None and kind in WHOLE:
                return kind if _of(init, kinds, kind) else None
            case s.Assign(s.Name(v), op, value) if op in ("", *UPDATES):
                held = kinds.vars.get(v)
                return held if held in WHOLE and _of(value, kinds, held) else None
            case s.Assign(s.Index(_, index, _) as target, op, value) if op in ("", *UPDATES):
                elem = kinds.of_field(target)
                return elem if elem in WHOLE and _of(index, kinds, elem) and _of(value, kinds, elem) else None
    except IneligibleError:
        return None
    return None


def _of(e: object, kinds: Kinds, kind: str) -> bool:
    """Every operation of e one the e-graph knows, every name and element of type kind."""
    match e:
        case s.Imm():
            return True
        case s.Name(v):
            return kinds.vars.get(v) == kind
        case s.Index(_, index, _):
            return kinds.of_field(e) == kind and _of(index, kinds, kind)
        case s.BinOp(op, lhs, rhs) if op in egraph.OPERATORS:
            return _of(lhs, kinds, kind) and _of(rhs, kinds, kind)
    return False


def _computes(st: s.Stmt) -> bool:
    return any(isinstance(n, s.BinOp) for n in _walk(st))


def _bases_written(block: Block) -> bool:
    """A pointer the block reads through and also assigns: its loads would move with it."""
    bases = {n.base for st in block.statements for n in _walk(st) if isinstance(n, s.Index)}
    written = {st.target.ident for st in block.statements if isinstance(st, s.Assign) and isinstance(st.target, s.Name)}
    written |= {st.name for st in block.statements if isinstance(st, s.VarDecl)}
    return bool(bases & written)


def _bodies(st: s.Stmt) -> Iterator[tuple[tuple[s.Stmt, ...], bool]]:
    """The bodies a statement holds, and whether each runs in a loop."""
    loop = isinstance(st, LOOPS)
    for f in dataclasses.fields(st):
        value = getattr(st, f.name)
        if f.name != "latch" and isinstance(value, tuple) and value and all(hasattr(x, "line") for x in value):
            yield value, loop


def _walk(node: object) -> Iterator[object]:
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        if isinstance(n, tuple | list):
            stack.extend(n)
        elif dataclasses.is_dataclass(n) and not isinstance(n, type):
            stack.extend(getattr(n, f.name) for f in dataclasses.fields(n))
