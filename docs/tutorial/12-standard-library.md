# 12. The standard library

The standard library is a set of cpu-lang modules you bring in with `import std.NAME`. Three
things set it apart from a C library:

- **It is written in cpu-lang, without libc.** Memory comes from `mmap`, I/O from `read` and
  `write`, all through `std.sys`. The simulator sees every instruction of a std function, so
  `cpu-lang sim` works on your code *and* on what it calls. (`std.libc` exists for when you
  want C's `malloc` or `printf`, but nothing else in the std needs it.)
- **Its costs are contracts.** Many functions carry `@expect` lines for Golden Cove and
  Gracemont, checked by the tests like any other contract:
  `cpu-lang sim src/cpu_lang/lib/std/reduce.cl --uarch all` shows them.
- **It is measured against C.** Each module has a C reference with the same names
  (`src/cpu_lang/lib/std/ref/*.c`), compiled with `gcc -O2` and with `gcc -O3 -ffast-math`, and
  run by the same harness on the same CPU. `docs/std-contre-c.md` publishes the ratios, and an
  `@expect(vs_c <= r)` contract bounds each one on the native CI. For example, on Golden Cove,
  `sum_f32` over 65 536 floats takes 0.41 times the time of the best C version, and `max_f32`
  0.29.

A few conventions run through every module:

- **Generic functions take the type first**: `sort(u32, a, n, tmp)`, `map_get(Str, u32, &m, k)`.
- **Nothing allocates behind your back.** A function that may allocate takes a heap (`&h`). A
  function that needs scratch space takes a buffer from you (`tmp`, a `Writer`'s buffer).
- **Failure is a value.** An allocation returns an `Option`; a push returns a `bool`. The
  `_or_exit` variants (`vec_push_or_exit`, `map_put_or_exit`) stop the program, and you have to
  write that name on purpose.
- **Lookups return `Option<T>`**, so `if (var x = ...)` and `while (var x = ...)` (chapter 11)
  read them directly.

This chapter is a tour, with one small, tested example per module.

## std.mem: copy, fill, compare, find

```cl
import std.mem
import std.option

test "copy, fill, compare, find" {
    var a: [u64; 100]
    var b: [u64; 100]
    fill(u64, &a[0], 7, 100)
    a[42] = 9
    copy(u64, &b[0], &a[0], 100)
    assert(compare(u64, &a[0], &b[0], 100) == 0)
    b[50] = 1
    assert(compare(u64, &a[0], &b[0], 100) == 1)     // a[50] > b[50]
    var at: Option<u64> = find(u64, &a[0], 100, 9)
    assert(at.tag == Option.Some)
    assert(at.Some == 42)
    move(u64, &a[1], &a[0], 99)                       // overlapping is fine
    assert(a[43] == 9)
}
```

`copy` and `move` are written in the language with 32-byte vectors, and the last bytes are
handled by one more vector that overlaps the previous one. The simulator gives `copy` and `fill`
64 bytes per cycle on Golden Cove. `compare` returns -1, 0 or 1. `find` returns
`Option<u64>`: the index, or None.

## std.alloc: an explicit heap

```cl
import std.alloc
import std.option

struct Node {
    value: u64
    next: ptr<Node>
}

test "an explicit heap with a ceiling" {
    var h: Heap
    assert(heap_init(&h, 1 << 16))                 // 64 KiB at most for this heap
    var got: Option<ptr<Node>> = alloc(Node, &h, 100)
    assert(got.tag == Option.Some)
    var nodes: ptr<Node> = got.Some
    nodes[0].value = 7
    dealloc(Node, &h, nodes, 100)                  // you give the size back: no header
    var big: Option<ptr<u8>> = alloc(u8, &h, 1 << 20)
    assert(big.tag == Option.None)                 // over the ceiling: None, not a crash
    heap_release(&h)
}
```

- The heap is a value you pass around: one per thread, with no lock. There is no global
  `malloc` state.
- `heap_init(&h, ceiling)` sets a ceiling. When it is reached, `alloc` returns None, so a module
  that runs away cannot take the whole program down with it. `alloc_or_exit` is the explicit
  "crash on failure" version for scripts.
- `dealloc` gets the size back from you, so blocks have no header in front of them.
- `heap_init_in(&h, mem, bytes)` puts a heap on memory you provide, with no system call at all.
- A block reused from its free list costs 19 instructions, with no stack frame and no call. The
  README measures an alloc/free pair at 6.2 to 6.8 TSC ticks on Golden Cove, against 13.9 to 14.7
  for glibc (its most favorable case: one size, LIFO).

`std.arena` (bump allocation, freed all at once) and `std.pool` (objects of one type, freed one
by one) are built on top of it.

### std.handle: generational handles

When an object lives a long and unpredictable time and no static rule can prove that nobody
uses it after it is freed, `std.handle` gives you a check you can see and count. A
`Handle<T>` is 8 bytes: the index of a slot and the slot's generation when the handle was made.
Every `slot_get` compares the two (a `cmp` and a `jne` to a trap placed after the function);
`slot_free` moves the generation on, so every older handle hits the trap.

```cl
import std.handle

struct Node {
    v: u64
}

test "a handle after free is caught" {
    var h: Heap
    assert(heap_init(&h, 1 << 24))
    var s: Slots<Node>
    assert(slots_init(Node, &s, &h, 16))
    var k: Handle<Node>
    assert(slot_new(Node, &s, &k))
    var n: ptr<Node> = slot_get(Node, &s, k)
    n[0].v = 42
    slot_free(Node, &s, k)
    assert(slot_alive(Node, &s, k) == 0)     // slot_get(Node, &s, k) would trap here
    slots_free(Node, &s, &h)
    heap_release(&h)
}
```

The check is written `@branch(check)` in front of its `if`: it is never taken, and the
simulator counts it in `checks_per_iter`, like a bounds check. Under `cpu-lang test`, a failed
check reports its line.

### Testing with a guard heap

In a test, `heap_init_guard(&h, ceiling)` replaces `heap_init` and gives you a guard heap, in
the spirit of Electric Fence. Every block gets its own pages, with its end against a protected
page; a freed block is protected entirely and kept in quarantine. Reading past the end, using a
block after `dealloc`, freeing it twice or with the wrong size stops the test with the line, and
a block still allocated when the test ends is reported as a leak, by allocation line.

```cl
import std.pool

struct Node {
    v: u64
}

test "every node is given back" {
    var h: Heap
    assert(heap_init_guard(&h, 1 << 24))
    var pl: Pool
    pool_init(&pl, &h)
    var o: Option<ptr<Node>> = pool_alloc(Node, &pl)
    var n: ptr<Node> = o.Some
    n[0].v = 1
    pool_free(Node, &pl, n)
    pool_release(Node, &pl)
    assert(pl.live == 0)
    heap_release(&h)
}
```

The guard heap only exists in the binary `cpu-lang test` builds. Everywhere else (`asm`, `sim`,
`bench`), `heap_init_guard` is `heap_init` and `alloc` is unchanged, so it never skews a
measurement.

`cpu-lang test --memcheck` runs the tests under valgrind's memcheck instead (x86-64). The heap of
`std.alloc` is not `malloc`, so in the test binary `alloc`, `dealloc`, `std.pool` and `std.arena`
describe their blocks to valgrind with client requests: a leak, a read after `dealloc` or after
`arena_reset`, or a decision on bytes never written fails the test, with its line.

## std.sort and std.search

```cl
import std.sort
import std.search

global A: [u32; 8] = [50, 10, 40, 10, 30, 20, 70, 60]
global F: [f64; 4] = [2.5, -1.0, 0.0, -0.0]

test "sort, then search" {
    var tmp: [u32; 8]
    sort(u32, &A[0], 8, &tmp[0])                     // radix sort: one byte per pass
    assert(A[0] == 10)
    assert(A[7] == 70)
    assert(lower_bound(u32, &A[0], 8, 40) == 4)      // first a[i] >= 40
    assert(upper_bound(u32, &A[0], 8, 10) == 2)      // first a[i] > 10
    assert(unique(u32, &A[0], 8) == 7)               // one 10 removed
    var ftmp: [f64; 4]
    sort(f64, &F[0], 4, &ftmp[0])                    // IEEE total order: -0.0 before +0.0
    assert(F[0] == -1.0)
    assert(F[3] == 2.5)
}

// due date in the high 32 bits, job id in the low 32 bits
global JOBS: [u64; 4] = [0x1E00000001, 0x0A00000002, 0x1E00000003, 0x0A00000004]

test "sort with your own comparison" {
    var tmp: [u64; 4]
    stable_sort(u64, &JOBS[0], 4, &tmp[0], |x, y| (x >> 32) < (y >> 32))   // equal dates keep their order
    assert(JOBS[0] == 0x0A00000002)
    assert(JOBS[1] == 0x0A00000004)
    assert(JOBS[2] == 0x1E00000001)
    assert(JOBS[3] == 0x1E00000003)
    sort_by(u64, &JOBS[0], 4, |x, y| x > y)                                // in place, descending
    assert(JOBS[0] == 0x1E00000003)
}
```

- `sort(T, a, n, tmp)` is a radix sort, one byte per pass, for integers of 8 to 64 bits and for
  floats. Floats are sorted in IEEE total order: -NaN, -inf, ..., -0.0, +0.0, ..., +inf, +NaN.
  `tmp` holds n elements and comes from you.
- `sort_by(T, a, n, |x, y| ...)` is an in-place pdqsort with a branch-free partition.
- `stable_sort(T, a, n, tmp, |x, y| ...)` is a merge sort: equal elements keep their order.
- In `std.search`, `lower_bound`, `upper_bound` and `partition_point` work on a sorted array.
  No branch depends on the elements, and beyond 16 KiB the next two midpoints are prefetched.
  `partition` and `unique` return a count, without branches. `reverse` and `rotate` use vectors.

## std.array: `Vec<T>`

```cl
import std.alloc
import std.array
import std.option

test "a growable array on an explicit heap" {
    var h: Heap
    assert(heap_init(&h, 1 << 20))          // at most 1 MiB for this heap
    var v: Vec<u64>
    vec_init(u64, &v)
    for (var i: u64 = 0; i < 1000; i += 1) {
        var ok: bool = vec_push(u64, &v, &h, i * i)   // false if the heap refuses: v is intact
        assert(ok)
    }
    assert(v.len == 1000)
    var x: Option<u64> = vec_at(u64, &v, 10)
    assert(x.Some == 100)
    var out: Option<u64> = vec_at(u64, &v, 5000)
    assert(out.tag == Option.None)            // out of range: None, not a crash
    var last: Option<u64> = vec_pop(u64, &v)
    assert(last.Some == 999 * 999)
    var s: u64 = 0
    var all: slice<u64> = vec_slice(u64, &v)
    for (var j: u64 = 0; j < all.len; j += 1) {
        s += all[j]
    }
    assert(s == 331835499)                    // 0² + 1² + ... + 998²
    vec_free(u64, &v, &h)
    heap_release(&h)
}
```

`Vec<T>` is 24 bytes: `data`, `len`, `cap`. The heap is passed to every call that may allocate,
so you can see where allocation happens. When the heap refuses, `vec_push`, `vec_reserve` and
`vec_extend` return false and leave the array as it was. When the array is full it doubles: new
block, copy, old block freed (a pointer or a slice into it is valid only until then).

The fast path of `vec_push` is inlined into the caller: one compare, one store, `len + 1`.
Growing is a separate function called from a `@cold` block. In a loop, the `len`, `cap` and
`data` fields of a local `Vec` stay in registers: the simulator counts 1 cycle per push on
Golden Cove. `vec_grow(T, &v, &h, n)` hands out n slots at once, for a `Vec` reached through a
pointer.

Other containers follow the same pattern: `std.deque` (`Deque<T>`, a ring that doubles),
`std.queue` (a priority queue in a `Vec<T>`, ordered by a closure), and `std.bitset`.

## std.hash and std.map: `Map<K, V>`

A key type is any type with an `impl Hash`: a `hash` function and an `eq` function. The
integers have one, `Str` (a pointer and a length) has one for strings, and `fields_hash` /
`fields_eq` build one for a struct, field by field.

```cl
import std.alloc
import std.hash
import std.map
import std.option

// a struct key: hash and compare it field by field
struct Point {
    x: i32
    y: i32
}

impl Hash for Point {
    fn hash(k: Point) -> u64 {
        return fields_hash(Point, k)
    }
    fn eq(a: Point, b: Point) -> bool {
        return fields_eq(Point, a, b)
    }
}

test "count words with Map<Str, u32>" {
    var h: Heap
    assert(heap_init(&h, 1 << 20))
    var m: Map<Str, u32>
    map_init(Str, u32, &m)
    var text: slice<u8> = "the cat and the dog and the rat"
    var at: u64 = 0
    for (var i: u64 = 0; i <= text.len; i += 1) {
        if (i == text.len || text[i] == ' ') {
            var w: Str
            w.ptr = &text[at]
            w.len = i - at
            var slot: Option<ptr<u32>> = map_ptr_or_put(Str, u32, &m, &h, w, 0)   // one lookup
            var n: ptr<u32> = slot.Some
            n[0] += 1
            at = i + 1
        }
    }
    assert(m.len == 5)
    var k: Str
    k.ptr = "the"
    k.len = 3
    var the: Option<u32> = map_get(Str, u32, &m, k)
    assert(the.Some == 3)
    map_free(Str, u32, &m, &h)
    heap_release(&h)
}

test "struct keys" {
    var h: Heap
    assert(heap_init(&h, 1 << 20))
    var m: Map<Point, u64>
    map_init(Point, u64, &m)
    var p: Point
    p.x = 3
    p.y = -4
    assert(map_put(Point, u64, &m, &h, p, 25))
    assert(map_has(Point, u64, &m, p))
    p.y = 4
    var found: bool = map_has(Point, u64, &m, p)
    assert(found == 0)
    map_free(Point, u64, &m, &h)
    heap_release(&h)
}
```

`Map<K, V>` uses the SwissTable layout: the {key, value} slots, then one control byte per slot,
in a single block. Slots go by groups of 16, whose control bytes are compared in one instruction
(`vpcmpeqb` + `vpmovmskb` on x86-64, `cmeq` + `shrn` on aarch64), so looking up a missing key
almost never reads a slot. `map_ptr_or_put` does one lookup for a "count this" update, as above.
A `Str` key is not copied: its bytes must live as long as the table. The README measures it two
to three times faster than `std::unordered_map` to fill, delete, and look up in a large table.
`for (s in map_each(K, V, &m))` walks all entries.

`std.hash` also gives `hash_bytes`, which is wyhash (final version 4, seed 0):

```cl
import std.hash

test "wyhash and the Hash interface" {
    var a: u64 = hash_bytes("hello")
    var b: u64 = hash_bytes("hello")
    var c: u64 = hash_bytes("hellp")
    assert(a == b)
    assert(a != c)
    assert(hash_of(u64, 12) == hash_of(u64, 12))   // what Map<u64, V> uses
    var x: Str
    x.ptr = "abc"
    x.len = 3
    var y: Str
    y.ptr = "abcdef"
    y.len = 3
    assert(eq_of(Str, x, y))                       // same bytes, different places
}
```

## std.string: `String` and `SmallString`

Two types instead of a hidden optimization, so the cost is in the name:

```cl
import std.alloc
import std.str
import std.string

test "String and SmallString" {
    var h: Heap
    assert(heap_init(&h, 1 << 20))
    var s: String                              // always on the heap
    string_init(&s)
    assert(string_append(&s, &h, "pi = "))
    assert(string_write_f64(&s, &h, 3.25))
    var text: slice<u8> = string_as_slice(&s)     // no copy
    assert(str_eq(text, "pi = 3.25"))

    var t: SmallString                         // up to 23 bytes inside the struct
    small_init(&t)
    assert(small_append(&t, &h, "id-"))
    assert(small_write_u64(&t, &h, 42))
    var short: slice<u8> = small_as_slice(&t)
    assert(str_eq(short, "id-42"))
    assert(small_on_heap(&t) == 0)             // still inline: no allocation
    assert(small_append(&t, &h, " and some more text"))
    assert(small_on_heap(&t))                  // 24 bytes: moved to the heap
    small_free(&t, &h)
    string_free(&s, &h)
    heap_release(&h)
}
```

- `String` is a `Vec<u8>`: on the heap from the first byte, then direct access.
- `SmallString` keeps up to 23 bytes inside its 24-byte struct (`std::string` keeps 15 in 32
  bytes). Each access tests where the text is.
- Both give a `slice<u8>` without a copy. That is the type `std.str`, `std.text` and
  `hash_bytes` take. A slice of a short `SmallString` points into the struct itself, so it does
  not follow a copy of the struct.

The README measures a million strings built then freed, on a Golden Cove P-core: 1 to 15 bytes,
39 TSC ticks per `String`, 14 per `SmallString` and 16 per `std::string`; 16 to 23 bytes, 38, 12
and 67.

## std.text and std.utf8

```cl
import std.text
import std.utf8
import std.str

test "slices of the text, nothing copied" {
    var s: slice<u8> = "  name=cpu-lang  "
    var t: slice<u8> = text_trim(s)
    assert(str_eq(t, "name=cpu-lang"))
    assert(text_starts_with(t, "name="))
    assert(text_find(t, "lang") == 9)
    var n: u64 = 0
    var total: u64 = 0
    for (part in text_split("a,bb,ccc", ',')) {
        n += 1
        total += part.len
    }
    assert(n == 3)
    assert(total == 6)
}

test "UTF-8" {
    var s: slice<u8> = "déjà vu"
    assert(s.len == 9)                         // bytes
    assert(utf8_count(s) == 7)                 // characters
    assert(utf8_valid(s))
}
```

`std.text` never copies: `text_trim`, `text_split` and `text_lines` return slices of the input.
`text_split` and `text_lines` are generators (chapter 11), so a `for` loop over them is fused.
Searching goes 32 bytes per block. `utf8_valid` is the Keiser and Lemire validator; `utf8_count`
counts characters.

## std.num and std.float: numbers to text and back

```cl
import std.num
import std.float
import std.str

test "integers and floats, both ways" {
    var buf: [u8; 32]
    var n: u64 = num_write_i64(&buf[0], -1234)
    assert(str_eq(slice(&buf[0], n), "-1234"))
    var (v: u64, used: u64) = num_parse_u64("98765 apples")
    assert(v == 98765)
    assert(used == 5)                          // 0 would mean: no digit, or too big

    var (x: f64, read: u64) = float_parse("2.5e-3")
    assert(x == 0.0025)
    assert(read == 6)
    n = float_write(&buf[0], 0.1)              // the shortest text that reads back exactly
    assert(str_eq(slice(&buf[0], n), "0.1"))
    n = float_write(&buf[0], 1e22)
    assert(str_eq(slice(&buf[0], n), "1e22"))
    n = float_write_f32(&buf[0], f32(0.1))
    assert(str_eq(slice(&buf[0], n), "0.1"))

    n = float_write_repr(&buf[0], 1e22)              // exactly Python's repr
    assert(str_eq(slice(&buf[0], n), "1e+22"))
    var wide: [u8; 64]
    n = float_fixed(wide[..], 0.125, 2)        // f"{0.125:.2f}": the exact tie goes to even
    assert(str_eq(wide[0..n], "0.12"))
    n = float_general(wide[..], 1234567.0, 6)  // f"{1234567.0:g}"
    assert(str_eq(wide[0..n], "1.23457e+06"))
}
```

- `num_write_u64` / `num_write_i64` write into your buffer (24 bytes) and return the length.
  `num_parse_u64` / `num_parse_i64` return `(value, bytes read)`: 0 bytes read means no digit,
  or a number too big for the type (it never wraps). Eight digits are processed at once in one
  register.
- `float_parse` returns the **nearest** `f64`, whatever the number of digits (Eisel and Lemire,
  with an exact big-integer fallback). `float_parse_f32` rounds only once.
- `float_write` writes the **shortest** text that reads back to the same `f64` (Schubfach), in
  Python's style: `0.1`, `1234.5`, `100.0`, `1e22`. `float_write_f32` does the same for an `f32`,
  so `0.1` prints as `0.1`, not `0.10000000149011612`.
- `float_write_repr`, `float_fixed`, `float_exp` and `float_general` print exactly what Python's `repr`,
  `.nf`, `.ne` and `.ng` formats print, rounding included (the tools ported from Python keep their
  output byte for byte). They return 0 when the slice is too short.

Against C++, from the README: `float_parse` takes 0.6 to 1.06 times the time of
`std::from_chars` and is 4 to 9 times faster than glibc's `strtod`; `float_write` takes 0.37 to
0.62 times the time of `std::to_chars` on Golden Cove.

## Floating-point functions

`sqrt`, `floor`, `ceil`, `round`, `trunc` and `fma` are built into the language. Each one is a
single instruction on a `f32`, a `f64` or a float vector:

```cl
fn rounding(y: f64, out: ptr<f64>) {
    out[0] = floor(y)
    out[1] = ceil(y)
    out[2] = trunc(y)
    out[3] = round(y)                // to nearest, ties to even (C's roundeven)
}

fn hypot(x: f64, y: f64) -> f64 {
    return sqrt(fma(x, x, y * y))    // x * x + y * y, the fma rounded once
}

test "one instruction each" {
    var h: f64 = hypot(3.0, 4.0)
    assert(h == 5.0)
    var r: [f64; 4]
    rounding(-1.5, &r[0])
    assert(r[0] == -2.0)
    assert(r[1] == -1.0)
    assert(r[2] == -1.0)
    assert(r[3] == -2.0)
    rounding(2.5, &r[0])
    assert(r[3] == 2.0)
}
```

`hypot` compiles to:

```text
hypot:
    vmulsd xmm3, xmm1, xmm1                      # 9: vmulsd xmm3, y, y
    vfmadd231sd xmm3, xmm0, xmm0                 # 9: vfmadd231sd xmm3, x, x
    vsqrtsd xmm2, xmm3, xmm3                     # 9: vsqrtsd xmm2, xmm3, xmm3
    vmovapd xmm0, xmm2                           # 9: vmovapd x, xmm2
    ret                                          # 9: ret
```

`round` goes to the nearest value, ties to even (2.5 becomes 2.0), like C's `roundeven`, not
like C's `round`. The transcendental functions (exp, log, sin, cos, tanh) belong to `std.math`
(issue #289), which this chapter does not cover yet.

## std.reduce: sums, dot products, min, max, count

```cl
import std.option
import std.reduce

global A: [f32; 8] = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]
global B: [u32; 5] = [7, 3, 9, 1, 4]

test "reductions for any element type" {
    assert(sum(f32, &A[0], 8) == 36.0)
    assert(dot(f32, &A[0], &A[0], 8) == 204.0)
    var m: Option<u32> = max(u32, &B[0], 5)        // None if the array is empty
    assert(m.Some == 9)
    var where: Option<u64> = argmin(u32, &B[0], 5)
    assert(where.Some == 3)
    var xs: slice<f32> = slice(&A[0], 8)
    assert(count(f32, xs, |x| x > 5.5) == 3)
}
```

Each reduction works for `f32`, `f64` and integers of 8 to 64 bits. `max`, `min`, `argmin` and
`argmax` return an `Option` (None for an empty array). `count`, `any` and `all` take a closure.
The number of accumulators comes from the simulator's `explore` command: 4 for `sum_f32` (the
`vaddps` latency of 2 cycles, 2 ports), 6 for `dot_f32`, 8 for `max_f32`. The named instances
(`sum_f32`, `dot_f32`, `max_f32`...) carry cost contracts; `std.vec` has the element-wise
`map`, `zip` and `scan`.

## std.io: Writer and Reader with your buffer

`print`, `eprint`, `print_u64`, `print_i64` and `print_f64` make one system call each, right
away. For more output, a `Writer` collects text in a buffer **you** give it and makes one system
call per full buffer. A `Reader` does the same for input, line by line.

```cl
import std.io
import std.str
import std.sys

test "write lines through a buffer, read them back" {
    var fd: i64 = sys_openat(AT_FDCWD, "/tmp/cpu-lang-tutorial-io.txt", O_RDWR | O_CREAT | O_TRUNC, 420)
    assert(fd >= 0)
    var out: [u8; 64]                          // the caller owns the buffer
    var w: Writer
    writer_init(&w, i32(fd), out[..])
    for (var i: u64 = 1; i <= 3; i += 1) {
        var ok: bool = write_str(&w, "line ")  // false: the kernel refused, w.error says why
        ok = write_u64(&w, i)
        ok = write_byte(&w, 10)
    }
    assert(writer_flush(&w))                   // without it, the rest of the buffer is lost

    var at: i64 = sys_lseek(i32(fd), 0, SEEK_SET)
    var inp: [u8; 32]
    var r: Reader
    reader_init(&r, i32(fd), inp[..])
    var n: u64 = 0
    var last: u64 = 0
    for (line in reader_lines(&r)) {           // each line without its \n
        n += 1
        last = line.len
    }
    assert(r.error == 0)
    assert(n == 3)
    assert(last == 6)                          // "line 3"
    var closed: i64 = sys_close(i32(fd))
}
```

- Every `write_*` returns a bool: false means the kernel refused, and `w.error` says why (-28:
  disk full). After a refusal, nothing more leaves until you set `w.error` back to 0: what went
  out is an exact prefix of what you wrote, never text with a hole in it.
- Nothing leaves until the buffer is full or you call `writer_flush`. Without it, the end of the
  output is lost.
- `reader_lines` is a generator. Each line comes without its `\n` and is valid until the next
  one. A line longer than the buffer stops the reading with `r.error == READER_TOO_LONG`: a line
  is never cut silently. To read a whole file at once, use `std.file` (`file_map`, `file_read`).

## std.args: the command line

`std.args` reads the arguments one at a time, in the forms of click (the Python tools of
cpu-lang): `--name`, `--name=value`, `-x`, a group `-xyz`, `-ovalue`, and `--` before
positionals that start with `-`. There is no option table: you decide what a name means.

```cl
import std.args
import std.io

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    var a: Args
    args_init(&a, u64(argc), argv)             // argv[0] is skipped
    var jobs: u64 = 1
    var files: u64 = 0
    var k: u64 = args_next(&a)
    while (k != ARG_END) {
        if (k == ARG_POS) {
            files += 1                         // a.value: the file name
        } else if (args_is(&a, "jobs") || args_is(&a, "j")) {
            var (n: u64, ok: u64) = args_u64(&a)   // --jobs 4, --jobs=4, -j4, -j 4
            if (ok == 0) {
                eprint("--jobs : un nombre attendu\n")
                return 2
            }
            jobs = n
        } else {
            eprint("option inconnue\n")      // a.name says which
            return 2
        }
        k = args_next(&a)
    }
    return 0
}
```

## std.proc: running a program

`std.proc` launches a program and waits for it, without libc: `clone`, `execve`, `wait4` and
`ppoll` through `std.sys`. `proc_run` is Python's `subprocess.run(capture_output=True)`.

```cl
import std.proc
import std.str

test "a shell command, its output and its exit code" {
    var h: Heap
    heap_init(&h, 1 << 30)
    var c: Cmd
    var env: ?ptr<ptr<u8>> = 0                 // main(argc, argv, envp) gives the real one
    cmd_init(&c, env)
    cmd_arg(&c, &h, "sh")                      // no '/': searched in PATH (/bin:/usr/bin without one)
    cmd_arg(&c, &h, "-c")
    cmd_arg(&c, &h, "cat; echo done >&2; exit 3")
    var out: Vec<u8>
    var err: Vec<u8>
    vec_init(u8, &out)
    vec_init(u8, &err)
    var code: i64 = proc_run(&c, "hello", &out, &err, &h)
    assert(code == 3)                          // a signal would give minus its number
    var o: slice<u8> = vec_slice(u8, &out)
    assert(str_eq(o, "hello"))                 // the input was written, then closed
    var e: slice<u8> = vec_slice(u8, &err)
    assert(str_eq(e, "done\n"))
    cmd_free(&c, &h)
}
```

- The output and the errors are read together (`ppoll`): a child that fills one pipe never
  blocks. A program not found exits with 127, as in a shell.
- `proc_spawn` and `proc_wait` split the two halves; `io` says which pipes to create
  (`PROC_PIPE_IN | PROC_PIPE_OUT | PROC_PIPE_ERR`), the others are inherited.
- Between `clone` and `execve` the child only calls `dup3`, `execve` and `exit_group`: every
  C string is built before, on your `Heap`.

## std.json: reading through a schema

`std.json` has a full parser (`json_parse`, which writes the same tape as simdjson), and a reader
driven by a struct. The struct is the schema: each field names a key, in the order of the
document, and other keys are skipped.

```cl
import std.alloc
import std.json
import std.option
import std.str

// the schema: each field names a key, in the order of the document
struct Owner {
    id: u64
    name: JsonStr
}

struct Repo {
    stars: u64
    name: JsonStr
    fork: bool
    owner: Owner
    license: Option<u64>     // null -> None
}

test "read an array of objects through a schema" {
    var s: slice<u8> = "{\"repos\": [{\"stars\": 120, \"name\": \"cpu-lang\", \"fork\": false, \"extra\": [1, 2], \"owner\": {\"id\": 7, \"name\": \"ann\"}, \"license\": null}, {\"stars\": 3, \"name\": \"toy\", \"fork\": true, \"owner\": {\"id\": 9, \"name\": \"bo\"}, \"license\": 2}]}"
    var h: Heap
    assert(heap_init(&h, 1 << 22))
    var d: JsonDoc
    json_init(&d)
    var c: JsonCursor
    var r: Result<u64, JsonError> = json_open(&c, &d, &h, s)
    assert(r.tag == Result.Ok)
    var entered: bool = json_enter(&c)          // into the root object
    assert(json_find(&c, "repos"))
    assert(json_array(&c))
    assert(json_next(&c))
    var first: Repo
    assert(json_object(Repo, &c, &first))      // generated at compile time for Repo
    var stars: u64 = first.stars
    var n: u64 = 1
    while (json_next(&c)) {
        var repo: Repo
        assert(json_object(Repo, &c, &repo))
        stars += repo.stars
        n += 1
    }
    r = json_error(&c)
    assert(r.tag == Result.Ok)
    assert(n == 2)
    assert(stars == 123)
    assert(first.owner.id == 7)
    assert(first.license.tag == Option.None)
    var name: slice<u8> = slice(first.name.at, first.name.len)
    assert(str_eq(name, "cpu-lang"))
    json_free(&d, &h)
    heap_release(&h)
}
```

- `json_open` runs stage 1 (finding the structural characters, validating UTF-8); the cursor
  starts on the first value.
- `json_enter`, `json_find(&c, "key")`, `json_array` and `json_next` move the cursor.
- `json_object(T, &c, &out)` is generated at compile time for `T`. Fields can be `u64`, `i64`,
  `f64`, `bool`, `JsonStr`, `Option<u64>` (for `null`), or another struct. A document that does
  not follow the schema is refused with `JsonError.Schema`.
- `JsonStr` points into the document's text buffer, with escapes already resolved.
- `first` is filled by `json_object` before the loop: a struct written only inside a loop that
  may not run would be refused when read after it (see
  [chapter 5](05-memory.md#a-local-array-or-struct-is-written-before-it-is-read)).

The README compares it with simdjson's On-Demand API on simdjson's own corpus: 1.15 to 1.36
times its time on Golden Cove.

## std.rand: random numbers, your state

```cl
import std.rand

test "seeded generators, the state is yours" {
    var r: Xoshiro = xoshiro_seed(42)
    var a: u64 = xoshiro_next(&r)
    var again: Xoshiro = xoshiro_seed(42)
    assert(xoshiro_next(&again) == a)          // same seed, same sequence
    var hits: [u64; 6]
    for (var k: u64 = 0; k < 6; k += 1) {
        hits[k] = 0
    }
    for (var i: u64 = 0; i < 6000; i += 1) {
        hits[xoshiro_below(&r, 6)] += 1        // a fair die: no modulo bias
    }
    for (var j: u64 = 0; j < 6; j += 1) {
        assert(hits[j] > 800)
    }
    var x: f64 = xoshiro_f64(&r)               // [0, 1), 53 random bits
    assert(x >= 0.0)
    assert(x < 1.0)
    var p: Pcg = pcg_seed(7)
    var y: u64 = pcg_below(&p, 100)
    assert(y < 100)
}
```

`Xoshiro` (xoshiro256\*\*) and `Pcg` (PCG64) are structs that you own: no global state, so each
thread keeps its own. `xoshiro_below(&r, n)` has no modulo bias (Lemire's method), `xoshiro_f64`
gives 53 random bits in [0, 1), and `xoshiro_jump` advances 2^128 steps to split one stream
between threads. The simulator counts 3.0 cycles per `xoshiro_next` on Golden Cove.

## The rest

| module | what it holds |
|---|---|
| `std.sys` | system calls without libc: `sys_read`, `sys_write`, `sys_openat`, `sys_mmap`, `sys_clock_gettime`..., and their constants |
| `std.file` | `file_map(path)`, `file_read(fd)`: a whole file, without libc |
| `std.args` | the command line, one argument at a time: `args_next`, `args_is`, `args_value`, in click's forms (`--name=value`, `-xyz`, `--`) |
| `std.proc` | `proc_run`, `proc_spawn`, `proc_wait`: a program launched and waited for, without libc |
| `std.str` | small helpers on `slice<u8>`: `str_eq`, `str_find`, `str_hash`, `str_parse_u64`... |
| `std.int` | `checked_*`, `saturating_*`, `wrapping_*`, `clz`, `ctz`, `rotl`, `rotr`, `bswap` |
| `std.vec` | `map`, `zip`, `scan` with closures; `add_f32`, `copy_f32`... |
| `std.arena`, `std.pool` | bump and pool allocation on a `Heap` |
| `std.handle` | generational handles: `Slots<T>`, `Handle<T>`, a counted check at each access |
| `std.deque`, `std.queue`, `std.bitset` | containers on a `Heap` |
| `std.iter`, `std.option` | the `Iterator` interface, `Option<T>` and `Result<T, E>` |
| `std.thread`, `std.chan`, `std.mpmc`, `std.work` | threads and their tools (chapter 10) |
| `std.rc` | `rc<T>`: shared owners, counted; `rc_new`, `rc_clone`, `rc_drop`, `rc_count`, `rc_unique`, `rc_make_mut` (copy on write), `rc_freeze` (immortal, `rc<T, frozen>`), `rc<T, biased>` (plain counting for the creating thread, atomic for the others) (chapter 5) |
| `std.epoch` | epoch-based reclamation: free what a lock-free structure unlinked (chapter 10) |
| `std.rcu` | quiescent-state RCU: readers with no atomic, the writer waits (chapter 10) |
| `std.hazard` | hazard pointers: free what a lock-free structure unlinked, pending memory bounded (chapter 10) |
| `std.task`, `std.uring` | async scheduling and io_uring (chapter 11) |
| `std.libc` | the C library, for when you want it |

The source of every module is in `src/cpu_lang/lib/std/`, and each one has its own `test` blocks:
they are the best next examples to read.

Next: [13. The second stack](13-second-stack.md)
