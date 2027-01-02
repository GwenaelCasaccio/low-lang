"""The simulator's results as a canonical text (#947, step 3): the oracle of bootstrap/sim_dump.cl,
which writes the same text byte for byte.

    python -m cpu_lang.simdump --uops FILE.ir   # the lowering of each loop to uops, per core

`--uops` writes `cpu-lang-sim-uops 1`, then for each function of the IR text (irload)
`(IrFunction "name")` and, for each of its loops (IrFunction.loops order) and each core of its
target (for_target), `(IrLoop K "label" CORE)` followed by lower.lower_body of the loop's
instructions (IrLoop.instrs, the jump targets those of IrLoop.labels): for each LoweredInstr,
`L [i j] fused=F modeled=B measured=B renamed=B` (i j: the indices of its instructions in
IrLoop.instrs, two when macro-fused), one `N "note"` per note, then one line per uop:
`U kind ports={..} latency=L srcs=[..] uops=[..] writes=[..] secondary=B busy=N serial=N
late={"reg": N} after="..." folded=B`. Texts between double quotes (uarchdump.quoted), port sets
sorted, booleans True / False.

    python -m cpu_lang.simdump --bounds FILE.ir  # the static bounds of analysis.py (P2)

`--bounds` writes `cpu-lang-sim-bounds 1`, then the same `(IrFunction ..)` / `(IrLoop ..)` headers,
each followed by the bounds of the lowered loop, once with the defaults of analysis.py (lines `B`,
`G`, `R`, `C`) and once with synthetic weights (lines `W`, `WG`, `WR`: `weights`, `taken` and
`paths` as synthetic_weights makes them, to check the weighted sums):
`B ports=X {..} frontend=X deps=X chain=[..]` (port_bound, frontend_bound, dependency_bound),
`G {"reg": X, ...}` (the growth of dependency_bound, in its order), `R merges=X false=X
eliminated=X` (rename_traits), `C ["name" ...]` (carried_variables, without forwards). Floats in
repr.

    python -m cpu_lang.simdump --pipeline FILE.ir  # pipeline.simulate, straight loop (P3)

`--pipeline` writes `cpu-lang-sim-pipeline 1`, the same headers, then for each lowered loop the
result of pipeline.simulate with its defaults (200 iterations, the whole body each iteration,
the uop cache, every load an L1 hit): `S iterations=N cycles=N cpi=X fetch_stall=N rob_full=N
miss_cycles=N miss_load=N`, `E [..]` (the cycle the last instruction of each iteration retires),
`P {port: X, ...}` (port_totals), `D {..}` (port_uops), `Q K {..}` for each body entry
(port_usage), port dicts sorted, then the records of the last two iterations:
`I it idx rename dispatch complete retire [ports] [uops]` (dispatch None: no execution uop).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from cpu_lang import irload, uarch
from cpu_lang.ir import IrFunction
from cpu_lang.sim import frontend
from cpu_lang.sim.analysis import carried_variables, dependency_bound, frontend_bound, port_bound, rename_traits
from cpu_lang.sim.lower import LoweredInstr, Uop, lower_body
from cpu_lang.sim.pipeline import simulate
from cpu_lang.uarch.model import Uarch
from cpu_lang.uarchdump import quoted

UOPS_VERSION = 1
BOUNDS_VERSION = 1
PIPELINE_VERSION = 1
RECORDED = 2  # the records of the last RECORDED iterations are written


def _names(xs: list[str]) -> str:
    return "[" + " ".join(quoted(x) for x in xs) + "]"


def uop_text(u: Uop) -> str:
    late = "{" + ", ".join(f"{quoted(k)}: {v}" for k, v in u.late.items()) + "}"
    return (
        f"U {u.kind.value} ports={{{' '.join(str(p) for p in sorted(u.ports))}}} latency={u.latency} "
        f"srcs={_names(u.reg_srcs)} uops=[{' '.join(str(k) for k in u.uop_srcs)}] writes={_names(u.writes)} "
        f"secondary={u.secondary} busy={u.busy} serial={u.serial} late={late} after={quoted(u.late_after)} "
        f"folded={u.folded}"
    )


def lowered_lines(body: list[LoweredInstr]) -> list[str]:
    """The lines of a lowered body; its entries cover the loop's instructions in order."""
    out = []
    n = 0
    for li in body:
        at = " ".join(str(n + k) for k in range(len(li.instrs)))
        n += len(li.instrs)
        out.append(
            f"L [{at}] fused={li.fused_uops} modeled={li.modeled} measured={li.measured} renamed={li.renamed_store}"
        )
        out.extend(f"N {quoted(note)}" for note in li.notes)
        out.extend(uop_text(u) for u in li.uops)
    return out


def uops_of(text: str) -> str:
    return _loops(text, f"cpu-lang-sim-uops {UOPS_VERSION}", lambda _f, body, _ua: lowered_lines(body))


type Weighting = tuple[list[float], list[float], list[tuple[int, ...]] | None]


def synthetic_weights(body: list[LoweredInstr]) -> Weighting:
    """Weights, taken counts and paths for the weighted bounds: 0.5, 1.0, 1.5 in turn, half of the
    executions of each branch taken, and (two entries or more) every other iteration the even entries."""
    weights = [(k % 3 + 1) / 2 for k in range(len(body))]
    taken = [w / 2 if frontend.branch_uop(li) is not None else 0.0 for w, li in zip(weights, body, strict=True)]
    full = tuple(range(len(body)))
    paths = [full, tuple(k for k in full if k % 2 == 0)] if len(body) > 1 else None
    return weights, taken, paths


def _bounds(prefix: str, body: list[LoweredInstr], ua: Uarch, weighting: Weighting | None) -> list[str]:
    weights, taken, paths = weighting or (None, None, None)
    pb, pset = port_bound(body, weights, taken, ua.taken_branch_ports if taken else frozenset())
    fb = frontend_bound(body, ua, weights)
    growth: dict[str, float] = {}
    db, chain = dependency_bound(body, paths=paths, growth=growth)
    rt = rename_traits(body, weights or [1.0] * len(body))
    return [
        f"{prefix} ports={pb!r} {{{' '.join(str(p) for p in sorted(pset))}}} frontend={fb!r} deps={db!r} "
        f"chain=[{' '.join(str(k) for k in chain)}]",
        f"{prefix.replace('B', '')}G {{" + ", ".join(f"{quoted(r)}: {v!r}" for r, v in growth.items()) + "}",
        f"{prefix.replace('B', '')}R merges={rt['merges_per_iter']!r} false={rt['false_deps_per_iter']!r} "
        f"eliminated={rt['eliminated_per_iter']!r}",
    ]


def bounds_lines(fn: IrFunction, body: list[LoweredInstr], ua: Uarch) -> list[str]:
    out = _bounds("B", body, ua, None)
    out.append(f"C {_names(carried_variables(fn, body))}")
    out.extend(_bounds("W", body, ua, synthetic_weights(body)))
    return out


def _loops(text: str, head: str, each: Callable[[IrFunction, list[LoweredInstr], Uarch], list[str]]) -> str:
    prog = irload.load(text)
    cores = uarch.for_target(prog.target)
    out = [head]
    for f in prog.functions:
        out.append(f"(IrFunction {quoted(f.name)})")
        for k, loop in enumerate(f.loops()):
            instrs = loop.instrs()
            targets = set(loop.labels().values()) - {0}
            for ua in cores:
                out.append(f"(IrLoop {k} {quoted(loop.label)} {ua.key})")
                out.extend(each(f, lower_body(instrs, ua, targets), ua))
    return "\n".join(out) + "\n"


def bounds_of(text: str) -> str:
    return _loops(text, f"cpu-lang-sim-bounds {BOUNDS_VERSION}", bounds_lines)


def _dict(d: dict[int, float]) -> str:
    return "{" + ", ".join(f"{p}: {d[p]!r}" for p in sorted(d)) + "}"


def _ints(xs: tuple[int, ...] | list[int]) -> str:
    return "[" + " ".join(str(x) for x in xs) + "]"


def pipeline_lines(_fn: IrFunction, body: list[LoweredInstr], ua: Uarch) -> list[str]:
    r = simulate(body, ua)
    ends: dict[int, int] = {}
    for rec in r.records:
        ends[rec.it] = max(ends.get(rec.it, 0), rec.retire)
    out = [
        f"S iterations={r.iterations} cycles={r.total_cycles} cpi={r.cycles_per_iter!r} "
        f"fetch_stall={r.fetch_stall_cycles} rob_full={r.rob_full_cycles} miss_cycles={r.miss_cycles} "
        f"miss_load={r.miss_load}",
        f"E {_ints([ends[it] for it in sorted(ends)])}",
        f"P {_dict(r.port_totals)}",
        f"D {_dict(r.port_uops)}",
    ]
    out.extend(f"Q {k} {_dict(u)}" for k, u in enumerate(r.port_usage))
    out.extend(
        f"I {rec.it} {rec.idx} {rec.rename} {rec.dispatch} {rec.complete} {rec.retire} {_ints(rec.ports)} "
        f"{_ints(rec.uops)}"
        for rec in r.records
        if rec.it >= r.iterations - RECORDED
    )
    return out


def pipeline_of(text: str) -> str:
    return _loops(text, f"cpu-lang-sim-pipeline {PIPELINE_VERSION}", pipeline_lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cpu_lang.simdump", description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--uops", metavar="FILE", help="les uops de chaque boucle de ce texte d'IR")
    mode.add_argument("--bounds", metavar="FILE", help="les bornes statiques de chaque boucle (analysis.py)")
    mode.add_argument("--pipeline", metavar="FILE", help="pipeline.simulate sur chaque boucle (boucle droite)")
    a = ap.parse_args(argv)
    if a.uops is not None:
        sys.stdout.write(uops_of(Path(a.uops).read_text()))
    elif a.bounds is not None:
        sys.stdout.write(bounds_of(Path(a.bounds).read_text()))
    else:
        sys.stdout.write(pipeline_of(Path(a.pipeline).read_text()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
