"""#947: std.proc, a program launched and waited for without the libc (clone, execve, wait4, ppoll)."""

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
needs_sh = pytest.mark.skipif(shutil.which("sh") is None or not Path("/bin/sh").exists(), reason="/bin/sh absent")

PROC = """\
import std.proc
import std.str

// sh -c script, sans environnement : PATH vaut alors /bin:/usr/bin (os.defpath)
fn run_sh(script: slice<u8>, input: slice<u8>, out: ptr<Vec<u8>>, err: ptr<Vec<u8>>, h: ptr<Heap>) -> i64 {
    var c: Cmd
    var none: ?ptr<ptr<u8>> = 0
    cmd_init(&c, none)
    cmd_arg(&c, h, "sh")
    cmd_arg(&c, h, "-c")
    cmd_arg(&c, h, script)
    vec_init(u8, out)
    vec_init(u8, err)
    var code: i64 = proc_run(&c, input, out, err, h)
    cmd_free(&c, h)
    return code
}

fn same(v: ptr<Vec<u8>>, want: slice<u8>) -> bool {
    var s: slice<u8> = vec_slice(u8, v)
    return str_eq(s, want)
}

test "exit code, stdout and stderr" {
    var h: Heap
    heap_init(&h, 1 << 30)
    var out: Vec<u8>
    var err: Vec<u8>
    assert(run_sh("echo salut; echo oups >&2; exit 3", "", &out, &err, &h) == 3)
    assert(same(&out, "salut\\n"))
    assert(same(&err, "oups\\n"))
    assert(run_sh("true", "", &out, &err, &h) == 0)
    assert(out.len == 0)
}

test "killed by a signal: minus the signal" {
    var h: Heap
    heap_init(&h, 1 << 30)
    var out: Vec<u8>
    var err: Vec<u8>
    assert(run_sh("kill -9 $$", "", &out, &err, &h) == -9)
}

test "input written then closed" {
    var h: Heap
    heap_init(&h, 1 << 30)
    var out: Vec<u8>
    var err: Vec<u8>
    assert(run_sh("cat; echo fin", "abc", &out, &err, &h) == 0)
    assert(same(&out, "abcfin\\n"))
    assert(run_sh("exec 0<&-; exit 0", "jamais lu", &out, &err, &h) == 0)
}

test "both pipes full at once" {
    var h: Heap
    heap_init(&h, 1 << 30)
    var out: Vec<u8>
    var err: Vec<u8>
    assert(run_sh("head -c 300000 /dev/zero >&2; head -c 200000 /dev/zero", "", &out, &err, &h) == 0)
    assert(out.len == 200000)
    assert(err.len == 300000)
}

test "a program not found exits with 127" {
    var h: Heap
    heap_init(&h, 1 << 30)
    var c: Cmd
    var none: ?ptr<ptr<u8>> = 0
    cmd_init(&c, none)
    assert(cmd_arg(&c, &h, "cpu-lang-absent-947"))
    var nul: [u8; 3]
    nul[0] = 97
    nul[1] = 0
    nul[2] = 98
    var cut: bool = cmd_arg(&c, &h, nul[0..3])
    assert(cut == 0)
    var out: Vec<u8>
    var err: Vec<u8>
    vec_init(u8, &out)
    vec_init(u8, &err)
    assert(proc_run(&c, "", &out, &err, &h) == 127)
    cmd_free(&c, &h)
}

test "the environment given, PATH searched in it" {
    var h: Heap
    heap_init(&h, 1 << 30)
    var text: [u8; 64]
    var words: slice<u8> = "PATH=/nonexistent::/bin:/usr/bin"
    for (var j: u64 = 0; j < words.len; j += 1) {
        text[j] = words[j]
    }
    text[words.len] = 0
    var more: slice<u8> = "X=42"
    for (var j: u64 = 0; j < more.len; j += 1) {
        text[words.len + 1 + j] = more[j]
    }
    text[words.len + 1 + more.len] = 0
    var env: [u64; 3]
    env[0] = u64(&text[0])
    env[1] = u64(&text[words.len + 1])
    env[2] = 0
    var c: Cmd
    var given: ?ptr<ptr<u8>> = ptr<ptr<u8>>(&env[0])
    cmd_init(&c, given)
    assert(cmd_arg(&c, &h, "sh"))
    assert(cmd_arg(&c, &h, "-c"))
    assert(cmd_arg(&c, &h, "echo $X"))
    var out: Vec<u8>
    var err: Vec<u8>
    vec_init(u8, &out)
    vec_init(u8, &err)
    assert(proc_run(&c, "", &out, &err, &h) == 0)
    assert(same(&out, "42\\n"))
    cmd_free(&c, &h)
}

test "spawn and wait apart" {
    var h: Heap
    heap_init(&h, 1 << 30)
    var c: Cmd
    var none: ?ptr<ptr<u8>> = 0
    cmd_init(&c, none)
    assert(cmd_arg(&c, &h, "/bin/sh"))
    assert(cmd_arg(&c, &h, "-c"))
    assert(cmd_arg(&c, &h, "exit 5"))
    var p: Proc
    assert(proc_spawn(&p, &c, 0, &h) == 0)
    assert(p.fd_in == -1)
    assert(p.fd_out == -1)
    assert(proc_wait(&p) == 5)
    cmd_free(&c, &h)
}
"""


@needs_cc
@needs_sh
@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_programs_run_and_waited_for(tmp_path: Path, target: str) -> None:
    """Under qemu-user the children are the host's /bin/sh, run by the kernel (execve goes through)."""
    path = tmp_path / "proc.cl"
    path.write_text(PROC)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not diags, diags
    assert len(outcomes) == 7 and all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]
