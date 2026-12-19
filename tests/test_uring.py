"""#207: std.uring, io_uring requests awaited by async fns (#206); examples/uring.cl."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import cli, codegen, testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64

from .conftest import EXAMPLES, compile_ok

URING = EXAMPLES.parent / "src" / "cpu_lang" / "lib" / "std" / "uring.cl"
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
TARGETS = [
    "x86_64",
    pytest.param("aarch64", marks=pytest.mark.skipif(shutil.which(AARCH64.cc) is None, reason="cc aarch64")),
]
LINE = re.compile(r"^(read|io_uring k=\d+) octets (\d+) ns (\d+) Mo/s (\d+) ns/morceau (\d+) enter (\d+)$")


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
def test_four_reads_in_flight_give_the_bytes_of_read(target: str) -> None:
    # under qemu-user (aarch64 here) io_uring is refused: the test checks read alone
    outcomes, diags, _ = testing.run(URING, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


@needs_cc
def test_the_example_reads_the_whole_file_each_way(tmp_path: Path) -> None:
    exe = tmp_path / "uring"
    cli.build(EXAMPLES / "uring.cl", exe, obj=False, debug=False, uarch=None, target=None, overflow_check=False)
    data = bytes(range(256)) * 1000 + b"fin"  # not a whole number of chunks
    (tmp_path / "in").write_bytes(data)
    done = subprocess.run([str(exe), str(tmp_path / "in"), "4096"], capture_output=True, check=False, timeout=60)
    if done.returncode == 3:
        pytest.skip("io_uring refusé par le noyau")
    assert done.returncode == 0, done.stderr
    rows = [LINE.match(line) for line in done.stdout.decode().splitlines()]
    assert all(rows), done.stdout
    names = [m.group(1) for m in rows if m]
    assert names == ["read", "io_uring k=1", "io_uring k=2", "io_uring k=4", "io_uring k=8"]
    assert {int(m.group(2)) for m in rows if m} == {len(data)}
    chunks = -(-len(data) // 4096)
    enters = {m.group(1): int(m.group(6)) for m in rows if m}
    assert enters["io_uring k=8"] < enters["io_uring k=1"] <= chunks + 1  # one call per round, not per read
    bad = subprocess.run([str(exe), str(tmp_path / "absent"), "4096"], capture_output=True, check=False)
    assert bad.returncode == 1 and b"ouverture impossible" in bad.stderr


def test_the_reader_frame_holds_the_read_it_awaits() -> None:
    asm = codegen.generate(compile_ok((EXAMPLES / "uring.cl").read_text(), base=EXAMPLES))
    assert "# async uring_read : 2 await ; poll(&t) rend Option<i64>" in asm
    assert "# async reader : 1 await ; poll(&t) rend bool (vrai : fini)" in asm
    assert "\nreader__task:" in asm
