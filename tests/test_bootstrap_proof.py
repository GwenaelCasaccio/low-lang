"""bootstrap/optproof.cl against src/cpu_lang/optproof.py (#931, P4): the proof of two functions of a
file, f with its body against f with the body of g, as if a pass had turned one into the other.

bootstrap/proofcheck.cl writes the trace of the proof (the one CPU_LANG_PROOF_TRACE names), up to its
verdict; `python_trace` asks optproof.check the same question. The two traces are the same, byte for
byte: the same paths, the same questions and answers, the same verdict and counterexample. What
optproof.cl does not follow yet (memory, loops, labels, floats, vectors, externs) stops it, code 3:
Python then says "not checked" (None), never another verdict."""

from __future__ import annotations

import os
import random
import re
import subprocess
import types
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest
from typer.testing import CliRunner

from cpu_lang import exprs, optproof, parser
from cpu_lang.cli import app
from cpu_lang.optscope import Scope
from cpu_lang.target import X86_64

from .conftest import built_ir_cl

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests" / "data" / "bootstrap"
SECONDS = re.compile(r"^seconds=\[.*\]\n", re.MULTILINE)  # the time of each pass (IR version 9): measured


def python_trace(source: str, f: str, g: str, tmp: Path, turns: int = optproof.TURNS) -> tuple[str, bool | None]:
    """The trace optproof.check writes for f against f with the body of g; its verdict."""
    module = parser.parse(source, expand=False, imports=False)
    exprs.register_structs(module.structs)  # ELEM_SIZE, STRUCTS: what field_at reads
    functions = {fn.name: fn for fn in module.functions}
    old, new = functions[f], functions[g]
    scope = cast(Scope, types.SimpleNamespace(module=module, f=old, line=old.line, placed=lambda body: body))
    trace = tmp / "trace.txt"
    trace.unlink(missing_ok=True)
    before = os.environ.get(optproof.TRACE)
    os.environ[optproof.TRACE] = str(trace)
    try:
        with optproof.validated(turns):
            proof = optproof.check(scope, old.body, new.body)
    finally:
        if before is None:
            del os.environ[optproof.TRACE]
        else:
            os.environ[optproof.TRACE] = before
    return trace.read_text(encoding="utf-8"), proof.holds


@pytest.fixture(scope="module")
def proofcheck(tmp_path_factory: pytest.TempPathFactory) -> Callable[[Path, str, str], tuple[int, str]]:
    exe = tmp_path_factory.mktemp("proof") / "proofcheck"
    res = CliRunner().invoke(app, ["build", str(ROOT / "bootstrap" / "proofcheck.cl"), "-o", str(exe)])
    assert res.exit_code == 0, res.output

    def run(path: Path, f: str, g: str) -> tuple[int, str]:
        got = subprocess.run([*X86_64.runner, str(exe), str(path), f, g], capture_output=True, check=False, timeout=120)
        assert got.returncode in (0, 3), got.stderr[:300]
        return got.returncode, got.stdout.decode()

    return run


def _first_difference(want: str, got: str) -> str:
    for k, (a, b) in enumerate(zip(want.splitlines(), got.splitlines(), strict=False)):
        if a != b:
            return f"line {k + 1}: Python {a!r}, optproof.cl {b!r}"
    return f"lengths {len(want.splitlines())} and {len(got.splitlines())}"


def _same(source: str, tmp: Path, proofcheck: Callable[[Path, str, str], tuple[int, str]]) -> int:
    """optproof.cl's trace is Python's, or it stops (3) where Python does not conclude. Its code."""
    path = tmp / "pair.cl"
    path.write_text(source)
    want, holds = python_trace(source, "f", "g", tmp)
    code, got = proofcheck(path, "f", "g")
    if code == 3:
        assert holds is None, f"optproof.cl stops, Python says {holds}:\n{want}"
    else:
        assert want == got, _first_difference(want, got)
    return code


PAIRS = [
    # the same function: proved
    """
fn f(a: u64, b: u64) -> u64 {
    return a + b
}
fn g(a: u64, b: u64) -> u64 {
    return b + a
}
""",
    # a result that changes: the smallest counterexample
    """
fn f(a: u64, b: i32) -> u64 {
    var t: u64 = a * 3
    if (b < -2) {
        t = t - 1
    }
    return t
}
fn g(a: u64, b: i32) -> u64 {
    var t: u64 = a * 3
    if (b <= -2) {
        t = t - 1
    }
    return t
}
""",
    # a division: the trap on one side only
    """
fn f(a: u64, b: u64) -> u64 {
    return a / b
}
fn g(a: u64, b: u64) -> u64 {
    if (b == 0) {
        return 0
    }
    return a / b
}
""",
    # match, &&, ||, !, select, conversions, a call
    """
fn h(x: u64, y: u64) -> u64 {
    if (x < y) {
        return y - x
    }
    return x - y
}
fn f(a: u64, b: i32, c: bool) -> u64 {
    var t: u64 = a + 1
    if (c) {
        t += u64(b)
    } else if (a < 3 && b > -2 || !(a == 7)) {
        t = t * 2
    }
    match (a) {
        1, 2 => { t = 0 }
        else => { t ^= 5 }
    }
    return h(t, a) + select(a < 4, a, 1)
}
fn g(a: u64, b: i32, c: bool) -> u64 {
    var t: u64 = a + 1
    if (c) {
        t += u64(b)
    } else if (a < 3 && b > -2 || !(a == 7)) {
        t = t << 1
    }
    match (a) {
        1, 2 => { t = 0 }
        else => { t ^= 5 }
    }
    return h(a, t) + select(a < 4, a, 1)
}
""",
    # several results, narrow types, shifts
    """
fn two(x: u8, y: i16) -> (u8, i16) {
    return (x + 1, y >> 2)
}
fn f(a: u8, b: i16) -> i32 {
    var x: u8 = 0
    var y: i16 = 0
    x, y = two(a, b)
    return i32(x) + i32(y)
}
fn g(a: u8, b: i16) -> i32 {
    var x: u8 = 0
    var y: i16 = 0
    x, y = two(a, b)
    return i32(y) + i32(x)
}
""",
    # a loop: not followed yet (3), Python proves it
    """
fn f(n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += i
    }
    return s
}
fn g(n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += i
    }
    return s
}
""",
    # a recursion deeper than MAX_DEPTH: not checked (None), the line of the call that went too deep
    """
fn down(n: u64) -> u64 {
    if (n == 0) {
        return 0
    }
    var r: u64 = down(n - 1)
    return r + 1
}
fn f(a: u64) -> u64 {
    var v: u64 = down(a)
    return v
}
fn g(a: u64) -> u64 {
    var v: u64 = down(a)
    return v + 0
}
""",
    # a function whose end has no return, a parameter without a width: not checked (None)
    """
fn k(a: u64) -> u64 {
    if (a > 3) {
        return a
    }
}
fn f(a: u64) -> u64 {
    return k(a)
}
fn g(a: u64) -> u64 {
    return k(a) + 0
}
""",
    """
struct S {
    x: u64
}
fn f(s: S, a: u64) -> u64 {
    return a
}
fn g(s: S, a: u64) -> u64 {
    return a + 0
}
""",
    # memory: a local array, stores and loads that the solver sees through
    """
fn f(a: u32, b: u32) -> u32 {
    var t: [u32; 4]
    t[1] = a
    t[2] = b
    return t[1] + t[2]
}
fn g(a: u32, b: u32) -> u32 {
    return b + a
}
""",
    # a store through a parameter: the same memory, then another (the byte order)
    """
fn f(p: ptr<u16>, a: u16) {
    p[0] = a
    p[1] = a
}
fn g(p: ptr<u16>, a: u16) {
    p[1] = a
    p[0] = a
}
""",
    """
fn f(p: ptr<u16>, a: u16) {
    p[0] = a
    p[1] = a + 1
}
fn g(p: ptr<u16>, a: u16) {
    p[1] = a
    p[0] = a
}
""",
    # a load moved before a store to another object (noalias): proved; to the heap: changes
    """
fn f(p: ptr<u32> noalias, q: ptr<u32> noalias) -> u32 {
    q[0] = 7
    var x: u32 = p[0]
    return x
}
fn g(p: ptr<u32> noalias, q: ptr<u32> noalias) -> u32 {
    var x: u32 = p[0]
    q[0] = 7
    return x
}
""",
    """
fn f(p: ptr<u32>, q: ptr<u32>) -> u32 {
    q[0] = 7
    var x: u32 = p[0]
    return x
}
fn g(p: ptr<u32>, q: ptr<u32>) -> u32 {
    var x: u32 = p[0]
    q[0] = 7
    return x
}
""",
    # a read the function did not make
    """
fn f(p: ptr<u8>, a: u8) -> u8 {
    if (a == 0) {
        return p[3]
    }
    return a
}
fn g(p: ptr<u8>, a: u8) -> u8 {
    var x: u8 = p[3]
    if (a == 0) {
        return x
    }
    return a
}
""",
    # struct fields through a pointer, a global, an extern that writes the heap
    """
struct V {
    x: u32
    y: u16
    z: u8
}
fn f(v: ptr<V>, a: u32) -> u32 {
    v[0].x = a
    v[0].z = 1
    return v[0].x
}
fn g(v: ptr<V>, a: u32) -> u32 {
    v[0].z = 1
    v[0].x = a
    return a
}
""",
    # overflow(check): Python's verdict « non vérifiée », not an error
    """
fn f(a: u32) -> u32 {
    overflow(check) {
        a += 1
    }
    return a
}
fn g(a: u32) -> u32 {
    return a + 1
}
""",
    # P6: loops (do/while, for without init, break, continue), a jump forward, a constant count
    """
fn f(n: u8) -> u8 {
    var s: u8 = 0
    var i: u8 = 0
    do {
        s += i
        i += 1
    } while (i < n)
    return s
}
fn g(n: u8) -> u8 {
    var s: u8 = 0
    var i: u8 = 0
    do {
        s = s + i
        i += 1
    } while (i < n)
    return s
}
""",
    """
fn f(n: u8) -> u8 {
    var s: u8 = 0
    var i: u8 = 0
    for (; i < n; i += 1) {
        if (i == 5) {
            break
        }
        if (i == 2) {
            continue
        }
        s += 3
    }
    return s
}
fn g(n: u8) -> u8 {
    var s: u8 = 0
    var i: u8 = 0
    for (; i < n; i += 1) {
        if (i == 5) {
            break
        }
        s += 3
    }
    return s
}
""",
    """
fn f(a: u16) -> u16 {
    var x: u16 = a
    if (a > 7) {
        jmp out
    }
    x += 1
out:
    return x
}
fn g(a: u16) -> u16 {
    if (a > 7) {
        return a
    }
    return a + 1
}
""",
    """
fn f(a: u16) -> u16 {
    var k: u16 = 0
    do {
        k += 1
    } while (k < 4)
    return a + k
}
fn g(a: u16) -> u16 {
    return a + 4
}
""",
    # the address of a scalar: « `&k` n'est pas suivi », a verdict
    """
fn f(k: u64) -> u64 {
    var q: ptr<u64> = &k
    return k + q[0]
}
fn g(k: u64) -> u64 {
    return k + k
}
""",
    # P7b: vectors, loads and stores of 32 bytes, unknown lane operations, a literal on each lane, masked reads
    """
fn f(a: ptr<f32>, b: ptr<f32>, i: u64) {
    var x: f32x8 = a[i]
    var y: f32x8 = b[i]
    a[i] = x + y
}
fn g(a: ptr<f32>, b: ptr<f32>, i: u64) {
    var y: f32x8 = b[i]
    var x: f32x8 = a[i]
    a[i] = x + y
}
""",
    """
fn f(a: ptr<f32>, b: ptr<f32>, i: u64) {
    var x: f32x8 = a[i]
    var y: f32x8 = b[i]
    a[i] = x + y
}
fn g(a: ptr<f32>, b: ptr<f32>, i: u64) {
    var x: f32x8 = a[i]
    var y: f32x8 = b[i]
    a[i] = y + x
}
""",
    """
fn f(a: ptr<f64>, i: u64) -> f64 {
    var x: f64x4 = a[i]
    var y: f64x4 = x * 2.0
    return hsum(y)
}
fn g(a: ptr<f64>, i: u64) -> f64 {
    var x: f64x4 = a[i]
    return hsum(x * 2.0)
}
""",
    """
fn f(a: ptr<f32>, i: u64, m: i32x8) -> f32 {
    var x: f32x8 = masked(a[i], m)
    return hsum(x)
}
fn g(a: ptr<f32>, i: u64, m: i32x8) -> f32 {
    var y: f32x8 = masked(a[i], m)
    return hsum(y)
}
""",
    # P7c: mulhi, the high half of the 128-bit product: proved
    """
fn f(a: u64, b: u64) -> u64 {
    var h: u64 = mulhi(a, b)
    return h
}
fn g(a: u64, b: u64) -> u64 {
    var h: u64 = mulhi(b, a)
    return h
}
""",
    # mulhi: the smallest counterexample
    """
fn f(a: u64, b: u64) -> u64 {
    var h: u64 = mulhi(a, b)
    return h + (a * b)
}
fn g(a: u64, b: u64) -> u64 {
    var h: u64 = mulhi(a, b + 1)
    return h + (a * b)
}
""",
    # a float counterexample: repr of the f32 as a Python float (a subnormal)
    """
fn f(a: f32, b: f32) -> f32 {
    return a
}
fn g(a: f32, b: f32) -> f32 {
    return b
}
""",
    # the same for an f64
    """
fn f(a: f64, b: f64, n: i32) -> f64 {
    return a
}
fn g(a: f64, b: f64, n: i32) -> f64 {
    return b
}
""",
    # P7a: floats, unknown operations op:kind, literals as their bits, f64(n) and i32(x)
    """
fn f(a: f64, b: f64) -> f64 {
    var x: f64 = a * b
    return x + 1.5
}
fn g(a: f64, b: f64) -> f64 {
    return a * b + 1.5
}
""",
    """
fn f(n: u32) -> u32 {
    var x: f32 = f32(n) + 1.0
    return u32(x)
}
fn g(n: u32) -> u32 {
    var x: f32 = f32(n) + 2.0
    return u32(x)
}
""",
    """
fn f(a: f64, n: u32) -> f64 {
    var s: f64 = 0.0
    if (a < 2.5) {
        s = f64(n) * 0.1
    }
    return s
}
fn g(a: f64, n: u32) -> f64 {
    var s: f64 = 0.0
    if (a < 2.5) {
        s = f64(n) * 0.1
    }
    return s
}
""",
    """
fn f(a: f32, n: i32) -> i32 {
    var x: f32 = a * 3.0
    if (x >= 1e-05) {
        return i32(x)
    }
    return n
}
fn g(a: f32, n: i32) -> i32 {
    var x: f32 = a * 3.0
    if (x >= 1e-05) {
        return i32(x)
    }
    return n + 0
}
""",
    """
global G: [u64; 4]
extern fn touch(p: ptr<u64>)
fn f(a: u64) -> u64 {
    G[1] = a
    touch(&G[0])
    return G[1]
}
fn g(a: u64) -> u64 {
    G[1] = a
    touch(&G[0])
    return a
}
""",
]


@pytest.mark.parametrize("k", range(len(PAIRS)))
def test_pairs(k: int, tmp_path: Path, proofcheck: Callable[[Path, str, str], tuple[int, str]]) -> None:
    _same(PAIRS[k], tmp_path, proofcheck)


# --- the fuzzer ---------------------------------------------------------------------------------------

PARAMS = {"a": "u16", "b": "i8", "c": "u8", "d": "bool"}  # narrow: the 64-bit products are slow to blast
HELPER = """
fn h(x: u16, y: i8) -> u16 {
    if (y < 0) {
        return x + 1
    }
    return x ^ u16(y)
}
"""


MEMORY = {"u8": ["p"], "u16": ["q", "t"]}  # memory=True: p: ptr<u8>, q: ptr<u16> noalias, t: [u16; 4]
INDICES = ["0", "1", "2", "3", "u64(c & 3)", "u64(a & 1)"]


class _Gen:
    """A random scalar function: variables, if/else, match, return, calls of h, division; with
    `memory`, loads and stores through two pointers and a local array."""

    def __init__(self, rng: random.Random, memory: bool = False, loops: bool = False) -> None:
        self.rng = rng
        self.names = dict(PARAMS)
        self.count = 0
        self.memory = memory
        self.loops = loops

    def loop(self, ret: str, depth: int, pad: str) -> list[str]:
        """do/while or for(; ; ) on a counter of its own, bounded by an input or a constant; break and
        continue under an if."""
        r = self.rng
        self.count += 1
        i = f"i{self.count}"
        bound = r.choice(["3", "(c & 7)", "u8(a & 3)", "5"])
        saved = dict(self.names)
        inner = self.block(ret, depth + 1, r.randint(1, 2))
        if r.random() < 0.5:
            inner.insert(
                r.randint(0, len(inner)),
                f"{pad}    if ({self.cond()}) {{\n{pad}        {r.choice(['break', 'continue'])}\n{pad}    }}",
            )
        self.names = saved
        if r.random() < 0.5:
            return [
                f"{pad}var {i}: u8 = 0",
                f"{pad}do {{",
                *inner,
                f"{pad}    {i} += 1",
                f"{pad}}} while ({i} < {bound})",
            ]
        return [f"{pad}var {i}: u8 = 0", f"{pad}for (; {i} < {bound}; {i} += 1) {{", *inner, f"{pad}}}"]

    def element(self, kind: str) -> str:
        return f"{self.rng.choice(MEMORY[kind])}[{self.rng.choice(INDICES)}]"

    def leaf(self, kind: str) -> str:
        r = self.rng
        if self.memory and kind in MEMORY and r.random() < 0.3:
            return self.element(kind)
        same = [n for n, k in self.names.items() if k == kind]
        if same and r.random() < 0.6:
            return r.choice(same)
        if r.random() < 0.3:
            n, k = r.choice(list(self.names.items()))
            return f"{kind}({n})" if k != "bool" or kind != "bool" else n
        if kind == "bool":
            return r.choice(["d", "bool(a & 1)"])
        v = r.choice([0, 1, 2, 3, 5, 7, 8, 255, 1000])
        return f"-{v}" if kind[0] == "i" and r.random() < 0.3 and v else str(v)

    def expr(self, kind: str, depth: int = 0) -> str:
        r = self.rng
        if kind == "bool" or depth >= 2 or r.random() < 0.3:
            return self.leaf(kind)
        pick = r.random()
        if pick < 0.08 and kind == "u16":
            return f"h({self.expr('u16', depth + 1)}, {self.expr('i8', depth + 1)})"
        if pick < 0.15:
            test = f"{self.expr('u16', depth + 1)} {r.choice(['<', '>=', '=='])} {self.expr('u16', depth + 1)}"
            return f"select({test}, {self.expr(kind, depth + 1)}, {self.expr(kind, depth + 1)})"
        ops = ["+", "-", "*", "&", "|", "^", "<<", ">>", "/", "%", "+", "-"]
        if self.memory:  # no products nor divisions: Python blasts them slowly over symbolic loads
            ops = ["+", "-", "&", "|", "^", "<<", ">>", "+", "-"]
        op = r.choice(ops)
        lhs, rhs = self.expr(kind, depth + 1), self.expr(kind, depth + 1)
        if op in ("<<", ">>"):
            rhs = f"({rhs} & 7)"
        return f"({lhs} {op} {rhs})"

    def cond(self, depth: int = 0) -> str:
        r = self.rng
        pick = r.random()
        if pick < 0.15 and depth < 2:
            return f"{self.cond(depth + 1)} {r.choice(['&&', '||'])} {self.cond(depth + 1)}"
        if pick < 0.2 and depth < 2:
            return f"!({self.cond(depth + 1)})"
        if pick < 0.3 and "d" in self.names:
            return "d"
        kind = r.choice(["u16", "i8", "u8"])
        lhs = self.expr(kind, depth + 1)
        op = r.choice(["<", "<=", ">", ">=", "==", "!="])
        return f"{lhs} {op} {self.expr(kind, depth + 1)}"

    def block(self, ret: str, depth: int, n: int) -> list[str]:
        r = self.rng
        out: list[str] = []
        pad = "    " * (depth + 1)
        for _ in range(n):
            pick = r.random()
            if self.loops and depth < 2 and r.random() < 0.2:
                out += self.loop(ret, depth, pad)
            elif self.memory and r.random() < 0.25:
                kind = r.choice(list(MEMORY))
                out.append(f"{pad}{self.element(kind)} {r.choice(['', '', '+'])}= {self.expr(kind)}")
            elif pick < 0.3:
                self.count += 1
                name, kind = f"v{self.count}", r.choice(["u16", "i8", "u8", "bool"])
                out.append(f"{pad}var {name}: {kind} = {self.expr(kind)}")
                self.names[name] = kind
            elif pick < 0.55:
                name, kind = r.choice([(n, k) for n, k in self.names.items() if k != "bool"])
                op = r.choice(["", "", "+", "-", "^"])
                out.append(f"{pad}{name} {op}= {self.expr(kind)}")
            elif pick < 0.75 and depth < 2:
                saved = dict(self.names)
                out.append(f"{pad}if ({self.cond()}) {{")
                out += self.block(ret, depth + 1, r.randint(1, 2))
                self.names = dict(saved)
                if r.random() < 0.6:
                    out.append(f"{pad}}} else {{")
                    out += self.block(ret, depth + 1, r.randint(1, 2))
                    self.names = dict(saved)
                out.append(f"{pad}}}")
            elif pick < 0.85 and depth < 2:
                saved = dict(self.names)
                out.append(f"{pad}match ({self.expr('u16')}) {{")
                for values in ([r.randint(0, 3)], [5, 7]):
                    out.append(f"{pad}    {', '.join(map(str, values))} => {{")
                    out += self.block(ret, depth + 2, 1)
                    self.names = dict(saved)
                    out.append(f"{pad}    }}")
                out.append(f"{pad}    else => {{")
                out += self.block(ret, depth + 2, 1)
                self.names = dict(saved)
                out.append(f"{pad}    }}")
                out.append(f"{pad}}}")
            elif depth > 0:
                out.append(f"{pad}return {self.expr(ret)}")
                break
        return out


def _mutated(body: list[str], rng: random.Random) -> list[str]:
    """body with one small change: an operator, a constant, a comparison."""
    swaps = [(" + ", " - "), (" < ", " <= "), (" ^ ", " | "), (" 1", " 2"), (" & ", " | "), (" > ", " >= ")]
    if any("[1]" in line for line in body):
        swaps.append(("[1]", "[2]"))  # memory pairs only: the scalar seeds keep their draws
    rng.shuffle(swaps)
    lines = list(body)
    for k in rng.sample(range(len(lines)), len(lines)):
        for a, b in swaps:
            if a in lines[k]:
                lines[k] = lines[k].replace(a, b, 1)
                return lines
    return lines


def random_pair(seed: int, memory: bool = False, loops: bool = False) -> str:
    rng = random.Random(seed)
    gen = _Gen(rng, memory, loops)
    ret = rng.choice(["u16", "i8", "u8", "bool"])
    body = ["    var t: [u16; 4]"] if memory else []
    body += gen.block(ret, 0, rng.randint(2, 5))
    body.append(f"    return {gen.expr(ret)}")
    other = body if rng.random() < 0.3 else _mutated(body, rng)
    pointers = ["p: ptr<u8>", "q: ptr<u16> noalias"] if memory else []
    params = ", ".join([*(f"{n}: {k}" for n, k in PARAMS.items()), *pointers])
    return "\n".join(
        [HELPER, f"fn f({params}) -> {ret} {{", *body, "}", f"fn g({params}) -> {ret} {{", *other, "}", ""]
    )


@pytest.mark.parametrize("seed", range(40))
def test_random_pairs(seed: int, tmp_path: Path, proofcheck: Callable[[Path, str, str], tuple[int, str]]) -> None:
    _same(random_pair(seed), tmp_path, proofcheck)


@pytest.mark.parametrize("seed", range(30))
def test_random_loop_pairs(seed: int, tmp_path: Path, proofcheck: Callable[[Path, str, str], tuple[int, str]]) -> None:
    _same(random_pair(seed, loops=True), tmp_path, proofcheck)


@pytest.mark.parametrize("seed", range(30))
def test_random_memory_pairs(
    seed: int, tmp_path: Path, proofcheck: Callable[[Path, str, str], tuple[int, str]]
) -> None:
    _same(random_pair(seed, memory=True), tmp_path, proofcheck)


def random_mulhi_pair(seed: int) -> str:
    """mulhi among + * ^ of three u64 and small constants; g the same with its operands of mulhi swapped
    (proved) or one small change."""
    rng = random.Random(seed)

    def expr(depth: int) -> str:
        if depth == 0 or rng.random() < 0.3:
            return rng.choice(["a", "b", "c", "1", "3", "0xFFFFFFFF"])
        return f"({expr(depth - 1)} {rng.choice(['+', '*', '^'])} {expr(depth - 1)})"

    x, y, z = expr(1), expr(1), expr(1)
    body = [f"    var h: u64 = mulhi({x}, {y})", f"    return h ^ {z}"]
    other = [f"    var h: u64 = mulhi({y}, {x})", body[1]] if rng.random() < 0.4 else _mutated(body, rng)
    params = "a: u64, b: u64, c: u64"
    return "\n".join([f"fn f({params}) -> u64 {{", *body, "}", f"fn g({params}) -> u64 {{", *other, "}", ""])


@pytest.mark.parametrize("seed", range(10))
def test_random_mulhi_pairs(seed: int, tmp_path: Path, proofcheck: Callable[[Path, str, str], tuple[int, str]]) -> None:
    _same(random_mulhi_pair(seed), tmp_path, proofcheck)


VECTORS = {"f32x8": "f32", "f64x4": "f64", "f32x4": "f32", "f64x2": "f64"}


def random_vector_pair(seed: int) -> str:
    """Vectors loaded from two pointers, a random expression of lanes (+ - *, literals, splat), stored,
    summed; g the same with its loads swapped (proved) or an operation changed."""
    rng = random.Random(seed)
    kind = rng.choice(list(VECTORS))
    elem = VECTORS[kind]

    def expr(depth: int) -> str:
        if depth == 0 or rng.random() < 0.3:
            return rng.choice(["x", "y", "x", "y", "2.0", "0.5", "splat(s)"])
        return f"({expr(depth - 1)} {rng.choice('+-*')} {expr(depth - 1)})"

    e = expr(3)
    loads = [f"    var x: {kind} = a[i]", f"    var y: {kind} = b[i + {rng.randrange(4)}]"]
    at = rng.randrange(3)
    tail = [f"    a[i + {at}] = {e}", "    return hsum(y)"]
    other = [*reversed(loads), *tail]
    if rng.random() < 0.5:
        swapped = e.replace("+", "#").replace("*", "+").replace("#", "*")
        other = [*loads, f"    a[i + {at}] = {swapped}", tail[1]]
    params = f"a: ptr<{elem}>, b: ptr<{elem}>, i: u64, s: {elem}"
    return "\n".join(
        [f"fn f({params}) -> {elem} {{", *loads, *tail, "}", f"fn g({params}) -> {elem} {{", *other, "}", ""]
    )


@pytest.mark.parametrize("seed", range(20))
def test_random_vector_pairs(
    seed: int, tmp_path: Path, proofcheck: Callable[[Path, str, str], tuple[int, str]]
) -> None:
    try:
        _same(random_vector_pair(seed), tmp_path, proofcheck)
    except AssertionError as e:
        if "a model that does not hold" not in str(e):
            raise
        pytest.xfail("#1001 : le modèle de smtblast.py pour des opérations inconnues imbriquées")


@pytest.fixture(scope="module")
def ir_cl(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    return [*X86_64.runner, str(built_ir_cl(tmp_path_factory.mktemp("ir"), "x86_64"))]


def _validated(path: Path, turns: int = optproof.TURNS) -> str:
    """`cpu-lang ir` with each pass of @opt checked (asm --validate): applied=[...] with the proofs,
    without seconds=[...] (the times: measured, never the same twice)."""
    with optproof.validated(turns):
        res = CliRunner().invoke(app, ["ir", str(path), "--compiler", "python"])  # the oracle
    assert res.exit_code == 0, res.output
    assert "\nseconds=[" in res.output
    return SECONDS.sub("", res.output)


def _said(got: subprocess.CompletedProcess[bytes]) -> str:
    """What ir.cl --validate wrote, without its seconds=[...]."""
    text = got.stderr.decode() + got.stdout.decode()
    assert "\nseconds=[" in text
    return SECONDS.sub("", text)


@pytest.mark.parametrize("turns", [None, 5])
def test_ir_cl_validates_the_passes_like_python(ir_cl: list[str], turns: int | None) -> None:
    """ir.cl --validate: each pass that changes its scope proved, Applied.proof as Python writes it
    (inline, cse without a loop; a pass tried and refused, none); --turns N in the text."""
    path = DATA / "proof" / "validate.cl"
    extra = [] if turns is None else ["--turns", str(turns)]
    got = subprocess.run([*ir_cl, str(path), "--validate", *extra], capture_output=True, check=False, timeout=300)
    assert got.returncode == 0, got.stderr[:300]
    want = _validated(path, turns or optproof.TURNS)
    assert want.count("proof=") == 4
    assert f"jusqu'à {turns or optproof.TURNS} tours" in want
    assert _said(got) == want
    plain = subprocess.run([*ir_cl, str(path), *extra], capture_output=True, check=False, timeout=300)
    assert plain.returncode == 0, plain.stderr[:300]
    assert b"\nseconds=" not in plain.stdout  # the times: under --validate only, the IR the same text


def test_ir_cl_validates_the_memory_like_python(ir_cl: list[str]) -> None:
    """P5: sroa of a local struct, cse of loads through a pointer, a struct behind a pointer
    parameter: proved through the solver's byte arrays, the layouts from ir.cl's own table."""
    path = DATA / "proof" / "memory.cl"
    got = subprocess.run([*ir_cl, str(path), "--validate"], capture_output=True, check=False, timeout=300)
    assert got.returncode == 0, got.stderr[:300]
    want = _validated(path)
    assert want.count('proof="prouvée') == 3
    assert _said(got) == want


def test_ir_cl_validates_a_recursion_as_not_checked(ir_cl: list[str]) -> None:
    """opt_inline.cl: a copy that calls a recursive function deeper than MAX_DEPTH, "non vérifiée :
    ligne L : plus de 8 appels imbriqués (down)" like Python, not a stop."""
    path = DATA / "ir" / "opt_inline.cl"
    got = subprocess.run([*ir_cl, str(path), "--validate"], capture_output=True, check=False, timeout=300)
    assert got.returncode == 0, got.stderr[:300]
    want = _validated(path)
    assert "appels imbriqués" in want
    assert _said(got) == want


@pytest.mark.parametrize("name", ["ir/opt_sroa", "ir/opt_scope", "ir/opt_motion", "proof/vectors", "proof/mulhi"])
def test_ir_cl_validates_the_loops_like_python(ir_cl: list[str], name: str) -> None:
    """P6, P7a, P7b: loops, break/continue, labels, floats, vectors; each pass proved (or « non vérifiée »)
    as Python writes it."""
    path = DATA / f"{name}.cl"
    got = subprocess.run([*ir_cl, str(path), "--validate"], capture_output=True, check=False, timeout=300)
    assert got.returncode == 0, got.stderr[:300]
    want = _validated(path)
    assert "tours par boucle" in want
    assert _said(got) == want


def test_ir_cl_stops_where_it_does_not_follow(ir_cl: list[str]) -> None:
    """A pass on an extern's result, « non vérifiée » for Python with the call's text: ir.cl --validate
    stops (code 3), never another verdict;
    without --validate, the same file compiles as before."""
    path = DATA / "proof" / "stops.cl"
    got = subprocess.run([*ir_cl, str(path), "--validate"], capture_output=True, check=False, timeout=300)
    assert got.returncode == 3, got.stderr[:300]
    assert b"--validate : " in got.stderr
    plain = subprocess.run([*ir_cl, str(path)], capture_output=True, check=False, timeout=300)
    assert plain.returncode == 0, plain.stderr[:300]
