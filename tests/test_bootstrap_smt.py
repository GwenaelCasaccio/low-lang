"""The terms of the prover written in cpu-lang 0 (bootstrap/smt.cl, #931 P2): the same rows, the same
rewriting and the same values as src/cpu_lang/smtterm.py.

The oracle is a script of the calls optproof makes to smtterm (recorded while it proves passes of
@opt), replayed by Python and by bootstrap/smtcheck.cl: the results and the tables, byte for byte.
Random scripts add what the corpus does not build. smt.cl refuses the widths beyond 64 bits (P7):
Python replays them with the same refusal."""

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

from cpu_lang import smtterm as t
from cpu_lang.cli import app
from cpu_lang.target import X86_64

from .test_opt_proof import GEMM, SUM, _another_product, broken, proofs

ROOT = Path(__file__).parent.parent
WIDEST = 64  # smt.cl: beyond, not yet (P7)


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


def replay(script: str, monkeypatch: pytest.MonkeyPatch, *, keep: bool = False) -> str:
    """What smtcheck writes for the script, done by smtterm.py (the widths beyond 64 bits refused)."""
    real = t._row

    def row(op: int, width: int, args: tuple[int, ...] = (), num: int = 0, name: str = "") -> int:
        if width != t.ARRAY and width > WIDEST:
            raise t.SortError(f"largeur {width} : pas encore dans ir.cl")
        return real(op, width, args, num, name)

    monkeypatch.setattr(t, "_row", row)
    t.reset()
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
    next reset; a width beyond 64 bits is refused."""
    script = "\n".join([
        "var 61 8", "const 3 8", "add 2 0 1", "add 2 2 1", "eq 2 3", "show 3 6", "eval 3 1 0 250 0 0",
        "var 62 64", "extract 100 0 10", "var 63 8", "reset", "var 64 200", "reset", "true",
    ])  # fmt: skip
    want = replay(script, monkeypatch)
    assert "! extract 100 0 de 64 bits" in want
    assert "! largeur 200 : pas encore dans ir.cl" in want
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


def _random_script(r: random.Random, count: int, monkeypatch: pytest.MonkeyPatch) -> str:
    """Random calls, each on terms already made (replayed as it is written: the rows are Python's);
    then evaluations and forms of some of them. Stops at the first error."""
    rows: dict[int, list[int]] = {}
    truths: list[int] = []
    memories: list[int] = []
    lines = [f"var {_hex(f'v{k}')} {r.choice(WIDTHS)}" for k in range(4)] + [f"memory {_hex('m')}"]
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
    for x in [*r.sample(truths, min(3, len(truths))), *(r.choice(v) for v in rows.values() if v)]:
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
