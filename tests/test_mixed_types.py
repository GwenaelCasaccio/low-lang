"""What x86-64 refuses to mix without a conversion, aarch64 refuses too (#480)."""

from __future__ import annotations

import dataclasses
import itertools
from pathlib import Path

import pytest

from cpu_lang import parser, sema, testing, variants
from cpu_lang.target import TARGETS

from .test_comptime_functions import both

G = "fn g(x: f32) -> f32 {\n    return x\n}\nfn h(x: f32) -> (f32, u64) {\n    return (x, 1)\n}\nglobal K: f32 = 1.0\n"


def _errors(source: str, target: str) -> str:
    try:
        module = dataclasses.replace(parser.parse(source, expand=False), target=target)
        module = parser.expand_module(module, variants.default_machine(module))
    except parser.ParseError as e:
        return str(e)
    return " ".join(d.message for d in sema.analyze(module, target=TARGETS[target])[1])


REFUSED = {
    "product": ("x: f64, y: f32) -> f64", "return x * y", "'y' est f32"),
    "constant": ("x: f64) -> f64", "comptime C: f32 = 0.1\n    return x * C", "constante comptime f32"),
    "float literal": ("x: u64) -> u64", "return x + 0.5", "littéral flottant dans une expression u64"),
    "load as integer": ("p: ptr<f32>) -> u64", "return p[0]", "'p[0]' est f32"),
    "load as double": ("p: ptr<f32>) -> f64", "return p[0]", "'p[0]' est f32"),
    "integer as float": ("p: ptr<u64>) -> f32", "var s: f32 = p[0]\n    return s", "'p[0]' est u64"),
    "float returned": ("x: f32) -> u64", "return x", "'x' est f32, l'expression est u64"),
    "float stored": ("p: ptr<u64>, x: f32)", "p[0] = x", "'x' est f32, l'expression est u64"),
    "narrow store": ("p: ptr<u8>, x: u64)", "p[0] = x", "plus large que u8 : conversion explicite u8(x)"),
    "narrow variable": ("x: u64) -> u32", "var y: u32 = x >> 4\n    return y", "conversion explicite u32(x)"),
    "bool": ("x: u64) -> bool", "var b: bool = x\n    return b", "l'expression est bool : compare (b = x != 0)"),
    "comparison": ("x: f32, y: f64) -> u64", "if (x < y) {\n        return 1\n    }\n    return 0", "f64"),
    "integer and float compared": ("x: u64, y: f32) -> u64",
                                    "if (x < y) {\n        return 1\n    }\n    return 0", "f32"),
    "argument": ("x: f64) -> f32", "return g(x)", "'x' est f64, l'expression est f32"),
    "global": (") -> u64", "return K", "'K' est f32, l'expression est u64"),
    "two results": ("x: f32) -> u64", "var a: u64\n    var b: u64\n    a, b = h(x)\n    return a",
                    "'a' est u64, h renvoie là un f32"),
    "swapped results": ("x: f32, n: u64) -> (f32, u64)", "return (n, x)", "'n' est u64, l'expression est f32"),
    "pointer from a byte": ("x: u8) -> ptr<u64>", "return ptr<u64>(x)", "une adresse u64, pas un u8"),
    "pointer plus pointer": ("p: ptr<u64>, q: ptr<u64>) -> ptr<u64>", "p += q\n    return p",
                             "'q' doit être un entier (nombre d'éléments)"),
    "bool plus bool": ("a: bool, b: bool) -> bool", "return a + b", "bool: seulement &, |, ^"),
}  # fmt: skip


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("name", REFUSED)
def test_refused(target: str, name: str) -> None:
    head, body, message = REFUSED[name]
    assert message in _errors(f"{G}fn f({head} {{\n    {body}\n}}\n", target)


ACCEPTED = {
    "converted": ("x: f64, y: f32) -> f64", "return x * f64(y)"),
    "narrow read in a wide one": ("p: ptr<u8>, x: u64) -> u64", "return x + p[0]"),
    "integer literal": ("x: f32) -> f32", "return x + 1.0"),
    "bool stored": ("p: ptr<bool>, b: bool)", "p[1] = b"),
    "narrow compared with wide": ("x: u8, y: u64) -> u64", "if (x < y) {\n        return 1\n    }\n    return 0"),
    "bool in an integer": ("x: u64) -> u64", "var b: bool = x < 3\n    return x + b"),
    "two results": ("x: f32) -> u64", "var a: f32\n    var b: u64\n    a, b = h(x)\n    return b"),
}


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("name", ACCEPTED)
def test_accepted(target: str, name: str) -> None:
    head, body = ACCEPTED[name]
    assert _errors(f"{G}fn f({head} {{\n    {body}\n}}\n", target) == ""


VALUES = {"u8": (0, 200), "u32": (0, 4000000000), "u64": (1, 2**64 - 1), "i8": (-1, 5), "i32": (-1, 7), "i64": (-1, 9)}


@both
def test_comparisons_of_two_types(tmp_path: Path, target: str) -> None:
    """Signed as soon as one side is, whichever it is; each side with its own value."""
    source, wanted = "", []
    for a, b in itertools.product(VALUES, VALUES):
        source += f"fn lt_{a}_{b}(x: {a}, y: {b}) -> u64 {{\n    if (x < y) {{\n        return 1\n"
        source += "    }\n    return 0\n}\n"
        signed = "i" in (a[0], b[0])
        for x, y in itertools.product(VALUES[a], VALUES[b]):
            p, q = ((v - 2**64 if v >> 63 else v) if signed else v for v in (x % 2**64, y % 2**64))
            source += (
                f'test "{a} {x} < {b} {y}" {{\n    var x: {a} = {x}\n    var y: {b} = {y}\n'
                f"    var r: u64 = lt_{a}_{b}(x, y)\n    assert(r == {int(p < q)})\n}}\n"
            )
            wanted.append(f"{a} {x} < {b} {y}")
    path = tmp_path / "c.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert len(outcomes) == len(wanted) == 144
    assert [o.name for o in outcomes if not o.ok] == []
    assert sum("signé et non signé" in d.message for d in diags) == 18
