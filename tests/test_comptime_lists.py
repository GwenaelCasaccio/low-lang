"""`comptime for k in 0..8 step 2`, `for k in [1, 5, 9]`, `for (i, j) in [(0, 1), (2, 3)]` (#472)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.target import TARGETS

from .test_comptime_functions import both

NETWORK = [
    (0, 2), (1, 3), (4, 6), (5, 7), (0, 4), (1, 5), (2, 6), (3, 7), (0, 1), (2, 3), (4, 5), (6, 7),
    (2, 4), (3, 5), (1, 4), (3, 6), (1, 2), (3, 4), (5, 6),
]  # fmt: skip
STEP = "        lo = min(v#i, v#j)\n        v#j = max(v#i, v#j)\n        v#i = lo\n"


def _sort8(steps: str) -> str:
    return (
        "fn sort8(a: ptr<u32>) {\n    var lo: u32 = 0\n"
        "    comptime for k in 0..8 {\n        var v#k: u32 = a[k]\n    }\n"
        f"{steps}    comptime for k in 0..8 {{\n        a[k] = v#k\n    }}\n}}\n"
    )


BY_LIST = _sort8(f"    comptime for (i, j) in [{', '.join(map(str, NETWORK))}] {{\n{STEP}    }}\n")
BY_HAND = _sort8("".join(re.sub(r"v#i", f"v{i}", re.sub(r"v#j", f"v{j}", STEP)) for i, j in NETWORK))


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_a_network_written_as_its_comparators(target: str) -> None:
    def code(source: str) -> list[str]:
        program, _ = sema.analyze(parser.parse(source), target=TARGETS[target])
        lines = [re.sub(r"\s*(#|//).*", "", line).rstrip() for line in codegen.generate(program, "n.cl").splitlines()]
        return [line for line in lines if line]

    assert code(BY_LIST) == code(BY_HAND)


@both
def test_every_form_runs(tmp_path: Path, target: str) -> None:
    path = tmp_path / "n.cl"
    path.write_text(
        BY_LIST + "const N = 4\nglobal T: [u32; 8] = [7, 3, 9, 0, 4294967295, 1, 3, 2]\n"
        "fn sums(step: u64) -> u64 {\n    var s: u64 = step\n"
        "    comptime for k in 1..N * 2 step 3 {\n        s = s * 10 + k\n    }\n"  # 1 4 7
        "    comptime for k in [N + 1, 2] {\n        s = s * 10 + k\n    }\n"  # 5 2
        "    comptime for (i, j, k) in [\n        (0, 1, 2),\n        (3, N, 8 - 2),\n    ] {\n"
        "        s = s * 10 + i + j + k\n    }\n"  # 3, 13
        "    comptime for k in 3..3 step 2 {\n        s = 0\n    }\n    return s\n}\n"
        'test "t" {\n    sort8(T)\n    var s: u64 = 0\n    for (var i: u64 = 1; i < 8; i += 1) {\n'
        "        if (T[i - 1] <= T[i]) {\n            s += 1\n        }\n    }\n    assert(s == 7)\n"
        "    s = sums(9)\n    assert(s == 91475243)\n}\n"
    )
    outcomes, *_ = testing.run(path, target=target)
    assert [(o.name, o.ok, o.detail) for o in outcomes] == [("t", True, "")]


@pytest.mark.parametrize(
    ("loop", "message"),
    [
        ("k in 0..8 step 0", "step 0 (au moins 1)"),
        ("k in 0..1000 step 2", "500 copies (au plus 256)"),
        ("k in 0..n step 2", "'n' n'est pas une constante comptime"),
        ("k in [1, n]", "'n' n'est pas une constante comptime"),
        ("(i, j) in [(0, 1), (1, 2, 3)]", "(1, 2, 3) a 3 valeurs, pour 2 noms"),
        ("(i, i) in [(0, 1)]", "un nom répété"),
        ("k in [" + ", ".join(["1"] * 257) + "]", "257 copies"),
    ],
)
def test_refused(loop: str, message: str) -> None:
    with pytest.raises(parser.ParseError) as e:
        parser.parse(f"fn f(n: u64) -> u64 {{\n    comptime for {loop} {{\n        n += 1\n    }}\n    return n\n}}\n")
    assert message in str(e.value)
    assert e.value.line == 2


def test_a_planning_constant_in_a_step_and_a_list() -> None:
    source = (
        "fn f(n: u64) -> u64 {\n    comptime U = 2\n    comptime for k in 0..8 step U {\n        n += k\n    }\n"
        "    comptime for (i, j) in [(U, U * 2)] {\n        comptime V = j\n        n ^= V - i\n    }\n"
        "    return n\n}\n"
        "schedule g = f(U = 4)\n"
    )
    f, g = parser.parse(source).functions
    assert str(f.body).count("op='+'") == 4
    assert str(g.body).count("op='+'") == 2
