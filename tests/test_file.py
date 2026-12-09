"""std.file: whole files, and a buffered reader of lines (stdin)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import testing
from cpu_lang.cli import app
from cpu_lang.ir import Level

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SRC = r"""
import std.file

const PATH = "PATH_HERE"

test "fichiers" {
    // écrire un fichier : 3 lignes, dont une de 100000 octets (plus longue que le tampon)
    var fd: i32 = open(PATH, 577, 420)            // O_WRONLY | O_CREAT | O_TRUNC, 0644
    assert(fd >= 0)
    write(fd, "un\ndeux\n", 8)
    var big: ptr<u8> = alloc_u8(100000)
    var k: u64 = 0
    while (k < 100000) {
        big[k] = 120
        k += 1
    }
    write(fd, big, 100000)
    write(fd, "\nfin", 4)
    close(fd)

    var (all: ptr<u8>, n: u64) = read_file(PATH)
    assert(n == 100012)
    assert(all[3] == 100)
    assert(all[n] == 0)
    free(all)

    var r: Reader
    fd = open(PATH, 0)
    reader_init(&r, fd)
    var (l1: ptr<u8>, n1: u64) = reader_line(&r)
    assert(n1 == 2)
    assert(l1[1] == 110)
    var (l2: ptr<u8>, n2: u64) = reader_line(&r)
    assert(n2 == 4)
    var (l3: ptr<u8>, n3: u64) = reader_line(&r)
    assert(n3 == 100000)
    assert(l3[99999] == 120)
    var (l4: ptr<u8>, n4: u64) = reader_line(&r)
    assert(n4 == 3)
    assert(l4[2] == 110)
    var (l5: ptr<u8>, n5: u64) = reader_line(&r)
    assert(u64(l5) == 0)
    reader_free(&r)
    close(fd)

    var (none: ptr<u8>, z: u64) = read_file("/nonexistent/x")
    assert(u64(none) == 0)
}
"""

WC = r"""
import std.file

extern fn printf(fmt: ptr<u8>, ...) -> i32

// lignes et octets de l'entrée standard (sans les \n), comme wc -l
fn main() -> i32 {
    var r: Reader
    reader_init(&r, 0)
    var lines: u64 = 0
    var bytes: u64 = 0
    var (line: ptr<u8>, n: u64) = reader_line(&r)
    while (u64(line) != 0) {
        lines += 1
        bytes += n
        line, n = reader_line(&r)
    }
    printf("%lu %lu\n", lines, bytes)
    reader_free(&r)
    return 0
}
"""


@needs_cc
def test_files(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text(SRC.replace("PATH_HERE", str(tmp_path / "lignes.txt")))
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


@needs_cc
@pytest.mark.parametrize(
    ("given", "expected"),
    [("a\nbb\nccc", "3 6\n"), ("", "0 0\n"), ("\n\n", "2 0\n"), ("x" * 200_000 + "\n", "1 200000\n")],
)
def test_lines_of_stdin(tmp_path: Path, given: str, expected: str) -> None:
    src, exe = tmp_path / "wc.cl", tmp_path / "wc"
    src.write_text(WC)
    res = CliRunner().invoke(app, ["build", str(src), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    run = subprocess.run([str(exe)], input=given, capture_output=True, text=True, check=False)
    assert run.stdout == expected
