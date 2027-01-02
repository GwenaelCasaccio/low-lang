"""#947: std.args, the command line read one argument at a time (click's forms)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.target import AARCH64

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)

ARGS = """\
import std.args
import std.str

// un argv fait à la main : les mots séparés par des espaces (un mot vide : "")
fn make(text: ptr<u8>, n: u64, argv: ptr<u64>) -> u64 {
    var argc: u64 = 0
    var start: u64 = 0
    for (var i: u64 = 0; i <= n; i += 1) {
        if (i == n || text[i] == 32) {
            text[i] = 0
            argv[argc] = u64(&text[start])
            argc += 1
            start = i + 1
        }
    }
    argv[argc] = 0
    return argc
}

test "args" {
    var words: slice<u8> = "prog -vq --uarch=gracemont file.cl -o out -Ofast --jobs 4 -- -x -"
    var text: [u8; 128]
    for (var j: u64 = 0; j < words.len; j += 1) {
        text[j] = words[j]
    }
    var argv: [u64; 32]
    var argc: u64 = make(&text[0], words.len, &argv[0])
    var a: Args
    args_init(&a, argc, ptr<ptr<u8>>(&argv[0]))
    assert(args_next(&a) == ARG_SHORT)
    assert(args_is(&a, "v"))
    assert(args_next(&a) == ARG_SHORT)
    assert(args_is(&a, "q"))
    assert(args_next(&a) == ARG_LONG)
    assert(args_is(&a, "uarch"))
    assert(args_value(&a))
    assert(str_eq(a.value, "gracemont"))
    assert(args_next(&a) == ARG_POS)
    assert(str_eq(a.value, "file.cl"))
    assert(args_next(&a) == ARG_SHORT)
    assert(args_is(&a, "o"))
    assert(args_value(&a))
    assert(str_eq(a.value, "out"))
    assert(args_next(&a) == ARG_SHORT)
    assert(args_is(&a, "O"))
    assert(args_value(&a))
    assert(str_eq(a.value, "fast"))
    assert(args_next(&a) == ARG_LONG)
    assert(args_is(&a, "jobs"))
    var (jobs: u64, ok: u64) = args_u64(&a)
    assert(ok == 1)
    assert(jobs == 4)
    assert(args_next(&a) == ARG_POS)
    assert(str_eq(a.value, "-x"))
    assert(args_next(&a) == ARG_POS)
    assert(str_eq(a.value, "-"))
    assert(args_next(&a) == ARG_END)
    var more: bool = args_value(&a)
    assert(more == 0)
}

test "a value missing, a bad number, long with =" {
    var words: slice<u8> = "prog --n=x12 --n= -j"
    var text: [u8; 64]
    for (var j: u64 = 0; j < words.len; j += 1) {
        text[j] = words[j]
    }
    var argv: [u64; 16]
    var argc: u64 = make(&text[0], words.len, &argv[0])
    var a: Args
    args_init(&a, argc, ptr<ptr<u8>>(&argv[0]))
    assert(args_next(&a) == ARG_LONG)
    var (v: u64, ok: u64) = args_u64(&a)
    assert(ok == 0)
    assert(args_next(&a) == ARG_LONG)
    assert(args_is(&a, "n"))
    assert(a.has_value == 1)
    assert(a.value.len == 0)
    assert(args_next(&a) == ARG_SHORT)
    assert(args_is(&a, "j"))
    var got: bool = args_value(&a)
    assert(got == 0)
    assert(args_next(&a) == ARG_END)
}
"""


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_the_forms_of_click(tmp_path: Path, target: str) -> None:
    path = tmp_path / "args.cl"
    path.write_text(ARGS)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not diags, diags
    assert len(outcomes) == 2 and all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]
