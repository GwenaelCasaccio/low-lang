"""Chained access through pointer fields (p[i].next[j].x) and addresses (&x, &p[i], &p[i].f)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, testing
from cpu_lang.ir import Level

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SRC = """
struct Node {
    value: i64
    next: ptr<Node>
    kids: ptr<u32>
}

global NODES: [Node; 4]
global KIDS: [u32; 4] = [10, 20, 30, 40]
global hits: u64 = 0

fn second(p: ptr<Node>, i: u64) -> i64 {
    return p[i].next[0].value
}

fn third(p: ptr<Node>) -> i64 {
    var v: i64 = p[0].next[0].next[0].value
    if (p[1].next[0].value > 0) {
        v += 1000
    }
    return v
}

fn kid(p: ptr<Node>, i: u64, j: u64) -> u32 {
    return p[i].kids[j]
}

fn set_kid(p: ptr<Node>, i: u64, j: u64, x: u32) {
    p[i].kids[j] = x
}

fn bump(c: ptr<u64>) {
    c[0] += 1
}

fn swap(a: ptr<u64>, b: ptr<u64>) {
    var t: u64 = a[0]
    a[0] = b[0]
    b[0] = t
}

fn counted(n: u64) -> u64 {
    var count: u64 = 0
    var i: u64 = 0
    while (i < n) {
        bump(&count)
        i += 1
    }
    return count
}

fn swapped(x: u64, y: u64) -> u64 {
    var a: u64 = x
    swap(&a, &y)
    return a * 100 + y
}

fn field_addr(p: ptr<Node>, i: u64) -> i64 {
    var q: ptr<i64> = &p[i].value
    q[0] = 77
    return p[i].value
}

fn global_bump() -> u64 {
    bump(&hits)
    bump(&hits)
    return hits
}

test "chaînes et adresses" {
    NODES[0].value = 1
    NODES[1].value = 2
    NODES[2].value = 3
    NODES[0].next = &NODES[1]
    NODES[1].next = &NODES[2]
    NODES[2].next = &NODES[0]
    NODES[0].kids = KIDS
    assert(second(NODES, 0) == 2)
    assert(second(NODES, 2) == 1)
    assert(third(NODES) == 1003)
    assert(kid(NODES, 0, 2) == 30)
    set_kid(NODES, 0, 3, 99)
    assert(KIDS[3] == 99)
    assert(counted(5) == 5)
    assert(swapped(3, 4) == 403)
    assert(field_addr(NODES, 2) == 77)
    assert(global_bump() == 2)
}
"""

FUNCS = SRC.split("test ", maxsplit=1)[0]


def _texts(name: str) -> list[str]:
    f = compile_ok(FUNCS).function(name)
    assert f is not None
    return [codegen.instr_text(i) for i in f.code()[0]]


def _errors(src: str) -> list[str]:
    _, diags = compile_source(src)
    return [d.message for d in diags if d.level is Level.ERROR]


@needs_cc
def test_runs(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_each_link_is_a_dependent_load() -> None:
    assert _texts("third")[:3] == ["mov rax, [rdi + 8]", "mov rcx, [rax + 8]", "mov rax, [rcx]"]


def test_an_addressed_variable_lives_in_the_frame() -> None:
    f = compile_ok(FUNCS).function("counted")
    assert f is not None
    code = f.code()[0]
    lea = next(i for i in code if i.mnemonic == "lea")
    assert codegen.instr_text(lea) == "lea rdi, [rsp]"
    assert lea.origin is not None and "'count' vit en mémoire" in lea.origin


def test_an_addressed_parameter_is_copied_to_the_frame() -> None:
    f = compile_ok(FUNCS).function("swapped")
    assert f is not None
    origins = [i.origin or "" for i in f.code()[0]]
    assert any("'y' : son adresse est prise (&y) : copié de rsi dans la pile" in o for o in origins)


def test_address_of_a_field_is_a_lea() -> None:
    assert _texts("field_addr")[:2] == ["lea rcx, [rsi + rsi*2]", "lea rax, [rdi + rcx*8]"]


def test_self_referencing_struct() -> None:
    assert not _errors("struct N {\n    v: u64\n    next: ptr<N>\n}\n")


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("    var x: u64 = p[0].value[1]\n", "n'est pas un pointeur"),
        ("    var q: ptr<u32> = &p[0].value\n", "pointe sur i64"),
        ("    var q: u32 = &p[0].value\n", "une adresse (64 bits)"),
    ],
)
def test_errors(body: str, message: str) -> None:
    src = FUNCS.split("global NODES")[0] + "fn f(p: ptr<Node>) {\n" + body + "}\n"
    errors = _errors(src)
    assert any(message in e for e in errors), errors
