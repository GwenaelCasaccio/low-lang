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


def test_aarch64_gives_the_saved_registers_in_order_of_declaration() -> None:
    errors = _compile(_pressure(16, "@expect(in_register(cold))"), AARCH64)[1]
    assert len(errors) == 1
    assert "'cold' en pile ([sp + " in errors[0]
    assert "x19 à x28" in errors[0] and "a, n, v0, v1" in errors[0] and "déclarer 'cold' plus tôt" in errors[0]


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
    src = (EXAMPLES / "hot.cl").read_text()
    _, errors = _compile(src.replace("@hot(hits, i, a, n)\n", ""), target)  # quiet_hot without @hot
    assert any("'hits' " in e and "en pile" in e for e in errors), errors  # its @expect(in_register) fails
    assert not _compile(src, target)[1]


@pytest.mark.parametrize(
    ("name", "ua_measured"),
    [("quiet", (4.05, 5.01)), ("quiet_hot", (1.22, 2.12))],  # i7-1260P: P-core, E-core
)
def test_hot_example_cycles(name: str, ua_measured: tuple[float, float]) -> None:
    from cpu_lang.uarch import GRACEMONT

    program, f = _function("hot.cl", name)
    for ua, measured in zip((GOLDEN_COVE, GRACEMONT), ua_measured, strict=True):
        r = analyze_loop(f, f.loops()[0], ua, 200, program=program)  # type: ignore[arg-type, attr-defined]
        assert r.memory_error is None  # the extern call is on a path never taken: simulated
        # the spilled version is overestimated (store->load forwarding: 8 simulated, 4 to 5 measured)
        assert measured * 0.9 <= r.cycles_per_iter <= measured * (2.0 if name == "quiet" else 1.7)


def test_without_hot_the_allocation_is_unchanged() -> None:
    src = (EXAMPLES / "regvm.cl").read_text()
    with_hot = _compile(src)[0]
    without = _compile(src.replace("@hot(pc, w, op, a, b, c, s, code)", "", 1))[0]
    run = [next(f for f in p.functions if f.name == "run") for p in (with_hot, without)]
    assert run[0].code()[0] == run[1].code()[0]  # x86: everything fitted already, nothing moves


def test_hot_first_on_aarch64() -> None:
    src = (EXAMPLES / "regvm.cl").read_text()
    assert not _compile(src, AARCH64)[1]  # pc, w, op... in x19-x28
    errors = _compile(src.replace("@hot(pc, w, op, a, b, c, s, code)", "", 1), AARCH64)[1]
    assert any("'w' en pile" in e for e in errors)  # its @expect(in_register(...)) without @hot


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
