"""`cpu-lang bench --against`: each function of a std module against its C equivalent (#274).

The reference lives beside the module: `lib/std/ref/reduce.c` for `lib/std/reduce.cl`, one C
function per cpu-lang function, of the same name and signature, compiled by gcc -O2 for the
machine (-march=native; -mcpu=neoverse-n2 under qemu). Both run on the function's @data, timed
by the same harness on the same CPU, in turn, ROUNDS times, each keeping its best (a drift of
the machine falls on both).

Two C: gcc -O2, what a C programmer gets without asking, and gcc -O3 -ffast-math, C allowed
to reorder a sum or a max as cpu-lang writes it in its source. The ratio is against the better
of the two. It is a contract written before fn, `@expect(vs_c <= 1.05)` (or
`@expect(gracemont: vs_c <= 1.2)`): a ratio carries from one machine to another better than a
number of cycles, so the native CI runners check it. `--markdown docs/std-contre-c.md` writes
the table of a module on a core into that file, its section replaced, the others kept.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

from cpu_lang.syntax import Expect

ROUNDS = 3


def reference_for(path: Path) -> Path:
    """The C file of a module: `ref/<module>.c` beside it, or else `ref/<module>.cc` (C++, its
    functions extern "C": std::sort)."""
    c = path.parent / "ref" / f"{path.stem}.c"
    cpp = c.with_suffix(".cc")
    return cpp if cpp.exists() and not c.exists() else c


def c_functions(reference: Path) -> set[str]:
    """The functions the C file defines: a name, its parameters, then `{` (not a declaration,
    not a call, not `if (...) {`)."""
    text = re.sub(r"//[^\n]*|/\*.*?\*/", "", reference.read_text(), flags=re.DOTALL)
    found = re.finditer(r"\b([A-Za-z_]\w*)\s*\([^;{}()]*\)\s*\{", text)
    return {m.group(1) for m in found} - C_KEYWORDS


C_KEYWORDS = {"if", "for", "while", "switch", "do", "return", "sizeof"}


@dataclasses.dataclass(frozen=True)
class Against:
    """A whole call of a function, beside its C reference, on one core."""

    function: str
    core: str  # its name, as reports show it
    key: str  # its uarch key: the contracts written for it
    cycles: float  # per call, the best of ROUNDS
    c_cycles: float  # gcc -O2
    fast_cycles: float  # gcc -O3 -ffast-math: allowed to reorder, as cpu-lang writes it
    contracts: tuple[Expect, ...] = ()  # @expect(vs_c <= ...) that apply to this core

    @property
    def ratio(self) -> float:
        """Against the better of the two C: the harder comparison."""
        return self.cycles / min(self.c_cycles, self.fast_cycles)

    def holds(self, e: Expect) -> bool:
        return self.ratio < e.value if e.op == "<" else self.ratio <= e.value

    @property
    def ok(self) -> bool:
        return all(self.holds(e) for e in self.contracts)


def contracts_for(expects: tuple[Expect, ...], key: str) -> tuple[Expect, ...]:
    """The vs_c contracts that apply on a core: unprefixed, or prefixed by it."""
    return tuple(e for e in expects if e.uarch in ("", key))


def markdown(module: str, core: str, rows: list[Against], conditions: str) -> str:
    """The section of one module on one core; `conditions`: the C compiler, the sizes."""
    lines = [
        f"### {module} · {core}",
        "",
        conditions,
        "",
        "| fonction | cpu-lang (cycles / appel) | C, gcc -O2 | C, gcc -O3 -ffast-math | rapport | contrat |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for r in rows:
        shown = ", ".join(f"{e.op} {e.value:g}" for e in r.contracts) or "—"
        mark = "" if not r.contracts else (" ✔" if r.ok else " ✘")
        lines.append(
            f"| `{r.function}` | {_count(r.cycles)} | {_count(r.c_cycles)} | {_count(r.fast_cycles)} "
            f"| {r.ratio:.2f} | {shown}{mark} |"
        )
    return "\n".join(lines) + "\n"


def _count(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ")  # 12 345: a narrow space between thousands


def write_section(doc: Path, module: str, core: str, section: str) -> None:
    """Replace the section of (module, core) in doc, or add it; the others stay."""
    begin, end = f"<!-- {module} · {core} -->", f"<!-- fin {module} · {core} -->"
    block = f"{begin}\n{section}{end}\n"
    text = doc.read_text() if doc.exists() else HEADER
    if begin in text and end in text:
        start = text.index(begin)
        stop = text.index(end) + len(end) + 1
        text = text[:start] + block + text[stop:]
    else:
        text = text.rstrip("\n") + "\n\n" + block
    doc.write_text(text)


HEADER = """# La std contre C

Chaque fonction de la std, mesurée contre son équivalent C (`lib/std/ref/<module>.c`, même nom,
même signature), sur ses `@data`, par le même harnais, sur le même CPU, tour à tour (le meilleur
de 3 de chaque côté). Deux C : gcc -O2 pour la machine, ce qu'un programmeur C obtient sans
rien demander, et gcc -O3 -ffast-math, C autorisé à réordonner une somme ou un max comme
cpu-lang l'écrit dans son source. Le rapport est cpu-lang / le meilleur des deux : sous 1,
cpu-lang est plus rapide. Un contrat `@expect(vs_c <= r)` avant `fn` le borne ; la CI native le vérifie.

Régénérer une section : `cpu-lang bench src/cpu_lang/lib/std/<module>.cl --against --markdown
docs/std-contre-c.md` (`--uarch all` : chaque type de cœur de la machine).
"""
