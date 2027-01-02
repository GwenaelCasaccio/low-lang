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

    python -m cpu_lang.simdump --frontend FILE.ir [--asm FILE.s]  # the front-end (P4)

`--frontend` writes `cpu-lang-sim-frontend 1`, the same headers, then for each loop and core the
front-end part of analysis.analyze_loop in a SYNTHETIC mode, without the interpreter: this is not
what `cpu-lang sim` reports for a loop with branches. The code is loop_code's (the @cold blocks and
the callees followed, `X "message"` and the loop alone after a CodeError), lowered whole, with
_stack_syncs; the path of an iteration is _straight_path's when the loop calls functions, otherwise
the whole body (paths=None: what the interpreter decides for a loop with branches is left to P6,
and lsd_relock, which needs its paths, with it). Lines: `K code=N loop=N body=N owners=[..]`,
`H [..]` (the path, in body entries, when there is one), `O [..]` and `N [..]` (layout.code_layout:
the offset and length of each instruction of the code), `F ...` (icache.footprint and cold_pass),
`T [..]` (frontend.taken_per_iter), `W {k: window way, ...}` (frontend.dsb_overflow), `V source=S
replayable=B delivery=X` (the source analyze_loop chooses, frontend.delivery_cycles), then the
result of pipeline.simulate with that front-end (the lines of `--pipeline`). `--asm` is what
bootstrap/sim_dump.cl reads for the x86-64 layout (the compiler's .s); Python assembles the
functions itself and ignores it.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from cpu_lang import irload, uarch
from cpu_lang.ir import IrFunction, IrLoop, Program
from cpu_lang.sim import frontend, icache
from cpu_lang.sim.analysis import (
    _stack_syncs,
    _straight_path,
    _weights,
    carried_variables,
    dependency_bound,
    frontend_bound,
    layout_spans,
    lsd_replayable,
    port_bound,
    rename_traits,
)
from cpu_lang.sim.code import Code, CodeError, loop_code
from cpu_lang.sim.lower import LoweredInstr, Uop, lower_body
from cpu_lang.sim.pipeline import SimResult, simulate
from cpu_lang.uarch.model import Uarch
from cpu_lang.uarchdump import quoted

UOPS_VERSION = 1
BOUNDS_VERSION = 1
PIPELINE_VERSION = 1
FRONTEND_VERSION = 1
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
    return result_lines(simulate(body, ua))


def result_lines(r: SimResult) -> list[str]:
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


def _floats(xs: list[float]) -> str:
    return "[" + " ".join(repr(x) for x in xs) + "]"


def frontend_lines(prog: Program, fn: IrFunction, loop: IrLoop, ua: Uarch) -> list[str]:
    """The front-end part of analysis.analyze_loop, without the interpreter: see the module doc."""
    out: list[str] = []
    try:
        code = loop_code(fn, loop, prog)
    except CodeError as exc:
        out.append(f"X {quoted(str(exc))}")
        n_loop = len(loop.instrs())
        code = Code(loop.instrs(), loop.labels(), loop.label, n_loop, [fn.name] * n_loop)
    instrs = code.instrs
    body = lower_body(instrs, ua, set(code.labels.values()) - {0})
    if ua.stack_sync_latency:
        _stack_syncs(code, body, ua.stack_sync_latency)
    to_body = {id(i): k for k, li in enumerate(body) for i in li.instrs}
    position = [to_body[id(i)] for i in instrs]
    iterations = 200
    paths: list[tuple[int, ...]] | None = None
    if code.loop_size < len(instrs) and (static := _straight_path(code)) is not None:
        path: list[int] = []
        for i in static:
            if not path or path[-1] != position[i] or len(body[position[i]].instrs) == 1:
                path.append(position[i])
        paths = [tuple(path)] * iterations
    weights = _weights(body, paths)
    layout, layout_error, spans = layout_spans(fn, code, body, prog)
    out.append(f"K code={len(instrs)} loop={code.loop_size} body={len(body)} owners={_names(code.callees)}")
    if paths is not None:
        out.append(f"H {_ints(list(paths[0]))}")
    foot: icache.CodeFootprint | None = None
    fetch_factory = None
    if layout is None:
        out.append(f"O error {quoted(layout_error or '')}")
    else:
        out.append(f"O {_ints(list(layout.offsets))}")
        out.append(f"N {_ints(list(layout.lengths))}")
        lines = icache.body_lines(body, code, layout)
        foot = icache.footprint(ua, code, body, lines, weights)
        cold = icache.cold_pass(ua, lines, list(paths[0] if paths else range(len(body))))
        out.append(
            f"F bytes={foot.bytes} lines={foot.lines} uops={foot.uops} branches={foot.branch_sites} "
            f"functions={foot.functions} worst_set={foot.worst_set} l1i={foot.fits_l1i} dsb={foot.fits_dsb} "
            f"btb={foot.fits_btb} cold_lines={cold.lines} cold_cycles={cold.cycles}"
        )
        if not foot.fits_l1i:
            order = [i for p in (paths or [tuple(range(len(body)))]) for i in p]
            fetch_factory = icache.make_fetch(ua, lines, order)
    loop_uops = sum(max(1, li.fused_uops) for li in body)
    replayable = lsd_replayable(fn, loop, code, body, weights, program=prog)
    taken = frontend.taken_per_iter(body, paths)
    ways = frontend.dsb_overflow(body, spans, weights, taken, ua)
    lsd_ok = bool(ua.lsd_uops) and replayable and loop_uops <= ua.lsd_uops and not ways
    if lsd_ok:
        source = frontend.Source.LSD
    elif not ua.dsb_uops or (foot is not None and not foot.fits_dsb):
        source = frontend.Source.MITE
    else:
        source = frontend.Source.DSB
    dsb_ways = ways
    if source is not frontend.Source.DSB:
        ways = {}
    fetch = fetch_factory() if fetch_factory else None
    delivery = frontend.delivery_cycles(body, ua, source, spans, paths, iterations, fetch, ways)
    out.append(f"T {_floats(taken)}")
    out.append("W {" + ", ".join(f"{k}: {w[0]} {w[1]}" for k, w in sorted(dsb_ways.items())) + "}")
    out.append(f"V source={source.value} replayable={replayable} delivery={delivery!r}")
    fetch = fetch_factory() if fetch_factory else None
    r = simulate(
        body,
        ua,
        iterations,
        paths=paths,
        source=source,
        spans=spans,
        fetch=fetch,
        ways=dsb_ways if source is frontend.Source.DSB else {},
    )
    out.extend(result_lines(r))
    return out


def frontend_of(text: str) -> str:
    prog = irload.load(text)
    cores = uarch.for_target(prog.target)
    out = [f"cpu-lang-sim-frontend {FRONTEND_VERSION}"]
    for f in prog.functions:
        out.append(f"(IrFunction {quoted(f.name)})")
        for k, loop in enumerate(f.loops()):
            for ua in cores:
                out.append(f"(IrLoop {k} {quoted(loop.label)} {ua.key})")
                out.extend(frontend_lines(prog, f, loop, ua))
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cpu_lang.simdump", description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--uops", metavar="FILE", help="les uops de chaque boucle de ce texte d'IR")
    mode.add_argument("--bounds", metavar="FILE", help="les bornes statiques de chaque boucle (analysis.py)")
    mode.add_argument("--pipeline", metavar="FILE", help="pipeline.simulate sur chaque boucle (boucle droite)")
    mode.add_argument(
        "--frontend", metavar="FILE", help="le front-end d'analyze_loop, mode synthétique sans interpréteur"
    )
    ap.add_argument("--asm", metavar="FILE", help="avec --frontend : le .s du compilateur (lu par sim_dump seul)")
    a = ap.parse_args(argv)
    if a.uops is not None:
        sys.stdout.write(uops_of(Path(a.uops).read_text()))
    elif a.bounds is not None:
        sys.stdout.write(bounds_of(Path(a.bounds).read_text()))
    elif a.pipeline is not None:
        sys.stdout.write(pipeline_of(Path(a.pipeline).read_text()))
    else:
        sys.stdout.write(frontend_of(Path(a.frontend).read_text()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
