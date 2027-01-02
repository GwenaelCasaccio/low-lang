"""irload (#260): the IR text read back, the inverse of irdump. The Python tools are to take the
program from this text (Python's or the self-hosted compiler's) instead of from parser + sema."""

from __future__ import annotations

import dataclasses
import os
import re
from pathlib import Path

import pytest

from cpu_lang import cli, codegen, irdump, irload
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
    Layout,
    MemOp,
    Program,
    RegOp,
)
from cpu_lang.syntax import Applied, BranchProfile, Distribution, Expect, Global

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
    assert (a.externs, a.target, a.structs) == (b.externs, b.target, b.structs)
    timeless = [[dataclasses.replace(x, seconds=0.0) for x in p.applied] for p in (a, b)]
    assert timeless[0] == timeless[1]  # the time a pass took is left out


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
    # the meta fields (version 2): contracts, the simulator's inputs
    f.vs_c = (Expect("vs_c", "<=", 1.05, 1, uarch="golden_cove"),)
    f.scaled = ("t", (1, 2, 4))
    f.scopes = ((9, Expect("transfers_per_msg", "<=", 0.25, 3, per="n")),)
    f.same_as = "ref"
    f.data = {"n": 64, "mem_ptr.compare": 0}
    f.contents = {"p": Distribution("uniform", (0, 255))}
    f.elems, f.pointees, f.entry_regs = {"p": 4}, {"p": "f32"}, {"p": "x0"}
    f.aligns = {"p": ("x0", 32, 2)}
    # where it comes from (version 3), what the safety checks admit (version 4)
    f.source, f.variables, f.names = "std/mem.cl", [("p", "ptr<f32>", 2, True)], {"p": "rdi"}
    f.unsafe_blocks, f.unsafe, f.trusted, f.borrows = ((3, 5), (7, 7)), True, 'le "bloc" rendu', ("p",)
    # the generators copied in (version 5)
    f.fused = ("for (x in g(n)) : fusionné, aucune frame",)
    # where the allocator put its variables (version 6): a range written [start stop]
    f.allocated = {"p": "x19", "v": "v31.4s", "t": "[x29, #48]"}
    f.frame_arrays = (range(48, 112),)
    f.spans, f.segments = {"p": (0, 9), "t": (2, 5)}, {"p": ((0, 3), (6, 9)), "t": ((2, 5),)}
    g = Global("G", "f64", 2, (1.5, 2), const=False, line=1, module="m")
    applied = (Applied("f", 3, "flatten(it)", True, "it : 2 champ(s)", (), cost=(1.5, 2.0), seconds=0.25),)
    # the structs laid out (version 7), by name
    structs = (Layout("Pair", 16, 8, (("a", "u64", 0), ("b", "f64", 8))), Layout("Unit", 0, 1))
    program = Program([f], [g], ["puts"], "aarch64", applied, structs)
    text = irdump.dump(program)
    assert text.startswith("cpu-lang-ir 9\n")
    assert 'structs=[(Layout "Pair" 16 8 [["a" "u64" 0] ["b" "f64" 8]]) (Layout "Unit" 0 1)]\ntarget=' in text
    assert ' vs_c=[(Expect "vs_c" "<=" "1.05" 1 uarch="golden_cove")] scaled=["t" [1 2 4]]' in text
    assert "seconds" not in text
    assert ' unsafe=1 trusted="le \\"bloc\\" rendu" borrows=["p"] fused=["for (x in g(n))' in text
    assert ' allocated=[["p" "x19"] ["v" "v31.4s"] ["t" "[x29, #48]"]] frame_arrays=[[48 112]]' in text
    assert ' spans=[["p" [0 9]] ["t" [2 5]]] segments=[["p" [[0 3] [6 9]]] ["t" [[2 5]]]])' in text
    back = irload.load(text)
    same(back, program)
    assert irdump.dump(back) == text


def test_the_version_is_checked() -> None:
    text = irdump.dump(Program([IrFunction("f", [], 1)]))
    with pytest.raises(irload.IrFormatError, match="ligne 1 : « cpu-lang-ir N » attendu"):
        irload.load(text.removeprefix(irdump.HEADER))
    with pytest.raises(irload.IrFormatError, match="version 10 inconnue"):
        irload.load(text.replace("cpu-lang-ir 9", "cpu-lang-ir 10"))


def test_the_times_of_the_passes_are_a_line_of_validate_only() -> None:
    """Version 9 (#931): `seconds=[...]`, one value for each pass of `applied=`, written only when a
    pass carries a proof (--validate); without it, the IR has no such line and stays the same text
    on every run. Read back into Applied.seconds."""
    f = IrFunction("f", [IrInstr("ret", (), 2, "ret")], 1)
    plain = (Applied("f", 3, "cse", True, "rien", (), seconds=0.25),)
    text = irdump.dump(Program([f], applied=plain))
    assert "seconds" not in text
    assert irload.load(text).applied[0].seconds == 0.0
    proved = (*plain, Applied("f", 4, "licm", True, "x", (), proof="prouvée", seconds=1.5e-05))
    text = irdump.dump(Program([f], applied=proved))
    assert '\nseconds=["0.25" "1.5e-05"]\n' in text
    assert [a.seconds for a in irload.load(text).applied] == [0.25, 1.5e-05]
    assert irdump.dump(irload.load(text)) == text
    with pytest.raises(irload.IrFormatError, match="version 8 : une ligne de la version 9"):
        irload.load(text.replace("cpu-lang-ir 9", "cpu-lang-ir 8"))
    with pytest.raises(irload.IrFormatError, match="seconds= : 1 durées pour 2 passes"):
        irload.load(text.replace('seconds=["0.25" "1.5e-05"]', 'seconds=["0.25"]'))


def test_older_versions_are_read_without_the_later_fields() -> None:
    """A text of an older version (1 to 8) still reads; a field of a later version in it is refused."""
    f = IrFunction("f", [IrInstr("ret", (), 2, "ret")], 1)
    for old in ("1", "2", "3", "4", "5", "6", "7", "8"):
        text = irdump.dump(Program([f])).replace("cpu-lang-ir 9", f"cpu-lang-ir {old}")
        assert irload.load(text).functions[0].body == f.body
    f.same_as = "ref"
    with pytest.raises(irload.IrFormatError, match="version 1 : des champs de la version 2"):
        irload.load(irdump.dump(Program([f])).replace("cpu-lang-ir 9", "cpu-lang-ir 1"))
    f.same_as, f.names = None, {"x": "rax"}
    with pytest.raises(irload.IrFormatError, match="version 2 : des champs de la version 3"):
        irload.load(irdump.dump(Program([f])).replace("cpu-lang-ir 9", "cpu-lang-ir 2"))
    f.names, f.unsafe_blocks, f.trusted = {}, ((3, 5),), "why"
    with pytest.raises(irload.IrFormatError, match="version 3 : des champs de la version 4"):
        irload.load(irdump.dump(Program([f])).replace("cpu-lang-ir 9", "cpu-lang-ir 3"))
    f.unsafe_blocks, f.trusted, f.fused = (), None, ("for (x in g(n)) : fusionné, aucune frame",)
    with pytest.raises(irload.IrFormatError, match="version 4 : des champs de la version 5"):
        irload.load(irdump.dump(Program([f])).replace("cpu-lang-ir 9", "cpu-lang-ir 4"))
    f.fused, f.frame_arrays = (), (range(16, 80),)
    with pytest.raises(irload.IrFormatError, match="version 5 : des champs de la version 6"):
        irload.load(irdump.dump(Program([f])).replace("cpu-lang-ir 9", "cpu-lang-ir 5"))
    laid = Program([IrFunction("g", [], 1)], structs=(Layout("S", 8, 8, (("x", "u64", 0),)),))
    with pytest.raises(irload.IrFormatError, match="version 6 : une ligne de la version 7"):
        irload.load(irdump.dump(laid).replace("cpu-lang-ir 9", "cpu-lang-ir 6"))
    f.frame_arrays, f.spans = (), {}
    with pytest.raises(irload.IrFormatError, match="version 7 : des champs de la version 8"):
        irload.load(irdump.dump(Program([f])).replace("cpu-lang-ir 9", "cpu-lang-ir 7"))
    f.spans, f.frame_arrays = None, (range(16, 80),)
    with pytest.raises(irload.IrFormatError, match="un range s'écrit"):
        irload.load(irdump.dump(Program([f])).replace("[[16 80]]", "[[16 80 2]]"))


def test_the_meta_fields_are_named() -> None:
    """Even after fields all written, a meta field has its name (ir.cl writes them so)."""
    f = IrFunction("f", [], 1, params={"a": "rdi"}, stack_args={"b": 8}, ret="u64", loop_align=32)
    f.stack_arrays, f.module, f.instance, f.tables, f.cold = 8, "m", "f(T = u8)", [], [("a", "b")]
    f.vs_c = (Expect("vs_c", "<=", 1.1, 1),)
    assert ' vs_c=[(Expect "vs_c"' in irdump.dump(Program([f]))


@pytest.mark.parametrize(
    ("line", "why"),
    [
        ('(Nope "f")', "classe inconnue Nope"),
        ('(IrFunction "f" 1 body=[] "x")', "un champ sans nom après un champ nommé"),
        ('(IrFunction "f" 1 body=[] body=[])', "champ body donné deux fois"),
        ('(IrFunction "f" 1 [] [] params=[] body=[])', "champ params inconnu ou donné deux fois"),
        ('(IrFunction "f" 1 body=[] folded=[])', "champ folded inconnu"),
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
    base = source.parent.resolve()
    text = irdump.dump(program, base)
    assert str(ROOT) not in text  # no path of the machine
    back = irload.load(text, base)
    same(back, program)
    assert irdump.dump(back, base) == text
    # recomputed, not written: the same globals in the same order (the interpreter's layout)
    assert [list(f.globals.items()) for f in back.functions] == [list(f.globals.items()) for f in program.functions]


@pytest.mark.parametrize("target", TARGETS)
def test_source_is_relative_and_read_back(tmp_path: Path, target: str) -> None:
    """`source`: `std/...` from the library, a module from the compiled file's folder (mods/m.cl),
    one reached through a link outside it (../out/o.cl, the path resolved as Python does); read
    back with the folder, each is its file again: what dwarf's file table and the report look up."""
    main, out = tmp_path / "main", tmp_path / "out"
    (main / "mods").mkdir(parents=True)
    out.mkdir()
    (main / "mods" / "m.cl").write_text("fn inside(p: ptr<u64>) -> u64 {\n    return p[0] + 1\n}\n")
    (out / "o.cl").write_text("fn outside(x: u64) -> u64 {\n    return x * 3\n}\n")
    (main / "o.cl").symlink_to(out / "o.cl")
    (main / "f.cl").write_text(
        "import mods.m\nimport o\nimport std.sys\n\n"
        "fn f(p: ptr<u64>) -> u64 {\n    sys_exit_group(0)\n    return inside(p) + outside(p[1])\n}\n"
    )
    program, _ = cli._load(main / "f.cl", None, target)
    text = irdump.dump(program, main)
    sources = dict(re.findall(r'^\(IrFunction "(\w+)".* source="([^"]+)"', text, re.MULTILINE))
    assert sources["inside"] == "mods/m.cl"
    assert sources["outside"] == "../out/o.cl"
    assert sources["sys_exit_group"] == "std/sys.cl"
    assert '(IrFunction "f" ' in text and not re.search(r'^\(IrFunction "f" .* source=', text, re.MULTILINE)
    back = irload.load(text, main)
    for f, g in zip(program.functions, back.functions, strict=True):
        assert (f.source and os.path.realpath(f.source)) == (g.source and os.path.realpath(g.source)), f.name
    assert irdump.dump(back, main) == text
    inside = irload.load(text).function("inside")
    assert inside is not None and inside.source == "mods/m.cl"  # without the folder: as written
    if target == "x86_64":  # DWARF's file table (codegen: `.file`), from the text read back
        debug = str(main / "f.cl")
        files = [x for x in codegen.generate(program, "f.cl", debug=debug).splitlines() if ".file" in x]
        assert files == [x for x in codegen.generate(back, "f.cl", debug=debug).splitlines() if ".file" in x]
        assert any("out/o.cl" in x for x in files)
