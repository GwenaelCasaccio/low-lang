"""--validate: a pass of @opt proved on the function it changed, a wrong one found (#367)."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from cpu_lang import opt, optproof
from cpu_lang import syntax as s
from cpu_lang.cli import app
from cpu_lang.optscope import Body, Scope

from .test_comptime_functions import both
from .test_opt import build
from .test_opt_require import ODDS


def proofs(source: str, target: str = "x86_64", turns: int = 3) -> tuple[list[str], list[str]]:
    with optproof.validated(turns):
        program, errors = build(source, target)
    return [a.proof for a in program.applied], errors


def changed(node: Any, change: Callable[[Any], Any]) -> Any:
    """The tree with change(n) in place of each node n it returns something for."""
    new = change(node)
    if new is not None:
        return new
    if isinstance(node, tuple):
        return tuple(changed(x, change) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return dataclasses.replace(
            node, **{f.name: changed(getattr(node, f.name), change) for f in dataclasses.fields(node)}
        )
    return node


def broken(monkeypatch: pytest.MonkeyPatch, name: str, change: Callable[[Any], Any]) -> None:
    """The pass `name`, then a mistake in what it made."""
    real = opt.PASSES[name]

    def wrong(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
        after, effect = real(scope, p, body)
        bad = changed(after, change)
        assert bad != after
        return bad, effect

    monkeypatch.setitem(opt.PASSES, name, wrong)


SUM = """
fn f(a: ptr<u64>, b: ptr<u64>%s, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    %s
    for (var i: u64 = 0; i < n; i += 1) {
        %s
    }
    return t
}
"""

GEMM = """
fn gemm(a: ptr<f32>, b: ptr<f32>, c: ptr<f32> noalias, n: u64) {
    @opt(licm, cse)
    for (var i: u64 = 0; i < n; i += 1) {
        for (var p: u64 = 0; p < n; p += 1) {
            for (var j: u64 = 0; j < n; j += 1) {
                c[i * n + j] = c[i * n + j] + a[i * n + p] * b[p * n + j]
            }
        }
    }
}
"""

FUSE = """
fn f(a: ptr<u64>, b: ptr<u64> noalias, n: u64) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    opt(fuse) {
        for (i = 0; i < n; i += 1) { b[i] = a[i] * 2 }
        for (i = 0; i < n; i += 1) { t += b[i] }
    }
    return t
}
"""


@both
@pytest.mark.parametrize(
    "source",
    [
        SUM % ("", "@opt(licm)", "t ^= a[i] + k * k"),
        SUM % ("", "@opt(cse)", "t ^= a[i * 3 + k] + (i * 3 + k)"),
        SUM % ("", "@opt(strength_reduce)", "t ^= a[i] + i * 24"),
        SUM % ("", "@opt(if_convert)", "if (a[i] > k) { t += 1 }"),
        GEMM,
        FUSE,
        "import std.iter\n" + ODDS.replace(", require(cycles_per_iter)", ""),
    ],
    ids=["licm", "cse", "strength_reduce", "if_convert", "gemm", "fuse", "flatten"],
)
def test_a_right_pass_is_proved(source: str, target: str) -> None:
    said, errors = proofs(source, target)
    assert not errors
    assert said and all(x.startswith("prouvée pour toutes les entrées") for x in said), said


def _other_factor(n: Any) -> Any:
    return s.Imm(23) if n == s.Imm(24) else None


def _arms_swapped(n: Any) -> Any:
    if isinstance(n, s.BinOp) and n.op == "pick":
        return s.BinOp("pick", n.rhs, n.lhs)
    return None


def _one_turn_more(n: Any) -> Any:
    if isinstance(n, s.Loop) and isinstance(n.cond, s.Cond):
        return dataclasses.replace(n, cond=dataclasses.replace(n.cond, op="<="))
    return None


def _another_product(n: Any) -> Any:
    return s.BinOp("+", n.lhs, n.rhs) if n == s.BinOp("*", s.Name("k"), s.Name("k")) else None


@pytest.mark.parametrize(
    ("name", "body", "mistake", "what"),
    [
        ("strength_reduce", "t ^= a[i] + i * 24", _other_factor, "le résultat"),
        ("if_convert", "if (a[i] > k) { t += 1 }", _arms_swapped, "le résultat"),
        ("licm", "t ^= a[i] + k * k", _another_product, "le résultat"),
        ("licm", "b[i] = k * k", _another_product, "la mémoire"),
        ("licm", "b[i] = k * k", _one_turn_more, "la mémoire"),
    ],
)
def test_a_wrong_pass_is_found(
    monkeypatch: pytest.MonkeyPatch, name: str, body: str, mistake: Callable[[Any], Any], what: str
) -> None:
    broken(monkeypatch, name, mistake)
    _, errors = proofs(SUM % ("", f"@opt({name})", body))
    assert len(errors) == 1
    assert errors[0].startswith(f"@opt({name}) : la passe change le programme : {what} change avec a = ")
    assert ", n = " in errors[0]


def test_the_values_are_the_smallest(monkeypatch: pytest.MonkeyPatch) -> None:
    """The counterexample does not depend on the solver: each parameter in its order, its bits from the
    highest made 0 when they can be (#931)."""
    broken(monkeypatch, "licm", _another_product)
    _, errors = proofs(SUM % ("", "@opt(licm)", "t ^= a[i] + k * k"))
    said = "le résultat change avec a = 0x0, b = 0x0, n = 3, k = 1"
    assert errors == [f"@opt(licm) : la passe change le programme : {said}"]


def test_a_proof_holds_no_time() -> None:
    """The same text on every machine: the time is in Applied.seconds, the command prints it (#931)."""
    source = SUM % ("", "@opt(licm)", "t ^= a[i] + k * k")
    first, _ = proofs(source)
    again, _ = proofs(source)
    assert first == again == ["prouvée pour toutes les entrées, jusqu'à 3 tours par boucle"]


def test_the_budget_is_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(optproof, "BUDGET_STATEMENTS", 0)
    said, errors = proofs(SUM % ("", "@opt(licm)", "t ^= a[i] + k * k"))
    assert not errors
    assert said == ["non vérifiée : pas de conclusion en 0 instructions suivies"]


def test_the_trace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """What each proof followed and asked, appended to a file: the oracle of ir.cl (#931)."""
    trace = tmp_path / "trace.txt"
    monkeypatch.setenv(optproof.TRACE, str(trace))
    proofs(SUM % ("", "@opt(licm)", "t ^= a[i] + k * k"))
    lines = trace.read_text().splitlines()
    assert lines[0] == "preuve f ligne 4"
    assert lines[1] == "chemin -"
    assert "possible : sat" in lines and "question une lecture que la fonction ne faisait pas : unsat" in lines
    assert lines[-1] == "verdict True : prouvée pour toutes les entrées, jusqu'à 3 tours par boucle"


def test_a_read_moved_past_a_store(monkeypatch: pytest.MonkeyPatch) -> None:
    """What the alias test of licm prevents: a[k] read once, when b may be the same memory."""

    def hoisted(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
        read = s.Index("a", s.Name("k"))
        first = s.VarDecl("early", "u64", 1, init=read)
        return (first, *changed(body, lambda n: s.Name("early") if n == read else None)), "fausse"

    monkeypatch.setitem(opt.PASSES, "licm", hoisted)
    store = "b[i] = a[k] + 1"
    _, errors = proofs(SUM % ("", "@opt(licm)", store))
    assert len(errors) == 1 and "la mémoire change" in errors[0]
    _, errors = proofs(SUM % (" noalias", "@opt(licm)", store))  # then only the read itself is too early: n = 0
    assert len(errors) == 1 and "une lecture que la fonction ne faisait pas" in errors[0]


def test_a_loop_that_no_longer_ends_is_not_proved(monkeypatch: pytest.MonkeyPatch) -> None:
    broken(monkeypatch, "licm", lambda n: s.ALWAYS if isinstance(n, s.Cond) and n.line and n.op == "<" else None)
    said, errors = proofs(SUM % ("", "@opt(licm)", "t ^= a[i] + k * k"))
    assert errors or not any(x.startswith("prouvée") for x in said)


def test_what_is_not_followed_says_so() -> None:
    said, errors = proofs(SUM % ("", "@opt(licm)", "t ^= k * k\n        atomic_add(a[i], 1)"))
    assert not errors
    assert said[0].startswith("non vérifiée : ligne ")


EXTERN = """
extern fn ext(p: ptr<u64>, k: u64)
fn f(a: ptr<u64>, k: u64) -> u64 {
    opt(licm) {
        ext(a, k)
    }
    return a[0]
}
"""


def test_two_calls_of_an_extern_on_operands_written_otherwise_are_not_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    """The memory an extern leaves is known equal to another only when their operands are written the same
    (#931): k and (k & 1) | (k & ~1) are the same value, not the same term. z3 proved it, the prover says
    it does not know."""

    def rewritten(n: Any) -> Any:
        k = s.Name("k")
        return s.BinOp("|", s.BinOp("&", k, s.Imm(1)), s.BinOp("&", k, s.Imm(2**64 - 2))) if n == k else None

    monkeypatch.setitem(opt.PASSES, "licm", lambda scope, p, body: (changed(body, rewritten), "réécrite"))
    said, errors = proofs(EXTERN)
    assert not errors
    assert said == ["non vérifiée : deux appels de ext aux opérandes écrits autrement : le résultat"]


def test_a_loop_longer_than_the_bound_is_not_called_proved() -> None:
    """Every run takes 50 turns, each decided by the data."""
    source = SUM.replace("i < n", "i < 50") % ("", "@opt(licm)", "if (a[i] > k) { t += k * k }")
    said, errors = proofs(source)
    assert not errors
    assert said[0].startswith("non vérifiée : aucune entrée ne tient dans les tours suivis")


def test_without_the_option_nothing_runs() -> None:
    program, _ = build(SUM % ("", "@opt(licm)", "t ^= a[i] + k * k"))
    assert [a.proof for a in program.applied] == [""]


def test_the_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "t.cl"
    path.write_text(SUM % ("", "@opt(licm)", "t ^= a[i] + k * k"))
    options = ["asm", str(path), "--validate", "--turns", "2", "--compiler", "python"]  # optproof.py's licm broken
    result = CliRunner().invoke(app, options)
    assert result.exit_code == 0 and "jusqu'à 2 tours par boucle" in result.output.replace("\n", " ")
    assert re.search(r"\(\d+ ms\)", result.output)  # the time, printed by the command only
    broken(monkeypatch, "licm", _another_product)
    result = CliRunner().invoke(app, options)
    assert result.exit_code == 1 and "la passe change le programme" in result.output.replace("\n", " ")


def test_the_example(tmp_path: Path) -> None:
    path = Path(__file__).parent.parent / "examples" / "next_chunk.cl"
    result = CliRunner().invoke(app, ["asm", str(path), "--validate", "-o", str(tmp_path / "t.s")])
    assert result.exit_code == 0
    assert "✔ fondu, flatten(it) : prouvée" in result.output
