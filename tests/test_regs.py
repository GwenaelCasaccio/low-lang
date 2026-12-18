"""@regs(v, d) before an if or a loop (#530): copies of their own for the block (regsplit.py)."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.parser import ParseError
from cpu_lang.target import TARGETS

BOTH = pytest.mark.parametrize("target", ["x86_64", "aarch64"])

SOURCE = """\
fn sum_until(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var keep: u64 = a[0] * 3
    var i: u64 = 0
    @regs(s, i)
    while (i < n) {
        s += a[i]
        if (s > 1000000) {
            break
        }
        i += 1
    }
    return s + keep + i
}

fn inner_if(a: ptr<u64>, n: u64) -> u64 {
    var t: u64 = 0
    var j: u64 = 0
    while (j < n) {
        @regs(t)
        if (a[j] > 5) {
            t += a[j]
            if (t > 100) {
                break
            }
        } else {
            j += 1
            continue
        }
        j += 1
    }
    return t + j
}

fn counted(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 1
    @regs(s)
    for (var k: u64 = 0; k < n; k += 1) {
        s = s * 3 + a[k]
    }
    return s
}

fn odd_sum(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    @regs(s, i)
    do {
        i += 1
        if ((a[i - 1] & 1) == 0) {
            continue
        }
        s += a[i - 1]
    } while (i < n)
    return s * 2 + i
}

@inline
fn first_big(a: ptr<u64>, n: u64, limit: u64) -> u64 {
    var i: u64 = 0
    @regs(i)
    while (i < n) {
        if (a[i] > limit) {
            return i
        }
        i += 1
    }
    return n
}

fn uses_inline(a: ptr<u64>, n: u64) -> u64 {
    var k: u64 = first_big(a, n, 20)
    return k * 10 + n
}

fn pressure(a: ptr<u64>, n: u64) -> u64 {
    var v0: u64 = a[0]
    var v1: u64 = a[1]
    var v2: u64 = a[2]
    var v3: u64 = a[3]
    var v4: u64 = a[4]
    var v5: u64 = a[5]
    var v6: u64 = a[6]
    var v7: u64 = a[7]
    var v8: u64 = a[0] + 1
    var v9: u64 = a[1] + 1
    var v10: u64 = a[2] + 1
    var v11: u64 = a[3] + 1
    var v12: u64 = a[4] + 1
    var v13: u64 = a[5] + 1
    var x: u64 = 0
    var i: u64 = 0
    while (i < n) {
        v0 = v0 + v1 + v2
        v1 = v1 + v2 + v3
        v2 = v2 + v3 + v4
        v3 = v3 + v4 + v5
        v4 = v4 + v5 + v6
        v5 = v5 + v6 + v7
        v6 = v6 + v7 + v8
        v7 = v7 + v8 + v9
        v8 = v8 + v9 + v10
        v9 = v9 + v10 + v11
        v10 = v10 + v11 + v12
        v11 = v11 + v12 + v13
        v12 = v12 + v13 + v0
        v13 = v13 + v0 + v1
        i += 1
    }
    var d: u64 = a[i & 7]
    @regs(x, d)
    while (d < 1000) {
        x = x * 7 + d
        d = d * 2 + 1
    }
    return x + v0 + v1 + v2 + v3 + v4 + v5 + v6 + v7 + v8 + v9 + v10 + v11 + v12 + v13
}

test "les blocs @regs donnent les mêmes résultats" {
    var a: [u64; 8]
    var k: u64 = 0
    while (k < 8) {
        a[k] = k * 7
        k += 1
    }
    assert(sum_until(&a[0], 8) == 196 + 8)
    assert(inner_if(&a[0], 8) == 105 + 5)
    assert(counted(&a[0], 3) == 62)
    assert(odd_sum(&a[0], 8) == (7 + 21 + 35 + 49) * 2 + 8)
    assert(uses_inline(&a[0], 8) == 30 + 8)
    assert(uses_inline(&a[0], 3) == 30 + 3)
    var p: u64 = pressure(&a[0], 2)
    assert(p != 0)
}
"""


def _asm(source: str, target: str) -> dict[str, list[str]]:
    """The instructions of each function, without labels nor comments."""
    program, diags = sema.analyze(parser.parse(source), target=TARGETS[target])
    assert not [d for d in diags if d.level.name == "ERROR"], diags
    out: dict[str, list[str]] = {}
    name = ""
    for line in codegen.generate(program, "r.cl").splitlines():
        text = re.sub(r"\s+(#|//).*", "", line).strip()
        if m := re.fullmatch(r"([a-z]\w*):", text):
            name = m[1]
        elif name and text and not text.startswith((".", "#", "//")):
            out.setdefault(name, []).append(text)
    return out


def _errors(source: str, target: str = "x86_64") -> list[str]:
    _, diags = sema.analyze(parser.parse(source), target=TARGETS[target])
    return [d.message for d in diags if d.level.name == "ERROR"]


@BOTH
def test_the_results_do_not_change(tmp_path: Path, target: str) -> None:
    machine = TARGETS[target]
    if shutil.which(machine.compiler) is None or not (machine.native or shutil.which(machine.emulator[0])):
        pytest.skip(f"pas de compilateur {target}")
    path = tmp_path / "r.cl"
    path.write_text(SOURCE)
    outcomes, *_ = testing.run(path, target=target)
    assert outcomes and all(o.ok for o in outcomes), outcomes


@BOTH
@pytest.mark.parametrize("name", ["sum_until", "inner_if", "counted", "odd_sum", "uses_inline"])
def test_with_registers_to_spare_the_block_costs_nothing(name: str, target: str) -> None:
    """The copies in and back share the register of the variable: the same code as without @regs."""
    plain = re.sub(r"\n *@regs\([^)]*\)", "", SOURCE)
    assert _asm(SOURCE, target)[name] == _asm(plain, target)[name]


@BOTH
def test_the_block_keeps_its_variables_in_registers(target: str) -> None:
    program, diags = sema.analyze(parser.parse(SOURCE), target=TARGETS[target])
    assert not [d for d in diags if d.level.name == "ERROR"], diags
    f = program.function("pressure")
    assert f is not None
    assert {f.allocated[v] for v in ("x.regs1", "d.regs1")} <= set(f.allocated.values())
    assert not any("pile" in f.allocated[v] for v in ("x.regs1", "d.regs1")), f.allocated
    if target == "aarch64":
        return  # 28 registers: x and d have one without @regs too
    # without @regs, x and d are among the variables left in the frame
    program, _ = sema.analyze(parser.parse(re.sub(r"\n *@regs\([^)]*\)", "", SOURCE)), target=TARGETS[target])
    plain = program.function("pressure")
    assert plain is not None
    assert any("pile" in plain.allocated[v] or "[" in plain.allocated[v] for v in ("x", "d")), plain.allocated


def test_the_names_are_checked() -> None:
    head = "fn f(a: ptr<u64>, n: u64) -> u64 {\n    var s: u64 = 0\n    var i: u64 = 0\n"
    loop = "    while (i < n) {\n        s += a[i]\n        i += 1\n    }\n    return s\n}\n"
    assert _errors(head + "    @regs(nope)\n" + loop) == [
        "@regs(nope) : 'nope' n'est ni un paramètre ni une variable de f"
    ]
    assert _errors(head + "    var t: u64 = 1\n    @regs(t)\n" + loop) == ["@regs(t) : le bloc ne nomme pas 't'"]
    nested = (
        head + "    @regs(s)\n    while (i < n) {\n        @regs(i)\n        if (a[i] > 1) {\n            s += 1\n"
        "        }\n        i += 1\n    }\n    return s\n}\n"
    )
    assert _errors(nested) == ["@regs(i) : dans le bloc de @regs(s) (ligne 5), un seul niveau"]


def test_only_before_an_if_or_a_loop() -> None:
    with pytest.raises(ParseError, match="devant un if, un while, un for ou un do"):
        parser.parse("fn f(n: u64) -> u64 {\n    @regs(n)\n    var s: u64 = n\n    return s\n}\n")


@BOTH
def test_a_block_that_cannot_keep_them_says_why(target: str) -> None:
    names = [f"w{k}" for k in range(20)]
    decl = "\n".join(f"    var {n}: u64 = a[{k}]" for k, n in enumerate(names))
    body = "\n".join(f"        {n} = {n} * 3 + {names[(k + 1) % 20]}" for k, n in enumerate(names))
    src = (
        f"fn f(a: ptr<u64>, n: u64) -> u64 {{\n{decl}\n    var i: u64 = 0\n    @regs({', '.join(names)}, i)\n"
        f"    while (i < n) {{\n{body}\n        i += 1\n    }}\n    return {' + '.join(names)}\n}}\n"
    )
    errors = _errors(src, target)
    assert errors and all(e.startswith(f"@regs({', '.join(names)}, i) : '") for e in errors), errors
    assert any("en pile" in e for e in errors), errors
