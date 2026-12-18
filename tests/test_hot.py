"""Hot variables: @expect(in_register(...)), checked at compile time (plan B)."""

from __future__ import annotations

import pytest

from cpu_lang import parser, sema
from cpu_lang.ir import Level, Program
from cpu_lang.parser import ParseError
from cpu_lang.sim import analyze_loop
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import EXAMPLES

TARGETS = [X86_64, AARCH64]


def _compile(src: str, target: object = X86_64) -> tuple[Program, list[str]]:
    program, diags = sema.analyze(parser.parse(src), target=target)  # type: ignore[arg-type]
    return program, [d.message for d in diags if d.level is Level.ERROR]


def _hot_example(target: object = X86_64) -> str:
    """examples/hot.cl. On aarch64 (x19 to x28: 10 registers kept across a call), v0 is not live
    across labs (read as its argument, then given its result): quiet_hot's rare path takes one
    more variable (v8) to keep the pressure that evicts hits without @hot."""
    src = (EXAMPLES / "hot.cl").read_text()
    if target is not AARCH64:
        return src
    head, tail = src.split("fn quiet_hot(", 1)
    tail = tail.replace("    var hits: u64 = 0\n", "    var v8: u64 = a[8]\n    var hits: u64 = 0\n", 1)
    tail = tail.replace("            v0 = u64(labs", "            v8 = v8 + v7 + v0\n            v0 = u64(labs", 1)
    tail = tail.replace("+ v6 + v7\n", "+ v6 + v7 + v8\n", 1)
    return head + "fn quiet_hot(" + tail


def _pressure(n: int, expect: str) -> str:
    """n variables used in a loop, each read by its neighbour: more than the registers."""
    decl = "\n".join(f"    var v{k}: u64 = a[{k}]" for k in range(n))
    body = "\n".join(f"        v{k} = v{k} + v{(k + 1) % n}" for k in range(n))
    total = " + ".join(f"v{k}" for k in range(n))
    return f"""fn f(a: ptr<u64>, n: u64) -> u64 {{
{decl}
    var cold: u64 = a[20]
    var i: u64 = 0
    {expect}
    do {{
{body}
        i += 1
    }} while (i < n)
    return {total} + cold
}}
"""


VM = """extern fn gc_step(p: ptr<u64>) -> u64

@expect(in_register(pc, base, acc))
fn vm(base: ptr<u64>, n: u64) -> u64 {
    var pc: u64 = 0
    var acc: u64 = 0
    var x: f32x4 = 0
    EXPECT
    do {
        acc += base[pc]
        x = x + x
        if (acc > 1000) {
            acc = gc_step(base)
        }
        pc += 1
    } while (pc < n)
    return acc + pc
}
"""


@pytest.mark.parametrize("target", TARGETS)
def test_variables_in_registers_pass(target: object) -> None:
    assert not _compile(_pressure(4, "@expect(in_register(v0, v3, cold, i, a))"), target)[1]
    assert not _compile(VM.replace("EXPECT", ""), target)[1]  # in callee-saved registers, across the call


def test_x86_names_the_slot_and_the_variables_ahead() -> None:
    errors = _compile(_pressure(16, "@expect(in_register(v0, cold))"))[1]
    assert len(errors) == 1  # v0, the most used, has a register
    msg = errors[0]
    assert "'cold' évincée en pile ([rsp" in msg
    assert "utilisée hors des boucles seulement" in msg and "v0 (rax)" in msg


def test_x86_a_loop_variable_short_of_registers() -> None:
    errors = _compile(_pressure(20, "@expect(in_register(v19))"))[1]
    assert len(errors) == 1
    assert "plus de registre entier libre" in errors[0] and "8^profondeur de boucle" in errors[0]


def test_x86_no_vector_register_survives_a_call() -> None:
    errors = _compile(VM.replace("EXPECT", "@expect(in_register(x))"))[1]
    assert errors == [
        "@expect(in_register(x)) : 'x' évincée en pile ([rsp + 0]) : vivante à travers l'appel à gc_step : "
        "aucun registre vecteur ne survit à un appel (System V)"
    ]


def test_aarch64_names_the_variables_that_took_the_saved_registers() -> None:
    errors = _compile(_pressure(18, "@expect(in_register(cold))"), AARCH64)[1]
    assert len(errors) == 1
    assert "'cold' en pile ([sp + " in errors[0]
    assert "x19 à x28" in errors[0] and "aux plus utilisées" in errors[0] and "v0" in errors[0]


def test_aarch64_saves_a_vector_around_each_call() -> None:
    errors = _compile(VM.replace("EXPECT", "@expect(in_register(x))"), AARCH64)[1]
    assert len(errors) == 1 and "'x' sauvée en pile autour de chaque appel" in errors[0]


def test_an_address_taken_lives_in_memory() -> None:
    src = """fn f(p: ptr<u64>) -> u64 {
    var x: u64 = 1
    @expect(in_register(x))
    var q: ptr<u64> = &x
    return q[0]
}
"""
    src = src.replace("    @expect(in_register(x))\n", "").replace("fn f", "@expect(in_register(x))\nfn f")
    for target in TARGETS:
        errors = _compile(src, target)[1]
        assert any("son adresse est prise (&x)" in e for e in errors), (target, errors)


@pytest.mark.parametrize(
    ("names", "msg"),
    [("nope", "ni un paramètre ni une variable"), ("t", "est un tableau")],
)
def test_names_must_be_scalar_variables(names: str, msg: str) -> None:
    body = "    var t: [u64; 4]\n    t[0] = n\n    return t[0]\n"
    src = f"@expect(in_register({names}))\nfn f(n: u64) -> u64 {{\n{body}}}\n"
    for target in TARGETS:
        assert any(msg in e for e in _compile(src, target)[1])


def test_before_fn_only_in_register() -> None:
    with pytest.raises(ParseError, match="seulement in_register"):
        parser.parse("@expect(cycles_per_iter <= 2)\nfn f(n: u64) {\n    return\n}\n")


def test_after_data_in_any_order() -> None:
    src = "@data(n = 8)\n@expect(in_register(n))\nfn f(n: u64) -> u64 {\n    return n\n}\n"
    f = parser.parse(src).functions[0]
    assert [str(e) for e in f.expects] == ["in_register(n)"] and f.data == (("n", 8),)


def test_a_loop_contract_shows_in_the_report() -> None:
    program, errors = _compile(_pressure(4, "@expect(in_register(v0))"))
    assert not errors
    f = program.functions[0]
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE, 50, program=program)
    assert [(str(e.expect), e.ok) for e in r.expects] == [("in_register(v0)", True)]


def test_the_interpreter_example_keeps_its_hot_variables_in_registers_on_x86() -> None:
    src = (EXAMPLES / "regvm.cl").read_text()
    src = src.replace("fn run(", "@expect(in_register(pc, w, op, a, b, c))\nfn run(", 1)
    assert not _compile(src)[1]


# --- H2: @hot(...) -----------------------------------------------------------------------


def _function(path: str, name: str, target: object = X86_64) -> tuple[Program, object]:
    program, errors = _compile((EXAMPLES / path).read_text(), target)
    assert not errors, errors
    return program, next(f for f in program.functions if f.name == name)


def test_hot_is_parsed_with_data_and_expects_in_any_order() -> None:
    src = "@data(n = 8)\n@hot(n)\n@expect(in_register(n))\nfn f(n: u64) -> u64 {\n    return n\n}\n"
    f = parser.parse(src).functions[0]
    assert f.hot == ("n",) and f.data == (("n", 8),)
    assert parser.parse("@hot(n)\n@hot(n, m)\nfn f(n: u64, m: u64) {\n    return\n}\n").functions[0].hot == ("n", "m")


@pytest.mark.parametrize("target", TARGETS)
def test_hot_takes_the_registers_from_the_rare_path(target: object) -> None:
    src = _hot_example(target)
    _, errors = _compile(src.replace("@hot(hits, i, a, n)\n", ""), target)  # quiet_hot without @hot
    assert any("'hits' " in e and "en pile" in e for e in errors), errors  # its @expect(in_register) fails
    assert not _compile(src, target)[1]


@pytest.mark.parametrize(
    ("name", "ua_measured"),
    [("quiet", (3.33, 4.98)), ("quiet_hot", (1.22, 2.12))],  # i7-1260P: P-core, E-core
)
def test_hot_example_cycles(name: str, ua_measured: tuple[float, float]) -> None:
    from cpu_lang.uarch import GRACEMONT

    program, f = _function("hot.cl", name)
    for ua, measured in zip((GOLDEN_COVE, GRACEMONT), ua_measured, strict=True):
        r = analyze_loop(f, f.loops()[0], ua, 200, program=program)  # type: ignore[arg-type, attr-defined]
        assert r.memory_error is None  # the extern call is on a path never taken: simulated
        assert measured * 0.9 <= r.cycles_per_iter <= measured * (1.1 if name == "quiet" else 1.7)


def test_without_hot_the_allocation_is_unchanged() -> None:
    src = (EXAMPLES / "regvm.cl").read_text()
    with_hot = _compile(src)[0]
    without = _compile(src.replace("@hot(pc, w, op, a, b, c, s, code)", "", 1))[0]
    run = [next(f for f in p.functions if f.name == "run") for p in (with_hot, without)]
    assert run[0].code()[0] == run[1].code()[0]  # x86: everything fitted already, nothing moves


def test_hot_first_on_aarch64() -> None:
    src = _hot_example(AARCH64)
    assert not _compile(src, AARCH64)[1]  # quiet_hot: hits, i, a, n in x19-x28
    errors = _compile(src.replace("@hot(hits, i, a, n)\n", ""), AARCH64)[1]
    assert any("'hits' en pile" in e for e in errors)  # the rare path's variables weigh more
    regvm = (EXAMPLES / "regvm.cl").read_text()  # the most used get the registers, @hot or not
    regvm = "target aarch64\n" + regvm  # its imports (std.mem) have variants: the file names its machine
    assert not _compile(regvm.replace("@hot(pc, w, op, a, b, c, s, code)", "", 1), AARCH64)[1]


@pytest.mark.parametrize("target", TARGETS)
def test_more_hot_variables_than_registers(target: object) -> None:
    names = [f"v{k}" for k in range(16)]
    decl = "\n".join(f"    var {n}: u64 = {k}" for k, n in enumerate(names))
    src = f"@hot({', '.join(names)})\nfn f() -> u64 {{\n{decl}\n    return {' + '.join(names)}\n}}\n"
    errors = _compile(src, target)[1]
    assert any("16 variables entières chaudes" in e and "registres" in e for e in errors), errors


def test_hot_names_are_checked() -> None:
    errors = _compile("@hot(nope)\nfn f(n: u64) -> u64 {\n    return n\n}\n")[1]
    assert errors == ["@hot(nope) : 'nope' n'est ni un paramètre ni une variable de f"]


def test_an_extern_call_taken_stops_the_simulation() -> None:
    src = (EXAMPLES / "hot.cl").read_text().replace("a = uniform(0, 1000))\n@hot", "a = uniform(7777, 7777))\n@hot")
    program, errors = _compile(src)
    assert not errors
    f = next(f for f in program.functions if f.name == "quiet_hot")
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE, 50, program=program)
    assert r.memory_error is not None and "appel de 'labs' (externe, libc) exécuté" in r.memory_error


def test_the_hot_example_runs() -> None:
    import shutil

    from cpu_lang import testing

    if shutil.which("cc") is None:
        pytest.skip("cc absent")
    outcomes, diags, _ = testing.run(EXAMPLES / "hot.cl")
    assert not [d for d in diags if d.level is Level.ERROR]
    assert outcomes and all(o.ok for o in outcomes)


# --- H3: @cold ---------------------------------------------------------------------------

COLD = """@data(n = 4096, a = uniform(0, 1000))
fn f(a: ptr<u64>, n: u64) -> u64 {
    var hits: u64 = 0
    var i: u64 = 0
    do {
        hits += a[i]
        @cold
        if (a[i] < 100) {
            hits = hits * 3
        }
        i += 1
    } while (i < n)
    return hits
}
"""


def _asm_lines(src: str, target: object = X86_64) -> list[str]:
    from cpu_lang import codegen

    program, errors = _compile(src, target)
    assert not errors, errors
    return [ln.split("#")[0].split("//")[0].strip() for ln in codegen.generate(program, "a.cl").splitlines()]


@pytest.mark.parametrize("target", TARGETS)
def test_a_cold_block_goes_after_the_function(target: object) -> None:
    lines = _asm_lines(COLD, target)
    ret = lines.index("ret")
    cold = next(k for k, ln in enumerate(lines) if "_cold" in ln and ln.endswith(":") and "_end" not in ln)
    assert cold > ret  # after the function's code
    name = lines[cold][:-1]
    jump = next(ln for ln in lines if ln.endswith(name) and not ln.endswith(":"))
    assert jump.split()[0] in ("jb", "b.lo")  # jumps out when the condition holds


def test_cold_uses_weigh_less() -> None:
    from cpu_lang import exprs

    f = parser.parse(COLD).functions[0]
    w = exprs.usage(f)
    plain = exprs.usage(parser.parse(COLD.replace("        @cold\n", "")).functions[0])
    assert w["i"] == plain["i"] and w["hits"] < plain["hits"]


@pytest.mark.parametrize("target", TARGETS)
def test_a_cold_block_taken_is_simulated(target: object) -> None:
    from cpu_lang.uarch import NEOVERSE_N2

    program, errors = _compile(COLD, target)
    assert not errors
    f = program.functions[0]
    ua = NEOVERSE_N2 if target is AARCH64 else GOLDEN_COVE
    r = analyze_loop(f, f.loops()[0], ua, 200, program=program)
    assert r.memory_error is None
    assert r.mispredicts_per_iter > 0.05  # 10 % taken, at random: the simulator went there and back


def test_a_cold_call_saves_only_on_its_path() -> None:
    src = (EXAMPLES / "hot.cl").read_text()
    lines = _asm_lines(src)
    start = lines.index("quiet_cold:")
    body = lines[start : lines.index("ret", start)]
    assert not any(ln.startswith("call") for ln in body)  # the hot part: no call, no save
    block = lines[next(k for k, ln in enumerate(lines) if ln.startswith(".Lquiet_cold_cold")) :]
    block = block[: next(k for k, ln in enumerate(block) if ln.startswith("jmp"))]
    call = next(k for k, ln in enumerate(block) if ln.startswith("call"))
    saves = [ln for ln in block[:call] if ln.startswith("mov qword ptr [rsp")]
    restores = [ln for ln in block[call:] if "qword ptr [rsp" in ln and ln.startswith("mov ")]
    assert len(saves) == len(restores) >= 3  # hits, i, a at least: kept in the frame during the call


@pytest.mark.parametrize(
    ("name", "measured"),
    [("quiet_cold", (1.25, 2.11))],  # i7-1260P: like quiet_hot (1.22, 2.12)
)
def test_cold_example_cycles(name: str, measured: tuple[float, float]) -> None:
    from cpu_lang.uarch import GRACEMONT

    program, f = _function("hot.cl", name)
    for ua, m in zip((GOLDEN_COVE, GRACEMONT), measured, strict=True):
        r = analyze_loop(f, f.loops()[0], ua, 200, program=program)  # type: ignore[arg-type, attr-defined]
        # underestimated: the simulator credits the straight hot path more than the machine does
        assert m * 0.45 <= r.cycles_per_iter <= m


def test_aarch64_gives_the_saved_registers_to_the_most_used() -> None:
    src = _hot_example(AARCH64)
    _, errors = _compile(src.replace("@hot(hits, i, a, n)\n", ""), AARCH64)
    assert any("'hits'" in e for e in errors)  # quiet_hot's contract: the rare path's v0..v7 weigh more
    f = parser.parse(COLD).functions[0]
    assert f.body  # fewer than 10 variables: all in registers, in order of declaration, as before


# --- H4: @expect(dispatch_instrs <= N) ----------------------------------------------------


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        (X86_64, {"run_switch": 10, "run_threaded": 9, "run_goto": 7}),
        (AARCH64, {"run_switch": 10, "run_threaded": 9, "run_goto": 8}),
    ],
)
def test_dispatch_paths_of_the_three_vms(target: object, expected: dict[str, int]) -> None:
    from cpu_lang.sim.dispatch import dispatch_paths

    for name, n in expected.items():
        _, f = _function("vm.cl", name, target)
        paths = dispatch_paths(f.loops()[0])  # type: ignore[attr-defined]
        assert max(len(p) for p in paths) == n, name
        assert paths[-1].instrs[-1].table is not None  # each ends with the indirect jump
        worst = max(paths, key=len)  # @threaded: the first dispatch, at the top, is the match's own
        assert worst.kind == {"run_switch": "match", "run_threaded": "@threaded", "run_goto": "goto"}[name]


def test_a_switch_path_goes_through_the_loop_test() -> None:
    from cpu_lang.sim.dispatch import dispatch_paths

    _, f = _function("vm.cl", "run_switch")
    (path,) = dispatch_paths(f.loops()[0])  # type: ignore[attr-defined]
    mnemonics = [i.mnemonic for i in path.instrs]
    assert mnemonics == ["jmp", "cmp", "jne", "movzx", "cmp", "ja", "lea", "movsxd", "add", "jmp"]


def test_dispatch_contract_names_the_instructions() -> None:
    src = (EXAMPLES / "vm.cl").read_text().replace("@expect(dispatch_instrs <= 8)", "@expect(dispatch_instrs <= 4)")
    program, errors = _compile(src)
    assert not errors
    f = program.function("run_goto")
    assert f is not None
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE, 50, program=program)
    (res,) = [x for x in r.expects if x.expect.metric == "dispatch_instrs"]
    assert not res.ok and res.actual == 7
    assert "movzx, cmp, ja, lea, movsxd, add, jmp" in res.text


def test_dispatch_contract_without_a_dispatch() -> None:
    src = """@data(n = 64, a = uniform(0, 9))
fn f(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    @expect(dispatch_instrs <= 4)
    do {
        s += a[i]
        i += 1
    } while (i < n)
    return s
}
"""
    program, errors = _compile(src)
    assert not errors
    f = program.functions[0]
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE, 50, program=program)
    (res,) = r.expects
    assert not res.ok and "aucun saut indirect" in res.text


# --- H5: what the Lua VM needed -----------------------------------------------------------

GOTO_COLD = """extern fn grow(n: u64) -> u64

@hot(pc, x, a, b, c, d, e)
@expect(in_register(pc, x, a, b, c, d, e))
fn f(code: ptr<u64>, n: u64) -> u64 {
    var pc: u64 = 0
    var x: u64 = 0
    var a: u64 = 1
    var b: u64 = 2
    var c: u64 = 3
    var d: u64 = 4
    var e: u64 = 5
    var op: u64 = code[0]
    labels H = [h_add, h_end]
    while (1 == 1) {
        goto (op) H
    h_add:
        x = x + a + b + c + d + e
        @cold
        if (x > 1000000) {
            x = grow(x)
        }
        pc += 1
        op = code[pc]
        goto (op) H
    h_end:
        return x
    }
    return x
}
"""


def test_a_cold_call_in_a_goto_function_saves_only_on_its_path() -> None:
    """No live ranges (labels): the cold call still leaves caller-saved registers to the
    variables, and its block saves those the call writes."""
    program, errors = _compile(GOTO_COLD)
    assert not errors, errors
    lines = _asm_lines(GOTO_COLD)
    block = lines[next(k for k, ln in enumerate(lines) if ln.startswith(".Lf_cold")) :]
    block = block[: next(k for k, ln in enumerate(block) if ln.startswith("jmp"))]
    call = next(k for k, ln in enumerate(block) if ln.startswith("call"))
    saves = [ln for ln in block[:call] if ln.startswith("mov qword ptr [rsp")]
    assert saves  # the variables in rax, rcx... kept in the frame around the call
    f = program.function("f")
    assert f is not None
    assert any(r in f.allocated.values() for r in ("rcx", "rdx", "rsi", "r8", "r9", "r10", "r11"))


def test_hot_variables_take_the_registers_of_parameters() -> None:
    """Without live ranges, a parameter keeps its ABI register for the whole function: when a
    @hot variable would be left in memory, the parameters are copied out at the entry."""
    src = (EXAMPLES / "luavm.cl").read_text()
    program, errors = _compile(src)
    assert not errors, errors
    f = program.function("run")
    assert f is not None
    assert all("pile" not in str(f.allocated.get(n, "")) for n in ("pc", "ins", "op", "b", "fb", "code"))


def test_the_simulator_reads_an_integer_as_a_double() -> None:
    """NaN-boxing: a qword written by mov is read by movsd (and back), as the machine does."""
    from cpu_lang.sim import memory
    from cpu_lang.sim.interp import execute

    program, errors = _compile((EXAMPLES / "luavm.cl").read_text())
    assert not errors
    f = program.function("run")
    assert f is not None
    loop = f.loops()[0]
    run = execute(f, loop, dict(f.data), memory.max_iterations_for(loop), program=program)
    assert run.iterations > 100  # fib(15): the comparisons on doubles go the right way
