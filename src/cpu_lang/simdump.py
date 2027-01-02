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
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from cpu_lang import irload, uarch
from cpu_lang.sim.lower import LoweredInstr, Uop, lower_body
from cpu_lang.uarchdump import quoted

UOPS_VERSION = 1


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
    prog = irload.load(text)
    cores = uarch.for_target(prog.target)
    out = [f"cpu-lang-sim-uops {UOPS_VERSION}"]
    for f in prog.functions:
        out.append(f"(IrFunction {quoted(f.name)})")
        for k, loop in enumerate(f.loops()):
            instrs = loop.instrs()
            targets = set(loop.labels().values()) - {0}
            for ua in cores:
                out.append(f"(IrLoop {k} {quoted(loop.label)} {ua.key})")
                out.extend(lowered_lines(lower_body(instrs, ua, targets)))
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cpu_lang.simdump", description=__doc__.splitlines()[0])
    ap.add_argument("--uops", metavar="FILE", required=True, help="les uops de chaque boucle de ce texte d'IR")
    a = ap.parse_args(argv)
    sys.stdout.write(uops_of(Path(a.uops).read_text()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
