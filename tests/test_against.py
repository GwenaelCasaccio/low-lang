"""#274: bench --against, each function of a std module against its C equivalent."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import against, bench, parser, sema
from cpu_lang.cli import _load, app
from cpu_lang.ir import Level
from cpu_lang.modules import LIB
from cpu_lang.parser import ParseError
from cpu_lang.syntax import Expect
from cpu_lang.uarch import UARCHS

STD = LIB / "std"


def test_the_reference_is_beside_the_module() -> None:
    assert against.reference_for(STD / "reduce.cl") == STD / "ref" / "reduce.c"


@pytest.mark.parametrize("module", ["reduce", "vec", "str", "mem", "alloc"])
def test_each_c_function_has_its_cpu_lang_twin(module: str) -> None:
    """Every function of ref/<module>.c is one of the module: the same name."""
    program, diags = sema.analyze(parser.parse((STD / f"{module}.cl").read_text(), base=STD))
    assert not [d for d in diags if d.level is Level.ERROR], diags
    mine = {f.name for f in program.functions}
    defined = against.c_functions(against.reference_for(STD / f"{module}.cl"))
    assert defined and defined <= mine, defined - mine


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
@pytest.mark.parametrize("module", ["reduce", "vec", "str", "mem", "alloc"])
def test_the_references_compile(module: str, tmp_path: Path) -> None:
    import subprocess

    ref = against.reference_for(STD / f"{module}.cl")
    for flags in ((), ("-O3", "-ffast-math")):
        done = subprocess.run(["cc", "-O2", *flags, "-Wall", "-Werror", "-c", str(ref), "-o", str(tmp_path / "r.o")],
                              capture_output=True, text=True, check=False)  # fmt: skip
        assert done.returncode == 0, done.stderr


def test_c_functions_finds_definitions_not_declarations(tmp_path: Path) -> None:
    c = tmp_path / "x.c"
    c.write_text(
        "#include <stdint.h>\nuint64_t decl(uint64_t n);\n\nstatic inline float *\nwrapped(float *a,\n"
        "        uint64_t n) {\n    return a;\n}\n\nvoid one(void) { decl(1); }\n"
    )
    assert against.c_functions(c) == {"wrapped", "one"}


def _row(ratio_c: float, fast: float, *contracts: Expect) -> against.Against:
    return against.Against("sum_f32", "Golden Cove", "golden_cove", 100.0, ratio_c, fast, contracts)


def test_the_ratio_is_against_the_better_c() -> None:
    r = _row(400.0, 125.0, Expect("vs_c", "<=", 0.8, 1))
    assert r.ratio == 0.8 and r.ok
    assert not _row(400.0, 120.0, Expect("vs_c", "<=", 0.8, 1)).ok
    assert not _row(400.0, 125.0, Expect("vs_c", "<", 0.8, 1)).ok


def test_contracts_apply_to_their_core() -> None:
    every, mine, other = Expect("vs_c", "<=", 1, 1), Expect("vs_c", "<=", 2, 1, uarch="golden_cove"), Expect(
        "vs_c", "<=", 3, 1, uarch="gracemont")  # fmt: skip
    assert against.contracts_for((every, mine, other), "golden_cove") == (every, mine)


def test_the_doc_keeps_the_other_sections(tmp_path: Path) -> None:
    doc = tmp_path / "d.md"

    def section(module: str, rows: list[against.Against], conditions: str) -> None:
        text = against.markdown(module, "Golden Cove", rows, conditions)
        against.write_section(doc, module, "Golden Cove", text)

    rows = [_row(400.0, 125.0, Expect("vs_c", "<=", 1.05, 1))]
    against.write_section(
        doc, "std.reduce", "Golden Cove", against.markdown("std.reduce", "Golden Cove", rows, "gcc 15")
    )
    section("std.vec", rows, "gcc 15")
    rows2 = [_row(200.0, 50.0)]
    against.write_section(
        doc, "std.reduce", "Golden Cove", against.markdown("std.reduce", "Golden Cove", rows2, "gcc 16")
    )
    text = doc.read_text()
    assert text.startswith("# La std contre C")
    assert text.count("### std.reduce · Golden Cove") == 1 and text.count("### std.vec · Golden Cove") == 1
    assert "| `sum_f32` | 100 | 200 | 50 | 2.00 | — |" in text
    assert "| `sum_f32` | 100 | 400 | 125 | 0.80 | <= 1.05 ✔ |" in text
    assert text.index("std.reduce") < text.index("std.vec")
    assert text.count("gcc 15") == 1 and text.count("gcc 16") == 1


def test_vs_c_is_written_before_fn() -> None:
    src = "@expect(vs_c <= 1.05)\n@data(n = 64)\nfn f(n: u64) -> u64 {\n    return n\n}\n"
    program, diags = sema.analyze(parser.parse(src))
    assert not [d for d in diags if d.level is Level.ERROR], diags
    fn = program.function("f")
    assert fn is not None and [str(e) for e in fn.vs_c] == ["vs_c <= 1.05"]


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("@expect(vs_c >= 1)\nfn f() {\n}\n", "se borne par <= ou <"),
        ("fn f(n: u64) {\n    var i: u64 = 0\n    @expect(vs_c <= 1)\n    while (i < n) {\n        i += 1\n    }\n}\n",
         "il se place avant fn"),
    ],
)  # fmt: skip
def test_vs_c_misplaced(source: str, message: str) -> None:
    try:
        _, diags = sema.analyze(parser.parse(source))
    except ParseError as e:
        assert message in str(e)
        return
    assert any(message in d.message for d in diags), diags


@pytest.mark.skipif(shutil.which("aarch64-linux-gnu-gcc") is None, reason="aarch64-linux-gnu-gcc absent")
def test_the_harness_compiles_for_aarch64(tmp_path: Path) -> None:
    """The counters' header was included on x86 only: nothing was measured on the N2 any more."""
    program, _ = _load(STD / "mem.cl", None, "aarch64")
    fn = program.function("copy_u8")
    assert fn is not None
    bench.build_whole(program, fn, tmp_path)
    bench.build_whole(program, fn, tmp_path, reference=STD / "ref" / "mem.c")


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
def test_a_contract_nobody_measured_fails(tmp_path: Path) -> None:
    """A call too short for the TSC: its vs_c is not checked, which is not a success."""
    (tmp_path / "ref").mkdir()
    (tmp_path / "ref" / "m.c").write_text("unsigned long f(unsigned long n) { return n * (n - 1) / 2; }\n")
    body = "    var s: u64 = 0\n    var i: u64 = 0\n    while (i < n) {\n        s += i\n        i += 1\n    }\n"
    other = body.replace("s += i", "s += 3")
    (tmp_path / "m.cl").write_text(
        f"@data(n = 8)\n@expect(vs_c <= 100)\nfn f(n: u64) -> u64 {{\n{body}    return s\n}}\n"
        f"@data(n = 8)\nfn g(n: u64) -> u64 {{\n{other}    return s\n}}\n"
    )
    result = CliRunner().invoke(app, ["bench", str(tmp_path / "m.cl"), "--against", "--method", "tsc"])
    assert result.exit_code == 1, result.output
    assert "non vérifié" in result.output


def test_a_pointer_used_through_a_copy_has_its_buffer() -> None:
    """`var d: ptr<f32> = ptr<f32>(dst)`: the harness passed a null dst, and the call crashed."""
    program, _ = _load(STD / "mem.cl", None, "x86_64")
    for name, count in (("copy_u8", 2), ("fill_bytes", 1)):
        fn = program.function(name)
        assert fn is not None
        kinds, _, buffers = bench._harness_args(fn)
        assert len(buffers) == count and kinds[0] == 2, (name, kinds)


GLIBC = STD.parents[3] / "bench" / "mem_glibc.cl"


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("function", [f"{op}_{n}" for op in ("copy", "fill", "compare", "find") for n in (16, 256)])
def test_small_blocks_keep_their_simulated_cost(target: str, function: str) -> None:
    """#276: cycles per call of 16 and 256 bytes, on the cores of each target."""
    cores = ["--uarch", "all"] if target == "x86_64" else []
    result = CliRunner().invoke(app, ["sim", str(GLIBC), "-f", function, "--target", target, "-t", "0", *cores])
    assert result.exit_code == 0, result.output
    assert "cycles_per_iter" in result.output


def test_the_glibc_bench_has_a_twin_for_each_function() -> None:
    program, _ = _load(GLIBC, None, "x86_64")
    mine = {f.name for f in program.functions if f.vs_c and f.module is None}
    assert len(mine) == 16 and mine == against.c_functions(against.reference_for(GLIBC))


@pytest.mark.parametrize(
    ("parts", "real"),
    [
        (["0xd49", "0xd49"], None),
        (["0xd84", "0xd84"], "Neoverse V3"),
        (["0xabc"], "cœur Arm 0xabc"),
        ([], None),
    ],
)
def test_another_arm_core_is_recognized(parts: list[str], real: str | None) -> None:
    """A GitHub arm runner is sometimes a Neoverse V3: the N2's contracts are not its own (#391)."""
    cpuinfo = "".join(f"processor\t: {k}\nCPU part\t: {p}\n" for k, p in enumerate(parts))
    assert bench.other_core(UARCHS["neoverse_n2"], cpuinfo) == real
    assert bench.other_core(UARCHS["golden_cove"], cpuinfo) is None


@pytest.mark.parametrize(("real", "code"), [(None, 1), ("Neoverse V3", 0)])
def test_the_contracts_of_another_core_are_not_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: str | None, code: int
) -> None:
    """A ratio of 2 against a contract of 1: refused on the N2, shown under its name on a V3."""
    (tmp_path / "ref").mkdir()
    (tmp_path / "ref" / "m.c").write_text("unsigned long f(unsigned long n) {\n    return n;\n}\n")
    path = tmp_path / "m.cl"
    path.write_text("@data(n = 8)\n@expect(vs_c <= 1)\nfn f(n: u64) -> u64 {\n    return n\n}\n")
    monkeypatch.setattr(bench, "measure_against", lambda *_a, **_k: (200.0, 100.0, 100.0))
    monkeypatch.setattr(bench, "other_core", lambda *_a: real)
    res = CliRunner().invoke(app, ["bench", str(path), "--against", "--target", "aarch64"], env={"COLUMNS": "200"})
    assert res.exit_code == code, res.output
    assert ("Neoverse V3" in res.output) == (real is not None)
