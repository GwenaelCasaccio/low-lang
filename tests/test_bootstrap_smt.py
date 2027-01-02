"""The terms of the prover written in cpu-lang 0 (bootstrap/smt.cl, #931 P2): the same rows, the same
rewriting and the same values as src/cpu_lang/smtterm.py.

The oracle is a script of the calls optproof makes to smtterm (recorded while it proves passes of
@opt), replayed by Python and by bootstrap/smtcheck.cl: the results and the tables, byte for byte.
Random scripts add what the corpus does not build. P7b: smt.cl has the widths of 65 to 256 bits for
constants, variables, unknown functions, ifs, extracts, concats, sums and products (their numbers in
a pool of wide numbers); it refuses the other operations on them and the widths beyond: Python replays
them with the same refusal.

P3: the solvers of smtblast.py (bootstrap/smtblast.cl, smtsat.cl) are in the script too: the same
answers, conflicts, reasons and models (a dict's order included)."""

from __future__ import annotations

import contextlib
import functools
import random
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from cpu_lang import smtblast
from cpu_lang import smtterm as t
from cpu_lang.cli import app
from cpu_lang.target import X86_64

from .test_opt_proof import GEMM, SUM, _another_product, broken, proofs

ROOT = Path(__file__).parent.parent
WIDEST = 256  # smt.cl: beyond, not yet
WIDE_OPS = {t.CONST, t.VAR, t.APP, t.ITE, t.EXTRACT, t.CONCAT, t.ADD, t.MUL}  # the rows of more than 64 bits


# --- the script ------------------------------------------------------------------------------------


def _hex(name: str) -> str:
    return name.encode().hex() if name else "-"


def _rows(items: Any) -> str:
    items = list(items)
    return " ".join([str(len(items)), *(str(x) for x in items)])


def _value(v: int, w: int) -> int:
    return int(bool(v)) if w == t.BOOL else v & ((1 << w) - 1)


def _values(values: t.Values) -> str:
    out = [str(len(values.variables))]
    out += [f"{x} {v}" for x, v in values.variables.items()]
    out.append(str(len(values.bytes)))
    out += [f"{m} {at} {v}" for (m, at), v in values.bytes.items()]
    out.append(str(len(values.calls)))
    out += [f"{_hex(n)} {_rows(args)} {v}" for (n, args), v in values.calls.items()]
    return " ".join(out)


# each function of smtterm optproof calls: its line
LINES: dict[str, Callable[..., str]] = {
    "reset": lambda: "reset",
    "const": lambda v, w: f"const {_value(v, w)} {w}",
    "true": lambda: "true",
    "false": lambda: "false",
    "var": lambda n, w: f"var {_hex(n)} {w}",
    "memory": lambda n: f"memory {_hex(n)}",
    "not_": lambda a: f"not {a}",
    "and_": lambda *items: f"and {_rows(items)}",
    "or_": lambda *items: f"or {_rows(items)}",
    "ite": lambda c, a, b: f"ite {c} {a} {b}",
    "eq": lambda a, b: f"eq {a} {b}",
    "ne": lambda a, b: f"ne {a} {b}",
    "add": lambda *items: f"add {_rows(items)}",
    "neg": lambda a: f"neg {a}",
    "sub": lambda a, b: f"sub {a} {b}",
    "mul": lambda a, b: f"mul {a} {b}",
    "band": lambda a, b: f"band {a} {b}",
    "bor": lambda a, b: f"bor {a} {b}",
    "bxor": lambda a, b: f"bxor {a} {b}",
    "bnot": lambda a: f"bnot {a}",
    "shift": lambda k, a, s: f"shift {k} {a} {s}",
    "division": lambda k, a, b: f"division {k} {a} {b}",
    "compare": lambda k, a, b: f"compare {k} {a} {b}",
    "extract": lambda hi, lo, a: f"extract {hi} {lo} {a}",
    "concat": lambda *items: f"concat {_rows(items)}",
    "zext": lambda n, a: f"zext {n} {a}",
    "sext": lambda n, a: f"sext {n} {a}",
    "store": lambda m, at, v: f"store {m} {at} {v}",
    "select": lambda m, at: f"select {m} {at}",
    "app": lambda n, items, w: f"app {_hex(n)} {w} {_rows(items)}",
    "app_memory": lambda n, items: f"appm {_hex(n)} {_rows(items)}",
    "substitute": lambda x, old, new: f"substitute {x} {old} {new}",
    "rebuild": lambda x, items: f"rebuild {x} {_rows(items)}",
    "evaluate": lambda x, values, memo=None: f"eval {x} {_values(values)}",
    "show": lambda x, depth=6: f"show {x} {depth}",
}


@contextlib.contextmanager
def recorded(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """The calls made to smtterm from outside it, one line each, in their order."""
    lines: list[str] = []
    depth = [0]

    def wrapped(name: str, real: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(real)
        def call(*args: Any, **kwargs: Any) -> Any:
            if depth[0] == 0:
                lines.append(LINES[name](*args, **kwargs))
            depth[0] += 1
            try:
                return real(*args, **kwargs)
            finally:
                depth[0] -= 1

        return call

    for name in LINES:
        monkeypatch.setattr(t, name, wrapped(name, getattr(t, name)))

    # the solvers (P3): numbered as they are made, their models too
    numbers: dict[int, int] = {}
    counts = {"solver": 0, "model": 0}
    made: list[object] = []  # keeps the solvers and models alive: their id() stays theirs

    def entered(line: Callable[..., str], real: Callable[..., Any], tag: str = "") -> Callable[..., Any]:
        def call(self: Any, *args: Any) -> Any:
            top = depth[0] == 0
            if top:
                lines.append(line(self, *args))
            depth[0] += 1
            try:
                result = real(self, *args)
            finally:
                depth[0] -= 1
            if tag == "solver" or (tag == "model" and top):
                x = self if tag == "solver" else result
                made.append(x)
                numbers[id(x)] = counts[tag]
                counts[tag] += 1
            return result

        return call

    solver = smtblast.Solver
    monkeypatch.setattr(solver, "__init__", entered(lambda s, b: f"solver {b}", solver.__init__, "solver"))
    monkeypatch.setattr(solver, "add", entered(lambda s, *x: f"sadd {numbers[id(s)]} {_rows(x)}", solver.add))
    monkeypatch.setattr(solver, "push", entered(lambda s: f"spush {numbers[id(s)]}", solver.push))
    monkeypatch.setattr(solver, "pop", entered(lambda s: f"spop {numbers[id(s)]}", solver.pop))
    monkeypatch.setattr(solver, "check", entered(lambda s, *x: f"check {numbers[id(s)]} {_rows(x)}", solver.check))
    monkeypatch.setattr(solver, "model", entered(lambda s: f"model {numbers[id(s)]}", solver.model, "model"))
    smallest = entered(lambda s, x: f"smallest {numbers[id(s)]} {_rows(x)}", solver.smallest, "model")
    monkeypatch.setattr(solver, "smallest", smallest)
    model = smtblast.Model
    monkeypatch.setattr(model, "eval", entered(lambda m, x: f"meval {numbers[id(m)]} {x}", model.eval))
    yield lines
    monkeypatch.undo()


# --- Python's replay -------------------------------------------------------------------------------


def _name(word: str) -> str:
    return "" if word == "-" else bytes.fromhex(word).decode()


def _table() -> list[str]:
    tb = t.table
    out = []
    for k in range(len(tb.op)):
        args = ",".join(str(x) for x in tb.args[k])
        name = f" {tb.name[k]}" if tb.name[k] else ""
        out.append(f"t {k} {tb.op[k]} {tb.width[k]} {tb.num[k]} [{args}]{name}")
    return out


SOLVERS: list[smtblast.Solver] = []  # those of the script replayed, in their order
MODELS: list[smtblast.Model] = []


def _call(op: str, words: list[str]) -> str:
    nums = iter(words)

    def n() -> int:
        return int(next(nums))

    def items() -> list[int]:
        return [n() for _ in range(n())]

    match op:
        case "const":
            return str(t.const(n(), n()))
        case "var":
            return str(t.var(_name(next(nums)), n()))
        case "memory":
            return str(t.memory(_name(next(nums))))
        case "true" | "false":
            return str(t.true() if op == "true" else t.false())
        case "not" | "neg" | "bnot":
            return str({"not": t.not_, "neg": t.neg, "bnot": t.bnot}[op](n()))
        case "and" | "or" | "add" | "concat":
            return str({"and": t.and_, "or": t.or_, "add": t.add, "concat": t.concat}[op](*items()))
        case "app":
            name, w = _name(next(nums)), n()
            return str(t.app(name, items(), w))
        case "appm":
            return str(t.app_memory(_name(next(nums)), items()))
        case "rebuild":
            x = n()
            return str(t.rebuild(x, tuple(items())))
        case "shift" | "division" | "compare":
            return str({"shift": t.shift, "division": t.division, "compare": t.compare}[op](n(), n(), n()))
        case "extract" | "ite" | "store" | "substitute":
            f = {"extract": t.extract, "ite": t.ite, "store": t.store, "substitute": t.substitute}[op]
            return str(f(n(), n(), n()))
        case "eval":
            x = n()
            values = t.Values()
            for _ in range(n()):
                y = n()
                values.variables[y] = n()
            for _ in range(n()):
                m, at = n(), n()
                values.bytes[m, at] = n()
            for _ in range(n()):
                name = _name(next(nums))
                key = tuple(items())
                values.calls[name, key] = n()
            return str(t.evaluate(x, values))
        case "show":
            return t.show(n(), n())
        case "solver":
            SOLVERS.append(smtblast.Solver(n()))
            return str(len(SOLVERS) - 1)
        case "sadd" | "spush" | "spop":
            solver = SOLVERS[n()]
            if op == "sadd":
                solver.add(*items())
            else:
                (solver.push if op == "spush" else solver.pop)()
            return "0"
        case "check":
            solver = SOLVERS[n()]
            answer = solver.check(*items())
            return f"{answer} {solver.conflicts} {_hex(solver.reason)}"
        case "model" | "smallest":
            solver = SOLVERS[n()]
            MODELS.append(solver.model() if op == "model" else solver.smallest(items()))
            return f"{len(MODELS) - 1} {_values(MODELS[-1].values)}"
        case "meval":
            model = MODELS[n()]
            return str(model.eval(n()))
    binary: dict[str, Callable[[int, int], int]] = {
        "eq": t.eq,
        "ne": t.ne,
        "sub": t.sub,
        "mul": t.mul,
        "band": t.band,
        "bor": t.bor,
        "bxor": t.bxor,
        "zext": t.zext,
        "sext": t.sext,
        "select": t.select,
    }
    return str(binary[op](n(), n()))


def _run(line: str) -> str:
    op, *words = line.split()
    return _call(op, words)


def _refused(w: int) -> None:
    if w != t.ARRAY and w > 64:
        raise t.SortError(f"largeur {w} : pas encore dans ir.cl")


def _narrow(real: Callable[..., int], first: int, count: int = 2) -> Callable[..., int]:
    """An operation smt.cl does on 64 bits at most: its operands' width checked first, as smt.cl does."""

    def call(*args: Any) -> int:
        _refused(t._bv(*args[first : first + count]))
        return real(*args)

    return call


def _sext(n: int, a: int) -> int:
    w = t._bv(a)
    if n:
        _refused(w + n)
    return REAL_SEXT(n, a)


REAL_SEXT = t.sext


def _smallest(self: smtblast.Solver, symbols: list[int]) -> smtblast.Model:
    for x in symbols:
        _refused(t.width(x))
    return REAL_SMALLEST(self, symbols)


REAL_SMALLEST = smtblast.Solver.smallest


def replay(script: str, monkeypatch: pytest.MonkeyPatch, *, keep: bool = False) -> str:
    """What smtcheck writes for the script, done by smtterm.py (what smt.cl does not do refused)."""
    real = t._row

    def row(op: int, width: int, args: tuple[int, ...] = (), num: int = 0, name: str = "") -> int:
        if width != t.ARRAY and width > 64 and (width > WIDEST or op not in WIDE_OPS):
            raise t.SortError(f"largeur {width} : pas encore dans ir.cl")
        return real(op, width, args, num, name)

    monkeypatch.setattr(t, "_row", row)
    monkeypatch.setattr(t, "_bitwise", _narrow(t._bitwise, 1))
    monkeypatch.setattr(t, "bnot", _narrow(t.bnot, 0, 1))
    for name in ("shift", "division", "compare"):
        monkeypatch.setattr(t, name, _narrow(getattr(t, name), 1))
    monkeypatch.setattr(t, "sext", _sext)
    monkeypatch.setattr(smtblast.Solver, "smallest", _smallest)
    t.reset()
    SOLVERS.clear()
    MODELS.clear()
    out: list[str] = []
    skipping = False
    for line in script.splitlines():
        op, *words = line.split()
        if op == "reset":
            out += _table()
            t.reset()
            skipping = False
        elif not skipping:
            try:
                out.append(f"= {_call(op, words)}")
            except t.SortError as e:
                out.append(f"! {e}")
                skipping = True
    out += _table()
    if not keep:  # keep: the table and the width check stay, to go on building (the random scripts)
        monkeypatch.undo()
    return "\n".join(out) + "\n"


# --- smt.cl's --------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def smtcheck(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str], str]:
    exe = tmp_path_factory.mktemp("smt") / "smtcheck"
    res = CliRunner().invoke(app, ["build", str(ROOT / "bootstrap" / "smtcheck.cl"), "-o", str(exe)])
    assert res.exit_code == 0, res.output

    def run(script: str) -> str:
        path = exe.parent / "script.txt"
        path.write_text(script)
        got = subprocess.run([*X86_64.runner, str(exe), str(path)], capture_output=True, check=False, timeout=120)
        assert got.returncode == 0, got.stderr[:300]
        return got.stdout.decode()

    return run


def _first_difference(want: str, got: str) -> str:
    for k, (a, b) in enumerate(zip(want.splitlines(), got.splitlines(), strict=False)):
        if a != b:
            return f"line {k + 1}: Python {a!r}, smt.cl {b!r}"
    return f"lengths {len(want.splitlines())} and {len(got.splitlines())}"


def _same(script: str, smtcheck: Callable[[str], str], monkeypatch: pytest.MonkeyPatch) -> None:
    want, got = replay(script, monkeypatch), smtcheck(script)
    assert want == got, _first_difference(want, got)


def test_a_small_script(smtcheck: Callable[[str], str], monkeypatch: pytest.MonkeyPatch) -> None:
    """The sum a + 3 + 3 is a + 6; an extract beyond the width is an error, the rest skipped until the
    next reset; a width beyond 256 bits is refused."""
    script = "\n".join([
        "var 61 8", "const 3 8", "add 2 0 1", "add 2 2 1", "eq 2 3", "show 3 6", "eval 3 1 0 250 0 0",
        "var 62 64", "extract 100 0 10", "var 63 8", "reset", "var 64 300", "reset", "true",
    ])  # fmt: skip
    want = replay(script, monkeypatch)
    assert "! extract 100 0 de 64 bits" in want
    assert "! largeur 300 : pas encore dans ir.cl" in want
    _same(script, smtcheck, monkeypatch)


# --- random scripts --------------------------------------------------------------------------------

WIDTHS = (1, 4, 8, 16, 32, 64)


def _random_call(r: random.Random, rows: dict[int, list[int]], truths: list[int], memories: list[int]) -> str:
    """A call on rows of one width (most of them) or of two (an error), on truths, on memories."""
    w = r.choice([x for x in rows if rows[x]])
    a, b = r.choice(rows[w]), r.choice(rows[w])
    pick = r.randrange(16)
    if pick == 0:
        return f"const {r.choice([0, 1, (1 << w) - 1, r.randrange(1 << w)])} {w}"
    if pick == 1:
        return f"{r.choice(['sub', 'mul', 'band', 'bor', 'bxor'])} {a} {b}"
    if pick == 2:
        return f"shift {r.choice([t.SHL, t.LSHR, t.ASHR])} {a} {b}"
    if pick == 3:
        return f"division {r.choice([t.UDIV, t.UREM, t.SDIV, t.SREM])} {a} {b}"
    if pick == 4:
        return f"compare {r.choice([t.ULT, t.ULE, t.SLT, t.SLE])} {a} {b}"
    if pick == 5:
        return f"eq {a} {b}"
    if pick == 6:
        lo = r.randrange(w)
        return f"extract {r.randrange(lo, w)} {lo} {a}"
    if pick == 7:
        return f"concat 2 {a} {b}"
    if pick == 8:
        return f"{r.choice(['zext', 'sext'])} {r.randrange(0, 9)} {a}"
    if pick == 9 and truths:
        return f"ite {r.choice(truths)} {a} {b}"
    if pick == 10 and truths:
        return f"{r.choice(['and', 'or'])} 2 {r.choice(truths)} {r.choice(truths)}"
    if pick == 11 and truths:
        return f"not {r.choice(truths)}"
    if pick == 12 and rows.get(64) and rows.get(8):
        return f"store {r.choice(memories)} {r.choice(rows[64])} {r.choice(rows[8])}"
    if pick == 13 and rows.get(64):
        return f"select {r.choice(memories)} {r.choice(rows[64])}"
    if pick == 14:
        return f"add 2 {a} {r.choice(rows[r.choice(list(rows))])}"  # perhaps two widths: an error
    if pick == 15:
        return f"app {_hex('f')} {w} 2 {a} {b}"
    return f"add 3 {a} {b} {a}"


def _random_script(r: random.Random, count: int, monkeypatch: pytest.MonkeyPatch, *, questions: bool = False) -> str:
    """Random calls, each on terms already made (replayed as it is written: the rows are Python's);
    then evaluations and forms of some of them (not for questions). Stops at the first error."""
    rows: dict[int, list[int]] = {}
    truths: list[int] = []
    memories: list[int] = []
    widths = WIDTHS[:4] if questions else WIDTHS  # the circuits of 64-bit divisions: slow in Python
    lines = [f"var {_hex(f'v{k}')} {r.choice(widths)}" for k in range(4)] + [f"memory {_hex('m')}"]
    replay("\n".join(lines), monkeypatch, keep=True)
    for k in range(len(lines)):
        w = t.width(k)
        (memories if w == t.ARRAY else rows.setdefault(w, [])).append(k)
    for _ in range(count):
        line = _random_call(r, rows, truths, memories)
        lines.append(line)
        try:
            made = int(_call(line.split()[0], line.split()[1:]))
        except t.SortError:
            if questions:  # the questions want no error: the call taken back, the rows it made too
                lines.pop()
                monkeypatch.undo()
                replay("\n".join(lines), monkeypatch, keep=True)
                continue
            break
        width = t.width(made)
        if width == t.BOOL:
            truths.append(made)
        elif width == t.ARRAY:
            memories.append(made)
        elif width <= WIDEST:
            rows.setdefault(width, []).append(made)
        else:
            break
    variables = [x for x in range(len(t.table.op)) if t.op(x) == t.VAR]
    for x in [] if questions else [*r.sample(truths, min(3, len(truths))), *(r.choice(v) for v in rows.values() if v)]:
        values = [f"{y} {r.randrange(1 << t.width(y))}" for y in variables]
        reads = [f"{m} {r.randrange(1 << 64)} {r.randrange(256)}" for m in memories[:2]]
        lines.append(" ".join(["eval", str(x), str(len(values)), *values, str(len(reads)), *reads, "0"]))
        lines.append(f"show {x} {r.randrange(8)}")
    monkeypatch.undo()
    return "\n".join(lines) + "\n"


def test_random_scripts(smtcheck: Callable[[str], str], monkeypatch: pytest.MonkeyPatch) -> None:
    """150 scripts of 60 calls, one smtcheck each 25 (one build of smtcheck for all)."""
    for seed in range(6):
        r = random.Random(seed)
        script = "".join(_random_script(r, 60, monkeypatch) + "reset\n" for _ in range(25))
        _same(script, smtcheck, monkeypatch)


# --- wide numbers (P7b) ---------------------------------------------------------------------------


def _wide_value(r: random.Random, w: int) -> int:
    """A value of w bits where the carries and the overflows are: near 0, near the top, at a word's edge."""
    edge = 64 * r.randrange(1, 4)
    return r.choice([
        0, 1, 2, (1 << w) - 1, (1 << w) - 2, r.randrange(1 << w), (1 << min(edge, w - 1)) - 1,
        1 << min(edge, w - 1), (1 << w) - (1 << min(edge, w - 1)), 0x5A5A5A5A00000000 + r.randrange(4),
    ]) & ((1 << w) - 1)  # fmt: skip


def _random_wide_call(r: random.Random, rows: dict[int, list[int]], truths: list[int]) -> str:
    """A call of the wide arithmetic: sums, products, opposites, slices, joins, tests, unknown results."""
    wide = [x for x in rows if rows[x] and x > 64]
    w = r.choice(wide or [x for x in rows if rows[x]])
    a, b = r.choice(rows[w]), r.choice(rows[w])
    pick = r.randrange(40)
    if pick == 0:
        return f"const {_wide_value(r, w)} {w}"
    if pick == 1:
        return f"{r.choice(['sub', 'mul'])} {a} {b}"
    if pick == 2:
        return f"neg {a}"
    if pick == 3:
        return f"add {r.choice([2, 3])} {a} {b} {r.choice(rows[w])}"
    if pick == 4:
        lo = r.randrange(w)
        return f"extract {r.randrange(lo, min(w, lo + r.choice([8, 64, 100, 256])))} {lo} {a}"
    if pick == 5:
        fits = [x for x in rows if rows[x] and x + w <= WIDEST]
        return f"concat 2 {a} {r.choice(rows[r.choice(fits)])}" if fits else f"neg {a}"
    if pick == 6:
        return f"eq {a} {b}"
    if pick == 7 and truths:
        return f"ite {r.choice(truths)} {a} {b}"
    if pick == 8:
        return f"app {_hex('f')} {w} 2 {a} {b}"
    if pick == 9:
        return f"zext {r.randrange(0, 80)} {a}"
    if pick == 10:  # what smt.cl does not do on more than 64 bits: refused
        return r.choice(
            [f"compare {t.ULT} {a} {b}", f"shift {t.SHL} {a} {b}", f"band {a} {b}", f"bnot {a}", f"sext 3 {a}"]
        )
    return r.choice([f"add 2 {a} {b}", f"mul {a} {b}", f"sub {a} {b}", f"const {_wide_value(r, w)} {w}"])


def _random_wide_script(r: random.Random, count: int, monkeypatch: pytest.MonkeyPatch) -> str:
    """Random wide terms (the rows replayed as they are made), then their values and their forms."""
    widths = [r.randrange(65, WIDEST + 1) for _ in range(3)] + [r.choice([8, 64])]
    lines = [f"var {_hex(f'v{k}')} {w}" for k, w in enumerate(widths)]
    lines += [f"const {_wide_value(r, w)} {w}" for w in widths]
    replay("\n".join(lines), monkeypatch, keep=True)
    rows: dict[int, list[int]] = {}
    truths: list[int] = []
    for k in range(len(t.table.op)):
        rows.setdefault(t.width(k), []).append(k)
    for _ in range(count):
        line = _random_wide_call(r, rows, truths)
        lines.append(line)
        try:
            made = int(_call(line.split()[0], line.split()[1:]))
        except t.SortError:
            break
        width = t.width(made)
        if width == t.BOOL:
            truths.append(made)
        elif width != t.ARRAY:
            rows.setdefault(width, []).append(made)
    variables = [x for x in range(len(t.table.op)) if t.op(x) == t.VAR]
    for x in [*r.sample(truths, min(3, len(truths))), *(r.choice(v) for v in rows.values() if v)]:
        values = [f"{y} {_wide_value(r, t.width(y))}" for y in variables]
        lines.append(" ".join(["eval", str(x), str(len(values)), *values, "0", "0"]))
        lines.append(f"show {x} {r.randrange(8)}")
    monkeypatch.undo()
    return "\n".join(lines) + "\n"


def test_random_wide_scripts(smtcheck: Callable[[str], str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Wide arithmetic (65 to 256 bits, carries and overflows): the same rows, numbers and values as
    Python's ints; the operations smt.cl does not do on them refused the same way."""
    for seed in range(6):
        r = random.Random(seed)
        script = "".join(_random_wide_script(r, 50, monkeypatch) + "reset\n" for _ in range(25))
        _same(script, smtcheck, monkeypatch)


def _random_wide_questions(r: random.Random, monkeypatch: pytest.MonkeyPatch) -> str:
    """Questions on wide terms: a sum equal to a constant, unknown results compared, a product by a
    constant; the same answers and models (the wide values of the variables and of the calls)."""
    replay("", monkeypatch, keep=True)
    lines: list[str] = []

    def emit(line: str) -> str:
        lines.append(line)
        return _run(line)

    w = r.choice([65, 96, 128, 200, 256])
    x, y = int(emit(f"var {_hex('x')} {w}")), int(emit(f"var {_hex('y')} {w}"))
    k = int(emit(f"const {_wide_value(r, w)} {w}"))
    total = int(emit(f"add 2 {x} {k}"))
    asked = [
        int(emit(f"eq {total} {emit(f'const {_wide_value(r, w)} {w}')}")),
        int(emit(f"ne {emit(f'app {_hex(chr(102))} {w} 1 {x}')} {emit(f'app {_hex(chr(102))} {w} 1 {y}')}")),
    ]
    high, low = emit(f"extract {w - 1} {w // 2} {x}"), emit(f"extract {w // 2 - 1} 0 {y}")
    asked.append(int(emit(f"eq {emit(f'mul {k} {y}')} {emit(f'concat 2 {high} {low}')}")))
    s = int(emit(f"solver {r.choice([30, 1000])}"))
    emit(f"sadd {s} {_rows(r.sample(asked, r.randrange(1, 4)))}")
    answer = emit(f"check {s} 0").split()[0]
    if answer == "sat":
        m = emit(f"model {s}").split()[0]
        for v in (x, y, total):
            emit(f"meval {m} {v}")
    monkeypatch.undo()
    return "\n".join(lines) + "\n"


def test_random_wide_questions(smtcheck: Callable[[str], str], monkeypatch: pytest.MonkeyPatch) -> None:
    """20 questions on wide terms: the same answers, conflicts and models."""
    for seed in range(20):
        _same(_random_wide_questions(random.Random(seed), monkeypatch), smtcheck, monkeypatch)


# --- random questions (P3) -------------------------------------------------------------------------


def _random_questions(r: random.Random, count: int, monkeypatch: pytest.MonkeyPatch) -> str:
    """Random terms (as _random_script), a factoring (x * y = c, 1 < x, 1 < y: conflicts for the CDCL),
    then two solvers asked in turn: their variables made between each other's. Stops at the first
    error, as the replay does."""
    script = _random_script(r, count, monkeypatch, questions=True)
    lines = script.splitlines()
    if "\n! " in "\n" + replay(script, monkeypatch, keep=True):  # an error: the rest skipped
        monkeypatch.undo()
        return script

    def emit(line: str) -> str:
        lines.append(line)
        return _run(line)

    try:
        truths = [x for x in range(len(t.table.op)) if t.width(x) == t.BOOL and t.op(x) != t.CONST]
        w = r.choice([6, 8, 12, 16])
        x, y = int(emit(f"var {_hex('fx')} {w}")), int(emit(f"var {_hex('fy')} {w}"))
        one = int(emit(f"const 1 {w}"))
        c = r.choice([r.randrange(2, 1 << (w // 2)) * r.randrange(2, 1 << (w // 2)), r.randrange(1 << w)])
        product = int(emit(f"mul {x} {y}"))
        factoring = [
            int(emit(f"eq {product} {emit(f'const {c} {w}')}")),
            int(emit(f"compare {t.ULT} {one} {x}")),
            int(emit(f"compare {t.ULT} {one} {y}")),
        ]
        variables = [v for v in range(len(t.table.op)) if t.op(v) == t.VAR]
        solvers = [int(emit(f"solver {r.choice([2, 30, 1000])}")) for _ in range(2)]
        for s in solvers:
            asked = [*r.sample(truths, min(len(truths), r.randrange(4))), *r.sample(factoring, r.randrange(4))]
            emit(f"sadd {s} {_rows(asked)}")
        for _ in range(3):
            s = r.choice(solvers)
            emit(f"spush {s}")
            emit(f"sadd {s} {_rows(r.sample(truths, min(len(truths), 1)))}")
            answer = emit(f"check {s} {_rows(r.sample(factoring + truths, 2))}").split()[0]
            if answer == "sat":
                m = emit(f"model {s}").split()[0]
                for v in r.sample(variables, min(3, len(variables))):
                    emit(f"meval {m} {v}")
            emit(f"spop {s}")
            answer = emit(f"check {s} 0").split()[0]
            if answer == "sat":
                shown = r.sample(variables, min(4, len(variables)))
                m = emit(f"smallest {s} {_rows(shown)}").split()[0]
                emit(f"meval {m} {r.choice(factoring)}")
    except t.SortError:
        pass
    monkeypatch.undo()
    return "\n".join(lines) + "\n"


def test_random_questions(smtcheck: Callable[[str], str], monkeypatch: pytest.MonkeyPatch) -> None:
    """60 scripts of questions: the same answers, conflicts, reasons and models."""
    for seed in range(60):
        _same(_random_questions(random.Random(seed), 30, monkeypatch), smtcheck, monkeypatch)


def _random_cnf(r: random.Random, monkeypatch: pytest.MonkeyPatch) -> str:
    """A random 3-SAT near its threshold (4.26 clauses a variable), of 1-bit variables: hundreds of
    conflicts, restarts, the activities rescaled; sometimes a budget it runs out of."""
    replay("", monkeypatch, keep=True)
    lines: list[str] = []

    def emit(line: str) -> str:
        lines.append(line)
        return _run(line).split()[0]

    n = r.choice([40, 60, 80, 100])
    one = emit("const 1 1")
    bits = [emit(f"var {_hex(f'p{k}')} 1") for k in range(n)]
    pos = [emit(f"eq {x} {one}") for x in bits]
    neg = [emit(f"not {x}") for x in pos]
    clauses = [
        emit("or 3 " + " ".join(r.choice((pos, neg))[v] for v in r.sample(range(n), 3))) for _ in range(n * 426 // 100)
    ]
    s = emit(f"solver {r.choice([50, 300, 100000])}")
    emit(f"sadd {s} {_rows(clauses)}")
    if emit(f"check {s} 0") == "sat":
        emit(f"model {s}")
    emit(f"check {s} 2 {pos[0]} {neg[1]}")
    if emit(f"check {s} 0") == "sat":
        emit(f"smallest {s} {_rows(bits[:8])}")
    monkeypatch.undo()
    return "\n".join(lines) + "\n"


def test_random_cnf(smtcheck: Callable[[str], str], monkeypatch: pytest.MonkeyPatch) -> None:
    """12 random 3-SAT: the same conflicts, one by one, as smtsat.py."""
    for seed in range(12):
        _same(_random_cnf(random.Random(seed), monkeypatch), smtcheck, monkeypatch)


# --- the corpus: what optproof builds ----------------------------------------------------------------


@pytest.mark.parametrize(
    "source",
    [
        SUM % ("", "@opt(if_convert)", "if (a[i] > k) { t += 1 }"),
        GEMM,
        "licm-wrong",
    ],
    ids=["if_convert", "gemm", "licm-wrong"],
)
def test_the_calls_of_optproof(source: str, smtcheck: Callable[[str], str], monkeypatch: pytest.MonkeyPatch) -> None:
    """The terms of the proofs of passes, those of a pass found wrong and its smallest values too."""
    if source == "licm-wrong":
        broken(monkeypatch, "licm", _another_product)
        source = SUM % ("", "@opt(licm)", "t ^= a[i] + k * k")
    with recorded(monkeypatch) as lines:
        proofs(source)
    assert len(lines) > 100
    _same("\n".join(lines) + "\n", smtcheck, monkeypatch)
