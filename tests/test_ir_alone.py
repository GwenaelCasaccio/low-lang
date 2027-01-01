"""The IR read back is enough (#260, #922): in a process that has only its text, with the front end
refused at import, irload then codegen give the assembly of the direct path, with --debug too (DWARF
reads the live ranges of the text, version 8).

What is refused grows with #260's last steps: the parser everywhere (nothing compiles here), sema and
exprs on x86-64 (the types in valuetypes, the sizes in sizes); sema on aarch64 (5c, aarch64.py lowers
and emits) comes next. The tools that work on the IR (codegen, dwarf, the simulator, bench, values,
the harness) import no part of the compiler."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from cpu_lang import cli, codegen, irdump

ROOT = Path(__file__).parent.parent
REFUSED = {"x86_64": ("cpu_lang.parser", "cpu_lang.sema", "cpu_lang.exprs"), "aarch64": ("cpu_lang.parser",)}
COMPILER = ("cpu_lang.parser", "cpu_lang.sema", "cpu_lang.exprs")
TOOLS = ("codegen", "dwarf", "bench", "benchrun", "values", "harness", "irload", "sizes", "valuetypes")

# in a fresh process: the modules of REFUSED raise on import; the IR text read back, then emitted
ALONE = """
import importlib.abc, sys
from pathlib import Path

refused = set(sys.argv[3].split())

class Refuse(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name in refused:
            raise ImportError(f"{name} : refusé, l'IR relu doit suffire")
        return None

sys.meta_path.insert(0, Refuse())
from cpu_lang import codegen, irload
source = Path(sys.argv[2])
program = irload.load(Path(sys.argv[1]).read_text(), source.parent)
debug = str(source) if sys.argv[4] == "1" else None
sys.stdout.write(codegen.generate(program, source.name, debug=debug))
"""

LAID_OUT = """\
struct Inner {
    a: u8
    b: u32
}

struct Outer {
    tag: u16
    inner: Inner
    cells: [u64; 3]
    name: slice<u8>
    next: ptr<Outer>
}

union Shape {
    Circle: f64
    Box: Inner
    Empty
}

global ONE: [Outer; 1]
global MANY: [Inner; 5]
global SHAPES: [Shape; 2]
tls var mine: [Inner; 2]

fn weigh(o: ptr<Outer>, k: u64) -> u64 {
    mine[k & 1].b = u32(k)
    return u64(o[0].inner.b) + u64(MANY[k % 5].a) + o[0].cells[k % 3] + u64(mine[0].b) + ONE[0].cells[0]
}
"""


def _direct(path: Path, target: str, debug: bool) -> tuple[str, str]:
    """The IR text and the assembly of the direct path (with DWARF when `debug`)."""
    cwd = Path.cwd()
    os.chdir(path.parent)
    try:
        program, _ = cli._load(path, None, target, False)
    finally:
        os.chdir(cwd)
    dwarf = str(path) if debug else None
    return irdump.dump(program, path.parent), codegen.generate(program, path.name, debug=dwarf)


def _alone(text: str, path: Path, target: str, where: Path, debug: bool) -> str:
    ir_text = where / f"{path.stem}.{target}.ir"
    ir_text.write_text(text)
    done = subprocess.run(
        [sys.executable, "-c", ALONE, str(ir_text), str(path), " ".join(REFUSED[target]), str(int(debug))],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.mark.parametrize("debug", [False, True])
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_structs_unions_and_tls_need_no_compiler(tmp_path: Path, target: str, debug: bool) -> None:
    path = (tmp_path / "laid_out.cl").resolve()
    path.write_text(LAID_OUT)
    text, want = _direct(path, target, debug)
    assert 'structs=[(Layout "Inner" 8 4 [["a" "u8" 0] ["b" "u32" 4]])' in text
    if target == "x86_64":
        assert ' spans=[["o" [0 ' in text and ' segments=[["o" [[0 ' in text
    assert _alone(text, path, target, tmp_path, debug) == want


@pytest.mark.parametrize("debug", [False, True])
def test_a_program_with_struct_tables(tmp_path: Path, debug: bool) -> None:
    """luavm: `global TABS: [Tab; TABLES]`, where the IR read back alone failed (KeyError: 'Tab')."""
    path = (ROOT / "examples" / "luavm.cl").resolve()
    text, want = _direct(path, "x86_64", debug)
    assert _alone(text, path, "x86_64", tmp_path, debug) == want


def test_the_tools_import_no_compiler() -> None:
    """codegen, dwarf, every module of the simulator, bench, values and the harness: none of them
    imports the parser, sema or exprs (the harness compiles its engine, importing them then)."""
    sim = sorted(p.stem for p in (ROOT / "src" / "cpu_lang" / "sim").glob("*.py") if p.stem != "__init__")
    names = [f"cpu_lang.{m}" for m in TOOLS] + [f"cpu_lang.sim.{m}" for m in sim]
    code = (
        "import importlib, sys\n"
        f"for name in {names!r}:\n"
        "    importlib.import_module(name)\n"
        f"print(sorted(m for m in {COMPILER!r} if m in sys.modules))\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert done.stdout == "[]\n"
