# 6. Types for safety

The types in this chapter catch mistakes at compile time, and almost all of them cost
nothing at run time. An enum is an integer, a ranged integer is a `u64`, a distinct type has
the bits of its base. Where a check does cost something (the tag of a union, the bounds test
of a `match`), the assembly shows it, and you can see what removing it would mean.

This chapter covers enums and tagged unions, `match` on them, `Option` and `Result` with the
`?` operator, niches, ranged integers `index<lo..hi>`, and distinct types.

## Enums

An `enum` names integer constants and gives them a type. `: u8` picks the base type, which is
`u64` by default:

```cl
enum Op: u8 { Push, Add, Mul, Halt }

struct Instr { op: Op, arg: u32 }

fn run(code: ptr<Instr>, n: u64) -> u64 {
    var stack: [u64; 16]
    var top: u64 = 0
    var pc: u64 = 0
    while (pc < n) {
        match (code[pc].op) {
            Op.Push => {
                stack[top] = code[pc].arg
                top += 1
            }
            Op.Add => {
                top -= 1
                stack[top - 1] = stack[top - 1] + stack[top]
            }
            Op.Mul => {
                top -= 1
                stack[top - 1] = stack[top - 1] * stack[top]
            }
            Op.Halt => {
                break
            }
            else => {
                return 0
            }
        }
        pc += 1
    }
    return stack[top - 1]
}

test "a tiny stack machine" {
    var prog: [Instr; 6]
    prog[0].op = Op.Push
    prog[0].arg = 2
    prog[1].op = Op.Push
    prog[1].arg = 3
    prog[2].op = Op.Add
    prog[3].op = Op.Push
    prog[3].arg = 7
    prog[4].op = Op.Mul
    prog[5].op = Op.Halt
    assert(run(prog, 6) == 35)
}
```

`Op.Push` to `Op.Halt` are the constants 0 to 3, and `Op` can be used as the type of a
parameter, a variable, a field or a `ptr<Op>`. `Instr` is 8 bytes: `op` is a single byte,
followed by a 3-byte hole and the `u32`.

The `match` becomes a jump table, and the assembly says so. It also confirms that every
variant has an arm:

```asm
.Lrun_loop0:
    # 10: match (code[pc].op)
    movzx edx, byte ptr [rdi + rcx*8]            # 10: movzx edx, byte [code + pc*8]
    # 10: match (code[pc].op)  [table de sauts : 4 entrées, 1 saut indirect ; Op : 4/4 variantes]
    cmp rdx, 3                                   # 10: cmp rdx, 3
    ja .Lrun_match1_else                         # 10: ja <match: hors table, else>
    lea r8, [rip + .Lrun_match1_table]           # 10: lea r8, [.Lrun_match1_table]
    movsxd r9, dword ptr [r8 + rdx*4]            # 10: movsxd r9, dword [r8 + rdx*4]
    add r8, r9                                   # 10: add r8, r9
    jmp r8                                       # 10: jmp <table du match>
```

("jump table: 4 entries, 1 indirect jump; Op: 4/4 variants".) A word on names: `top` is
called that because `sp` is a register name, and register names cannot be variables.

## `match` on an enum: `else`, or `match assume`

`Op` is an integer type. A byte read from memory, or a computed value, could be 9, which is
not any variant. So a `match` on an enum must say what happens to such a value, even when
every variant has its arm:

```cl-error
enum Color: u8 { Red, Green, Blue }

fn code(c: Color) -> u64 {
    var r: u64 = 0
    match (c) {
        Color.Red => { r = 1 }
        Color.Green => { r = 2 }
        Color.Blue => { r = 3 }
    }
    return r
}
```

```text
erreur: match (c) sur Color : une valeur hors de Color (lue en mémoire, calculée) ne
prendrait aucun bras ; écris `else => { ... }` pour elle, ou `match assume (c)` si elle est
impossible
```

("a value outside Color (read from memory, computed) would take no arm; write
`else => { ... }` for it, or `match assume (c)` if it is impossible".) Without an `else`, a
forgotten variant is an error too: `match (c) sur Color : Blue sans bras` ("Blue has no
arm").

There are two answers:

- `else => { ... }` handles the stray value. That is the `cmp rdx, 3` + `ja` in the jump
  table above: one compare and one branch, never taken while the input is sane.
- `match assume (x) { ... }` writes down the assumption that no other value arrives, the way
  a hand-written `noalias` does. The bounds test disappears:

```cl
enum Op: u8 { Push, Add, Mul, Halt }

struct Instr { op: Op, arg: u32 }

fn run(code: ptr<Instr>, n: u64) -> u64 {
    var stack: [u64; 16]
    var top: u64 = 0
    var pc: u64 = 0
    while (pc < n) {
        match assume (code[pc].op) {
            Op.Push => {
                stack[top] = code[pc].arg
                top += 1
            }
            Op.Add => {
                top -= 1
                stack[top - 1] = stack[top - 1] + stack[top]
            }
            Op.Mul => {
                top -= 1
                stack[top - 1] = stack[top - 1] * stack[top]
            }
            Op.Halt => {
                break
            }
        }
        pc += 1
    }
    return stack[top - 1]
}

test "the same machine, without the bounds test" {
    var prog: [Instr; 4]
    prog[0].op = Op.Push
    prog[0].arg = 6
    prog[1].op = Op.Push
    prog[1].arg = 7
    prog[2].op = Op.Mul
    prog[3].op = Op.Halt
    assert(run(prog, 4) == 42)
}
```

```asm
    # 10: match (code[pc].op)  [table de sauts : 4 entrées, 1 saut indirect ; Op : 4/4 variantes ; supposé dans Op : sans borne]
    lea r8, [rip + .Lrun_match1_table]           # 10: lea r8, [.Lrun_match1_table]
    movsxd r9, dword ptr [r8 + rdx*4]            # 10: movsxd r9, dword [r8 + rdx*4]
    add r8, r9                                   # 10: add r8, r9
    jmp r8                                       # 10: jmp <table du match>
```

("assumed in Op: no bound".) The assumption is not blind, though. Under `cpu-lang test`, the
check comes back and verifies it. Here a byte that is not a valid `Color` reaches a
`match assume`:

```
enum Color: u8 { Red, Green, Blue }

fn code(c: Color) -> u64 {
    var r: u64 = 0
    match assume (c) {
        Color.Red => { r = 10 }
        Color.Green => { r = 20 }
        Color.Blue => { r = 30 }
    }
    return r
}

global BYTES: [u8; 2] = [2, 9]

test "a byte from memory that is not a Color" {
    var p: ptr<Color> = ptr<Color>(&BYTES[0])
    assert(code(p[1]) == 30)
}
```

```text
✘ a byte from memory that is not a Color  (ma2.cl:15)  ligne 5 : match assume :
la valeur 9 ne prend aucun bras
0/1 tests réussis
```

("line 5: match assume: the value 9 takes no arm".) So `assume` is free in the program you
ship and checked in the tests you run. Writing `assume` and `else` together is refused,
since one says no other value arrives and the other handles it.

## Tagged unions

A `union` is a tag followed by one shared place for its variants:

```cl
union Value {
    Int: i64
    Real: f64
}

fn as_real(v: ptr<Value>, i: u64) -> f64 {
    var r: f64 = 0.0
    match (v[i].tag) {
        Value.Int => { r = f64(v[i].Int) }
        Value.Real => { r = v[i].Real }
    }
    return r
}

test "a tagged union" {
    var vals: [Value; 2]
    vals[0].tag = Value.Int
    vals[0].Int = -3
    vals[1].tag = Value.Real
    vals[1].Real = 2.5
    assert(as_real(vals, 0) == -3.0)
    assert(as_real(vals, 1) == 2.5)
}
```

`v[i].tag` is set to a constant (`Value.Int`, `Value.Real`), and each variant is read or
written like a field. `cpu-lang layout` shows that both variants share offset 8:

```text
╭─ union Value · 16 o · alignement 8 · bourrage 7 o (44%) · 4 par ligne de 64 o
│
│   décalage   champ    type   octets
│  ───────────────────────────────────
│          0   tag      u8          1
│          1   (trou)               7
│          8   Int      i64         8
│          8   Real     f64         8
```

A `match` on the tag is exhaustive, and the tag can only hold its variants, so no `else` is
needed. Inside an arm, the compiler checks that you read the variant of that arm. Reading the
bytes of an integer as a float is a classic bug, and here it is caught:

```cl-error
union Value {
    Int: i64
    Real: f64
}

fn as_real(v: ptr<Value>, i: u64) -> f64 {
    var r: f64 = 0.0
    match (v[i].tag) {
        Value.Int => { r = v[i].Real }
        Value.Real => { r = v[i].Real }
    }
    return r
}
```

```text
erreur: union Value : ce bras traite Value.Int, et lit la variante Real (v[i].Real) : ses
octets sont ceux d'une autre variante
```

("this arm handles Value.Int and reads the variant Real: its bytes are those of another
variant".) Writing another variant is allowed, since that is how a value changes. Outside a
`match`, nothing is checked.

## `Option`, `Result` and `?`

`import std.option` declares two generic unions, written in cpu-lang:

```
union Option(comptime T: type) { None, Some: T }
union Result(comptime T: type, comptime E: type) { Ok: T, Err: E }
```

Each type you write (`Option<u64>`, `Result<u64, Fail>`) creates its own instance. A
variable, parameter or result of such a type is not a struct in memory. It is a tag plus one
register per register class. `-> Result<u64, Fail>` returns `(tag, value)` in `rax:rdx`,
exactly like a hand-written `-> (u8, u64)`.

`?` after a call unwraps the success, or returns the failure from the current function:

```cl
import std.option

enum Fail: u8 { NotDigit, TooBig }

fn digit(c: u8) -> Result<u64, Fail> {
    if (c < '0' || c > '9') {
        return Result.Err(Fail.NotDigit)
    }
    return Result.Ok(u64(c - '0'))
}

fn two_digits(a: u8, b: u8) -> Result<u64, Fail> {
    var hi: u64 = digit(a)?
    var lo: u64 = digit(b)?
    return Result.Ok(hi * 10 + lo)
}

fn find(a: slice<u64>, x: u64) -> Option<u64> {
    for (i, v) in enumerate(a) {
        if (v == x) {
            return Option.Some(i)
        }
    }
    return Option.None
}

global PRIMES: [u64; 5] = [2, 3, 5, 7, 11]

test "Result and ?" {
    var r: Result<u64, Fail> = two_digits('4', '2')
    assert(r.tag == Result.Ok)
    assert(r.Ok == 42)
    var bad: Result<u64, Fail> = two_digits('4', 'x')
    assert(bad.tag == Result.Err)
    assert(bad.Err == Fail.NotDigit)
}

test "Option" {
    var o: Option<u64> = find(PRIMES[..], 7)
    assert(o.tag == Option.Some)
    assert(o.Some == 3)
    var none: Option<u64> = find(PRIMES[..], 4)
    assert(none.tag == Option.None)
}
```

`Result.Ok(x)`, `Result.Err(e)`, `Option.Some(x)` and `Option.None` build a value. `r.tag`
tells which one you have, and `r.Ok`, `r.Err` and `o.Some` read the payload. You can also
`match (o.tag) { Option.Some => { ... } Option.None => { ... } }`, and reading the wrong
variant in an arm is the same error as for any union.

`?` is a written branch, nothing more:

```asm
two_digits:
    ...
    # 13: try1.tag, try1.i = digit(a)
    call digit                                   # 13: call digit
    cmp rax, 1                                   # 13: cmp try1.tag, 1
    jne .Ltwo_digits_endif0                      # 13: jne <si non (try1.tag == 1)>
    add rsp, 8                                   # 12: add rsp, 8
    # 13: return (try1.tag, try1.i)
    ret                                          # 13: ret
.Ltwo_digits_endif0:
    # 13: hi = try1.i
    mov r9, rdx                                  # 13: mov hi, try1.i
```

The tag comes back in `rax` and the value in `rdx`. On `Err` (tag 1), the function returns
the error as it is, with both registers already in place. `hi` stays in `r9` across the
second call, because the allocator knows that `digit` never writes `r9`. `?` carries
`@branch(taken = 0.01)`: failure is assumed rare, and the simulator predicts success. Write
another `@branch(...)` on the line before to change that.

`?` only works in a function that returns the same kind of union, an `Option` from an
`Option` or a `Result` with the same error type. It is refused inside a larger expression
(`f(a)? + 1`), and in a function with nowhere to send the failure:

```cl-error
import std.option

fn half(x: u64) -> Option<u64> {
    if ((x & 1) == 1) {
        return Option.None
    }
    return Option.Some(x / 2)
}

fn quarter(x: u64) -> u64 {
    var h: u64 = half(x)?
    return h / 2
}
```

```text
erreur: half(x)? : quarter rend un Option : ? n'a rien où renvoyer l'échec
```

(Read it as "quarter would need to return an Option: ? has nowhere to return the failure".)
Make `quarter` return an `Option<u64>` and the failure goes up the chain:

```cl
import std.option

fn half(x: u64) -> Option<u64> {
    if ((x & 1) == 1) {
        return Option.None
    }
    return Option.Some(x / 2)
}

fn quarter(x: u64) -> Option<u64> {
    var h: u64 = half(x)?
    var q: u64 = half(h)?
    return Option.Some(q)
}

test "? passes None up" {
    var a: Option<u64> = quarter(12)
    assert(a.tag == Option.Some)
    assert(a.Some == 3)
    var b: Option<u64> = quarter(6)
    assert(b.tag == Option.None)
}
```

An `Option` or `Result` of a struct lives in memory instead (the tag, then the struct), and
follows the struct rules of chapter 4: passed by address, returned where the caller wants
it, never copied without `@copy`.

## Niches: `None` for free

A union of two variants, one empty and one holding a value that leaves some bit pattern
unused, needs no tag. The empty variant *is* that pattern, as in Rust:

| type | niche | size |
|---|---|---|
| `Option<ptr<Node>>` | None = 0 | 8 bytes, one pointer |
| `Option<Fail>` (an enum of 2 variants, `u8`) | None = 2 | 1 byte |
| `Option<bool>` | None = 2 | 1 byte |
| `Option<u64>` | none: every value is used | 16 bytes (tag, hole, value) |

So a linked list can say "maybe a next node" in its type, and still cost what a null pointer
costs in C:

```cl
import std.option

struct Node { val: u64, next: Option<ptr<Node>> }

fn total(head: Option<ptr<Node>>) -> u64 {
    var s: u64 = 0
    var cur: Option<ptr<Node>> = head
    while (cur.tag == Option.Some) {
        var n: ptr<Node> = cur.Some
        s += n[0].val
        cur = n[0].next
    }
    return s
}

fn describe(o: Option<u64>) -> u64 {
    var r: u64 = 0
    match (o.tag) {
        Option.Some => { r = o.Some }
        Option.None => { r = 999 }
    }
    return r
}

test "a list that ends with None" {
    var nodes: [Node; 3]
    nodes[0].val = 1
    nodes[0].next = Option.Some(&nodes[1])
    nodes[1].val = 2
    nodes[1].next = Option.Some(&nodes[2])
    nodes[2].val = 3
    nodes[2].next = Option.None
    assert(total(Option.Some(&nodes[0])) == 6)
    assert(total(Option.None) == 0)
}

test "match on an Option" {
    assert(describe(Option.Some(5)) == 5)
    assert(describe(Option.None) == 999)
}
```

`cpu-lang layout` shows both layouts:

```text
╭─ union Option<ptr<Node>> · 8 o · alignement 8 · niche : None = 0, pas d'étiquette · bourrage 0 o
│          0   Some    ptr<Node>        8
╭─ struct Node · 16 o · alignement 8 · bourrage 0 o (0%) · 4 par ligne de 64 o
│          0   val         u64              8
│          8   next.Some   ptr<Node>        8
╭─ union Option<u64> · 16 o · alignement 8 · bourrage 7 o (44%) · 4 par ligne de 64 o
│          0   tag      u8          1
│          1   (trou)               7
│          8   Some     u64         8
```

("niche: None = 0, no tag".) `cur.tag == Option.Some` becomes a test against zero. The
loop is exactly the one you would write in C with a null pointer:

```asm
total:
    xor eax, eax                                 # 6: xor s, s
    cmp rdi, 0                                   # 8: cmp cur.i, 0
    je .Ltotal_endif0                            # 8: je <si non (cur.i != 0)>
.Ltotal_loop0:
    # 9: n = cur.i
    mov rcx, rdi                                 # 9: mov n, cur.i
    # 10: s += n[0].val
    add rax, [rcx]                               # 10: add s, [n]
    # 11: cur.i = n[0].next.Some
    mov rdi, [rcx + 8]                           # 11: mov cur.i, [n + 8]
    cmp rdi, 0                                   # 8: cmp cur.i, 0
    jne .Ltotal_loop0                            # 8: jne <début de boucle>
```

The niche has a price, and it is the expected one: `Option.Some(x)` with `x` equal to the
niche value is `None`. A niche tag can be compared (`==`, `!=`, `match`), but reading it as a
number is an error. `Option<slice<u8>>` uses the same trick: two registers, with `None` as
the null address.

## `?ptr<T>`: a pointer that may be zero

A `ptr<T>` is never 0, as far as the text can tell: writing `0` or `ptr<T>(0)` into a
`ptr<T>` variable, field, parameter or result is an error. A pointer that may be absent says
so in its type, `?ptr<T>`. It is still 8 bytes and one register, with zero meaning "none".

A `?ptr<T>` cannot be indexed, or given where a `ptr<T>` is wanted, before a written test:

```cl-error
struct Node {
    value: u64
    next: ?ptr<Node>
}

fn first(p: ?ptr<Node>) -> u64 {
    return p[0].value
}
```

```text
erreur: p peut être nul : teste-le avant : if (p != 0) { ... }, ou if (p == 0) { return ... }
```

The test is the only cost, and it is in the text. Inside `if (p != 0)`, `while (p != 0)`,
on the right of `p != 0 && ...`, or after `if (p == 0) { return ... }`, `p` is a `ptr<Node>`:

```cl
struct Node {
    value: u64
    next: ?ptr<Node>
}

fn sum(p: ?ptr<Node>) -> u64 {
    var s: u64 = 0
    while (p != 0) {
        s += p[0].value
        p = p[0].next          // a ?ptr again: tested at the next turn
    }
    return s
}

fn second(p: ptr<Node>) -> u64 {
    var n: ?ptr<Node> = p[0].next
    if (n == 0) {
        return 0
    }
    return n[0].value
}
```

Only a variable is narrowed, never a field: `p[0].next` may change between two reads, so copy
it into a variable and test that. A variable whose address is taken is never narrowed. Once
checked, `?ptr<T>` is compiled exactly as `ptr<T>`: the same assembly.

An empty container that has no memory yet keeps an aligned address it never reads
(`ptr<T>(align_of(T))`, like Rust's `NonNull::dangling`) rather than 0: `Vec`, `Map`,
`Deque` and `Bitset` in the standard library do so.

## Ranged integers: `index<lo..hi>`

`i: index<0..64>` is a `u64` whose value is 0 to 63. This fact is **proved at compile
time** and costs nothing: the assembly is the same as with `u64`, and no test is added. Each
write to such a variable, and each argument passed to such a parameter, must be proved from
what the compiler knows about value ranges (constants, masks, `%`, shifts, the tests of `if`s
and loops). Otherwise it is refused, and the message gives the range found.

```cl
fn get(a: ptr<u64>, i: index<0..64>) -> u64 {
    return a[i]
}

fn slot(h: u64) -> u64 {
    var k: index<0..64> = (h * 31) & 63
    return k
}

fn sum_all(a: ptr<u64>, x: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < 64; i += 1) {
        s += get(a, i)
    }
    if (x < 64) {
        s += get(a, x)
    }
    return s
}

global T: [u64; 64]

test "ranges proved at compile time" {
    T[3] = 5
    T[63] = 1
    assert(sum_all(T, 3) == 11)
    assert(sum_all(T, 1000) == 6)
    assert(slot(1) == 31)
}
```

- In `slot`, the mask `& 63` proves the range.
- In the `for` loop, the test `i < 64` proves `get(a, i)`.
- For `get(a, x)`, the `if (x < 64)` written by hand proves it.

Without that `if`, the call is an error that tells you what to write:

```cl-error
fn get(a: ptr<u64>, i: index<0..64>) -> u64 {
    return a[i]
}

fn last_plus(a: ptr<u64>, x: u64) -> u64 {
    return get(a, x)
}
```

```text
erreur: last_plus : get(a, x) : i: index<0..64> demande 0 <= x < 64, la valeur va de
0..18446744073709551615. Écris le test : if (x < 64) { ... }
```

("i: index<0..64> requires 0 <= x < 64, the value ranges over 0..2^64-1. Write the test:
if (x < 64) { ... }".) Arithmetic is followed too. `j += 1` on an `index<0..64>` could reach
64:

```cl-error
fn bump(k: index<0..64>) -> u64 {
    var j: index<0..64> = k
    j += 1
    return j
}
```

```text
erreur: bump : `j += 1` : j: index<0..64> demande 0 <= valeur < 64, la valeur va de 1..64.
Range la valeur dans un u64 x, puis écris le test : if (x < 64) { ... }
```

Ranged integers are local facts. They are refused in a struct, a global, an array element,
as a result type, behind `&k`, and in functions taken by address. A caller written in C is
not checked.

### `index<..> check`: test only where it is not proved

Sometimes a caller cannot prove the range, because the index comes from data. A parameter
declared `i: index<0..64> check` accepts those arguments too. The call then tests the value
just before, at the caller (a `cmp` and a never-taken jump to a trap). A call that is proved
has no test at all, and the choice is made call by call at compile time:

```cl
fn get(a: ptr<u64>, i: index<0..64> check) -> u64 {
    return a[i]
}

fn pick(a: ptr<u64>, idx: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += get(a, idx[i])
        s += get(a, i & 63)
        i += 1
    }
    return s
}

global T: [u64; 64]
global IDX: [u64; 3] = [1, 2, 63]

test "checked at the call only when not proved" {
    T[1] = 10
    T[2] = 20
    T[63] = 30
    assert(pick(T, IDX, 3) == 60 + 30)
}
```

`cpu-lang expand` shows the test that was added to the first call only:

```text
            var ranged.a9_0: u64 = idx[i]
            @branch(taken = 0%)
            // vérification de bornes : jamais prise
            @cold
            if (ranged.a9_0 >= 64) {
                ud2
            }
            s += get(a, ranged.a9_0)
            s += get(a, i & 63)
```

The simulator's loop report lists each call, and measures what the tests cost:

```text
│   vérifications            get(a, idx[i]) (l. 9) : test à l'appel : idx[i] non prouvé (0..18446744073709551615), i: index<0..64> check
│                            get(a, i & 63) (l. 10) : plage prouvée : i: index<0..64>, aucun test
│   coût par construction    tests de bornes (2 instr.) : 0.33 c/itér.
```

("test at the call: idx[i] not proved"; "range proved, no test"; "cost per construct:
bounds tests (2 instructions): 0.33 cycles per iteration".) A contract such as
`@expect(checks_per_iter == 0)` makes sure that a loop only calls versions without a test.
When the test gives the same answer on every iteration, it moves out of the loop, as a single
test before it. Ranges also remove other checks: under `@overflow(check)`, arithmetic on an
`index` that provably stays in its type is not tested, and under `@bounds(check)`, `t[k]`
with `k: index<0..64>` on a slice of constant length 64 or more has no test.

## Refinements: `slice<T, n>` and `{ i < n }`

A range gives a parameter constant bounds. A refinement relates a parameter to the other
parameters. Each call proves the relation at compile time, and the proof leaves no code
behind:

```cl
@bounds(check)
fn dot(n: u64, a: slice<u64, n>, b: slice<u64, n>) -> u64 {
    var s: u64
    s = sum((x, y) in zip(a, b)) x * y
    return s
}

@bounds(check)
fn get(a: slice<u64>, i: { i < a.len }) -> u64 {
    return a[i]
}

fn first_of_pair(x: slice<u64>, y: slice<u64>, k: u64) -> u64 {
    if (x.len != y.len) {
        return 0
    }
    if (k >= x.len) {
        return dot(x.len, x, y)
    }
    return get(x, k) + dot(x.len, x, y)
}

global A: [u64; 4] = [1, 2, 3, 4]
global B: [u64; 4] = [1, 1, 1, 1]

test "proved at each call" {
    assert(first_of_pair(A[..], B[..], 2) == 3 + 10)
    assert(first_of_pair(A[..], B[..], 9) == 10)
    assert(first_of_pair(A[..], B[..2], 0) == 0)
}
```

- `a: slice<u64, n>` is a slice of length `n`. `a.len` is `n` everywhere, and the pointer is
  passed alone, without a length register. Since `a` and `b` have the same length by their
  types, `zip(a, b)` needs no test before its loop, even under `@bounds(check)`. A
  `zip_shortest` of such slices needs no `min` either. `dot` has no `cmp`, no `cmov` and no
  trap.
- `i: { i < a.len }` is a `u64` whose value is below `a.len`. Inside `get`, `a[i]` is proved,
  so the function is a single load. A refinement is made of comparisons (`<`, `<=`, `>`,
  `>=`, `==`), joined by `&&`. They are linear in the parameters, the lengths of the slice
  parameters, and constants: `i: u32 { i + 4 <= a.len }`.

The caller proves each obligation from what it knows at the call. In `first_of_pair`:

- `x.len != y.len` returns early, so `y.len == x.len` holds below it;
- `k >= x.len` returns early, so `k < x.len` holds below it.

Other sources of facts are the condition of an enclosing `if` (its contrary in the `else`),
the condition of a `for` loop in its body, a `var m: u64 = x.len` that is never written
again, and the caller's own refinements. A fact is dropped where one of its variables is
written. The condition of a `while` loop holds in its body until the first write of one of
its variables, so `while (i < x.len) { s += get(x, i); i += 1 }` is proved. The condition of
an `if` holds in its branch the same way. The decision is Fourier-Motzkin elimination on
linear integer constraints. When it cannot decide, for instance on `i * w + j < a.len`, which
is not linear, an SMT solver (z3) takes over, and its answers are kept in a cache. A call
that is not proved is an error:

```cl-error
fn get(a: slice<u64>, i: { i < a.len }) -> u64 {
    return a[i]
}

fn pick(x: slice<u64>, k: u64) -> u64 {
    return get(x, k)
}
```

```text
erreur: pick: get(x, k) : obligation k < x.len non prouvée ; @bounds(check) la teste
```

("obligation k < x.len not proved; @bounds(check) tests it.") Under `@bounds(check)`, the
call instead gets a test just before it, a `cmp` and a never-taken jump to a trap. In a loop
that does not change either side of the obligation, the test moves before the loop and runs
once, only if the loop runs. The
simulator's report lists each obligation and each access, with what proved it:

```text
│   vérifications         get(x, k) (l. 43) : obligation k < x.len : prouvée (k < x.len)
```

Only a test between two plain values (a variable of an unsigned type, a length, a constant)
counts as a fact. `if (k + 1 < x.len)` says nothing, because `k + 1` may wrap. An argument
that is an expression, such as `get(x, k - 1)`, must also be proved non-negative. The
refinements of a parameter are never written in its function. A function with refinements
cannot be called through its address, or from C.

A local variable and a result can be refined too. Each write of `k` proves its refinement,
and each `return` proves the result's. The caller knows the result's refinement, so an index
returned by `find` needs no check:

```cl
fn find(n: { n > 0 }, a: slice<u64, n>, x: u64) -> r: { r < n } {
    var i: u64 = 0
    while (i < a.len) {
        if (a[i] == x) {
            return i
        }
        i += 1
    }
    return n - 1
}

@bounds(check)
fn hit(a: slice<u64>, x: u64) -> u64 {
    if (a.len < 1) {
        return 0
    }
    return a[find(a.len, a, x)]
}

@bounds(check)
fn cursor(a: slice<u64>, n: { n < a.len }, steps: u64) -> u64 {
    var k: { k <= n } = 0
    var t: u64 = 0
    var s: u64 = 0
    while (s < steps) {
        t += a[k]
        if (k < n) {
            k += 1
        } else {
            k = 0
        }
        s += 1
    }
    return t
}
```

`return n - 1` is proved from `n > 0`, `return i` from the loop's condition. In `cursor`,
`k += 1` is proved from `k < n`, the condition of the `if`, and `a[k]` from `k <= n < a.len`.

## Raw pointers: `unsafe`

A `ptr<T>` carries no length, so nothing above applies to it. Three operations reach memory the
compiler knows nothing about: `p[i]` on a `ptr<T>` (`p[0]`, the value it points to, is not
counted), `&p[k]`, and `ptr<T>(e)` made from a number. `unsafe { ... }` says they are written
on purpose in a block, `@unsafe` before `fn` in the whole function. The generated code is the
same: `unsafe` is for the reader and for the audit.

```cl
@safety(ptr)

fn total(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        unsafe {
            s += p[i]
        }
    }
    return s
}

@unsafe
fn at(p: ptr<u64>, k: u64) -> ptr<u64> {
    return &p[k]
}
```

A single statement, of any kind, also fits on its line: `unsafe { s += p[i] }`,
`unsafe { var q: ptr<u8> = ptr<u8>(a) }` (the variable is still visible after it: a block does
not open a scope), `unsafe { munmap(ptr<u8>(a), n) }`, `unsafe { return q[i] }`, and inside an
expression: `while (unsafe { s[n] } != 0)`. The whole standard library is written this way.

A pointer taken from a slice keeps its origin. With `var p: ptr<u64> = &a[k]`, `p[i]` is
`a[k + i]`, and under `@bounds(check)` it is checked against `a.len` like any access of `a`:
it is not raw. `slice(p, n)` on a pointer of unknown origin is raw, because its length is
taken on trust.

A block from `std.alloc` knows its size too: `alloc_or_exit` declares
`-> r: ptr<T> { r.len == n }`, which is admitted under `@trusted`. After
`var p: ptr<u64> = alloc_or_exit(u64, h, n)`, `p[i]` is checked against `n` under
`@bounds(check)`, or proved when `i < n` is known.

A pointer parameter can carry its length: `fn total(p: ptr<u64> { p.len >= n }, n: u64)`.
Inside, `p[i]` is an access to a slice of `n` elements, proved or checked under
`bounds(check)`. Each caller proves `p.len >= n` from where its pointer comes from: `&a[k]`
gives `k + n <= a.len`. A pointer whose origin is unknown makes the call a raw operation.

An external function's code is outside the program, so its contract is written once. Its
preconditions (refined parameters) are proved at each call. Its postconditions (a refined
result) are admitted under `@trusted("why")` before `extern fn`. `std.alloc` wraps mmap(2) this
way: `map_or_exit(n)` returns a pointer to `n` bytes, and `unmap(p, n)` gives it back.

`@unsafe` is catching: a call to an `@unsafe` function is itself raw, so the caller writes it
in `unsafe`. `@trusted("why")` admits a function's raw operations for the reason given, and its
callers need nothing. It is the last resort, and `cpu-lang check` shows the reason.

`cpu-lang check` lists each function's unsafe blocks and raw operations, with their lines.
With `@safety(ptr)` at the top of the file, each raw operation outside `unsafe` is a warning.
That is opt-in for now, while the standard library and the examples move theirs into unsafe
blocks. Later steps of #696 will prove what leaves an unsafe block from where the pointer comes
from, and make the warning the default.

## Distinct types

`type Meters = distinct f64` makes a new type with the bits and instructions of `f64`, and a
name of its own. It **never mixes implicitly**, neither with its base nor with another
distinct type. It costs nothing at run time.

```cl
type Meters = distinct f64
type Feet = distinct f64

fn total(a: slice<Meters>) -> Meters {
    var s: Meters = 0.0
    for x in a {
        s += x
    }
    return s
}

fn to_feet(m: Meters) -> Feet {
    return Feet(f64(m) * 3.28084)
}

test "distinct types convert only when written" {
    var legs: [Meters; 3]
    legs[0] = Meters(100.0)
    legs[1] = Meters(250.0)
    legs[2] = Meters(650.0)
    var m: Meters = total(legs[..])
    assert(f64(m) == 1000.0)
    var f: Feet = to_feet(m)
    assert(f64(f) > 3280.0)
    assert(f64(f) < 3281.0)
}
```

`Meters(x)` turns an `f64` into `Meters`, and `f64(m)` goes back. Neither emits an
instruction:

```asm
to_feet:
    # 13: return m * 3.28084
    vmulsd xmm0, xmm0, qword ptr [rip + .LC0]    # 13: vmulsd m, m, qword [.LC0]
    ret                                          # 13: ret
```

A literal takes the type it meets (`var s: Meters = 0.0`). Everywhere else, both sides must
be the same type, or the conversion must be written: operators, comparisons, assignments,
`return`, arguments, struct fields and pointers (`ptr<Meters>`). The error says what to
write:

```cl-error
type Meters = distinct f64
type Feet = distinct f64

fn add(m: Meters, f: Feet) -> Meters {
    return m + f
}
```

```text
erreur: add : `m + f` mélange Meters et Feet : écris la conversion, Meters(f64(f)), ou
Feet(f64(m))
```

("`m + f` mixes Meters and Feet: write the conversion".) Between two distinct types, the
path goes through the base, written out: `Meters(f64(ft))`. The base can be any integer or
float type, so `type UserId = distinct u64` keeps user ids from being confused with array
indexes or counts.

Next: [7. Seeing the CPU](07-seeing-the-cpu.md)
