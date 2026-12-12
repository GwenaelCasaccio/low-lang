"""Variants of a function for an instruction set or a core, chosen at compile time.

    fn crc(p: ptr<u8>, n: u64) -> u32 for x86_64 { ... }    // compiled for x86-64 only
    fn crc(p: ptr<u8>, n: u64) -> u32 { ... }               // everywhere else
    schedule dot_best = dot(U = 6) for golden_cove           // the same computation, tuned per core
    schedule dot_best = dot(U = 4) for gracemont

The definition for the core wins over the one for the instruction set, which wins over the one
without `for`. A name with variants but none for the target, and no definition without `for`,
does not exist there: calling it is an error. The variants of a function share its signature
(number of parameters, their types where they are types, the result), so that a caller compiles
the same everywhere.

A core of a hybrid processor (Golden Cove and Gracemont in an Alder Lake) runs the same binary as
its sibling: unless the program is pinned, the variant chosen for one runs on the other too.
`select` warns about it."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, is_dataclass

from cpu_lang import syntax as s
from cpu_lang.ir import Diagnostic, Level


class VariantError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.message, self.line = message, line


@dataclass(frozen=True)
class Machine:
    target: str  # instruction set: x86_64, aarch64
    uarch: str  # core: golden_cove, gracemont, neoverse_n2


def default_machine(module: s.Module) -> Machine:
    """The machine the file names (`target`, `uarch` lines), else x86-64 and its default core."""
    from cpu_lang.uarch import DEFAULTS, UARCHS  # noqa: PLC0415  (the models import ir)

    target = module.target or "x86_64"
    written = module.uarch if module.uarch in UARCHS and UARCHS[module.uarch].isa == target else None
    return Machine(target, written or DEFAULTS.get(target, DEFAULTS["x86_64"]))


def has_variants(module: s.Module) -> bool:
    return any(f.only for f in module.functions) or any(sc.only for sc in module.schedules)


type Definition = s.Function | s.Schedule


def select(module: s.Module, machine: Machine | None = None) -> tuple[s.Module, list[Diagnostic]]:
    """`module` with, for each name, the definition `machine` compiles; warnings for hybrid cores."""
    if not has_variants(module):
        return module, []
    from cpu_lang.target import TARGETS  # noqa: PLC0415
    from cpu_lang.uarch import UARCHS  # noqa: PLC0415

    machine = machine or default_machine(module)
    known = [*TARGETS, *UARCHS]
    defs: dict[str, list[Definition]] = {}
    every: list[Definition] = [*module.functions, *module.schedules]
    for d in every:
        for name in d.only:
            if name not in known:
                raise VariantError(
                    f"{d.name} : for {name} : ni un jeu d'instructions ni un cœur connu ({', '.join(known)})", d.line
                )
        defs.setdefault(d.name, []).append(d)
    keep: set[int] = set()
    absent: dict[str, list[Definition]] = {}
    diags: list[Diagnostic] = []
    for name, group in defs.items():
        variants = [d for d in group if d.only]
        if not variants:
            keep.update(id(d) for d in group)  # no variant: as before (a duplicate is reported later)
            continue
        _check_group(name, group)
        scored = [(_score(d, machine), d) for d in group]
        best = max(score for score, _ in scored)
        if best < 0:
            absent[name] = group
            continue
        chosen = next(d for score, d in scored if score == best)
        keep.add(id(chosen))
        if best == 2:  # chosen for the core: what its hybrid sibling would run
            diags += _hybrid(chosen, group, machine, UARCHS)
    functions = [dataclasses.replace(f, only=()) for f in module.functions if id(f) in keep]
    schedules = [dataclasses.replace(sc, only=()) for sc in module.schedules if id(sc) in keep]
    out = dataclasses.replace(module, functions=functions, schedules=schedules)
    if absent:
        _check_calls(out, absent, machine)
    return out, diags


def _score(d: Definition, machine: Machine) -> int:
    """2: for the core, 1: for the instruction set, 0: without `for`, -1: for another machine."""
    if not d.only:
        return 0
    if machine.uarch in d.only:
        return 2
    return 1 if machine.target in d.only else -1


def _check_group(name: str, group: list[Definition]) -> None:
    kinds = {type(d) for d in group}
    if len(kinds) > 1:
        raise VariantError(f"{name} : à la fois fonction et schedule (lignes {_lines(group)})", group[-1].line)
    generic = [d for d in group if not d.only]
    if len(generic) > 1:
        raise VariantError(f"{name} : défini deux fois sans `for` (lignes {_lines(generic)})", generic[1].line)
    seen: dict[str, Definition] = {}
    for d in group:
        for m in d.only:
            if m in seen:
                raise VariantError(f"{name} : deux variantes pour {m} (lignes {seen[m].line} et {d.line})", d.line)
            seen[m] = d
    if isinstance(group[0], s.Function):
        first = group[0]
        assert isinstance(first, s.Function)
        for d in group[1:]:
            assert isinstance(d, s.Function)
            if (why := _signature_gap(first, d)) is not None:
                raise VariantError(
                    f"{name} : la variante ligne {d.line} n'a pas la signature de celle de la ligne "
                    f"{first.line} ({why})",
                    d.line,
                )


def _signature_gap(a: s.Function, b: s.Function) -> str | None:
    from cpu_lang.registers import REGISTERS  # noqa: PLC0415

    def is_type(kind: str) -> bool:  # a register (rdi, x0, ymm4) differs from one ISA to the other
        return kind not in REGISTERS and not (kind[:1] in "xwvqdsb" and kind[1:].isdigit())

    if len(a.params) != len(b.params):
        return f"{len(a.params)} paramètre(s) contre {len(b.params)}"
    for pa, pb in zip(a.params, b.params, strict=True):
        if is_type(pa.kind) and is_type(pb.kind) and pa.kind != pb.kind:
            return f"{pa.name}: {pa.kind} contre {pb.name}: {pb.kind}"
    if a.ret != b.ret:
        return f"résultat {a.ret or 'aucun'} contre {b.ret or 'aucun'}"
    return None


def _lines(group: list[Definition]) -> str:
    return ", ".join(str(d.line) for d in group)


def _hybrid(chosen: Definition, group: list[Definition], machine: Machine, uarchs: dict) -> list[Diagnostic]:  # type: ignore[type-arg]
    """The definition the hybrid sibling of `machine` would compile, when it is another one."""
    out: list[Diagnostic] = []
    for sibling in uarchs[machine.uarch].hybrid_with:
        scored = [(_score(d, Machine(machine.target, sibling)), d) for d in group]
        best = max(score for score, _ in scored)
        theirs = next((d for score, d in scored if score == best), None) if best >= 0 else None
        if theirs is chosen:
            continue
        if theirs is None:
            other = "aucune définition n'est prévue pour lui"
        elif theirs.only:
            other = (
                f"il aurait pris la variante for {', '.join(theirs.only)} (ligne {theirs.line}), absente de ce binaire"
            )
        else:
            other = f"il aurait pris la définition sans `for` (ligne {theirs.line})"
        out.append(
            Diagnostic(
                Level.WARNING,
                chosen.line,
                f"{chosen.name} : variante pour {uarchs[machine.uarch].name} retenue ; sur un processeur hybride, le "
                f"même binaire tourne aussi sur {uarchs[sibling].name} si le programme n'est pas épinglé (taskset) : "
                f"{other}",
                file=getattr(chosen, "source", None),
            )
        )
    return out


def _check_calls(module: s.Module, absent: dict[str, list[Definition]], machine: Machine) -> None:
    """A call to a name with no definition for `machine`: an error that says which ones exist."""
    for f in module.functions:
        if (hit := _first_use(f.body, set(absent), f.line)) is not None:
            name, line = hit
            have = ", ".join(m for d in absent[name] for m in d.only)
            raise VariantError(
                f"{f.name} appelle {name}, qui n'a pas de variante pour {machine.target} ni {machine.uarch} "
                f"(variantes : {have}) ni de définition sans `for`",
                line,
            )
    for sc in module.schedules:
        if sc.function in absent:
            raise VariantError(f"schedule {sc.name} : {sc.function} n'existe pas pour {machine.target}", sc.line)


def _first_use(node: object, names: set[str], line: int) -> tuple[str, int] | None:
    match node:
        case s.FnCall(fn=fn) if fn in names:
            return fn, line
        case s.AddrOf(symbol=symbol) if symbol in names:
            return symbol, line
        case tuple() | list():
            for x in node:
                if (hit := _first_use(x, names, line)) is not None:
                    return hit
            return None
    if is_dataclass(node) and not isinstance(node, type):
        here = getattr(node, "line", line)
        for fld in dataclasses.fields(node):
            if (hit := _first_use(getattr(node, fld.name), names, here if isinstance(here, int) else line)) is not None:
                return hit
    return None
