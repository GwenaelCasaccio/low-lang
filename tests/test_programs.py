from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import codegen, parser
from cpu_lang.cli import app
from cpu_lang.ir import IrFunction, IrInstr, Level
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import EXAMPLES, compile_ok, compile_source

HELLO = EXAMPLES / "hello.cl"


def _texts(f: IrFunction) -> list[str]:
    return [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)]


def _errors(src: str) -> list[str]:
    _, diags = compile_source(src)
    return [d.message for d in diags if d.level is Level.ERROR]


def test_parse_extern() -> None:
    m = parser.parse("extern fn printf(fmt: ptr<u8>, ...) -> i32\nextern fn abort()\n", expand=False)
    printf, abort = m.externs
    assert printf.extern and printf.variadic and printf.ret == "i32" and [p.kind for p in printf.params] == ["ptr<u8>"]
    assert abort.params == () and not abort.variadic and abort.ret is None


def test_libc_calls_through_the_plt() -> None:
    main = compile_ok(HELLO.read_text()).function("main")
    assert main is not None
    texts = _texts(main)
    assert "lea rdi, [rip + HELLO]" in texts  # a global array as an argument: its address, no register kept
    assert texts[texts.index("call puts@PLT") - 1] == "lea rdi, [rip + HELLO]"
    i = texts.index("call printf@PLT")
    assert texts[i - 1] == "mov eax, 1"  # variadic: al = vector registers used (m in xmm0)
    # the arguments as a parallel copy: n (rdx) goes to rsi before s (rax) takes rdx
    assert texts[i - 3 : i - 1] == ["mov rsi, rdx", "mov rdx, rax"]


def test_variadic_without_floats_sets_al_to_zero() -> None:
    src = 'extern fn printf(f: ptr<u8>, ...) -> i32\nconst F = "%d"\n'
    src += "fn main() -> i32 {\n    printf(F, 7)\n    return 0\n}"
    texts = _texts(compile_ok(src).functions[0])
    assert texts[texts.index("call printf@PLT") - 1] == "xor eax, eax"


def test_a_value_read_only_by_the_call_needs_no_saved_register() -> None:
    main = compile_ok(HELLO.read_text()).function("main")
    assert main is not None
    assert main.allocated["m"] == "xmm0"  # computed where printf wants it: no copy
    # n is read after sum(n): it must survive that call, but only that one. sum (ours) leaves
    # rdx alone, so n stays there: no callee-saved register, no push / pop (puts is not crossed)
    assert main.allocated["n"] == "rdx"
    assert not any(t.startswith("push") for t in _texts(main))


def test_errors() -> None:
    head = 'extern fn printf(f: ptr<u8>, ...) -> i32\nconst F = "%f"\n'
    body = "fn main() -> i32 {\n    var x: f32 = 0\n    printf(F, x)\n    return 0\n}"
    assert any("f64(x)" in e for e in _errors(head + body))
    assert any("au moins 1" in e for e in _errors(head + "fn main() -> i32 {\n    printf()\n    return 0\n}"))
    assert any("porte ce nom" in e for e in _errors("extern fn f()\nfn f() {\n}"))
    assert any("l'ABI place" in e for e in _errors("extern fn f(x: rdi)\nfn main() {\n}"))


def test_debug_line_info() -> None:
    text = codegen.generate(compile_ok(HELLO.read_text()), "hello.cl", debug="/src/hello.cl")
    assert '.file 1 "/src/hello.cl"' in text
    main = text[text.index("main:") :]
    assert main.index(".loc 1 32") < main.index("call puts@PLT") < main.index(".loc 1 33")
    assert ".loc" not in codegen.generate(compile_ok(HELLO.read_text()), "hello.cl")


def test_an_imported_function_has_the_lines_of_its_file() -> None:
    """std.str: its own .file, so that gdb shows str.cl, not the lines of the program."""
    src = (
        "import std.str\n\nfn main() -> i32 {\n"
        '    var (v: u64, k: u64) = str_parse_u64("42", 2)\n    return i32(v)\n}\n'
    )
    text = codegen.generate(compile_ok(src), "p.cl", debug="/src/p.cl")
    assert '.file 1 "/src/p.cl"' in text
    assert '.file 2 "' in text and 'std/str.cl"' in text
    imported = text[text.index("str_parse_u64:") :]
    assert ".loc 2 " in imported.split(".size", 1)[0]
    assert ".loc 1 " in text[text.index("main:") :].split(".size", 1)[0]


def test_a_loop_calling_the_libc_is_not_simulated() -> None:
    src = "extern fn putchar(c: i32) -> i32\nfn main() -> i32 {\n    var i: i32 = 0\n    do {\n        putchar(i)\n"
    src += "        i += 1\n    } while (i < 5)\n    return 0\n}"
    program = compile_ok(src)
    f = program.functions[0]
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE, program=program)
    assert "putchar" in (r.memory_error or "")  # reported, as `cpu-lang sim` shows it


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_build_an_executable(tmp_path: Path) -> None:
    exe = tmp_path / "hello"
    res = CliRunner().invoke(app, ["build", str(HELLO), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    run = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
    assert run.stdout == "bonjour, processeur\nsomme des 10 premiers entiers : 45, moyenne 4.50\n"
    obj = tmp_path / "hello.o"
    assert CliRunner().invoke(app, ["build", str(HELLO), "--obj", "-o", str(obj)]).exit_code == 0
    assert obj.read_bytes()[:4] == b"\x7fELF"
