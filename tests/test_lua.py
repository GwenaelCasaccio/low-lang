"""Plan B, H5: a Lua subset (examples/lua/luac.py) run by examples/luavm.cl."""

from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from .conftest import EXAMPLES

LUA = EXAMPLES / "lua"
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")


def _luac() -> ModuleType:
    spec = importlib.util.spec_from_file_location("luac", LUA / "luac.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["luac"] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


luac = _luac()


@pytest.fixture(scope="module")
def luavm(tmp_path_factory: pytest.TempPathFactory) -> Path:
    exe = tmp_path_factory.mktemp("luavm") / "luavm"
    cli = Path(sys.executable).parent / "cpu-lang"
    subprocess.run([str(cli), "build", str(EXAMPLES / "luavm.cl"), "-o", str(exe)], check=True, capture_output=True)
    return exe


def _run(luavm: Path, src: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    bc = tmp_path / "p.lbc"
    bc.write_bytes(luac.compile_lua(src).to_bytes())
    return subprocess.run([str(luavm), str(bc)], capture_output=True, text=True, check=False)


@needs_cc
def test_the_whole_subset(luavm: Path, tmp_path: Path) -> None:
    src = (LUA / "features.lua").read_text()
    expected = [m.group(1) for line in src.splitlines() if (m := re.search(r"print\(.*--\s*(\S+)", line))]
    r = _run(luavm, src, tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.split() == expected


@needs_cc
@pytest.mark.parametrize(
    ("src", "out"),
    [
        ("local function fib(n)\n if n < 2 then return n end\n return fib(n - 1) + fib(n - 2)\nend\n"
         "print(fib(20))", "6765"),
        ("local s = 0\nfor i = 1, 100 do s = s + i end\nprint(s)", "5050"),
        ("local t = {}\nfor i = 1, 1000 do t[i] = i end\nlocal s = 0\nfor i = 1, #t do s = s + t[i] end\nprint(s)",
         "500500"),
    ],
)  # fmt: skip
def test_programs(luavm: Path, tmp_path: Path, src: str, out: str) -> None:
    r = _run(luavm, src, tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.split() == [out]


@needs_cc
@pytest.mark.parametrize(
    ("src", "why"),
    [
        ("local t = nil\nprint(t + 1)", "arithmétique"),
        ("local t = {}\nlocal x = t < 1\n", None),  # refused by the compiler: no computed boolean
        ("local t = {}\nt[3] = 1", "clé"),
        ("local t = 1\nprint(t[1])", "indexation"),
        ("local function f(n)\n return f(n + 1)\nend\nprint(f(1))", "trop d'appels"),
    ],
)
def test_errors_stop_the_vm(luavm: Path, tmp_path: Path, src: str, why: str | None) -> None:
    if why is None:
        with pytest.raises(luac.LuaError):
            luac.compile_lua(src)
        return
    r = _run(luavm, src, tmp_path)
    assert r.returncode == 1
    assert why in r.stdout


@pytest.mark.parametrize(
    ("src", "msg"),
    [
        ('print("a")', "pas de chaînes"),
        ("local function f()\n local function g() end\nend", "premier niveau"),
        ("print(x)", "variable inconnue"),
        ("local a = 1\nlocal b = a and 2", "and / or"),
        ("local a = 7 % 2", "%"),
        ("local function f(a) end\nf(1, 2)", "prend 1 argument"),
    ],
)
def test_the_compiler_refuses_what_is_outside(src: str, msg: str) -> None:
    with pytest.raises(luac.LuaError, match=re.escape(msg)):
        luac.compile_lua(src)


def test_luac_gives_the_bytecode_simulated_in_luavm() -> None:
    bc = luac.compile_lua((LUA / "fib.lua").read_text())
    text = (EXAMPLES / "luavm.cl").read_text()
    for name, values in (("FIB_K", bc.consts), ("FIB_F", bc.entries), ("FIB_CODE", bc.code)):
        body = text.split(f"const {name}:", 1)[1].split("]", 2)[1]
        assert [int(x, 0) for x in re.findall(r"0x[0-9a-f]+|\d+", body)] == values, name


def test_assignment_reads_before_it_writes() -> None:
    """`a = b * c + a`: the product goes to a temporary, only the last instruction writes a."""
    bc = luac.compile_lua("local a = 1\nlocal b = 2\nlocal c = 3\na = b * c + a\nprint(a)")
    ops = [luac.OPS[w & 255] for w in bc.code]
    assert ops == ["KSET", "KSET", "KSET", "MULVV", "ADDVV", "PRINT", "RET0"]
    mul, add = bc.code[3], bc.code[4]
    assert (mul >> 8) & 255 != 1  # the product: not into a (slot 1)
    assert (add >> 8) & 255 == 1  # the sum: into a
