# 5. Memory

Most of a program's time goes into reading and writing memory, and cpu-lang does not hide
where a byte lives. A local array sits in the stack frame, a global in `.data` or `.bss`, a
constant in `.rodata`, a heap block in pages that `mmap` returned. Each access shows in the
assembly as one addressing form, and `cpu-lang layout` shows every struct to the byte.

This chapter covers pointers, arrays and globals, structs, slices and their bounds checks,
iterators, thread-local variables, the heap and arenas of the standard library, and the two
rules that keep pointers honest: `mut` borrows, and local addresses that never leave their
function.

## Typed pointers: `ptr<T>`

A `ptr<T>` is an address of elements of type `T`. `a[i]` is element `i`, and the compiler
turns it into one x86 address, `[a + i*size]`:

```cl
fn sum(a: ptr<u32>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

fn fill(a: ptr<u32>, n: u64, v: u32) {
    var i: u64 = 0
    while (i < n) {
        a[i] = v
        i += 1
    }
}

test "a pointer and an index" {
    var buf: [u32; 8]
    fill(buf, 8, 5)
    assert(sum(buf, 8) == 40)
    fill(&buf[4], 4, 1)
    assert(sum(buf, 8) == 24)
    assert(sum(&buf[2], 2) == 10)
}
```

The loop of `sum`:

```asm
.Lsum_loop0:
    # 5: s += a[i]
    mov edx, dword ptr [rdi + rcx*4]             # 5: mov edx, dword [a + i*4]
    add rax, rdx                                 # 5: add s, rdx
    # 6: i += 1
    add rcx, 1                                   # 6: add i, 1
    cmp rcx, rsi                                 # 4: cmp i, n
    jb .Lsum_loop0                               # 4: jb <début de boucle>
```

The element is 4 bytes, so the scale is 4. A `u32` loaded into a 32-bit register is already
zero-extended to 64 bits, so no `movzx` is needed. An array passed to a function (`buf`) is
its address, and `&buf[4]` is the address of element 4.

**`p + k` is refused on typed pointers.** Does `p + 1` add one byte or one element? C says
one element, and assembly says one byte. cpu-lang makes you write which one you mean:

```cl-error
fn second(p: ptr<u32>) -> u32 {
    var q: ptr<u32> = p + 1
    return q[0]
}
```

```text
erreur: p + 1 : en octets ou en éléments ? Écris &p[1] pour des éléments,
ptr<u32>(u64(p) + 1) pour des octets
```

("in bytes or in elements? Write &p[1] for elements, ptr<u32>(u64(p) + 1) for bytes.") The
same goes for `p - k` and `q - p` (write `u64(q) - u64(p)`). On a variable, `p += 1` does move
by one element. This is the classic pointer walk:

```cl
fn sum_walk(p: ptr<u32>, n: u64) -> u64 {
    var s: u64 = 0
    var end: ptr<u32> = &p[n]
    while (p != end) {
        s += p[0]
        p += 1
    }
    return s
}

global G: [u32; 4] = [1, 2, 3, 4]

test "walk" {
    assert(sum_walk(G, 4) == 10)
}
```

```asm
    # 3: end = &p[n]
    lea rcx, [rdi + rsi*4]                       # 3: lea end, [p + n*4]
    ...
.Lsum_walk_loop0:
    mov edx, dword ptr [rdi]                     # 5: mov edx, dword [p]
    add rax, rdx                                 # 5: add s, rdx
    # 6: p += 1
    add rdi, 4                                   # 6: add p, 4
    cmp rdi, rcx                                 # 4: cmp p, end
    jne .Lsum_walk_loop0                         # 4: jne <début de boucle>
```

A `ptr<A>` is not a `ptr<B>`: to read the same address with another element type, write
the conversion, `ptr<B>(p)`.

## Constants, globals and local arrays

Each kind of data has its own place, and you can read that place in the assembly:

```cl
const N = 8
const SQUARES: [u64; N] = [0, 1, 4, 9, 16, 25, 36, 49]
global calls: u64 = 0

fn lookup(i: u64) -> u64 {
    calls += 1
    return SQUARES[i]
}

fn histogram(a: ptr<u8>, n: u64) -> u64 {
    var h: [u64; 16]
    var k: u64 = 0
    while (k < 16) {
        h[k] = 0
        k += 1
    }
    var i: u64 = 0
    while (i < n) {
        h[a[i] & 15] += 1
        i += 1
    }
    return h[3]
}

global BYTES: [u8; 6] = [3, 19, 4, 3, 35, 7]

test "globals, constants, local arrays" {
    assert(lookup(3) == 9)
    assert(lookup(7) == 49)
    assert(calls == 2)
    assert(histogram(BYTES, 6) == 4)
}
```

- **`const N = 8`** is replaced by its value everywhere and takes no memory.
- **`const SQUARES: [u64; N]`** goes in `.rodata`. x86-64 has no `[rip + index*8]` form, so
  `lookup` first takes the table's address in a register (`lea rax, [rip + SQUARES]`).
  Writing into a constant is an error.
- **`global calls: u64 = 0`** lives in `.bss` (`.data` if it is not zero) and is updated in
  place: `add qword ptr [rip + calls], 1`. That is a read and a write to memory at each
  access, like a spilled variable. Globals are exported, so C code can see them.
- **`var h: [u64; 16]`** lives in the stack frame. Here it is in the red zone, the 128 bytes
  under `rsp` that a leaf function may use without moving `rsp`:

```asm
    # 19: h[__c19_0] += 1
    add qword ptr [rsp + rdx*8 - 128], 1         # 19: add qword [rsp + __c19_0*8 - 128], 1
    ...
    # 22: return h[3]
    mov rax, [rsp - 104]                         # 22: mov rax, [rsp - 104]
```

A local array is not initialized: the loop over `k` writes the zeros. The index `a[i] & 15`
is not an affine function of `i`, so it is computed into its own variable first
(`__c19_0`).

## Structs

A `struct` is laid out as in C: each field aligned on its size, the total size rounded up to
the largest alignment. `p[i].price` is one address, `[p + i*16 + 8]`. Copying a whole struct
is never silent: you write `@copy` on the line before, and the assembly reports what the copy
costs.

```cl
struct Item { id: u32, weight: u8, price: f64 }

fn cheapest(items: ptr<Item>, n: u64, out: ptr<Item>) {
    var best: Item
    @copy
    best = items[0]
    var i: u64 = 1
    while (i < n) {
        if (items[i].price < best.price) {
            @copy
            best = items[i]
        }
        i += 1
    }
    @copy
    out[0] = best
}

test "copies of a struct are written down" {
    var shop: [Item; 3]
    shop[0].id = 1
    shop[0].price = 9.5
    shop[1].id = 2
    shop[1].price = 3.25
    shop[2].id = 3
    shop[2].price = 7.0
    var r: Item
    cheapest(shop, 3, &r)
    assert(r.id == 2)
    assert(r.price == 3.25)
}
```

```asm
    # 6: @copy best[0] = items[0]  [struct Item : 16 o en 1 morceau(x), 16 o]
    ...
    # 11: @copy best[0] = items[i]  [struct Item : 16 o en 1 morceau(x), 16 o]
    ...
    # 16: @copy out[0] = best[0]  [struct Item : 16 o en 1 morceau(x), 16 o]
```

("struct Item: 16 bytes in 1 piece.") Each copy moves 16 bytes through one `xmm` register.
`var best: Item` reserves the struct in the frame, and `best.price` is read and written in
place. Without `@copy`, the compiler refuses and gives the price:

```cl-error
struct Big { a: u64, b: u64, c: u64, d: u64 }

fn copy_one(p: ptr<Big>, q: ptr<Big>) {
    p[0] = q[0]
}
```

```text
erreur: 'p[0] = q[0]' copie une struct Big entière : 32 octets, 1 load(s) et 1 store(s)
(32 o). Écris @copy sur la ligne d'avant pour l'accepter
```

("copies a whole struct Big: 32 bytes, 1 load and 1 store. Write @copy on the line before to
accept it.")

## Nested structs and `cpu-lang layout`

A struct can contain another one by value. Its fields are laid out flat inside the outer
struct, and the offsets are added at compile time, so `b[i].vel.x` costs no more than a plain
field:

```cl
struct Vec2 { x: f32, y: f32 }
struct Body { tag: u8, pos: Vec2, vel: Vec2, mass: f64 }

fn step(b: ptr<Body>, n: u64, dt: f32) {
    var i: u64 = 0
    while (i < n) {
        b[i].pos.x = b[i].pos.x + b[i].vel.x * dt
        b[i].pos.y = b[i].pos.y + b[i].vel.y * dt
        i += 1
    }
}

test "nested structs" {
    var bodies: [Body; 2]
    bodies[0].pos.x = 0.0
    bodies[0].pos.y = 0.0
    bodies[0].vel.x = 1.0
    bodies[0].vel.y = 2.0
    bodies[1].pos.x = 10.0
    bodies[1].pos.y = 10.0
    bodies[1].vel.x = -1.0
    bodies[1].vel.y = 0.0
    step(bodies, 2, 0.5)
    assert(bodies[0].pos.x == 0.5)
    assert(bodies[0].pos.y == 1.0)
    assert(bodies[1].pos.x == 9.5)
}
```

`cpu-lang layout` shows every field, every hole, and how many structs fit in a 64-byte cache
line:

```text
$ cpu-lang layout bodies.cl
╭─ struct Body · 32 o · alignement 8 · bourrage 7 o (22%) · 2 par ligne de 64 o
│
│   décalage   champ    type   octets
│  ───────────────────────────────────
│          0   tag      u8          1
│          1   (trou)               3
│          4   pos.x    f32         4
│          8   pos.y    f32         4
│         12   vel.x    f32         4
│         16   vel.y    f32         4
│         20   (trou)               4
│         24   mass     f64         8
│
╰
```

("32 bytes, alignment 8, padding 7 bytes (22%), 2 per 64-byte line"; the columns are
offset, field, type, bytes; `trou` is a hole.) Moving `tag` after `mass` would remove both
holes, and a contract can require it: `@expect(padding == 0)` or `@expect(size <= 16)`
written before a struct are checked at compile time.

The size of `Body` is 32, and x86 addresses can only scale by 1, 2, 4 or 8. So the loop
computes `i*4` with a `lea` and then scales by 8:

```asm
    # 7: b[i].pos.x = b[i].pos.x + b[i].vel.x * dt
    lea rcx, [rax*4]                             # 7: lea rcx, [i*4]
    vmovss xmm1, [rdi + rcx*8 + 4]               # 7: vmovss xmm1, [b + rcx*8 + 4]
    vfmadd231ss xmm1, xmm0, [rdi + rcx*8 + 12]   # 7: vfmadd231ss xmm1, dt, [b + rcx*8 + 12]
    vmovss [rdi + rcx*8 + 4], xmm1               # 7: vmovss [b + rcx*8 + 4], xmm1
```

`pos.x` is at offset 4 and `vel.x` at 12, as the layout says. A struct may contain a
`ptr<Self>` (a linked list node, say), but not itself by value. Fields can also be fixed-size
arrays (`data: [u64; 8]`), laid out inside the struct as in C.

## Slices: `slice<T>`

A slice is a pointer and a length, and nothing more. It travels in two consecutive
registers and comes back in `rax:rdx`. That is the C ABI of
`struct { T *ptr; size_t len; }`, so an `extern fn` receives it the way C expects.

```cl
fn total(a: slice<u64>) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < a.len) {
        s += a[i]
        i += 1
    }
    return s
}

fn drop_first(a: slice<u64>, k: u64) -> slice<u64> {
    return a[k..]
}

global DATA: [u64; 5] = [1, 2, 3, 4, 5]

test "slices carry their length" {
    var all: slice<u64> = DATA[..]
    assert(all.len == 5)
    assert(total(all) == 15)
    var rest: slice<u64> = drop_first(all, 2)
    assert(rest.len == 3)
    assert(rest[0] == 3)
    assert(total(DATA[1..3]) == 5)
    assert(total(slice(&DATA[3], 2)) == 9)
}
```

In the assembly the slice is two variables, `a_ptr` and `a_len`:

```asm
total:
    ...
.Ltotal_loop0:
    # 5: s += a_ptr[i]
    add rax, [rdi + rcx*8]                       # 5: add s, [a_ptr + i*8]
    ...
drop_first:
    # 12: return (&a_ptr[k], a_len - k)
    lea rcx, [rdi + rdx*8]                       # 12: lea rcx, [a_ptr + k*8]
    mov r8, rsi                                  # 12: mov r8, a_len
    sub r8, rdx                                  # 12: sub r8, k
    # 12: return (&a_ptr[k], a_len - k)  [résultats dans rax, rdx]
```

You make slices with `a[lo..hi]`, `a[lo..]`, `a[..hi]` and `a[..]`, from a slice, an array
(where the end defaults to its length) or a `ptr<T>` (where the end is required). You can
also write `slice(p, n)`, or use a string literal, which is a `slice<u8>`. `a.len` can only
be read, and `a.ptr` is the pointer. There is no implicit conversion between a slice and a
pointer.

### Bounds checks

By default `a[i]` is not checked, as in C. `@bounds(check)` on a function (or a
`bounds(check) { ... }` block) compares each index to `a.len` first:

```cl
@bounds(check)
fn get(a: slice<u32>, i: u64) -> u32 {
    return a[i]
}

@bounds(check)
fn total(a: slice<u32>) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < a.len) {
        s += a[i]
        i += 1
    }
    return s
}

global T: [u32; 4] = [10, 20, 30, 40]

test "inside the slice" {
    assert(get(T[..], 3) == 40)
    assert(total(T[..]) == 100)
}
```

The check is a `cmp` and a jump to a trap placed after the function. The jump is declared
never taken, so it costs one fused micro-op and no misprediction:

```asm
get:
    cmp rdx, rsi                                 # 3: cmp i, a_len
    jae .Lget_cold0                              # 3: jae <froid si (i >= a_len)>
.Lget_endif0:
    # 3: return a_ptr[i]
    mov eax, dword ptr [rdi + rdx*4]             # 3: mov rax, dword [a_ptr + i*4]
    ret                                          # 3: ret
.Lget_cold0:
    ud2                                          # 3: ud2
```

Under `cpu-lang test`, the trap becomes a report with the line and the values. Add this test
to the file above:

```
test "one past the end" {
    assert(get(T[..], 4) == 0)
}
```

```text
✔ inside the slice  (bounds.cl:19)
✘ one past the end  (bounds.cl:24)  ligne 3 : indice 4 hors de la tranche (longueur
4), bounds(check)
1/2 tests réussis
```

("line 3: index 4 outside the slice (length 4).") In `total`, the loop condition
`i < a.len` already proves every `a[i]`. The compiler removes that check, and the
simulator's report says why:

```text
│   vérifications         a[i] (l. 11) : R1 : i < a.len, aucune vérification
```

("R1: i < a.len, no check.") There are a few fixed rules of this kind. For example, in
`while (i < n)`, an access `a[i + k]` becomes a single test before the loop. When no rule
applies, the check stays in the loop, and the report gives the reason.

## Iterators: `for x in a`, `zip`, `enumerate`

Loops over slices have a shorter form. An iterator does not exist at run time: it is
rewritten into an indexed loop before anything else, and every access it makes is proved
in bounds.

```cl
fn total(a: slice<u64>) -> u64 {
    var s: u64 = 0
    for x in a {
        s += x
    }
    return s
}

fn dot(a: slice<u64>, b: slice<u64>) -> u64 {
    var s: u64 = 0
    s = sum((x, y) in zip(a, b)) x * y
    return s
}

fn double_into(c: slice<u64>, a: slice<u64>) {
    for (&o, x) in zip(c, a) {
        o = x * 2
    }
}

fn first_above(a: slice<u64>, lim: u64) -> u64 {
    var found: u64 = a.len
    for (i, x) in enumerate(a) {
        if (x > lim) {
            found = i
            break
        }
    }
    return found
}

global A: [u64; 4] = [1, 2, 3, 4]
global B: [u64; 4] = [10, 20, 30, 40]
global C: [u64; 4]

test "iterators" {
    assert(total(A[..]) == 10)
    assert(dot(A[..], B[..]) == 300)
    double_into(C[..], B[..])
    assert(C[3] == 80)
    assert(first_above(B[..], 25) == 2)
    assert(first_above(B[..], 99) == 4)
}
```

- `for x in a`: `x` is the value `a[i]`.
- `for (&o, x) in zip(c, a)`: `&o` names the *place* `c[i]`, so `o = ...` writes it. A plain
  name is a value, and assigning to it is an error that suggests `&o`.
- `for (i, x) in enumerate(a)`: `i` is the index.
- `sum(...)`, `count(...)`, `max(...)`, `min(...)` over an iterator become the generated
  reduction loops (chapter 8 shows them vectorized).

`zip` requires equal lengths. Under `bounds(check)` it tests them once before the loop.
`cpu-lang expand` shows what each loop becomes:

```text
$ cpu-lang expand iter.cl
── déplié
fn total(a_ptr: ptr<u64>, a_len: u64) -> u64 {
    var s: u64 = 0
    var it3.i: u64
    it3.i = 0
    if (it3.i < a_len) {
        do {
            s += a_ptr[it3.i]
            // le pas (continue arrive ici) :
            it3.i += 1
        } while (it3.i < a_len)
    }
    return s
}
```

(`déplié` means "unfolded".) This is the loop you would have written by hand, and it
compiles to the same loop body as the `while` version of `total` above.

## One copy per thread: `tls var`

A `tls var` is a global with one copy per thread. It starts at zero in each thread, so it
takes no initial value:

```cl
tls var hits: u64

fn count(n: u64) -> u64 {
    var i: u64 = 0
    while (i < n) {
        hits += 1
        i += 1
    }
    return hits
}

test "one copy per thread" {
    assert(count(3) == 3)
    assert(count(2) == 5)
}
```

Its address comes from the thread pointer, through standard ELF TLS. It is computed once
per function, and then the variable is used like a global:

```asm
count:
    # 4: hits = &hits
    mov rax, qword ptr fs:[0]                    # 4: mov hits, qword [0]
    lea rax, [rax + hits@tpoff]                  # 4: lea hits, [hits@tpoff]
    ...
.Lcount_loop0:
    # 6: hits[0] += 1
    add qword ptr [rax], 1                       # 6: add qword [hits], 1
```

On aarch64 it is `mrs` of `tpidr_el0` and two `add`s. Without the libc, the entry point
sets up the main thread's block. Each `spawn` (chapter 10) carves its block from the bottom
of the thread's stack.

## The heap: `std.alloc`

cpu-lang has no hidden global allocator. `std.alloc` is an allocator written in the language
itself, on top of `mmap`, without the libc. Its design is explicit about three things:

- **The heap is a value you pass.** `var h: Heap` and `heap_init(&h, limit)` create one. It
  has no lock, so use one heap per thread.
- **Allocation can fail, and says so.** `alloc(T, &h, n)` returns an `Option<ptr<T>>`: `None`
  when the heap reaches its limit or the kernel refuses. Nothing exits behind your back.
  `alloc_or_exit` is there for scripts, where stopping is what you want.
- **Freeing gives the size back.** `dealloc(T, &h, p, n)` takes the same `n` as `alloc`. So
  there is no header in front of each block to read.

```cl
import std.alloc

struct Node { value: u64, next: ptr<Node> }

fn squares(h: ptr<Heap>, n: u64) -> Option<ptr<u64>> {
    var o: Option<ptr<u64>> = alloc(u64, h, n)
    if (o.tag == Option.None) {
        return Option.None
    }
    var p: ptr<u64> = o.Some
    var i: u64 = 0
    while (i < n) {
        p[i] = i * i
        i += 1
    }
    return Option.Some(p)
}

test "a heap of our own" {
    var h: Heap
    assert(heap_init(&h, 1 << 20))
    var o: Option<ptr<u64>> = squares(&h, 100)
    assert(o.tag == Option.Some)
    var p: ptr<u64> = o.Some
    assert(p[9] == 81)
    dealloc(u64, &h, p, 100)
    heap_release(&h)
}

test "the ceiling says no, the heap goes on" {
    var h: Heap
    assert(heap_init(&h, 1 << 20))
    var big: Option<ptr<u8>> = alloc(u8, &h, 2000000)
    assert(big.tag == Option.None)
    var n: ptr<Node> = alloc_or_exit(Node, &h, 1)
    n[0].value = 7
    assert(n[0].value == 7)
    dealloc(Node, &h, n, 1)
    heap_release(&h)
}
```

`o.tag`, `o.Some` and `Option.None` are covered in the next chapter. For now, read
`o.tag == Option.None` as "the allocation failed". An `Option` of a pointer costs nothing
extra: `None` is the null address, so `alloc` returns a single register.

`alloc(u64, ...)` is a generic function, instantiated for `u64` (`alloc__u64`). Here is its
fast path, after the size class has been computed. It takes a block from the free list of
that class:

```asm
    # 202: heads = h[0].heads
    mov r8, [rdi]                                # 202: mov heads, [h]
    # 203: p = heads[c]
    mov r9, [r8 + rax*8]                         # 203: mov p, [heads + heap_class.1.c*8]
    cmp r9, 0                                    # 204: cmp p, 0
    jne .Lalloc__u64_endif4                      # 204: jne <si non (p == 0)>
    # 205: return tail _alloc_slow__u64(h, n)  [appel terminal : ...]
    jmp _alloc_slow__u64                         # 205: jmp _alloc_slow__u64
.Lalloc__u64_endif4:
    ...
    mov r11, [r10]                               # 208: mov r11, [block]
    mov [r8 + rax*8], r11                        # 208: mov [heads + c*8], r11
    mov rax, r9                                  # 209: mov rax, p
    ret                                          # 209: ret
```

The slow path (a fresh chunk from `mmap`, or a large block) is a tail call, as in
chapter 4. The fast path uses no stack and makes no call. The README measures a pair of
`alloc` and `dealloc` at about 10 cycles on Golden Cove, roughly twice as fast as glibc's
`malloc`/`free` in the same favorable case. `heap_init_in(&h, mem, bytes)` puts a heap on
memory you provide, for example a global array, with no system call at all.

## Arenas: `std.arena`

When many objects die together (one request, one pass of a compiler), an arena is simpler
and faster. `arena_alloc` is a round-up, a compare and an add, with no call. Objects follow
each other in memory in allocation order. You cannot free them one by one: `arena_reset`
frees them all at once.

```cl
import std.arena

struct Node { value: u64, next: ?ptr<Node> }    // ?ptr: may be 0, the end of the list

fn build_list(ar: ptr<Arena>, n: u64) -> ?ptr<Node> {
    var head: ?ptr<Node> = 0
    var i: u64 = 0
    while (i < n) {
        var o: Option<ptr<Node>> = arena_alloc(Node, ar, 1)
        if (o.tag == Option.None) {
            return head
        }
        var node: ptr<Node> = o.Some
        node[0].value = i
        node[0].next = head
        head = node
        i += 1
    }
    return head
}

fn sum_list(p: ?ptr<Node>) -> u64 {
    var s: u64 = 0
    while (p != 0) {                 // the written test: p is a ptr<Node> inside
        s += p[0].value
        p = p[0].next
    }
    return s
}

test "an arena: many small objects, one free" {
    var h: Heap
    assert(heap_init(&h, 1 << 20))
    var ar: Arena
    assert(arena_init(&ar, &h, 4096))
    var list: ?ptr<Node> = build_list(&ar, 100)
    assert(sum_list(list) == 4950)
    assert(ar.used == 1600)
    build_list(&ar, 1000)
    assert(ar.used == 4096)
    arena_reset(&ar)
    assert(ar.used == 0)
    arena_free(&ar)
    heap_release(&h)
}
```

The arena takes one 4 KiB block from the heap. A hundred 16-byte nodes use 1600 bytes of it.
The second `build_list` stops when the arena is full, after exactly 4096 bytes: there,
`arena_alloc` returned `None` instead of crashing. Because the nodes are contiguous,
`sum_list` walks them almost like an array, and the hardware prefetcher can follow along.
`std.pool` (objects of one type, freed one by one) and `std.array`'s `Vec<T>` are built on
the same heaps (chapter 12).

### Regions: an arena's pointers die with `arena_reset`

The compiler tracks which arena each pointer comes from (`regions.py`). A pointer belongs to
an arena when `arena_alloc(T, &ar, n)` made it, or when a function that was given `&ar`
returned it (`build_list(&ar, 100)` above). Copies of it, and pointers read from its objects
(`p[0].next`), belong to the same arena. After `arena_reset(&ar)` or `arena_free(&ar)`, using
one of them is a compile error:

```cl-error
import std.arena

struct Node { value: u64, next: ptr<Node> }

fn first(ar: ptr<Arena>) -> ptr<Node> {
    var o: Option<ptr<Node>> = arena_alloc(Node, ar, 1)
    var n: ptr<Node> = o.Some
    n[0].value = 1
    n[0].next = ptr<Node>(0)
    return n
}

fn stale(h: ptr<Heap>) -> u64 {
    var ar: Arena
    arena_init(&ar, h, 4096)
    var n: ptr<Node> = first(&ar)
    arena_reset(&ar)
    return n[0].value
}
```

```text
erreur: stale : 'n' pointe dans l'arène ar, remise à zéro par arena_reset ligne 17 : sa
mémoire est rendue, ne t'en sers plus (donne-lui une nouvelle valeur)
```

("'n' points into arena ar, reset by arena_reset on line 17: its memory is given back, don't
use it any more.") A pointer of an arena may only be stored in an object of the same arena,
which is how lists and trees are built. Storing it in a global, in another arena's object or
in memory of unknown origin is an error, and so is returning a pointer of a local arena. You
can also write the arena in the type, `ptr<Node in ar>`, for a variable, a parameter or a
result. The compiler checks it and then erases it: the assembly is the same as with
`ptr<Node>`.

```cl
import std.arena

struct Node { value: u64, next: ptr<Node> }

fn link(ar: ptr<Arena>, n: ptr<Node in ar>, m: ptr<Node in ar>) -> ptr<Node in ar> {
    n[0].next = m
    return n
}
```

### Leaks and use after free, checked by the simulator

Two contracts go before `fn`: `@expect(leaks == 0)` and `@expect(use_after_free == 0)`.
`cpu-lang sim` (and `cpu-lang test`) runs the function once with its `@data`, from entry to
return, and follows every block. The allocators are modelled at the call, not run: `alloc`,
`alloc_or_exit`, `dealloc`, `heap_release`, `pool_alloc`, `pool_free`, and the libc's
`malloc`, `calloc` and `free`. An arena runs as written, and `arena_reset` frees what it
handed out.

```cl
import std.arena

struct Item { value: u64, next: u64 }

@expect(leaks == 0)
@expect(use_after_free == 0)
@data(n = 8)
fn total(n: u64) -> u64 {
    var h: Heap
    heap_init(&h, 1 << 20)
    var ar: Arena
    arena_init(&ar, &h, 4096)
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var o: Option<ptr<Item>> = arena_alloc(Item, &ar, 1)
        var it: ptr<Item> = o.Some
        it[0].value = i
        s += it[0].value
        i += 1
    }
    arena_free(&ar)
    return s
}
```

Remove `arena_free(&ar)` and `cpu-lang sim` reports one leak, with the line of the
allocation (the arena's block, taken in `arena_init`). Reading `it[0].value` after
`arena_reset(&ar)` is already a compile error (see the arenas above), but through a pointer
the compiler cannot follow (one turned into a `u64` and back), the simulator reports a use
after free, with the line of the read. It is one run: a path these `@data` do not take is
not checked.

## `mut` borrows: deduced `noalias`

When a function writes through one pointer and reads through another, the compiler must
assume they might overlap. The memory analysis, `advise` and vectorization all have to be
careful. In C you would write `restrict` and hope it is true. In cpu-lang you write `mut` on
the pointer parameter, and the compiler **proves** it at every call:

```cl
fn scale(dst: mut ptr<f32>, src: ptr<f32>, k: f32, n: u64) {
    var i: u64 = 0
    while (i < n) {
        dst[i] = src[i] * k
        i += 1
    }
}

fn scale_twice(dst: mut ptr<f32>, src: ptr<f32>, n: u64) {
    scale(dst, src, 2.0, n)
    scale(dst, src, 4.0, n)
}

test "two arrays, one exclusive" {
    var a: [f32; 4]
    var b: [f32; 4]
    b[0] = 1.0
    b[1] = 2.0
    b[2] = 3.0
    b[3] = 4.0
    scale(a, b, 3.0, 4)
    assert(a[3] == 12.0)
    scale_twice(a, b, 4)
    assert(a[0] == 4.0)
}
```

`mut` is an exclusive borrow for the duration of the call: while `scale` runs, `dst` is the
only way to reach its memory. The function then gets `noalias` on that parameter, and the
assembly says where it came from:

```asm
scale:
    # dst : noalias, déduit de mut (emprunt exclusif, vérifié à chaque appel)
```

("dst: noalias, deduced from mut, exclusive borrow, checked at each call".) The call itself
does not change. What changes is what the compiler checks. Each argument for a `mut`
parameter must have a known origin (a local array, a global, a parameter of the caller), and
no other pointer argument may share it. Passing the same array twice is caught:

```cl-error
fn scale(dst: mut ptr<f32>, src: ptr<f32>, k: f32, n: u64) {
    var i: u64 = 0
    while (i < n) {
        dst[i] = src[i] * k
        i += 1
    }
}

fn in_place(a: ptr<f32>, n: u64) {
    scale(a, a, 2.0, n)
}
```

```text
erreur: scale(a, a, 2.0, n) : double emprunt, le paramètre a est passé à dst (mut) et à src
```

("double borrow: the parameter a is passed to dst (mut) and to src".) Two plain parameters of
the caller could point anywhere, so passing them is "not proved":

```cl-error
fn scale(dst: mut ptr<f32>, src: ptr<f32>, k: f32, n: u64) {
    var i: u64 = 0
    while (i < n) {
        dst[i] = src[i] * k
        i += 1
    }
}

fn copy_scaled(x: ptr<f32>, y: ptr<f32>, n: u64) {
    scale(x, y, 2.0, n)
}
```

```text
erreur: scale(x, y, 2.0, n) : emprunt non prouvé pour dst (mut) : rien ne sépare le
paramètre x du paramètre y ; écris `mut` sur un des paramètres de copy_scaled
```

("borrow not proved: nothing separates x from y; write `mut` on one of the parameters of
copy_scaled".) That is what `scale_twice` above does: its own `dst` is `mut`, so the proof
moves up to its callers.

Inside the function, a `mut` parameter must not escape. You can index it, compare it, or
pass it to another `mut` parameter. Returning it, storing it, copying it into a variable,
moving it (`dst = dst + 8`) or slicing it are all errors:

```cl-error
global KEEP: [ptr<f32>; 1]

fn keep(dst: mut ptr<f32>) {
    KEEP[0] = dst
}
```

```text
erreur: dst est emprunté (mut) par keep : il ne s'échappe pas (ni rangé, ni rendu, ni
copié, ni passé sans mut) ; indexe-le, dst[i], ou passe-le à un paramètre mut
```

Without `mut` nothing changes. A `noalias` written by hand is still accepted, as a promise
that the compiler does not check.

## A local address does not leave its function

A local array, a local struct and `&x` all live in the stack frame, which is released at
`return`. Returning their address is an error, on both targets:

```cl-error
fn f(i: u64) -> ptr<u64> {
    var t: [u64; 4]
    t[0] = i
    return &t[0]
}
```

```text
erreur: f renvoie une adresse locale (&t[0]) : t est dans son cadre, rendu au retour.
Écris dans une mémoire donnée par l'appelant (un paramètre), ou prise à un tas
```

("f returns a local address: t is in its frame, released at return. Write into memory given
by the caller (a parameter), or taken from a heap.") The compiler follows the address
through variables, slices, `Option`s, struct fields and calls. It knows which parameters each
function's result comes from. So a slice of a local array is caught the same way:

```cl-error
fn f(i: u64) -> slice<u64> {
    var t: [u64; 4]
    t[0] = i
    return t[..]
}
```

Storing a local address where it would outlive the frame is an error too: in a global, or
through a pointer that may point outside the frame (a parameter, heap memory, a pointer of
unknown origin):

```cl-error
fn remember(out: ptr<ptr<u64>>) {
    var t: [u64; 4]
    out[0] = &t[1]
}
```

```text
erreur: remember range une adresse locale (&t[1]) dans la mémoire que pointe le paramètre
out (celle de l'appelant) : t est dans son cadre, rendu au retour, et l'adresse y
survivrait. Garde-la dans une variable ou un tableau local, ou prends la mémoire à un tas
```

("remember stores a local address into the memory its parameter out points to.") Keeping it
in a local variable, a local array or struct, or through a pointer into the frame is fine.

This is a cheap check, not a full proof. An address loaded back from memory, rebuilt from a
`u64`, or returned by an external function or an indirect call is not followed.

## Ownership: `own<T>`

An `own<T>` is a pointer that owns its memory. The compiler checks that it is consumed
**exactly once** on every path. At run time it is a plain `ptr<T>`: not one byte more.

```cl
import std.alloc

struct Node {
    key: u64
    next: own<Node>
}

fn make(h: ptr<Heap>, k: u64) -> own<Node> {
    var n: own<Node> = alloc_own_or_exit(Node, h, 1)
    n[0].key = k              // used as a pointer: not consumed
    return n                  // returned as own<Node>: consumed
}

fn key_of(n: ptr<Node>) -> u64 {
    return n[0].key
}

test "owned" {
    var h: Heap
    heap_init(&h, 1 << 20)
    var n: own<Node> = make(&h, 7)
    defer dealloc_own(Node, &h, n, 1)    // consumed at each exit
    assert(key_of(n) == 7)               // lent to a ptr<Node> parameter: not consumed
}
```

A value is consumed by an `own<T>` parameter, a `return` from a function that returns
`own<T>`, an `own<T>` field, a move into another `own<T>` variable, `raw(x)` (a plain pointer
that owns nothing), `leak(x)` (kept on purpose), or a `defer` that does one of these. `own(p)`
turns a pointer into an owner. Forgetting it is a leak, consuming it twice is a double free,
and using it afterwards is a use after free. All three are compile errors:

```cl-error
import std.alloc

fn f(h: ptr<Heap>) -> u64 {
    var a: own<u64> = alloc_own_or_exit(u64, h, 1)
    dealloc_own(u64, h, a, 1)
    return a[0]
}
```

```text
erreur: f : a est utilisé après avoir été consommé (ligne 5) : utilisation après libération
```

Consuming it in one branch only is refused too, and so is consuming it inside a loop when it
was declared outside, unless the same turn gives it a value again (`head = push(h, head, i)`).
Storing it where nothing owns it (`q[0] = a`) is refused: write `raw(a)` to say it is no longer
owned.

### Releasing everything it owns: `Drop`

The checks above prove that each `own<T>` is released, but not that the release is complete.
When an object owns other objects, `drop(T, x, h)` releases it and everything it owns. A
field that may be empty is a `?own<T>`: it owns what it points to, or holds 0.

```cl
import std.alloc

struct Node {
    key: u64
    next: ?own<Node>          // owned, or 0 at the end of the list
}

fn push(h: ptr<Heap>, head: own<Node>, k: u64) -> own<Node> {
    var n: own<Node> = alloc_own_or_exit(Node, h, 1)
    n[0].key = k
    n[0].next = head          // stored in an owning field: consumed
    return n
}

test "a list, released by drop" {
    var h: Heap
    assert(heap_init_guard(&h, 1 << 24))
    var l: own<Node> = alloc_own_or_exit(Node, &h, 1)
    l[0].key = 0
    l[0].next = 0
    for (var i: u64 = 1; i < 100; i += 1) {
        l = push(&h, l, i)    // consumed, then given a value again in the same turn
    }
    drop(Node, l, &h)         // every node: the guard heap would report a leak otherwise
    heap_release(&h)
}
```

Nothing is ever inserted at the end of a block. The release is a call you write, or `defer
drop(Node, l, &h)`. `Node` has no `impl Drop`, so the compiler deduces one from the struct. It
releases each `own<U>` field, each `?own<U>` field that is not 0, and each `Vec<own<U>>` or
`Deque<own<U>>`, then the block itself. A single field that leads back to `Node` (a list) becomes a loop, not one call
per node. `cpu-lang expand` shows the deduced impl:

```text
fn drop(x: own<Node>, h: ptr<Heap>) {
    var p: ?ptr<Node> = raw(x)
    while (p != 0) {
        var q: ptr<Node> = p
        p = q[0].next
        dealloc(Node, h, q, 1)
    }
}
```

That is the code you would write by hand, and the assembly is the same. A tree has two fields
that lead back to itself, so its release is a recursion as deep as the tree. The compiler
refuses to deduce it and asks for `impl Drop for Tree { fn drop(x: own<Tree>, h: ptr<Heap>) {
... } }`, written by hand with a recursion or a stack. A written impl that never names one of
the owning fields of its type is refused, because what that field owns would leak. A
`Vec<own<T>>` is filled with `vec_push(own<T>, &v, h, x)`, which consumes `x`, and released with
`vec_drop(T, &v, h)`. `deque_drop` and `map_drop` do the same for a `Deque<own<T>>` and for
the values of a `Map<K, own<V>>`.

## References: `ref<T>`

A `ref<T>` is a loan. It can be indexed, compared, or passed to another `ref<T>` parameter, but
it is never kept: it cannot be stored in memory, a global or a struct, returned, or passed to a
parameter that is not a `ref<T>`. No lifetime annotations are needed, because a reference never
leaves the place it was made. A `mut ref<T>` is exclusive, so the compiler deduces `noalias`
for it, exactly like a `mut ptr<T>`:

```cl
fn scale(dst: mut ref<f32>, src: ref<f32>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        dst[i] = src[i] * 2.0
    }
}
```

While a reference made from an `own<T>` still serves, the owner cannot be freed:

```cl-error
import std.alloc

fn first(p: ref<u64>) -> u64 {
    return p[0]
}

fn f(h: ptr<Heap>) -> u64 {
    var x: own<u64> = alloc_own_or_exit(u64, h, 1)
    var r: ref<u64> = x
    dealloc_own(u64, h, x, 1)
    return first(r)
}
```

```text
erreur: f : r prête x, consommé ligne 10 : un objet ne se libère pas tant qu'une référence vers lui sert encore
```

At run time a `ref<T>` is a plain pointer: the same assembly as `ptr<T>`.

## Shared owners: `rc<T>`

When several parts of a program hold the same object and none of them is the last one for
sure, `std.rc` counts the owners. Taking one more is written (`rc_clone`) and so is giving one
back (`rc_drop`). Each `rc<T>` value follows the rules of `own<T>`: it is consumed once on every
path, and a leak or a use after the last drop is refused.

```text
import std.rc

fn norm1(m: rc<Mesh>) -> u64 {          // only reads m, then gives it back: borrowed
    var s: u64 = m[0].x + m[0].y + m[0].z
    rc_drop(m)                          // removed by the compiler, which says so
    return s
}

@data(n = 1000)
fn reads(m: rc<Mesh>, n: u64) -> u64 {
    var total: u64 = 0
    @expect(rc_ops_per_iter == 0)       // norm1(rc_clone(m)) becomes norm1(m)
    for (var i: u64 = 0; i < n; i += 1) {
        total += norm1(rc_clone(m))
    }
    rc_drop(m)
    return total
}
```

The compiler removes counter operations that change nothing, as Perceus does in Lean 4, and
lists each removal in the report. Three cases are handled:
- a parameter that its function only reads, then drops, is borrowed;
- a clone dropped in the same block while the original lives is a loan;
- a clone of a variable dropped just after is a move.

`rc_ops_per_iter` counts the counter operations that remain in a loop.

The counter is part of the type. `rc<T>` counts with plain instructions (`add`; `ldr`, `add`,
`str`). `rc<T, shared>` counts with atomic ones (`lock add`; `ldadd`). An `rc<T>` given to a
thread is refused. The whole example is in `examples/rc.cl`.

### When the object is alone

`rc_make_mut(a)` is copy on write: when `a` is the only owner, the same object comes back after
one load and one test; otherwise a copy, counted 1, and one owner less on the old one. Often the
compiler knows that `a` is alone: it comes from `rc_new` a few lines up and was never cloned
since. Then there is no test and no copy, and the `rc_drop` that ends it frees the block
without an `rc_dec`. Dropping an object and making a new one of the same type reuses the block
when the old one was alone:

```cl
import std.rc

struct Mesh {
    x: u64
    y: u64
    z: u64
}

@data(n = 1000)
fn replace(h: ptr<Heap>, n: u64) -> u64 {
    var cur: rc<Mesh> = rc_new(Mesh, h)
    cur[0].x = 0
    @expect(rc_ops_per_iter == 0)       // cur is alone before the loop and at the end of each pass
    for (var i: u64 = 0; i < n; i += 1) {
        var x: u64 = cur[0].x
        rc_drop(cur)                    // with the rc_new below: the block of cur, as it is
        cur = rc_new(Mesh, h)
        cur[0].x = x + 1
    }
    var r: u64 = cur[0].x
    rc_drop(cur)                        // alone: freed without rc_dec
    return r
}

test "a thousand values, one block" {
    var h: Heap
    assert(heap_init(&h, 1 << 20))
    assert(replace(&h, 1000) == 1000)
}
```

The report says each of these decisions, with the line that made the variable alone.

### Immortal objects: `rc<T, frozen>`

`rc_freeze(a)` makes an immortal: it is never freed and never counted again. `rc_clone(f)` is a
plain copy of the pointer and `rc_drop(f)` is nothing, so a loop over it counts nothing even
when four threads read it at once. An immortal is read only. Writing through it, copying it into
a `ptr<T>`, or giving it to a parameter that is not `rc<T, frozen>` is refused at compile time.

### Counted mostly by one thread: `rc<T, biased>`

An object shared between threads is often taken and let go mostly by the thread that made it.
`rc<T, shared>` pays an atomic each time, even when no other thread touches the object.
`rc<T, biased>` (biased reference counting, Choi et al. 2018) keeps two counts in the block:
the creator's, counted with plain instructions, and the other threads', counted with atomic
ones. Each take and drop first checks whether the current thread is the creator, which is one
load of the thread pointer and one compare. A reference given to a thread with `spawn` moves
to the shared count, and the report says so. Storing an `rc<T, biased>` in memory is refused
at compile time, because another thread could then drop it behind the creator's back.

In `examples/rc_biased.cl` the creator's loop costs 13 cycles per take and drop, the same as a
plain `rc<T>`, against 42 for `rc<T, shared>`. Measured on a P-core, it is 2 ns against 10 to
13 ns when alone, and 9 to 16 ns against 127 to 140 ns while three other threads take and drop
the same object. `cpu-lang explore --set rc.Cell=local,shared,biased` compares the three counts
for a loop, and `--apply` writes the best one into the file's types.

### Fields that are owners

A struct field `rc<U>` (or `?rc<U>`, which may be 0) is an owner. When the last owner of the
struct lets it go, its fields are dropped too. A list linked by one `?rc<Node>` field is
followed by a loop, never one call per node, so a list of a million nodes needs no deep stack.
Two fields leading back to the same type (a tree), or types holding each other in a cycle, are
refused: a cycle would never reach a count of 0.

## A local array or struct is written before it is read

A local array or struct holds whatever was on the stack until something is stored in it.
Reading it first is an error, checked at compile time, with no instruction added:

```cl-error
struct P {
    x: u64
    y: u64
}

fn f(n: u64) -> u64 {
    var p: P
    if (n > 3) {
        p.x = n
    }
    return p.x
}
```

```text
erreur: p.x est lu sans avoir été écrit sur tous les chemins avant (var p: P, ligne 7)
```

("p.x is read without having been written on every path before.") A field must be written on
**every** path: an `if` without `else`, a loop that may not run, one arm of a `match` are not
enough. Write it on both sides, or before:

```cl
struct P {
    x: u64
    y: u64
}

fn f(n: u64) -> u64 {
    var p: P
    p.x = 1
    if (n > 3) {
        p.x = n
    }
    p.y = p.x * 2
    return p.y
}
```

An array is looser, since indices are not followed: some element must be written on some path
before the read, or later in the same loop (for the next turn). A loop that fills it is enough:

```cl
fn squares(k: u64) -> u64 {
    var t: [u64; 8]
    for (var i: u64 = 0; i < 8; i += 1) {
        t[i] = i * i
    }
    return t[k & 7]
}
```

```cl-error
fn f(k: u64) -> u64 {
    var t: [u64; 8]
    return t[k & 7]
}
```

Giving the address away (`&p`, `fill(t, 8)`, a slice `t[0..n]`) counts as a write: the callee
may fill it. A field written through an element (`p.data[i] = v`) follows the array rule.

Next: [6. Types for safety](06-types-for-safety.md)
