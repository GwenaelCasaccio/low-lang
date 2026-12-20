# 11. Generators and async

A function that can stop in the middle and continue later is useful in many places: walking a
tree, merging two sorted streams, a lexer, a task waiting for a disk read. cpu-lang has two
forms of it, both without a heap and without a runtime:

- a **generator** (`gen fn` and `yield`) produces values one at a time;
- an **async function** (`async fn` and `await`) waits for a condition, and is resumed by
  whoever polls it.

Both become ordinary code you can read in the assembly. Their state, called the *frame*, is a
struct whose size is known at compile time and that lives in the caller's stack. The full design
is in `docs/conception-coroutines.md` (in French).

## Generators: `gen fn`, `yield`, `for (x in g(...))`

```cl
gen fn range(a: u64, b: u64) -> u64 {
    var i: u64 = a
    while (i < b) {
        yield i
        i += 1
    }
}

// the even numbers below n, through a generator that reads another one
gen fn evens(n: u64) -> u64 {
    for (x in range(0, n)) {
        if ((x & 1) == 0) {
            yield x
        }
    }
}

fn total(n: u64) -> u64 {
    var s: u64 = 0
    for (x in range(0, n)) {
        s += x
    }
    return s
}

fn even_total(n: u64) -> u64 {
    var s: u64 = 0
    for (x in evens(n)) {
        s += x
    }
    return s
}

test "generators" {
    assert(total(10) == 45)
    assert(even_total(10) == 20)
}
```

**The loop is fused.** In a `for (x in g(...))` loop, the generator's body is copied in place of
the loop. Its parameters become local variables (`range.1.a`, `range.1.b`), and each `yield e`
becomes the loop body with `x = e`. There is no frame, no state and no call, and the generator
itself is not emitted. The assembly says so on its first line:

```text
total:
    # for (x in range(0, n)) : fusionné, aucune frame
    # 19: s = 0
    xor eax, eax                                 # 19: xor s, s
    # 2: range.1.i = 0
    xor ecx, ecx                                 # 2: xor range.1.i, range.1.i
    cmp rcx, rdi                                 # 3: cmp range.1.i, range.1.b
    jae .Ltotal_endif0                           # 3: jae <si non (range.1.i < range.1.b)>
    .p2align 4
.Ltotal_loop0:
    # 21: s += range.1.i
    add rax, rcx                                 # 21: add s, range.1.i
    # 5: range.1.i += 1
    add rcx, 1                                   # 5: add range.1.i, 1
    cmp rcx, rdi                                 # 3: cmp range.1.i, range.1.b
    jb .Ltotal_loop0                             # 3: jb <début de boucle>
```

("fused, no frame"). This is exactly the loop you would write by hand. `examples/generators.cl`
checks that with `@same_as`, a contract saying that a function costs the same cycles as another
one.

The rules:

- `break` leaves the whole generator, `continue` resumes right after the `yield`, and `return`
  leaves the function that contains the loop.
- Inside a generator, a bare `return` ends it. It produces its values with `yield`, so
  `return v` is refused.
- The loop body is copied once per `yield`. A generator with two `yield`s doubles the body, and
  the assembly says how many copies it made.
- A generator may loop over another one (`evens` uses `range`), but not over itself.
- The value must fit in registers (return a pointer for anything bigger). A `slice` is fine.

A generator is not a function, and the compiler says so:

```cl-error
gen fn range(a: u64, b: u64) -> u64 {
    var i: u64 = a
    while (i < b) {
        yield i
        i += 1
    }
}

fn first(n: u64) -> u64 {
    var s: u64 = range(0, n)      // a generator is not a function
    return s
}
```

```text
10:1: range(0, n) : range est un générateur ; il se parcourt, for (x in range(0, n)) { ... }
```

("range is a generator; you loop over it").

## Resuming later: `next(&g)`

A fused loop runs the generator from start to end in one go. To interleave two generators, or to
keep one between two calls, the caller keeps its **frame**, `g.frame`, and asks for one value at a
time with `next(&g)`, which returns an `Option<T>`:

```cl
import std.option

gen fn each(a: ptr<u64>, n: u64) -> u64 {
    var i: u64 = 0
    while (i < n) {
        yield a[i]
        i += 1
    }
}

// merge two sorted arrays: two generators, resumed in turn
fn merge(a: ptr<u64>, n: u64, b: ptr<u64>, m: u64, out: ptr<u64>) -> u64 {
    var ga: each.frame = each(a, n)      // runs nothing yet: state 0 and the parameters
    var gb: each.frame = each(b, m)
    var x: Option<u64> = next(&ga)
    var y: Option<u64> = next(&gb)
    var k: u64 = 0
    while (x.tag == Option.Some) {
        if (y.tag == Option.Some && y.Some < x.Some) {
            out[k] = y.Some
            y = next(&gb)
        } else {
            out[k] = x.Some
            x = next(&ga)
        }
        k += 1
    }
    while (var v = next(&gb)) {         // a is done: the rest of b
        out[k] = v
        k += 1
    }
    return k
}

global A: [u64; 4] = [1, 4, 6, 9]
global B: [u64; 3] = [2, 3, 8]
global OUT: [u64; 7]

test "two generators, interleaved" {
    assert(merge(A, 4, B, 3, OUT) == 7)
    assert(OUT[0] == 1)
    assert(OUT[1] == 2)
    assert(OUT[2] == 3)
    assert(OUT[5] == 8)
    assert(OUT[6] == 9)
}
```

`each(a, n)` alone starts nothing: it creates the frame in state 0 with the parameters.
`next(&ga)` calls `each__next`, a state machine emitted as an ordinary function:

1. a `goto` on `g.state`, through a jump table, to the start or to the point right after the
   k-th `yield`, even in the middle of a loop;
2. at each `yield`, the variables still alive after it are stored in the frame, the state is
   written, and `Option.Some(e)` is returned in two registers;
3. on resume, those variables are loaded back;
4. at the end, the state becomes "finished", and every later call returns `Option.None`.

The assembly announces it:

```text
each__next:
    # générateur each : machine à états, 1 point(s) de reprise ; each.frame.state : 0 début · 1 après le yield l.6 · 2 fini
    # gen.frame : noalias, déduit de mut (emprunt exclusif, vérifié à chaque appel)
```

("state machine, 1 resume point; state: 0 start, 1 after the yield on line 6, 2 finished"). And
`cpu-lang layout` shows the frame, with the reason each field is there:

```text
╭─ struct each.frame · 32 o · alignement 8 · frame du générateur each (ligne 3) · bourrage 7 o (22%) · 2 par ligne de 64 o ──────╮
│                                                                                                                                │
│   décalage   champ               type       octets   pourquoi dans la frame                                                    │
│  ──────────────────────────────────────────────────────────────────────────────────────────────────                            │
│          0   a                   ptr<u64>        8   paramètre, lu au début ; vivante au yield l.6                             │
│          8   n                   u64             8   paramètre, lu au début ; vivante au yield l.6                             │
│         16   i                   u64             8   vivante au yield l.6                                                      │
│         24   state               u8              1   0 début · 1 après le yield l.6 · 2 fini                                   │
│         25   (fin, alignement)                   7                                                                             │
```

The frame keeps only what crosses a `yield` ("vivante au yield", alive at the yield), plus the
parameters read at the start. A variable that is dead at every `yield` is not in it.

Compared with the fused loop, each `next` is a call, an indirect jump on the state, and reloads of
the variables that cross the `yield`. The README measures an in-order tree walk at about 5.6
cycles per node with `for`, and about 10 with `next(&g)`, on Golden Cove.

The rules for frames:

- `g = range(0, m)` recreates the frame: the generator starts over.
- A function that takes a frame declares it `g: mut ptr<range.frame>` and calls `next(g)`.
- `next` needs `import std.option`.
- A frame is never copied: create a new one instead.

```cl-error
import std.option

gen fn range(a: u64, b: u64) -> u64 {
    var i: u64 = a
    while (i < b) {
        yield i
        i += 1
    }
}

fn twice(n: u64) -> u64 {
    var g: range.frame = range(0, n)
    var h: range.frame = g            // a frame cannot be copied
    var x: Option<u64> = next(&h)
    return x.Some
}
```

```text
13:1: var h: range.frame = g : une frame de générateur ne se copie pas ; crée-la, h = range(...), et passe &h
```

## External iterators: `while (var x = next(&it))`

When the state is easier to write by hand (a lexer, a merge with `peek`), a plain struct with an
`impl Iterator<T>` does the same job. `std.iter` only holds the interface:
`interface Iterator(comptime T: type) { fn next(it: mut ptr<Self>) -> Option<T> }`.

```cl
import std.iter

// the Fibonacci numbers below a limit, one per call to next
struct Fib {
    a: u64
    b: u64
    limit: u64
}

impl Iterator<u64> for Fib {
    fn next(it: mut ptr<Fib>) -> Option<u64> {
        var a: u64 = it[0].a
        if (a >= it[0].limit) {
            return Option.None
        }
        it[0].a = it[0].b
        it[0].b = a + it[0].b
        return Option.Some(a)
    }
}

fn fib(limit: u64) -> Fib {
    var f: Fib
    f.a = 0
    f.b = 1
    f.limit = limit
    return f
}

// works with any iterator of T: one direct call per instance
fn count(comptime T: type, comptime I: Iterator<T>, it: mut ptr<I>) -> u64 {
    var k: u64 = 0
    while (var x = next(it)) {
        k += 1
    }
    return k
}

test "an external iterator" {
    var it: Fib = fib(100)
    var s: u64 = 0
    while (var x = next(&it)) {
        s += x
    }
    assert(s == 0 + 1 + 1 + 2 + 3 + 5 + 8 + 13 + 21 + 34 + 55 + 89)
    var again: Fib = fib(100)
    assert(count(u64, Fib, &again) == 12)
}
```

- `while (var x = f(...))` and `if (var x = f(...))` work with **any** function that returns an
  `Option<T>`: `next(&g)` of a generator, `next(&it)` of an iterator, `map_get`, `chan_recv`...
  The block runs when there is a value, and `x` only exists inside it.
- It is the hand-written loop, instruction for instruction:
  `for (o = next(&it); o.tag == Option.Some; o = next(&it))`. If the block only reads `x`, `x` is
  the register the call returned, with no copy.
- In a generic function, `comptime I: Iterator<T>` makes `next(it)` a direct call in each
  instance (`Fib__next` here), not a call through a pointer.

## Async functions: `async fn`, `await`, `poll(&t)`

An `async fn` is the same kind of state machine as a generator, but instead of producing values it
**waits**. Whoever holds its frame resumes it with `poll(&t)`.

```cl
import std.option

// ready when the cell reaches k
async fn ready(c: ptr<u64>, k: u64) -> u64 {
    await until(c[0] >= k)       // gives control back while the condition is false
    return c[0]
}

// the sum of n values, each one awaited
@expect(frame_bytes <= 64)        // the frame size, checked at compile time
async fn sum_ready(c: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var k: u64 = 0; k < n; k += 1) {
        var v: u64 = await ready(c, k + 1)   // ready's frame is a field of this one
        s += v
    }
    return s
}

// out[0]: how many times poll was called
fn drive(c: ptr<u64>, n: u64, out: ptr<u64>) -> u64 {
    c[0] = 0
    var t: sum_ready.frame = sum_ready(c, n)   // starts nothing
    var r: Option<u64> = poll(&t)              // None: not finished yet
    var polls: u64 = 1
    while (r.tag == Option.None) {
        c[0] += 1                              // the "event" the task waits for
        r = poll(&t)
        polls += 1
    }
    out[0] = polls
    return r.Some
}

test "poll until done" {
    var c: [u64; 1]
    var polls: [u64; 1]
    assert(drive(&c[0], 10, &polls[0]) == 55)
    assert(polls[0] == 11)
}
```

- **`await until(cond)`** becomes `while (!(cond)) { yield }`. The condition is tested first:
  when it already holds, nothing is stored and the function goes on.
- **`await g(x)`** and `y = await g(x)`: the frame of `g` is a **field of the caller's frame**
  (`await1`). It is created there, then `g__poll(&frame.await1)` is called until it returns
  `Some`. Between two calls, control goes back to whoever called `poll`.
- **Each await point** stores the variables alive after it, then the state, and returns
  `Option.None`. `return v` returns `Option.Some(v)`. An `async fn` without a result is polled
  with `poll(&t) -> bool` (true: finished).
- **No allocation.** Frames contain frames, and all sizes are known.
  `@expect(frame_bytes <= 64)` makes the size a contract.

`cpu-lang layout` shows `ready`'s frame nested inside `sum_ready`'s:

```text
╭─ struct sum_ready.frame · 64 o · alignement 8 · frame de l’async fn sum_ready (ligne 10) ; hors de la frame : await__1, v · bo─╮
│                                                                                                                                │
│   décalage   champ               type       octets   pourquoi dans la frame                                                    │
│  ───────────────────────────────────────────────────────────────────────────────────────────────────                           │
│          0   c                   ptr<u64>        8   paramètre, lu au début ; vivante au await l.14                            │
│          8   n                   u64             8   paramètre, lu au début ; vivante au await l.14                            │
│         16   k                   u64             8   vivante au await l.14                                                     │
│         24   s                   u64             8   vivante au await l.14                                                     │
│         32   state               u8              1   0 début · 1 après le await l.14 · 2 fini                                  │
│         33   (trou)                              7                                                                             │
│         40   await1.c            ptr<u64>        8                                                                             │
│         48   await1.k            u64             8                                                                             │
│         56   await1.state        u8              1                                                                             │
│         57   (fin, alignement)                   7                                                                             │
```

64 bytes, so the contract holds. `v` is not in the frame ("hors de la frame": outside the frame):
it is dead at the await. In the assembly, `sum_ready__poll` starts with:

```text
sum_ready__poll:
    # async sum_ready : 1 await ; poll(&t) rend Option<u64>
    # async sum_ready : machine à états, 1 point(s) de reprise ; sum_ready.frame.state : 0 début · 1 après le await l.14 · 2 fini
```

`await` belongs inside an `async fn` only:

```cl-error
async fn ready(c: ptr<u64>, k: u64) -> u64 {
    await until(c[0] >= k)
    return c[0]
}

fn wait_here(c: ptr<u64>) -> u64 {
    var v: u64 = await ready(c, 1)    // await only inside an async fn
    return v
}
```

```text
7:1: v = await ready(c, 1) : seulement dans le corps d'un async fn, pas dans wait_here
```

Also refused: calling an `async fn` without creating its frame, an `async fn` that awaits itself
(its frame would contain itself), a `yield` in it, a struct or array result, and copying a frame.

## Many tasks on one thread: `std.task`

`std.task` runs several `async fn`s without a result on a single thread, in turn. The task table
belongs to the caller, as usual: `task_init(&ts)`, `task_add(&ts, &frame)` (the compiler passes the
task's `poll` function as a function pointer, with the frame's address), then `task_run(&ts)`,
which resumes each task in turn until all are finished and returns how many resumes it did.

```cl
import std.task

async fn ping(c: ptr<u64>, rounds: u64) {
    for (var k: u64 = 0; k < rounds; k += 1) {
        await until(c[0] == 2 * k)
        c[0] = 2 * k + 1
    }
}

async fn pong(c: ptr<u64>, rounds: u64) {
    for (var k: u64 = 0; k < rounds; k += 1) {
        await until(c[0] == 2 * k + 1)
        c[0] = 2 * k + 2
    }
}

fn pingpong(c: ptr<u64>, rounds: u64) -> u64 {
    c[0] = 0
    var ts: Tasks
    task_init(&ts)
    var a: ping.frame = ping(c, rounds)
    var b: pong.frame = pong(c, rounds)
    var ok: bool = task_add(&ts, &a)
    ok = task_add(&ts, &b)
    return task_run(&ts)             // resumes each in turn until all are done
}

test "two tasks on one thread" {
    var c: [u64; 1]
    assert(pingpong(&c[0], 100) == 200)
    assert(c[0] == 200)
}
```

What a resume costs, from the README (cycles, measured on an i7-1260P): `drive` above (a `poll`
that goes through two `goto`s, `sum_ready` then `ready`) costs 15.0 on Golden Cove and 19.9 on
Gracemont; `pingpong` (one indirect call per task through `task_run`) costs 29.9 and 31.9. There
are no threads, no locks and no system calls here: a task switch is a function call.

## Real I/O: `std.uring`

`std.uring` connects async functions to Linux's io_uring, and it is written in cpu-lang on top of
`async fn`. Two rings are shared with the kernel: the program writes requests (SQEs) into one, the
kernel writes completions (CQEs) into the other. They are single-producer, single-consumer rings,
the protocol of `std.chan` from chapter 10.

- `uring_init(&r, 64)` sets up a ring; it returns false when the kernel, a seccomp filter or
  qemu-user refuses io_uring.
- `await uring_read(r, fd, buf, n, offset)` takes a slot (64 requests in flight at most), writes
  its request, then waits for its completion with `await until`. It returns what `read` would:
  the number of bytes, 0 at the end of the file, or a negative error.
- `uring_run(&r, &ts)` resumes each task in turn, then makes **one** `io_uring_enter` system call
  for all the requests of that round, waiting for at least one completion when requests are in
  flight and none is ready. `uring_enters` and `uring_requests` count the calls and the requests.

Here two readers share a file, reading every other 4 KiB chunk, and the test compares what they
read with plain `read` calls:

```cl
import std.sys
import std.task
import std.uring

// one reader: chunks id, id + k, id + 2k... of the file; bytes and byte sum in out[2 id], out[2 id + 1]
async fn reader(r: ptr<Ring>, fd: i32, buf: ptr<u8>, chunk: u64, k: u64, id: u64, out: ptr<u64>) {
    var mine: ptr<u8> = &buf[id * chunk]
    var off: u64 = id * chunk
    var got: i64 = 1
    while (got > 0) {
        got = await uring_read(r, fd, mine, chunk, off)   // the task sleeps until the kernel is done
        if (got > 0) {
            out[2 * id] += u64(got)
            for (var j: u64 = 0; j < u64(got); j += 1) {
                out[2 * id + 1] += u64(mine[j])
            }
        }
        off += k * chunk
    }
}

// the same file with plain read(): bytes and byte sum
fn plain(fd: i32, buf: ptr<u8>, chunk: u64, out: ptr<u64>) {
    var got: i64 = sys_read(fd, buf, chunk)
    while (got > 0) {
        out[0] += u64(got)
        for (var j: u64 = 0; j < u64(got); j += 1) {
            out[1] += u64(buf[j])
        }
        got = sys_read(fd, buf, chunk)
    }
}

test "two readers in flight read the same bytes as read()" {
    var buf: [u8; 8192]
    var out: [u64; 4]
    var ref: [u64; 2]
    for (var i: u64 = 0; i < 4; i += 1) {
        out[i] = 0
    }
    ref[0] = 0
    ref[1] = 0
    var fd: i64 = sys_openat(AT_FDCWD, "/proc/self/exe", O_RDONLY, 0)
    assert(fd >= 0)
    plain(i32(fd), &buf[0], 4096, &ref[0])
    var r: Ring
    if (uring_init(&r, 64)) {          // false when the kernel (or seccomp, or qemu-user) refuses
        var ts: Tasks
        task_init(&ts)
        var a: reader.frame = reader(&r, i32(fd), &buf[0], 4096, 2, 0, &out[0])
        var b: reader.frame = reader(&r, i32(fd), &buf[0], 4096, 2, 1, &out[0])
        assert(task_add(&ts, &a))
        assert(task_add(&ts, &b))
        var polls: u64 = uring_run(&r, &ts)       // the tasks, then one io_uring_enter per round
        assert(out[0] + out[2] == ref[0])
        assert(out[1] + out[3] == ref[1])
        assert(uring_enters(&r) <= uring_requests(&r))
        uring_close(&r)
    }
    var closed: i64 = sys_close(i32(fd))
}
```

The file is the test executable itself (`/proc/self/exe`), so the test needs no data file. Each
reader is an ordinary loop, written as if `uring_read` were a blocking call; the state machine
and the batching come from `async fn` and `uring_run`.

`examples/uring.cl` is the full program (`cpu-lang build`, then `./uring FILE CHUNK`). It reads a
64 MiB file with `read`, then with k io_uring readers. The README's measurement, with the file in
the page cache on ext4, on a P-core: with 4 KiB chunks, `read` takes 375 ns per chunk and 16 384
system calls; 8 io_uring readers take 376 ns per chunk with only 2 049 system calls. A single
request costs about 116 ns more than a `read` (the ring and the task resume); with 64 KiB chunks
the copy dominates and all versions cost the same.

## Summary

- `gen fn` + `yield`: `for (x in g(...))` fuses the generator into the loop (no frame, no call);
  `next(&g)` keeps a frame and returns an `Option<T>`.
- `impl Iterator<T> for S` and `while (var x = next(&it))` for hand-written state.
- `async fn` + `await until(cond)` / `await g(x)`, resumed by `poll(&t)`; frames nest, sizes are
  known, `@expect(frame_bytes <= N)` bounds them.
- `std.task` runs many async functions on one thread; `std.uring` feeds them with io_uring, one
  system call per round.

Next: [12. The standard library](12-standard-library.md)
