"""The instruction semantics and the registers as bootstrap/isatab.cl (#947): isa.TABLE, the
instruction sets of isa.py (JCC, STACK, CONTROL...) and the registers of registers.py (REGISTERS,
A64_REGISTERS), written as cpu-lang code that fills the tables of bootstrap/isa.cl.

    python -m cpu_lang.isatab --write     # bootstrap/isatab.cl again
    python -m cpu_lang.isatab --check     # exit code 1 if it is not up to date

Each entry of isa.TABLE is one `is_sem` line (its arity times IS_ARITY and its flags, a mask of the
IS_* constants of isa.cl, then its implicit registers separated by spaces), by sorted mnemonic;
then one `is_set` line per mnemonic of the sets (sorted), the sets it belongs to as a mask; then one
`is_reg` line per register (name, canonical register, bits, then IS_REG_GPR, IS_REG_MERGES,
IS_REG_A64), REGISTERS then A64_REGISTERS.

Once the Python compiler is gone (#263), isatab.cl becomes the source of truth, edited by hand, and
this generator is removed.
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path

from cpu_lang import isa
from cpu_lang.registers import A64_REGISTERS, REGISTERS, RegClass, RegInfo
from cpu_lang.uarchdump import quoted

ROOT = Path(__file__).resolve().parent.parent.parent
OUT = ROOT / "bootstrap" / "isatab.cl"

# the boolean fields of isa.Semantics, in the order of the IS_* masks of bootstrap/isa.cl
FLAGS = (
    "dest_written", "dest_read", "writes_flags", "reads_flags", "zero_idiom", "ones_idiom", "fuses_with_jcc",
    "address_only", "branch", "known", "src_written",
)  # fmt: skip
OTHER_FIELDS = ("arity", "implicit_reads", "implicit_writes")
# the sets of isa.py, in the order of the IS_SET_* masks of bootstrap/isa.cl
SETS: tuple[tuple[str, frozenset[str]], ...] = (
    ("JCC", isa.JCC),
    ("STACK", isa.STACK),
    ("ONE_RESULT", isa.ONE_RESULT),
    ("JCC_A64", isa.JCC_A64),
    ("CBZ_A64", isa.CBZ_A64),
    ("BRANCHES", isa.BRANCHES),
    ("JUMPS", isa.JUMPS),
    ("CALLS", isa.CALLS),
    ("SYSCALLS", isa.SYSCALLS),
    ("CONTROL", isa.CONTROL),
    ("WRITES_FIRST", isa.WRITES_FIRST),
)
FUNCTION_LINES = 120  # lines per generated function

HEADER = """\
// bootstrap/isatab.cl : la sémantique des instructions et les registres (#947).
//
// FICHIER GÉNÉRÉ par `python -m cpu_lang.isatab --write` depuis isa.TABLE, les ensembles
// d'instructions de src/cpu_lang/isa.py et les registres de src/cpu_lang/registers.py : ne pas le
// modifier à la main tant qu'ils existent (tests/test_bootstrap_uarch.py vérifie qu'il est à jour).
// Après le retrait du compilateur Python (#263), ce fichier devient la source de vérité, modifié à
// la main, et le générateur est retiré.
//
// is_sem : une entrée d'isa.TABLE (l'arité fois IS_ARITY et les drapeaux IS_*, puis les registres
// implicites lus et écrits, séparés par des espaces), par mnémonique trié ; is_set : les
// ensembles (IS_SET_*) d'un mnémonique ; is_reg : un registre (nom, registre canonique, bits, puis
// IS_REG_GPR : général, IS_REG_MERGES : fusionne, IS_REG_A64 : aarch64), REGISTERS puis
// A64_REGISTERS.

import isa

"""


def _check_fields() -> None:
    names = tuple(f.name for f in dataclasses.fields(isa.Semantics))
    if sorted(names) != sorted(FLAGS + OTHER_FIELDS):
        raise ValueError(f"champs de Semantics inattendus : {names}")


def _word(s: str, what: str) -> str:
    if not s or any(c.isspace() for c in s) or not s.isascii():
        raise ValueError(f"{what} {s!r} : un mot ASCII sans espace attendu")
    return s


def _sem(name: str, sem: isa.Semantics) -> str:
    if len(sem.arity) != 1:
        raise ValueError(f"{name} : arité {sem.arity} (une seule attendue)")
    mask = " | ".join([f"{sem.arity[0]} * IS_ARITY", *(f"IS_{f.upper()}" for f in FLAGS if getattr(sem, f))])
    reads = " ".join(_word(r, name) for r in sem.implicit_reads)
    writes = " ".join(_word(r, name) for r in sem.implicit_writes)
    return f"is_sem(t, {quoted(name)}, {mask}, {quoted(reads)}, {quoted(writes)})"


def _sets() -> list[str]:
    names = sorted(set().union(*(s for _, s in SETS)))
    out = []
    for m in names:
        mask = " | ".join(f"IS_SET_{k}" for k, s in SETS if m in s)
        out.append(f"is_set(t, {quoted(m)}, {mask})")
    return out


def _reg(info: RegInfo, a64: bool) -> str:
    _word(info.name, "registre")
    _word(info.canonical, "registre")
    what = [w for w, yes in (("GPR", info.cls is RegClass.GPR), ("MERGES", info.merges), ("A64", a64)) if yes]
    mask = " | ".join(f"IS_REG_{w}" for w in what) or "0"
    return f"is_reg(t, {quoted(info.name)}, {quoted(info.canonical)}, {info.bits}, {mask})"


def _functions(prefix: str, lines: list[str], comment: str) -> tuple[list[str], list[str]]:
    """The lines as functions of FUNCTION_LINES lines at most; their names."""
    out: list[str] = []
    names: list[str] = []
    for k in range(0, len(lines), FUNCTION_LINES):
        name = f"{prefix}_{k // FUNCTION_LINES}"
        names.append(name)
        out += [f"// {comment} ({k // FUNCTION_LINES + 1})", f"fn {name}(t: ptr<IsaTab>) {{"]
        out += [f"    {line}" for line in lines[k : k + FUNCTION_LINES]]
        out += ["}", ""]
    return out, names


def table() -> str:
    """The text of bootstrap/isatab.cl."""
    _check_fields()
    if isa.Semantics(arity=(), dest_read=True, known=False) != isa.UNKNOWN:
        raise ValueError("isa.UNKNOWN a changé : mettre à jour is_semantics (bootstrap/isa.cl)")
    collide = REGISTERS.keys() & A64_REGISTERS.keys()
    if collide:
        raise ValueError(f"registres des deux cibles au même nom : {sorted(collide)}")
    sems = [_sem(m, isa.TABLE[m]) for m in sorted(isa.TABLE)]  # by name: the dict order follows JCC, a frozenset
    regs = [_reg(i, False) for i in REGISTERS.values()] + [_reg(i, True) for i in A64_REGISTERS.values()]
    out = [HEADER.rstrip("\n"), ""]
    fns: list[str] = []
    for prefix, lines, comment in (
        ("it_sems", sems, "isa.TABLE"),
        ("it_sets", _sets(), "les ensembles d'isa.py"),
        ("it_regs", regs, "REGISTERS puis A64_REGISTERS"),
    ):
        text, names = _functions(prefix, lines, comment)
        out += text
        fns += names
    out += ["// Toutes les tables, dans l'ordre", "fn isa_tables(t: ptr<IsaTab>) {", *(f"    {f}(t)" for f in fns), "}"]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cpu_lang.isatab", description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="réécrit bootstrap/isatab.cl")
    mode.add_argument("--check", action="store_true", help="code 1 s'il n'est pas à jour")
    a = ap.parse_args(argv)
    text = table()
    if a.write:
        OUT.write_text(text)
        return 0
    if not OUT.is_file() or OUT.read_text() != text:
        print(f"{OUT.relative_to(ROOT)} n'est pas à jour : python -m cpu_lang.isatab --write", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
