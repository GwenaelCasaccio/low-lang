"""The fixed point of the bootstrap (#255).

Stage 1 is bootstrap/ir.cl built by the Python compiler (`cpu-lang build`). Stage 2 is ir.cl
compiled by stage 1 (`--asm`, then linked as `build` links it: alone, -nostdlib -static, started at
ir.cl's own @entry), stage 3 the same by stage 2. Stage 2 and stage 3 must be the same, the
assembly text and the executable, byte for byte: a compiler that compiles itself into itself.
Stage 2's text must also be `cpu-lang asm bootstrap/ir.cl`, the Python compiler's.

    python -m cpu_lang.bootstrap_fixpoint --target x86_64 --out DIR [--stage1 EXE]
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from cpu_lang.target import TARGETS, Target

ROOT = Path(__file__).resolve().parent.parent.parent
SOURCE = ROOT / "bootstrap" / "ir.cl"
LIB = ROOT / "src" / "cpu_lang" / "lib"


class FixpointError(Exception):
    pass


@dataclass
class Stage:
    name: str
    asm: Path | None  # the assembly text it was linked from (stage 1: none, Python built it)
    exe: Path
    seconds: float


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run(cmd: list[str], *, timeout: int, stdout: Path | None = None, cwd: Path | None = None) -> None:
    if stdout is None:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=timeout, cwd=cwd)
        err = res.stderr + res.stdout
    else:
        with stdout.open("wb") as out:
            res2 = subprocess.run(cmd, stdout=out, stderr=subprocess.PIPE, check=False, timeout=timeout)
        res = subprocess.CompletedProcess(res2.args, res2.returncode, "", res2.stderr.decode(errors="replace"))
        err = res.stderr
    if res.returncode != 0:
        raise FixpointError(f"{' '.join(cmd[:3])} ... : code {res.returncode}\n{err[-2000:]}")


def stage1(target: Target, out: Path, *, timeout: int = 1800) -> Stage:
    """ir.cl built by the Python compiler."""
    exe = out / "stage1"
    start = time.monotonic()
    cli = "from cpu_lang.cli import app; app()"
    _run([sys.executable, "-c", cli, "build", str(SOURCE), "--target", target.name, "-o", str(exe)], timeout=timeout)
    return Stage("stage1", None, exe, time.monotonic() - start)


def python_asm(target: Target, out: Path, *, timeout: int = 1800) -> Path:
    """ir.cl's assembly by the Python compiler (`cpu-lang asm`): the independent compiler."""
    asm = out / "python.s"
    cli = "from cpu_lang.cli import app; app()"
    _run([sys.executable, "-c", cli, "asm", str(SOURCE), "--target", target.name], timeout=timeout, stdout=asm)
    return asm


def link(target: Target, asm: Path, exe: Path) -> None:
    """As `cpu-lang build` links a program without the libc (cc -nostdlib -static), but assembled
    first into an object of a fixed name: ld writes the name of each object into the symbol table
    (a FILE symbol), and cc's own is a random temporary (ccXXXXXX.o, #155)."""
    tool = shutil.which(target.compiler)
    if tool is None:
        raise FixpointError(f"{target.compiler} introuvable")
    work = exe.parent / f"{exe.name}.o.d"
    work.mkdir(parents=True, exist_ok=True)
    _run([*target.assemble, "-o", "ir.o", str(asm.resolve())], timeout=300, cwd=work)
    _run([tool, "-nostdlib", "-static", "-o", str(exe.resolve()), "ir.o"], timeout=300, cwd=work)


def compile_with(compiler: Stage, target: Target, name: str, out: Path, *, timeout: int = 1800) -> Stage:
    """ir.cl compiled by `compiler` (its --asm text), then linked."""
    asm = out / f"{name}.s"
    exe = out / name
    start = time.monotonic()
    cmd = [*target.emulator, str(compiler.exe), str(SOURCE), "--lib", str(LIB), "--target", target.name, "--asm"]
    _run(cmd, timeout=timeout, stdout=asm)
    link(target, asm, exe)
    return Stage(name, asm, exe, time.monotonic() - start)


def same(a: Path, b: Path) -> bool:
    return a.read_bytes() == b.read_bytes()


def compare(target: Target, s2: Stage, s3: Stage, where: Path) -> str:
    """Stage 2 and stage 3, their text then their executable: the line of the report."""
    if s2.asm is None or s3.asm is None or not same(s2.asm, s3.asm):
        raise FixpointError(f"{target.name} : {s2.name}.s et {s3.name}.s diffèrent ({where})")
    if not same(s2.exe, s3.exe):
        raise FixpointError(f"{target.name} : {s2.name} et {s3.name} diffèrent, pas leur texte ({where})")
    return f"{target.name} : point fixe, {s2.name} = {s3.name} ({digest(s2.exe)})"


def fixpoint(target: Target, out: Path, *, given: Path | None = None) -> list[str]:
    """Stage 1 (or `given`, a stage 1 built already), 2, 3; the lines of a report. Raises
    FixpointError if stage 2 and 3 differ, or if stage 2 is not `cpu-lang asm`'s text."""
    out.mkdir(parents=True, exist_ok=True)
    s1 = Stage("stage1", None, given, 0.0) if given is not None else stage1(target, out)
    s2 = compile_with(s1, target, "stage2", out)
    s3 = compile_with(s2, target, "stage3", out)
    lines = [f"{s.name} : {s.seconds:.0f} s, {digest(s.exe)[:16]}" for s in (s1, s2, s3)]
    lines.append(compare(target, s2, s3, out))
    assert s2.asm is not None
    if not same(python_asm(target, out), s2.asm):
        raise FixpointError(f"{target.name} : stage2.s n'est pas l'assembleur de cpu-lang asm ({out})")
    lines.append(f"{target.name} : stage2.s = cpu-lang asm bootstrap/ir.cl (le compilateur Python)")
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--target", choices=sorted(TARGETS), default="x86_64")
    ap.add_argument("--out", type=Path, required=True, help="dossier des étapes (stage1, stage2.s, stage2, ...)")
    ap.add_argument("--stage1", type=Path, help="l'étape 1 déjà bâtie (cpu-lang build bootstrap/ir.cl)")
    args = ap.parse_args(argv)
    given = args.stage1.resolve() if args.stage1 is not None else None
    try:
        lines = fixpoint(TARGETS[args.target], args.out.resolve(), given=given)
    except FixpointError as e:
        print(f"erreur : {e}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
