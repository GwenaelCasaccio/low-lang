"""#393: the fields of a local struct in registers (fields.py), in loops, around the calls given &v."""

from __future__ import annotations

import random
import re
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from cpu_lang import codegen, testing
from cpu_lang.ir import Level

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
MASK = (1 << 64) - 1

type Env = dict[str, int]
type Read = Callable[[Env], int]
type Run = Callable[[Env], str | None]  # "break", "continue", or None: what follows runs

HEAD = """\
struct S { a: u64, b: u64, c: u64 }

fn bump(p: ptr<S>, x: u64) -> u64 {
    p[0].a += x
    p[0].c = p[0].b ^ x
    return p[0].a
}

fn look(p: ptr<S>) -> u64 {
    return p[0].a * 3 + p[0].b * 5 + p[0].c
}

fn through(p: ptr<S>, x: u64) {
    var q: ptr<S> = p
    if (x > 7) {
        bump(q, x)
    }
    q[0].b += 1
}

// copied in place, with an instruction (fields.py then removes the copies around it)
@inline
fn low(x: u64) -> u64 for x86_64 {
    var k: u64
    tzcnt k, x
    return k
}

@inline
fn low(x: u64) -> u64 for aarch64 {
    var k: u64
    rbit k, x
    clz k, k
    return k
}

// a return in a loop: the copy has a jump
@inline
fn seek(x: u64, y: u64) -> u64 {
    var i: u64 = 0
    while (i < 4) {
        var bit: u64 = (x >> i) & 1
        if (bit == 1) {
            return i + y
        }
        i += 1
    }
    return x
}

fn one(p: ptr<u64>) {
    p[0] = p[0] * 2 + 1
}
"""


class _Program:
    """A random function on two local structs, written in cpu-lang and run here at the same time."""

    def __init__(self, seed: int) -> None:
        self.r = random.Random(seed)
        self.loops = 0
        self.copies: list[str] = []  # `var c1: u64 = v.a`, those in scope
        self.count = 0

    def value(self) -> tuple[str, Read]:
        k = self.r.randrange(6)
        if self.copies and self.r.random() < 0.4:
            copy = self.r.choice(self.copies)
            return copy, lambda e: e[copy]
        if k < 3:
            v, f = self.r.choice("vw"), self.r.choice("abc")
            return f"{v}.{f}", lambda e: e[v + f]
        if k < 5:
            n = self.r.choice("xyi")
            return n, lambda e: e[n]
        c = self.r.randrange(20)
        return str(c), lambda _e: c

    def statement(self, depth: int, inside: bool) -> tuple[list[str], Run]:
        r = self.r
        if r.random() < 0.2:
            t, e1 = self.value()
            self.count += 1
            name = f"c{self.count}"
            self.copies.append(name)

            def keep(e: Env) -> None:
                e[name] = e1(e)

            return [f"var {name}: u64 = {t}"], keep
        k = r.randrange(13 if depth < 3 else 8)
        if inside and r.random() < 0.15:
            k = 8
        if k < 4:
            target = r.choice(["v.a", "v.b", "v.c", "w.a", "w.b", "w.c", "x", "y"])
            (t1, e1), (t2, e2), op = self.value(), self.value(), r.choice("+-^*")
            do = {"+": int.__add__, "-": int.__sub__, "^": int.__xor__, "*": int.__mul__}[op]

            def assign(e: Env) -> None:
                e[target.replace(".", "")] = do(e1(e), e2(e)) & MASK

            return [f"{target} = {t1} {op} {t2}"], assign
        if k < 8:
            return self.call()
        if k == 8 and inside:
            word = r.choice(["break", "continue"])
            t, e1 = self.value()

            def leave(e: Env) -> str | None:
                return word if e1(e) % 2 == 1 else None

            return [f"z = {t} & 1", "if (z == 1) {", f"    {word}", "}"], _keep_z(leave, e1)
        if k < 11:
            (t1, e1), (t2, e2) = self.value(), self.value()
            then, a = self.block(depth + 1, inside)
            other, b = self.block(depth + 1, inside)

            def branch(e: Env) -> str | None:
                return a(e) if e1(e) < e2(e) else b(e)

            return [f"if ({t1} < {t2}) {{", *then, "} else {", *other, "}"], branch
        self.loops += 1
        name, turns = f"k{self.loops}", r.randrange(1, 6)
        body, run = self.block(depth + 1, True)

        def loop(e: Env) -> str | None:
            for _ in range(turns):
                if (out := run(e)) == "break":
                    break
                assert out in {None, "continue"}
            return None

        return [f"for (var {name}: u64 = 0; {name} < {turns}; {name} += 1) {{", *body, "}"], loop

    def call(self) -> tuple[list[str], Run]:
        r, v = self.r, self.r.choice("vw")
        t, e1 = self.value()
        kind = r.randrange(7)
        t2, e2 = self.value()
        target = r.choice(["x", "y", f"{v}.a", f"{v}.b"])

        def bump(e: Env, x: int) -> int:
            e[v + "a"] = (e[v + "a"] + x) & MASK
            e[v + "c"] = e[v + "b"] ^ x
            return e[v + "a"]

        def run(e: Env) -> None:
            x = e1(e)
            if kind == 0:
                bump(e, x)
            elif kind == 1:
                e[target.replace(".", "")] = bump(e, x)
            elif kind == 2:
                e[target.replace(".", "")] = (e[v + "a"] * 3 + e[v + "b"] * 5 + e[v + "c"]) & MASK
            elif kind == 3:
                if x > 7:
                    bump(e, x)
                e[v + "b"] = (e[v + "b"] + 1) & MASK
            elif kind == 5:
                e[target.replace(".", "")] = (x & -x).bit_length() - 1 if x else 64
            elif kind == 6:
                bit = next((i for i in range(4) if x >> i & 1), None)
                e[target.replace(".", "")] = x if bit is None else (bit + e2(e)) & MASK
            else:
                e[v + "b"] = (e[v + "b"] * 2 + 1) & MASK

        text = [f"bump(&{v}, {t})", f"{target} = bump(&{v}, {t})", f"{target} = look(&{v})", f"through(&{v}, {t})",
                f"one(&{v}.b)", f"{target} = low({t})", f"{target} = seek({t}, {t2})"][kind]  # fmt: skip
        return [text], run

    def block(self, depth: int, inside: bool) -> tuple[list[str], Run]:
        scope = list(self.copies)
        parts = [self.statement(depth, inside) for _ in range(self.r.randrange(1, 6))]
        self.copies = scope

        def run(e: Env) -> str | None:
            for _, do in parts:
                if (out := do(e)) is not None:
                    return str(out)
            return None

        return ["    " + line for text, _ in parts for line in text], run

    def test(self, number: int) -> tuple[str, str]:
        body, run = self.block(0, False)
        fn = f"run{number}"
        lines = [f"fn {fn}(i: u64) -> u64 {{", "    var v: S", "    var w: S", "    var x: u64 = i",
                 "    var y: u64 = 2",
                 "    var z: u64 = 0"]  # fmt: skip
        start = {"va": 1, "vb": 2, "vc": 3, "wa": 4, "wb": 5, "wc": 6}
        lines += [f"    {k[0]}.{k[1]} = {n}" for k, n in start.items()]
        # a loop around everything: the fields are worth a register
        lines += ["    for (var t: u64 = 0; t < 3; t += 1) {", *("    " + x for x in body), "    }"]
        lines += ["    z = look(&v)", "    return z + look(&w) * 7 + x * 11 + y * 13", "}"]
        checks = []
        for i in (0, 3, 9):
            e = start | {"x": i, "y": 2, "i": i, "z": 0}
            for _ in range(3):
                run(e)
            look = [e[s + "a"] * 3 + e[s + "b"] * 5 + e[s + "c"] for s in "vw"]
            want = (look[0] + look[1] * 7 + e["x"] * 11 + e["y"] * 13) & MASK
            checks.append(f"    assert({fn}({i}) == {want})")
        return "\n".join(lines), "\n".join([f'test "{fn}" {{', *checks, "}"])


def _keep_z(leave: Run, e1: Read) -> Run:
    def run(e: Env) -> str | None:
        out = leave(e)
        e["z"] = e1(e) & 1
        return str(out) if out is not None else None

    return run


# 211, 835, 932: a value that only the path of a `continue` or a `break` reads
SEEDS = [*range(40), 211, 835, 932]


def random_source(seeds: list[int]) -> str:
    parts = [_Program(seed).test(seed) for seed in seeds]
    return "\n\n".join([HEAD, *(fn for fn, _ in parts), *(test for _, test in parts)]) + "\n"


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_random_functions_compute_what_they_say(tmp_path: Path, target: str) -> None:
    path = tmp_path / "random.cl"
    path.write_text(random_source(SEEDS))
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == len(SEEDS)
    assert all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]


def _loop(source: str) -> str:
    asm = codegen.generate(compile_ok(HEAD + source))
    body = asm[asm.index("\nf:\n") : asm.index(".size f,")]
    loop = body[body.index("loop0:") : body.rindex("loop0")]
    return re.sub(r"\s*#.*", "", loop)


def test_the_fields_a_loop_uses_stay_in_registers() -> None:
    loop = _loop("""
fn f(n: u64) -> u64 {
    var v: S
    v.a = 0
    v.b = 1
    for (var i: u64 = 0; i < n; i += 1) {
        v.a += v.b
        v.b ^= i
    }
    return v.a
}
""")
    assert "rsp" not in loop


def test_the_rare_call_pays_for_the_copies() -> None:
    """&v given in a branch said to be rare: v.a stored before, loaded after, nothing elsewhere."""
    source = """
fn f(n: u64) -> u64 {
    var v: S
    v.a = 0
    v.b = 1
    for (var i: u64 = 0; i < n; i += 1) {
        @branch(taken = 0.01)
        if (v.a > 1000) {
            through(&v, i)
        }
        v.a += v.b
    }
    return v.a
}
"""
    loop = _loop(source)
    before, after = loop.split("call through")
    assert len(re.findall(r"mov \[rsp", before)) >= 1 and len(re.findall(r"\[rsp", after)) == 2
    # the same call at each turn: the copies cost more than they save, v stays in memory
    every = _loop(source.replace("        @branch(taken = 0.01)\n        if (v.a > 1000) {\n", "        if (n > 0) {\n")
                  .replace("taken = 0.01", "taken = 1"))  # fmt: skip
    assert "v.a" not in every


@pytest.mark.parametrize(
    "keeps",
    [
        "fn keep(p: ptr<S>) {\n    K[0] = u64(p)\n}",  # stored
        "fn keep(p: ptr<S>) -> ptr<S> {\n    return p\n}",  # returned
        "fn keep(p: ptr<S>) {\n    keep2(p)\n}\nfn keep2(q: ptr<S>) {\n    K[0] = u64(q)\n}",  # by its callee
        "extern fn keep(p: ptr<S>)",  # unknown
    ],
)
def test_a_struct_whose_address_is_kept_stays_in_memory(keeps: str) -> None:
    """Any later call or store could reach it."""
    loop = _loop(f"""
global K: [u64; 1]
{keeps}
fn f(n: u64, d: ptr<u64>) -> u64 {{
    var v: S
    v.a = 0
    v.b = 1
    keep(&v)
    for (var i: u64 = 0; i < n; i += 1) {{
        v.a += v.b
        d[i] = v.a
    }}
    return v.a
}}
""")
    assert "rsp" in loop


def test_an_array_written_as_such_stays_in_memory() -> None:
    """`var v: [S; 1]`: what `advise` explains (its sroa rewrite)."""
    assert "rsp" in _loop("""
fn f(n: u64) -> u64 {
    var v: [S; 1]
    v[0].a = 0
    for (var i: u64 = 0; i < n; i += 1) {
        v[0].a += i
    }
    return v[0].a
}
""")


def test_a_pointer_handed_on_by_an_inline_still_names_the_struct() -> None:
    """#290: an @inline called from an @inline gets `var q: ptr<S> = p`, p the view of v: v's
    fields stay in registers through both (PCG's state, std.rand)."""
    loop = _loop("""
@inline
fn inner(p: ptr<S>) {
    p[0].a = p[0].a * 3 + p[0].b
}

@inline
fn outer(p: ptr<S>) -> u64 {
    inner(p)
    return p[0].a
}

fn f(n: u64) -> u64 {
    var v: S
    v.a = 1
    v.b = 7
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += outer(&v)
    }
    return s
}
""")
    assert "rsp" not in loop and "[r" not in loop, loop
