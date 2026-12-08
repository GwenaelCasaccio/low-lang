"""Import measured instruction costs from uops.info.

uops.info (Abel & Reineke) publishes per-microarchitecture measurements: uops,
ports, and latency for every pair of (source operand, destination operand).
Data licensed CC BY 3.0: https://uops.info

`extract()` reads the full `instructions.xml` (about 140 MB) and keeps only the
instructions that cpu-lang knows, for one architecture, in a small JSON file
shipped with the package (`uarch/data/<arch>.json`).
"""

from __future__ import annotations

import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from cpu_lang import isa

URL = "https://uops.info/instructions.xml"
CACHE = Path.home() / ".cache" / "cpu-lang" / "instructions.xml"
DATA_DIR = Path(__file__).parent / "data"

# Our condition-code spellings -> the one uops.info uses (jae -> jnb, setae -> setnb, cmova -> cmovnbe).
_CC_ALIASES = {
    "a": "nbe", "ae": "nb", "e": "z", "ne": "nz", "g": "nle", "ge": "nl", "c": "b", "nae": "b",
    "nc": "nb", "na": "be", "ng": "le", "nge": "l", "pe": "p", "po": "np",
}  # fmt: skip


def canonical_mnemonic(mnemonic: str) -> str:
    for prefix in ("cmov", "set", "j"):
        if mnemonic.startswith(prefix) and mnemonic != "jmp":
            cc = mnemonic[len(prefix) :]
            return prefix + _CC_ALIASES.get(cc, cc)
    return mnemonic


JCC_ALIASES = {j: canonical_mnemonic(j) for j in isa.JCC if canonical_mnemonic(j) != j}


_GPR = re.compile(r"^(R\d+[DWB]?|[RE]?[ABCD]X|[ABCD][LH]|[RE]?(SI|DI|BP|SP)|SIL|DIL|BPL|SPL)$")
_VEC = re.compile(r"^(XMM|YMM|ZMM)\d+$")


def download(dest: Path = CACHE) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    urllib.request.urlretrieve(URL, tmp)
    tmp.replace(dest)
    return dest


def _operand_kind(op: ET.Element) -> str | None:
    """Visible operand -> 'r64', 'v256', 'm256', 'i8', 'rel', 'agen'; None for implicit ones."""
    if op.get("suppressed") == "1":
        return None
    kind = op.get("type")
    width = op.get("width", "")
    if kind == "reg":
        first = (op.text or "").split(",")[0].strip()
        if _VEC.match(first):
            return f"v{width}"
        if first in {"AH", "BH", "CH", "DH"}:
            return "r8h"  # high-byte registers: different ports and latency
        if _GPR.match(first):
            return f"r{width}"
        return f"reg:{first.lower()}"
    if kind == "mem":
        return f"m{width}"
    if kind == "imm":
        return f"i{width}"
    if kind == "relbr":
        return "rel"
    if kind == "agen":
        return "agen"
    return kind


def _latencies(measurement: ET.Element) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for lat in measurement.findall("latency"):
        entry: dict[str, Any] = {"from": int(lat.get("start_op", 0)), "to": int(lat.get("target_op", 0))}
        for key in ("cycles", "cycles_mem", "cycles_addr", "cycles_same_reg"):
            if (value := lat.get(key)) is not None:
                entry[key.removeprefix("cycles_") if key != "cycles" else "reg"] = int(float(value))
            if lat.get(f"{key}_is_upper_bound") == "1":
                entry.setdefault("upper_bound", []).append(key.removeprefix("cycles_") or "reg")
        out.append(entry)
    return out


def _variant(instr: ET.Element, m: ET.Element) -> dict[str, Any]:
    ops = instr.findall("operand")
    kinds = [k for o in ops if (k := _operand_kind(o)) is not None]
    visible_idx = [int(o.get("idx", 0)) for o in ops if _operand_kind(o) is not None]
    flags_idx = [int(o.get("idx", 0)) for o in ops if o.get("type") == "flags"]
    # Short encodings with a hard-wired register (ADD (RAX, I32)) duplicate the generic form.
    fixed = any(o.get("type") == "reg" and _operand_kind(o) and "," not in (o.text or "") for o in ops)

    def opt_int(name: str) -> int | None:
        v = m.get(name)
        return int(v) if v is not None else None

    variant: dict[str, Any] = {
        "form": instr.get("string"),
        "operands": kinds,
        "operand_idx": visible_idx,  # uops.info operand index of each visible operand
        "flags_idx": flags_idx,
        "ports": m.get("ports") or "",
        "uops": opt_int("uops"),
        "slots": opt_int("uops_retire_slots"),
        "throughput": float(m.get("TP_loop") or m.get("TP_unrolled") or 0) or None,
        "latency": _latencies(m),
        "fixed": fixed,
    }
    if (pi := m.get("ports_indexed")) is not None and pi != variant["ports"]:
        variant["ports_indexed"] = pi
    if (si := opt_int("uops_retire_slots_indexed")) is not None and si != variant["slots"]:
        variant["slots_indexed"] = si
    return variant


def _form_key(form: str) -> str:
    """'ADD_01 (R64, R64)' and 'ADD_03 (R64, R64)' are the same form."""
    return re.sub(r"^([A-Z0-9]+)_[0-9A-F]{2} \(", r"\1 (", form)  # not LEA_B_IS_D8


def _useful(variant: dict[str, Any]) -> bool:
    """Keep forms cpu-lang can express: explicit operands with a known width."""
    if variant.pop("fixed"):
        return False
    if re.search(r"[ (]\d+\)$", variant["form"] or ""):  # ADD (R64, 0): literal-operand special case
        return False
    return all(k in {"rel", "agen", "r8h"} or (k[0] in "rvmi" and k[1:].isdigit()) for k in variant["operands"])


def extract(xml_path: Path, arch: str = "ADL-P") -> dict[str, Any]:
    wanted = {canonical_mnemonic(m) for m in isa.TABLE}
    found: dict[str, list[dict[str, Any]]] = {}
    date = None
    for event, el in ET.iterparse(xml_path, events=("start", "end")):
        if event == "start":
            if el.tag == "root":
                date = el.get("date")
            continue
        if el.tag != "instruction":
            continue
        # "{load} ADD" / "{store} ADD": two encodings of the same register form.
        mnemonic = re.sub(r"^\{\w+\}\s*", "", el.get("asm") or "").lower()
        # cpu-lang emits legacy/VEX encodings: skip EVEX (AVX-512) and APX forms.
        legacy = el.get("evex") != "1" and not (el.get("extension") or "").startswith("APX")
        if mnemonic in wanted and legacy:
            for a in el.findall("architecture"):
                if a.get("name") != arch:
                    continue
                m = a.find("measurement")
                if m is not None and _useful(v := _variant(el, m)):
                    key = _form_key(v["form"])
                    same = [w for w in found.get(mnemonic, []) if _form_key(w["form"]) == key]
                    if not same:  # keep the first encoding of each form (ADD_01 / ADD_03)
                        found.setdefault(mnemonic, []).append(v)
        el.clear()
    return {
        "source": "uops.info",
        "url": "https://uops.info",
        "license": "CC BY 3.0 (https://creativecommons.org/licenses/by/3.0/)",
        "authors": "Andreas Abel, Jan Reineke",
        "date": date,
        "arch": arch,
        "instructions": dict(sorted(found.items())),
    }


def write(data: dict[str, Any], dest: Path | None = None) -> Path:
    dest = dest or DATA_DIR / f"{data['arch'].lower()}.json"
    instrs = data["instructions"]
    body = ",\n".join(
        f"  {json.dumps(name)}: [\n" + ",\n".join(f"   {json.dumps(v, ensure_ascii=False)}" for v in variants) + "\n  ]"
        for name, variants in instrs.items()
    )
    header = {k: v for k, v in data.items() if k != "instructions"}
    head = json.dumps(header, indent=1, ensure_ascii=False)[:-2]
    dest.write_text(f'{head},\n "instructions": {{\n{body}\n }}\n}}\n')
    return dest
