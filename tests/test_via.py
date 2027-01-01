"""`--via ir` (#260): the tools take the program from its IR text, read back by irload; what they
say is what they say on the program sema gives, the analyses the format leaves out recomputed
from the source (irload.ANALYSES)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import advise, cli, codegen, irload
from cpu_lang.cli import app
from cpu_lang.uarch import UARCHS

runner = CliRunner()
TARGETS = ("x86_64", "aarch64")


def _both(args: list[str]) -> tuple[str, str]:
    direct = runner.invoke(app, [*args, "--via", "python"])
    via = runner.invoke(app, [*args, "--via", "ir"])
    assert direct.exit_code == via.exit_code, (direct.output, via.output)
    return direct.output, via.output


@pytest.mark.parametrize("target", TARGETS)
def test_check_says_the_same(examples: Path, target: str) -> None:
    """raw (the pointer report), folded and sites are not in the IR: recomputed, not lost."""
    direct, via = _both(["check", str(examples / "parallel_slices.cl"), "--target", target])
    assert direct == via
    assert "pointeurs" in direct or "vérifications" in direct or "pliés" in direct


@pytest.mark.parametrize("target", TARGETS)
def test_asm_and_sim_say_the_same(examples: Path, target: str) -> None:
    for tool in ("asm", "sim"):
        direct, via = _both([tool, str(examples / "parallel_slices.cl"), "--target", target])
        assert direct == via, tool
    assert "vérifications" in direct  # sites, read by the simulator's report


@pytest.mark.parametrize("target", TARGETS)
def test_the_debug_lines_are_the_same(examples: Path, target: str) -> None:
    """DWARF (build --debug) reads source, spans and segments: the same text from the IR."""
    path = (examples / "parallel_slices.cl").resolve()
    cwd = Path.cwd()
    os.chdir(path.parent)
    try:
        program, _ = cli._load(path, None, target)
    finally:
        os.chdir(cwd)
    back = irload.through(program, path.parent)
    assert back is not program
    for f, g in zip(back.functions, program.functions, strict=True):
        assert all(getattr(f, name) == getattr(g, name) for name in irload.ANALYSES), f.name
    debug = str(path)
    assert codegen.generate(back, path.name, debug=debug) == codegen.generate(program, path.name, debug=debug)


def test_advise_says_the_same(tmp_path: Path) -> None:
    path = tmp_path / "void.cl"
    path.write_text(
        "fn store(p: ptr<u64>, x: u64) {\n    p[0] = x\n}\n\n"
        "fn thrice(p: ptr<u64>, x: u64) {\n    if (x == 0) {\n        store(p, 7)\n        return\n    }\n"
        "    store(p, x * 3)\n}\n"
    )
    gc = UARCHS["golden_cove"]

    def said(via: bool) -> list[tuple[str, object, object, object]]:
        found = advise.evaluate(path, gc, kinds={"tail"}, via=via)
        return sorted((a.rewrite.title, a.before, a.after, a.ok) for a in found)

    direct = said(False)
    assert direct and said(True) == direct
