"""std.work (#204): a pool of threads, Chase-Lev deques and work stealing, written in cpu-lang."""

from __future__ import annotations

import shutil

import pytest

from cpu_lang import parser, sema, syntax, testing
from cpu_lang.bench import mpmd_cores
from cpu_lang.ir import Level, Program
from cpu_lang.sim import mpmd
from cpu_lang.sim.interp import setup
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GRACEMONT, NEOVERSE_N2

from .conftest import EXAMPLES

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
WORK = EXAMPLES.parent / "src" / "cpu_lang" / "lib" / "std" / "work.cl"


def _program(source: str, target: str = "x86_64") -> Program:
    program, diags = sema.analyze(parser.parse(source, base=EXAMPLES), target=X86_64 if target == "x86_64" else AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
@pytest.mark.parametrize("path", [WORK, EXAMPLES / "work.cl"], ids=["std", "example"])
def test_fork_join_gives_the_same_result_and_steals_little(target: str, path: object) -> None:
    outcomes, diags, _ = testing.run(path, target=target)  # type: ignore[arg-type]
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


@pytest.mark.parametrize(("target", "ua"), [("x86_64", GRACEMONT), ("aarch64", NEOVERSE_N2)])
def test_the_pool_is_simulated_with_its_threads(target: str, ua: object) -> None:
    program = _program((EXAMPLES / "work.cl").read_text(), target)
    fn = program.function("sum_4")
    assert fn is not None
    assert not mpmd.spawns(fn) and mpmd.spawns(fn, program)  # through run and work_start
    r = mpmd.simulate(program, fn, dict(fn.data), ua, mpmd_cores(ua))  # type: ignore[arg-type]
    assert [t.function for t in r.threads] == ["sum_4"] + ["_work_thread"] * 3
    assert all(t.end > t.start for t in r.threads)
    # each worker stole and ran tasks: its own copy of _work_me (the tls var) said which deque
    assert all(t.instructions > 2000 for t in r.threads[1:])


TLS = """import std.thread

tls var mine: u64

fn work(out: ptr<u64>, k: u64) {
    mine = k
    var spin: u64 = 0
    for (var i: u64 = 0; i < 200; i += 1) {
        spin += i
    }
    out[k] = mine + spin - spin
}

fn both(out: ptr<u64>, n: u64) {
    mine = 7
    scope {
        spawn(stack = 65536) work(out, 1)
        spawn(stack = 65536) work(out, 2)
    }
    out[0] = mine
}
"""


@pytest.mark.parametrize(("target", "ua"), [("x86_64", GRACEMONT), ("aarch64", NEOVERSE_N2)])
def test_each_simulated_thread_has_its_own_tls_block(target: str, ua: object) -> None:
    program = _program(TLS, target)
    fn = program.function("both")
    assert fn is not None
    r = mpmd.simulate(program, fn, {"n": 8}, ua, mpmd_cores(ua))  # type: ignore[arg-type]
    regs, _ = setup(fn, {"n": 8})
    out = regs["rdi" if target == "x86_64" else "x0"]
    assert [r.memory[out + 8 * k] for k in range(3)] == [7, 1, 2]


TAIL = """fn last(x: u64, out: ptr<u64>) -> u64 {
    out[0] = x + 1
    return x + 1
}

fn first(x: u64, out: ptr<u64>) -> u64 {
    return tail last(x * 2, out)
}

fn go(out: ptr<u64>, n: u64) {
    scope {
        spawn(stack = 65536) work(out, n)
    }
}

fn work(out: ptr<u64>, n: u64) {
    var r: u64 = first(n, out)
}
"""


def test_the_co_simulation_follows_a_tail_call() -> None:
    program = _program("import std.thread\n\n" + TAIL)
    fn = program.function("go")
    assert fn is not None
    r = mpmd.simulate(program, fn, {"n": 20}, GRACEMONT, mpmd_cores(GRACEMONT))
    regs, _ = setup(fn, {"n": 20})
    assert r.memory[regs["rdi"]] == 41


def test_a_pointer_to_functions_converts_like_any_pointer() -> None:
    src = (
        "fn job(x: u64, p: ptr<u64>) {\n    p[0] = x\n}\n\n"
        "fn f(q: ptr<u64>) {\n    var fs: ptr<fn(u64, ptr<u64>)> = ptr<fn(u64, ptr<u64>)>(u64(q))\n"
        "    fs[0] = &job\n}\n"
    )
    conv = next(
        st.init
        for st in parser.parse(src).functions[1].body
        if isinstance(st, syntax.VarDecl) and isinstance(st.init, syntax.Convert)
    )
    assert conv.kind == "ptr<fn(u64,ptr<u64>)>"
    _program(src)


def test_a_tls_var_read_only_by_an_imported_function_is_kept() -> None:
    # after expansion, `_work_me` read in work_spawn is `&_work_me`: an address, not a call
    program = _program(
        "import std.work\n\nfn f(w: ptr<Work>) {\n    work_spawn(w, &g, 1)\n}\n\nfn g(x: u64, w: ptr<Work>) {\n}\n"
    )
    assert any(g.name == "_work_me" and g.tls for g in program.globals)


SHADOW = """fn f(x: u64) -> u64 {
    return x + 100
}

fn twice(x: u64) -> u64 {
    return 2 * x
}

fn apply(f: fn(u64) -> u64, x: u64) -> u64 {
    return f(x)
}

test "le paramètre f cache la fonction f" {
    assert(apply(&twice, 4) == 8)
}
"""


def test_a_function_parameter_hides_a_function_of_the_same_name(tmp_path: object) -> None:
    path = tmp_path / "shadow.cl"  # type: ignore[operator]
    path.write_text(SHADOW)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes
