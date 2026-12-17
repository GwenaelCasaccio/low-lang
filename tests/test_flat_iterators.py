"""An external iterator copied into its loop, its struct in registers: @opt(inline(...), sroa(it)) (#359)."""

from __future__ import annotations

import random
import re
from pathlib import Path

import pytest

from .test_comptime_functions import both
from .test_external_iterators import COUNTER, EXAMPLE
from .test_generic_impls import ADAPTERS
from .test_opt import asm, build, check

MERGE = EXAMPLE.read_text().replace("target x86_64 uarch golden_cove", "").split("// les valeurs distinctes")[0]

LOOP = """
%s
fn %s(a: ptr<u64>, n: u64, b: ptr<u64>, m: u64) -> u64 {
    var it: Merge
    it.a = a
    it.b = b
    it.i = 0
    it.j = 0
    it.n = n
    it.m = m
    var t: u64 = 0
    while (var x = next(&it)) {
        if (x == 7) {
            continue
        }
        t = t * 3 + x
    }
    return t
}
"""


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_no_call_left(target: str) -> None:
    text = asm(MERGE + LOOP % ("@opt(inline(Merge__next), sroa(it))", "joined"), target).split("\njoined:")[1]
    code = text.split(".size joined")[0]
    assert "call Merge__next" not in code and "bl Merge__next" not in code


@both
def test_the_same_result(tmp_path: Path, target: str) -> None:
    loops = LOOP % ("@opt(inline(Merge__next), sroa(it))", "joined") + LOOP % ("", "called")
    check(tmp_path, MERGE + loops + """
test "pareil" {
    var a: [u64; 5]
    var b: [u64; 4]
    var i: u64 = 0
    while (i < 5) {
        a[i] = i * 3 + 1
        i += 1
    }
    i = 0
    while (i < 4) {
        b[i] = i * 5
        i += 1
    }
    var n: u64 = 0
    while (n <= 5) {
        var m: u64 = 0
        while (m <= 4) {
            assert(joined(a, n, b, m) == called(a, n, b, m))
            m += 1
        }
        n += 1
    }
}
""", target)  # fmt: skip


@both
def test_inline_a_declaration_deep_in_what_follows_a_branch(tmp_path: Path, target: str) -> None:
    """The rest goes in both branches of the first if: `v`, declared in an if of it, was declared twice."""
    check(tmp_path, """
@inline
fn pick(a: u64, b: u64) -> u64 {
    if (a > 10) {
        if (b > 10) {
            return 1
        }
    }
    if (b > 5) {
        var v: u64 = b * 2
        return v + a
    }
    return 0
}
fn f(a: u64, b: u64) -> u64 {
    var r: u64 = pick(a, b)
    return r
}
test "toutes les sorties" {
    assert(f(11, 11) == 1)
    assert(f(11, 6) == 23)
    assert(f(1, 6) == 13)
    assert(f(11, 5) == 0)
}
""", target)  # fmt: skip


def test_a_jump_written_by_hand_out_of_the_block() -> None:
    body = "var it: P\nit.x = a\nopt(sroa(it)) {\nit.x += 1\ncmp a, 3\nje out\n}\nout:\nreturn it.x"
    _, errors = build(f"struct P {{ x: u64 }}\nfn f(a: u64) -> u64 {{\n{body}\n}}\n")
    assert "écrit à la main" in errors[0]


# --- flatten ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_merge_as_written_by_hand(target: str) -> None:
    """The loop without an iterator, each side written once: the same instructions."""
    hand = """
fn byhand(a: ptr<u64>, n: u64, b: ptr<u64>, m: u64) -> u64 {
    var i: u64 = 0
    var j: u64 = 0
    var t: u64 = 0
    var x: u64
    do {
        if (i < n) {
            x = a[i]
            @cold
            if (j == m) {
                i += 1
                jmp on
            }
            if (x <= b[j]) {
                i += 1
                jmp on
            }
        }
        if (j >= m) {
            break
        }
        x = b[j]
        j += 1
    on:
        if (x == 7) {
            continue
        }
        t = t * 3 + x
    } while (1 == 1)
    return t
}
"""
    code = []
    text = asm(MERGE + LOOP % ("@opt(flatten(it))", "joined") + hand, target)
    for name in ("joined", "byhand"):
        lines = text.split(f"\n{name}:")[1].split(f".size {name}")[0].splitlines()
        kept = [x for line in lines if (x := line.split(" #" if target == "x86_64" else " //")[0].strip())]
        code.append([x.split(".L")[0] for x in kept if not x.startswith((".L", "#", "//"))])
    assert sorted(code[0]) == sorted(code[1])


CHAIN = (
    ADAPTERS
    + """
struct Odd(comptime I: type) { inner: I, seen: u64 }

impl(comptime I: Iterator<u64>) Iterator<u64> for Odd<I> {
    fn next(it: mut ptr<Odd<I>>) -> Option<u64> {
        while (var x = next(&it[0].inner)) {
            if ((x & 1) == 0) {
                continue
            }
            it[0].seen += 1
            return Option.Some(x)
        }
        return Option.None
    }
}
"""
)

NESTED = """
%s
fn %s(a: ptr<u64>, n: u64, k: u64, m: u64) -> u64 {
    var it: Chain<Take<Odd<Items<u64>>>, Upto>
    it.first.left = k
    it.first.inner.seen = 0
    it.first.inner.inner.p = a
    it.first.inner.inner.i = 0
    it.first.inner.inner.n = n
    it.second.i = 2
    it.second.n = m
    var t: u64 = 1
    if (var x = next(&it)) {
        t += x * 7
    } else {
        t = 1000
    }
    while (var x = next(&it)) {
        if (x == 5) {
            break
        }
        t = t * 3 + x
    }
    return t * 100 + it.first.inner.seen
}
"""


@both
def test_a_chain_of_adapters(tmp_path: Path, target: str) -> None:
    loops = NESTED % ("@opt(flatten(it))", "joined") + NESTED % ("", "called")
    text = asm(COUNTER + CHAIN + loops, target).split("\njoined:")[1].split(".size joined")[0]
    assert "call" not in text.replace("callee", "") and "bl " not in text
    check(tmp_path, COUNTER + CHAIN + loops + """
test "pareil" {
    var a: [u64; 6]
    a[0] = 4
    a[1] = 3
    a[2] = 9
    a[3] = 8
    a[4] = 5
    a[5] = 7
    var n: u64 = 0
    while (n <= 6) {
        var k: u64 = 0
        while (k <= 5) {
            assert(joined(a, n, k, 4) == called(a, n, k, 4))
            assert(joined(a, n, k, 0) == called(a, n, k, 0))
            k += 1
        }
        n += 1
    }
}
""", target)  # fmt: skip


@both
def test_a_result_tested_again(tmp_path: Path, target: str) -> None:
    """A slice has no tag: None is its address 0, known at run time only."""
    body = """
struct Words { p: ptr<u8>, n: u64 }
impl Iterator<slice<u8>> for Words {
    fn next(it: mut ptr<Words>) -> Option<slice<u8>> {
        if (it[0].n == 0) {
            return Option.None
        }
        it[0].n -= 1
        var s: slice<u8> = slice(it[0].p, it[0].n)
        return Option.Some(s)
    }
}
%s
fn f(p: ptr<u8>) -> u64 {
    var it: Words
    it.p = p
    it.n = 5
    var t: u64 = 0
    while (var s = next(&it)) {
        t = t * 10 + s.len
    }
    return t
}
test "longueurs" {
    var b: [u8; 8]
    assert(f(b) == 43210)
}
"""
    check(tmp_path, COUNTER + body % "@opt(flatten(it))", target)


REFUSED = """
%s
fn f(n: u64) -> u64 {
    var it: Upto = upto(0, n)
    var t: u64 = 0
    @opt(flatten(it))
    while (var x = next(&it)) {
        %s
    }
    return t
}
"""


@pytest.mark.parametrize(
    ("extra", "body", "reason"),
    [
        ("", "t += x\nt += count(&it)", "l'adresse de it donnée à count"),
        ("", "cmp t, 3\nje out\nout:\nt += x", "écrit à la main"),
    ],
)
def test_flatten_refused(extra: str, body: str, reason: str) -> None:
    count = "fn count(it: ptr<Upto>) -> u64 {\nreturn it[0].n\n}\n"
    _, errors = build(COUNTER + count + REFUSED % (extra, body))
    assert reason in errors[0]


def test_flatten_without_a_loop() -> None:
    _, errors = build(COUNTER + "@opt(flatten(it))\nfn f() -> u64 {\nvar it: Upto\nit.i = 1\nreturn it.i\n}\n")
    assert "aucune boucle while (var x = next(&it))" in errors[0]


def random_iterator(seed: int) -> str:
    """A next of random tests, writes and returns, read by a loop: flattened beside called."""
    rng = random.Random(seed)
    fields: tuple[str, ...] = ("i", "j", "k")
    cursor = seed % 2 == 1

    def value(names: tuple[str, ...]) -> str:
        return rng.choice([*names, *(f"it[0].{f}" for f in fields), str(rng.randint(0, 9))])

    def block(names: tuple[str, ...], depth: int) -> list[str]:
        out = []
        for _ in range(rng.randint(1, 4)):
            kind = rng.random()
            if kind < 0.3:
                name = f"v{len(names)}_{rng.randint(0, 10**9)}"
                source = value(names) if rng.random() < 0.7 else f"a[{value(names)} & 7]"
                out.append(f"var {name}: u64 = {source}")
                names = (*names, name)
            elif kind < 0.6:
                out.append(
                    f"it[0].{rng.choice(fields)} {rng.choice(('=', '+=', '^='))} {value(names)} + {value(names)}"
                )
            elif kind < 0.7 and names:
                out.append(f"{rng.choice(names)} += {value(names)}")
            elif kind < 0.9 and depth < 3:
                test = f"({value(names)} & 3) {rng.choice(('==', '<', '!=', '>='))} {rng.randint(0, 3)}"
                out += [f"if ({test}) {{", *block(names, depth + 1), "}"]
                if rng.random() < 0.4:
                    out[-1:] = ["} else {", *block(names, depth + 1), "}"]
            elif depth:
                if cursor and rng.random() < 0.8:
                    out.append("it[0].i = p")
                out.append(f"return {rng.choice(('Option.None', f'Option.Some({value(names)})'))}")
                break
        return out

    if cursor:  # i only read and written through p, as a lexer does
        fields = ("j", "k")
    lines = "\n".join(block(("p",) if cursor else (), 0))
    if cursor:
        lines = "var p: u64 = it[0].i\n" + lines + ("\nit[0].i = p" if rng.random() < 0.8 else "")
    last = f"return Option.Some({value(())})" if rng.random() < 0.7 else "return Option.None"
    reads = "\n".join(
        rng.choice(("t = t * 3 + x", "x += 1\nt ^= x", "if ((x & 3) == 1) {\ncontinue\n}", "it.j += x",
                    "if ((x & 31) == 9) {\nbreak\n}", "t += it.k"))
        for _ in range(rng.randint(1, 3))
    )  # fmt: skip
    it = f"It{seed}"
    loop = f"""
var it: {it}
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {{
{reads}
}}
return t * 31 + {"0" if cursor else "it.i"} * 7 + it.j * 5 + it.k
"""
    sig = "(a: ptr<u64>, i: u64, j: u64) -> u64"
    return f"""
struct {it} {{ i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }}
impl Iterator<u64> for {it} {{
fn next(it: mut ptr<{it}>) -> Option<u64> {{
if (it[0].left == 0) {{
return Option.None
}}
it[0].left -= 1
var a: ptr<u64> = it[0].p
{lines}
{last}
}}
}}
@opt(flatten(it))
fn flat_{seed}{sig} {{{loop}}}
fn call_{seed}{sig} {{{loop}}}
test "{seed}" {{
var a: [u64; 8]
var i: u64 = 0
while (i < 8) {{
a[i] = i * 11 + 3
i += 1
}}
i = 0
while (i < 6) {{
assert(flat_{seed}(a, i, 3) == call_{seed}(a, i, 3))
assert(flat_{seed}(a, 2, i) == call_{seed}(a, 2, i))
i += 1
}}
}}
"""


@both
def test_random_iterators(tmp_path: Path, target: str) -> None:
    check(tmp_path, "import std.iter\n" + "".join(random_iterator(seed) for seed in range(25)), target)


# --- a struct returned, in memory -------------------------------------------------------------------


TOKENS = """
%s
fn %s(text: slice<u8>) -> u64 {
    var lx: Lexer = lexer(text)
    var t: u64 = 0
    while (var k = next(&lx)) {
        if (k.kind == Kind.Sign) {
            continue
        }
        t = t * 3 + k.value + k.start
    }
    return t * 10 + lx.pos
}
"""


def lexer_source() -> str:
    text = EXAMPLE.read_text()
    return "import std.iter\n" + text[text.index("enum Kind") : text.index("// le jeton suivant")]


@both
def test_the_lexer(tmp_path: Path, target: str) -> None:
    source = lexer_source() + TOKENS % ("@opt(flatten(lx))", "joined") + TOKENS % ("", "called")
    text = asm(source, target).split("\njoined:")[1].split(".size joined")[0]
    assert "Lexer" not in re.sub(r"\.L\S+", "", re.sub(r"(#|//).*", "", text))
    assert "[rsp" not in text and "[sp" not in text
    check(tmp_path, source + """
test "pareil" {
    assert(joined("12 + ab*(345 - c) ") == called("12 + ab*(345 - c) "))
    assert(joined("") == called(""))
    assert(joined("   ") == called("   "))
    assert(joined("7") == called("7"))
}
""", target)  # fmt: skip


def random_struct_iterator(seed: int) -> str:
    """The random iterator, its value in a struct: built in a local, copied or not before its return."""
    text = random_iterator(seed).replace(f"It{seed}", f"St{seed}")
    rng = random.Random(seed)
    text = text.replace("Iterator<u64>", "Iterator<Pair>").replace("Option<u64>", "Option<Pair>")
    count = iter(range(1000))

    def built(m: re.Match[str]) -> str:
        n = next(count)
        second = rng.choice(("it[0].i", "it[0].k", "7"))
        before, after = rng.sample([f"p{n}.a = {m[1]}", f"p{n}.b = {second}"], 2)
        change = rng.choice(("", "it[0].k += 1\n", f"p{n}.a += p{n}.b\n"))
        return f"var p{n}: Pair\n{before}\n{after}\n{change}return Option.Some(p{n})"

    head, loops = text.split("@opt(", 1)
    head = re.sub(r"return Option\.Some\((.*)\)", built, head)
    loops = re.sub(r"\bx \+= 1\n", "", loops)
    halves = []
    for half in loops.split("fn call_"):  # the same fields read in both
        pick = random.Random(seed)
        halves.append(re.sub(r"\bx\b(?! = next)", lambda _, r=pick: r.choice(("x.a", "x.b")), half))  # type: ignore[misc]
    loops = "fn call_".join(halves)
    return head + "@opt(" + loops


@both
def test_random_iterators_of_structs(tmp_path: Path, target: str) -> None:
    pair = "import std.iter\nstruct Pair { a: u64, b: u64 }\n"
    check(tmp_path, pair + "".join(random_struct_iterator(seed) for seed in range(25)), target)
