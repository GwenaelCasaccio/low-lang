"""ir.cl as the Python tools call it (cpu_lang/ircl.py, #261): its binary kept in the cache by the
hash of its sources, the lines it writes read back as diagnostics, and a source compiled through it
into the Program that irload reads from its IR, the same as Python's."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from cpu_lang import elfas, ircl, irdump, parser, sema
from cpu_lang.cli import app
from cpu_lang.ir import Level
from cpu_lang.target import TARGETS, select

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


REFUSED = "@opt(try(require(cycles_per_iter)))\nfn f(a: u64, b: u64) -> u64 {\n    var r: u64 = a\n"
REFUSED += "    if (b > a) {\n        r = b\n    }\n    return r\n}\n"


@needs_ircl
def test_what_ir_cl_refuses_is_an_error() -> None:
    """A form ir.cl does not lower yet (exit code 3): an empty program and its refusal, counted."""
    before = ircl.TALLY.refused
    program, diags = ircl.compile_source(REFUSED)
    assert program.functions == []
    assert [d.level for d in diags] == [Level.ERROR]
    assert diags[0].message.startswith("ir.cl : ")
    assert ircl.TALLY.refused == before + 1
    assert sum(n for k, n in ircl.TALLY.reasons.items() if k.startswith("refusé : ")) >= 1


def test_a_reason_is_a_cause_without_its_file_names_or_numbers() -> None:
    """The counts of the tests-ircl job group the refusals by cause (#261)."""
    assert ircl.reason("/tmp/x/.ircl-ab12.cl:14: erreur: 'y' inconnu") == "erreur: X inconnu"
    assert ircl.reason("ir : le champ `pos` de 3 octets") == "ir : le champ X de N octets"
    assert ircl.reason("ir : @opt (pas encore)") == "ir : @opt (pas encore)"
    assert ircl.reason("ir : une struct n'est pas 'S' ici") == "ir : une struct n'est pas X ici"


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


def _cli(*args: str) -> Result:
    return CliRunner().invoke(app, list(args))


@needs_ircl
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("command", ["asm", "ir"])
def test_the_cli_through_ir_cl_writes_python_s_text(tmp_path: Path, command: str, target: str) -> None:
    """asm and ir --compiler ircl: ir.cl's own text, byte for byte the one of Python, no note."""
    path = tmp_path / "f.cl"
    path.write_text(SOURCE)
    want = _cli(command, str(path), "--target", target, "--compiler", "python")
    got = _cli(command, str(path), "--target", target, "--compiler", "ircl")
    assert want.exit_code == got.exit_code == 0, got.output
    assert got.output == want.output


@needs_ircl
def test_a_parse_error_through_ir_cl_keeps_its_code(tmp_path: Path) -> None:
    """A pass's ParseError (nulls.check) through ir.cl: code 2, as Python's CLI (#1030), not 1."""
    path = tmp_path / "f.cl"
    path.write_text("fn f(p: ?ptr<u64>) -> u64 {\n    return p[0]\n}\n")
    want = _cli("asm", str(path), "--compiler", "python")
    got = _cli("asm", str(path), "--compiler", "ircl")
    assert want.exit_code == got.exit_code == 2, got.output


@needs_ircl
def test_what_ir_cl_refuses_is_compiled_by_python_and_told(tmp_path: Path) -> None:
    """A form ir.cl does not lower yet: Python's assembly, after a note that says why."""
    path = tmp_path / "f.cl"
    path.write_text(REFUSED)
    want = _cli("asm", str(path), "--compiler", "python")
    got = _cli("asm", str(path), "--compiler", "ircl")
    assert got.exit_code == 0, got.output
    note, _, rest = got.output.partition("\n")
    assert note.startswith("note: compilé par Python (ir.cl : ")
    assert " ".join(got.output.split()).endswith(" ".join(want.output.split()))
    assert rest.startswith("# generated by cpu-lang")


PROOFS = Path(__file__).parent / "data" / "bootstrap" / "proof"


def _timeless(text: str) -> str:
    """The proofs of --validate without their times (measured, not the same twice) nor the console's
    wrapping (which their digits move)."""
    return " ".join(re.sub(r"\(\d+\s+ms\)", "", text).split())


@needs_ircl
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_validate_through_ir_cl_writes_python_s_proofs(target: str) -> None:
    """asm --validate --compiler ircl: ir.cl proves the passes, the same verdicts and text as
    optproof.py (the times aside), and the same assembly; no note (#931)."""
    path = PROOFS / "validate.cl"
    want = _cli("asm", str(path), "--validate", "--target", target, "--compiler", "python")
    got = _cli("asm", str(path), "--validate", "--target", target, "--compiler", "ircl")
    assert want.exit_code == got.exit_code == 0, got.output
    assert "note:" not in got.output
    assert "✔ " in got.output
    assert _timeless(got.output) == _timeless(want.output)


@needs_ircl
def test_a_proof_ir_cl_stops_on_is_python_s_for_the_whole_file() -> None:
    """A pass ir.cl does not follow (an extern's result, quoted by Python): the whole file is
    compiled and proved by Python, after the note; never a mix of the two."""
    path = PROOFS / "stops.cl"
    want = _cli("asm", str(path), "--validate", "--compiler", "python")
    got = _cli("asm", str(path), "--validate", "--compiler", "ircl")
    assert got.exit_code == want.exit_code == 0, got.output
    note, _, rest = got.output.partition("\n")
    assert note.startswith("note: compilé par Python (ir.cl : ")
    assert _timeless(rest) == _timeless(want.output)


CHECKED = """const N: u64 = 4
fn sum(a: ptr<u64>, n: u64) -> u64 {
    comptime K = 2
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += a[i] * K
    }
    return s + N
}
@overflow(wrap)
fn hash(x: u64) -> u64 {
    return x * 31 + 7
}
"""


@needs_ircl
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_overflow_check_of_the_whole_file_is_python_s(tmp_path: Path, target: str) -> None:
    """--overflow-check: every function of the file in overflow(check) from its start, after its
    comptime constants; @overflow(wrap) still wraps. The same IR as Python's."""
    path = tmp_path / "f.cl"
    path.write_text(CHECKED)
    done = ircl.compile_file(path, target, "--overflow-check")
    assert done.code == 0, done.diags
    module = parser.parse(CHECKED, overflow_check=True)
    want, _ = sema.analyze(module, target=select(None, target))
    assert done.ir == irdump.dump(want, tmp_path)


@needs_ircl
def test_a_bounds_check_is_refused_by_ir_cl(tmp_path: Path) -> None:
    """--bounds-check: bounds(check) from the start of each function, which ir.cl does not lower
    yet: refused, never another program."""
    path = tmp_path / "f.cl"
    path.write_text(CHECKED)
    done = ircl.compile_file(path, None, "--bounds-check")
    assert done.code == ircl.REFUSED, done.diags


@needs_ircl
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_asm_overflow_check_through_ir_cl_is_python_s(tmp_path: Path, target: str) -> None:
    path = tmp_path / "f.cl"
    path.write_text(CHECKED)
    want = _cli("asm", str(path), "--overflow-check", "--target", target, "--compiler", "python")
    got = _cli("asm", str(path), "--overflow-check", "--target", target, "--compiler", "ircl")
    assert want.exit_code == got.exit_code == 0, got.output
    assert "note:" not in got.output
    assert got.output == want.output


def test_the_front_tree_is_python_s(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ir --front --compiler ircl: Python's tree after a note; ir.cl --front is the oracle's alone
    until it gives Python's tree on every file (it is never run, so no ir.cl is needed)."""
    path = tmp_path / "f.cl"
    path.write_text(SOURCE)
    monkeypatch.setattr(ircl, "run", None)
    monkeypatch.setattr(ircl, "compile_file", None)
    want = _cli("ir", str(path), "--front", "--compiler", "python")
    got = _cli("ir", str(path), "--front", "--compiler", "ircl")
    assert want.exit_code == got.exit_code == 0, got.output
    note, _, rest = got.output.partition("\n")
    assert note == "note: compilé par Python (ir.cl : --front, pour l'oracle seulement)"
    assert rest == want.output


@needs_ircl
def test_an_object_built_through_ir_cl_is_python_s(tmp_path: Path) -> None:
    """build --obj: the same object file (its assembly is ir.cl's, the same as codegen's)."""
    path = tmp_path / "f.cl"
    path.write_text(SOURCE)
    objects = []
    for compiler in ("python", "ircl"):
        out = tmp_path / f"{compiler}.o"
        got = _cli("build", str(path), "--obj", "-o", str(out), "--compiler", compiler)
        assert got.exit_code == 0, got.output
        assert "note:" not in got.output
        objects.append(out.read_bytes())
    assert objects[0] == objects[1]


def test_an_unknown_compiler_is_a_usage_error(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text(SOURCE)
    got = _cli("asm", str(path), "--compiler", "gcc")
    assert got.exit_code == 2
    assert "compilateur inconnu 'gcc'" in got.output


@needs_ircl
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_an_executable_without_libc_through_ir_cl_is_python_s(tmp_path: Path, target: str) -> None:
    """build without --obj, no extern fn: the @entry _start of nolibc.py, written by the CLI and read
    by ir.cl after the rest (--entry), gives the same executable as Python's."""
    if shutil.which(TARGETS[target].compiler) is None:
        pytest.skip(f"{TARGETS[target].compiler} absent")
    path = tmp_path / "f.cl"
    path.write_text(SOURCE)
    made = []
    for compiler in ("python", "ircl"):
        out = tmp_path / compiler
        got = _cli("build", str(path), "-o", str(out), "--target", target, "--compiler", compiler)
        assert got.exit_code == 0, got.output
        assert "note:" not in got.output
        assert "_start ajouté" in " ".join(got.output.split())
        made.append(out.read_bytes())
    assert made[0] == made[1]
    if target == elfas.host().name:
        assert subprocess.run([str(tmp_path / "ircl")], check=False).returncode == 90
