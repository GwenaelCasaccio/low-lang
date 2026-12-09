"""ptr<ptr<T>>: arrays of strings, argv, tables of pointers."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import parser, testing
from cpu_lang.cli import app
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SRC = r"""
import std.str

global WORDS: [ptr<u8>; 3]

fn longest(words: ptr<ptr<u8>>, n: u64) -> u64 {
    var best: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var w: ptr<u8> = words[i]
        var len: u64 = str_len(w)
        if (len > best) {
            best = len
        }
        i += 1
    }
    return best
}

test "ptr<ptr<u8>>" {
    WORDS[0] = "un"
    WORDS[1] = "trois"
    WORDS[2] = "deux"
    assert(longest(WORDS, 3) == 5)
    var pp: ptr<ptr<u8>> = WORDS
    var second: ptr<u8> = pp[1]
    assert(second[0] == 116)
    assert(size_of(ptr<ptr<u8>>) == 8)
    var raw: ptr<u8> = ptr<u8>(pp)
    var back: ptr<ptr<u8>> = ptr<ptr<u8>>(raw)
    var third: ptr<u8> = back[2]
    assert(third[1] == 101)
}
"""

ARGS = r"""
import std.str

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    var n: u64 = u64(argc)
    var i: u64 = 1
    while (i < n) {
        var a: ptr<u8> = argv[i]
        str_print(a, str_len(a))
        str_print("\n", 1)
        i += 1
    }
    return argc
}
"""


@needs_cc
def test_runs(tmp_path: Path) -> None:
    path = tmp_path / "pp.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


@needs_cc
def test_main_reads_argv(tmp_path: Path) -> None:
    src, exe = tmp_path / "args.cl", tmp_path / "args"
    src.write_text(ARGS)
    res = CliRunner().invoke(app, ["build", str(src), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    run = subprocess.run([str(exe), "un", "deux mots"], capture_output=True, text=True, check=False)
    assert run.stdout == "un\ndeux mots\n"
    assert run.returncode == 3  # argc


def test_nested_pointer_types_parse() -> None:
    f = parser.parse("fn f(p: ptr<ptr<ptr<f32>>>) -> u64 {\n    return size_of(ptr<ptr<u8>>)\n}\n").functions[0]
    assert f.params[0].kind == "ptr<ptr<ptr<f32>>>"


def test_unbalanced_cast() -> None:
    with pytest.raises(ParseError):
        parser.parse("fn f(p: ptr<u8>) {\n    var q: ptr<u8> = ptr<ptr<u8>(p)\n}\n")
