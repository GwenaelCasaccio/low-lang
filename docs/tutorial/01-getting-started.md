# 1. Getting started

This chapter installs the compiler, writes a first function, and runs it through each tool:
the annotated assembly, the tests, the cycle simulator, the step-by-step lowering, a
standalone program, and the second target, aarch64.

## What cpu-lang is for

On a modern x86-64 core you cannot *control* out-of-order execution, register renaming or the
branch predictor. They are not programmable. You can be *aware* of them, though. cpu-lang is
built for that:

> the code says what it does, the language shows what the CPU does with it

In practice this means:

- **No hidden optimizer.** Each expression becomes instructions through fixed rules. The
  assembly is printed next to your source, line by line, with the variable names.
- **A cycle simulator.** It models Intel Golden Cove (the P-core of Alder Lake), Gracemont
  (its E-core) and Arm Neoverse N2. It tells you how many cycles a loop costs per iteration,
  and *why*: ports, front-end, a dependency chain, memory, or branch mispredictions.
- **Cost contracts.** `@expect(cycles_per_iter <= 1.5)` is part of the program. The simulator
  checks it, so it can fail a CI build like a test does.

The language itself looks like a small C with explicit types. You can also drop down to raw
instructions and named registers when you want to, but this tutorial starts with the
high-level part.

## Install

The tools are pinned with [mise](https://mise.jdx.dev) (Python 3.14 and uv). From a clone of
the repository:

```sh
mise install      # Python + uv
mise run sync     # dependencies (uv sync)
```

The command is then `uv run cpu-lang ...` from the repository. In the rest of the tutorial
we write just `cpu-lang`. To build and run programs you also need GNU `as` and `ld`
(binutils). For the aarch64 target, `cpu-lang test` runs the program under qemu:

```sh
sudo apt install gcc-aarch64-linux-gnu qemu-user
```

The compiler's messages and reports are in French: the project started that way. The
excerpts below are real output, with a translation of the parts that matter.

## A first function

Save this as `sum.cl`:

```cl
// Sum of the first n elements of an array.
@data(n = 4096, a = uniform(0, 1000))
fn sum(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

global T: [u64; 4] = [1, 2, 3, 4]

test "sum of four" {
    assert(sum(T, 4) == 10)
    assert(sum(T, 0) == 0)
}
```

Here is what each part does:

- `fn sum(a: ptr<u64>, n: u64) -> u64` takes a pointer to `u64` elements and a count. The
  arguments arrive in registers, as the System V ABI says: `a` in `rdi`, `n` in `rsi`.
- `var s: u64 = 0` declares a typed variable. The register allocator picks a register for it.
- `a[i]` is element `i`. Because `a` is a `ptr<u64>`, it becomes the address `a + i*8`.
- `@data(...)` does not change the code. It tells the simulator what to run the function on:
  `n = 4096` and an array of random values between 0 and 1000.
- `global T` is an initialized array in the `.data` section.
- `test "..." { ... }` is a unit test. `assert` only exists inside test blocks.

## The annotated assembly: `cpu-lang asm`

```sh
cpu-lang asm sum.cl
```

```text
sum:
    # 4: s = 0
    xor eax, eax                                 # 4: xor s, s
    # 5: i = 0
    xor ecx, ecx                                 # 5: xor i, i
    cmp rcx, rsi                                 # 6: cmp i, n
    jae .Lsum_endif0                             # 6: jae <si non (i < n)>
    .p2align 4
.Lsum_loop0:
    # 7: s += a[i]
    add rax, [rdi + rcx*8]                       # 7: add s, [a + i*8]
    # 8: i += 1
    add rcx, 1                                   # 8: add i, 1
    cmp rcx, rsi                                 # 6: cmp i, n
    jb .Lsum_loop0                               # 6: jb <début de boucle>
.Lsum_endif0:
    # 10: return s
    ret                                          # 10: ret
```

Each source line appears as a comment (`# 7: s += a[i]`). Each instruction ends with the same
instruction written with *your* names (`add s, [a + i*8]`). This lets you read off the
allocation: `s` is in `rax`, `i` in `rcx`. A few things to notice:

- `var s: u64 = 0` became `xor eax, eax`, the zero idiom. The core handles it at register
  renaming, without using an execution port.
- `s += a[i]` folded the load into the `add`: one instruction, `add rax, [rdi + rcx*8]`.
- The `while` loop is tested once before entering (`jae` skips it when `n == 0`). After that,
  the loop has a single backward jump, `jb` (`<début de boucle>`, "start of loop"). Unsigned
  comparisons use `jb`/`jae`. You will see more of this in [chapter 3](03-control-flow.md).
- There is no hidden code. The loop is exactly those four instructions.

## Running the tests: `cpu-lang test`

```sh
cpu-lang test sum.cl
```

```text
✔ sum of four  (sum.cl:15)
1/1 tests réussis
```

The tests run **on the real machine**, not in an interpreter. Each `test` block is compiled to
a function, assembled with your code, and called by a small harness that is itself written in
cpu-lang. Each test runs in its own child process, so a crash only fails that test. A failing
`assert` reports its line.

## The simulator: `cpu-lang sim`

```sh
cpu-lang sim sum.cl -f sum
```

`-f sum` picks one function. The report has one panel per loop. Here is the top of it, on
Golden Cove (the default):

```text
╭─ sum · boucle ligne 6 · Golden Cove (Intel Alder Lake P-core (Core 12e gén.)) ──────────────╮
│   cycles / itération    1.00                                                                │
│   IPC                   4.00  (4 exécutées / itération)                                     │
│   uops / itération      3 fusionnés (renommage) · 3 exécutés (ports)                        │
│   borne ports           0.50  1 uops sur p0+p6                                              │
│   borne front-end       0.99  LSD: 3 uops rejoués depuis l'IDQ, 6 par cycle                 │
│   borne dépendances     1.00  chaîne portée par la boucle ◀ goulot                          │
│   borne mémoire         0.00  tout tient en L1                                              │
│   ...                                                                                       │
│   allocation            a → rdi, n → rsi, s → rax, i → rcx                                  │
```

How to read it:

- **cycles / itération** (cycles per iteration): 1.00.
- Four **bounds**, each a lower limit on the cycles per iteration: *ports* (execution units),
  *front-end* (fetching and decoding), *dépendances* (a value carried from one iteration to
  the next), *mémoire* (caches). The largest one is the **bottleneck** (`◀ goulot`). Here it
  is the dependency chain: each `add s, ...` must wait for the previous one, and an `add`
  takes 1 cycle.

Further down, the report gives advice and a cycle-by-cycle timeline:

```text
│ chaîne critique: add s, [a + i*8] (l.7)                                                     │
│ → La chaîne de dépendances (ligne 7) impose 1 c/itér. alors que ports et                    │
│ front-end permettraient 0.99: multiplie par ≈2 le nombre de chaînes                         │
│ indépendantes (accumulateurs).                                                              │
...
│           0123456789   instruction                                                          │
│  ──────────────────────────────────────────────────────                                     │
│   [0,0]   .DeeeeeeR.   add s, [a + i*8]                                                     │
│   [0,1]   .D------R.   add i, 1                                                             │
│   [0,2]   .De-----R.   cmp i, n + jb <début de boucle>                                      │
│   [1,0]   .DeeeeeeeR   add s, [a + i*8]                                                     │
```

The advice says: the chain on line 7 forces 1 cycle per iteration. Use about two independent
accumulators to go faster. In the timeline, `D` is renaming, `e` is execution and `R` is
retirement. The report also shows the pressure on each port, which level of the cache
serves each load, and how the code fits in the front-end. `-t 0` hides the timeline.

The same loop on the other two cores:

```sh
cpu-lang sim sum.cl -f sum --uarch gracemont
cpu-lang sim sum.cl -f sum --target aarch64
```

```text
╭─ sum · boucle ligne 6 · Gracemont (Intel Alder Lake E-core (Core 12e gén.)) ────────────────╮
│   cycles / itération    1.62                                                                │
│   ...                                                                                       │
│   borne front-end       1.00  décodeurs: 2 grappes × 3, un bloc par cycle (1 sauts          │
│                               pris/itér.) ◀ goulot                                          │
╭─ sum · boucle ligne 6 · Neoverse N2 (Arm Neoverse N2 (Azure Cobalt 100, runners arm64 de G─╮
│   cycles / itération    1.00                                                                │
│   ...                                                                                       │
│   borne front-end       1.00  5 uops fusionnés / 5 par cycle ◀ goulot                       │
```

The same source has a different bottleneck on each core. Gracemont has no uop cache, and its
decoders handle one block per cycle. On the N2, the loop needs 5 instructions (the load is a
separate instruction on Arm), and the front-end takes 5 per cycle.

[Chapter 7](07-seeing-the-cpu.md) covers the simulator in depth: `@data`, `@expect`
contracts, measuring on the real machine with `bench`.

## How the compiler got there: `cpu-lang expand`

`cpu-lang expand` shows a function at each step of compilation: the source, then *déplié*
(unfolded: `defer`, loops, `match`...), *réécrit* (rewritten: calls pulled out of conditions,
inlining...), *bas niveau* (cpu-lang instructions with your variable names), and finally the
assembly with registers.

```sh
cpu-lang expand sum.cl -f sum
```

```text
── déplié
@data(n = 4096, a = uniform(0, 1000))
fn sum(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    if (i < n) {
        do {
            s += a[i]
            i += 1
        } while (i < n)
    }
    return s
}
── réécrit
   identique à la couche précédente
── bas niveau
    // 4: s = 0
    xor s, s
    // 5: i = 0
    xor i, i
    cmp i, n
    jae <si non (i < n)>
.Lsum_loop0:
    // 7: s += a[i]
    add s, [a + i*8]
    ...
```

The *déplié* layer is plain cpu-lang: you can see that a `while` is an `if` around a
`do ... while`. A layer that did not change anything is reported as "identique à la couche
précédente" (same as the previous layer).

## A standalone program: `main`

A file with a `main` function builds into an executable. If the program declares no
`extern fn`, it is linked **without libc**: a static binary of a few KiB that talks to the
kernel through system calls. The standard library module `std.io` prints that way.

```cl
import std.io

fn sum_to(n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 1
    while (i <= n) {
        s += i
        i += 1
    }
    return s
}

fn main() -> i32 {
    print("hello, processor\n")
    print_u64(sum_to(100))
    return 0
}

test "sum_to" {
    assert(sum_to(100) == 5050)
}
```

```sh
cpu-lang build hello.cl -o hello && ./hello
```

```text
✔ hello (exécutable, sans libc : _start ajouté, @entry vers main)
hello, processor
5050
```

The build line says: an executable, without libc, with a `_start` entry point added that calls
`main`. `print` writes a string with a single `write` system call. `print_u64` writes a number
and a newline. Test blocks are ignored by `build`, so the same file can carry its tests.

When a program *does* declare an `extern fn` (`puts`, `malloc`...), `build` links it with the
C library through `cc`. `cpu-lang build` also emits DWARF line and variable information, so
`gdb ./hello` and `break hello.cl:14` work on the `.cl` source.

## A second target: aarch64

Every command takes `--target aarch64`. The selection of instructions is specific to each
target: it is not a translation of the x86 code.

```sh
cpu-lang asm sum.cl --target aarch64
```

```text
sum:
    mov x8, x0
    mov x7, xzr                                   // 4: var s: u64 = 0
    mov x6, xzr                                   // 5: var i: u64 = 0
    cmp x6, x1                                    // 6: i < n
    b.hs .Lsum_end2                               // 6: i < n
.Lsum_loop3:
    ldr x9, [x8, x6, lsl #3]                      // 7: s += a[i]
    add x7, x7, x9                                // 7: s += a[i]
    add x6, x6, #1                                // 8: i += 1
.Lsum_next4:
    cmp x6, x1                                    // 6: i < n
    b.lo .Lsum_loop3                              // 6: i < n
```

On Arm, `add` cannot read memory, so the load (`ldr`) is its own instruction. The arguments
arrive in `x0` and `x1` (AAPCS64), and `b.lo` is the unsigned "lower" branch, like `jb`.

`cpu-lang test sum.cl --target aarch64` runs the tests under qemu, and
`cpu-lang build hello.cl -o hello --target aarch64` builds a static aarch64 binary that
`qemu-aarch64 ./hello` runs.

## Summary

| command | what it does |
|---|---|
| `cpu-lang asm f.cl` | annotated assembly (Intel syntax, GNU as) |
| `cpu-lang test f.cl` | runs the `test` blocks on the machine |
| `cpu-lang sim f.cl -f fn` | simulates each loop, checks the `@expect` contracts |
| `cpu-lang expand f.cl -f fn` | each compilation layer, down to the assembly |
| `cpu-lang build f.cl -o prog` | an executable (with `main`) or an object file |
| `--target aarch64`, `--uarch gracemont` | the other target, the other x86 core |

Next: [2. Values and types](02-values-and-types.md)
