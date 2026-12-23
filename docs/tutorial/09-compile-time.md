# 9. Compile time

Fast code is often repetitive: four accumulators instead of one, the same loop for `f32` and for `u64`, a table of 256 CRC values. In C you copy and paste, write macros, or use C++ templates. cpu-lang has one mechanism for all of it, `comptime`: code that runs in the compiler and produces ordinary code.

The rule from chapter 7 still holds. Everything `comptime` produces is plain cpu-lang that you can print (`cpu-lang expand`, at the end of this chapter), and nothing is decided at run time behind your back: no vtables, no hidden calls, no boxing.

## `comptime` constants and loops

`comptime U = 4` is a constant known to the compiler. `comptime for` copies its body once per value, and `acc#k` builds a name from `k`: `acc0`, `acc1`, ...

```cl
// U accumulators, written once
@data(n = 4096)
fn dot(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    comptime U = 4
    var i: u64 = 0
    var x: f32x8
    comptime for k in 0..U {
        var acc#k: f32x8 = 0
    }
    while (i < n) {
        comptime for k in 0..U {
            x = a[i + k * 8]
            acc#k = acc#k + x * b[i + k * 8]
        }
        i += 8 * U
    }
    comptime for k in 1..U {
        acc0 = acc0 + acc#k
    }
    return hsum(acc0)
}

@expect(golden_cove: cycles_per_iter <= 5.5)
schedule dot8 = dot(U = 8)

test "dot" {
    var a: [f32; 64]
    var b: [f32; 64]
    for (var i: u64 = 0; i < 64; i += 1) {
        a[i] = 1.0
        b[i] = f32(i)
    }
    assert(dot(&a[0], &b[0], 64) == 2016.0)
    assert(dot8(&a[0], &b[0], 64) == 2016.0)
}
```

Operations between constants are computed (`k * 8`, `8 * U`), so `a[i + k * 8]` ends up as an address displacement, not a multiplication. The four accumulators are four independent chains: the loop runs at 4 cycles per turn on Golden Cove for 32 floats, where one accumulator would take 4 cycles for 8.

A constant, a loop bound or an array size takes a **constant expression**: integers, `const` integers, `comptime` constants, `size_of(T)`, `align_of(T)`, and `+ - * / % << >> & | ^`. The arithmetic is exact: a division by zero or a result that does not fit in 64 bits is an error at its line. Float and bool constants write their type: `comptime K: f32 = 2.5`, `comptime B: bool = U > 2`.

### Steps, lists and pairs

`comptime for` can also step (`0..8 step 2`), or walk a list of constants or pairs. A sorting network is written as its list of comparators:

```cl
fn twice(comptime T: type, x: T) -> T {
    comptime if (size_of(T) == 1) {
        return T(u64(x) * 2)
    } else {
        return x + x
    }
}

// a sorting network, written as its comparators
fn sort4(p: ptr<u64>) {
    comptime for k in 0..4 {
        var v#k: u64 = p[k]
    }
    var lo: u64
    comptime for (i, j) in [(0, 2), (1, 3), (0, 1), (2, 3), (1, 2)] {
        lo = min(v#i, v#j)
        v#j = max(v#i, v#j)
        v#i = lo
    }
    comptime for k in 0..4 {
        p[k] = v#k
    }
}

test "comptime if and lists" {
    assert(twice(u8, 200) == 144)
    assert(twice(u64, 200) == 400)
    var a: [u64; 4]
    a[0] = 9
    a[1] = 3
    a[2] = 7
    a[3] = 1
    sort4(&a[0])
    assert(a[0] == 1)
    assert(a[1] == 3)
    assert(a[2] == 7)
    assert(a[3] == 9)
}
```

`sort4` compiles to loads, `cmp`/`cmov` pairs and stores, with no loop and no branch.

### `comptime if`

`twice` above uses `comptime if`: the condition is a constant expression, and only the branch taken is kept, with no comparison or jump. The discarded branch is not compiled or checked (it only has to parse), so it can hold code that makes sense only for another type.

### Walking the fields of a struct

`comptime for f in fields(T)` copies its body once per field, in order. `field(p, f)` is the field itself, read or written; `type_of(f)`, `offset_of(f)` and `name_of(f)` describe it:

```cl
struct P { x: u32, y: u64, tag: u8 }

fn same(comptime T: type, a: ptr<T>, b: ptr<T>) -> bool {
    comptime for f in fields(T) {
        if (field(a, f) != field(b, f)) {
            return 0
        }
    }
    return 1
}

test "fields" {
    var p: [P; 2]
    p[0].x = 1
    p[0].y = 2
    p[0].tag = 3
    p[1].x = 1
    p[1].y = 2
    p[1].tag = 3
    assert(same(P, &p[0], &p[1]))
    p[1].tag = 4
    assert(same(P, &p[0], &p[1]) == 0)
}
```

Padding bytes belong to no field, so they are never compared. `std.hash` uses this to make any struct a `Map` key.

## Schedules and `explore`

The `comptime` constants at the top of a function are its **schedule parameters**: the computation is written once, and how to run it (how many accumulators, how far to unroll) is chosen separately. `schedule dot8 = dot(U = 8)` in the example above creates a second function, `dot8`, with its own contracts.

How do you choose `U`? `cpu-lang explore` simulates every value and compares the cost per element (`--per` gives the elements per turn, as a formula of the constants):

```sh
cpu-lang explore dot.cl -f dot --set U=1,2,4,6,8 --per "8*U"
```

```text
                                  planifications de dot · Golden Cove

  U   c/itér.   élém./itér.   c/élément   goulot               uops/itér.       registres
 ──────────────────────────────────────────────────────────────────────────────────────────────────────
  1      4.00             8       0.500   dépendances (4.00)            5   2 gpr · 2 vec
  2      4.00            16       0.250   dépendances (4.00)            8   2 gpr · 3 vec
  4      4.00            32       0.125   dépendances (4.00)           14   2 gpr · 5 vec
  6      4.00            48       0.083   ports (4.00)                 20   2 gpr · 7 vec   ◀ meilleur
  8      5.33            64       0.083   ports (5.33)                 26   2 gpr · 9 vec
```

On Golden Cove, the FMA latency (4 cycles) needs 6 chains; beyond that, the three load ports are the limit. With `--uarch gracemont`, 4 accumulators already reach the limit (0.250 per element, ports). That is the `dot_tuned` schedule pair of chapter 7. `explore --set ... --apply` writes the best point back into the file as a `schedule`.

### Named choices

A `comptime` constant can also hold a **name**: a decision that a C compiler would take on its own. `match lower(D)` chooses how a `match` is compiled: `table` (a jump table), `tree` (a binary search) or `chain` (one comparison per value):

```cl
@data(n = 4096, ops = uniform(0, 7))
fn run(ops: ptr<u64>, n: u64) -> u64 {
    comptime D = table
    var acc: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var op: u64 = ops[i]
        match lower(D) (op) {
            0 => { acc += 1 }
            1 => { acc += 3 }
            2 => { acc ^= 5 }
            3 => { acc = acc * 3 }
            4 => { acc -= 1 }
            5 => { acc += 7 }
            else => { acc += 2 }
        }
    }
    return acc
}

schedule run_chain = run(D = chain)

test "both lowerings agree" {
    var ops: [u64; 16]
    for (var i: u64 = 0; i < 16; i += 1) {
        var k: u64 = i * 5
        ops[i] = k % 8
    }
    assert(run(&ops[0], 16) == run_chain(&ops[0], 16))
}
```

```sh
cpu-lang explore match.cl -f run --set D=table,tree,chain
```

```text
      D   c/itér.   goulot                 uops/itér.       registres
 ──────────────────────────────────────────────────────────────────────────────────
  table     29.22   branchements (17.81)         8.75   6 gpr · 0 vec
   tree     30.97   branchements (21.17)         8.54   4 gpr · 0 vec
  chain     22.72   branchements (16.04)         9.12   4 gpr · 0 vec   ◀ meilleur
```

On random opcodes, the indirect jump of the table is mispredicted almost every turn; the chain's conditional jumps are predicted a little better. The intuition "a jump table is always faster" does not survive the simulation. The same mechanism chooses a data layout: `p: ptr<Sample> layout(L)` with `L` = `aos` or `soa`.

## Generics: `comptime T: type`

A `comptime T: type` parameter makes a function generic. It is never compiled as such: each call names its types, and gets the **instance** where `T` is replaced everywhere.

```cl
fn total(comptime T: type, a: ptr<T>, n: u64) -> T {
    var s: T = T(0)
    for (var i: u64 = 0; i < n; i += 1) {
        s += a[i]
    }
    return s
}

fn mean(comptime T: type, a: ptr<T>, n: u64) -> f64 {
    return f64(total(T, a, n)) / f64(n)
}

test "one source, two instances" {
    var a: [u64; 4]
    var b: [f64; 4]
    for (var i: u64 = 0; i < 4; i += 1) {
        a[i] = i
        b[i] = f64(i) * 0.5
    }
    assert(total(u64, &a[0], 4) == 6)
    assert(total(f64, &b[0], 4) == 3.0)
    assert(mean(u64, &a[0], 4) == 1.5)
}
```

The assembly shows each instance under its own name:

```text
total__u64:
    # instance de total(T = u64)
...
total__f64:
    # instance de total(T = f64)
...
mean__u64:
    # instance de mean(T = u64)
...
    call total__u64                              # 10: call total__u64
```

One instance per set of types, shared by all calls that name it. The instance compiles exactly like the same function written by hand for that type. `@expect(...)` followed by `schedule sum_f32 = sum(T = f32)` gives an instance a name and its own contracts; that is how `std.reduce` attaches cost contracts to `sum_f32`, `sum_u64` and the rest.

Inside a generic, `size_of(T)`, `min_of(T)`, `max_of(T)`, `is_signed(T)` and `is_float(T)` ask questions about the type, and `comptime if (T == f32)` compares types.

## Interfaces and `impl`

An interface names methods; an `impl` writes them for a type. A generic constrained by the interface calls `T.area(p, i)`, and each instance calls the right function directly:

```cl
struct Circle { r: f64 }
struct Square { side: f64 }

interface Shape {
    fn area(p: ptr<Self>, i: u64) -> f64
}

impl Shape for Circle {
    fn area(p: ptr<Circle>, i: u64) -> f64 {
        return 3.0 * p[i].r * p[i].r
    }
}

impl Shape for Square {
    fn area(p: ptr<Square>, i: u64) -> f64 {
        return p[i].side * p[i].side
    }
}

fn total_area(comptime T: Shape, p: ptr<T>, n: u64) -> f64 {
    var s: f64 = 0.0
    var i: u64 = 0
    @expect(indirect_calls_per_iter == 0)
    while (i < n) {
        s += T.area(p, i)
        i += 1
    }
    return s
}

test "static dispatch" {
    var c: [Circle; 2]
    c[0].r = 1.0
    c[1].r = 2.0
    var q: [Square; 3]
    for (var i: u64 = 0; i < 3; i += 1) {
        q[i].side = 2.0
    }
    assert(total_area(Circle, &c[0], 2) == 15.0)
    assert(total_area(Square, &q[0], 3) == 12.0)
    assert(Circle.area(&c[0], 1) == 12.0)
}
```

The methods become `Circle__area` and `Square__area`, and the instances `total_area__Circle` and `total_area__Square` each contain a direct `call Circle__area` or `call Square__area`. No table of methods is generated; `@expect(indirect_calls_per_iter == 0)` writes that down. Each `impl` is checked against its interface (a missing method or a different signature is an error), and an instance for a type without `impl` is refused. If you want dynamic dispatch, write a function pointer (`fn(ptr<Circle>, u64) -> f64`): then the indirect call is in the source, and the metric counts it.

## Values as parameters: `comptime k: u64`

A `comptime` parameter of an integer type is a number known at compile time. Each value gets its own instance, and the value is a constant in the body:

```cl
fn power(comptime n: u64, x: u64) -> u64 {
    comptime if (n == 0) {
        return 1
    } else {
        return x * power(n - 1, x)
    }
}

@comptime
fn gcd(a: u64, b: u64) -> u64 {
    while (b != 0) {
        var r: u64 = a
        r %= b
        a = b
        b = r
    }
    return a
}

@comptime
fn crc8(x: u64) -> u64 {
    var c: u64 = x
    for (var k: u64 = 0; k < 8; k += 1) {
        if ((c & 128) != 0) {
            c = ((c << 1) ^ 7) & 255
        } else {
            c = (c << 1) & 255
        }
    }
    return c
}

const G: u64 = gcd(48, 36)
const SQUARES: [u16; 8] = |i| i * i
const CRC: [u8; 256] = |i| crc8(i)
global BUF: [u8; gcd(96, 64) * 2]

test "compile-time values" {
    assert(power(5, 2) == 32)
    assert(G == 12)
    assert(SQUARES[7] == 49)
    assert(CRC[1] == 7)
    assert(gcd(10, 4) == 2)          // also callable at run time
    BUF[63] = 1
    assert(BUF[63] == 1)
}
```

`power(5, 2)` calls `power__5`, which calls `power__4`, and so on down to `power__0`, where the `comptime if` stops the recursion. The argument must be a constant expression; a variable is refused.

## Functions at compile time: `@comptime fn`

A function marked `@comptime`, like `gcd` and `crc8` above, is run by the compiler wherever a constant is expected: a `const`, a table, an array size, a `comptime` constant or argument. Elsewhere it is an ordinary function, called at run time (`gcd(10, 4)` in the test). The results are the machine's: each operation wraps in its type, `/` rounds toward zero.

The mark is a promise, checked where the function is written: integers and bools, local integer arrays, `const` tables, calls to other `@comptime` functions. No floats (compiled code may fuse `a * b + c` and round differently), no structs, no system calls, no assembly. A division by zero or an out-of-bounds index during evaluation is a compile error with its line.

## Computed tables

`const SQUARES: [u16; 8] = |i| i * i` fills a table with a closure of the index, evaluated at compile time. The values land in `.rodata`, with no start-up code:

```text
SQUARES:
    .short 0, 1, 4, 9, 16, 25, 36, 49
    .size SQUARES, 16
    .globl CRC
CRC:
    .byte 0, 7, 14, 9, 28, 27, 18, 21, 56, 63, 54, 49, 36, 35, 42, 45, ...
```

A value that does not fit the element type is an error that names the element; write `u8(...)` to truncate on purpose.

## Closures

A parameter `comptime f: fn(T) -> T` takes a function at compile time: a closure, or the name of a function. The closure is never called: each `f(e)` in the instance becomes a copy of its body.

```cl
fn apply(comptime T: type, a: ptr<T>, n: u64, comptime f: fn(T) -> T) {
    for (var i: u64 = 0; i < n; i += 1) {
        a[i] = f(a[i])
    }
}

fn double(x: u64) -> u64 {
    return x + x
}

fn above(comptime T: type, a: ptr<T>, n: u64, comptime p: fn(T) -> bool) -> u64 {
    var k: u64 = 0
    k = count(i in 0..n, unroll = 4) p(a[i])
    return k
}

test "closures" {
    var a: [u64; 5]
    for (var i: u64 = 0; i < 5; i += 1) {
        a[i] = i
    }
    var k: u64 = 10
    apply(u64, &a[0], 5, |x| [k] x * k + 1)
    assert(a[4] == 41)
    apply(u64, &a[0], 5, double)
    assert(a[4] == 82)
    var lim: u64 = 30
    assert(above(u64, &a[0], 5, |x| [lim] x > lim) == 3)
}
```

- **Captures are written.** `[k]` lists what the closure copies from the caller. Captures are by value, read-only, and passed to the instance as extra parameters (registers only: no arrays or structs).
- **A closure in a reduction becomes its comparison.** `count(...) p(a[i])` with `p = |x| [lim] x > lim` is exactly `count(...) a[i] > lim`, vectorized.
- **A closure never escapes.** In the instance, `f` can be called and nothing else: storing it in a variable or returning it is an error.
- A named function (`double`) gives a shared instance that calls it.

Forgetting a capture is an error that tells you what to write:

```cl-error
fn apply(comptime T: type, a: ptr<T>, n: u64, comptime f: fn(T) -> T) {
    for (var i: u64 = 0; i < n; i += 1) {
        a[i] = f(a[i])
    }
}

fn caller(a: ptr<u64>, n: u64) {
    var k: u64 = 10
    apply(u64, a, n, |x| x * k)
}
```

```text
f_err.cl:9:1: erreur: apply(u64, a, n, |x| x * k): |x| x * k lit k sans le capturer ; écris |x| [k]
...
```

("reads k without capturing it; write `|x| [k] ...`".)

## Generic structs

A struct can take types and sizes as parameters. Each written type (`Pair<u8, f64>`, `Ring<u64, 4>`) creates an instance, an ordinary struct with C layout:

```cl
struct Pair(comptime A: type, comptime B: type) { a: A, b: B }

struct Ring(comptime T: type, comptime N: u64) { head: u64, tail: u64, data: [T; N] }

fn ring_push(comptime T: type, comptime N: u64, r: ptr<Ring<T, N>>, x: T) -> bool {
    comptime assert(N & (N - 1) == 0, "N: a power of two")
    if (r[0].tail - r[0].head == N) {
        return 0
    }
    r[0].data[r[0].tail & (N - 1)] = x
    r[0].tail += 1
    return 1
}

fn ring_pop(comptime T: type, comptime N: u64, r: ptr<Ring<T, N>>) -> T {
    var x: T = r[0].data[r[0].head & (N - 1)]
    r[0].head += 1
    return x
}

test "generic structs" {
    var p: Pair<u8, f64>
    p.a = 1
    p.b = 2.5
    assert(size_of(Pair<u8, f64>) == 16)
    var r: Ring<u64, 4>
    r.head = 0
    r.tail = 0
    for (var i: u64 = 0; i < 4; i += 1) {
        assert(ring_push(u64, 4, &r, i * 10))
    }
    assert(ring_push(u64, 4, &r, 99) == 0)
    assert(ring_pop(u64, 4, &r) == 0)
    assert(ring_push(u64, 4, &r, 40))
    assert(ring_pop(u64, 4, &r) == 10)
}
```

In the instance `ring_push(T = u64, N = 4)`, `r[0].tail & (N - 1)` is `and rax, 3`. `Pair<u8, f64>` is 16 bytes, with 7 bytes of padding after `a`, as in C (`cpu-lang layout` shows it).

`comptime assert(cond, "message")` emits nothing; if the condition is false, the compilation fails with the message and the instance that caused it:

```cl-error
struct Ring(comptime T: type, comptime N: u64) { head: u64, tail: u64, data: [T; N] }

fn ring_push(comptime T: type, comptime N: u64, r: ptr<Ring<T, N>>, x: T) -> bool {
    comptime assert(N & (N - 1) == 0, "N: a power of two")
    if (r[0].tail - r[0].head == N) {
        return 0
    }
    r[0].data[r[0].tail & (N - 1)] = x
    r[0].tail += 1
    return 1
}

fn use_it(x: u64) -> bool {
    var r: Ring<u64, 6>
    r.head = 0
    r.tail = 0
    return ring_push(u64, 6, &r, x)
}
```

```text
g_err.cl:17:1: erreur: ring_push(u64, 6, ...) : N: a power of two (faux : 4 == 0)
```

The standard library's `Vec<T>`, `Map<K, V>` and `Option<T>` are generic structs and unions written this way.

## `@opt(...)`: optimizations you ask for

The compiler does not optimize behind your back: a program without `@opt` always gives the same assembly. An optimization pass runs only where you name it, in the order written:

```cl
@data(n = 4096, a = uniform(0, 255))
fn scaled_sum(a: ptr<u64>, n: u64, scale: u64, bias: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    @opt(licm, require(cycles_per_iter <= 1.5))
    while (i < n) {
        s += a[i] * (scale * bias + 1)
        i += 1
    }
    return s
}

test "same result with the pass" {
    var a: [u64; 4]
    for (var i: u64 = 0; i < 4; i += 1) {
        a[i] = i
    }
    assert(scaled_sum(&a[0], 4, 2, 3) == 42)
}
```

`licm` moves what the loop recomputes identically out of it. `require(...)` changes nothing: it simulates the scope after the passes and checks the contract at compile time; if it does not hold, the compilation fails with both values. `cpu-lang asm --passes` shows what each pass did:

```sh
cpu-lang asm scaled.cl --passes
```

```text
// 1. scaled_sum, ligne 5 : licm : avant la boucle : scale * bias + 1 (boucle ligne 6)
    if (i < n) {
        var licm: u64 = scale * bias + 1
        do {
            s += a[i] * licm
            i += 1
        } while (i < n)
    }

// 2. scaled_sum, ligne 5 : require(cycles_per_iter <= 1.5) : 1.00, sans les passes 2.00
```

The passes: `inline(f)`, `sroa(v)` (a local struct becomes one variable per field), `flatten(it)` (an external iterator fused into its loop), `licm`, `cse`, `strength_reduce`, `lftr`, `if_convert` (branches become `cmov`/`csel`), `fuse`, `fission`, and `require`. `@opt(...)` goes before a function or a loop; `opt(...) { ... }` applies to a block. A pass that cannot apply is an error with its reason; under `try(...)` the code stays as written and the report says why.

You do not have to guess which passes help. `explore --opt` tries sequences of passes on each outer loop and simulates them (`--apply` writes the winner above the loop):

```sh
cpu-lang explore scaled.cl -f scaled_sum --opt     # on the same function without its @opt line
```

```text
passes de scaled_sum, boucle ligne 5
           · Golden Cove

  plan         c/tour
 ──────────────────────────────────
  sans passe     2.00
  @opt(licm)     1.00   ◀ meilleur
```

One pass hands the choice to a solver: `extract` puts each integer computation of the scope in an e-graph, every equivalent form at once (`x * 9`, `(x << 3) + x`, ...), and an integer linear program picks the cheapest one for the core's ports, and for the latency of a chain the loop carries. The solver never decides in silence: it runs only where you write `@opt(extract)`, and its choice, with the constraint that bounds it, is a comment in the assembly. It needs the optional `solve` dependency (`uv sync --extra solve`).

```cl
@opt(extract)
fn chain(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        x = x * 3 + 1
        s += x * 9
        i += 1
    }
    return s
}

test "the forms compute the same" {
    var a: [u64; 2]
    a[0] = 5
    a[1] = 18446744073709551615
    assert(chain(&a[0], 2) == (5 * 3 + 1) * 9 + (18446744073709551615 * 3 + 1) * 9)
}
```

```text
    # @opt(extract) ligne 7 : x * 3 + 1 → x + (x + 1 + x) (la chaîne portée par x sature : 2 cycles de latence par évaluation ; figé dans chain.choices)
```

`imul` takes 3 cycles and each turn waits for the previous `x`: three additions take 2, the first one a `lea t, [x + 1]` that Golden Cove executes at rename. The model also counts what the front end renames, copies included: x86 arithmetic has two operands, so `x + (x << 1) + 1` would start with `mov r8, x` to keep `x` for the addition, and this form needs no copy (`lea`, then `add r8, x`, then `add x, r8`). On Gracemont or Neoverse N2 the costs differ, and so may the choice.

The choice is frozen: it is written to `chain.choices` beside the source, and every later compilation reads it before asking the solver. Commit it with the source, like a `.profile`: with or without the solver installed, the assembly is the same, byte for byte. Each form read back is checked against the e-graph, so a hand-edited form the equalities do not prove is an error; delete an entry to choose again.

`extract(block)` goes one step further and takes each basic block of the scope whole: a run of integer assignments with no jump between them. Their values are chosen together, so a value two lines read is computed once, in a new variable, and the model counts the copies and the registers the block needs. The block replaces the forms chosen line by line only where it costs less as written; the note shows the block before and after, one line per assignment:

```cl
fn both(x: u64, y: u64, z: u64, n: u64) -> u64 {
    var u: u64 = 0
    var v: u64 = 0
    var i: u64 = 0
    @opt(extract(block))
    while (i < n) {
        u += x * 9 + y
        v += x * 9 + z
        i += 1
    }
    return u + v
}

test "the block computes the same" {
    assert(both(1, 2, 3, 2) == 2 * (11 + 12))
    assert(both(18446744073709551615, 7, 1, 3) == 3 * (18446744073709551615 * 9 + 7) + 3 * (18446744073709551615 * 9 + 1))
}
```

```text
    # @opt(extract) lignes 7 à 9 : le bloc choisi ensemble, 2 cycles → 1.5 cycle par tour, 6 → 6 uops (le renommage sature : 9 instructions pour 6 par cycle)
    # @opt(extract)   - u += x * 9 + y
    # @opt(extract)   - v += x * 9 + z
    # @opt(extract)   - i += 1
    # @opt(extract)   + var t0: u64 = 9 * x
    # @opt(extract)   + u = u + (y + t0)
    # @opt(extract)   + v = v + (z + t0)
    # @opt(extract)   + i += 1
```

`u += x * 9 + y` is not one computation `@opt(extract)` takes alone (it updates `u`), but as a block the two lines share `x * 9`. A block's choice is frozen like an expression's: its key in `both.choices` is the block's exact text and the variables still read after it, and its lines are checked against the block's e-graph when read back. `cpu-lang advise` proposes the same rewrite on any loop's blocks and lets the simulator judge it.

With the optional `z3` dependency, `cpu-lang asm --validate` proves each pass: the function before and after are executed on symbolic inputs, and z3 looks for values that tell them apart.

## `cpu-lang expand`: every layer

All of this (comptime loops, schedules, reductions, generics, closures, `@inline`) is unfolded into plain cpu-lang before code generation. `cpu-lang expand` prints each layer: the source, the unfolded code (`déplié`), the rewritten code (`réécrit`: calls pulled out of conditions, inlining, struct fields in variables), the low-level instructions with variable names (`bas niveau`), and the assembly. Here is the unfolded layer of the `dot` function from the start of the chapter:

```sh
cpu-lang expand dot.cl -f dot
```

```text
── déplié
@data(n = 4096)
fn dot(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    var i: u64 = 0
    var x: f32x8
    var acc0: f32x8 = 0
    var acc1: f32x8 = 0
    var acc2: f32x8 = 0
    var acc3: f32x8 = 0
    if (i < n) {
        do {
            x = a[i + 0]
            acc0 = acc0 + x * b[i + 0]
            x = a[i + 8]
            acc1 = acc1 + x * b[i + 8]
            x = a[i + 16]
            acc2 = acc2 + x * b[i + 16]
            x = a[i + 24]
            acc3 = acc3 + x * b[i + 24]
            i += 32
        } while (i < n)
    }
    acc0 = acc0 + acc1
    acc0 = acc0 + acc2
    acc0 = acc0 + acc3
    return hsum(acc0)
}
```

The `while` became a guarded `do ... while` (one test before the loop, one jump per turn), and every `comptime for` became its copies. A reduction unfolds the same way into its main loop, its combination and its rest:

```text
── déplié
fn total4(a: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0
    ...
    var i: u64 = 0
    var s.0: f32x8 = 0
    var s.1: f32x8 = 0
    var i.last: u64 = n - 16
    if (n >= 16) {
        do {  // boucle sum, principale
            s.0 += a[i]
            s.1 += a[i + 8]
            i += 16
        } while (i <= i.last)
    }
    s.0 += s.1
    s = hsum(s.0)
    if (i < n) {
        do {  // boucle sum, reste
            s += a[i]
            i += 1
        } while (i < n)
    }
    ...
    return s
}
```

That is `s = sum(i in 0..n, unroll = 2) a[i]`. When something in the simulator's report surprises you, `expand` is how you see the code the simulator actually ran.

Next: [10. Concurrency](10-concurrency.md)
