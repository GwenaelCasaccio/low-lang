# 13. The second stack

A function often needs a buffer whose size it learns only at run time: a line to upper-case, a
temporary array for a sort, the result of a string operation. Chapter 5 gave two answers. The
heap is general but costs a search and a free. An arena is fast, but someone has to own it and
reset it.

`std.sstack` gives a third answer, borrowed from Ada's *secondary stack*. Every thread has a
second stack for data only. You take memory by moving its top; you give it back by putting the
top where it was. The call stack (`rsp`, the frames, the red zone) is never touched.

## A block that gives back what it took

```cl
import std.sstack

fn checksum(n: u64) -> u64 {
    var s: u64 = 0
    sstack {
        var a: ptr<u64> = sstack_alloc_or_exit(u64, n)    // n is known only at run time
        for (var i: u64 = 0; i < n; i += 1) {
            a[i] = i * i
        }
        for (var j: u64 = 0; j < n; j += 1) {
            s += a[j]
        }
    }                                                      // everything the block took is given back
    return s
}

test "a block gives back what it took" {
    var before: u64 = sstack_used()
    assert(checksum(1000) == 332833500)
    assert(sstack_used() == before)
}
```

`sstack { ... }` marks the top when it enters, and puts it back at **every** exit: the end of the
block, a `return`, a `break`. `cpu-lang expand` shows how: a mark, then a `defer`.

```text
sstack {                     ->   var sstack5.mark: u64 = sstack_mark()
    ...                           defer sstack_release(sstack5.mark)
}                                 ...
```

Inside the block, `sstack_alloc(T, n)` returns an `Option<ptr<T>>`, which is `None` when the
second stack is full. `sstack_alloc_or_exit(T, n)` stops the program instead, with a message;
use it in scripts and tests. It is the same rule as the heap: a failure is a value, and nothing
stops by itself unless you ask for it.

```cl
import std.sstack

fn first_or_zero(n: u64) -> u64 {
    sstack {
        var o: Option<ptr<u64>> = sstack_alloc(u64, n)
        if (o.tag == Option.None) {
            return 0                                       // full: this caller decides
        }
        var p: ptr<u64> = o.Some
        p[0] = 42
        return p[0]                                        // the block gives the memory back first
    }
    return 0
}

test "a full second stack is a None" {
    assert(first_or_zero(10) == 42)
    assert(first_or_zero(SSTACK_BYTES) == 0)               // 32 GiB of u64: more than the stack
}
```

## What it costs

Taking memory is a read of the top and of the end, a compare, and a write. Giving it back is one
`mov`. The slow path, reserving the stack at the thread's first allocation, is `@cold` and out
of the way. Here is the hot path of `checksum` (real output, trimmed; the comments are ours):

```asm
mov rdx, qword ptr fs:[0]           # the thread's block
lea rdx, [rdx + _ss@tpoff]          # its second stack: top, end, base
mov rcx, [rdx]                      # the block's mark
...
mov rsi, qword ptr fs:[0]
lea rsi, [rsi + _ss@tpoff]
mov r8, [rsi + 8]                   # the end
mov r10, [rsi]                      # the top
add r10, 8                          # rounded up to 8 bytes (align_of(u64))
sub r10, 1
and r10, -8
cmp r10, r8                         # not reserved yet (top = end = 0)?
jae .Lchecksum_cold2                # then reserve, out of line (once per thread)
mov r11, r8
sub r11, r10
cmp rdx, r11                        # room for n * 8 bytes?
ja .Lchecksum_cold2
```

`bench/sstack.cl` takes a buffer of 8 to 64 bytes, writes into it and gives it back, 4096 times.
It compares four ways, measured in cycles per request:

| | second stack | `std.arena` | `std.alloc` heap | `malloc` / `free` (C -O2) |
|---|---:|---:|---:|---:|
| Golden Cove | 10.0 | 15.4 | 17.5 | 20.3 |
| Gracemont | 13.8 | 23.1 | 25.5 | 30.8 |

The memory it reuses is hot: the next request writes the same cache lines, already in L1 and in
the TLB.

## Returning memory to the caller

A function may take memory and return it, **without** opening a block of its own. It says so in
its result type, `slice<T in sstack>` or `ptr<T in sstack>`. Its caller's block gives it back:

```cl
import std.sstack

// The text in upper case, taken from the second stack: the caller's block frees it
fn upper(t: slice<u8>) -> slice<u8 in sstack> {
    var p: ptr<u8> = sstack_alloc_or_exit(u8, t.len)
    for (var i: u64 = 0; i < t.len; i += 1) {
        var c: u8 = t[i]
        var low: u8 = c - 97                                   // 'a'..'z' become 0..25
        p[i] = select(low < 26, c - 32, c)
    }
    return slice(p, t.len)
}

test "the caller's block frees what upper took" {
    var before: u64 = sstack_used()
    sstack {
        var u: slice<u8> = upper("Hello, sstack!")
        assert(u.len == 14)
        assert(u[0] == 72)                                     // 'H'
        assert(u[1] == 69)                                     // 'E'
    }
    assert(sstack_used() == before)
}
```

## The rules: nothing outlives its block

What comes from the second stack must not outlive the block that frees it. The compiler checks
this. It costs nothing at run time: after the check, `in sstack` is erased and the code is that
of a plain `ptr<T>`. You never write the qualifier on a local variable; the compiler follows
where each value comes from. You only write it at a function's boundary.

It refuses five things. Storing in memory or in a global:

```cl-error
import std.sstack

global G: [ptr<u8>; 1]

fn keep() {
    sstack {
        var p: ptr<u8> = sstack_alloc_or_exit(u8, 8)
        G[0] = p                     // error: stored in memory, it would outlive its block
    }
}
```

Keeping it in a variable declared outside the block:

```cl-error
import std.sstack

fn later() -> u8 {
    var keep: ?ptr<u8> = 0
    sstack {
        var p: ptr<u8> = sstack_alloc_or_exit(u8, 8)
        keep = p                     // error: 'keep' outlives the block that frees p
    }
    return keep[0]
}
```

Returning it without saying so, or taking memory outside any block without saying so:

```cl-error
import std.sstack

fn leak(n: u64) -> slice<u8> {       // the result does not say `in sstack`
    var p: ptr<u8> = sstack_alloc_or_exit(u8, n)
    return slice(p, n)
}
```

Returning it from the block that frees it:

```cl-error
import std.sstack

fn gone(n: u64) -> slice<u8 in sstack> {
    sstack {
        var p: ptr<u8> = sstack_alloc_or_exit(u8, n)
        return slice(p, n)           // error: freed when the block exits
    }
    return slice(ptr<u8>(0), 0)
}
```

A function that returns a pointer may return one of its arguments (a sub-slice, for instance).
Its result therefore inherits where the arguments come from, and the rules follow it.

The compiler does not follow three things:
- an address turned into an integer (`u64(p)`) and back;
- what a called function does with its parameter (the same limit as local arrays);
- a function that calls `sstack_mark` and `sstack_release` itself: it manages its top by hand.

## One per thread, reserved lazily

The top, the end and the base live in one `tls var`, so each thread has its own second stack.
At its first allocation, a thread reserves 32 GiB of addresses with `mmap` and
`MAP_NORESERVE`. Only the pages you touch cost memory.

```cl
import std.sstack
import std.thread

fn fill(n: u64, out: ptr<u64>) {
    sstack {
        var a: ptr<u64> = sstack_alloc_or_exit(u64, n)
        for (var i: u64 = 0; i < n; i += 1) {
            a[i] = i
        }
        out[0] = a[n - 1]
        out[1] = u64(a)                                   // where this thread's buffer was
    }
}

test "each thread has its own second stack" {
    var r: [u64; 4]
    scope {
        spawn(stack = 16384) fill(1000, &r[0])
        spawn(stack = 16384) fill(2000, &r[2])
    }
    assert(r[0] == 999)
    assert(r[2] == 1999)
    assert(r[1] != r[3])                                  // two reservations
}
```

The kernel may refuse the reservation under strict overcommit (`vm.overcommit_memory = 2`,
where `MAP_NORESERVE` does not count) or a low `RLIMIT_AS`. Then `sstack_alloc` returns `None`,
and `sstack_alloc_or_exit` names the cause on stderr.

## The guard, and giving pages back

After the end of the reservation come 64 KiB in `PROT_NONE`. A write past the end, with a wrong
index for instance, falls into the guard (`SIGSEGV`) instead of into someone else's memory.

After a peak, the pages stay resident. `sstack_trim(keep)` gives back to the kernel
(`madvise(MADV_DONTNEED)`) the pages beyond the top plus `keep` bytes, and the RSS goes down. The
program writes its own threshold; nothing is given back on its own.

```cl
import std.sstack

test "after a peak, trim gives the pages back" {
    sstack {
        var p: ptr<u8> = sstack_alloc_or_exit(u8, 4194304)    // 4 MiB
        for (var i: u64 = 0; i < 4194304; i += 4096) {
            p[i] = 1                                           // touch every page
        }
        sstack_release(u64(p))                                 // the peak is over
        assert(sstack_trim(65536))                             // keep 64 KiB beyond the top
        assert(p[0] == 1)                                      // kept
        assert(p[4194304 - 4096] == 0)                         // given back: it reads as zero
    }
}
```

## When the call stack is enough: `on stack @max(N)`

A buffer used only inside one function, with a known upper bound, can live on the call stack
itself:

```cl
fn sum(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn squares(n: u64) -> u64 {
    var sq: [u64; n] on stack @max(256)     // n elements, taken at run time
    for (var i: u64 = 0; i < n; i += 1) {
        sq[i] = i * i
    }
    return sum(sq, n)                       // given back at the return
}

test "squares on the stack" {
    assert(squares(10) == 285)
}
```

`sq` is a `ptr<u64>`. The function checks `n <= 256` (more goes to the trap), moves `rsp` down
by `n * 8` bytes, aligns it on 64, and gives everything back at its return. That is a few
instructions and no call. Since `rsp` moves, the function keeps `rbp` as its frame pointer on
x86-64 (and has no red zone any more); `cpu-lang check` says so:

```text
  squares: rbp pris par le cadre dynamique (tableaux sur la pile, 2111 o au plus ; pas de zone rouge)
```

The bound makes the worst case known: the stack analysis of `spawn(stack = ...)` counts it. Such
an array cannot be declared in an `@inline`, `gen` or `async` function. Use the second stack when
the buffer must outlive the function or has no bound.

Nor can it be declared inside a loop on its own: nothing is given back before the return, so
each pass would take more. A `stack { }` block fixes that. It keeps the stack pointer at its
entry (one `mov`) and puts it back at each exit (one `mov`), including `break`, `continue` and
`return`:

```cl
fn total(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn churn(rounds: u64) -> u64 {
    var acc: u64 = 0
    for (var r: u64 = 0; r < rounds; r += 1) {
        stack {
            var n: u64 = (r & 63) + 1
            var buf: [u64; n] on stack @max(64)   // given back at the end of each pass
            for (var i: u64 = 0; i < n; i += 1) {
                buf[i] = i
            }
            acc += total(buf, n)
        }
    }
    return acc
}

test "a million passes, a bounded stack" {
    assert(churn(1000000) > 0)
}
```

A million passes of up to 575 bytes each would need hundreds of MiB without the block; with it,
the stack never holds more than one pass.

### Past the end of the stack: the guard, or probes

Nothing is mapped for 1 MiB under a stack: Linux keeps that gap under the main thread's stack,
and `std.thread` reserves as much under the stacks it makes. A function whose arrays take less
than that, bounds added, moves the stack pointer without any check. Past the end of the stack it
lands in the guard, and the next access stops the program with SIGSEGV instead of overwriting
whatever lies below.

A bigger `@max` could jump over the guard, so those arrays are probed first: one write per 4096
byte page, from the top down, before the stack pointer moves. The first page past the end is in
the guard, and the program stops there the same way (`examples/stack_probe.cl`).

```cl
fn big(n: u64) -> u64 {
    var buf: [u64; n] on stack @max(262144)   // 2 MiB at most: probed
    buf[0] = n
    return buf[0]
}
```

The rule is fixed and written for each array in the report. A probe costs about 12 cycles per
page measured on Golden Cove and Gracemont: 2 MiB take about 6000 cycles. That is cheap next to
filling the buffer, and nothing at all under 1 MiB.

## Summary

| You want | Write |
|---|---|
| a bounded buffer for one function, on the call stack | `var buf: [T; n] on stack @max(N)` |
| the same inside a loop, given back at each pass | `stack { var buf: [T; n] on stack @max(N) ... }` |
| a run-time-sized buffer, freed at the end of a block | `sstack { var p = sstack_alloc_or_exit(T, n) ... }` |
| to handle a full stack yourself | `sstack_alloc(T, n)` → `Option<ptr<T>>` |
| to return memory to the caller | `-> slice<T in sstack>`, called inside the caller's block |
| to give pages back after a peak | `sstack_trim(keep)` |

That is the end of the tutorial. The complete reference, in French, is
[docs/reference-fr.md](../reference-fr.md). The standard library's own `test` blocks, in
`src/cpu_lang/lib/std/`, are the best examples to read next.
