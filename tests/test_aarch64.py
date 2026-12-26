"""aarch64 (step 2 of the ARM plan): the portable core of the language, run under qemu-aarch64."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, fuzz, parser, sema, testing
from cpu_lang.ir import IrInstr, Program, RegOp
from cpu_lang.target import AARCH64, TARGETS, X86_64, TargetError, select
from cpu_lang.uarch import NEOVERSE_N2

needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)

SOURCE = """fn sq(n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += i * i
        i += 1
    }
    return s
}

fn big(a: u64, b: u64) -> u64 {
    var r: u64 = (a ^ 12830916999535695148) % (b | 1)
    if (r > 100 && a != 0 || b == 7) {
        r = r >> 3
    } else {
        r = 0
    }
    return r
}

test "aarch64" {
    assert(sq(10) == 285)
    assert(big(5, 7) == ((5 ^ 12830916999535695148) % 7) >> 3)
}"""


def _asm(source: str) -> str:
    program, diags = sema.analyze(parser.parse(source), target=AARCH64)
    assert not diags, diags
    return codegen.generate(program, "a.cl")


def test_aarch64_instruction_selection() -> None:
    text = _asm(SOURCE)
    assert "x29" not in text  # no call: variables in x7, x6..., no frame
    assert "mov x7, xzr" in text  # zero: the zero register
    assert "add x6, x6, #1" in text  # the constant in the instruction
    assert "b.lo .Lsq_loop" in text  # unsigned <: cmp then b.lo, flags only from cmp
    assert "movk x9, #45584, lsl #48" in text  # a 64-bit constant, 16 bits at a time
    assert "msub x7, x16, x10, x9" in text  # remainder: a - (a / b) * b
    assert "\n    ret" in text


def test_aarch64_refuses_256_bit_vectors() -> None:
    """NEON has 128 bits: f32x8 (a ymm on x86) is refused, f32x4 / f64x2 are offered."""
    _, diags = sema.analyze(parser.parse("fn f(x: f32x8) -> f32x8 {\n    return x\n}\n"), target=AARCH64)
    assert any("f32x8 fait 256 bits, un registre NEON en a 128" in d.message for d in diags)


def test_neon_instruction_selection() -> None:
    """examples/vec128.cl: lanes named in the operands, fmla for c + a * b, a q load whose
    index needs an add (scaled by 16 or not at all), the constant of a[i + 4] in the
    displacement, the horizontal sum in two faddp."""
    path = Path(__file__).parent.parent / "examples" / "vec128.cl"
    program, diags = sema.analyze(parser.parse(path.read_text(), base=path.parent), target=AARCH64)
    assert not diags, diags
    text = codegen.generate(program, "vec128.cl")
    assert "fmla v31.4s, v16.4s, v17.4s" in text
    assert "add x9, x0, x8, lsl #2" in text and "ldr q16, [x9]" in text
    assert "ldr q17, [x9, #16]" in text
    assert "faddp v0.4s, v31.4s, v31.4s" in text and "faddp s0, v0.2s" in text
    assert re.search(r"dup v31\.4s, v\d+\.s\[0\]", text) and "fmaxnmv s0, v31.4s" in text and "movi v31.2d, #0" in text


ACROSS_CALLS = """fn noisy(k: f32) -> f32 {
    var v: f32x4 = splat(k)               // in v31, v30... like the caller's vectors
    var w: f32x4 = v * v
    var s: f32 = hsum(w)
    return s
}

fn keep(a: ptr<f32>, n: u64) -> f32 {
    var acc: f32x4 = 0
    var extra: f32 = 0
    var i: u64 = 0
    while (i < n) {
        acc = acc + a[i]
        extra = extra + noisy(2.0)        // the vectors wait in the frame meanwhile
        i += 4
    }
    var s: f32 = hsum(acc)
    return s + extra
}

global A: [f32; 16]

test "un vecteur traverse un appel" {
    var k: u64 = 0
    while (k < 16) {
        A[k] = f32(k)
        k += 1
    }
    assert(keep(&A[0], 16) == 184.0)      // 0 + 1 + ... + 15 = 120, et 4 appels de 16
}
"""


def test_a_vector_lives_across_a_call_in_the_frame() -> None:
    """v16-v31 are not preserved by a call (v8-v15 in their lower half only): each vector waits
    in 16 bytes of the frame (str q / ldr q around the bl)."""
    program, diags = sema.analyze(parser.parse(ACROSS_CALLS), target=AARCH64)
    assert not diags, diags
    text = codegen.generate(program, "a.cl")
    keep = text[text.index("keep:") :]
    assert "str q31, [x29, #" in keep and "ldr q31, [x29, #" in keep


@needs_qemu
def test_a_vector_across_calls_runs_under_qemu(tmp_path: Path) -> None:
    path = tmp_path / "a.cl"
    path.write_text(ACROSS_CALLS)
    for target in ("aarch64", "x86_64"):
        outcomes, diags, _ = testing.run(path, target=target)
        assert not diags and outcomes and all(o.ok for o in outcomes), (target, outcomes)


def test_a_file_for_x86_is_not_compiled_for_aarch64() -> None:
    with pytest.raises(TargetError, match="écrit pour x86_64"):
        select("x86_64", "aarch64")
    assert select(None, "aarch64") is AARCH64


@needs_qemu
def test_aarch64_tests_run_under_qemu(tmp_path: Path) -> None:
    path = tmp_path / "a.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not diags
    assert [o.ok for o in outcomes] == [True]


@needs_qemu
@pytest.mark.parametrize("seed", [1, 2, 3, 13, 64, 293])
def test_aarch64_fuzz(seed: int) -> None:
    case = fuzz.run_case(seed, "aarch64")
    assert not case.failures and not case.errors, (case.failures, case.errors)


PORTABLE = r"""struct P { x: f32, y: f32, id: u32 }

global hits: u64 = 0
global scale: f64 = 0.5
const T: [i16; 4] = [-3, 7, -11, 300]
global F: [f32; 4] align 16

fn wrap8(a: u8, b: u8) -> u8 {
    return a + b                         // modulo 256
}

fn neg32(x: i32) -> i64 {
    var y: i32 = x * 3
    return i64(y)
}

fn sum16() -> i64 {
    var s: i64 = 0
    var i: u64 = 0
    while (i < 4) {
        s += T[i]
        i += 1
    }
    return s
}

fn norm(p: ptr<P>, n: u64) -> f32 {
    var s: f32 = 0.0
    var i: u64 = 0
    while (i < n) {
        s += p[i].x * p[i].x + p[i].y * p[i].y
        i += 1
    }
    return s
}

fn mean(a: ptr<i32>, n: u64) -> f64 {
    var s: i64 = 0
    var i: u64 = 0
    do {
        s += a[i]
        hits += 1
        i += 1
    } while (i < n)
    return f64(s) / f64(n) * scale
}

fn twice(x: u64) -> u64 {
    return x * 2
}

fn apply(f: fn(u64) -> u64, x: u64) -> u64 {
    return f(x)
}

fn local() -> u64 {
    var buf: [u32; 8]
    var i: u64 = 0
    while (i < 8) {
        buf[i] = u32(i * i)
        i += 1
    }
    return u64(buf[3]) + u64(buf[7]) + i
}

fn first(a: ptr<f32> align 16, n: u64) -> f32 {
    return a[n]
}

fn ids(p: ptr<P>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += u64(p[0].id)
        p += 1                               // 12 octets plus loin
        i += 1
    }
    return s
}

test "portable" {
    assert(wrap8(200, 100) == 44)
    assert(neg32(-5) == -15)
    assert(neg32(1000000000) == -1294967296)
    assert(sum16() == 293)
    var ps: [P; 2]
    ps[0].x = 3.0
    ps[0].y = 4.0
    ps[1].x = 1.0
    ps[1].y = 2.0
    ps[0].id = 4
    ps[1].id = 9
    assert(norm(ps, 2) == 30.0)
    assert(ids(ps, 2) == 13)
    var v: [i32; 4]
    v[0] = -4
    v[1] = 10
    v[2] = 6
    v[3] = 0
    assert(mean(v, 4) == 1.5)
    assert(hits == 4)
    assert(apply(&twice, 21) == 42)
    assert(local() == 66)
    F[1] = 2.5
    assert(first(F, 1) == 2.5)
}
"""


@needs_qemu
@pytest.mark.parametrize("target", [None, "aarch64"])
def test_the_same_program_on_both_targets(tmp_path: Path, target: str | None) -> None:
    """Narrow integers (wrapping, extension), f32 / f64, struct fields, globals, a const array,
    a local array, an indirect call, `align`: the same tests pass on x86-64 and on aarch64."""
    if target is None and shutil.which("cc") is None:
        pytest.skip("cc absent")
    path = tmp_path / "portable.cl"
    path.write_text(PORTABLE)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level.name == "ERROR"]
    assert [(o.ok, o.detail) for o in outcomes] == [(True, "")]


@needs_qemu
def test_hello_on_aarch64(tmp_path: Path) -> None:
    """main, the libc (puts, printf with a double in d0), strings in .rodata (adrp + :lo12:)."""
    from typer.testing import CliRunner

    from cpu_lang.cli import app

    exe = tmp_path / "hello"
    examples = Path(__file__).parent.parent / "examples"
    result = CliRunner().invoke(app, ["build", str(examples / "hello.cl"), "--target", "aarch64", "-o", str(exe)])
    assert result.exit_code == 0, result.output
    out = subprocess.run([*AARCH64.runner, str(exe)], capture_output=True, text=True, check=True).stdout
    assert out == "bonjour, processeur\nsomme des 10 premiers entiers : 45, moyenne 4.50\n"


@needs_qemu
def test_neon_on_aarch64() -> None:
    """examples/vec128.cl: f32x4 and f64x2 computed by NEON, the same results as on x86."""
    path = Path(__file__).parent.parent / "examples" / "vec128.cl"
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not [d for d in diags if d.level.name == "ERROR"]
    assert all(o.ok for o in outcomes) and outcomes


@needs_qemu
def test_the_bytecode_vm_on_aarch64() -> None:
    """examples/vm.cl: a match on the opcode (a jump table in .rodata, br), on both targets."""
    path = Path(__file__).parent.parent / "examples" / "vm.cl"
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not [d for d in diags if d.level.name == "ERROR"]
    assert all(o.ok for o in outcomes) and outcomes


def test_a_uarch_line_leaves_the_instruction_set_open() -> None:
    module = parser.parse("uarch golden_cove\n\nfn f() -> u64 {\n    return 1\n}\n")
    assert module.uarch == "golden_cove" and module.target is None
    program, _ = sema.analyze(module, target=AARCH64)
    assert program.target == "aarch64"


def test_a_register_variable_is_x86() -> None:
    _, diags = sema.analyze(parser.parse("fn f(p: rdi) -> u64 {\n    return p\n}\n"), target=AARCH64)
    assert any("nomme un registre x86" in d.message for d in diags)


def _loops(nodes: list) -> list:  # type: ignore[type-arg]
    from cpu_lang.ir import IrLoop

    out = []
    for n in nodes:
        if isinstance(n, IrLoop):
            out += [n, *_loops(n.body)]
    return out


@pytest.mark.parametrize(
    "example", ["cores.cl", "data.cl", "structs.cl", "types.cl", "vm.cl", "vec128.cl", "alias.cl", "overflow.cl"]
)
def test_the_interpreter_follows_both_targets_alike(example: str) -> None:
    """The simulator's interpreter on the aarch64 code: per loop, the same iterations, the same
    memory accesses (count) and the same branch outcomes as on the x86 code."""
    from cpu_lang.sim.interp import execute

    path = Path(__file__).parent.parent / "examples" / example
    module = parser.parse(path.read_text(), base=path.parent)
    runs = []
    for target in (X86_64, AARCH64):
        program, _ = sema.analyze(parser.parse(path.read_text(), base=path.parent), target=target)
        runs.append({
            (fn.name, k): (r.iterations, len(r.accesses), [b[2] for b in r.branches])
            for fn in program.functions
            for k, loop in enumerate(_loops(fn.body))
            if fn.data or fn.contents
            for r in [execute(fn, loop, dict(fn.data), 64)]
        })  # fmt: skip
    assert module.functions
    assert runs[0] == runs[1]
    assert runs[0]


def _program(example: str, target: str) -> Program:
    path = Path(__file__).parent.parent / "examples" / example
    program, _ = sema.analyze(parser.parse(path.read_text(), base=path.parent), target=TARGETS[target])
    return program


@pytest.mark.parametrize("example", ["cores.cl", "structs.cl", "data.cl", "vec128.cl", "alias.cl", "search.cl"])
def test_the_contracts_hold_on_the_neoverse_n2(example: str) -> None:
    """The simulator on aarch64 code and the N2 model: the examples' @expect (false sharing,
    useful bytes, store forwarding, cycles) hold there too."""
    from cpu_lang.sim.analysis import analyze_loop

    program = _program(example, "aarch64")
    reports = [analyze_loop(fn, loop, NEOVERSE_N2, program=program) for fn in program.functions
               for loop in fn.loops() if fn.module is None]  # fmt: skip
    assert reports
    assert [(r.function, e.expect.metric) for r in reports for e in r.expects if not e.ok] == []
    assert all(li.modeled for r in reports for li in r.body)


def _measured_not_llvm(r: object) -> bool:
    text, uops = getattr(r, "text", ""), getattr(r, "mca_uops", 0)
    indexed = text.startswith(("ldr", "str")) and not text.split()[1].startswith("q") and ", x" in text.split("[")[-1]
    return text.startswith(("fdiv", "fmov x")) or (indexed and getattr(r, "ours_uops", 0) == uops - 1)


@pytest.mark.skipif(shutil.which("llvm-mca") is None, reason="llvm-mca absent")
def test_the_n2_costs_are_llvms() -> None:
    """Latency and uop count of each instruction: as llvm-mca -mcpu=neoverse-n2 gives them
    (fdiv aside: LLVM counts its 10 cycles on V0 as 10 micro-ops, we as one uop holding V0)."""
    from cpu_lang import mca
    from cpu_lang.sim.lower import lower_body

    checked = 0
    for example in ("structs.cl", "types.cl", "data.cl", "vm.cl", "vec128.cl", "search.cl"):
        for fn in _program(example, "aarch64").functions:
            for loop in fn.loops():
                result = mca.compare(loop, lower_body(loop.instrs(), NEOVERSE_N2), NEOVERSE_N2)
                # fdiv: see the docstring; fmov x <- d: Arm's guide, measured (neoverse_n2.py); a
                # general register at [base, index]: no integer uop for the index (lower_a64.py)
                assert [r.text for r in result.disagreements if not _measured_not_llvm(r)] == []
                checked += len(result.instrs)
    assert checked > 50


def test_fmla_forwards_its_accumulator_late() -> None:
    """examples/vec128.cl, dot: a chain of fmla on one accumulator. LLVM gives 4 cycles per
    fmla; the N2 forwards the accumulator from one to the next in 2 (Arm's guide; measured
    2.07 on the CI's runner): 2 cycles per iteration, in the pipeline and in the bound."""
    from cpu_lang.sim.analysis import analyze_loop

    program = _program("vec128.cl", "aarch64")
    fn = next(f for f in program.functions if f.name == "dot")
    report = analyze_loop(fn, fn.loops()[0], NEOVERSE_N2, program=program)
    assert report.cycles_per_iter == pytest.approx(2.0, abs=0.05)
    assert report.bottleneck.kind == "dépendances"


def test_a_file_for_x86_simulated_on_aarch64_gets_the_n2(tmp_path: Path) -> None:
    """vm.cl names golden_cove; compiled for aarch64 it runs on the N2. Naming an x86 core
    with --target aarch64 is an error."""
    from typer.testing import CliRunner

    from cpu_lang.cli import app

    vm = str(Path(__file__).parent.parent / "examples" / "vm.cl")
    ok = CliRunner().invoke(app, ["sim", vm, "--target", "aarch64", "-t", "0", "-f", "run_goto"])
    assert ok.exit_code == 0, ok.output
    assert "Neoverse N2" in ok.output
    bad = CliRunner().invoke(app, ["sim", vm, "--target", "aarch64", "--uarch", "golden_cove"])
    assert bad.exit_code == 2
    assert "exécute du x86_64" in bad.output


def test_vectorize_searches_with_neon() -> None:
    """examples/search.cl: @vectorize on aarch64, 128 bits per test. cmeq / fcmge (operands
    swapped for <=, then mvn: a NaN exits, as on x86), shrn to put the mask in 64 bits, fmov to
    a general register, rbit + clz for the first exit lane."""
    text = codegen.generate(_program("search.cl", "aarch64"), "search.cl")
    for line in (
        "cmeq v30.16b, v30.16b, v31.16b",  # str_find: 16 bytes
        "shrn v30.8b, v30.8h, #4",
        "fcmge v30.4s, v31.4s, v30.4s",  # first_above: x >= a[i], then the others
        "mvn v30.16b, v30.16b",
        "shrn v30.4h, v30.4s, #16",
        "dup v31.4s, w",  # first_other: an i32 from a general register
        "ldr q30, [x8, x7]",  # bytes: the index unscaled, no add
    ):
        assert line in text, line
    for line in ("fmov x", "rbit x", "clz x"):
        assert line in text, line


def test_the_interpreter_follows_a_neon_search() -> None:
    """ramp(0, 1): 8001 is the first above 8000, in the vector 2000 (elements 8000..8003); and a
    byte found in the third vector of 16."""
    from cpu_lang.sim.interp import execute

    program = _program("search.cl", "aarch64")
    fn = next(f for f in program.functions if f.name == "first_above")
    assert execute(fn, fn.loops()[0], dict(fn.data), 10_000).iterations == 2001
    source = """@data(n = 4096, s = ramp(0, 1), c = 37)
fn find(s: ptr<u8>, n: u64, c: u8) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && s[i] != c) {
        i += 1
    }
    return i
}
"""
    program, _ = sema.analyze(parser.parse(source), target=AARCH64)
    fn = program.functions[0]
    assert execute(fn, fn.loops()[0], dict(fn.data), 10_000).iterations == 3


@needs_qemu
def test_neon_searches_run_under_qemu() -> None:
    outcomes, diags, _ = testing.run(Path(__file__).parent.parent / "examples" / "search.cl", target="aarch64")
    assert not diags
    assert outcomes and all(o.ok for o in outcomes)


def test_the_interpreter_reads_floats_from_a_described_buffer() -> None:
    """ldr s16 from a(ramp(0, 1)): 8001.0, not the bits of the integer 8001 (a denormal, always <= x)."""
    from cpu_lang.sim.interp import execute

    source = """@data(n = 16384, x = 8000, a = ramp(0, 1))
fn first_above(a: ptr<f32>, n: u64, x: f32) -> u64 {
    var i: u64 = 0
    while (i < n && a[i] <= x) {
        i += 1
    }
    return i
}
"""
    for target, count in ((AARCH64, 8001), (X86_64, 8001)):
        program, _ = sema.analyze(parser.parse(source), target=target)
        fn = program.functions[0]
        assert execute(fn, fn.loops()[0], dict(fn.data), 100_000).iterations == count, target.name


def test_a_large_frame_takes_two_instructions() -> None:
    """add and sub hold 12 bits, shifted by 12 or not: 8 KiB and a few bytes are two of them."""
    text = _asm(
        "fn f(i: u64) -> u64 {\n    var t: [u64; 600]\n    var u: [u64; 600]\n"
        "    t[i] = i\n    u[i] = i\n    var r: u64 = t[i] + u[i]\n    return r\n}\n"
    )
    for imm in re.findall(r"^ +(?:add|sub) [^/\n]*#(\d+)", text, re.MULTILINE):
        assert int(imm) < 4096 or int(imm) % 4096 == 0, imm
    assert re.search(r"^ +sub sp, sp, #8192", text, re.MULTILINE)


def test_a_prefetch_and_a_byte_table() -> None:
    text = _asm(
        "fn f(p: ptr<u8>, m: ptr<u8>) {\n    prfm pldl1keep, [p]\n    var t: u8x16 = m[0]\n    var v: u8x16 = p[0]\n"
        "    tbl v, v, t\n    p[0] = v\n}\n"
    )
    assert re.search(r"prfm pldl1keep, \[x\d+\]", text)
    assert re.search(r"tbl v\d+\.16b, \{v\d+\.16b\}, v\d+\.16b", text)


BY = [1, 2, 3, 5, 6, 7, 8, 10, 11, 25, 100, 128, 641, 1000, 10000, 65535, 65536, 1000000007, 2**31, 2**32 - 1]
BY += [2**32, 10**18, 2**63, 2**63 + 1, 2**64 - 1, 7 * 2**40 + 3]
OF = [0, 1, 6, 7, 99, 255, 9999, 65535, 2**31, 2**32 - 1, 2**32, 12345678901234567, 2**63, 2**64 - 2, 2**64 - 1]


@needs_qemu
def test_no_udiv_by_a_constant(tmp_path: Path) -> None:
    """umulh (or a 64-bit product of 32-bit numbers), lsr for a power of two: the values of Python,
    the result in a register of its own or in the dividend's (#412)."""
    source, calls = "", []
    for k, d in enumerate(BY):
        for bits in (8, 16, 32, 64):
            if d >= 2**bits:
                continue
            t, f = f"u{bits}", f"d{k}_{bits}"
            source += f"fn {f}(x: {t}, want: {t}, rest: {t}) -> u64 {{\n    var q: {t} = x / {d}\n"
            source += f"    var r: {t} = x % {d}\n    if (q != want || r != rest) {{\n        return 0\n    }}\n"
            source += f"    var y: {t} = x\n    y = y % {d}\n    x = x / {d}\n"
            source += "    if (x != want || y != rest) {\n        return 0\n    }\n    return 1\n}\n"
            calls += [f"    ok = {f}({x}, {x // d}, {x % d})\n    assert(ok == 1)\n" for x in OF if x < 2**bits]
    for k in range(0, len(calls), 60):
        source += f'test "{k}" {{\n    var ok: u64\n{"".join(calls[k : k + 60])}}}\n'
    path = tmp_path / "by.cl"
    path.write_text(source)
    program, diags = sema.analyze(parser.parse(source), target=TARGETS["aarch64"])
    assert not diags
    assert not [i for f in program.functions for i in f.code()[0] if i.mnemonic in {"udiv", "sdiv"}]
    outcomes, _, _ = testing.run(path, target="aarch64")
    assert outcomes
    assert all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]


KEPT_ACROSS_CALL = """struct S {
    a: u64
    b: u64
}

fn g(x: u64) -> u64 {
    return x + 1
}

fn f(p: ptr<S>, k: u64) {
    p[k].b = 0 - (p[k].b + (g(p[k].a) >> 3) * p[k].a)
}

test "kept" {
    var buf: [u64; 4]
    buf[2] = 10
    buf[3] = 5
    f(ptr<S>(u64(&buf[0])), 1)
    assert(buf[3] == 0 - 15)
}
"""


def test_an_address_kept_by_the_arguments_is_forgotten_after_the_call() -> None:
    """#792: p[k].a computed as an argument keeps p + k*16 in x9; the call may write x9, so p[k].b
    after it computes its address again instead of reading [x9, #8]."""
    program, diags = sema.analyze(parser.parse(KEPT_ACROSS_CALL), target=AARCH64)
    assert not diags, diags
    body = next(f for f in program.functions if f.name == "f").body
    instrs = [i for i in body if isinstance(i, IrInstr)]
    after = instrs[[i.mnemonic for i in instrs].index("bl") + 1 :]
    first = next(
        i for i in after if RegOp("x9") in i.operands or any(getattr(o, "base", None) == "x9" for o in i.operands)
    )
    assert first.operands[0] == RegOp("x9") and first.mnemonic != "str", first.source  # written before it is read


@needs_qemu
def test_an_address_kept_across_a_call_runs_under_qemu(tmp_path: Path) -> None:
    path = tmp_path / "a.cl"
    path.write_text(KEPT_ACROSS_CALL)
    for target in ("aarch64", "x86_64"):
        outcomes, diags, _ = testing.run(path, target=target)
        assert not diags and outcomes and all(o.ok for o in outcomes), (target, outcomes)


FAR_FIELD = (
    "struct W {\n"
    + "".join(f"    f{i}: u64\n" for i in range(4200))
    + """}

fn put(s: ptr<W>, g: u64) {
    s[g].f4100 = 5
    s[g].f4099 = s[g].f1 + s[g].f4100
}

test "far" {
    var buf: [u64; 4200]
    buf[1] = 7
    put(ptr<W>(u64(&buf[0])), 0)
    assert(buf[4100] == 5)
    assert(buf[4099] == 12)
}
"""
)


def test_a_field_past_32_kib_gets_its_address_in_a_register() -> None:
    """#794: ldr holds 4095 accesses (32760 bytes for 8); f4100 is at 32800, so the address goes in
    a register of its own (add #32768, add #32) and the access is [x11]."""
    text = _asm(FAR_FIELD)
    put = text[text.index("put:") :]
    assert "#32768" in put and "#32800]" not in put, put[:600]


@needs_qemu
def test_a_field_past_32_kib_runs_under_qemu(tmp_path: Path) -> None:
    path = tmp_path / "a.cl"
    path.write_text(FAR_FIELD)
    for target in ("aarch64", "x86_64"):
        outcomes, diags, _ = testing.run(path, target=target)
        assert not diags and outcomes and all(o.ok for o in outcomes), (target, outcomes)
