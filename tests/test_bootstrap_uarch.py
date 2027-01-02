"""The microarchitecture models in cpu-lang (#947): bootstrap/uarchtab.cl is generated from the Uarch
objects of src/cpu_lang/uarch, and bootstrap/uarchdump.cl writes them as `python -m cpu_lang.uarchdump`
does, byte for byte, on both targets; with --variants, the uops.info measurements read by std.json
(bootstrap/uarchjson.cl) from the data directory next to --lib, as costs.load reads them; with --costs,
the Cost the lowering charges for each instruction of an IR text (bootstrap/uacost.cl, with the
semantics and the registers of the generated bootstrap/isatab.cl), as `uarchdump --costs`."""

from __future__ import annotations

import dataclasses
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import isa, isatab, uarchdump, uarchtab
from cpu_lang.cli import app
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GOLDEN_COVE

ROOT = Path(__file__).parent.parent
LIB = ROOT / "src" / "cpu_lang" / "lib"
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)
TARGETS = ["x86_64", pytest.param("aarch64", marks=needs_qemu)]


def test_the_tables_are_up_to_date() -> None:
    """bootstrap/uarchtab.cl is what `python -m cpu_lang.uarchtab --write` writes (until #263: then
    it is the source of truth)."""
    assert (ROOT / "bootstrap" / "uarchtab.cl").read_text() == uarchtab.table()


def test_the_isa_tables_are_up_to_date() -> None:
    """bootstrap/isatab.cl is what `python -m cpu_lang.isatab --write` writes (until #263)."""
    assert (ROOT / "bootstrap" / "isatab.cl").read_text() == isatab.table()


def test_the_isa_generator_refuses_what_isa_cl_cannot_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="arité"):
        isatab._sem("x", isa.Semantics(arity=(1, 2)))
    with pytest.raises(ValueError, match="sans espace"):
        isatab._sem("x", isa.Semantics(arity=(1,), implicit_reads=("a b",)))
    monkeypatch.setattr(isatab, "FLAGS", isatab.FLAGS[:-1])
    with pytest.raises(ValueError, match="champs"):
        isatab.table()


COSTS = """\
fn f(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += a[i] * 3
    }
    return s
}
"""


def test_the_costs_are_the_lowerings(tmp_path: Path) -> None:
    src = tmp_path / "f.cl"
    src.write_text(COSTS)
    res = CliRunner().invoke(app, ["ir", str(src)])
    assert res.exit_code == 0, res.output
    text = uarchdump.costs_of(res.stdout)
    assert text.startswith('cpu-lang-uarch-costs 1\n(IrFunction "f")\n0 ')
    assert " golden_cove ports=[" in text and " gracemont ports=[" in text
    assert 'source="uops.info"' in text and "neoverse_n2" not in text
    res = CliRunner().invoke(app, ["ir", str(src), "--target", "aarch64"])
    assert res.exit_code == 0, res.output
    text = uarchdump.costs_of(res.stdout)
    assert " neoverse_n2 memory\n" in text and " neoverse_n2 ports=[" in text and "golden_cove" not in text


def test_the_dump_has_every_field() -> None:
    text = uarchdump.dump()
    assert text.startswith('cpu-lang-uarch 1\n(Uarch golden_cove)\nkey="golden_cove"\n')
    assert "load_ports={2 3 10}\n" in text
    assert "cas_retry=0.05\n" in text
    assert 'costs["add:ri"].ports=#0\n' in text
    assert 'port_classes["alu"]=#4\n' in text
    assert text.endswith('defaults["x86_64"]="golden_cove"\n')
    for f in dataclasses.fields(GOLDEN_COVE):
        assert f"\n{f.name}=" in text or f"\n{f.name}." in text, f.name


def test_the_variants_dump_keeps_the_json_order() -> None:
    text = uarchdump.variants()
    assert text.startswith('cpu-lang-uarch-variants 1\n(Variants golden_cove "adl-p.json")\ninfo=#6\n')
    assert '(Variants gracemont "adl-e.json")\n' in text
    assert "neoverse_n2" not in text
    assert 'instructions["adc"][0].latency[0]["from"]=1\n' in text


def test_a_value_the_generator_cannot_write_is_refused() -> None:
    with pytest.raises(ValueError, match="float"):
        uarchtab._scalar(float, 3, "x")
    with pytest.raises(ValueError, match="port"):
        uarchtab._mask(frozenset({64}))
    with pytest.raises(ValueError, match="contrôle"):
        uarchdump.quoted("a\nb")


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
def test_the_dump_comes_out_byte_for_byte(tmp_path: Path, target: str) -> None:
    exe = tmp_path / "uarchdump"
    src = ROOT / "bootstrap" / "uarchdump.cl"
    res = CliRunner().invoke(app, ["build", str(src), "-o", str(exe), "--target", target])
    assert res.exit_code == 0, res.output
    runner = (AARCH64 if target == "aarch64" else X86_64).runner
    got = subprocess.run([*runner, str(exe)], capture_output=True, text=True, check=False, timeout=120)
    assert got.returncode == 0, got.stderr
    assert got.stdout == uarchdump.dump()
    variants = [*runner, str(exe), "--variants", "--lib", str(LIB)]
    got = subprocess.run(variants, capture_output=True, text=True, check=False, timeout=120)
    assert got.returncode == 0, got.stderr
    assert got.stdout == uarchdump.variants()
    # the costs of an IR text (uacost.cl), its target's cores; examples/dot.cl: vector loads, fma
    for name in ("dot.cl", "atomics.cl", "search.cl"):
        res = CliRunner().invoke(app, ["ir", str(ROOT / "examples" / name), "--target", target])
        assert res.exit_code == 0, res.output
        ir = tmp_path / f"{name}.ir"
        ir.write_text(res.stdout)
        got = subprocess.run(
            [*runner, str(exe), "--costs", str(ir), "--lib", str(LIB)],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        assert got.returncode == 0, got.stderr
        assert got.stdout == uarchdump.costs_of(res.stdout), name
    # the data directory missing: said, with its path (code 2)
    lib = tmp_path / "lib"
    lib.mkdir()
    got = subprocess.run([*variants[:-1], str(lib)], capture_output=True, text=True, check=False, timeout=120)
    assert got.returncode == 2
    assert "adl-p.json : fichier absent" in got.stderr
