# 7. Seeing the CPU

So far the compiler has been a translator: you write a function, it shows you the assembly. This chapter is about the other half of cpu-lang: tools that tell you **what the processor will do** with that assembly, and contracts that make a cost part of the program.

There are three questions you can ask:

- **What should this cost?** `cpu-lang sim` runs your loops on a model of the core (Golden Cove, Gracemont, Neoverse N2) and says where the cycles go.
- **What does it cost on my machine?** `cpu-lang bench` measures it on the real CPU, and `cpu-lang profile` measures a whole program.
- **How could it cost less?** `cpu-lang advise` proposes rewrites of your source, each one simulated and tested.

A note before we start: the tools print their reports in French (the project's working language). The excerpts below are real output, trimmed; the words you need are translated next to them.

## The simulator's report

Here are two ways to add up an array of floats. The first is the loop you would write in C. The second uses `sum`, a reduction that the compiler expands into a vector loop (chapter 8 covers it in depth):

```cl
@data(n = 4096)
fn total(a: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0.0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

@data(n = 4096)
fn total4(a: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0.0
    s = sum(i in 0..n, unroll = 4) a[i]
    return s
}

test "both add the same numbers" {
    var a: [f32; 100]
    for (var i: u64 = 0; i < 100; i += 1) {
        a[i] = 0.5
    }
    assert(total(&a[0], 100) == 50.0)
    assert(total4(&a[0], 100) == 50.0)
}
```

`@data(n = 4096)` tells the simulator what inputs to imagine (more on it below). Now ask for the report:

```sh
cpu-lang sim total.cl -f total -t 0     # -t 0: no timeline
```

```text
╭─ total · boucle ligne 5 · Golden Cove (Intel Alder Lake P-core (Core 12e gén.)) ─────────╮
│   cycles / itération    2.00                                                             │
│   IPC                   2.00  (4 exécutées / itération)                                  │
│   uops / itération      4 fusionnés (renommage) · 3 exécutés (ports)                     │
│   borne ports           0.50  1 uops sur p1+p5                                           │
│   borne front-end       0.99  LSD: 4 uops rejoués depuis l'IDQ, 6 par cycle              │
│   borne dépendances     2.00  chaîne portée par la boucle ◀ goulot                       │
│   borne mémoire         0.00  tout tient en L1                                           │
│   ...                                                                                    │
│   vectorisation         aucune opération vectorielle · 0 op. vectorielle(s),             │
│                         1 flottante(s) scalaire(s) / itér.                               │
│   allocation            a → rdi, n → rsi, s → xmm0, i → rax                              │
│   ...                                                                                    │
│ chaîne critique: vaddss s, s, [a + i*4] (l.6)                                            │
│ → La chaîne de dépendances (ligne 6) impose 2 c/itér. alors que ports et front-end       │
│ permettraient 0.99: multiplie par ≈3 le nombre de chaînes indépendantes (accumulateurs). │
```

Read it from the top:

- **cycles / itération**: 2.00 cycles per turn of the loop (`boucle ligne 5` is the loop on line 5).
- **The bounds** (`borne`). Each one is a limit that the loop cannot beat. `ports`: the execution units. `front-end`: fetching and renaming instructions (here the loop is replayed from the LSD, the loop buffer). `dépendances`: the chain of values carried from one turn to the next. `mémoire`: the caches.
- **◀ goulot** marks the bottleneck, the bound that sets the speed. Here it is the dependency chain: each `vaddss` must wait for the previous one to finish, because they all add into `s`.
- **chaîne critique** names the instruction on that chain. The line starting with `→` is advice: use about 3 independent accumulators.

Below that, the full report has a table of port pressure per instruction, the cache level that serves each load, and a timeline of the first iterations (`-t 2`, the default).

`total4` follows the advice. `sum(..., unroll = 4)` keeps four vector accumulators of 8 floats each, so one turn handles 32 elements:

```text
╭─ total4 · boucle ligne 15 (sum, principale) · Golden Cove (Intel Alder Lake P-core ...) ─╮
│   cycles / itération    2.00                                                             │
│   borne ports           2.00  4 uops sur p1+p5 ◀ goulot                                  │
│   ...                                                                                    │
│   vectorisation         256 bits · 4 op. vectorielle(s), 0 flottante(s) scalaire(s)      │
```

Still 2 cycles per turn, but now for 32 floats instead of one: 0.06 cycle per element, 32 times faster. The bottleneck moved from the dependency chain to the ports, which is where you want it. `sum` generates two loops, the main one (`principale`) and the rest (`reste`) for the last elements; the report shows each one.

### One loop, several cores

The same loop costs something different on each core. `--uarch all` simulates every loop on every model of the target:

```sh
cpu-lang sim total.cl --uarch all
```

| loop | Golden Cove (P-core) | Gracemont (E-core) |
|---|---|---|
| `total` | 2.00, dependencies | 3.00, dependencies |
| `total4`, main loop | 2.00, ports (p1+p5) | 4.00, ports (load ports ld0+ld1) |

Gracemont adds floats with a latency of 3 cycles instead of 2, and has two load ports instead of three. With `--target aarch64` the same file runs on the Neoverse N2 model, where vectors are 128 bits wide (see [the last section](#a-second-target-aarch64)).

## `@data`: describing the inputs

The simulator does not guess. It runs your loop through an interpreter that computes the real addresses and the real branch outcomes, so it needs to know the inputs. `@data(...)` before `fn` gives them:

- a value for a scalar parameter: `n = 4096`, `x = 3000`;
- the content of the array a pointer points to: `uniform(0, 255)` (random values), `sorted(0, 255)`, `ramp(0, 1)` (0, 1, 2, ...), `const(7)`.

Sizes drive the cache model. `--data` overrides them from the command line, without editing the file:

```sh
cpu-lang sim total.cl -f total4 --data n=16000000
```

```text
│   cycles / itération    18.29  limité par la bande passante mémoire (pipeline seul: 2.00) │
│   borne ports           2.00  4 uops sur p1+p5                                            │
│   borne mémoire         18.29  128 o/itér. DRAM→L3 à 7 o/cycle ◀ goulot                   │
│   ...                                                                                     │
│ mémoire: n=16000000 · empreinte 18.3 Mo · 150000 itérations · cache froid · prefetch actif │
```

With 16 million floats (64 MB) the data no longer fits in any cache. Each turn needs 128 bytes from DRAM (`o` is French for bytes), the memory bound becomes the bottleneck, and the loop is 9 times slower than its pipeline alone would allow.

### Branches depend on data

Contents matter most for branches. Here is the classic "sorted versus random" experiment, three times the same count with different data or code:

```cl
@data(n = 4096, a = uniform(0, 255))
fn big_random(a: ptr<u8>, n: u64) -> u64 {
    var c: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        if (a[i] >= 128) {
            c += 1
        }
    }
    return c
}

@data(n = 4096, a = sorted(0, 255))
fn big_sorted(a: ptr<u8>, n: u64) -> u64 {
    var c: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        if (a[i] >= 128) {
            c += 1
        }
    }
    return c
}

@data(n = 4096, a = uniform(0, 255))
fn big_select(a: ptr<u8>, n: u64) -> u64 {
    var c: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        c += select(a[i] >= 128, 1, 0)
    }
    return c
}

test "same count" {
    var a: [u8; 256]
    for (var i: u64 = 0; i < 256; i += 1) {
        a[i] = u8(i)
    }
    assert(big_random(&a[0], 256) == 128)
    assert(big_sorted(&a[0], 256) == 128)
    assert(big_select(&a[0], 256) == 128)
}
```

On random bytes the branch predictor (a model of the TAGE family, like the real cores) is wrong half the time:

```text
╭─ big_random · boucle ligne 4 · Golden Cove (Intel Alder Lake P-core (Core 12e gén.)) ────╮
│   cycles / itération    17.84                                                            │
│   ...                                                                                    │
│   borne branchements    10.08  0.50 mauvaise(s) prédiction(s)/itér. × ~20 cycles ◀ goulot│
│   ...                                                                                    │
│                                branchements (prédicteur tage)                            │
│   ligne   branchement                 issues    condition vraie   mal prédit   coût c/itér.│
│       5   jb <si non (a[i] >= 128)>   données               50%        50.4%          10.08│
│       4   jb <début de boucle>        boucle               100%         0.0%           0.00│
```

The branch table lists every branch: how often its condition is true (`condition vraie`), how often it is mispredicted (`mal prédit`), and what that costs per turn. The same loop on sorted bytes costs 1.14 cycles per turn, and `big_select` 1.40 on random bytes: `select` is always a `cmp` and a `cmov`, never a jump, so there is nothing to mispredict.

## `@expect`: costs as contracts

Reading a report is good. Writing down what you expect, and having the tools check it, is better. `@expect(...)` is a contract on the cost of the loop that follows it:

```cl
@data(n = 4096)
fn total4(a: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0.0
    @expect(vector_bits == 256)
    @expect(golden_cove: cycles_per_element <= 0.07)
    @expect(gracemont: cycles_per_element <= 0.13)
    @expect(golden_cove: bottleneck == ports)
    s = sum(i in 0..n, unroll = 4) a[i]
    return s
}

@data(n = 4096, a = sorted(0, 255))
fn big_sorted(a: ptr<u8>, n: u64) -> u64 {
    var c: u64 = 0
    @expect(mispredicts_per_iter <= 0.01)
    for (var i: u64 = 0; i < n; i += 1) {
        @branch(mispredict_rate <= 0.02)
        if (a[i] >= 128) {
            c += 1
        }
    }
    return c
}

test "the functions still compute" {
    var a: [f32; 64]
    var b: [u8; 64]
    for (var i: u64 = 0; i < 64; i += 1) {
        a[i] = 1.0
        b[i] = u8(i * 4)
    }
    assert(total4(&a[0], 64) == 64.0)
    assert(big_sorted(&b[0], 64) == 32)
}
```

- A contract without a prefix holds on every core; `golden_cove:`, `gracemont:` or `neoverse_n2:` aims it at one. The same code really can be limited by the front-end on one core and by the ports on another.
- `cycles_per_iter`, `cycles_per_element` (for generated loops, which know how many elements a turn handles), `uops_per_iter`, `mispredicts_per_iter`, `spills_per_iter`, `l1_misses_per_iter`, `vector_bits`, `footprint_kib`... The README lists them all.
- `bottleneck == ports` checks the *reason* for the cost. The names are those of the report: `ports`, `frontend`, `dependances`, `memoire`, `branchements`.
- `@branch(...)` in front of an `if` puts a contract on that one branch (`mispredict_rate`, `true_rate`). It can also *declare* a profile when the data cannot decide: `@branch(taken = 30%)`.

`cpu-lang sim` checks every contract and prints a line for each:

```text
│   @expect ✔             vector_bits == 256   (obtenu 256.00)                       │
│   @expect ✔             golden_cove: cycles_per_element <= 0.07   (obtenu 0.06)    │
│   @expect ✔             golden_cove: bottleneck == ports   (obtenu ports)          │
```

(`obtenu`: what the simulation got.) Change `sorted` to `uniform` in `big_sorted`'s `@data`, and the contracts fail:

```text
│   @expect ✘             mispredicts_per_iter <= 0.01   (obtenu 0.50)               │
│   @expect ✘             mispredict_rate <= 0.02   (obtenu 0.50)                    │
```

`sim` then exits with code 1, so performance contracts can run in CI like tests. `cpu-lang test` does not simulate: run `sim --uarch all` to check every contract on its own core.

### What a loop carries

The out-of-order core runs ahead on everything that does not depend on the previous turn. Only the values a turn passes to the next one slow it down. `@carries` names them, and `carried(x)` bounds the latency of the chain through `x`:

```cl
@data(n = 4096)
fn total(a: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0.0
    var i: u64 = 0
    @carries(i, s)
    @expect(bottleneck == dependances)
    @expect(golden_cove: carried(s) <= 2)
    @expect(spills_per_iter == 0)
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}
```

If a later edit adds a value carried from turn to turn (say `t = t * 1.0001` inside the loop), `@carries` fails and names what is really carried: `carries(i, s) (obtenu i, s, t)`.

## `@same_as`: high level at the cost of low level

cpu-lang has two layers. The low layer is register-by-register code (`a: rdi`, `add s, [a + i*8]`), the high layer is what you have used so far. A high-level construct is admitted only if it costs exactly what the hand-written version costs. `@same_as(ref)` writes that promise in the source:

```cl
// written by hand, register by register
fn total_asm(a: rdi, n: rsi) -> u64 {
    var i: rcx
    var s: rax
    xor i, i
    xor s, s
    do {
        add s, [a + i*8]
        add i, 1
    } while (i < n)
    return s
}

@data(n = 4096)
@same_as(total_asm)
fn total(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    do {
        s += a[i]
        i += 1
    } while (i < n)
    return s
}

test "same result" {
    var a: [u64; 10]
    for (var i: u64 = 0; i < 10; i += 1) {
        a[i] = i
    }
    assert(total(&a[0], 10) == 45)
}
```

`sim` simulates each loop of the function against the same loop of its reference, on the same `@data`, and fails if they differ by more than 1%:

```text
                         @same_as : même coût que la référence

  fonction   référence   cœur          coût                  cycles   réf.   écart
 ──────────────────────────────────────────────────────────────────────────────────────
  total      total_asm   Golden Cove   boucle 1 (ligne 19)     1.00   1.00   +0.0%   ✔
  total      total_asm   Gracemont     boucle 1 (ligne 19)     1.62   1.62   +0.0%   ✔
```

`bench --method tsc` measures both on the real CPU and compares the whole calls, within 5%.

## `bench`: measuring on the real CPU

A model can be wrong. `cpu-lang bench` compiles the file with a small harness, calls each function with its `@data`, and measures with the processor's performance counters (or the TSC when counters are not allowed):

```sh
cpu-lang bench total.cl -u gracemont --cpu 13 -d n=65536
```

```text
                                    simulé vs mesuré (cycles / itération)

  fonction   simulé   mesuré   écart   IPC sim / mes.   itérations   miss branch. / appel   miss L1D / itér.
 ────────────────────────────────────────────────────────────────────────────────────────────────────────────
  total        3.00     3.00     -0%      1.33 / 1.33         3072                   1.00                n/d
 ...
  fonction   cœur                 simulé   mesuré   écart   itérations   simulées    horloge      appel
 ───────────────────────────────────────────────────────────────────────────────────────────────────────
  total4     Gracemont (CPU 13)     4.00     5.84    -31%         2048       2048   1.78 GHz   11 951 c
```

`simulé` is the model, `mesuré` the measurement. For `total` they agree exactly. For `total4`, `-d n=65536` makes the array 256 KiB, bigger than Gracemont's L1; the measured loop waits on the L2 more than the simulated one does, and the `écart` column says so. That is the point of `bench`: it keeps the model honest.

Pin the measurement with `--cpu` (or `taskset`): on a hybrid Alder Lake, P-cores and E-cores give very different numbers, and a busy sibling hyperthread can double them.

### Against C: `--against` and `vs_c`

For library code, the useful question is often "is it as fast as C?". A module can have its C equivalent next to it (`lib/std/ref/reduce.c` for `reduce.cl`, same function names). `bench --against` measures both with the same harness, on the same data, on the same core, against `gcc -O2 -march=native` and against `gcc -O3 -ffast-math`, and divides by the better of the two:

```sh
cpu-lang bench src/cpu_lang/lib/std/reduce.cl --against -f sum_f32 -d n=65536 -u gracemont --cpu 13
```

```text
                                contre C : cycles par appel

  fonction   cœur        cpu-lang     C -O2   C -O3 -ffast-math   rapport   contrat
 ──────────────────────────────────────────────────────────────────────────────────────────
  sum_f32    Gracemont     11,463   195,579              24,454      0.47   vs_c <= 0.75 ✔
```

The ratio (`rapport`) is a contract too: `sum_f32` carries `@expect(gracemont: vs_c <= 0.75)` in the standard library, and `bench --against` exits with code 1 if it does not hold. A ratio travels from one machine to another better than a cycle count. Before timing anything, both sides are called and their results compared, so a fast but wrong version is not measured.

## `advise`: proposed rewrites

An optimizing compiler rewrites your code silently. cpu-lang does not; instead, `cpu-lang advise` proposes the rewrites as diffs of your source, each one simulated, then checked by running the file's tests and comparing every function on its `@data` before and after:

```cl
@data(n = 4096, a = uniform(0, 255))
fn scaled_sum(a: ptr<u64>, n: u64, scale: u64, bias: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i] * (scale * bias + 1)
        i += 1
    }
    return s
}

@data(n = 4096, a = uniform(0, 255))
fn big(a: ptr<u64>, n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (a[i] > 127) {
            c += 1
        }
        i += 1
    }
    return c
}

test "values" {
    var a: [u64; 8]
    for (var i: u64 = 0; i < 8; i += 1) {
        a[i] = i * 40
    }
    assert(scaled_sum(&a[0], 8, 2, 3) == 1120 * 7)
    assert(big(&a[0], 8) == 4)
}
```

```sh
cpu-lang advise advise.cl -u gracemont
```

```text
  n°   réécriture                                       boucle              c/itér.   gain   vérifiée                         niveau
 ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
   1   la boucle ligne 16 est un count : count(x in     big:16         10.83 → 0.63   +94%   ✔ 1 test(s), 2 fonction(s) ...   sûre
       xs0 if x > 127), 4 éléments par tour
   2   @opt(if_convert) au-dessus de la boucle ligne    big:16         10.83 → 3.00   +72%   ✔ ...                            sûre
       16 : sans branchement : if (a[i] > 127) ligne 18
   3   déroulage ×2 de la boucle ligne 5, 1 somme(s)    scaled_sum:5    1.94 → 1.59   +18%   ✔ ...                            sûre
       en 2 parties
   4   sortir scale * bias + 1 de la boucle ligne 5     scaled_sum:5    1.94 → 1.73   +11%   ✔ ...                            sûre
       (calculé une fois, avant)
   ...

1. la boucle ligne 16 est un count : count(x in xs0 if x > 127), 4 éléments par tour
@@ -15,8 +15,6 @@
     var i: u64 = 0
-    while (i < n) {
-        if (a[i] > 127) {
-            c += 1
-        }
-        i += 1
-    }
+    var xs0: slice<u64> = slice(a, n)
+    var count0: u64 = 0
+    count0 = count(x in xs0 if x > 127)
+    c += count0
     return c
```

Each line gives the rewrite, the loop, the simulated cycles before and after, how it was verified, and a level: `sûre` (safe: tests and every `@data` result identical byte for byte) or `hypothèse` (it relies on an assumption, for example that two arrays do not overlap, or a float sum in a different order). The first proposal here recognizes a vectorizable `count`; the fourth moves an invariant out of the loop. Nothing changes until you choose: `cpu-lang advise advise.cl --apply 4`.

## `profile`: the real program, loop by loop

`bench` measures one function on its `@data`. `cpu-lang profile` runs a whole program with its real inputs under `perf record`, and brings what it measures back to the loops of the source: cycles, IPC, cycles per iteration (it counts the iterations by sampling the loop's backward jumps), and the simulator's opinion of the same loop next to it. Arguments after the file go to the program's `main`; without a `main`, `-f f` calls `f` on its `@data` for about a billion cycles:

```sh
cpu-lang profile advise.cl -f big -u gracemont
```

```text
Gracemont (CPU 10) : 4028 M cycles mesurés, IPC 1.36, 442 échantillons, 1.84 s
10% hors du programme (libc, chargeur, harnais) ; les parts ci-dessous sont celles de son code

  part   boucle   lignes chaudes                  IPC   c/itér. simulé   c/itér. mesuré*   goulot simulé
 ──────────────────────────────────────────────────────────────────────────────────────────────────────────
  100%   big:16   17 (30%), 18 (28%), 20 (27%)   1.42             3.71        3.98 (+7%)   front-end (...)
```

Here the same 4096 random bytes are read again and again, so the branch predictor ends up learning them: 3.98 cycles measured, against 10.83 in the `sim` report, which sees each byte only once. `profile` simulates hot loops on the inputs it captured from the running program (with gdb), and its "simulated" column (3.71) is close to the measurement. This is what profiles are for: they show what the real program does with real data. `profile` needs Linux `perf` and runs on x86-64.

## `pgo`: weights from a profile

When registers run out, the allocator keeps the most used variables in registers. Without a profile, it can only guess "most used" from loop depth. `cpu-lang pgo` builds the program with a counter on every block, runs it with the arguments you give, and writes the counts next to the source:

```sh
cpu-lang pgo prog.cl ARGS...
```

```text
✔ pg/prog.profile (x86_64)
```

Later compilations read `prog.profile` on their own: variables are weighted by how often their blocks really run, rarely taken blocks are moved out of the hot path (as if marked `@cold`), the arms of a `match` are tested most frequent first, and the simulator uses the measured branch rates where its data cannot decide. Each function's profile carries a hash of its body: if you edit the source, the build stops and asks you to redo the profile. A profile is never applied to code it did not measure.

## Variants: one function per ISA or per core

Sometimes the best code differs between machines. A definition followed by `for` is compiled only for that instruction set or core; the one without `for` serves everywhere else:

```cl
// one instruction on x86-64
fn ones(x: u64) -> u64 for x86_64 {
    var r: u64
    popcnt r, x
    return r
}

// elsewhere: Kernighan's loop, one turn per bit set
fn ones(x: u64) -> u64 {
    var r: u64 = 0
    while (x != 0) {
        x = x & (x - 1)
        r += 1
    }
    return r
}

@data(n = 4096)
fn dot(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    comptime U = 1
    var s: f32 = 0.0
    s = sum(i in 0..n, unroll = U) a[i] * b[i]
    return s
}

// the same computation, tuned for each core
@expect(golden_cove: cycles_per_element <= 0.09)
schedule dot_tuned = dot(U = 6) for golden_cove
@expect(gracemont: cycles_per_element <= 0.26)
schedule dot_tuned = dot(U = 4) for gracemont

test "ones" {
    assert(ones(0) == 0)
    assert(ones(255) == 8)
    assert(ones(0x8000000000000001) == 2)
}
```

The choice is made at compile time from `--target` and `--uarch`: a core's variant wins over an ISA's, which wins over the plain definition. Variants must have the same signature (checked). `schedule` creates a copy of a function with other compile-time constants; chapter 9 explains it, and `cpu-lang explore` is how you find that 6 accumulators suit Golden Cove and 4 suit Gracemont.

Golden Cove and Gracemont live in the same processor, and an unpinned program can move from one to the other at any time. So choosing a core variant prints a warning:

```text
v.cl:24: avertissement: dot_tuned : variante pour Golden Cove retenue ; sur un processeur hybride, le même
binaire tourne aussi sur Gracemont si le programme n'est pas épinglé (taskset) : il aurait pris la variante
```

(It says: the Golden Cove variant was chosen; on a hybrid processor the same binary also runs on Gracemont if it is not pinned with `taskset`.)

## A second target: aarch64

Everything in this chapter also works for 64-bit Arm, with the **Neoverse N2** as reference core (the arm64 runners of GitHub Actions):

```sh
cpu-lang asm prog.cl --target aarch64     # the assembly
cpu-lang test prog.cl --target aarch64    # assembled for aarch64, run under qemu-aarch64
cpu-lang sim prog.cl --target aarch64     # simulated on the Neoverse N2 model
cpu-lang bench prog.cl --target aarch64   # measured on a real N2 (or under qemu, with a warning)
```

The front of the compiler is shared; instruction selection is written for each target, because what the machine does differently is what the language is meant to show. The `ones` above becomes, on aarch64, the plain definition:

```text
ones:
    mov x8, x0
    mov x7, xzr                                   // 8: var r: u64 = 0
    cbz x8, .Lones_end2                           // 9: x != 0
.Lones_loop3:
    sub x9, x8, #1                                // 10: x = x & x - 1
    and x8, x8, x9                                // 10: x = x & x - 1
    add x7, x7, #1                                // 11: r += 1
.Lones_next4:
    cbnz x8, .Lones_loop3                         // 9: x != 0
```

Three-operand instructions, a constant inside `sub`, and `cbz`/`cbnz` that test a register against zero without touching the flags. The simulator follows: `total` costs 2.00 cycles per turn on the N2 (the scalar add's latency), and `total4` 2.40 for 16 floats, limited by the front-end (5 instructions per cycle) because NEON vectors hold 4 floats, not 8. The next chapter is about exactly those vectors.

A file that names x86 machinery (a register such as `x: rdi`, a hand-written x86 instruction, a 256-bit type like `f32x8`) stays x86-only, and `--target aarch64` refuses it with an explanation. Variants are how one file serves both.

Next: [8. Vectors](08-vectors.md)
