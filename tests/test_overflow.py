"""r, o = add_overflow(a, b), sub_overflow, mul_overflow: the result wrapped like `+`, and a bool
read from the flags the operation writes anyway (x86: seto / setc; aarch64: adds + cset)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import IrInstr, IrLoop, Level
from cpu_lang.target import AARCH64, X86_64

from .conftest import EXAMPLES, compile_ok, compile_source

TYPES = {"i32": (32, True), "u32": (32, False), "i64": (64, True), "u64": (64, False)}
OPS = {"add_overflow": lambda a, b: a + b, "sub_overflow": lambda a, b: a - b, "mul_overflow": lambda a, b: a * b}


def _values(bits: int, signed: bool) -> list[int]:
    lo, hi = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)
    near = [0, 1, 2, 3, hi, hi - 1, hi // 2, hi // 2 + 1, 1 << (bits // 2), (1 << (bits // 2)) - 1]
    if signed:
        near += [lo, lo + 1, -1, -2, lo // 2, -(1 << (bits // 2))]
    return sorted({v for v in near if lo <= v <= hi})


def _expected(op: str, a: int, b: int, bits: int, signed: bool) -> tuple[int, bool]:
    exact = OPS[op](a, b)
    lo, hi = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)
    wrapped = exact % (1 << bits)
    if signed and wrapped > hi:
        wrapped -= 1 << bits
    return wrapped, not lo <= exact <= hi


def _program() -> str:
    """One function per (operation, type), then a test of every pair of edge values."""
    out, checks = [], []
    for op in OPS:
        for t, (bits, signed) in TYPES.items():
            f = f"{op}_{t}"
            out.append(
                f"fn {f}(a: {t}, b: {t}) -> ({t}, bool) {{\n"
                f"    var (r: {t}, o: bool) = {op}(a, b)\n    return (r, o)\n}}\n"
            )
            for a in _values(bits, signed):
                for b in _values(bits, signed):
                    r, o = _expected(op, a, b, bits, signed)
                    checks.append(f"    r_{t}, o = {f}({a}, {b})\n    assert(r_{t} == {r})\n    assert(o == {int(o)})")
    decls = "\n".join(f"    var r_{t}: {t} = 0" for t in TYPES) + "\n    var o: bool = 0"
    return "\n".join(out) + '\ntest "bords" {\n' + decls + "\n" + "\n".join(checks) + "\n}\n"


@pytest.mark.parametrize("target", [None, "aarch64"])
def test_overflow_is_exact_on_the_edges(tmp_path: Path, target: str | None) -> None:
    """Every operation, every type, against Python on the extremes (min, max, -1, 2^(n/2)...)."""
    runner = shutil.which("cc") if target is None else shutil.which(AARCH64.runner[0])
    if runner is None or (target is not None and shutil.which(AARCH64.cc) is None):
        pytest.skip("compilateur ou émulateur absent")
    path = tmp_path / "ovf.cl"
    path.write_text(_program())
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR]
    assert [(o.ok, o.detail) for o in outcomes] == [(True, "")]


def _asm(src: str, target: object = X86_64) -> str:
    program, diags = sema.analyze(parser.parse(src), target=target)  # type: ignore[arg-type]
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return codegen.generate(program, "a.cl")


ADD = """fn f(a: {t}, b: {t}) -> ({t}, bool) {{
    var (r: {t}, o: bool) = {op}(a, b)
    return (r, o)
}}"""


@pytest.mark.parametrize(
    ("t", "op", "want"),
    [
        ("u64", "add_overflow", ["xor edx, edx", "add rax, rsi", "setc dl"]),
        ("i64", "add_overflow", ["add rax, rsi", "seto dl"]),
        ("u64", "sub_overflow", ["sub rax, rsi", "setc dl"]),  # the borrow
        ("i32", "mul_overflow", ["imul ecx, esi", "seto r8b", "movsxd rcx, ecx"]),
        ("u64", "mul_overflow", ["mov rax, rdi", "mul rsi", "setc r8b"]),  # rdx:rax
    ],
)
def test_x86_reads_the_flag_the_operation_writes(t: str, op: str, want: list[str]) -> None:
    text = _asm(ADD.format(t=t, op=op))
    lines = [ln.split("#")[0].strip() for ln in text.splitlines()]
    for w in want:
        assert w in lines, (w, text)
    assert "movzx" not in text  # o zeroed before (no merge with its old value), not extended after


@pytest.mark.parametrize(
    ("t", "op", "want"),
    [
        ("u64", "add_overflow", ["adds x21, x19, x20", "cset w22, hs"]),
        ("i64", "sub_overflow", ["subs x21, x19, x20", "cset w22, vs"]),
        ("u32", "sub_overflow", ["subs w21, w19, w20", "cset w22, lo"]),  # lo: no carry, a borrow
        ("u64", "mul_overflow", ["mul x21, x19, x20", "umulh x22, x19, x20", "cmp x22, #0", "cset w22, ne"]),
        ("i32", "mul_overflow", ["smull x21, w19, w20", "sxtw x16, w21", "cmp x21, x16"]),
    ],
)
def test_aarch64_sets_the_flags_on_purpose(t: str, op: str, want: list[str]) -> None:
    text = _asm(ADD.format(t=t, op=op), AARCH64)
    lines = [ln.split("//")[0].strip() for ln in text.splitlines()]
    for w in want:
        assert w in lines, (w, text)


@pytest.mark.parametrize(
    ("src", "msg"),
    [
        ("fn f(a: u8, b: u8) -> u8 {\n    var (r: u8, o: bool) = add_overflow(a, b)\n    return r\n}", "32 ou 64 bits"),
        ("fn f(a: u64, b: u64) -> u64 {\n    var (r: u64, o: u64) = add_overflow(a, b)\n    return r\n}", "un bool"),
        ("fn f(a: u64, b: u64) -> u64 {\n    var r: u64 = add_overflow(a, b)\n    return r\n}", "rend deux valeurs"),
        (
            "fn f(a: u64, b: u64) -> u64 {\n    var (r: u64, o: bool) = add_overflow(a + 1, b)\n    return r\n}",
            "calcule",
        ),
    ],
)
def test_misuses_are_refused(src: str, msg: str) -> None:
    _, diags = compile_source(src)
    errors = [d.message for d in diags if d.level is Level.ERROR]
    assert any(msg in e for e in errors), errors


def _branches(fn_name: str, target: object) -> list[bool]:
    from cpu_lang.sim.interp import execute

    path = EXAMPLES / "overflow.cl"
    program, _ = sema.analyze(parser.parse(path.read_text(), base=path.parent), target=target)  # type: ignore[arg-type]
    fn = next(f for f in program.functions if f.name == fn_name)
    loop = next(n for n in fn.body if isinstance(n, IrLoop))
    return [b[2] for b in execute(fn, loop, dict(fn.data), 64).branches]


def test_the_interpreter_follows_the_overflow_flag() -> None:
    """x *= 3 overflows a u64 at the 41st step (3^41 > 2^64): the simulator's interpreter
    knows it (CF of mul; umulh then cmp on aarch64), the branch on o is followed, not guessed."""
    x86 = _branches("count_overflows", X86_64)
    assert [k for k, taken in enumerate(x86) if not taken] == [80]  # 2 branches per turn: turn 40
    assert _branches("count_overflows", AARCH64) == x86


def test_compile_ok_keeps_the_wrap_by_default() -> None:
    """`+` stays an add: no check is added where none is asked for."""
    program = compile_ok("fn f(a: i64, b: i64) -> i64 {\n    var r: i64 = a + b\n    return r\n}")
    texts = [i.mnemonic for i in program.functions[0].body if isinstance(i, IrInstr)]
    assert not any(m.startswith(("seto", "jo")) for m in texts)


CHECKED = """@overflow(check)
fn f(a: {t}, b: {t}) -> {t} {{
    var r: {t} = a + b
    overflow(wrap) {{
        r += 1
    }}
    return r
}}"""


@pytest.mark.parametrize(("t", "jcc"), [("i64", "jo"), ("u64", "jc"), ("i32", "jo")])
def test_overflow_check_jumps_to_a_trap(t: str, jcc: str) -> None:
    """@overflow(check): a jcc after the add, one trap (ud2) after the ret; overflow(wrap) { }
    inside goes back to the plain add."""
    text = _asm(CHECKED.format(t=t))
    lines = [ln.split("#")[0].strip() for ln in text.splitlines()]
    assert lines.count(f"{jcc} .Lf_overflow") == 1  # r += 1 is in the wrap block
    assert lines.index("ret") < lines.index(".Lf_overflow:") < lines.index("ud2")


@pytest.mark.parametrize(("t", "want"), [("i64", ["adds", "b.vs"]), ("u64", ["adds", "b.hs"])])
def test_overflow_check_on_aarch64(t: str, want: list[str]) -> None:
    text = _asm(CHECKED.format(t=t), AARCH64)
    mnemonics = [ln.split()[0] for ln in text.splitlines() if ln.startswith("    ") and ln.split()]
    for w in want:
        assert w in mnemonics
    assert "brk" in mnemonics


@pytest.mark.parametrize("target", [None, "aarch64"])
def test_the_trap_stops_the_program(tmp_path: Path, target: str | None) -> None:
    if target is None and shutil.which("cc") is None:
        pytest.skip("cc absent")
    if target is not None and (shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None):
        pytest.skip("aarch64-linux-gnu-gcc ou qemu-aarch64 absent")
    path = tmp_path / "trap.cl"
    path.write_text(
        "@overflow(check)\nfn twice(x: i64) -> i64 {\n    return x + x\n}\n\n"
        'test "ok" {\n    assert(twice(21) == 42)\n}\n\n'
        'test "piège" {\n    assert(twice(9223372036854775807) == 0)\n}\n'
    )
    outcomes, _, _ = testing.run(path, target=target)
    assert [o.ok for o in outcomes] == [True, False]
    assert "débordement" in outcomes[1].detail


@pytest.mark.parametrize(
    ("body", "msg"),
    [
        ("var r: u8 = a + b", "32 ou 64 bits"),
        ("var r: u16 = a * b", "32 ou 64 bits"),
    ],
)
def test_what_overflow_check_cannot_check_is_refused(body: str, msg: str) -> None:
    t = body.split(":")[1].split(maxsplit=1)[0]
    src = f"@overflow(check)\nfn f(a: {t}, b: {t}) -> {t} {{\n    {body}\n    return r\n}}"
    for target in (X86_64, AARCH64):
        _, diags = sema.analyze(parser.parse(src), target=target)
        assert any(msg in d.message for d in diags if d.level is Level.ERROR), (target, diags)


def test_a_mode_other_than_check_or_wrap_is_refused() -> None:
    with pytest.raises(parser.ParseError, match="check ou wrap"):
        parser.parse("fn f(a: u64) -> u64 {\n    overflow(trap) {\n        a += 1\n    }\n    return a\n}")


def test_macro_fusion_follows_intels_table() -> None:
    """add / sub / cmp do not fuse with jo, js, jp; inc / dec neither with the carry jumps.
    Measured on Golden Cove (examples/overflow.cl): add + jo 2.04 c/iter, add + jc 1.59."""
    from cpu_lang.sim.lower import fuses

    assert fuses("add", "jc") and fuses("cmp", "jl") and fuses("test", "jo")
    assert not fuses("add", "jo") and not fuses("sub", "js") and not fuses("cmp", "jp")
    assert fuses("dec", "jne") and not fuses("inc", "jc") and not fuses("dec", "ja")
    assert not fuses("imul", "jo")


# --- --overflow-check: the whole file checked -------------------------------------------


def _checked_asm(src: str, target: object = X86_64) -> str:
    program, diags = sema.analyze(parser.parse(src, overflow_check=True), target=target)  # type: ignore[arg-type]
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return codegen.generate(program, "a.cl")


def test_the_option_checks_every_function_but_an_explicit_wrap() -> None:
    src = (
        "fn f(a: i64, b: i64) -> i64 {\n    return a + b\n}\n\n"
        "@overflow(wrap)\nfn g(a: i64, b: i64) -> i64 {\n    return a + b\n}\n"
    )
    text = _checked_asm(src)
    assert "jo .Lf_overflow" in text
    assert ".Lg_overflow" not in text
    assert "jo" not in _asm(src)  # without the option: nothing


def test_declarative_loops_are_not_checked() -> None:
    """`for i in 0..n, unroll`: i.last = n - 16 wraps on purpose (guarded by n >= 16)."""
    src = "fn f(a: ptr<f32>, n: u64) {\n    for i in 0..n, unroll = 2 {\n        a[i] = a[i] * 2.0\n    }\n}\n"
    assert "overflow" not in _checked_asm(src)


def test_a_schedule_still_finds_its_comptime_constants() -> None:
    path = EXAMPLES / "expr.cl"
    module = parser.parse(path.read_text(), base=path.parent, overflow_check=True)
    _, diags = sema.analyze(module)
    assert not [d for d in diags if d.level is Level.ERROR]


@pytest.mark.parametrize(
    ("body", "want"),
    [
        ("return a * 1000", ["cmp rax, rcx", "ja .Lf_overflow", "imul rax, 1000"]),  # a bound, before
        ("var r: u64 = a * b\n    return r", ["mul rsi", "jc .Lf_overflow"]),  # rdx:rax
        ("return c | a * b", ["mul rsi", "jc .Lf_overflow"]),  # taken out of the expression first
    ],
)
def test_an_unsigned_product_is_checked(body: str, want: list[str]) -> None:
    text = _checked_asm(f"fn f(a: u64, b: u64, c: u64) -> u64 {{\n    {body}\n}}\n")
    lines = [ln.split("#")[0].strip() for ln in text.splitlines()]
    for w in want:
        assert w in lines, (w, text)


UNSIGNED = """fn m64(a: u64, b: u64) -> u64 {
    var r: u64 = a * b
    return r
}

fn m32(a: u32, b: u32) -> u32 {
    return a * b + 1
}

fn mk(a: u64) -> u64 {
    return a * 1000 + (a * 3) * 7
}

fn nested(a: u64, b: u64, c: u64) -> u64 {
    return c | a * b
}

test "ok" {
    assert(m64(4294967296, 4294967295) == 18446744069414584320)
    assert(m32(65536, 65535) == 4294901761)
    assert(mk(5) == 5105)
    assert(nested(3, 4, 1) == 13)
}

test "m64" {
    assert(m64(4294967296, 4294967296) == 0)
}

test "m32" {
    assert(m32(65536, 65536) == 0)
}

test "mk" {
    assert(mk(18446744073709552) == 0)
}

test "nested" {
    assert(nested(4294967296, 4294967296, 0) == 0)
}
"""


@pytest.mark.parametrize("target", [None, "aarch64"])
def test_unsigned_products_trap_exactly_at_the_bound(tmp_path: Path, target: str | None) -> None:
    if target is None and shutil.which("cc") is None:
        pytest.skip("cc absent")
    if target is not None and (shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None):
        pytest.skip("aarch64-linux-gnu-gcc ou qemu-aarch64 absent")
    path = tmp_path / "umul.cl"
    path.write_text(UNSIGNED)
    outcomes, diags, _ = testing.run(path, target=target, overflow_check=True)
    assert not [d for d in diags if d.level is Level.ERROR]
    assert [(o.name, o.ok) for o in outcomes] == [
        ("ok", True), ("m64", False), ("m32", False), ("mk", False), ("nested", False)
    ]  # fmt: skip


@pytest.mark.parametrize("example", ["alias.cl", "vm.cl", "overflow.cl", "regvm.cl", "search.cl", "vec128.cl"])
def test_the_examples_pass_their_tests_with_every_operation_checked(example: str) -> None:
    """regvm emulates a 64-bit machine: its own wrapping is written `overflow(wrap) { }`."""
    if shutil.which("cc") is None:
        pytest.skip("cc absent")
    outcomes, diags, _ = testing.run(EXAMPLES / example, overflow_check=True)
    assert not [d for d in diags if d.level is Level.ERROR]
    assert [(o.name, o.detail) for o in outcomes if not o.ok] == []
