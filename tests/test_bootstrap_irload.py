"""The IR read back in cpu-lang (bootstrap/irload.cl, #947): the text of `cpu-lang ir`, read into the
arena (irread.cl, the classes of irschema.cl) and written again (irwrite.cl), byte for byte; what
Python refuses is refused. The whole corpus, ir.cl itself and the fuzz programs are the oracle's
(`python -m cpu_lang.bootstrap_oracle irload --set irload`)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import bootstrap_oracle, irdump, irload, irschema
from cpu_lang.cli import app
from cpu_lang.target import AARCH64, X86_64

ROOT = Path(__file__).parent.parent
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)
TARGETS = ["x86_64", pytest.param("aarch64", marks=needs_qemu)]
# a few programs whose IR has every kind of value: floats (@expect), dicts, tuples, ranges (aarch64
# frame_arrays), the syntax tree of @opt (applied=), globals, structs=, externs=
FILES = [
    ROOT / "examples" / "cat.cl",
    ROOT / "examples" / "alias.cl",
    ROOT / "tests" / "data" / "bootstrap" / "ir" / "opt_motion.cl",
    ROOT / "examples" / "alloc_vs_malloc.cl",
    ROOT / "src" / "cpu_lang" / "lib" / "std" / "json.cl",
]


def test_the_schema_is_up_to_date() -> None:
    """bootstrap/irschema.cl is what `python -m cpu_lang.irschema --write` writes from ir.py and
    syntax.py (until #263: then it is the source of truth)."""
    assert (ROOT / "bootstrap" / "irschema.cl").read_text() == irschema.schema()


def _build(tmp_path: Path, target: str) -> list[str]:
    exe = tmp_path / "irload"
    res = CliRunner().invoke(app, ["build", str(ROOT / "bootstrap" / "irload.cl"), "-o", str(exe), "--target", target])
    assert res.exit_code == 0, res.output
    return [*(AARCH64 if target == "aarch64" else X86_64).runner, str(exe)]


def _ir(path: Path, target: str) -> str:
    res = CliRunner().invoke(app, ["ir", str(path), "--target", target])
    assert res.exit_code == 0, res.output
    return res.stdout


def _irload(runner: list[str], tmp_path: Path, text: str) -> subprocess.CompletedProcess[str]:
    f = tmp_path / "prog.ir"
    f.write_text(text)
    return subprocess.run([*runner, str(f)], capture_output=True, text=True, check=False, timeout=120)


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
def test_the_ir_comes_back_byte_for_byte(tmp_path: Path, target: str) -> None:
    runner = _build(tmp_path, target)
    for path in FILES:
        for t in ("x86_64", "aarch64"):
            text = _ir(path, t)
            got = _irload(runner, tmp_path, text)
            assert got.returncode == 0, (path.name, t, got.stderr)
            assert got.stdout == text, (path.name, t)


_CSE = '(Applied "f" 3 "cse" 1 "rien" [])'
_LICM = '(Applied "f" 4 "licm" 1 "x" [] proof="prouvée")'

# written differently from irdump, read as Python reads it: the text irdump writes from it
SAME_AS_PYTHON = {
    "an old version": ('cpu-lang-ir 1\ntarget="x86_64"\n', 'cpu-lang-ir 9\ntarget="x86_64"\n'),
    "a field at its default, written": (
        'cpu-lang-ir 9\n(Global "g" "u64" nil [] 0 3 nil tls=0 sharing="x")\ntarget="x86_64"\n',
        'cpu-lang-ir 9\n(Global "g" "u64" nil [] 0 3 sharing="x")\ntarget="x86_64"\n',
    ),
    "a float written otherwise": (
        'cpu-lang-ir 9\n(Global "g" "f64" 3 ["1e5" "-0.0" 2] 1 3)\ntarget="x86_64"\n',
        'cpu-lang-ir 9\n(Global "g" "f64" 3 ["100000.0" "-0.0" 2] 1 3)\ntarget="x86_64"\n',
    ),
    "a dict with a key twice": (
        'cpu-lang-ir 9\n(IrFunction "f" 1 [["a" "rdi"] ["b" "rsi"] ["a" "rdx"]] body=[])\ntarget="x86_64"\n',
        'cpu-lang-ir 9\n(IrFunction "f" 1 [["a" "rdx"] ["b" "rsi"]] body=[])\ntarget="x86_64"\n',
    ),
    "the times of the passes (--validate), before applied=": (
        f'cpu-lang-ir 9\nseconds=["0" "1.5e-5"]\napplied=[{_CSE} {_LICM}]\ntarget="x86_64"\n',
        f'cpu-lang-ir 9\napplied=[{_CSE} {_LICM}]\nseconds=["0.0" "1.5e-05"]\ntarget="x86_64"\n',
    ),
    "lines out of order, the last target kept": (
        'cpu-lang-ir 9\ntarget="aarch64"\n(Global "g" "u64" nil [] 0 3)\n(IrFunction "f" 1 body=[])\ntarget="x86_64"\n',
        'cpu-lang-ir 9\n(IrFunction "f" 1 body=[])\n(Global "g" "u64" nil [] 0 3)\ntarget="x86_64"\n',
    ),
}


@needs_cc
def test_a_text_is_read_as_python_reads_it(tmp_path: Path) -> None:
    runner = _build(tmp_path, "x86_64")
    for why, (text, want) in SAME_AS_PYTHON.items():
        assert irdump.dump(irload.load(text)) == want, why
        got = _irload(runner, tmp_path, text)
        assert (got.returncode, got.stdout) == (0, want), (why, got.stderr)


# refused by Python (IrFormatError, or a value its type refuses): refused, code 2
REFUSED = {
    "no header": '(IrFunction "f" 1 body=[])\n',
    "an unknown version": 'cpu-lang-ir 10\ntarget="x86_64"\n',
    "seconds= in version 8": 'cpu-lang-ir 8\napplied=[(Applied "f" 4 "licm" 1 "x" [] proof="p")]\nseconds=["0.5"]\n',
    "seconds= for another number of passes": f'cpu-lang-ir 9\napplied=[{_LICM}]\nseconds=["0.5" "0.25"]\n',
    "an unknown line": "cpu-lang-ir 9\nfoo=1\n",
    "an unknown class": "cpu-lang-ir 9\n(Nope 1)\n",
    "a field twice": 'cpu-lang-ir 9\n(Global "g" "u64" nil [] 0 3 tls=1 tls=0)\n',
    "a positional field after a named one": 'cpu-lang-ir 9\n(Global "g" kind="u64" nil [] 0 3)\n',
    "a string without its end": 'cpu-lang-ir 9\n(Global "g)\n',
    "an unknown escape": 'cpu-lang-ir 9\n(Global "g\\t" "u64" nil [] 0 3)\n',
    "a required field missing": 'cpu-lang-ir 9\n(Global "g" "u64" nil [] 0)\n',
    "a bool of 2": 'cpu-lang-ir 9\n(Global "g" "u64" nil [] 2 3)\n',
    "a str for an int": 'cpu-lang-ir 9\n(Global "g" "u64" nil [] 0 "3")\n',
    "text after the value": 'cpu-lang-ir 9\n(Global "g" "u64" nil [] 0 3) x\n',
    "a tuple of another length": 'cpu-lang-ir 9\n(IrFunction "f" 1 body=[] unsafe_blocks=[[1 2 3]])\n',
    "a field of version 6 in version 5": 'cpu-lang-ir 5\n(IrFunction "f" 1 body=[] allocated=[["x" "rax"]])\n',
    "structs= in version 6": 'cpu-lang-ir 6\nstructs=[(Layout "S" 8 8)]\n',
    "an expression where a global is expected": 'cpu-lang-ir 9\n(Name "x")\n',
    "a version written otherwise": 'cpu-lang-ir 08\ntarget="x86_64"\n',
    "an enum value unknown": 'cpu-lang-ir 9\n(Diagnostic "x" 1 "m")\n',
    "a list for an enum": 'cpu-lang-ir 9\n(Diagnostic [1] 1 "m")\n',
    "a diagnostic for a function": 'cpu-lang-ir 9\n(Diagnostic "erreur" 1 "m")\n',
    "two fields missing, in the order of __init__": 'cpu-lang-ir 9\n(IrFunction "f")\n',
    "nil for an int": 'cpu-lang-ir 9\n(Global "g" "u64" nil [] 0 nil)\n',
    "a text no float reads": 'cpu-lang-ir 9\n(Global "g" "f64" 1 ["a"] 0 3)\n',
    "a list for an int or a float": 'cpu-lang-ir 9\n(Global "g" "f64" 1 [[1]] 0 3)\n',
    "an object of another class": 'cpu-lang-ir 9\n(Global (Name "x") "u64" nil [] 0 3)\n',
    "an object in a list for a bool": 'cpu-lang-ir 9\n(Global "g" "u64" nil [] [(Name "x" k=1)] 3)\n',
    "a range of one value": 'cpu-lang-ir 9\n(IrFunction "f" 1 body=[] frame_arrays=[[1]])\n',
    "a dict without pairs": 'cpu-lang-ir 9\n(IrFunction "f" 1 body=[] params=[1])\n',
    "an int for a class": 'cpu-lang-ir 9\n(IrFunction "f" 1 body=[] stack=1)\n',
    "an int for a list": 'cpu-lang-ir 9\n(IrFunction "f" 1 body=[] cold=1)\n',
    "an int for an alias of classes": 'cpu-lang-ir 9\n(IrFunction "f" 1 body=[1])\n',
    "a pair of one value": 'cpu-lang-ir 9\n(IrFunction "f" 1 body=[] spans=[["a" [1]]])\n',
    "a quote in a text": 'cpu-lang-ir 9\n(Global "g" "u64" nil [] 0 "it\'s")\n',
    "an escape of a letter beyond ASCII": 'cpu-lang-ir 9\n(Global "g\\é" "u64" nil [] 0 3)\n',
    "a column after a letter beyond ASCII": 'cpu-lang-ir 9\n(Global "é" "u64" nil [] 0 3) x\n',
    "a value expected, the text beyond ASCII": 'cpu-lang-ir 9\n(Global "g" "u64" nil [] 0 [«é»])\n',
    "a word unknown": 'cpu-lang-ir 9\n(Global "g" "u64" nil [] 0 0x3)\n',
    "an empty line": 'cpu-lang-ir 9\n\ntarget="x86_64"\n',
}


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
def test_what_python_refuses_is_refused_with_its_message(tmp_path: Path, target: str) -> None:
    """Code 2 and the message of IrFormatError (or of the ValueError, TypeError), byte for byte."""
    runner = _build(tmp_path, target)
    for why, text in REFUSED.items():
        with pytest.raises((ValueError, TypeError, KeyError)) as e:
            irload.load(text)
        got = _irload(runner, tmp_path, text)
        assert (got.returncode, got.stderr, got.stdout) == (2, f"irload : {e.value}\n", ""), why


@needs_cc
def test_the_altered_texts_give_python_s_messages(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The oracle's altered texts (`--set irerrors`): what Python gives, or a refusal (code 3)."""
    runner = _build(tmp_path, "x86_64")
    assert bootstrap_oracle.main([" ".join(runner), "--set", "irerrors", "--count", "60", "--jobs", "4"]) == 0
    assert "0 différent(s) sur 60 comparés" in capsys.readouterr().out
