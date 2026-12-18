"""Weights from a profile (#550): how often each block of a function really runs.

`cpu-lang pgo prog.cl -- args` builds the program with a counter at the start of each block
(the function's entry, each side of an `if`, each arm of a `match`, each loop body), placed at the
end of `sema.front`, on the function as the back end sees it (inlined callees included). The
program runs; its `main` is wrapped so that the counters are written to a file when it returns
(a program that leaves through `exit` writes nothing). The counts go next to the source of each
function: `json.cl` -> `json.profile`, one section per target, read back by every later build.

The allocator then weighs an occurrence by the runs of its block per call of the function
(`exprs.usage`), instead of 8 ** loop depth: the arms of a dispatch weigh what they run.

Each function's entry carries a hash of its body after `front`: if the source changed since the
profile, the build stops (a decision of 2026-12-18: an old profile is never applied silently)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from cpu_lang import syntax as s
from cpu_lang.registers import any_reg_info

VERSION = 1
COUNTS = "__pgo_counts"  # the counters: one u64 per block, every function after the other
SIZE = "__pgo_size"
WRAPPED = "__pgo_main"  # the program's main, under the wrapper that writes the counters
# openat, write, close
SYSCALLS = {"x86_64": (257, 1, 3), "aarch64": (56, 64, 57)}


@dataclass(frozen=True)
class Counted:
    """A function's counters in the instrumented build."""

    name: str
    module: str | None  # the module it comes from (None: the root file)
    file: str | None  # ... and its source
    digest: str
    base: int  # its first counter
    size: int


@dataclass
class Instrument:
    """`cpu-lang pgo`: the counters' file, and what each function got (filled by `front`)."""

    output: Path
    functions: list[Counted] = dataclasses.field(default_factory=list)


INSTRUMENT: ContextVar[Instrument | None] = ContextVar("pgo_instrument", default=None)


class PgoError(Exception):
    pass


def digest(f: s.Function) -> str:
    """The function as the back end sees it: parameters, result and body (no file names). A
    field left at its default is not written: a field added to the syntax keeps the profiles."""
    text = _canon((f.params, f.ret, f.body))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _canon(node: object) -> str:
    if isinstance(node, (tuple, list)):
        return "(" + ",".join(_canon(x) for x in node) + ")"
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        parts = []
        for fl in dataclasses.fields(node):
            value = getattr(node, fl.name)
            if fl.default is not dataclasses.MISSING and value == fl.default:
                continue
            if fl.default_factory is not dataclasses.MISSING and value == fl.default_factory():
                continue
            parts.append(f"{fl.name}={_canon(value)}")
        return f"{type(node).__name__}({','.join(parts)})"
    return repr(node)


def blocks(body: tuple[s.Stmt, ...]) -> Iterator[tuple[int, s.Stmt, str]]:
    """The blocks of a body that get a counter, in order, after the entry (0): (number, the
    statement, which part: then, else, arm<k>, body). `exprs.usage` walks in the same order."""
    k = 0

    def visit(stmts: tuple[s.Stmt, ...]) -> Iterator[tuple[int, s.Stmt, str]]:
        nonlocal k
        for st in stmts:
            match st:
                case s.If(then=then, orelse=orelse):
                    k += 1
                    yield k, st, "then"
                    yield from visit(then)
                    if orelse:
                        k += 1
                        yield k, st, "else"
                        yield from visit(orelse)
                case s.Match(arms=arms):
                    for j, a in enumerate(arms):
                        k += 1
                        yield k, st, f"arm{j}"
                        yield from visit(a.body)
                case s.Loop(body=body, latch=latch):
                    k += 1
                    yield k, st, "body"
                    yield from visit(body)
                    yield from visit(latch)
                case _:
                    pass

    yield from visit(body)


def count_blocks(body: tuple[s.Stmt, ...]) -> int:
    return 1 + sum(1 for _ in blocks(body))


def _countable(f: s.Function) -> bool:
    """Functions written in registers (pinned parameters or variables, instructions on a named
    register, @entry) keep their body: a counter would take a register they use."""
    if f.extern or f.entry or f.name in {"__pgo_dump"} or any(p.pin is not None for p in f.params):
        return False
    for st in _walk(f.body):
        if isinstance(st, s.VarDecl) and st.pin is not None:
            return False
        if isinstance(st, s.Instr) and any(isinstance(o, s.Name) and any_reg_info(o.ident) for o in st.operands):
            return False
    return True


def _walk(body: tuple[s.Stmt, ...]) -> Iterator[s.Stmt]:
    for st in body:
        yield st
        match st:
            case s.If(then=then, orelse=orelse):
                yield from _walk(then)
                yield from _walk(orelse)
            case s.Match(arms=arms):
                for a in arms:
                    yield from _walk(a.body)
            case s.Loop(body=body, latch=latch):
                yield from _walk(body)
                yield from _walk(latch)
            case _:
                pass


# --- the instrumented build ---------------------------------------------------------------


def wrapper_source(main: s.Function, target: str, output: Path) -> str:
    """The counters, a function that writes them, and a `main` that calls the program's main
    (renamed __pgo_main) and then writes them."""
    openat, write, close = SYSCALLS[target]
    params = ", ".join(f"{p.name}: {p.kind}" for p in main.params)
    args = ", ".join(p.name for p in main.params)
    ret = f" -> {main.ret}" if main.ret else ""
    call = f"    var r: {main.ret} = {WRAPPED}({args})\n" if main.ret else f"    {WRAPPED}({args})\n"
    path = str(output).replace("\\", "\\\\").replace('"', '\\"')
    return (
        f"global {COUNTS}: [u64; 1]\n"
        f"global {SIZE}: u64 = 0\n"
        f'const __PGO_PATH = "{path}"\n'
        "fn __pgo_dump() {\n"
        f"    var fd: i64 = i64(syscall({openat}, u64(0 - 100), __PGO_PATH, 577, 420))\n"
        "    if (fd < 0) { return }\n"
        f"    var p: ptr<u8> = ptr<u8>(&{COUNTS})\n"
        f"    var left: u64 = {SIZE} * 8\n"
        "    while (left != 0) {\n"
        f"        var done: i64 = i64(syscall({write}, u64(fd), p, left))\n"
        "        if (done <= 0) { break }\n"
        "        p = ptr<u8>(u64(p) + u64(done))\n"
        "        left -= u64(done)\n"
        "    }\n"
        f"    syscall({close}, u64(fd))\n"
        "}\n"
        f"fn main({params}){ret} {{\n" + call + "    __pgo_dump()\n" + ("    return r\n" if main.ret else "") + "}\n"
    )


def wrap_main(module: s.Module, target: str, output: Path) -> s.Module:
    from cpu_lang import parser  # noqa: PLC0415 (the parser imports the modules that import this)

    main = next((f for f in module.functions if f.name == "main"), None)
    if main is None:
        raise PgoError("cpu-lang pgo : le programme n'a pas de main")
    extra = parser.parse(wrapper_source(main, target, output))
    renamed = [dataclasses.replace(f, name=WRAPPED) if f is main else f for f in module.functions]
    return dataclasses.replace(
        module,
        functions=[*renamed, *extra.functions],
        globals=[*module.globals, *extra.globals],
    )


def instrument(module: s.Module, plan: Instrument) -> s.Module:
    """A counter at the entry of each function and of each of its blocks (end of `front`)."""
    functions: list[s.Function] = []
    base = 0
    wrapped = any(f.name == WRAPPED for f in module.functions)
    for f in module.functions:
        if not _countable(f) or (wrapped and f.name == "main"):  # main: the wrapper
            functions.append(f)
            continue
        size = count_blocks(f.body)
        name = "main" if f.name == WRAPPED else f.name
        plan.functions.append(Counted(name, f.module, f.source if f.module else None, digest(f), base, size))
        functions.append(dataclasses.replace(f, body=_counted(f, base)))
        base += size
    total = max(1, base)
    globals_ = [
        dataclasses.replace(g, count=total) if g.name == COUNTS else
        dataclasses.replace(g, values=(total,)) if g.name == SIZE else g
        for g in module.globals
    ]  # fmt: skip
    return dataclasses.replace(module, functions=functions, globals=globals_)


def _counted(f: s.Function, base: int) -> tuple[s.Stmt, ...]:
    """The body with its counters, numbered as `blocks` numbers them."""
    at = "__pgo_at"
    k = 0

    def bump(line: int) -> s.Stmt:
        nonlocal k
        k += 1
        return s.Assign(s.Index(at, s.Imm(base + k)), "+", s.Imm(1), line)

    def visit(stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        for st in stmts:
            new = st
            match st:
                case s.If(then=then, orelse=orelse, line=line):
                    first = bump(line)
                    then = (first, *visit(then))
                    if orelse:
                        second = bump(line)
                        orelse = (second, *visit(orelse))
                    new = dataclasses.replace(st, then=then, orelse=orelse)
                case s.Match(arms=arms, line=line):
                    done = []
                    for a in arms:
                        first = bump(line)
                        done.append(dataclasses.replace(a, body=(first, *visit(a.body))))
                    new = dataclasses.replace(st, arms=tuple(done))
                case s.Loop(body=body, latch=latch, line=line):
                    first = bump(line)
                    body = (first, *visit(body))
                    new = dataclasses.replace(st, body=body, latch=visit(latch))
                case _:
                    pass
            out.append(new)
        return tuple(out)

    start = s.VarDecl(at, "ptr<u64>", f.line, None, s.AddrOf(COUNTS))
    entry = s.Assign(s.Index(at, s.Imm(base)), "+", s.Imm(1), f.line)
    return (start, entry, *visit(f.body))


def write_profiles(
    plan: Instrument, root: Path, target: str, counts: list[int], modules: frozenset[str] = frozenset()
) -> list[Path]:
    """The counts of each function next to its source: that target's section of X.profile is
    replaced. Only the root file's functions, or those of the `modules` named (std.json): a
    library's profile is written only on demand. A function never called is left out (its
    weights stay static)."""
    by_file: dict[Path, dict[str, dict[str, object]]] = {}
    for c in plan.functions:
        mine = counts[c.base : c.base + c.size]
        if len(mine) != c.size or mine[0] == 0 or (c.module not in modules if modules else c.module is not None):
            continue
        where = profile_path(Path(c.file) if c.file else root)
        by_file.setdefault(where, {})[c.name] = {"hash": c.digest, "counts": mine}
    for where, functions in by_file.items():
        old = json.loads(where.read_text()) if where.exists() else {}
        old["version"] = VERSION
        old[target] = dict(sorted(functions.items()))
        where.write_text(json.dumps(old, indent=1, sort_keys=True) + "\n")
    return sorted(by_file)


# --- what a profile changes besides the weights --------------------------------------------

RARE = 1 / 64  # a then run at most this share of the times its if is: @cold (its weight under @cold)


def annotate(body: tuple[s.Stmt, ...], counts: tuple[float, ...]) -> tuple[s.Stmt, ...]:
    """The ifs, with what the profile says (blocks numbered as `blocks` numbers them):
    - a then that (almost) never runs is placed as under @cold, after the function: the path
      that runs goes straight on, without jumping over it at each pass;
    - a simple condition gets the share of times it held, as a measured @branch(taken): the
      simulator uses it only where its data cannot decide the branch (sim/interp.py)."""
    k = 0

    def visit(stmts: tuple[s.Stmt, ...], reach: float) -> tuple[s.Stmt, ...]:
        nonlocal k
        out: list[s.Stmt] = []
        for st in stmts:
            new = st
            match st:
                case s.If(cond=cond, then=then, orelse=orelse, profile=profile, cold=cold):
                    k += 1
                    runs = counts[k]
                    then = visit(then, runs)
                    total = reach
                    if orelse:
                        k += 1
                        total = runs + counts[k]
                        orelse = visit(orelse, counts[k])
                    changes: dict[str, object] = {"then": then, "orelse": orelse}
                    if total > 0 and not cold and runs <= total * RARE and not _exits(st):
                        changes["cold"] = True
                    if total > 0 and profile is None and isinstance(cond, s.Cond):
                        changes["profile"] = s.BranchProfile(taken=min(1.0, runs / total), measured=True)
                    new = dataclasses.replace(st, **changes)  # type: ignore[arg-type]
                case s.Match(arms=arms):
                    done = []
                    for a in arms:
                        k += 1
                        done.append(dataclasses.replace(a, body=visit(a.body, counts[k])))
                    new = dataclasses.replace(st, arms=tuple(done))
                case s.Loop(body=inner, latch=latch):
                    k += 1
                    new = dataclasses.replace(st, body=visit(inner, counts[k]), latch=visit(latch, counts[k]))
                case _:
                    pass
            out.append(new)
        return tuple(out)

    return visit(body, counts[0] if counts else 0.0)


def _exits(st: s.If) -> bool:
    """`if (c) { break }`, `{ continue }`: one conditional jump already, nothing to move away."""
    return not st.orelse and len(st.then) == 1 and isinstance(st.then[0], (s.Break, s.Continue))


# --- reading a profile --------------------------------------------------------------------


def profile_path(source: Path) -> Path:
    return source.with_suffix(".profile")


_CACHE: dict[Path, tuple[float, dict[str, object]]] = {}


def _read(where: Path) -> dict[str, object] | None:
    try:
        stamp = where.stat().st_mtime
    except OSError:
        return None
    hit = _CACHE.get(where)
    if hit is None or hit[0] != stamp:
        hit = (stamp, json.loads(where.read_text()))
        _CACHE[where] = hit
    return hit[1]


def apply(module: s.Module, target: str) -> tuple[s.Module, list[tuple[int, str, s.Function]]]:
    """Each function with a profile next to its source gets its counts per call (s.Function.counts).
    A function whose body changed since: an error."""
    errors: list[tuple[int, str, s.Function]] = []
    functions: list[s.Function] = []
    for f in module.functions:
        source = f.source if f.module else module.path
        found = _read(profile_path(Path(source))) if source else None
        section = found.get(target) if found else None
        entry = section.get(f.name) if isinstance(section, dict) else None
        if not isinstance(entry, dict) or not _countable(f):
            functions.append(f)
            continue
        counts = entry.get("counts")
        if entry.get("hash") != digest(f) or not isinstance(counts, list) or len(counts) != count_blocks(f.body):
            where = profile_path(Path(str(source))).name
            errors.append((f.line, f"{f.name} a changé depuis son profil ({where}, {target}) : refais-le avec "
                           f"`cpu-lang pgo` sur le programme qui l'a produit, ou retire {where}", f))  # fmt: skip
            functions.append(f)
            continue
        calls = float(counts[0]) or 1.0
        per_call = tuple(float(c) / calls for c in counts)
        functions.append(dataclasses.replace(f, counts=per_call, body=annotate(f.body, per_call)))
    return dataclasses.replace(module, functions=functions), errors
