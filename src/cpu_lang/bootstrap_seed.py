"""The bootstrap seed (#262): the self-hosted compiler and its assembler as assembly text, kept in the
repository, from which cpu-lang is rebuilt without Python.

bootstrap/seed/TARGET/ holds, for x86_64 and aarch64:
- ir.s.gz: bootstrap/ir.cl compiled by itself (`--asm`, without debug info);
- elfas.s.gz: bootstrap/elfas.cl, with the `@entry fn _start` that `cpu-lang build` adds (entry.cl);
- entry.cl: that _start (nolibc.entry_source), to rebuild elfas from its source without Python.
bootstrap/seed/SOURCES lists the sources they come from (`sha256sum -c` format): the seed is
current when they are unchanged.

`bootstrap/seed/rebuild.sh` (POSIX sh, no Python) rebuilds from it: `as` assembles elfas.s once,
that elfas assembles ir.s, the compiler so made compiles bootstrap/ir.cl, which compiles itself
again: the two must be equal (the fixed point). `bootstrap_fixpoint --check-seed` also checks that
the seed's compiler compiles the current ir.cl into the text of the chain issued from Python.

The seed is updated at each release, and by a change that the seed's compiler can no longer
compile (a construct it does not know yet):

    python -m cpu_lang.bootstrap_seed --update [--target T] [--verify]
    python -m cpu_lang.bootstrap_seed --status

`--update` writes the texts with ir.cl built by Python (ircl.binary: the cache, or
$CPU_LANG_IR_CL); `--verify` also checks them against the Python compiler's (minutes per target).
The .gz are written without a name or a date: the same text gives the same bytes.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

from cpu_lang import elfas, ircl

ROOT = elfas.ROOT
SEED = ROOT / "bootstrap" / "seed"
TARGETS = ("x86_64", "aarch64")
LIB = ircl.LIB
COMPILER = ROOT / "bootstrap" / "ir.cl"
ASSEMBLER = ROOT / "bootstrap" / "elfas.cl"
# what `cpu-lang build` assembles without its debug info; `entry`: its _start added (nolibc)
PYTHON_TEXT = """
import sys
from pathlib import Path
from cpu_lang import cli, codegen
source = Path(sys.argv[1])
program, _ = cli._load(source, None, sys.argv[2], False, entry=len(sys.argv) > 3)
sys.stdout.write(codegen.generate(program, source.name))
"""


class SeedError(Exception):
    pass


def sources() -> list[Path]:
    """What the seed is made from: ir.cl, elfas.cl and every module they import."""
    return sorted(set(elfas.reached(COMPILER)) | set(elfas.reached(ASSEMBLER)))


def manifest() -> str:
    """The lines of SOURCES: `sha256  path` (from the root of the repository), as sha256sum writes them."""
    return "".join(
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(ROOT).as_posix()}\n" for p in sources()
    )


def current(seed: Path = SEED) -> bool:
    """The seed was made from the sources as they are."""
    listed = seed / "SOURCES"
    return listed.is_file() and listed.read_text() == manifest()


def packed(text: str) -> bytes:
    """gzip without a file name or a date: the same text, the same bytes."""
    return gzip.compress(text.encode(), compresslevel=9, mtime=0)


def unpacked(path: Path) -> str:
    return gzip.decompress(path.read_bytes()).decode()


def entry_source(target: str) -> str:
    """The `@entry fn _start` that `cpu-lang build` gives elfas.cl (it has a main, no _start)."""
    from cpu_lang import nolibc, parser  # noqa: PLC0415 - the front end, to read elfas's main

    module = parser.parse(ASSEMBLER.read_text(), expand=False, base=ASSEMBLER.parent, imports=False)
    main = next((f for f in module.functions if f.name == "main"), None)
    if main is None:
        raise SeedError(f"{ASSEMBLER} : pas de main")
    return nolibc.entry_source(main, target)


def _run(cmd: list[str], what: str) -> str:
    done = subprocess.run(cmd, capture_output=True, text=True, check=False, cwd=ROOT)
    if done.returncode != 0:
        raise SeedError(f"{what} : code {done.returncode}\n{done.stderr[-2000:]}")
    return done.stdout


def texts(target: str, compiler: Path) -> tuple[str, str, str]:
    """ir.s, elfas.s and entry.cl for `target`, written by `compiler` (a binary of ir.cl)."""
    entry = entry_source(target)
    options = ["--lib", str(LIB), "--target", target, "--asm"]
    ir_s = _run([str(compiler), str(COMPILER), *options], f"ir.cl --asm ({target})")
    with tempfile.TemporaryDirectory(prefix="cpu-lang-seed-") as work:
        written = Path(work) / "entry.cl"
        written.write_text(entry)
        elfas_s = _run([str(compiler), str(ASSEMBLER), *options, "--entry", str(written)], f"elfas.cl ({target})")
    return ir_s, elfas_s, entry


def python_texts(target: str) -> tuple[str, str]:
    """The same two texts by the Python compiler: what the seed's must be."""
    ir_s = _run([sys.executable, "-c", PYTHON_TEXT, str(COMPILER), target], f"Python : ir.cl ({target})")
    elfas_s = _run(
        [sys.executable, "-c", PYTHON_TEXT, str(ASSEMBLER), target, "entry"], f"Python : elfas.cl ({target})"
    )
    return ir_s, elfas_s


def update(targets: tuple[str, ...] = TARGETS, *, verify: bool = False, seed: Path = SEED) -> list[str]:
    """Write the seed of each target, then SOURCES; the lines of a report."""
    compiler = ircl.binary()
    lines = []
    for target in targets:
        ir_s, elfas_s, entry = texts(target, compiler)
        if verify and (ir_s, elfas_s) != python_texts(target):
            raise SeedError(f"{target} : le texte d'ir.cl n'est pas celui du compilateur Python")
        where = seed / target
        where.mkdir(parents=True, exist_ok=True)
        (where / "ir.s.gz").write_bytes(packed(ir_s))
        (where / "elfas.s.gz").write_bytes(packed(elfas_s))
        (where / "entry.cl").write_text(entry)
        checked = ", vérifiés contre Python" if verify else ""
        lines.append(f"{target} : ir.s ({len(ir_s)} octets), elfas.s ({len(elfas_s)} octets){checked}")
    (seed / "SOURCES").write_text(manifest())
    lines.append(f"SOURCES : {len(sources())} fichiers")
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cpu_lang.bootstrap_seed", description=__doc__.split("\n\n")[0])
    ap.add_argument("--update", action="store_true", help="réécrire la graine depuis les sources")
    ap.add_argument("--status", action="store_true", help="la graine est-elle celle des sources ?")
    ap.add_argument("--target", choices=TARGETS, action="append", help="une cible (les deux par défaut)")
    ap.add_argument("--verify", action="store_true", help="comparer aux textes du compilateur Python")
    args = ap.parse_args(argv)
    if args.update:
        try:
            lines = update(tuple(args.target or TARGETS), verify=args.verify)
        except (SeedError, ircl.IrclError) as e:
            print(f"graine : {e}", file=sys.stderr)
            return 1
        print("\n".join(lines))
        return 0
    if current():
        print("graine à jour : faite des sources telles qu'elles sont")
        return 0
    print("graine plus ancienne que les sources (bootstrap/seed/SOURCES) : --update à la release", file=sys.stderr)
    return 1 if args.status else 0


if __name__ == "__main__":
    sys.exit(main())
