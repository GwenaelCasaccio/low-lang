"""std.io (Writer, Reader, print) and std.file (whole files), without the libc (#287)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import testing
from cpu_lang.cli import app
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64, X86_64

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)
TARGETS = ["x86_64", pytest.param("aarch64", marks=needs_qemu)]

pytestmark = needs_cc


def _build(tmp_path: Path, source: str, target: str) -> list[str]:
    path, exe = tmp_path / "p.cl", tmp_path / "p"
    path.write_text(source)
    res = CliRunner().invoke(app, ["build", str(path), "-o", str(exe), "--target", target])
    assert res.exit_code == 0 and "sans libc" in res.output, res.output
    return [*(AARCH64 if target == "aarch64" else X86_64).runner, str(exe)]


def _run(cmd: list[str], data: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(cmd, input=data, capture_output=True, check=False, timeout=60)


WRITE = """import std.io

fn main() -> i32 {
    var buf: [u8; CAP]
    var w: Writer
    writer_init(&w, 1, slice(&buf[0], SIZE))
    var ok: u64 = 1
    for (var i: u64 = 0; i < 300; i += 1) {
        ok = ok & u64(write_u64(&w, i * i * i * i * i * i * i)) & u64(write_byte(&w, ' '))
        ok = ok & u64(write_i64(&w, 5 - i64(i))) & u64(write_str(&w, " texte assez long "))
        ok = ok & u64(write_f64(&w, f64(i) / 8.0)) & u64(write_str(&w, ""))
        ok = ok & u64(write_byte(&w, ' ')) & u64(write_f32(&w, f32(i) * 0.5)) & u64(write_byte(&w, '\\n'))
    }
    ok = ok & u64(writer_flush(&w)) & u64(writer_flush(&w))
    return i32(1 - ok)
}
"""


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("size", [0, 1, 7, 33, 100, 4096])
def test_a_writer_of_any_size(tmp_path: Path, target: str, size: int) -> None:
    source = WRITE.replace("CAP", str(max(size, 1))).replace("SIZE", str(size))
    run = _run(_build(tmp_path, source, target))
    assert run.returncode == 0
    assert run.stdout.decode().splitlines() == [
        f"{i**7} {5 - i} texte assez long {i / 8} {i * 0.5}" for i in range(300)
    ]


REFUSED = """import std.io

fn main() -> i32 {
    var fd: i64 = sys_openat(AT_FDCWD, "/dev/full", O_WRONLY, 0)
    var buf: [u8; 8]
    var w: Writer
    writer_init(&w, i32(fd), buf[..])
    if (write_u64(&w, 1234) == 0) {
        return 1
    }
    if (write_str(&w, "abcdef") != 0) {
        return 2
    }
    if (w.error != -28 || w.len != 4) {
        return 3
    }
    var more: bool = write_str(&w, "un texte plus long")
    var flushed: bool = writer_flush(&w)
    if (more != 0 || flushed != 0 || w.len != 4) {
        return 4
    }
    w.fd = 1
    if (write_str(&w, "un texte plus long") != 0 || writer_flush(&w) != 0 || w.len != 4) {
        return 6
    }
    w.error = 0
    more = write_str(&w, "!")
    flushed = writer_flush(&w)
    if (more == 0 || flushed == 0) {
        return 5
    }
    return 0
}
"""


@pytest.mark.parametrize("target", TARGETS)
def test_a_refused_write_is_told_and_loses_nothing(tmp_path: Path, target: str) -> None:
    run = _run(_build(tmp_path, REFUSED, target))
    assert (run.returncode, run.stdout) == (0, b"1234!")


PRINT = """import std.io

fn main() -> i32 {
    print("un")
    eprint("deux\\n")
    print("\\n")
    print_u64(18446744073709551615)
    print_i64(-9223372036854775807)
    print_f64(0.1)
    print_f32(0.1)
    sys_close(1)
    if (print("perdu") != 0) {
        return 1
    }
    return 0
}
"""


@pytest.mark.parametrize("target", TARGETS)
def test_print_is_immediate(tmp_path: Path, target: str) -> None:
    run = _run(_build(tmp_path, PRINT, target))
    assert run.returncode == 0 and run.stderr == b"deux\n"
    assert run.stdout.decode().split("\n") == [
        "un", "18446744073709551615", "-9223372036854775807", "0.1", "0.1", "",
    ]  # fmt: skip


LINES = """import std.io

fn main() -> i32 {
    var buf: [u8; 64]
    var r: Reader
    reader_init(&r, 0, buf[..])
    for (line in reader_lines(&r)) {
        print("[")
        print(line)
        print("]")
    }
    return r.error
}
"""


@pytest.mark.parametrize("target", TARGETS)
def test_lines(tmp_path: Path, target: str) -> None:
    cmd = _build(tmp_path, LINES, target)
    for text in ["", "\n", "a", "a\n", "\n\nx\n\n", "\n".join("y" * (k % 64) for k in range(200)), "z" * 63]:
        run = _run(cmd, text.encode())
        assert run.returncode == 0
        assert run.stdout.decode() == "".join(f"[{x}]" for x in text.splitlines()), text
    run = _run(cmd, b"court\n" + b"z" * 64 + b"\nencore\n")
    assert (run.returncode, run.stdout) == (1, b"[court]")  # READER_TOO_LONG
    folder = os.open("/", os.O_RDONLY)  # a descriptor read refuses
    bad = subprocess.run(cmd, stdin=folder, capture_output=True, check=False)
    os.close(folder)
    assert (bad.returncode, bad.stdout) == (256 - 21, b"")  # EISDIR


@pytest.mark.parametrize("target", TARGETS)
def test_a_line_that_comes_in_pieces(tmp_path: Path, target: str) -> None:
    cmd = _build(tmp_path, LINES, target)
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as run:
        assert run.stdin is not None and run.stdout is not None
        for c in b"une ligne\nune autre\nfin":
            run.stdin.write(bytes([c]))
        run.stdin.close()
        assert run.stdout.read() == b"[une ligne][une autre][fin]"


FILES = """import std.file

const SIZES: [u64; 4] = [1, 4095, 4096, 100000]

test "fichiers" {
    for (var k: u64 = 0; k < 4; k += 1) {
        var path: ptr<u8> = "DIR/f0"
        var name: [u8; 512]
        var i: u64 = 0
        while (path[i] != 0) {
            name[i] = path[i]
            i += 1
        }
        name[i] = 0
        name[i - 1] = u8(48 + k)
        var (p: ptr<u8>, n: i64) = file_map(name)
        assert(n == i64(SIZES[k]))
        assert(p[0] == 'a')
        if (k != 0) {
            assert(p[n - 1] == 'z')
        }
        assert(p[n] == 0)
        p[0] = 'b'                                  // ces pages sont à nous, pas au fichier
        file_unmap(p, n)
    }
    var (none: ptr<u8>, e: i64) = file_map("/nonexistent/x")
    assert(e == -2)
    assert(u64(none) == 0)
    var (dir: ptr<u8>, d: i64) = file_map("/")
    assert(d == -21)                                // EISDIR
    var (empty: ptr<u8>, z: i64) = file_map("DIR/vide")
    assert(z == 0)
    assert(empty[0] == 0)
    file_unmap(empty, z)
    var (proc: ptr<u8>, m: i64) = file_map("/proc/self/stat")     // taille annoncée : 0
    assert(m > 10)
    file_unmap(proc, m)
}
"""


@pytest.mark.parametrize("target", TARGETS)
def test_whole_files(tmp_path: Path, target: str) -> None:
    for k, n in enumerate([1, 4095, 4096, 100000]):
        (tmp_path / f"f{k}").write_bytes((b"a" + b"-" * n)[: n - 1 or 1] + (b"z" if n > 1 else b""))
    (tmp_path / "vide").write_bytes(b"")
    path = tmp_path / "files.cl"
    path.write_text(FILES.replace("DIR", str(tmp_path)))
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes
    assert (tmp_path / "f3").read_bytes()[:1] == b"a"


STDIN = """import std.file
import std.io

fn main() -> i32 {
    var (p: ptr<u8>, n: i64) = file_read(0)
    if (n < 0) {
        return 1
    }
    print(slice(p, u64(n)))
    return i32(p[n])
}
"""


@pytest.mark.parametrize("target", TARGETS)
def test_the_whole_input(tmp_path: Path, target: str) -> None:
    cmd = _build(tmp_path, STDIN, target)
    for n in (0, 5, 65535, 65536, 300001):
        data = bytes(97 + k % 26 for k in range(n))
        run = _run(cmd, data)
        assert run.returncode == 0 and run.stdout == data, n
