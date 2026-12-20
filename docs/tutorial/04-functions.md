# 4. Functions

A function call in cpu-lang works like a call in C on the same machine. Arguments go in
registers, the result comes back in `rax` or `xmm0`, and `call` and `ret` cost what they cost.
The difference is that you can see all of it: each argument move, each saved register and each
stack adjustment is printed in the assembly, next to the line that caused it.

This chapter covers parameters and results, several results, structs passed by value, copying
a function into its caller (`@inline`), checked tail calls, cold paths, function pointers,
modules and standalone programs.

## Parameters live in registers

A typed function takes its arguments in the System V order. Integers and pointers go in
`rdi, rsi, rdx, rcx, r8, r9`, floats in `xmm0` to `xmm7`. The two lists are counted
separately, as in C:

```cl
fn mix(n: u64, x: f64, p: ptr<f64>, y: f64) -> f64 {
    return p[n] * x + y
}

fn many(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64, h: u64) -> u64 {
    return a + h
}

fn call_many(x: u64) -> u64 {
    return many(1, 2, 3, 4, 5, 6, x, 40)
}

global V: [f64; 2] = [1.5, 4.0]

test "registers in System V order" {
    assert(mix(1, 2.0, V, 0.5) == 8.5)
    assert(call_many(7) == 41)
}
```

`cpu-lang check` prints where each parameter and variable lives:

```text
$ cpu-lang check regs.cl
✔ regs.cl: 3 fonction(s), 0 boucle(s)
  mix: n → rdi, x → xmm0, p → rsi, y → xmm1
  many: a → rdi, b → rsi, c → rdx, d → rcx, e → r8, f → r9, g → rax, h → r10
  call_many: x → rdi
```

`n` and `p` take the first two integer registers, `x` and `y` the first two float registers.
After the sixth integer, arguments go on the stack, and the assembly says so:

```asm
many:
    # 5: 'g' : argument passé par la pile (System V, au-delà du 6e entier)
    mov rax, qword ptr [rsp + 8]                 # 5: mov g, qword [rsp + 8]
    # 5: 'h' : argument passé par la pile (System V, au-delà du 6e entier)
    mov r10, qword ptr [rsp + 16]                # 5: mov h, qword [rsp + 16]
    # 6: return a + h
    mov rax, rdi                                 # 6: mov rax, a
    add rax, r10                                 # 6: add rax, h
    ret                                          # 6: ret
```

("argument passed on the stack, System V, after the 6th integer".) The caller reserves room
for them under its own frame:

```asm
call_many:
    sub rsp, 24                                  # 9: sub rsp, 24
    mov qword ptr [rsp], rdi                     # 10: mov qword [rsp], x
    mov qword ptr [rsp + 8], 40                  # 10: mov qword [rsp + 8], 40
    mov rdi, 1                                   # 10: mov x, 1
    ...
    call many                                    # 10: call many
```

`mix` shows the other half of the story: `p[n] * x + y` is one `vfmadd231sd` that reads
`p[n]` straight from memory. The result is computed in `xmm2` and then moved to `xmm0`, where
the caller expects it.

A few more rules are worth knowing:

- **The allocator knows what each callee writes.** A variable that lives across a call to a
  function of the same program only avoids the registers that function really writes. A call
  to an unknown function (libc, a function pointer) clobbers all caller-saved registers.
  Variables that must survive it then go to callee-saved registers (`push rbx` at entry) or to
  the stack.
- **Calls inside expressions are pulled out.** `x = h(g(a), b)` first computes `g(a)` into a
  temporary (`__c18_0` in the assembly), then `h(...)`, innermost first. A call writes
  registers, so the allocator has to see it as a statement of its own.
- **Register names are reserved.** A variable cannot be called `rax`, `sp` or `x0`. The
  compiler refuses: `'sp' est un nom de registre, choisis un autre nom de variable`. The low
  level of the language uses those names for the registers themselves.

## Results, and several of them

A single result comes back in `rax` (integers, pointers) or `xmm0` (floats). A function can
also return several values, the way System V returns a small struct: integers in `rax` then
`rdx`, floats in `xmm0` then `xmm1`.

```cl
fn divmod(a: u64, b: u64) -> (u64, u64) {
    return (a / b, a % b)
}

fn stats(a: slice<f64>) -> (f64, f64, u64) {
    var lo: f64 = a[0]
    var hi: f64 = a[0]
    for x in a {
        lo = min(lo, x)
        hi = max(hi, x)
    }
    return (lo, hi, a.len)
}

global XS: [f64; 4] = [3.0, -1.5, 8.0, 2.0]

test "two results in rax and rdx" {
    var (q: u64, r: u64) = divmod(17, 5)
    assert(q == 3)
    assert(r == 2)
    q, r = divmod(9, 4)
    assert(q == 2)
    assert(r == 1)
}

test "three results in xmm0, xmm1, rax" {
    var (lo: f64, hi: f64, n: u64) = stats(XS[..])
    assert(lo == -1.5)
    assert(hi == 8.0)
    assert(n == 4)
}
```

You receive the values with `var (q: u64, r: u64) = ...` or assign them to existing
variables with `q, r = ...`. Nothing goes through memory, and the assembly announces where
the results go:

```asm
divmod:
    # 6: __c6_0 = a / b
    mov rax, rdi                                 # 6: mov rax, a
    xor edx, edx                                 # 6: xor edx, edx
    div rsi                                      # 6: div b
    mov rcx, rax                                 # 6: mov __c6_0, rax
    ...
    # 6: return (__c6_0, __c6_1)  [résultats dans rax, rdx]
    mov rax, rcx                                 # 6: mov rax, __c6_0
    mov rdx, r8                                  # 6: mov rdx, __c6_1
    ret                                          # 6: ret
```

`stats` ends with `[résultats dans xmm0, xmm1, rax]` ("results in xmm0, xmm1, rax"). `lo` and
`hi` were in `xmm0` and `xmm1` during the whole loop, so only `a.len` has to move.

The limit is two results per register class. A third integer result is an error, because
System V would return it through a hidden pointer, which means a copy in memory. A function
with several results is not a value either: `divmod(a, b) + 1` is refused, and the message
suggests `q, r = divmod(a, b)`.

## Structs by value

A struct parameter is passed **by address**, whatever its size. A callee that only reads the
struct reads it where the caller keeps it. A callee that modifies it makes its own copy
first. A struct result is written directly where the caller wants it, through a hidden first
parameter (`ret_out`, the `sret` of System V):

```cl
struct Vec2 { x: f32, y: f32 }

fn dot(a: Vec2, b: Vec2) -> f32 {
    return a.x * b.x + a.y * b.y
}

fn scaled(v: Vec2, k: f32) -> Vec2 {
    v.x = v.x * k
    v.y = v.y * k
    return v
}

test "structs by value" {
    var a: Vec2
    a.x = 1.0
    a.y = 2.0
    var b: Vec2 = scaled(a, 3.0)
    assert(b.x == 3.0)
    assert(b.y == 6.0)
    assert(dot(a, b) == 15.0)
}
```

`dot` makes no copy at all. It reads the four floats from the caller's memory:

```asm
dot:
    # 4: return a[0].x * b[0].x + a[0].y * b[0].y
    vmovss xmm1, [rdi + 4]                       # 4: vmovss xmm1, [a + 4]
    vmovss xmm0, [rdi]                           # 4: vmovss xmm0, [a]
    vmulss xmm0, xmm0, [rsi]                     # 4: vmulss xmm0, xmm0, [b]
    vfmadd231ss xmm0, xmm1, [rsi + 4]            # 4: vfmadd231ss xmm0, xmm1, [b + 4]
    ret                                          # 4: ret
```

`scaled` changes `v`, so it copies it into its frame first. Then it writes the result into
the caller's `b` through `ret_out`, which arrives in `rdi`:

```asm
scaled:
    # 7: @copy v[0] = v_in[0]  [struct Vec2 : 8 o en 1 morceau(x), 8 o]
    mov rax, qword ptr [rsi]                     # 7: mov rax, qword [v_in]
    mov qword ptr [rsp - 8], rax                 # 7: mov qword [rsp - 8], rax
    ...
    # 10: @copy ret_out[0] = v[0]  [struct Vec2 : 8 o en 1 morceau(x), 8 o]
    mov rax, qword ptr [rsp - 8]                 # 10: mov rax, qword [rsp - 8]
    mov qword ptr [rdi], rax                     # 10: mov qword [ret_out], rax
```

Each copy is annotated with its size and the pieces it moves in ("8 bytes in 1 piece").
Up to 16 bytes, the copy happens silently. Above that, you must write it in the declaration,
or the compiler stops and tells you what it would cost:

```cl-error
struct Big { a: u64, b: u64, c: u64, d: u64 }

fn bumped(v: Big) -> u64 {
    v.a = v.a + 1
    return v.a + v.d
}
```

```text
erreur: bumped : v est modifié, donc recopié à l'entrée : struct Big, 32 octets,
1 load(s) et 1 store(s) (32 o). Écris `v: Big copy` pour l'accepter
```

("v is modified, so copied at entry: struct Big, 32 bytes, 1 load and 1 store. Write
`v: Big copy` to accept it.") With `copy` the function compiles, and the caller's struct is
left untouched:

```cl
struct Big { a: u64, b: u64, c: u64, d: u64 }

fn bumped(v: Big copy) -> u64 {
    v.a = v.a + 1
    return v.a + v.d
}

test "a copy that is written down" {
    var b: Big
    b.a = 1
    b.d = 10
    assert(bumped(b) == 12)
    assert(b.a == 1)
}
```

This is the language's own convention, not the System V one (which passes small structs in
registers). For that reason an `extern fn` cannot take a struct by value.

## `@inline`: copy a function into its callers

A call costs a `call`, a `ret`, and usually a few moves. In a hot loop that can be most of the
work. `@inline` before a function replaces each of its calls with a copy of its body. Nothing
is ever inlined without being asked, so the choice stays in the source.

```cl
@inline
fn clamp(x: u64, hi: u64) -> u64 {
    if (x > hi) {
        return hi
    }
    return x
}

fn total_clamped(a: ptr<u64>, n: u64) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    while (i < n) {
        t += clamp(a[i], 500)
        i += 1
    }
    return t
}

global DATA: [u64; 4] = [100, 900, 300, 700]

test "clamp is copied into the loop" {
    assert(total_clamped(DATA, 4) == 100 + 500 + 300 + 500)
}
```

The loop has no `call` left. The parameters of the copy became variables named after it
(`clamp.1.x`, `clamp.1.hi`), and `return hi` became an assignment:

```asm
.Ltotal_clamped_loop0:
    # 13: clamp.1.x = a[i]
    mov rdx, [rdi + rcx*8]                       # 13: mov clamp.1.x, [a + i*8]
    # 13: clamp.1.hi = 500
    mov r8, 500                                  # 13: mov clamp.1.hi, 500
    cmp rdx, r8                                  # 3: cmp clamp.1.x, clamp.1.hi
    jbe .Ltotal_clamped_else1                    # 3: jbe <si non (clamp.1.x > clamp.1.hi)>
    # 4: __c13_0 = clamp.1.hi
    mov rdx, r8                                  # 4: mov __c13_0, clamp.1.hi
    ...
    # 13: t += __c13_0
    add rax, rdx                                 # 13: add t, __c13_0
```

The line numbers in the comments point into `clamp` (3, 4) or into the loop (13). The
function itself stays in the program, for other files, for `&clamp`, and for tests.

You can also choose per call. `inline f(x)` copies that one call of any function, and
`noinline f(x)` keeps one call of an `@inline` function as a real call:

```cl
fn sq(x: u64) -> u64 {
    return x * x
}

fn sum_sq(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    @expect(calls_per_iter == 0)
    while (i < n) {
        s += inline sq(a[i])
        i += 1
    }
    return s
}

global A: [u64; 3] = [1, 2, 3]

test "inline at one call" {
    assert(sum_sq(A, 3) == 14)
}
```

The `@expect(calls_per_iter == 0)` before the loop is a contract that the simulator checks
(chapter 7 covers contracts). Without `inline`, `cpu-lang sim` reports the broken promise and
the extra cost on Golden Cove:

```text
│   cycles / itération    1.49
│   @expect ✘             calls_per_iter == 0   (obtenu 1.00)
```

With it:

```text
│   cycles / itération    1.00
│   @expect ✔             calls_per_iter == 0   (obtenu 0.00)
```

Recursion (even through other `@inline` functions) is refused, with the cycle in the
message. Measure before you keep the annotation: the README shows a case where the model
predicted a gain that the real core did not show.

## `return tail f(x)`: checked tail calls

`return tail f(x)` says that the call is the last thing the function does. The compiler
checks that claim and acts on it. A plain `return f(x)` stays an ordinary call.

```cl
fn sum_to(n: u64, acc: u64) -> u64 {
    @cold
    if (n == 0) {
        return acc
    }
    return tail sum_to(n - 1, acc + n)
}

fn gcd(a: u64, b: u64) -> u64 {
    if (b == 0) {
        return a
    }
    return tail gcd(b, a % b)
}

fn is_even(n: u64) -> bool {
    if (n == 0) {
        return 1
    }
    return tail is_odd(n - 1)
}

fn is_odd(n: u64) -> bool {
    if (n == 0) {
        return 0
    }
    return tail is_even(n - 1)
}

test "tail calls never grow the stack" {
    assert(sum_to(3000000, 0) == 4500001500000)
    assert(gcd(84, 36) == 12)
    assert(is_even(1000000))
    assert(is_odd(1000001))
}
```

**A tail call to the function itself becomes a loop.** Each `return tail` gives the
parameters their new values, all computed from the old ones, and jumps back to the start.
There is no `call`, no `ret`, and the stack does not grow, which is why
`sum_to(3000000, 0)` works:

```asm
sum_to:
.Lsum_to_loop0:
    cmp rdi, 0                                   # 3: cmp n, 0
    je .Lsum_to_cold0                            # 3: je <froid si (n == 0)>
.Lsum_to_endif0:
    # 6: acc = acc + n
    add rsi, rdi                                 # 6: add acc, n
    # 6: n = n - 1
    sub rdi, 1                                   # 6: sub n, 1
    jmp .Lsum_to_loop0                           # 1: jmp <début de boucle>
.Lsum_to_cold0:
    # 4: return acc
    mov rax, rsi                                 # 4: mov rax, acc
    ret                                          # 4: ret
```

Note the order: `acc = acc + n` comes first because it reads the old `n`. When the new values
form a cycle, as in `gcd(b, a % b)`, one of them goes through a temporary.

The function is now a loop, so the simulator measures it like one, and a contract written
before `fn` applies to that loop. With `@expect(cycles_per_iter <= 1.1)` and
`@data(n = 100000)` added above `sum_to`, `cpu-lang sim` prints:

```text
╭─ sum_to · boucle ligne 1 · Golden Cove (Intel Alder Lake P-core (Core 12e gé─╮
│   cycles / itération    1.00
│   @expect ✔             cycles_per_iter <= 1.1   (obtenu 1.00)
```

**A tail call to another function becomes a jump.** The arguments go in their registers, the
epilogue runs, and `jmp` replaces `call` + `ret`. `is_odd` then returns straight to our
caller:

```asm
is_even:
    cmp rdi, 0                                   # 17: cmp n, 0
    jne .Lis_even_endif0                         # 17: jne <si non (n == 0)>
    mov eax, 1                                   # 18: mov rax, 1
    ret                                          # 18: ret
.Lis_even_endif0:
    sub rdi, 1                                   # 20: sub n, 1
    # 20: return tail is_odd(n - 1)  [appel terminal : is_odd revient directement à notre appelant]
    jmp is_odd                                   # 20: jmp is_odd
```

The compiler refuses a `tail` it cannot honor. The callee must return the same type:

```cl-error
fn half(x: u64) -> u32 {
    return u32(x / 2)
}

fn f(x: u64) -> u64 {
    return tail half(x)
}
```

```text
erreur: half renvoie u32, la fonction renvoie u64
```

You also cannot pass the address of a local, because our frame is gone before the jump:

```cl-error
fn first(p: ptr<u64>) -> u64 {
    return p[0]
}

fn f(x: u64) -> u64 {
    var t: [u64; 4]
    t[0] = x
    return tail first(t)
}
```

```text
erreur: return tail first(...) : une adresse locale en argument (t) : notre cadre
disparaît avant le saut
```

("a local address as argument: our frame disappears before the jump.") Indirect calls and
more stack arguments than we received are refused as well. `tail` is only a keyword between
`return` and a name, so `var tail: u64` still works.

## Cold paths: `@cold`

`@cold` goes on an `if`, not on a function. It says that the `then` block is rare, and you
saw it in `sum_to` above. The compiler does three things with it:

- it moves the block after the end of the function (`.Lsum_to_cold0`), so the hot path runs
  straight through and the branch into the block is not taken;
- the variables used in the block weigh 64 times less when registers are handed out;
- a call inside the block does not reserve callee-saved registers. The block saves what the
  call would clobber, around that call only.

This is how you keep a slow path (an error, a refill, a resize) from costing anything on
the fast path. In a tail-recursive function it also keeps the loop small: in `sum_to`, the
only taken jump in each iteration is the `jmp` back. Chapter 3 shows `@cold` on ordinary
branches.

## Function pointers

`fn(u64, u64) -> u64` is the type of the address of a function: 8 bytes that you can keep in
a variable, a parameter or an array. `&f` takes the address of a function of the program, and
a variable of that type is called like a function:

```cl
fn add(a: u64, b: u64) -> u64 {
    return a + b
}

fn mul(a: u64, b: u64) -> u64 {
    return a * b
}

fn apply(f: fn(u64, u64) -> u64, x: u64, y: u64) -> u64 {
    return f(x, y)
}

global OPS: [fn(u64, u64) -> u64; 2]

fn run(n: u64) -> u64 {
    OPS[0] = &add
    OPS[1] = &mul
    var acc: u64 = 1
    var i: u64 = 0
    while (i < n) {
        var f: fn(u64, u64) -> u64 = OPS[i & 1]
        acc = f(acc, 3)
        i += 1
    }
    return acc
}

test "calling through a pointer" {
    assert(apply(&add, 2, 3) == 5)
    assert(apply(&mul, 2, 3) == 6)
    assert(run(4) == 45)
}
```

The cost of the indirection shows in the assembly. In `apply`, `f` arrives in `rdi`, which
the first argument needs. The address moves to `r11` first, in the same parallel copy as the
arguments:

```asm
apply:
    sub rsp, 8                                   # 9: sub rsp, 8
    mov r11, rdi                                 # 10: mov r11, f
    mov rdi, rsi                                 # 10: mov f, x
    mov rsi, rdx                                 # 10: mov x, y
    # 10: return f(x, y)  [appel indirect]
    call r11                                     # 10: call f
```

In `run`, the callee is unknown, so every caller-saved register is lost at the call. `acc`,
`i`, `n` and the address of `OPS` therefore move to callee-saved registers. Look at the
prologue:

```asm
run:
    # 15: rbx est callee-saved (ABI System V), pris par 'i': sauvegardé à l'entrée
    push rbx                                     # 15: push rbx
    # 15: rbp est callee-saved (ABI System V), pris par 'acc': sauvegardé à l'entrée
    push rbp                                     # 15: push rbp
    push r12                                     # 15: push r12
    push r13                                     # 15: push r13
```

With a direct call to `add`, the allocator would only have avoided the registers `add`
writes. A `call rcx` is also an indirect branch, which the predictor must guess. The
simulator follows the real target and models that prediction. Assigning `&add` to a
`fn(u64) -> u64` is an error, and so is `&puts`: a libc function would go through the GOT,
which the compiler does not handle.

## Modules: `import`

A module is a `.cl` file. `import geometry.area` loads `geometry/area.cl` next to the
importing file, or else the module of the same name in the standard library (`std.*`). Its
functions, structs and globals join the program under their own names, in a single namespace
as in C. Suppose this file is `geometry/area.cl`:

```
struct Rect { w: u64, h: u64 }

fn rect_area(r: ptr<Rect>) -> u64 {
    return r[0].w * r[0].h
}
```

and this one is `main.cl`, next to the `geometry` folder:

```
import geometry.area

test "a module of our own" {
    var r: Rect
    r.w = 3
    r.h = 4
    assert(rect_area(&r) == 12)
}
```

(These two blocks are not checked by the tutorial's tests, because each example there must be
a single file. They were run by hand.) A name defined twice is an error. A module reached by
two paths is merged once, and a circular import is reported. Each module is first checked on
its own, so an error is reported in its own file.

`import X as Y` keeps a module's names apart behind a prefix. This one uses the standard
library, so it compiles on its own:

```cl
import std.int as ints

fn spin(x: u64) -> u64 {
    return ints.rotl(u64, x, 4)
}

test "std.int under a prefix" {
    assert(spin(1) == 16)
    assert(ints.rotr(u64, 16, 4) == 1)
}
```

The functions become `ints.rotl`, `ints.rotr`, and the program may still define its own
`rotl`. (`rotl(u64, x, 4)` takes the type as its first argument. That is a generic function,
covered in chapter 9.) Only the imported functions that the file actually reaches are
compiled, so `import std.string` costs nothing if you never call it.

## Programs: `main`

With a `main`, `cpu-lang build` produces an executable. Without any `extern fn`, the program
does not link the libc at all. The compiler adds an entry point (`_start`, written in
cpu-lang) that calls `main` and passes its result to `exit_group`. `std.io` writes to the
terminal through system calls:

```cl
import std.io

fn sum(n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += i
        i += 1
    }
    return s
}

fn main() -> i32 {
    print("sum of 0..10 = ")
    print_u64(sum(10))
    return 0
}

test "sum" {
    assert(sum(10) == 45)
}
```

```text
$ cpu-lang build hello.cl -o hello
✔ hello (exécutable, sans libc : _start ajouté, @entry vers main)
$ ./hello
sum of 0..10 = 45
```

("executable, without libc: _start added, @entry to main.") `print_u64` writes the number
and a newline in one system call. The binary is static: 13896 bytes here. `main(argc: i32,
argv: ptr<ptr<u8>>)` receives the command line. A program that declares an
`extern fn puts(s: ptr<u8>) -> i32` is linked with the libc by `cc` instead, and the call goes
through the PLT (`call puts@PLT`). `build` also writes DWARF line and variable information,
so `gdb ./hello` and `break hello.cl:14` work on the `.cl` source.

`test` blocks are ignored by `build`, so a program can carry its tests in the same file.

Next: [5. Memory](05-memory.md)
