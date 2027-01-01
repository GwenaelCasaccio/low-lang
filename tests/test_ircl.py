"""ir.cl as the Python tools call it (cpu_lang/ircl.py, #261): its binary kept in the cache by the
hash of its sources, the lines it writes read back as diagnostics, and a source compiled through it
into the Program that irload reads from its IR, the same as Python's."""

from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import elfas, ircl, irdump, parser, sema
from cpu_lang.ir import Level
from cpu_lang.target import select

needs_ircl = pytest.mark.skipif(not ircl.ready(), reason="ir.cl ni donné (CPU_LANG_IR_CL) ni dans le cache")


def test_the_key_covers_ir_cl_and_what_it_imports() -> None:
    """The sources: ir.cl, the bootstrap modules it imports (parser.cl, ctjit.cl, elf.cl...) and the std."""
    names = {p.relative_to(elfas.ROOT).as_posix() for p in ircl.sources()}
    assert {"bootstrap/ir.cl", "bootstrap/parser.cl", "bootstrap/ctjit.cl", "bootstrap/elf.cl"} <= names
    assert any(n.startswith("src/cpu_lang/lib/std/") for n in names)
    assert len(ircl.key()) == 16


def test_the_lines_of_ir_cl_are_diagnostics(tmp_path: Path) -> None:
    """FILE:L[:C]: erreur|avertissement: message, wrapped at 80 columns like the console of the CLI;
    another file than the compiled one (an import) is kept in `file`."""
    path = tmp_path / "t.cl"
    text = (
        f"{path}:3: avertissement: x est lu avant\n"
        "d'être écrit\n"
        f"{path}:7:1: erreur: 'T': f(3) : se termine sans return\n"
        "/lib/std/mem.cl:12: avertissement: rien\n"
        "ir : une forme pas encore portée\n"
    )
    got = ircl.diagnostics(text, path)
    assert [(d.level, d.line, d.file) for d in got] == [
        (Level.WARNING, 3, None),
        (Level.ERROR, 7, None),
        (Level.WARNING, 12, "/lib/std/mem.cl"),
    ]
    assert got[0].message == "x est lu avant d'être écrit"
    assert got[2].message == "rien ir : une forme pas encore portée"


SOURCE = """fn twice(x: u64) -> u64 {
    return x + x
}
fn main() -> i32 {
    var s: u64 = 0
    for (var i: u64 = 0; i < 10; i += 1) {
        s += twice(i)
    }
    return i32(s)
}
"""


@needs_ircl
def test_a_source_through_ir_cl_is_python_s_program(tmp_path: Path) -> None:
    """The Program read back from ir.cl's IR dumps as Python's own."""
    before = ircl.TALLY.lowered
    program, diags = ircl.compile_source(SOURCE)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    want, _ = sema.analyze(parser.parse(SOURCE))
    assert irdump.dump(program, tmp_path) == irdump.dump(want, tmp_path)
    assert ircl.TALLY.lowered == before + 1


@needs_ircl
def test_what_ir_cl_refuses_is_an_error() -> None:
    """A form ir.cl does not lower yet (exit code 3): an empty program and its refusal, counted."""
    before = ircl.TALLY.refused
    source = "@opt(if_convert)\nfn f(a: u64, b: u64) -> u64 {\n    var r: u64 = a\n"
    source += "    if (b > a) {\n        r = b\n    }\n    return r\n}\n"
    program, diags = ircl.compile_source(source)
    assert program.functions == []
    assert [d.level for d in diags] == [Level.ERROR]
    assert diags[0].message.startswith("ir.cl : ")
    assert ircl.TALLY.refused == before + 1


@needs_ircl
def test_the_target_line_of_the_source_chooses(tmp_path: Path) -> None:
    """No target given: `target aarch64` in the source is the target, as for Python."""
    source = "target aarch64\n" + SOURCE
    program, diags = ircl.compile_source(source)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert program.target == "aarch64"
    module = parser.parse(source)
    want, _ = sema.analyze(module, target=select(module.target, None))
    assert irdump.dump(program, tmp_path) == irdump.dump(want, tmp_path)
