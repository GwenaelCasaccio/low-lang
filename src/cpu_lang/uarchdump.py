"""The microarchitecture models as a canonical text (#947): the oracle of bootstrap/uarchdump.cl,
which writes the same text byte for byte from the tables of bootstrap/uarchtab.cl.

    python -m cpu_lang.uarchdump            # the three models, in UARCHS order
    python -m cpu_lang.uarchdump --variants # the measured costs (uops.info) each model reads

The text starts with `cpu-lang-uarch 1`, then each model: `(Uarch KEY)`, then one line per field
in the dataclass order, `path=value`. A nested dataclass adds `.field` to the path, a tuple writes
`path=#N` then its elements `path[i]`, a dict `path=#N` then its entries by sorted key
`path["key"]`. Values: `None`, `True`/`False`, integers in decimal, floats as `repr`, strings
between double quotes (`\\` and `"` escaped), port sets as `{2 3 10}` (sorted). Then `default=` and
`defaults=`, the core simulated for each target.

`--costs FILE.ir` writes instead `cpu-lang-uarch-costs 1`, then for each function of the IR text
(irload) `(IrFunction "name")` and, for each of its instructions (the loops flattened, in order) and
each core of its target (for_target), the Cost the lowering charges: `I "mnemonic" CORE` then
`None` (unknown to the model), `memory` (an aarch64 access, lowered without a Cost) or
`ports=[{0 1} {5}] latency=L slots=S busy=B serial=K source="..." form="..." note="..."`.

`--variants` writes instead `cpu-lang-uarch-variants 1`, then for each model that reads uops.info
measurements: `(Variants KEY "file")`, the header of the file (`info`) and its instructions
(`instructions`, the Variants of costs.load), both in the order of the JSON file, the keys of each
latency too.
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path
from typing import Any

from cpu_lang import irload, uarch
from cpu_lang.ir import IrInstr, IrLoop, IrNode
from cpu_lang.sim import lower, lower_a64
from cpu_lang.uarch import costs, uops_info
from cpu_lang.uarch.model import Cost, Uarch

VERSION = 1


def quoted(s: str) -> str:
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in s):
        raise ValueError(f"caractère de contrôle dans {s!r}")
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _lines(path: str, v: Any, out: list[str], *, ordered: bool = True) -> None:
    """The lines of v at path; ordered: a dict by sorted key, else in its own order."""
    if v is None:
        out.append(f"{path}=None")
    elif isinstance(v, int):  # bool too: True, False
        out.append(f"{path}={v}")
    elif isinstance(v, float):
        out.append(f"{path}={v!r}")
    elif isinstance(v, str):
        out.append(f"{path}={quoted(v)}")
    elif isinstance(v, frozenset):
        out.append(f"{path}={{{' '.join(str(p) for p in sorted(v))}}}")
    elif dataclasses.is_dataclass(v) and not isinstance(v, type):
        for f in dataclasses.fields(v):
            _lines(f"{path}.{f.name}" if path else f.name, getattr(v, f.name), out, ordered=ordered)
    elif isinstance(v, (tuple, list)):
        out.append(f"{path}=#{len(v)}")
        for i, x in enumerate(v):
            _lines(f"{path}[{i}]", x, out, ordered=ordered)
    elif isinstance(v, dict):
        out.append(f"{path}=#{len(v)}")
        for k in sorted(v) if ordered else v:
            _lines(f"{path}[{quoted(k)}]", v[k], out, ordered=ordered)
    else:
        raise ValueError(f"{path} : valeur non prise en charge {v!r}")


def dump() -> str:
    out = [f"cpu-lang-uarch {VERSION}"]
    for u in uarch.UARCHS.values():
        out.append(f"(Uarch {u.key})")
        _lines("", u, out)
    out.append(f"default={quoted(uarch.DEFAULT)}")
    _lines("defaults", uarch.DEFAULTS, out)
    return "\n".join(out) + "\n"


def variants() -> str:
    out = [f"cpu-lang-uarch-variants {VERSION}"]
    for u in uarch.UARCHS.values():
        if u.uops_data is None:
            continue
        if not (uops_info.DATA_DIR / u.uops_data).is_file():
            raise FileNotFoundError(uops_info.DATA_DIR / u.uops_data)
        out.append(f"(Variants {u.key} {quoted(u.uops_data)})")
        _lines("info", costs.data_info(u.uops_data), out, ordered=False)
        _lines("instructions", costs.load(u.uops_data), out, ordered=False)
    return "\n".join(out) + "\n"


def _instrs(nodes: list[IrNode], out: list[IrInstr]) -> list[IrInstr]:
    for n in nodes:
        if isinstance(n, IrInstr):
            out.append(n)
        elif isinstance(n, IrLoop):
            _instrs(n.body, out)
    return out


def cost_text(c: Cost | None) -> str:
    if c is None:
        return "None"
    ports = " ".join(f"{{{' '.join(str(p) for p in sorted(g))}}}" for g in c.ports)
    return (
        f"ports=[{ports}] latency={c.latency} slots={c.slots} busy={c.busy} serial={c.serial} "
        f"source={quoted(c.source)} form={quoted(c.form)} note={quoted(c.note)}"
    )


def chosen(ua: Uarch, instr: IrInstr) -> str:
    """The Cost lower.py (lower_a64.py) charges for the instruction, as a text."""
    if ua.isa == "aarch64":
        return "memory" if lower_a64.is_memory(instr) else cost_text(lower_a64.chosen_cost(instr, ua))
    return cost_text(costs.lookup(ua, instr, lower.shape(instr)))


def costs_of(text: str) -> str:
    prog = irload.load(text)
    cores = uarch.for_target(prog.target)
    out = [f"cpu-lang-uarch-costs {VERSION}"]
    for f in prog.functions:
        out.append(f"(IrFunction {quoted(f.name)})")
        out.extend(
            f"{i} {quoted(instr.mnemonic)} {ua.key} {chosen(ua, instr)}"
            for i, instr in enumerate(_instrs(f.body, []))
            for ua in cores
        )
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cpu_lang.uarchdump", description=__doc__.splitlines()[0])
    ap.add_argument("--variants", action="store_true", help="les coûts mesurés (uops.info), pas les modèles")
    ap.add_argument("--costs", metavar="FILE", help="le coût de chaque instruction de ce texte d'IR, par cœur")
    a = ap.parse_args(argv)
    if a.costs:
        sys.stdout.write(costs_of(Path(a.costs).read_text()))
        return 0
    sys.stdout.write(variants() if a.variants else dump())
    return 0


if __name__ == "__main__":
    sys.exit(main())
