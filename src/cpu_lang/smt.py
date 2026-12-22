"""The SMT behind the refinements (#677): what Fourier-Motzkin cannot decide, z3 does, its answers kept.

refine.proves asks here only when the elimination could not decide: a fact or the goal is not
linear (`i * w + j < a.len` from `i < h`, `j < w`, `h * w <= a.len`), or past refine.LIMIT
constraints. The question is the same: on the integers, with the names of an unsigned type >= 0
and <= their largest, do the facts imply the goal? z3 answers on the integers (QF_NIA): unsat of
facts && !goal is a proof; sat or unknown (non-linear integer arithmetic is undecidable) is not.

The same answer every time. z3 runs under a resource limit (RLIMIT: steps, not seconds, so the
answer does not depend on the machine's load), and each answer is kept in a cache with the z3
version that gave it: a later compilation reads it instead of asking again, the same version
gives the same answer. Without z3 (an optional dependency: `uv sync --extra preuve`) an answer
the cache holds still counts, whatever version gave it; a question it does not hold is unproven.

The cache: $CPU_LANG_CACHE/refine.json, else $XDG_CACHE_HOME/cpu-lang/refine.json, else
~/.cache/cpu-lang/refine.json. A JSON object: the question (its text, canonical) -> {"z3": the
version, "holds": the answer}. Written whole to a temporary file then renamed: two compilations
at once lose an entry at worst, never the file."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cpu_lang import syntax as s
from cpu_lang.refine import Fact

RLIMIT = 2_000_000  # z3 resource units per question: about 0.1 s, the same on every machine


@dataclass
class _State:
    memo: dict[str, dict[str, Any]] | None = None  # the cache, read once per process
    asked: int = 0  # questions z3 answered in this process (tests: a cached answer does not ask)


state = _State()


def cache_path() -> Path:
    if (d := os.environ.get("CPU_LANG_CACHE")) is not None:
        return Path(d) / "refine.json"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "cpu-lang" / "refine.json"


def _load() -> dict[str, dict[str, Any]]:
    if state.memo is None:
        try:
            got = json.loads(cache_path().read_text())
            state.memo = got if isinstance(got, dict) else {}
        except OSError, ValueError:
            state.memo = {}
    return state.memo


def _store(key: str, entry: dict[str, Any]) -> None:
    memo = _load()
    memo[key] = entry
    path = cache_path()
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        try:  # the entries another compilation wrote meanwhile kept
            on_disk = json.loads(path.read_text())
            if isinstance(on_disk, dict):
                memo.update({k: v for k, v in on_disk.items() if k not in memo})
        except OSError, ValueError:
            pass
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".refine.", suffix=".json")
        with os.fdopen(fd, "w") as out:
            json.dump(memo, out, sort_keys=True, indent=0)
        Path(tmp).replace(path)


def reset() -> None:
    """Forget what was read: the next question reads the cache again (tests)."""
    state.memo = None


def _text(e: s.Expr) -> str | None:
    """e in prefix form, one text per expression; None when z3 is not given it (a call, a load...)."""
    match e:
        case s.Imm(value) if isinstance(value, int) and not isinstance(value, bool):
            return str(value)
        case s.Name(ident):
            return f"${ident}"
        case s.BinOp("+" | "-" | "*" as op, lhs, rhs):
            a, b = _text(lhs), _text(rhs)
            return None if a is None or b is None else f"({op} {a} {b})"
        case s.BinOp("<<", lhs, s.Imm(shift)) if isinstance(shift, int) and 0 <= shift < 64:
            a = _text(lhs)
            return None if a is None else f"(* {a} {1 << shift})"
    return None


def _question(facts: list[Fact], goal: Fact, nonneg: list[str], most: Mapping[str, int]) -> str | None:
    lhs, rhs = _text(goal.lhs), _text(goal.rhs)
    if lhs is None or rhs is None:
        return None
    known = []
    for f in facts:
        a, b = _text(f.lhs), _text(f.rhs)
        if a is not None and b is not None:
            known.append(f"({f.op} {a} {b})")
    bounds = [f"(>= ${n} 0)" for n in sorted(nonneg)] + [f"(<= ${n} {most[n]})" for n in sorted(most)]
    return " ".join(["(=>", "(and", *sorted(set(known)), *bounds, ")", f"({goal.op} {lhs} {rhs})", ")"])


def proves(facts: list[Fact], goal: Fact, nonneg: list[str], most: Mapping[str, int]) -> bool:
    """The facts imply the goal on the integers, z3's answer (or the cache's)."""
    question = _question(facts, goal, nonneg, most)
    if question is None:
        return False
    key = hashlib.sha256(question.encode()).hexdigest()
    try:
        import z3  # type: ignore[import-untyped]  # noqa: PLC0415
    except ImportError:
        z3 = None
    version = z3.get_version_string() if z3 is not None else None
    entry = _load().get(key)
    if entry is not None and (version is None or entry.get("z3") == version):
        return bool(entry.get("holds"))
    if z3 is None:
        return False
    holds = _ask(z3, question)
    _store(key, {"z3": version, "holds": holds, "question": question})
    return holds


def _ask(z3: Any, question: str) -> bool:
    state.asked += 1
    names: dict[str, Any] = {}

    def term(tokens: list[str]) -> Any:
        tok = tokens.pop(0)
        if tok == "(":
            op = tokens.pop(0)
            args = []
            while tokens[0] != ")":
                args.append(term(tokens))
            tokens.pop(0)
            match op:
                case "+":
                    return args[0] + args[1]
                case "-":
                    return args[0] - args[1]
                case "*":
                    return args[0] * args[1]
                case "<":
                    return args[0] < args[1]
                case "<=":
                    return args[0] <= args[1]
                case ">":
                    return args[0] > args[1]
                case ">=":
                    return args[0] >= args[1]
                case "==":
                    return args[0] == args[1]
                case "and":
                    return z3.And(*args) if args else z3.BoolVal(True)
                case "=>":
                    return z3.Implies(args[0], args[1])
            raise ValueError(op)
        if tok.startswith("$"):
            return names.setdefault(tok, z3.Int(tok[1:]))
        return z3.IntVal(int(tok))

    claim = term(question.replace("(", " ( ").replace(")", " ) ").split())
    solver = z3.SolverFor("QF_NIA")
    solver.set("rlimit", RLIMIT)
    solver.add(z3.Not(claim))
    return bool(solver.check() == z3.unsat)
