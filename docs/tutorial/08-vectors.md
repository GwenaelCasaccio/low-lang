# 8. Vectors

A modern core does most of its arithmetic on vectors: one `vaddps` adds 8 floats, one `vpcmpeqb` compares 32 bytes. C compilers use them when they manage to prove it is safe, and you find out by reading the assembly. cpu-lang takes the opposite position: **a loop is vectorized because you wrote it that way, and a contract checks that it stayed that way**.

This chapter goes from vector types you handle yourself, through masks, to the constructs that write the vector loop for you: `for i in 0..n`, `sum`, `count`, `max`, `min`, and the standard library's `std.reduce` and `std.vec`.

## Vector types

A vector type names its lane type and lane count:

| type | lanes | x86-64 register | aarch64 (NEON) |
|---|---|---|---|
| `f32x8`, `f64x4`, `i32x8`, `i64x4`, `u8x32` | 256 bits | ymm | refused |
| `f32x4`, `f64x2`, `i32x4`, `i64x2`, `u8x16` | 128 bits | xmm | q register |

Reading `a[i]` into a vector loads the lanes starting at element `i`, and `a[i] = v` stores them. Arithmetic works lane by lane:

```cl
// eight floats at a time, by hand
@data(n = 4096)
fn dot8(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    var acc: f32x8 = 0
    var i: u64 = 0
    @expect(vector_bits == 256)
    while (i < n) {
        acc = acc + a[i] * b[i]
        i += 8
    }
    return hsum(acc)
}

fn biggest8(a: ptr<f32>) -> f32 {
    var v: f32x8 = a[0]
    return hmax(v)
}

// four 64-bit integers at a time
fn mix(a: ptr<i64>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        var v: i64x4 = a[i]
        var w: i64x4 = v + (v << 2)
        a[i] = w
        i += 4
    }
}

test "vector types" {
    var a: [f32; 16]
    var b: [f32; 16]
    for (var i: u64 = 0; i < 16; i += 1) {
        a[i] = f32(i)
        b[i] = 2.0
    }
    assert(dot8(&a[0], &b[0], 16) == 240.0)
    assert(biggest8(&a[0]) == 7.0)
    var c: [i64; 8]
    for (var j: u64 = 0; j < 8; j += 1) {
        c[j] = i64(j)
    }
    mix(&c[0], 8)
    assert(c[3] == 15)
    assert(c[7] == 35)
}
```

A few rules worth knowing:

- `acc + a[i] * b[i]` becomes one `vfmadd231ps` with its load folded in. Nothing else is fused: the expression maps to instructions by fixed rules.
- `hsum(v)`, `hmax(v)` and `hmin(v)` combine the lanes into one scalar, with a fixed sequence (`vextractf128`, `vaddps`, `vmovhlps`, `vaddps`, `vmovshdup`, `vaddss` for `hsum` of an `f32x8`).
- `splat(x)` copies a scalar into every lane (`vbroadcastss`).
- Integer lanes support `+ - & | ^`, and shifts by a constant (`v << 2`, `vpsllq`). `>>` shifts in zeros, even on an `i` type: AVX2 has no 64-bit arithmetic right shift. `*` exists on 32-bit lanes only.
- `bitcast(v)` reads the same bits as another type of the same width (`f64x4` to `i64x4`), with no instruction at all.

`dot8` has one accumulator, so each `vfmadd231ps` waits for the previous one: 4 cycles per turn on Golden Cove. The simulator says so, and chapter 7 showed the fix: more accumulators. You will see below that `sum` writes them for you.

## Masks

Comparing two vectors gives a **mask**: each lane is all ones where the comparison holds, zero elsewhere. A mask has the type of the vectors compared, and you can count it, combine it, or use it to choose:

```cl
// how many of the 8 floats are above lim: a compare gives a mask
fn above(a: ptr<f32>, lim: f32) -> u64 {
    var x: f32x8 = a[0]
    var l: f32x8 = splat(lim)
    var m: f32x8 = x > l
    return popcount(m)
}

// negative lanes become zero, without a branch
fn relu(a: ptr<f32>, n: u64) {
    var zero: f32 = 0.0
    var z: f32x8 = splat(zero)
    for (var i: u64 = 0; i + 8 <= n; i += 8) {
        var v: f32x8 = a[i]
        a[i] = select(v < z, z, v)
    }
}

// keep the lanes where the mask is on, zero elsewhere
fn keep_big(a: ptr<f32>, lim: f32) -> f32 {
    var x: f32x8 = a[0]
    var l: f32x8 = splat(lim)
    var m: f32x8 = x > l
    var kept: f32x8 = x & m
    return hsum(kept)
}

test "masks" {
    var a: [f32; 8]
    for (var i: u64 = 0; i < 8; i += 1) {
        a[i] = f32(i) - 3.0
    }
    assert(above(&a[0], 1.5) == 3)
    assert(keep_big(&a[0], 1.5) == 9.0)
    relu(&a[0], 8)
    assert(a[0] == 0.0)
    assert(a[5] == 2.0)
}
```

Here is what `above` becomes. `popcount` of a mask moves one bit per lane into a general register, then counts them:

```text
above:
    vmovups ymm1, [rdi]                          # 2: vmovups x, [a]
    vbroadcastss ymm2, xmm0                      # 3: vbroadcastss l, lim
    vcmpps ymm3, ymm1, ymm2, 14                  # 4: vcmpps m, x, l, 14
    vmovmskps eax, ymm3                          # 5: vmovmskps rax, m
    popcnt eax, eax                              # 5: popcnt rax, rax
    vzeroupper                                   # 5: vzeroupper
    ret                                          # 5: ret
```

And the loop of `relu`: `select` on vectors is a compare and a blend, lane by lane, both values computed:

```text
.Lrelu_loop0:
    vmovups ymm2, [rdi + rax*4]                  # 14: vmovups v, [a + i*4]
    vcmpps ymm4, ymm2, ymm1, 1                   # 15: vcmpps ymm4, v, z, 1
    vblendvps ymm3, ymm2, ymm1, ymm4             # 15: vblendvps ymm3, v, z, ymm4
    vmovups [rdi + rax*4], ymm3                  # 15: vmovups [a + i*4], ymm3
```

Comparisons on floats follow C: with a NaN, every comparison is false except `!=`.

### Loads under a mask

`mask(n)` turns on lanes 0 to n - 1, and `masked(a[i], on)` reads only those lanes (`vmaskmovps`): nothing is touched past the end of the array, so no fault.

```cl
// the sum of the first n floats (n <= 8): lanes past n are never read
fn head_sum(p: ptr<f32>, n: u64) -> f32 {
    var on: f32x8 = mask(n)
    var v: f32x8 = masked(p[0], on)
    return hsum(v)
}

test "masked" {
    var a: [f32; 8]
    for (var i: u64 = 0; i < 8; i += 1) {
        a[i] = 1.0
    }
    assert(head_sum(&a[0], 3) == 3.0)
    assert(head_sum(&a[0], 8) == 8.0)
}
```

NEON has no masked load: on aarch64, `masked` is an error.

## Element by element: `for i in 0..n`

Writing the vector loop by hand means also writing the scalar loop for the last few elements. `for i in 0..n` writes both:

```cl
@data(n = 4096)
fn axpy(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, k: f32, n: u64) {
    @expect(vector_bits == 256)
    @expect(scalar_fp_per_iter == 0)
    for i in 0..n, unroll = 2 {
        c[i] = a[i] * k + b[i]
    }
}

@data(n = 4096)
fn axpy_masked(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, k: f32, n: u64) {
    for i in 0..n, unroll = 2, tail = mask {
        c[i] = a[i] * k + b[i]
    }
}

test "axpy" {
    var a: [f32; 21]
    var b: [f32; 21]
    var c: [f32; 21]
    var d: [f32; 21]
    for (var i: u64 = 0; i < 21; i += 1) {
        a[i] = f32(i)
        b[i] = 1.0
        c[i] = -1.0
        d[i] = -1.0
    }
    axpy(&a[0], &b[0], &c[0], 2.0, 19)
    axpy_masked(&a[0], &b[0], &d[0], 2.0, 19)
    assert(c[18] == 37.0)
    assert(d[18] == 37.0)
    assert(c[19] == -1.0)
    assert(d[19] == -1.0)
}
```

- The body assigns elements of typed pointers. Each turn handles `unroll` vectors (here 2 × 8 floats); `k`, which no turn changes, is copied into every lane once, before the loop.
- The last elements (fewer than a full step) go through a scalar loop by default (`tail = scalar`). `tail = mask` handles them as one more vector under a mask (x86-64 only); `tail = none` declares that `n` is a multiple of the step. The test checks that nothing is written past `n`.
- Integer lanes vectorize `+ - & | ^`, and `*` on 32 bits. Anything else (8- and 16-bit elements, a 64-bit product, a call) goes one element at a time.
- Unchecked assumption: the arrays written do not overlap the arrays read.

The simulator names the loops it generated (`for, principale`, `for, reste`, `for, reste masqué`):

```text
╭─ axpy · boucle ligne 5 (for, principale) · Golden Cove (Intel Alder Lake P-core ...) ────╮
│   cycles / itération    1.67                                                             │
│   borne front-end       1.67  LSD: 10 uops rejoués depuis l'IDQ, 6 par cycle ◀ goulot    │
│   vectorisation         256 bits · 6 op. vectorielle(s), 0 flottante(s) scalaire(s) / itér.│
│   @expect ✔             vector_bits == 256   (obtenu 256.00)                             │
│   @expect ✔             scalar_fp_per_iter == 0   (obtenu 0.00)                          │
```

16 floats in 1.67 cycles. The masked tail costs 2.84 cycles for its one vector on Golden Cove (a masked store is 3 uops); the scalar tail would take up to 15 turns of 1 cycle.

## Checking it, not hoping for it

cpu-lang never vectorizes behind your back. A plain `while` over `a[i]` stays scalar, and if you meant it to be vectorized, the contract tells you:

```cl
@data(n = 4096)
fn scalar_scale(c: ptr<f32>, a: ptr<f32>, n: u64, k: f32) {
    var i: u64 = 0
    while (i < n) {
        c[i] = a[i] * k + 1.0
        i += 1
    }
}
```

With `@expect(vector_bits == 256)` in front of that loop, `cpu-lang sim` fails:

```text
│   vectorisation         aucune opération vectorielle · 0 op. vectorielle(s), 3 flottante(s) scalaire(s)│
│   @expect ✘             vector_bits == 256   (obtenu 0.00)                                           │
```

The vector metrics are `vector_bits` (the widest vector operation in the loop: 0, 128, 256 or 512), `packed_ops_per_iter` and `scalar_fp_per_iter`. Every float loop of `std.reduce` and `std.vec` carries `@expect(vector_bits == 256)`.

## Vector search: `@vectorize while`

A search loop has an early exit, which `for` does not allow. Write it as the scalar loop, and ask for the vector version:

```cl
// index of the first element greater than x, or n
@data(n = 4096, a = ramp(0, 1), x = 3000)
fn first_above(a: ptr<f32>, n: u64, x: f32) -> u64 {
    var i: u64 = 0
    @vectorize
    @expect(vector_bits == 256)
    while (i < n && a[i] <= x) {
        i += 1
    }
    return i
}

test "search" {
    var a: [f32; 100]
    for (var i: u64 = 0; i < 100; i += 1) {
        a[i] = f32(i)
    }
    assert(first_above(&a[0], 100, 41.5) == 42)
    assert(first_above(&a[0], 100, 1000.0) == 100)
    assert(first_above(&a[0], 3, 0.5) == 1)
}
```

8 floats are tested at a time: `vmovups`, `vcmpps` with the exit predicate, `vmovmskps`, then `tzcnt` finds the first lane that exits. The last elements go through one more vector that ends at `n` (it re-tests a few elements), and an array shorter than a vector through the original scalar loop: nothing is read past `n`. The simulator stops at the right vector, because it follows the values in each lane: 1.5 cycles per vector of 8 on Golden Cove, against about 1 cycle per element for the scalar loop.

Accepted forms: the six comparisons on `f32`/`f64`, and `==`/`!=` on 32-bit, 64-bit and byte elements (32 bytes per test). Anything else is an error that says so, rather than a loop that silently stays scalar.

## Declarative reductions: `sum`, `count`, `max`, `min`

A reduction combines all elements into one value. You write the computation; the compiler writes the vector loop, the combination of accumulators, the horizontal step and the scalar rest:

```cl
@data(n = 4096, a = uniform(0, 99), b = uniform(0, 99))
fn summary(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0.0
    s = sum(i in 0..n, unroll = 4) a[i] * b[i]
    var hi: f32 = 0.0
    hi = max(j in 0..n, unroll = 8) a[j]
    var lo: f32 = 0.0
    lo = min(q in 0..n, unroll = 8) a[q]
    var k: u64 = 0
    k = count(r in 0..n, unroll = 4) a[r] > b[r]
    return s + hi - lo + f32(k)
}

@data(n = 4096, a = uniform(0, 99), b = uniform(0, 99))
fn wins(a: ptr<f32>, b: ptr<f32>, n: u64) -> u64 {
    var k: u64 = 0
    @expect(vector_bits == 256)
    k = count(i in 0..n, unroll = 4) a[i] > b[i]
    return k
}

@data(n = 4096, a = uniform(0, 99), b = uniform(0, 99))
fn wins_popcnt(a: ptr<f32>, b: ptr<f32>, n: u64) -> u64 {
    var k: u64 = 0
    k = count(i in 0..n, unroll = 4, via = popcnt) a[i] > b[i]
    return k
}

@data(n = 4096, a = uniform(0, 1000000))
fn largest(a: ptr<u32>, n: u64) -> u32 {
    var m: u32 = 0
    m = max(i in 0..n, unroll = 4) a[i]
    return m
}

test "reductions" {
    var a: [f32; 37]
    var b: [f32; 37]
    var u: [u32; 37]
    for (var i: u64 = 0; i < 37; i += 1) {
        a[i] = f32(i)
        b[i] = 18.0
        u[i] = u32((i * 7) % 37)
    }
    assert(wins(&a[0], &b[0], 37) == 18)
    assert(wins_popcnt(&a[0], &b[0], 37) == 18)
    assert(largest(&u[0], 37) == 36)
    // sum = 18 * (0 + ... + 36) = 11988, max 36, min 0, count 18
    assert(summary(&a[0], &b[0], 37) == 12042.0)
}
```

- `unroll = U` is the number of independent accumulators, each a separate dependency chain. A float sum keeps U vectors `s.0 ... s.(U-1)`, adds them in a tree after the loop, then `hsum`, then the scalar rest. Each reduction in a function needs its own index name (`i`, `j`, ...).
- The **result type decides the form**. `f32`/`f64`: vector accumulators of 256 bits (128 on aarch64). `u64`/`i64` and `u32`/`i32`: integer lanes (`vpaddq`, `vpaddd`), wrapping exactly like the scalar loop. 8- and 16-bit elements: general registers, one element at a time.
- A float sum in this order does not round like the sequential loop. That is the price of the accumulators, and you asked for it by writing `sum`. `fold(x in a) s + x` keeps the order (and its cost: one add latency per element).
- `max` and `min` start from the first element copied into every lane: they assume at least one element. On integers, AVX2 has no 64-bit `vpmaxuq`, so they compare and blend (`vpcmpgtq` + `vblendvpd`).

`count` has two strategies, chosen with `via`. `lanes` (the default) subtracts each mask from counters kept in integer lanes and sums them once at the end; `popcnt` turns each mask into bits and counts them. The simulator shows the difference on Golden Cove, for 32 elements per turn:

| `count` | cycles / turn | bottleneck |
|---|---|---|
| `via = lanes` | 2.99 | front-end |
| `via = popcnt` | 6.02 | ports p0 + p1 |

On Gracemont both take 8 cycles per turn, limited by its two load ports.

### Over slices, with filters

Reductions also run over a `slice<T>` (chapter 5), with a filter after the iterator. In a reduction the filter becomes a mask, not a branch:

```cl
// sum of the positive elements: the filter becomes a mask, no branch
fn positive_sum(a: slice<f32>) -> f32 {
    var s: f32 = 0.0
    s = sum(x in a if x > 0.0, unroll = 4) x
    return s
}

// squares, 8 lanes per turn; the last few go under a mask
fn squares(c: slice<f32>, a: slice<f32>) {
    for (&o, v) in chunks<8>(c, a) {
        o = v * v
    }
}

test "slices" {
    var buf: [f32; 13]
    var out: [f32; 13]
    for (var i: u64 = 0; i < 13; i += 1) {
        buf[i] = f32(i) - 6.0
    }
    var a: slice<f32> = slice(&buf[0], 13)
    var c: slice<f32> = slice(&out[0], 13)
    assert(positive_sum(a) == 21.0)
    squares(c, a)
    assert(out[0] == 36.0)
    assert(out[12] == 36.0)
}
```

`chunks<8>(c, a)` hands the body whole `f32x8` vectors; `o` is the place in `c`, so `o = ...` writes it. The rest (fewer than 8) runs once more under a mask.

## The standard library: `std.reduce` and `std.vec`

The same constructs, packaged as generic functions (chapter 9 explains `comptime T: type` and closures):

```cl
import std.reduce
import std.vec
import std.option

test "std.reduce" {
    var a: [f32; 10]
    for (var i: u64 = 0; i < 10; i += 1) {
        a[i] = f32(i)
    }
    assert(sum(f32, &a[0], 10) == 45.0)
    var m: Option<f32> = max(f32, &a[0], 10)
    assert(m.tag == Option.Some)
    assert(m.Some == 9.0)
    var none: Option<f32> = max(f32, &a[0], 0)
    assert(none.tag == Option.None)
    var lim: f32 = 6.5
    assert(count(f32, &a[0], 10, |x| [lim] x > lim) == 3)
}

test "std.vec" {
    var a: [u64; 6]
    var b: [u64; 6]
    var c: [u64; 6]
    for (var i: u64 = 0; i < 6; i += 1) {
        a[i] = i + 1
        b[i] = 10
    }
    var k: u64 = 3
    map(u64, &c[0], &a[0], 6, |x| [k] x * k)
    assert(c[5] == 18)
    zip(u64, &c[0], &a[0], &b[0], 6, |x, y| x + y)
    assert(c[0] == 11)
    scan(u64, &c[0], &a[0], 6, 0, |acc, x| acc + x)
    assert(c[5] == 21)
}
```

- `std.reduce`: `sum`, `dot`, `sum_overflow` (returns the sum and whether it overflowed), `min` and `max` (an `Option`, `None` on an empty array), `argmin`, `argmax`, `count`, `any`, `all`. Named instances such as `sum_f32` carry cost contracts for each core, and `vs_c` contracts against C (chapter 7).
- `std.vec`: `map(T, dst, a, n, f)`, `zip(T, dst, a, b, n, f)`, `scan(T, dst, a, n, init, f)`. They are `@inline`: the loop lands in your function, and the closure is copied into its body.

A closure does not cost a call. Here is `map` with `|x| [k] x * k + 1.0` on floats:

```cl
import std.vec

@data(n = 4096)
fn scale(c: ptr<f32>, a: ptr<f32>, n: u64, k: f32) {
    map(f32, c, a, n, |x| [k] x * k + 1.0)
}
```

```text
.Lscale_loop0:
    vmovups ymm2, [rip + .LC0]                   # 22: vmovups map__f32_closure1.1.i.v, [.LC0]
    vfmadd231ps ymm2, ymm1, [rsi + rax*4]        # 22: vfmadd231ps map__f32_closure1.1.i.v, ...
    vmovups [rdi + rax*4], ymm2                  # 22: vmovups [map__f32_closure1.1.dst + ...], ...
    vmovups ymm2, [rip + .LC0]                   # 22: ...
    vfmadd231ps ymm2, ymm1, [rsi + rax*4 + 32]   # 22: ...
    vmovups [rdi + rax*4 + 32], ymm2             # 22: ...
    add rax, 16                                  # 21: add map__f32_closure1.1.i, 16
    cmp rax, rcx                                 # 21: ...
    jbe .Lscale_loop0                            # 21: jbe <début de boucle>
```

Two FMAs of 8 lanes per turn, `k` broadcast once before the loop (`vbroadcastss`), `1.0` a vector constant in `.rodata`. The names in the comments show where each value came from: `map`, its closure, its loop. `scan` cannot be vectorized (each element waits for the previous one), and its comment says so.

## What NEON does differently

On aarch64, vectors are 128 bits: `f32x4`, `f64x2`, `i32x4`, `i64x2`, `u8x16`. These types exist on both targets, so this code runs on both:

```cl
// four floats: an xmm on x86-64, a q register on aarch64
@data(n = 4096)
fn dot4(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    var acc: f32x4 = 0
    var i: u64 = 0
    @expect(vector_bits == 128)
    while (i < n) {
        acc = acc + a[i] * b[i]
        i += 4
    }
    return hsum(acc)
}

test "dot4" {
    var a: [f32; 8]
    var b: [f32; 8]
    for (var i: u64 = 0; i < 8; i += 1) {
        a[i] = f32(i)
        b[i] = 1.0
    }
    assert(dot4(&a[0], &b[0], 8) == 28.0)
}
```

Put the two loops side by side:

```text
x86-64                                          aarch64
vmovups xmm1, [rdi + rax*4]                     add x9, x0, x8, lsl #2
vfmadd231ps xmm0, xmm1, [rsi + rax*4]           ldr q16, [x9]
add rax, 4                                      add x10, x1, x8, lsl #2
cmp rax, rdx                                    ldr q17, [x10]
jb .Ldot4_loop0                                 fmla v31.4s, v16.4s, v17.4s
                                                add x8, x8, #4
                                                cmp x8, x2
                                                b.lo .Ldot4_loop3
```

- x86 scales the index by 4 inside the address and lets the FMA read memory. A `ldr q` scales its index by 16 or not at all, so each array needs an `add`, and arithmetic never reads memory: 8 instructions per turn instead of 5.
- NEON names the lane shape in each operand (`v31.4s`: four 32-bit lanes), and `fmla` accumulates into its first operand.
- The N2 forwards the accumulator of one `fmla` to the next after 2 cycles instead of 4. The simulator models it: `dot4` costs 2.00 cycles per turn on the N2, 4.00 on Golden Cove, 6.00 on Gracemont.
- `hsum` adds pairs: `faddp` twice (4 lanes, then 2, then 1).

The 256-bit types are refused on aarch64 rather than silently split in two:

```text
a.cl:4: erreur: aarch64 : f32x8 fait 256 bits, un registre NEON en a 128 : f32x4, f64x2, i32x4 ou
u8x16 (deux vecteurs pour 256 bits)
```

The generated constructs adapt on their own: `sum`, `count`, `max`, `min` and `for i in 0..n` use 128-bit lanes on aarch64 (`ldr q`, `fadd v.4s`, then `faddp`), `@vectorize` searches use `cmeq` and `shrn` because NEON has no movemask, and tails run in scalar because NEON has no masked load or store. For code you write with explicit vector types, write one variant per target (chapter 7): `fn f(...) for x86_64` with `f32x8`, `fn f(...) for aarch64` with `f32x4`.

Next: [9. Compile time](09-compile-time.md)
