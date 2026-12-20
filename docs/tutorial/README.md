# Learning cpu-lang

A hands-on tutorial, in thirteen chapters, from your first function to threads, async code and the standard library.

cpu-lang is a small systems language for programmers who want to **see what the CPU does** with their code. Each function compiles to annotated assembly for x86-64 and aarch64. A cycle simulator (Golden Cove, Gracemont, Neoverse N2) says where the cycles go, and `@expect(...)` contracts make a cost part of the program. The compiler checks them; it never hides a decision from you.

Every example in these pages is a complete file. The test suite compiles each one (`tests/test_tutorial.py`) and runs its `test` blocks, so the examples stay true as the language changes. Copy one into a `.cl` file and try it:

```sh
cpu-lang test example.cl          # run its test blocks
cpu-lang asm example.cl           # the annotated assembly
cpu-lang sim example.cl -f name   # the simulator's report for one function
```

## Chapters

**Foundations**

1. [Getting started](01-getting-started.md): install, a first function, the assembly, tests, the simulator
2. [Values and types](02-values-and-types.md): integers, floats, constants, conversions, overflow, bits
3. [Control flow](03-control-flow.md): `if`, loops, `match`, `defer`, `select`, cold branches

**Building programs**

4. [Functions](04-functions.md): registers, several results, structs by value, `@inline`, tail calls, modules
5. [Memory](05-memory.md): pointers, arrays, structs, slices, the heap and arenas, borrows
6. [Types for safety](06-types-for-safety.md): enums, tagged unions, `Option`, `Result`, `?`, ranged and distinct types

**Performance you can see**

7. [Seeing the CPU](07-seeing-the-cpu.md): the simulator, `@data`, `@expect` contracts, `bench`, `advise`, `profile`
8. [Vectors](08-vectors.md): SIMD types, checked vectorization, masks, reductions, `std.vec`
9. [Compile time](09-compile-time.md): `comptime`, generics, interfaces, closures, schedules, `@opt`

**Going further**

10. [Concurrency](10-concurrency.md): atomics, locks, threads, channels, parallel loops, exploring schedules
11. [Generators and async](11-generators-and-async.md): `gen fn`, `yield`, `async fn`, `await`, io_uring
12. [The standard library](12-standard-library.md): a tour of `std.*`, written in cpu-lang without libc and measured against C
13. [The second stack](13-second-stack.md): run-time-sized buffers freed by a block, checked so that nothing outlives it

The complete reference, in French, is [docs/reference-fr.md](../reference-fr.md). These chapters are the guided path through it.
