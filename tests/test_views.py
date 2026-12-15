"""Pointers relative to another one, folded into the addresses (views.py, #323)."""

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang.cli import app


def _asm(tmp_path: Path, source: str, function: str) -> list[str]:
    path = tmp_path / "v.cl"
    path.write_text(source)
    result = CliRunner().invoke(app, ["asm", str(path), "--target", "x86_64"])
    assert result.exit_code == 0, result.output
    body = re.search(rf"^{function}:\n(.*?)\.size", result.output, re.S | re.M)
    assert body is not None, result.output
    lines = [line.split("#")[0].strip() for line in body[1].splitlines()]
    return [line for line in lines if line and not line.startswith(".")]


def test_the_last_vector_is_one_address(tmp_path: Path) -> None:
    code = _asm(tmp_path, """
fn ends(p: ptr<u8>, n: u64) -> f32 {
    var s: ptr<f32> = ptr<f32>(p)
    var e: ptr<f32> = ptr<f32>(u64(p) + n - 16)
    var a: f32 = s[1]
    var b: f32 = e[2]
    var c: f32 = a + b
    return c
}
""", "ends")  # fmt: skip
    assert code[:2] == ["vmovss xmm0, [rdi + 4]", "vmovss xmm1, [rdi + rsi - 8]"]


def test_an_element_address_and_a_view_of_a_view(tmp_path: Path) -> None:
    code = _asm(tmp_path, """
fn f(p: ptr<u64>, i: u64) -> u64 {
    var q: ptr<u64> = &p[i + 1]
    var r: ptr<u32> = ptr<u32>(q)
    var x: u32 = r[3]
    return u64(x)
}
""", "f")  # fmt: skip
    assert "[rdi + rsi*8 + 20]" in code[0] and not any(c.startswith(("lea", "add")) for c in code)


def test_check_lists_them(tmp_path: Path) -> None:
    path = tmp_path / "v.cl"
    path.write_text("""fn f(p: ptr<u8>, n: u64) -> u64 {
    var e: ptr<u64> = ptr<u64>(u64(p) + n - 16)
    return e[1]
}
""")
    result = CliRunner().invoke(app, ["check", str(path), "--target", "x86_64"])
    assert "e = p + n - 16" in result.output, result.output


@pytest.mark.parametrize(
    "body",
    [
        "var e: ptr<u8> = ptr<u8>(u64(p) + n)\n    n = 3\n    return u64(e[0])",  # n changes
        "var e: ptr<u8> = p\n    p += 1\n    return u64(e[0]) + u64(p[0])",  # p changes
        "var e: ptr<u8> = p\n    e += 1\n    return u64(e[0]) + u64(p[0])",  # e changes
        "var e: ptr<u8> = ptr<u8>(u64(p) + n)\n    return u64(e) - u64(p) + u64(e[0])",  # e is also a value
        "var e: ptr<u8> = ptr<u8>(u64(p) + n)\n    return u64(e[n])",  # two indexes, the same: n * 2
        "var e: ptr<u8> = ptr<u8>(u64(p) - n + n + n)\n    return u64(e[1])",
        "var e: ptr<u8> = ptr<u8>(u64(p) + n)\n    COUNT = 4\n    return u64(e[1]) + COUNT",  # a global written
        "var e: ptr<u16> = ptr<u16>(u64(p) + 2)\n    e[0] /= 7\n    return u64(p[2])",
        "var e: ptr<i8> = ptr<i8>(p)\n    var x: i64 = i64(e[5])\n    return u64(x)",  # the sign of e
        "var e: ptr<u32> = ptr<u32>(&p[4])\n    e[n - 2] += 5\n    return u64(p[8]) + u64(e[1])",
    ],
)
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_value_is_the_same(tmp_path: Path, body: str, target: str) -> None:
    """The same body, plain and with its pointers kept (@hot: never folded)."""
    fill = "\n".join(f"    B[{k}] = {(k * 37 + 130) % 256}\n    C[{k}] = {(k * 37 + 130) % 256}" for k in range(32))
    path = tmp_path / "v.cl"
    path.write_text(f"""
global B: [u8; 32]
global C: [u8; 32]
global COUNT: u64
fn folded(p: ptr<u8>, n: u64) -> u64 {{
    {body}
}}
@hot(e)
fn kept(p: ptr<u8>, n: u64) -> u64 {{
    {body}
}}
test "t" {{
{fill}
    assert(folded(B, 3) == kept(C, 3))
    var k: u64 = 0
    while (k < 32) {{
        assert(B[k] == C[k])
        k += 1
    }}
}}
""")
    result = CliRunner().invoke(app, ["test", str(path), "--target", target])
    assert result.exit_code == 0, result.output


def test_a_loop_keeps_its_single_register_address(tmp_path: Path) -> None:
    """e[i] in a loop, e = p + n: [e + i], not two additions per access."""
    code = _asm(tmp_path, """
fn sum(p: ptr<u8>, n: u64, m: u64) -> u64 {
    var e: ptr<u64> = ptr<u64>(u64(p) + n)
    var t: u64 = 0
    var i: u64 = 0
    while (i < m) {
        t += e[0]
        i += 1
    }
    return t
}
""", "sum")  # fmt: skip
    assert not any(re.search(r"\[rdi \+ rsi", c) for c in code)


# --- aarch64: a function that only calls at its end (#298, #319) ------------------------------


def _body(tmp_path: Path, source: str, function: str) -> list[str]:
    path = tmp_path / "v.cl"
    path.write_text(source)
    result = CliRunner().invoke(app, ["asm", str(path), "--target", "aarch64"])
    assert result.exit_code == 0, result.output
    found = re.search(rf"^{function}:\n(.*?)\.size", result.output, re.S | re.M)
    assert found is not None, result.output
    lines = [line.split("//")[0].strip() for line in found[1].splitlines()]
    return [line for line in lines if line and not line.startswith(".")]


SLOW = "fn slow(p: ptr<u8>, n: u64) {\n    p[n] = 1\n}\n"


def test_a_tail_call_alone_has_no_frame_and_moves_nothing(tmp_path: Path) -> None:
    source = SLOW + "fn f(p: ptr<u64>, n: u64) {\n    return tail slow(ptr<u8>(p), n)\n}\n"
    assert _body(tmp_path, source, "f") == ["b slow", "ret"]


def test_returns_are_direct_without_a_frame(tmp_path: Path) -> None:
    source = "fn f(n: u64) -> u64 {\n    if (n > 5) {\n        return 1\n    }\n    return n\n}\n"
    code = _body(tmp_path, source, "f")
    assert not any(c.startswith("b ") for c in code) and code.count("ret") == 3


def test_swapped_arguments_still_go_through_temporaries(tmp_path: Path) -> None:
    path = tmp_path / "v.cl"
    path.write_text("""
fn digits(a: u64, b: u64, c: u64) -> u64 {
    return a * 100 + b * 10 + c
}
fn turned(a: u64, b: u64, c: u64) -> u64 {
    return tail digits(c, a, b)
}
fn kept(a: u64, b: u64, c: u64) -> u64 {
    return tail digits(b, b, c)
}
fn both(a: u64, b: u64, c: u64) -> (u64, u64) {
    return (c + a, a * 10 + b)
}
test "t" {
    assert(turned(1, 2, 3) == 312)
    assert(kept(1, 2, 3) == 223)
    var x: u64 = 0
    var y: u64 = 0
    x, y = both(1, 2, 3)
    assert(x == 4)
    assert(y == 12)
}
""")
    result = CliRunner().invoke(app, ["test", str(path), "--target", "aarch64"])
    assert result.exit_code == 0, result.output


def test_two_results_save_no_register(tmp_path: Path) -> None:
    code = _body(tmp_path, "fn f(a: u64, b: u64) -> (u64, u64) {\n    return (b, a)\n}\n", "f")
    assert not any(re.search(r"\bx(19|29)\b", c) for c in code), code


def test_a_frame_stays_when_something_lives_in_it(tmp_path: Path) -> None:
    source = "fn f(n: u64) -> u64 {\n    var a: [u64; 4]\n    a[n] = 5\n    return a[n]\n}\n"
    assert any(c.startswith("stp x29, x30") for c in _body(tmp_path, source, "f"))


@pytest.mark.parametrize(
    ("value", "one"),
    [(0x0101010101010101, True), (0x00FF00FF00FF00FF, True), (0xFFFF0000FFFF, True), (0x123456789ABC, False)],
)
def test_a_repeated_constant_is_one_instruction(tmp_path: Path, value: int, *, one: bool) -> None:
    code = _body(tmp_path, f"fn f(n: u64) -> u64 {{\n    return n * {value}\n}}\n", "f")
    assert any(c.startswith("orr") for c in code) == one
    assert any(c.startswith("movk") for c in code) != one


def test_a_write_inside_a_while_is_seen(tmp_path: Path) -> None:
    """q = p, then p moves in the loop: q keeps its own register."""
    source = """fn f(p: ptr<u64>, n: u64) -> u64 {
    var q: ptr<u64> = p
    while (n > 0) {
        p += 1
        n -= 1
    }
    return q[0] + p[0]
}
"""
    path = tmp_path / "v.cl"
    path.write_text(source + 'global G: [u64; 4] = [1, 2, 30, 4]\ntest "t" {\n    assert(f(G, 2) == 31)\n}\n')
    for target in ("x86_64", "aarch64"):
        result = CliRunner().invoke(app, ["test", str(path), "--target", target])
        assert result.exit_code == 0, result.output
