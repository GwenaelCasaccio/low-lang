"""Each pass of `@opt(...)` checked on the function it has just changed (#367).

    cpu-lang asm prog.cl --validate          cpu-lang test prog.cl --validate

The function as it was before the pass and as it is after it are both run on symbols: every parameter,
every byte of memory is unknown. Then z3 looks for values that tell the two apart:

- a result, or a byte written to memory that outlives the call;
- a trap (a failed bounds check) on one side only;
- a read the function did not make before: it could fault.

None exists: the pass is proved for all inputs, within the bound below. One exists: an error, with the
values: the smallest ones (each parameter in its order, its bits from the highest), the same whatever
the solver that finds them.

What the proof covers:

- Each loop runs TURNS times at most (`--turns`), more when its count is a constant: the inputs that need
  more are left out. A bug that appears only at a later turn is not seen.
- Floating-point operations are symbols too: proved means the same operations on the same operands.
- The calls to functions of the program are followed; an extern is a symbol that may change the memory
  it can reach.
- Accesses stay in their object, as in C: a local, a global, a `noalias` parameter are memories of
  their own, everything else is one memory where any two pointers may meet.

What it does not know (an atomic, an instruction written by hand) makes it say so: not checked. It looks at
the statements, not at the instructions made from them (#140).

The same answer on every machine (#931): the budgets are counted, never timed (statements followed,
z3 resource units), and the text of a proof holds no time (Applied.seconds does, the command prints it).
CPU_LANG_PROOF_TRACE names a file where each proof appends what it followed and asked: the oracle of
the port to ir.cl.

z3 is an optional dependency: `uv sync --extra preuve`."""

from __future__ import annotations

import contextlib
import dataclasses
import os
import struct
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cpu_lang import syntax as s
from cpu_lang.exprs import ELEM_SIZE, STRUCTS, field_at, type_of

if TYPE_CHECKING:
    from cpu_lang.optscope import Body, Scope

TURNS = 3
MOST_TURNS = 100  # of a loop that decides nothing on the inputs: a constant count
# The budgets are counted, never timed: the same answer on every machine, whatever its load.
QUESTION_RLIMIT = 50_000_000  # z3 resource units for each question (a few seconds)
PATH_RLIMIT = 2_000_000  # to see that a path is impossible (about 0.1 s); not seen: it is followed
BUDGET_STATEMENTS = 10_000  # for a pass, all its paths, both functions
TRACE = "CPU_LANG_PROOF_TRACE"  # a file: each proof appends what it followed and asked (ir.cl's oracle)
MAX_PATHS = 150
MAX_STATEMENTS = 20_000  # run, all turns together
MAX_DEPTH = 8  # calls inside calls
NEVER = "aucune entrée ne tient dans les tours suivis"
HEAP = ""  # the region of the pointers that may meet


class _MoreTurnsError(Exception):
    """The function as the pass left it runs a loop longer than it was followed."""


class _TooManyPathsError(Exception):
    """Beyond MAX_PATHS: all of them at once, in one formula."""


class UnknownFormError(Exception):
    """What the symbolic run does not follow, and why."""


@dataclasses.dataclass(frozen=True)
class Proof:
    """`holds`: True, proved; False, `said` has the values that differ; None, not checked."""

    holds: bool | None
    said: str


@dataclasses.dataclass
class _Validation:
    turns: int
    statements: int = 0  # run by the proof of the current pass, all its paths
    trace: list[str] = dataclasses.field(default_factory=list)


_current: _Validation | None = None


@contextlib.contextmanager
def validated(turns: int = TURNS) -> Iterator[None]:
    """Until the end, opt.run checks each pass."""
    global _current  # noqa: PLW0603
    before, _current = _current, _Validation(turns)
    try:
        yield
    finally:
        _current = before


def wanted() -> bool:
    return _current is not None


def available() -> bool:
    try:
        import z3  # type: ignore[import-untyped]  # noqa: F401, PLC0415
    except ImportError:
        return False
    return True


def check(scope: Scope, before: Body, after: Body) -> Proof:
    """The function with `before` in the scope, against the same with `after`."""
    import z3  # noqa: PLC0415

    assert _current is not None
    turns = _current.turns
    _current.statements = 0
    _current.trace = [f"preuve {scope.f.name} ligne {scope.line}"]
    old = dataclasses.replace(scope.f, body=scope.placed(before))
    new = dataclasses.replace(scope.f, body=scope.placed(after))
    try:
        try:
            holds, said = _by_paths(z3, scope, old, new, turns)
        except _TooManyPathsError:
            _note("tous les chemins à la fois")
            holds, said = _against(z3, scope, _Run(scope.module, turns), old, new)
    except (UnknownFormError, z3.Z3Exception) as e:
        holds, said = None, str(e)
    if holds:
        said = f"prouvée pour toutes les entrées, jusqu'à {turns} tours par boucle"
    _note(f"verdict {holds} : {said}")
    _flush()
    return Proof(holds, said)


def _note(line: str) -> None:
    """A line of the trace (CPU_LANG_PROOF_TRACE)."""
    if _current is not None:
        _current.trace.append(line)


def _flush() -> None:
    target = os.environ.get(TRACE)
    if target and _current is not None:
        with Path(target).open("a", encoding="utf-8") as out:
            out.write("".join(f"{line}\n" for line in _current.trace))
    if _current is not None:
        _current.trace = []


def _by_paths(z3: Any, scope: Scope, old: s.Function, new: s.Function, turns: int) -> tuple[bool | None, str]:
    """Each way through `old` on its own, `new` run under the conditions of that way: no path meets
    another, the formulas stay short."""
    todo: list[list[bool]] = [[]]
    count = followed = 0
    while todo:
        choices = todo.pop()
        count += 1
        if count > MAX_PATHS:
            raise _TooManyPathsError
        assert _current is not None
        if _current.statements > BUDGET_STATEMENTS:
            return None, f"pas de conclusion en {BUDGET_STATEMENTS} instructions suivies"
        _note(f"chemin {''.join('1' if c else '0' for c in choices) or '-'}")
        a = _Run(scope.module, turns, choices)
        holds, said = _against(z3, scope, a, old, new)
        if not holds:
            return holds, said
        followed += not a.abandoned
        todo += [[*a.chosen[:k], False] for k in range(len(choices), len(a.chosen))]
    return (True, "") if followed else (None, NEVER)


def _against(z3: Any, scope: Scope, a: _Run, old: s.Function, new: s.Function) -> tuple[bool | None, str]:
    was = a.function(old)
    if a.abandoned:
        return True, ""
    for more in (0, 1, a.turns):  # a loop tested at its end may become one left in the middle: a turn more
        b = _Run(scope.module, a.turns + more)
        b.solver.add(*a.path)
        now = b.function(new)
        with contextlib.suppress(_MoreTurnsError):
            return _compare(z3, scope.f, a, b, was, now)
    return None, f"après la passe, une boucle fait plus de {2 * a.turns} tours"


# --- the question -----------------------------------------------------------------------------------


def _compare(z3: Any, f: s.Function, a: _Run, b: _Run, was: list[Any], now: list[Any]) -> tuple[bool | None, str]:  # noqa: PLR0917
    differs: list[tuple[str, Any]] = []
    for k, (x, y) in enumerate(zip(was, now, strict=True)):
        if not x.eq(y):
            differs.append((f"le résultat{f' {k + 1}' if len(was) > 1 else ''}", z3.And(z3.Not(a.trapped), x != y)))
    if not a.trapped.eq(b.trapped):
        differs.append(("un arrêt du programme", a.trapped != b.trapped))
    at = z3.BitVec("adresse", 64)
    for region in sorted({*a.memory, *b.memory}):
        if region.startswith("local "):
            continue  # gone with the call
        x, y = a.content(region), b.content(region)
        if not x.eq(y):
            where = f" de {region}" if region else ""
            differs.append((f"la mémoire{where}", z3.And(z3.Not(a.trapped), z3.Select(x, at) != z3.Select(y, at))))
    known: dict[tuple[str, int, int], list[Any]] = {}
    for r, where_, n, g in a.reads:
        known.setdefault((r, where_.get_id(), n), []).append(g)
    for r, where_, n, g in b.reads:
        if any(g.eq(h) for h in known.get((r, where_.get_id(), n), ())):
            continue
        same = [z3.And(h, where_ == at_) for q, at_, m, h in a.reads if q == r and m >= n]
        differs.append(("une lecture que la fonction ne faisait pas", z3.And(g, z3.Not(z3.Or(same)))))
    solver = z3.Solver()
    solver.set("rlimit", QUESTION_RLIMIT)
    solver.add(*(z3.Not(g) for g in a.beyond), *a.assumed, *a.path)
    if a.beyond and _asked(z3, solver, "des entrées dans les tours suivis") != z3.sat:
        return None, NEVER
    if b.beyond:
        solver.push()
        solver.add(z3.Or(b.beyond))
        answer = _asked(z3, solver, "plus de tours après la passe")
        solver.pop()
        if answer != z3.unsat:
            raise _MoreTurnsError
    for what, question in differs:
        solver.push()
        solver.add(question)
        answer = _asked(z3, solver, what)
        if answer == z3.sat:
            return False, f"{what} change{_example(z3, _smallest(z3, solver, f), f)}"
        if answer == z3.unknown:
            return None, f"z3 ne conclut pas sur {what}"
        solver.pop()
    return True, ""


def _asked(z3: Any, solver: Any, what: str, *assumed: Any) -> Any:
    answer = solver.check(*assumed)
    _note(f"question {what} : {answer}")
    return answer


def _shown(z3: Any, f: s.Function) -> list[tuple[s.Param, Any]]:
    """The parameters a counterexample gives, each with its symbol."""
    shown = []
    for p in f.params:
        bits = _bits(p.kind)
        if type_of(p.kind) is not None and bits is not None and bits <= 64:
            shown.append((p, z3.BitVec(p.name, bits)))
    return shown


def _smallest(z3: Any, solver: Any, f: s.Function) -> Any:
    """The smallest model: the parameters in their order, each bit from the highest made 0 when it can be.
    The same values whatever the solver that finds them (a solver unsure of a bit stops there)."""
    solver.push()
    for _, v in _shown(z3, f):
        for k in reversed(range(v.size())):
            bit = z3.Extract(k, k, v)
            answer = solver.check(bit == 0)
            if answer == z3.unknown:
                break
            solver.add(bit == (0 if answer == z3.sat else 1))
        else:
            continue
        break
    answer = solver.check()
    assert answer == z3.sat, answer  # each bit kept a model
    model = solver.model()
    solver.pop()
    return model


def _example(z3: Any, model: Any, f: s.Function) -> str:
    said = []
    for p, symbol in _shown(z3, f):
        bits = symbol.size()
        v = model.eval(symbol, model_completion=True)
        if p.kind in ("f32", "f64"):
            raw = v.as_long().to_bytes(bits // 8, "little")
            said.append(f"{p.name} = {struct.unpack('<f' if bits == 32 else '<d', raw)[0]!r}")
        elif p.kind.startswith("ptr"):
            said.append(f"{p.name} = {v.as_long():#x}")
        else:
            said.append(f"{p.name} = {v.as_signed_long() if _signed(p.kind) else v.as_long()}")
    return f" avec {', '.join(said)}" if said else ""


# --- types ------------------------------------------------------------------------------------------


def _bits(kind: str) -> int | None:
    """The bits of a value as the language sees it: 8 for a bool, 256 for an f32x8."""
    t = type_of(kind)
    if t is None:
        return None
    if t.cls.name == "GPR":
        return t.width
    return ELEM_SIZE[kind] * 8 if t.scalar else t.bits if t.elem else None


def _signed(kind: str) -> bool:
    t = type_of(kind)
    return t is not None and t.signed


def _integer(kind: str) -> bool:
    return kind == "bool" or (kind[:1] in "iu" and kind[1:].isdigit())


def _vector(kind: str) -> bool:
    t = type_of(kind)
    return t is not None and t.elem is not None and not t.scalar


def _address(kind: str) -> bool:
    return kind.startswith(("ptr", "fn("))


def _element(kind: str) -> str | None:
    """T of ptr<T> and of [T; 8]."""
    if kind.startswith("["):
        return kind[1:-1].rpartition("; ")[0]
    return kind[4:-1] if kind.startswith("ptr<") else None


def _wider(a: str, b: str) -> str:
    if _integer(a) and _integer(b):
        return max(a, b, key=lambda k: 1 if k == "bool" else int(k[1:]))
    return b if _integer(a) else a


# --- the run ----------------------------------------------------------------------------------------


@dataclasses.dataclass(eq=False)
class _Memory:
    """The bytes of a region: as they were at first (`array`), then a store, or one of two memories."""

    array: Any = None  # the z3 array it stands for: made when a question needs it
    before: _Memory | None = None  # a store: `value` at `at`
    at: Any = None
    value: Any = None
    test: Any = None  # If(test, before, other)
    other: _Memory | None = None


@dataclasses.dataclass
class _State:
    """Where a path is: under what condition, with what variables and what memory."""

    now: Any
    values: dict[str, Any]
    memory: dict[str, _Memory]
    returned: list[Any] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class _Frame:
    f: s.Function
    kinds: dict[str, str]
    values: dict[str, Any]
    regions: dict[str, str]  # a local array, a struct: its memory
    left: list[_State]  # the returns
    labels: dict[str, list[_State]]  # label -> the jumps made to it
    passed: set[str]  # labels already behind: a jump there would be a loop
    broken: list[list[_State]]  # for each loop around: what left it
    continued: list[list[_State]]


class _Run:
    """One execution of a function on symbols. Both arms of an `if` run, each from a copy of the state;
    where paths meet, a variable that differs becomes If(condition, one, other). Inside a loop the
    counter stays a number: the paths that left wait for the end of the loop."""

    def __init__(self, module: s.Module, turns: int, choices: list[bool] | None = None) -> None:
        """`choices`: follow one path, these first, then the first way open; None: all of them."""
        import z3  # noqa: PLC0415

        self.z3 = z3
        self.turns = turns
        self.functions = {f.name: f for f in module.functions}
        self.globals = {g.name: g for g in module.globals}
        self.memory: dict[str, _Memory] = {}
        self.first: dict[str, _Memory] = {}  # each region as the function found it
        self.loaded: dict[tuple[int, int, int], Any] = {}
        self.kept: list[Any] = []  # what the ids of `loaded` name
        self.reads: list[tuple[str, Any, int, Any]] = []  # region, address, bytes, condition
        self.beyond: list[Any] = []  # a loop wanted more turns
        self.assumed: list[Any] = []
        self.now: Any = z3.BoolVal(True)
        self.trapped: Any = z3.BoolVal(False)
        self.known: dict[int, bool] = {}  # a condition: whether an input makes it true
        self.solver = z3.Solver()
        self.solver.set("rlimit", PATH_RLIMIT)
        self.choices = choices
        self.chosen: list[bool] = []  # where both ways were open
        self.path: list[Any] = []  # the conditions of the path
        self.forks = 0  # the splits with two ways open
        self.abandoned = False  # it wants more turns: left out
        self.count = 0  # statements run
        self.depth = 0
        self.locals = 0
        self.line = 0

    def stop(self, why: object) -> UnknownFormError:
        return UnknownFormError(f"ligne {self.line} : {why}")

    # --- functions

    def function(self, f: s.Function) -> list[Any]:
        """f called with one symbol for each parameter: its results."""
        given = []
        for p in f.params:
            bits = _bits(p.kind)
            if bits is None:
                raise self.stop(f"le paramètre {p.name}: {p.kind}")
            name = f"@{p.name}" if (p.noalias or p.mut) and _address(p.kind) else p.name
            value = self.z3.BitVec(name, bits)
            if p.kind == "bool":
                self.assumed.append(self.z3.ULE(value, 1))
            given.append(value)
        return self.run(f, given)

    def run(self, f: s.Function, given: list[Any]) -> list[Any]:
        kinds = {p.name: p.kind for p in f.params}
        frame = _Frame(f, kinds, dict(zip(kinds, given, strict=True)), {}, [], {}, set(), [], [])
        results = self.returned_kinds(f)
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise self.stop(f"plus de {MAX_DEPTH} appels imbriqués ({f.name})")
        self.block(f.body, frame)
        self.depth -= 1
        if not self.z3.is_false(self.now):  # the end of a function without result
            if results:
                raise self.stop(f"{f.name} se termine sans return")
            frame.left.append(self.state(frame))
        return self.join(frame.left, frame)

    def returned_kinds(self, f: s.Function) -> list[str]:
        if f.ret is None:
            return []
        kinds = [k.strip() for k in f.ret[1:-1].split(",")] if f.ret.startswith("(") else [f.ret]
        if any(_bits(k) is None for k in kinds):
            raise self.stop(f"le résultat {f.ret} de {f.name}")
        return kinds

    # --- helpers

    def simple(self, e: Any) -> Any:
        return self.z3.simplify(e)

    def state(self, frame: _Frame, returned: list[Any] | None = None) -> _State:
        return _State(self.now, dict(frame.values), dict(self.memory), returned or [])

    def leave_to(self, waiting: list[_State], frame: _Frame) -> None:
        """This path goes on from somewhere else."""
        if not self.z3.is_false(self.now):
            waiting.append(self.state(frame))
        self.now = self.z3.BoolVal(False)

    def join(self, paths: list[_State], frame: _Frame) -> list[Any]:
        """Go on from where these paths meet (never two at once); what they return."""
        z3 = self.z3
        paths = [p for p in paths if not z3.is_false(p.now)]
        if not paths:
            self.now = z3.BoolVal(False)
            return [z3.BitVecVal(0, _bits(k) or 64) for k in self.returned_kinds(frame.f)]
        *others, last = paths
        values, memory, returned, now = dict(last.values), dict(last.memory), list(last.returned), last.now
        for p in reversed(others):
            for name, v in p.values.items():
                old = values.get(name)
                values[name] = v if old is None or old.size() != v.size() or v.eq(old) else z3.If(p.now, v, old)
            for region in {*p.memory, *memory}:
                mine, its = p.memory.get(region) or self.start(region), memory.get(region) or self.start(region)
                memory[region] = mine if mine is its else _Memory(test=p.now, before=mine, other=its)
            returned = [v if v.eq(w) else z3.If(p.now, v, w) for v, w in zip(p.returned, returned, strict=True)]
            now = z3.Or(p.now, now)
        frame.values, self.memory, self.now = values, memory, self.simple(now)
        return returned

    def possible(self, c: Any) -> Any:
        """c, or False when no input makes it true: the paths that cannot be are not followed."""
        c = self.simple(c)
        if self.z3.is_true(c) or self.z3.is_false(c):
            return c
        if c.get_id() not in self.known:
            answer = self.solver.check(c)
            _note(f"possible : {answer}")
            self.known[c.get_id()] = answer != self.z3.unsat
            self.kept.append(c)
        return c if self.known[c.get_id()] else self.z3.BoolVal(False)

    def split(self, test: Any) -> tuple[Any, Any]:
        """The conditions of the two ways from here."""
        z3 = self.z3
        yes, no = self.possible(z3.And(self.now, test)), self.possible(z3.And(self.now, z3.Not(test)))
        forked = not z3.is_false(yes) and not z3.is_false(no)
        self.forks += forked
        if self.choices is None or z3.is_false(self.now):
            return yes, no
        if forked:
            k = len(self.chosen)
            self.chosen.append(self.choices[k] if k < len(self.choices) else True)
            taken = test if self.chosen[k] else self.simple(z3.Not(test))
            self.path.append(taken)
            self.solver.add(taken)
            self.known.clear()
            yes, no = (self.now, z3.BoolVal(False)) if self.chosen[k] else (z3.BoolVal(False), self.now)
            return yes, no
        return (yes, self.now) if z3.is_false(yes) else (self.now, no)

    def symbol(self, name: str, *args: Any, bits: int) -> Any:
        """An operation left unknown: the same operands give the same result."""
        z3 = self.z3
        if not args:
            return z3.BitVec(name, bits)
        return z3.Function(name, *(a.sort() for a in args), z3.BitVecSort(bits))(*args)

    def resize(self, v: Any, bits: int, *, signed: bool) -> Any:
        have = v.size()
        if bits < have:
            return self.z3.Extract(bits - 1, 0, v)
        if bits > have:
            return self.z3.SignExt(bits - have, v) if signed else self.z3.ZeroExt(bits - have, v)
        return v

    def truth(self, c: Any) -> Any:
        return self.z3.If(c, self.z3.BitVecVal(1, 8), self.z3.BitVecVal(0, 8))

    # --- memory

    def start(self, region: str) -> _Memory:
        z3 = self.z3
        if region not in self.first:
            self.first[region] = _Memory(z3.Array(f"mémoire {region}", z3.BitVecSort(64), z3.BitVecSort(8)))
        return self.first[region]

    def content(self, region: str) -> Any:
        return self.array(self.memory.get(region) or self.start(region))

    def array(self, m: _Memory) -> Any:
        z3 = self.z3
        todo = [m]
        while todo:  # the oldest first: a long function is a long chain
            m = todo[-1]
            if m.array is not None:
                todo.pop()
                continue
            assert m.before is not None
            missing = [x for x in (m.before, m.other) if x is not None and x.array is None]
            if missing:
                todo += missing
            elif m.other is not None:
                a, b = m.before.array, m.other.array
                m.array = a if a.eq(b) else z3.If(m.test, a, b)
            else:
                m.array = m.before.array
                for k in range(m.value.size() // 8):
                    cell = self.simple(z3.Extract(8 * k + 7, 8 * k, m.value))
                    m.array = z3.Store(m.array, self.simple(m.at + k), cell)
        return m.array

    def fetch(self, m: _Memory, at: Any, size: int) -> Any:
        """size bytes of m: the value last written there when that is plain to see."""
        key = (id(m), at.get_id(), size)
        if key not in self.loaded:
            self.kept += [m, at]
            self.loaded[key] = self.found(m, at, size)
        return self.loaded[key]

    def found(self, m: _Memory, at: Any, size: int) -> Any:
        z3 = self.z3
        while m.value is not None:
            away = self.simple(at - m.at)
            if not z3.is_bv_value(away):
                break
            k, written = away.as_signed_long(), m.value.size() // 8
            if k >= 0 and k + size <= written:
                return self.simple(z3.Extract(8 * (k + size) - 1, 8 * k, m.value))
            if k < written and k + size > 0:
                break  # a part of it
            assert m.before is not None
            m = m.before
        if m.other is not None and m.before is not None:
            a, b = self.fetch(m.before, at, size), self.fetch(m.other, at, size)
            return a if a.eq(b) else self.simple(z3.If(m.test, a, b))
        memory = self.array(m)
        cells = [z3.Select(memory, self.simple(at + k)) for k in reversed(range(size))]
        return z3.Concat(*cells) if size > 1 else cells[0]

    def objects(self, value: Any) -> dict[str, Any]:
        """The objects whose address value is made from, not those it was read from."""
        z3 = self.z3
        found: dict[str, Any] = {}
        seen: set[int] = set()
        todo = [value]
        while todo:
            e = todo.pop()
            if e.get_id() in seen:
                continue
            seen.add(e.get_id())
            if z3.is_const(e) and e.decl().kind() == z3.Z3_OP_UNINTERPRETED:
                if (name := str(e.decl().name())).startswith("@"):
                    found[name[1:]] = e
            elif e.decl().kind() not in (z3.Z3_OP_SELECT, z3.Z3_OP_UNINTERPRETED):
                todo += e.children() if e.decl().kind() != z3.Z3_OP_ITE else e.children()[1:]
        return found

    def region(self, address: Any) -> tuple[str, Any]:
        """The memory an address is in, and where: from the symbol of an object (`@...`) it is made from."""
        z3 = self.z3
        found = self.objects(address)
        if not found:
            return HEAP, address
        if len(found) > 1:
            raise self.stop(f"un pointeur vers {' ou '.join(sorted(found))}")
        ((name, base),) = found.items()
        return name, self.simple(z3.substitute(address, (base, z3.BitVecVal(0, 64))))

    def load(self, address: Any, size: int) -> Any:
        region, at = self.region(address)
        if not region.startswith("local "):
            self.reads.append((region, at, size, self.now))
        return self.fetch(self.memory.get(region) or self.start(region), at, size)

    def store(self, address: Any, value: Any, *, only: list[Any] | None = None) -> None:
        """value, a whole number of bytes; `only`: for each byte, whether it is written."""
        z3 = self.z3
        region, at = self.region(address)
        if not region.startswith("local ") and any(n.startswith("local ") for n in self.objects(value)):
            raise self.stop("l'adresse d'une variable locale est gardée en mémoire")
        memory = self.memory.get(region) or self.start(region)
        if only is not None:
            old = self.fetch(memory, at, value.size() // 8)
            cells = [
                z3.If(c, z3.Extract(8 * k + 7, 8 * k, value), z3.Extract(8 * k + 7, 8 * k, old))
                for k, c in enumerate(only)
            ]
            value = z3.Concat(*reversed(cells))
        self.memory[region] = _Memory(before=memory, at=at, value=self.simple(value))

    def place(self, e: s.Index, frame: _Frame) -> tuple[Any, str]:
        """The address of an element, its type."""
        if e.base in frame.values:
            kind, base = frame.kinds[e.base], frame.values[e.base]
        elif e.base in self.globals:
            kind, base = f"ptr<{self.globals[e.base].kind}>", self.z3.BitVec(f"@{e.base}", 64)
        else:
            raise self.stop(f"{e.base} n'est pas une variable connue")
        elem = _element(kind)
        if elem is None:
            raise self.stop(f"{e} : {e.base} est {kind}")
        stride, offset = ELEM_SIZE.get(elem, 8), 0
        if e.field is not None:
            if e.field.startswith("@") or (held := field_at(elem, e.field)) is None:
                raise self.stop(f"le champ de {e}")
            if "[]" in e.field:
                inner = e.field.partition("[]")[0]
                stride = ELEM_SIZE.get(_element(STRUCTS[elem][inner][0]) or "", 8)
            elem, offset = held
        index = self.value(e.index, "u64", frame)
        return self.simple(base + index * stride + offset), elem

    def read(self, e: s.Index, frame: _Frame, kind: str = "") -> Any:
        """An element, or a vector of them from this one on, when `kind` is a vector."""
        address, elem = self.place(e, frame)
        bits = _bits(kind if _vector(kind) else elem)
        if bits is None:
            raise self.stop(f"{e} : un élément {elem} entier")
        return self.load(address, bits // 8)

    # --- expressions

    def kind(self, e: s.Expr, frame: _Frame) -> str | None:
        """The type an expression is computed in; None: literals only."""
        match e:
            case s.Name(n):
                kind = frame.kinds.get(n)
                return f"ptr<{_element(kind)}>" if kind is not None and kind.startswith("[") else kind
            case s.Index(base=base, field=field):
                kind = frame.kinds.get(base) or (f"ptr<{self.globals[base].kind}>" if base in self.globals else None)
                elem = _element(kind) if kind is not None else None
                if elem is None or field is None:
                    return elem
                held = field_at(elem, field)
                return held[0] if held is not None else None
            case s.Convert(kind=kind):
                return kind
            case s.FloatLit(kind=kind):
                return kind
            case s.FnCall(fn=fn) if fn in self.functions:
                return self.functions[fn].ret
            case s.Call(fn="popcount") | s.BinOp(op="mulhi"):
                return "u64"
            case s.Ref() | s.AddrOf() | s.StrLit():
                return "ptr"
            case s.BinOp(op="<<" | ">>", lhs=lhs):
                return self.kind(lhs, frame)
            case s.BinOp(op="select", rhs=s.BinOp(lhs=lhs, rhs=rhs)) | s.BinOp(lhs=lhs, rhs=rhs):
                if e.op in s.COMPARISONS:
                    return "bool"
                if e.op == "keep":
                    return self.kind(rhs, frame)
                a, b = self.kind(lhs, frame), self.kind(rhs, frame)
                return _wider(a, b) if a is not None and b is not None else a or b
        return None

    def value(self, e: s.Expr, want: str, frame: _Frame) -> Any:
        """e in the type of what receives it: computed in that type, or in its own if wider."""
        own = self.kind(e, frame)
        kind = want
        if own is not None and _integer(own) and _integer(want):
            kind = _wider(own, want)
        elif own is not None and own != want and not isinstance(e, s.Imm | s.FloatLit):
            if _integer(own) != _integer(want) and not (_address(own) or _address(want)):
                raise self.stop(f"{e} : {own} pour {want}")
            kind = want if _address(own) or _address(want) or _vector(want) else own
        v = self.computed(e, kind, frame)
        bits = _bits(want)
        if bits is None:
            raise self.stop(f"{e} : {want}")
        if want == "bool" and kind != "bool":
            return self.truth(v != 0)
        return self.resize(v, bits, signed=_signed(kind)) if _integer(want) or _address(want) else v

    def computed(self, e: s.Expr, kind: str, frame: _Frame) -> Any:
        z3 = self.z3
        bits = _bits(kind)
        if bits is None:
            raise self.stop(f"{e} : {kind}")
        whole = _integer(kind) or _address(kind)
        match e:
            case s.Imm(v) if whole:
                return z3.BitVecVal(v, bits)
            case s.Imm(v) | s.FloatLit(v):
                return self.literal(float(v), kind, bits)
            case s.Name(n):
                if n not in frame.values:
                    if n in self.globals:
                        return z3.BitVec(f"@{n}", 64)
                    raise self.stop(f"{n} n'est pas une variable connue")
                if whole:
                    return self.resize(frame.values[n], bits, signed=_signed(frame.kinds[n]))
                if frame.values[n].size() != bits:
                    raise self.stop(f"{n}: {frame.kinds[n]} pour {kind}")
                return frame.values[n]
            case s.Index():
                held = self.read(e, frame, kind)
                return self.resize(held, bits, signed=_signed(self.kind(e, frame) or "")) if whole else held
            case s.AddrOf(symbol):
                return z3.BitVec(f"@{symbol}", 64)
            case s.StrLit(text):
                return z3.BitVec(f"@{text!r}", 64)
            case s.Ref(target=s.Index() as at):
                return self.address(at, frame)
            case s.Ref(target=s.Name(n)) if n in frame.regions:
                return frame.values[n]
            case s.Convert(kind=to, arg=arg):
                return (
                    self.resize(self.convert(to, arg, frame), bits, signed=_signed(to))
                    if whole
                    else self.convert(to, arg, frame)
                )
            case s.Call(fn=fn, arg=arg):
                inner = self.kind(arg, frame) or kind
                return self.symbol(f"{fn}:{inner}:{kind}", self.value(arg, inner, frame), bits=bits)
            case s.FnCall():
                (result,) = self.call(e, frame, 1)
                return self.resize(result, bits, signed=_signed(self.kind(e, frame) or "")) if whole else result
            case s.Masked(value=s.Index() as at, mask=mask):
                return self.masked(self.read(at, frame, kind), self.lanes(mask, at, frame))
            case s.BinOp(op="select", lhs=s.BinOp() as test, rhs=s.BinOp(lhs=x, rhs=y)):
                return z3.If(self.compared(test, frame), self.value(x, kind, frame), self.value(y, kind, frame))
            case s.BinOp(op="keep", lhs=s.BinOp() as test, rhs=x):
                return z3.If(self.compared(test, frame), self.value(x, kind, frame), z3.BitVecVal(0, bits))
            case s.BinOp(op=op) if op in s.COMPARISONS and whole:
                return self.resize(self.truth(self.compared(e, frame)), bits, signed=False)
            case s.BinOp(op=op, lhs=lhs, rhs=rhs) if not whole:
                return self.symbol(
                    f"{op}:{kind}", self.value(lhs, kind, frame), self.value(rhs, kind, frame), bits=bits
                )
            case s.BinOp(op="<<" | ">>" as op, lhs=lhs, rhs=rhs):
                count = self.value(rhs, self.kind(rhs, frame) or "u64", frame)
                count = self.resize(self.resize(count, 64, signed=False) & 63, bits, signed=False)
                return self.shifted(op, kind, self.value(lhs, kind, frame), count)
            case s.BinOp(op=op, lhs=lhs, rhs=rhs):
                return self.applied(op, kind, self.value(lhs, kind, frame), self.value(rhs, kind, frame))
        raise self.stop(f"`{e}` n'est pas suivi")

    def literal(self, v: float, kind: str, bits: int) -> Any:
        t = type_of(kind)
        elem = (t.elem if t is not None else None) or kind
        if elem not in ("f32", "f64"):
            if v != 0:
                raise self.stop(f"le littéral {v} pour {kind}")
            return self.z3.BitVecVal(0, bits)
        one = struct.pack("<f" if elem == "f32" else "<d", v)
        return self.z3.BitVecVal(int.from_bytes(one * (bits // 8 // len(one)), "little"), bits)

    def shifted(self, op: str, kind: str, a: Any, count: Any) -> Any:
        if op == "<<":
            return a << count
        return a >> count if _signed(kind) else self.z3.LShR(a, count)

    def applied(self, op: str, kind: str, a: Any, b: Any) -> Any:
        z3, signed = self.z3, _signed(kind)
        match op:
            case "+":
                return a + b
            case "-":
                return a - b
            case "*":
                return a * b
            case "&":
                return a & b
            case "|":
                return a | b
            case "^":
                return a ^ b
            case "<<" | ">>":
                return self.shifted(op, kind, a, b & 63)
            case "/" | "%":
                stops = z3.And(self.now, b == 0)
                self.trapped = self.simple(z3.Or(self.trapped, stops))
                self.now = self.simple(z3.And(self.now, b != 0))
                if op == "/":
                    return a / b if signed else z3.UDiv(a, b)
                return z3.SRem(a, b) if signed else z3.URem(a, b)
            case "min" | "max":
                less = a < b if signed else z3.ULT(a, b)
                return z3.If(less, a, b) if op == "min" else z3.If(less, b, a)
            case "mulhi":
                wide = self.resize(a, 128, signed=signed) * self.resize(b, 128, signed=signed)
                return z3.Extract(127, 64, wide)
        raise self.stop(f"l'opération {op}")

    def convert(self, to: str, arg: s.Expr, frame: _Frame) -> Any:
        own = self.kind(arg, frame) or to
        v = self.value(arg, own, frame)
        bits = _bits(to)
        if bits is None:
            raise self.stop(f"la conversion vers {to}")
        if (_integer(own) or _address(own)) and (_integer(to) or _address(to)):
            return self.truth(v != 0) if to == "bool" and own != "bool" else self.resize(v, bits, signed=_signed(own))
        return v if own == to else self.symbol(f"{own} -> {to}", v, bits=bits)

    def address(self, at: s.Index, frame: _Frame) -> Any:
        return self.place(at, frame)[0]

    def lanes(self, mask: str, at: s.Index, frame: _Frame) -> list[Any]:
        """For each byte of a vector, whether its lane is on: the top bit of the lane of the mask."""
        z3 = self.z3
        held = frame.values[mask]
        t = type_of(frame.kinds[mask])
        size = ELEM_SIZE.get((t.elem if t is not None else None) or "", 0)
        if not size:
            raise self.stop(f"le masque de {at}")
        return [
            z3.Extract(8 * size * (k // size + 1) - 1, 8 * size * (k // size + 1) - 1, held) == 1
            for k in range(held.size() // 8)
        ]

    def masked(self, v: Any, on: list[Any]) -> Any:
        z3 = self.z3
        cells = [z3.If(c, z3.Extract(8 * k + 7, 8 * k, v), z3.BitVecVal(0, 8)) for k, c in enumerate(on)]
        return z3.Concat(*reversed(cells))

    def compared(self, c: s.BinOp | s.Cond, frame: _Frame) -> Any:
        z3 = self.z3
        kinds = [k for k in (self.kind(c.lhs, frame), self.kind(c.rhs, frame)) if k is not None]
        negative = any(isinstance(e, s.Imm) and e.value < 0 for e in (c.lhs, c.rhs))
        kind = _wider(kinds[0], kinds[-1]) if kinds else "i64" if negative else "u64"
        a, b = self.value(c.lhs, kind, frame), self.value(c.rhs, kind, frame)
        if not (_integer(kind) or _address(kind)):
            test = z3.Function(f"{c.op}:{kind}", a.sort(), b.sort(), z3.BoolSort())
            return test(a, b)
        if c.op in ("==", "!="):
            return a == b if c.op == "==" else a != b
        if _signed(kind) or (isinstance(c, s.Cond) and c.signed):
            return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[c.op]
        return {"<": z3.ULT, "<=": z3.ULE, ">": z3.UGT, ">=": z3.UGE}[c.op](a, b)

    def cond(self, c: s.CondExpr, frame: _Frame) -> Any:
        """The test; what its right side does (a read) happens only when it is reached."""
        z3 = self.z3
        match c:
            case s.Cond():
                return self.simple(self.compared(c, frame))
            case s.Not(inner):
                return self.simple(z3.Not(self.cond(inner, frame)))
            case s.BoolOp(op, lhs, rhs):
                left = self.cond(lhs, frame)
                entered = self.now
                self.now = reached = self.simple(z3.And(entered, left if op == "&&" else z3.Not(left)))
                right = self.cond(rhs, frame)
                if self.now is not reached:
                    raise self.stop(f"`{c}` peut arrêter le programme")
                self.now = entered
                return self.simple(z3.And(left, right) if op == "&&" else z3.Or(left, right))
        raise self.stop(f"le test {c}")

    # --- calls

    def call(self, e: s.FnCall, frame: _Frame, results: int | None) -> list[Any]:
        f = self.functions.get(e.fn)
        if f is None or f.extern or e.via is not None or e.fn in frame.values:
            return self.unknown_call(e, frame, results)
        if len(f.params) != len(e.args):
            raise self.stop(f"`{e}` : {len(e.args)} arguments")
        return self.run(f, [self.value(a, p.kind, frame) for p, a in zip(f.params, e.args, strict=True)])

    def unknown_call(self, e: s.FnCall, frame: _Frame, results: int | None) -> list[Any]:
        """An extern: it may read and write the memory of the pointers it is given, and the shared one."""
        if results:
            raise self.stop(f"`{e}` : le résultat d'une fonction externe")
        z3 = self.z3
        args = [self.value(a, self.kind(a, frame) or "u64", frame) for a in e.args]
        reached = {HEAP} | {self.region(a)[0] for a in args if a.size() == 64}
        before = [self.content(r) for r in sorted(reached)]
        for r in sorted(reached):
            made = z3.Function(f"{e.fn} écrit {r}", *(x.sort() for x in (*args, *before)), before[0].sort())
            self.memory[r] = _Memory(made(*args, *before))
        return []

    # --- statements

    def block(self, stmts: Body, frame: _Frame) -> None:
        for st in stmts:
            if isinstance(st, s.Label):
                came = frame.labels.pop(st.name, [])
                frame.passed.add(st.name)
                if came:
                    self.join([*came, self.state(frame)], frame)
                continue
            if self.z3.is_false(self.now):
                continue
            self.line = getattr(st, "line", 0) or self.line
            self.count += 1
            if _current is not None:
                _current.statements += 1
            if self.count > MAX_STATEMENTS:
                raise self.stop(f"plus de {MAX_STATEMENTS} instructions à suivre")
            self.statement(st, frame)

    def statement(self, st: s.Stmt, frame: _Frame) -> None:
        z3 = self.z3
        match st:
            case s.OptMode() | s.Expect():
                pass
            case s.VarDecl():
                self.declare(st, frame)
            case s.Assign():
                self.assign(st, frame)
            case s.CallStmt(call=s.FnCall() as call):
                self.call(call, frame, None)
            case s.If(cond=c, then=then, orelse=orelse):
                test = self.cond(c, frame)
                yes, no = self.split(test)
                start = self.state(frame)
                self.now = yes
                self.block(then, frame)
                after = self.state(frame)
                self.back(start, frame)
                self.now = no
                self.block(orelse, frame)
                self.join([after, self.state(frame)], frame)
            case s.Match(value=value, arms=arms):
                self.match(value, arms, frame)
            case s.Loop(body=body, cond=c, latch=latch):
                self.loop(c, body, latch, frame)
            case s.Break() if frame.broken:
                self.leave_to(frame.broken[-1], frame)
            case s.Continue() if frame.continued:
                self.leave_to(frame.continued[-1], frame)
            case s.Return(value=value):
                self.leave(value, frame)
            case s.Instr(mnemonic="jmp", operands=(s.Name(label),)):
                if label in frame.passed:
                    raise self.stop(f"un saut en arrière, jmp {label}")
                self.leave_to(frame.labels.setdefault(label, []), frame)
            case s.Instr(mnemonic="ud2" | "brk"):
                self.trapped = self.simple(z3.Or(self.trapped, self.now))
                self.now = z3.BoolVal(False)
            case s.OverflowMode(mode=mode) if mode != "check":
                pass
            case s.OverflowMode():
                raise self.stop("overflow(check)")
            case _:
                raise self.stop(f"`{str(st).splitlines()[0]}` n'est pas suivi")

    def back(self, start: _State, frame: _Frame) -> None:
        self.now, frame.values, self.memory = start.now, dict(start.values), dict(start.memory)

    def declare(self, st: s.VarDecl, frame: _Frame) -> None:
        if st.kind.startswith("["):
            if st.name not in frame.regions:
                self.locals += 1
                frame.regions[st.name] = f"local {self.locals} {st.name}"
                frame.values[st.name] = self.z3.BitVec(f"@{frame.regions[st.name]}", 64)
                frame.kinds[st.name] = st.kind
            if st.init is not None:
                raise self.stop(f"`{st}`")
            return
        bits = _bits(st.kind)
        if bits is None or st.pin is not None:
            raise self.stop(f"`{st}`")
        frame.kinds[st.name] = st.kind
        old = frame.values.get(st.name)
        if old is not None and old.size() != bits:
            old = None
        if st.init is not None:
            value = self.value(st.init, st.kind, frame)
            frame.values[st.name] = self.simple(value)
        elif old is None:
            frame.values[st.name] = self.z3.BitVec(f"{st.name} sans valeur", bits)

    def assign(self, st: s.Assign, frame: _Frame) -> None:
        match st.target:
            case s.Values(items=items):
                self.several(st, items, frame)
            case s.Name(n):
                if n not in frame.values or n in frame.regions:
                    raise self.stop(f"`{st}`")
                kind = frame.kinds[n]
                if st.op and _address(kind):  # p += 2: elements
                    step = self.value(st.value, "u64", frame) * ELEM_SIZE.get(_element(kind) or "", 1)
                    if st.op not in ("+", "-"):
                        raise self.stop(f"`{st}`")
                    new = frame.values[n] + step if st.op == "+" else frame.values[n] - step
                else:
                    new = self.value(s.BinOp(st.op, s.Name(n), st.value) if st.op else st.value, kind, frame)
                frame.values[n] = self.simple(new)
            case s.Index() as at if st.op == "copy" and isinstance(st.value, s.Index):
                source, elem = self.place(st.value, frame)
                self.store(self.address(at, frame), self.load(source, ELEM_SIZE[elem]))
            case s.Index() as at:
                address, elem = self.place(at, frame)
                own = self.kind(st.value, frame) or ""
                if _vector(own):
                    elem = own
                value = self.value(s.BinOp(st.op, at, st.value) if st.op else st.value, elem, frame)
                self.store(address, value)
            case s.Masked(value=s.Index() as at, mask=mask) if not st.op:
                address, elem = self.place(at, frame)
                self.store(address, self.value(st.value, frame.kinds[mask], frame), only=self.lanes(mask, at, frame))
            case _:
                raise self.stop(f"`{st}` n'est pas suivi")

    def several(self, st: s.Assign, items: tuple[s.Expr, ...], frame: _Frame) -> None:
        if not isinstance(st.value, s.FnCall):
            raise self.stop(f"`{st}` n'est pas suivi")
        f = self.functions.get(st.value.fn)
        got = self.call(st.value, frame, len(items))
        if f is None:
            raise self.stop(f"`{st}` n'est pas suivi")
        for target, v, kind in zip(items, got, self.returned_kinds(f), strict=True):
            if not isinstance(target, s.Name) or target.ident not in frame.values:
                raise self.stop(f"`{st}` n'est pas suivi")
            to = frame.kinds[target.ident]
            new = self.resize(v, _bits(to) or 64, signed=_signed(kind)) if _integer(to) else v
            frame.values[target.ident] = self.simple(new)

    def leave(self, value: s.Expr | None, frame: _Frame) -> None:
        new: list[Any] = []
        if value is not None:
            kinds = self.returned_kinds(frame.f)
            items = value.items if isinstance(value, s.Values) else (value,)
            if len(items) == 1 and len(kinds) > 1 and isinstance(value, s.FnCall):
                new = self.call(value, frame, len(kinds))
            else:
                new = [self.simple(self.value(e, k, frame)) for e, k in zip(items, kinds, strict=True)]
        if not self.z3.is_false(self.now):
            frame.left.append(self.state(frame, new))
        self.now = self.z3.BoolVal(False)

    def match(self, value: s.Expr, arms: tuple[s.Arm, ...], frame: _Frame) -> None:
        z3 = self.z3
        kind = self.kind(value, frame) or "u64"
        v = self.value(value, kind, frame)
        start = self.state(frame)
        rest, ends = start.now, []
        for arm in arms:
            hit = z3.Or([v == self.value(x, kind, frame) for x in arm.values]) if arm.values else z3.BoolVal(True)
            self.back(start, frame)
            self.now = rest
            self.now, rest = self.split(hit)
            self.block(arm.body, frame)
            ends.append(self.state(frame))
        self.back(start, frame)
        self.now = rest
        self.join([*ends, self.state(frame)], frame)

    def loop(self, c: s.CondExpr, body: Body, latch: Body, frame: _Frame) -> None:
        """do { body; latch } while (c), `turns` times at most."""
        z3 = self.z3
        frame.broken.append([])
        open_turns = 0  # those whose test could go both ways
        for _ in range(MOST_TURNS):
            passed, forks = set(frame.passed), self.forks
            frame.continued.append([])
            self.block(body, frame)
            if came := frame.continued.pop():
                self.join([*came, self.state(frame)], frame)
            frame.passed = set(passed)  # the labels of the body, ahead again at the next turn
            self.block(latch, frame)
            frame.passed = set(passed)
            if z3.is_false(self.now):
                break
            more, done = self.split(self.cond(c, frame))
            open_turns += self.forks > forks
            self.now = done
            end = self.state(frame)
            frame.broken[-1].append(end)
            self.now = more
            if open_turns >= self.turns:
                break
            if z3.is_false(self.now):
                break
        if not z3.is_false(self.now):
            self.beyond.append(self.now)
            self.abandoned = self.choices is not None
            self.now = z3.BoolVal(False)
        self.join(frame.broken.pop(), frame)
