# 3. Control flow

Each control-flow construct in cpu-lang becomes jumps you can see, with no hidden cost. This
chapter goes through `if`, the loops, `match` and `defer`. It then looks at what a branch
costs on a real core, and at the tools that deal with that cost: `select` (no branch at
all), `@branch` (telling the simulator how a branch behaves) and `@cold` (moving a rare path
out of the way).

## `if`, `else if`, `else`

```cl
fn sign(x: i64) -> i64 {
    if (x < 0) { return -1 }
    if (x > 0) { return 1 }
    return 0
}

fn classify(x: u64, lo: u64, hi: u64) -> u64 {
    var r: u64 = 1
    if (x < lo) {
        r = 0
    } else if (x > hi) {
        r = 2
    }
    return r
}

fn inside(x: u64, lo: u64, hi: u64) -> bool {
    var r: bool = 0
    if (!(x < lo || x > hi)) { r = 1 }
    return r
}

fn clamp(x: f64, lo: f64, hi: f64) -> f64 {
    var r: f64 = x
    if (x < lo) { r = lo }
    if (x > hi) { r = hi }
    return r
}

test "if and else" {
    assert(sign(-5) == -1)
    assert(sign(0) == 0)
    assert(sign(9) == 1)
    assert(classify(0, 1, 9) == 0)
    assert(classify(5, 1, 9) == 1)
    assert(classify(10, 1, 9) == 2)
    assert(inside(5, 1, 9))
    assert(inside(10, 1, 9) == 0)
    assert(clamp(2.5, 0.0, 1.0) == 1.0)
    assert(clamp(0.25, 0.0, 1.0) == 0.25)
}
```

The parentheses around the condition and the braces around each block are required. A block
can fit on one line: `{ return -1 }`.

An `if` is a `cmp` followed by a jump on the *opposite* condition, which skips the block:

```text
classify:
    # 8: r = 1
    mov rax, 1                                   # 8: mov r, 1
    cmp rdi, rsi                                 # 9: cmp x, lo
    jae .Lclassify_else0                         # 9: jae <si non (x < lo)>
    # 10: r = 0
    xor eax, eax                                 # 10: xor r, r
    jmp .Lclassify_endif0                        # 9: jmp <fin du if>
.Lclassify_else0:
    cmp rdi, rdx                                 # 11: cmp x, hi
    jbe .Lclassify_endif1                        # 11: jbe <si non (x > hi)>
```

(`si non` means "if not", `fin du if` means "end of the if".) Signedness comes from the types:
`u64` operands give `jb`/`ja`, and `i64` operands give `jl`/`jg`. Float comparisons use
`vucomisd` and the unsigned-style jumps (`jbe` in `clamp`). With a NaN operand, every
comparison is false except `!=`, as in C.

`&&` and `||` stop as soon as the result is known, so each comparison is its own `cmp` + jump.
`!` costs nothing: the compiler inverts the comparison (De Morgan for `&&` and `||`):

```text
inside:
    # 18: r = 0
    xor eax, eax                                 # 18: xor r, r
    cmp rdi, rsi                                 # 19: cmp x, lo
    jb .Linside_endif0                           # 19: jb <si non (!(x < lo || x > hi))>
    cmp rdi, rdx                                 # 19: cmp x, hi
    ja .Linside_endif0                           # 19: ja <si non (!(x < lo || x > hi))>
```

Each of these jumps is a separate branch for the predictor. The simulator gives each one its
own line in its branch table.

## Loops

There are three loops: `while (c) { }`, `do { } while (c)`, and the C-style
`for (init; c; step) { }`. `break` leaves the loop, `continue` goes to the next iteration.

```cl
// index of the first zero, n if there is none
fn first_zero(a: ptr<u64>, n: u64) -> u64 {
    var i: u64 = 0
    while (i < n) {
        if (a[i] == 0) { break }
        i += 1
    }
    return i
}

// sum of the odd elements
fn sum_odd(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        if ((a[i] & 1) == 0) { continue }
        s += a[i]
    }
    return s
}

// number of decimal digits: at least one, so the body runs first
fn digits(x: u64) -> u64 {
    var d: u64 = 0
    do {
        x = x / 10
        d += 1
    } while (x != 0)
    return d
}

// counting down needs a signed counter
fn countdown(n: i64) -> i64 {
    var k: i64 = 0
    var i: i64 = n
    while (i >= 0) {
        k += 1
        i -= 1
    }
    return k
}

global A: [u64; 5] = [3, 4, 5, 0, 7]

test "loops" {
    assert(first_zero(A, 5) == 3)
    assert(first_zero(A, 3) == 3)
    assert(sum_odd(A, 5) == 15)
    assert(digits(0) == 1)
    assert(digits(12345) == 5)
    assert(countdown(4) == 5)
}
```

How each one compiles:

- **`do { } while (c)`** is the machine's natural loop: the body, then `cmp` + a backward jump.
- **`while (c) { }`** is `if (c) { do { } while (c) }`. The entry test runs once, and the loop
  keeps a single backward jump. Chapter 1 showed this with `cpu-lang expand`.
- **`for (init; c; step) { }`** is `init`, then a `while` whose body ends with `step`. The
  `init` can declare the counter (`var i: u64 = 0`) or assign an existing one (`i = 0`).
- **`if (c) { break }`** and **`if (c) { continue }`** compile to a single conditional jump to
  the target, not a jump over a `jmp`:

```text
.Lfirst_zero_loop0:
    cmp qword ptr [rdi + rax*8], 0               # 5: cmp qword [a + i*8], 0
    je .Lfirst_zero_end0                         # 5: je <break si (a[i] == 0)>
    # 6: i += 1
    add rax, 1                                   # 6: add i, 1
    cmp rax, rsi                                 # 4: cmp i, n
    jb .Lfirst_zero_loop0                        # 4: jb <début de boucle>
```

```text
.Lsum_odd_loop0:
    # 15: a[i] & 1 == 0
    mov rdx, [rdi + rcx*8]                       # 15: mov rdx, [a + i*8]
    and rdx, 1                                   # 15: and rdx, 1
    je .Lsum_odd_next0                           # 15: je <continue si (a[i] & 1 == 0)>
    # 16: s += a[i]
    add rax, [rdi + rcx*8]                       # 16: add s, [a + i*8]
.Lsum_odd_next0:
    # 14: i += 1
    add rcx, 1                                   # 14: add i, 1
```

As long as the exit is not taken, it costs one predicted jump. Note that the `and` sets the
flags, so the compiler does not add a `cmp` before the `je`.

`countdown` uses `i64`. With a `u64` counter, `i >= 0` would always be true. The `i64` makes
the comparison signed: `cmp rdi, 0` and `jge`.

A loop condition that ends with `||` would need two backward jumps. The compiler computes it
into a flag instead, one term at a time, and tests the flag once. `if (...) { break }` inside
the loop stays one jump cheaper.

A call, an index or a division after `&&` or `||` is computed only when the terms before do not
decide: `k < s.len && s[k] != 0` reads `s[k]` only when `k < s.len`. Such a condition goes
through the same flag.

A function can return a condition: `return c >= 'a' && c <= 'z'` gives 1 or 0. It is written
`if (c >= 'a' && c <= 'z') { return 1 }` followed by `return 0`. A plain `return x` stays a value.

A variable lives from its declaration to the end of its block. Two neighbour blocks can each
declare their own `k`, and two `for (var i ...)` loops can follow each other. Hiding a name that
is still visible, in the same block or an inner one, is an error.

## `match`

`match` picks one arm by value. There is no fall-through into the next arm, and `else` (if
present) comes last. The values are integer constants: literals, `const` names, characters.

```cl
const ADD = 1
const MUL = 2

fn run(op: u64, x: u64) -> u64 {
    var r: u64 = x
    match (op) {
        0 => { r = 0 }
        ADD => { r = x + 1 }
        MUL, 3 => { r = x * 2 }
        else => { r = x - 1 }
    }
    return r
}

fn kind(c: u8) -> u64 {
    var k: u64 = 0
    match (c) {
        ' ', '\t', '\n' => { k = 1 }
        ';', ',' => { k = 2 }
        else => { k = 3 }
    }
    return k
}

test "match" {
    assert(run(0, 5) == 0)
    assert(run(ADD, 5) == 6)
    assert(run(3, 5) == 10)
    assert(run(9, 5) == 4)
    assert(kind(' ') == 1)
    assert(kind(',') == 2)
    assert(kind('x') == 3)
}
```

The compiler announces its choice in the assembly. When the values are **dense** (at least 4
of them, spread over at most twice their number), it builds a jump table, as gcc does:

```text
run:
    # 5: r = x
    mov rax, rsi                                 # 5: mov r, x
    # 6: match (op)  [table de sauts : 4 entrées, 1 saut indirect]
    cmp rdi, 3                                   # 6: cmp op, 3
    ja .Lrun_match0_else                         # 6: ja <match: hors table, else>
    lea rcx, [rip + .Lrun_match0_table]          # 6: lea rcx, [.Lrun_match0_table]
    movsxd rdx, dword ptr [rcx + rdi*4]          # 6: movsxd rdx, dword [rcx + op*4]
    add rcx, rdx                                 # 6: add rcx, rdx
    jmp rcx                                      # 6: jmp <table du match>
```

("jump table: 4 entries, 1 indirect jump".) The `cmp` + `ja` is the bounds check: a value
outside the table goes to `else`. For **sparse** values, like the characters in `kind`, the
compiler emits one comparison per value:

```text
    # 17: match (c)  [5 comparaison(s) : valeurs dispersées]
    cmp rdi, 9                                   # 17: cmp c, 9
    je .Lkind_match0_arm0                        # 17: je <match: 9>
    cmp rdi, 10                                  # 17: cmp c, 10
    je .Lkind_match0_arm0                        # 17: je <match: 10>
```

A third form exists. When the value is masked (`match (x & 7)`), it is below 2^n by
construction, so the table has 2^n entries and needs no bounds check.

The `jmp rcx` of a jump table is an **indirect** branch. The predictor must guess its
*target*, not just "taken or not". The simulator models this. A stream of random opcodes
mispredicts often, and a repeating sequence is learned.

`match` also works on enums and tagged unions, where the compiler checks that every case is
handled. That comes in [chapter 6](06-types-for-safety.md).

## `defer`

`defer { ... }` writes once, in one visible place, the code that must run at every exit of a
block. There are no destructors and no run-time list of actions. The compiler **copies the
body in front of each exit**.

```cl
// Index of x in a, or n. stats[0] counts the calls, stats[1] sums the indexes returned.
fn find(a: ptr<u64>, n: u64, x: u64, stats: ptr<u64>) -> u64 {
    var i: u64 = 0
    defer {
        stats[0] += 1
        stats[1] += i
    }
    while (i < n) {
        if (a[i] == x) {
            return i
        }
        i += 1
    }
    return n
}

global A: [u64; 8] = [5, 3, 9, 7, 1, 8, 2, 6]
global S: [u64; 2]

test "defer runs at each exit" {
    assert(find(A, 8, 7, S) == 3)
    assert(S[0] == 1)
    assert(S[1] == 3)
    assert(find(A, 8, 4, S) == 8)
    assert(S[0] == 2)
    assert(S[1] == 11)
}
```

`cpu-lang expand find.cl -f find` shows the copies in its *déplié* (unfolded) layer:

```text
── déplié
fn find(a: ptr<u64>, n: u64, x: u64, stats: ptr<u64>) -> u64 {
    var i: u64 = 0
    if (i < n) {
        do {
            if (a[i] == x) {
                stats[0] += 1
                stats[1] += i
                return i
            }
            i += 1
        } while (i < n)
    }
    stats[0] += 1
    stats[1] += i
    return n
}
```

This is exactly the code you would write by hand, so it costs exactly the same. The rules:

| exit | which defers run |
|---|---|
| end of the block | those of the block |
| `return` | those of every enclosing block, innermost first |
| `break`, `continue` | those of the blocks inside the loop being left |

Several defers in a block run last-written first. A defer is active only from its line on.
`return e` computes `e` **before** the defers run. If a defer could change it, the compiler
stores `e` in a temporary first.

Some things are refused, each with its reason: a `return` inside the body, a declaration (each
copy would declare it again), a nested `defer`, a `break` or `continue` that would leave the
body.

```cl-error
fn f(p: ptr<u64>, n: u64) -> u64 {
    defer {
        p[0] = n
        return 0
    }
    return n
}
```

```text
4:1: defer : un return (le defer est déjà sur le chemin de la sortie)
```

("defer: a return (the defer is already on the way out)".) `defer f(x)` is the one-line form,
for example `defer free(p)`.

## What a branch costs

A branch that the predictor guesses right is almost free. A wrong guess throws away the work
done since the branch, about 20 cycles on Golden Cove. The simulator runs the real control
flow on the data that `@data` describes, with a model of the predictor. So the same loop can
be simulated on random and on sorted bytes:

```cl
// Count the bytes >= 128: a branch per element.
@data(n = 32768, a = uniform(0, 255))
fn count_big(a: ptr<u8>, n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (a[i] >= 128) { c += 1 }
        i += 1
    }
    return c
}

// The same loop on sorted data: the predictor learns it.
@data(n = 32768, a = sorted(0, 255))
fn count_big_sorted(a: ptr<u8>, n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (a[i] >= 128) { c += 1 }
        i += 1
    }
    return c
}

// No branch: select computes both values and picks one (cmov).
@data(n = 32768, a = uniform(0, 255))
fn count_big_select(a: ptr<u8>, n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        c = select(x >= 128, c + 1, c)
        i += 1
    }
    return c
}

global B: [u8; 6] = [1, 200, 128, 127, 255, 0]

test "three ways to count" {
    assert(count_big(B, 6) == 3)
    assert(count_big_sorted(B, 6) == 3)
    assert(count_big_select(B, 6) == 3)
}
```

```sh
cpu-lang sim branches.cl -t 0
```

```text
╭─ count_big · boucle ligne 6 · Golden Cove (Intel Alder Lake P-core (Core 12e gén.)) ──────────╮
│   cycles / itération    14.75                                                                 │
│   ...                                                                                         │
│   borne branchements    10.11  0.51 mauvaise(s) prédiction(s)/itér. × ~20 cycles ◀ goulot     │
│   ...                                                                                         │
│                                branchements (prédicteur tage)                                 │
│   ligne   branchement                 issues    condition vraie   mal prédit   coût c/itér.   │
│  ───────────────────────────────────────────────────────────────────────────────────────────  │
│       7   jb <si non (a[i] >= 128)>   données               50%        50.5%          10.11   │
│       6   jb <début de boucle>        boucle               100%         0.0%           0.00   │
...
╭─ count_big_sorted · boucle ligne 18 · Golden Cove (Intel Alder Lake P-core (Core 12e gén.)) ──╮
│   cycles / itération    1.14                                                                  │
│   borne ports           1.00  2 uops sur p0+p6 ◀ goulot                                       │
│   ...                                                                                         │
│      19   jb <si non (a[i] >= 128)>   données               50%         0.0%           0.00   │
...
╭─ count_big_select · boucle ligne 30 · Golden Cove (Intel Alder Lake P-core (Core 12e gén.)) ──╮
│   cycles / itération    1.00                                                                  │
│   borne ports           1.00  2 uops sur p0+p6 ◀ goulot                                       │
│   borne front-end       1.00  6 uops fusionnés / 6 par cycle                                  │
│   borne dépendances     1.00  chaîne portée par la boucle                                     │
```

On random bytes, the `if` is true half the time, and the predictor cannot do better than
chance. It is wrong 50.5% of the time (`mal prédit`), and the loop takes 14.75 cycles per
element instead of about 1. The report says so and suggests a fix:

```text
│ → Branchement ligne 7 mal prédit 51% du temps (≈10.1 c/itér. perdus): une version sans
│ branchement (setcc/cmov) ou des données triées/partitionnées éviteraient ces vidages du pipeline.
```

("Branch on line 7 mispredicted 51% of the time: a branch-free version (setcc/cmov) or
sorted/partitioned data would avoid these pipeline flushes.") With sorted data, the same code
runs at 1.14 cycles. The third version needs no prediction at all, which brings us to `select`.

## `select(c, x, y)`: no branch

`select(c, x, y)` is `x` if the comparison `c` holds, otherwise `y`. It always compiles to a
`cmp` and a `cmov` (`csel` on aarch64), never to a jump. **Both values are computed.** In the
loop above:

```text
.Lcount_big_select_loop0:
    # 31: x = a[i]
    movzx edx, byte ptr [rdi + rcx]              # 31: movzx x, byte [a + i]
    # 32: __c32_0 = c + 1
    lea r8, [rax + 1]                            # 32: lea __c32_0, [c + 1]
    # 32: c = select(x >= 128, __c32_0, c)
    cmp rdx, 128                                 # 32: cmp x, 128
    cmovae rax, r8                               # 32: cmovae c, __c32_0
```

`c + 1` is always computed (`lea`), then `cmovae` keeps it or not. The first argument is a
comparison or a `bool`. The values can be integers or pointers, and also floats or vectors (then
`vcmp` + `vblendv`).

A classic use is a binary search. Which way it goes is pure chance for the predictor, so a
branch-free step is worth it:

```cl
fn smaller(x: u64, y: u64) -> u64 {
    return select(x < y, x, y)
}

// the last index where a[i] <= key, in a sorted array with a[0] <= key (no branch in the loop body)
fn lower(a: ptr<u64>, n: u64, key: u64) -> u64 {
    var at: u64 = 0
    var len: u64 = n
    while (len > 1) {
        var half: u64 = len >> 1
        var mid: u64 = at + half
        at = select(a[mid] <= key, mid, at)
        len -= half
    }
    return at
}

global S: [u64; 8] = [1, 3, 5, 7, 9, 11, 13, 15]

test "select" {
    assert(smaller(3, 8) == 3)
    assert(smaller(8, 3) == 3)
    assert(lower(S, 8, 1) == 0)
    assert(lower(S, 8, 8) == 3)
    assert(lower(S, 8, 15) == 7)
    assert(lower(S, 8, 100) == 7)
}
```

```text
smaller:
    cmp rdi, rsi                                 # 2: cmp x, y
    mov rax, rsi                                 # 2: mov rax, y
    cmovb rax, rdi                               # 2: cmovb rax, x
```

and on aarch64 (`cpu-lang asm --target aarch64`):

```text
smaller:
    mov x8, x0
    cmp x8, x1                                    // 2: return select(x < y, x, y)
    csel x0, x8, x1, lo                           // 2: return select(x < y, x, y)
```

`select` is not always better. A well-predicted jump costs less than a `cmov`, because the
`cmov` puts both inputs on the dependency chain: the next iteration must wait for it. In
`count_big_select`, the simulator shows the chain on `c` as one of the three bounds at 1.00
cycle. Use `select` when the data decide at random. When they follow a pattern, keep the
`if`. `max(a, b)` and `min(a, b)` on integers are branch-free in the same way.

## `@branch`: telling the simulator

When `@data` describes the array, the simulator computes the outcome of each branch from the
values. When it does not, the outcome is unknown, and you can declare it with `@branch` before
the `if`. `@branch` can also carry a **contract** on that one branch:

```cl
// No @data for the contents of a: the if declares how often it is true.
@data(n = 4096)
fn count_rare(a: ptr<u64>, n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        @branch(taken = 10%)
        if (a[i] >= 90) { c += 1 }
        i += 1
    }
    return c
}

// A contract on one branch, checked on sorted data, then on random data.
@data(n = 32768, a = sorted(0, 255))
fn count_sorted(a: ptr<u8>, n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        @branch(mispredict_rate <= 0.02)
        if (a[i] >= 128) { c += 1 }
        i += 1
    }
    return c
}

@data(n = 32768, a = uniform(0, 255))
fn count_random(a: ptr<u8>, n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        @branch(mispredict_rate <= 0.02)
        if (a[i] >= 128) { c += 1 }
        i += 1
    }
    return c
}
```

```text
╭─ count_rare · boucle ligne 6 · Golden Cove (Intel Alder Lake P-core (Core 12e gén.)) ────────────╮
│   cycles / itération    4.72                                                                     │
│   borne branchements    2.18  0.11 mauvaise(s) prédiction(s)/itér. × ~20 cycles ◀ goulot         │
│       8   jb <si non (a[i] >= 90)>        profil               10%        10.9%           2.17   │
│           @branch(taken = 10%)                                                                   │
╭─ count_sorted · boucle ligne 19 · Golden Cove (Intel Alder Lake P-core (Core 12e gén.)) ─────────╮
│   cycles / itération    1.14                                                                     │
│   @expect ✔             mispredict_rate <= 0.02   (obtenu 0.00)                                  │
╭─ count_random · boucle ligne 31 · Golden Cove (Intel Alder Lake P-core (Core 12e gén.)) ─────────╮
│   cycles / itération    14.75                                                                    │
│   @expect ✘             mispredict_rate <= 0.02   (obtenu 0.51)                                  │
```

- `@branch(taken = 10%)` is a **profile**: the condition is true 10% of the time, drawn at
  random (deterministically). The predictor model then gets about 11% of them wrong. The
  issue column says `profil`, where the other examples say `données` (data). A repeating
  pattern can be declared too: `@branch(pattern = "TTN")`.
- `@branch(mispredict_rate <= 0.02)` is checked by the simulator for this branch alone. On
  sorted data it holds. On random data it fails (`obtenu 0.51`: "got 0.51"), and `cpu-lang sim`
  exits with status 1, so a CI job fails.

`@branch` does not change the generated code. It only describes the branch to the simulator
and states what you expect of it. [Chapter 7](07-seeing-the-cpu.md) covers `@data` and the
other contracts.

## `@cold`: a rare path out of the way

`@cold` before an `if` says that its `then` block is rare: an error, a slow path, a report.
This *does* change the code. Here is a loop that calls an external function when it sees a
value that should not be there:

```cl
extern fn report(i: u64)

// Sum of a[0..n]; an element above limit is reported, which should never happen.
fn sum_checked(a: ptr<u64>, n: u64, limit: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        @cold
        if (a[i] > limit) {
            report(i)
        }
        s += a[i]
        i += 1
    }
    return s
}
```

Without `@cold`, the call shapes the whole function. Every variable that lives across the call
needs a callee-saved register, so the function starts with five `push`es and copies its
arguments out of `rdi`, `rsi` and `rdx`:

```text
sum_checked:
    # 4: rbx est callee-saved (ABI System V), pris par 'i': sauvegardé à l'entrée
    push rbx                                     # 4: push rbx
    # 4: rbp est callee-saved (ABI System V), pris par 'a': sauvegardé à l'entrée
    push rbp                                     # 4: push rbp
    ...
```

With `@cold`:

```text
.Lsum_checked_loop0:
    cmp qword ptr [rdi + rcx*8], rdx             # 9: cmp qword [a + i*8], limit
    ja .Lsum_checked_cold1                       # 9: ja <froid si (a[i] > limit)>
.Lsum_checked_endif1:
    # 12: s += a[i]
    add rax, [rdi + rcx*8]                       # 12: add s, [a + i*8]
    # 13: i += 1
    add rcx, 1                                   # 13: add i, 1
    cmp rcx, rsi                                 # 7: cmp i, n
    jb .Lsum_checked_loop0                       # 7: jb <début de boucle>
    ...
.Lsum_checked_cold1:
    # 10: @cold : 's' gardé dans le cadre pendant l'appel (il vit dans rax, que l'appel écrit)
    mov qword ptr [rsp], rax                     # 10: mov [rsp + 0], s
    ...
    call report@PLT                              # 10: call report
    # 10: @cold : rendu à 's' après l'appel (il vit dans rax, que l'appel écrit)
    mov rax, qword ptr [rsp]                     # 10: mov s, [rsp + 0]
    ...
    jmp .Lsum_checked_endif1                     # 8: jmp <retour du bloc froid>
```

The compiler did three things:

1. It moved the block **after the function's code**. The hot path runs straight through, and
   its only trace of the rare case is a `ja` that is not taken (`froid si`: "cold if").
2. It made the variables used in the block weigh 64 times less when it ranks variables for
   registers.
3. The call no longer reserves callee-saved registers. The variables stay in their ordinary
   registers, and the cold block alone saves them in the frame around the call and restores
   them afterwards (`gardé dans le cadre`: "kept in the frame"; `rendu`: "given back").

The hot loop is now the same four instructions as a loop without any check, plus one
predicted compare-and-jump.

## Summary

| construct | compiles to | watch for |
|---|---|---|
| `if (c) { } else { }` | `cmp` + jump on the opposite condition | mispredictions on random data |
| `while`, `for (;;)` | entry test, then one backward jump | |
| `do { } while (c)` | one backward jump | |
| `break`, `continue` | one conditional jump | |
| `match` | jump table, or one compare per value | the indirect jump's target prediction |
| `defer` | its body copied before each exit | |
| `select(c, x, y)` | `cmp` + `cmov` / `csel` | both values computed; on the dependency chain |
| `@branch(...)` | nothing: a profile or a contract for the simulator | |
| `@cold` | the block moved out of line, its call saves its own registers | |

Next: [4. Functions](04-functions.md)
