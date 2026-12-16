"""#294: the harness of `cpu-lang test`, written in cpu-lang, without a C compiler nor the libc."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import harness, testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64, TARGETS

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.cc, AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
both = pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])


def _run(tmp_path: Path, source: str, target: str) -> tuple[list[testing.Outcome], str]:
    path = tmp_path / "t.cl"
    path.write_text(source)
    outcomes, diags, output = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return outcomes, output


ALONE = """import std.sys

fn copy_u8(x: u64) -> u64 {                  // un nom du harnais aussi
    return x + 1
}

@data(a.len = 5, b = 3, x = 2)
fn past(a: slice<u8>, b: u64, x: f64) -> u64 {
    return u64(a[b + 2])
}

@data(a.len = 5, b = 3)
fn inside(a: slice<u8>, b: u64) -> u64 {
    return u64(a[b + 1])
}

@bounds(check)
fn at(a: slice<u64>, i: u64) -> u64 {
    return a[i]
}

test "passe" {
    assert(copy_u8(1) == 2)
}

test "écrit sans fin de ligne" {
    sys_write(1, "exit 1 0", 8)
    sys_write(2, "line 3", 6)
}

test "faux" {
    var x: u64 = copy_u8(1)
    assert(x == 3)
}

test "plante" {
    var p: ptr<u64> = ptr<u64>(8)
    assert(p[0] == 0)
}

test "borne" {
    var a: [u64; 4]
    a[0] = 1
    assert(at(a[..], 4) == 0)
}

test "sort" {
    sys_exit_group(7)
}

test "encore" {
    assert(copy_u8(2) == 3)
}
"""


@both
def test_each_way_a_test_ends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str) -> None:
    """With as, ld and the emulator alone in the PATH: no C compiler."""
    machine = TARGETS[target]
    tools = tmp_path / "bin"
    tools.mkdir()
    for tool in (machine.assemble[0], machine.linker, *machine.emulator[:1]):
        (tools / tool).symlink_to(shutil.which(tool) or tool)
    monkeypatch.setenv("PATH", str(tools))
    outcomes, output = _run(tmp_path, ALONE, target)
    assert [(o.name, o.ok, o.detail) for o in outcomes] == [
        ("passe", True, ""),
        ("écrit sans fin de ligne", True, ""),
        ("faux", False, "ligne 33 : assert(x == 3)"),
        ("plante", False, "signal 11 (plantage)"),
        ("borne", False, "ligne 19 : indice 4 hors de la tranche (longueur 4), bounds(check)"),
        ("sort", False, "ligne 0 : assert(?)"),
        ("encore", True, ""),
        ("@data past", False, "accès après la fin de 'a' (a.len = 5), 0 o plus loin"),
        ("@data inside", True, ""),
    ]
    assert output == "exit 1 0"


LIBC = """import std.libc

test "tampon de la libc" {
    printf("sans fin de ligne")
}

test "abort" {
    printf("perdu")
    abort()
}

test "alloue" {
    var p: ptr<u8> = malloc(100)
    p[99] = 7
    printf(" %d", i32(p[99]))
    assert(p[99] == 8)
}
"""


@both
def test_a_program_that_calls_the_libc(tmp_path: Path, target: str) -> None:
    outcomes, output = _run(tmp_path, LIBC, target)
    assert [(o.ok, o.detail) for o in outcomes] == [
        (True, ""),
        (False, "signal 6 (plantage)"),
        (False, "ligne 16 : assert(p[99] == 8)"),
    ]
    assert output == "sans fin de ligne 7"  # abort empties nothing, as in C


def test_a_missing_tool_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    path = tmp_path / "t.cl"
    path.write_text(LIBC)
    with pytest.raises(testing.TestError, match=r"cc introuvable : le programme appelle la libc \(malloc\)"):
        testing.run(path)
    path.write_text(ALONE)
    with pytest.raises(testing.TestError, match="as introuvable"):
        testing.run(path)


def test_only_the_harness_names_are_seen_by_the_linker() -> None:
    seen = {line.split()[1] for line in harness.engine("x86_64").splitlines() if line.strip().startswith(".globl ")}
    assert seen == {"cl_bounds", "cl_lengths", "cl_shape", "cl_misaligned", "cl_place", "cl_main"}
