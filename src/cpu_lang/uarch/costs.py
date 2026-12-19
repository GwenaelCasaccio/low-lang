"""Pick the cost of an instruction: measured (uops.info) first, manual table otherwise."""

from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from cpu_lang import isa
from cpu_lang.ir import ImmOp, IrInstr, LabelOp, MemOp, RegOp
from cpu_lang.registers import REGISTERS, RegClass
from cpu_lang.uarch.model import PORT_DIGITS, Cost, Uarch
from cpu_lang.uarch.uops_info import DATA_DIR, canonical_mnemonic


@dataclass(frozen=True)
class Variant:
    form: str
    operands: tuple[str, ...]
    operand_idx: tuple[int, ...]
    flags_idx: tuple[int, ...]
    ports: str
    ports_indexed: str | None
    uops: int | None
    slots: int | None
    slots_indexed: int | None
    latency: tuple[dict[str, Any], ...]
    throughput: float | None = None


@cache
def load(filename: str) -> dict[str, tuple[Variant, ...]]:
    path = DATA_DIR / filename
    if not path.exists():
        return {}
    raw = json.loads(Path(path).read_text())
    return {
        name: tuple(
            Variant(
                v["form"],
                tuple(v["operands"]),
                tuple(v["operand_idx"]),
                tuple(v["flags_idx"]),
                v["ports"],
                v.get("ports_indexed"),
                v.get("uops"),
                v.get("slots"),
                v.get("slots_indexed"),
                tuple(v["latency"]),
                v.get("throughput"),
            )
            for v in variants
        )
        for name, variants in raw["instructions"].items()
    }


def data_info(filename: str) -> dict[str, Any]:
    path = DATA_DIR / filename
    if not path.exists():
        return {}
    raw: dict[str, Any] = json.loads(path.read_text())
    raw.pop("instructions")
    return raw


def parse_ports(spec: str) -> list[frozenset[int]]:
    """'1*p01+2*p5' -> [{0,1}, {5}, {5}]."""
    groups: list[frozenset[int]] = []
    for part in filter(None, spec.split("+")):
        count, _, ports = part.partition("*p")
        groups.extend([frozenset(PORT_DIGITS[c] for c in ports)] * int(count))
    return groups


# --- matching ------------------------------------------------------------------


def _lea_form(mem: MemOp) -> str:
    if mem.base == "rip":  # lea r, [rip + symbol]: uops.info's LEA_R_D32, p1 only (measured: 1 per cycle)
        return "LEA_R_D32 ("
    parts = []
    if mem.base:
        parts.append("B")
    if mem.index:
        parts.append("IS" if mem.scale > 1 else "I")
    if mem.disp:
        parts.append("D8" if -128 <= mem.disp <= 127 else "D32")
    return f"LEA_{'_'.join(parts)} ("


def _mem_width(instr: IrInstr) -> int | None:
    widths = [o.info.bits for o in instr.operands if isinstance(o, RegOp)]
    return max(widths) if widths else None


_SIZE_BITS = {"byte": 8, "word": 16, "dword": 32, "qword": 64, "xmmword": 128, "ymmword": 256, "zmmword": 512}


def _compatible(ours: IrInstr, v: Variant, *, strict_mem: bool) -> bool:
    if len(v.operands) != len(ours.operands):
        return False
    for op, kind in zip(ours.operands, v.operands, strict=True):
        match op:
            case RegOp():
                prefix = "r" if op.info.cls is RegClass.GPR else "v"
                expected = "r8h" if op.name in {"ah", "bh", "ch", "dh"} else f"{prefix}{op.info.bits}"
                # uops.info writes the element of a scalar operand (vucomiss xmm, xmm: v128, v32)
                scalar_view = prefix == "v" and op.info.bits == 128 and kind in ("v32", "v64")
                if kind != expected and not scalar_view:
                    return False
            case MemOp():
                if ours.mnemonic == "lea":
                    if kind != "agen":
                        return False
                    continue
                if not kind.startswith("m"):
                    return False
                width = _SIZE_BITS.get(op.size or "") or (_mem_width(ours) if strict_mem else None)
                if width is not None and kind != f"m{width}":
                    return False
            case ImmOp(value):
                if not kind.startswith("i"):
                    return False
                bits = int(kind[1:])
                # narrower than the operation: sign-extended (add r64, imm8: -128..127)
                dest = ours.operands[0]
                width = dest.info.bits if isinstance(dest, RegOp) else 64
                top = (1 << bits) if bits >= width else (1 << (bits - 1))
                if not -(1 << (bits - 1)) <= value < top:
                    return False
            case LabelOp():
                if kind != "rel":
                    return False
    return True


def match(ua: Uarch, instr: IrInstr) -> Variant | None:
    if ua.uops_data is None:
        return None
    variants = load(ua.uops_data).get(canonical_mnemonic(instr.mnemonic), ())
    if instr.mnemonic == "lea":
        mem = next((o for o in instr.operands if isinstance(o, MemOp)), None)
        if mem is not None:
            variants = tuple(v for v in variants if v.form.startswith(_lea_form(mem)))
    for strict in (True, False):
        found = [v for v in variants if _compatible(instr, v, strict_mem=strict)]
        if found:
            # smallest immediate encoding first, then the order of uops.info
            return min(found, key=lambda v: sum(int(k[1:]) for k in v.operands if k.startswith("i")))
    return None


# --- conversion ----------------------------------------------------------------


def _exec_latency(v: Variant, instr: IrInstr) -> tuple[int, bool]:
    """Latency from register inputs to the outputs (memory and address paths excluded).

    The register result counts first: uops.info often measures a longer path to the flags
    (xor r64, r64: 1 cycle to the register, 2 to the flags), which would slow down every
    chain through the register. The flags latency is used only without a register result (cmp)."""
    reg_idx = {idx for idx, op in zip(v.operand_idx, instr.operands, strict=True) if isinstance(op, RegOp)}
    sources = reg_idx | set(v.flags_idx)
    paths = [lat for lat in v.latency if "reg" in lat and lat["from"] in sources]
    to_reg = [lat for lat in paths if lat["to"] in reg_idx]
    best, upper = 0, False
    for lat in to_reg or paths:
        if lat["reg"] > best:
            best, upper = lat["reg"], "reg" in lat.get("upper_bound", [])
    return best, upper


_MOVES = ("mov", "vmov", "vbroadcast")


def _register_twin(ua: Uarch, instr: IrInstr, v: Variant) -> Variant:
    """The register form of a memory form (its throughput is not limited by the loads)."""
    want = tuple(
        ("v" if k[1:] in {"128", "256", "512"} else "r") + k[1:] if k.startswith("m") else k for k in v.operands
    )
    for w in load(ua.uops_data or "").get(canonical_mnemonic(instr.mnemonic), ()):
        if w.operands == want:
            return w
    return v


def _inferred_ports(ua: Uarch, instr: IrInstr, v: Variant) -> list[frozenset[int]]:
    """Execution uops of a measurement without port information.

    Unit class from the instruction; number of ports = uops / throughput of the register form."""
    m = instr.mnemonic
    has_mem = any(isinstance(o, MemOp) for o in instr.operands)
    if has_mem and m.startswith(_MOVES):
        return []  # pure load or store: the lowering adds the memory uops
    twin = _register_twin(ua, instr, v)
    uops = twin.uops if twin.uops is not None else v.uops or 0
    if m in isa.STACK:
        uops = max(0, (v.uops or 0) - 1)  # the implicit stack access is modeled apart
    if uops == 0:
        return []
    cls = "branch" if m in isa.CONTROL else ("vector" if m.startswith("v") else "alu")
    pool = ua.port_classes[cls]
    tp = twin.throughput or 1.0
    k = max(1, min(len(pool), round(uops / tp)))
    return [frozenset(pool[:k])] * uops


def from_uops_info(ua: Uarch, instr: IrInstr, v: Variant) -> Cost:
    sem = isa.semantics(instr.mnemonic)
    indexed = any(isinstance(o, MemOp) and o.index for o in instr.operands)
    if not v.ports and ua.port_classes:
        return _inferred_cost(ua, instr, v)
    # `ports_indexed` sometimes omits the un-laminated uop: the uops are those of `ports`.
    groups = parse_ports(v.ports)
    # The lowering adds load and store uops itself: drop them from the measured list.
    mems = [(i, o) for i, o in enumerate(instr.operands) if isinstance(o, MemOp)]
    loads = sum(1 for i, _ in mems if not sem.address_only and (i > 0 or sem.dest_read or not sem.dest_written))
    stores = sum(1 for i, _ in mems if i == 0 and sem.dest_written)
    for port_set, n in ((ua.load_ports, loads), (ua.store_addr_ports, stores), (ua.store_data_ports, stores)):
        for _ in range(n):
            if port_set in groups:
                groups.remove(port_set)
    latency, upper = _exec_latency(v, instr) if groups else (0, False)
    if groups and latency == 0:
        latency = 1
    slots = v.slots_indexed if indexed and v.slots_indexed is not None else v.slots
    notes: list[str] = []
    if not groups and not loads and not stores and v.uops == 0:
        notes.append("éliminé au renommage")
    if indexed and v.slots_indexed is not None and slots is not None and v.slots is not None and slots > v.slots:
        notes.append(f"adressage indexé: dé-lamination, {slots} slots")
    if upper:
        notes.append("latence: borne sup.")
    return Cost(tuple(groups), latency, "; ".join(notes), slots=slots, source="uops.info", form=v.form)


def _inferred_cost(ua: Uarch, instr: IrInstr, v: Variant) -> Cost:
    groups = _inferred_ports(ua, instr, v)
    latency, upper = _exec_latency(v, instr) if groups else (0, False)
    if groups and latency == 0:
        latency = 1
    notes = ["ports déduits du débit mesuré"] if groups else []
    if upper:
        notes.append("latence: borne sup.")
    return Cost(tuple(groups), latency, "; ".join(notes), slots=None, source="uops.info", form=v.form)


def lookup(ua: Uarch, instr: IrInstr, shape: str) -> Cost | None:
    ops = instr.operands
    if instr.mnemonic == "imul" and len(ops) == 2 and isinstance(ops[1], ImmOp):
        instr = dataclasses.replace(instr, operands=(ops[0], *ops))  # `imul r, imm` encodes `imul r, r, imm`
    manual = ua.cost(instr.mnemonic, shape, _width(instr))
    if manual is not None and (manual.busy > 1 or manual.serial):
        # a unit that is not pipelined (the divider), or an instruction that waits for the older
        # ones and holds the next (pause, lock): uops.info gives neither
        return manual
    if manual is not None and shape == "rr" and not manual.ports and manual.latency == 0:
        # a register move eliminated at rename, measured (#542: uops.info's ADL-E entry counts a
        # uop, which its latency test cannot tell from an elimination)
        return manual
    v = match(ua, instr)
    if v is None and instr.mnemonic in GPR32_ONLY:  # vmovmskps rcx, ymm: encoded as the r32 form
        narrow = tuple(RegOp(_r32(o.info.canonical)) if isinstance(o, RegOp) and o.info.bits == 64 else o for o in ops)
        v = match(ua, dataclasses.replace(instr, operands=narrow))
    if v is not None:
        return from_uops_info(ua, instr, v)
    return manual


def _r32(canonical: str) -> str:
    return next(n for n, i in REGISTERS.items() if i.canonical == canonical and i.cls is RegClass.GPR and i.bits == 32)


# a 64-bit destination is the same instruction as the 32-bit one (W ignored, upper bits zeroed):
# uops.info measures only R32
GPR32_ONLY = frozenset({"vmovmskps", "vmovmskpd", "vpmovmskb"})


def _width(instr: IrInstr) -> int:
    """Width of the widest operand: `div ecx` 32, `vdivps ymm...` 256."""
    sizes = {"byte": 8, "word": 16, "dword": 32, "qword": 64, "xmmword": 128, "ymmword": 256}
    bits = [o.info.bits for o in instr.operands if isinstance(o, RegOp)]
    bits += [sizes[o.size] for o in instr.operands if isinstance(o, MemOp) and o.size in sizes]
    return max(bits, default=64)
