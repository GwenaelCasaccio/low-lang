"""irload (#260): the IR text read back, the inverse of irdump. The Python tools are to take the
program from this text (Python's or the self-hosted compiler's) instead of from parser + sema."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from cpu_lang import cli, irdump, irload
from cpu_lang.ir import (
    BranchInfo,
    ImmOp,
    IrFunction,
    IrInstr,
    IrLabel,
    IrLoop,
    IrNode,
    JumpTable,
    LabelOp,
    MemOp,
    Program,
    RegOp,
)
from cpu_lang.syntax import BranchProfile, Expect, Global

ROOT = Path(__file__).parent.parent
TARGETS = ("x86_64", "aarch64")
# the bootstrap's own test files: every construction the IR has, small
SOURCES = sorted((ROOT / "tests" / "data" / "bootstrap" / "ir").glob("*.cl"))


def same(a: Program, b: Program) -> None:
    """Every field irdump writes is equal (a list stays a list, a tuple a tuple), and the module of a
    global too (left out of Global's ==)."""
    assert [f.name for f in a.functions] == [f.name for f in b.functions]
    for f, g in zip(a.functions, b.functions, strict=True):
        for name in irdump.FUNCTION_FIELDS:
            x, y = getattr(f, name), getattr(g, name)
            assert x == y and type(x) is type(y), (f.name, name)
        assert f.target == g.target
    assert a.globals == b.globals
    assert [g.module for g in a.globals] == [g.module for g in b.globals]
    assert (a.externs, a.target) == (b.externs, b.target)


def test_the_values_read_back() -> None:
    """Floats (written between quotes), bools, None, dicts, nested objects, named fields."""
    expect = Expect("cycles_per_iter", "<=", 1.25, 4)
    branch = BranchInfo(BranchProfile(taken=0.9), jumps_when_true=True)
    body: list[IrNode] = [
        IrLabel(".La"),
        IrLoop(
            ".Ll",
            [
                IrInstr("add", (RegOp("rax"), MemOp("rdi", "rcx", 8, -16, "qword")), 4, "s += p[i]"),
                IrInstr("jb", (LabelOp(".Ll"),), 4, "i < n", branch=branch),
            ],
            (expect,),
            4,
            role="principale",
        ),
        IrInstr("call", (LabelOp("puts", extern=True),), 5, 'puts("a\\"b\\n")', atomic=True),
        IrInstr("jmp", (RegOp("rax"),), 6, "match", table=JumpTable(".LT0", (".L1", ".L2"), "rax")),
        IrInstr("ret", (ImmOp(-1),), 7, "ret"),
    ]
    f = IrFunction("f", body, 2, params={"p": "rdi", "n": "rsi"}, ret="u64", cold=[(".Lc", ".Ld")], module="std.mem")
    f.target = "aarch64"
    g = Global("G", "f64", 2, (1.5, 2), const=False, line=1, module="m")
    program = Program([f], [g], ["puts"], "aarch64")
    text = irdump.dump(program)
    assert text.startswith("cpu-lang-ir 1\n")
    back = irload.load(text)
    same(back, program)
    assert irdump.dump(back) == text


def test_the_version_is_checked() -> None:
    text = irdump.dump(Program([IrFunction("f", [], 1)]))
    with pytest.raises(irload.IrFormatError, match="ligne 1 : « cpu-lang-ir 1 » attendu"):
        irload.load(text.removeprefix(irdump.HEADER))
    with pytest.raises(irload.IrFormatError, match="version 2 inconnue"):
        irload.load(text.replace("cpu-lang-ir 1", "cpu-lang-ir 2"))


@pytest.mark.parametrize(
    ("line", "why"),
    [
        ('(Nope "f")', "classe inconnue Nope"),
        ('(IrFunction "f" 1 body=[] "x")', "un champ sans nom après un champ nommé"),
        ('(IrFunction "f" 1 body=[] body=[])', "champ body donné deux fois"),
        ('(IrFunction "f" 1 [] [] params=[] body=[])', "champ params inconnu ou donné deux fois"),
        ('(IrFunction "f" 1 body=[] names=[])', "champ names inconnu"),
        ('(IrFunction "f" "1" body=[])', "'1' pour un <class 'int'>"),
        ('(IrFunction "f" 1 body=[] cold=[1])', "pour un tuple"),
        ('(IrFunction "f" 1 body=[]', "« ) » attendu en fin de ligne"),
        ('(IrFunction "f" 1 body=[)', "valeur attendue"),
        ('(IrFunction "f" 1 body=[]) x', "texte après la valeur"),
        ("target=yes", "valeur inconnue 'yes'"),
        ("names=[]", "ligne inconnue"),
    ],
)
def test_a_bad_line_says_where(line: str, why: str) -> None:
    with pytest.raises(irload.IrFormatError, match=f"ligne 2.*{re.escape(why)}"):
        irload.load(f"{irdump.HEADER}{line}\n")


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("source", SOURCES, ids=lambda p: p.stem)
def test_the_corpus_reads_back(source: Path, target: str) -> None:
    """load(dump(p)) == p on what Python compiles; the whole corpus is read back by the oracle
    (bootstrap_oracle: every IR text, both targets)."""
    cwd = Path.cwd()
    os.chdir(source.parent)  # imports are read from the file's directory
    try:
        program, _ = cli._load(source, None, target)
    finally:
        os.chdir(cwd)
    text = irdump.dump(program)
    back = irload.load(text)
    same(back, program)
    assert irdump.dump(back) == text
