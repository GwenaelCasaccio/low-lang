# cpu-lang

[![CI](https://github.com/GwenaelCasaccio/low-lang/actions/workflows/ci.yml/badge.svg)](https://github.com/GwenaelCasaccio/low-lang/actions/workflows/ci.yml)

A low-level language for x86-64 and aarch64 that **makes the microarchitecture visible**.

The goal is not to control the CPU. Out-of-order execution, register renaming and the branch
predictor are not programmable. The goal is to **know** what the CPU does with your code, and to
**simulate** it.

> the code says what it does; the language shows what the CPU makes of it

```
@data(n = 4096, a = uniform(0, 255))
fn total(a: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0
    @expect(cycles_per_element <= 0.1)       // a cost contract, checked by the simulator
    s = sum(i in 0..n, unroll = 1) a[i]      // vectorized: 8 floats per vaddps
    return s
}
```

`cpu-lang sim` answers **0.25 cycles per element, `@expect` violated**. The bottleneck is the
dependency chain through the accumulator (`vaddps` has a latency of 2 cycles on Golden Cove), and
the advice is to use about three times as many independent chains. With `unroll = 4` the same loop
runs at 0.06 cycles per element and the contract holds; the bottleneck moves to the ports. The
report also shows port pressure, the front-end path (here the loop stream detector), caches and a
cycle-by-cycle timeline.

**New here? Start with the [tutorial](docs/tutorial/README.md)**: thirteen chapters, from a first
function to threads, async code and the standard library. Every example is tested.

## What you get

- **Annotated assembly.** Every instruction says which source line and which variable it comes
  from, and which register holds each variable. Nothing is hidden: inlining, vectorization,
  bounds checks and spills are written in the output.
- **A cycle simulator.** It models Golden Cove (Intel P-core), Gracemont (E-core) and Neoverse N2.
  Instruction costs come from uops.info. It covers the front-end, ports, the ROB, caches, TLBs,
  prefetchers and branch predictors. The report names the bottleneck.
- **Cost contracts.** `@expect(cycles_per_element <= 0.25)`, `@expect(bottleneck == ports)`,
  `@expect(spills_per_iter == 0)`, `@expect(vs_c <= 1.1)`… are checked at compile time or in the
  benchmark, per core type if needed (`golden_cove:`, `gracemont:`, `neoverse_n2:`).
- **Measurement.** `bench` runs the function on the real CPU with PMU counters, or the TSC without
  privileges, and compares the result with the simulation. `--against` compares it with a C reference.
- **Advice, never imposed.** `advise` proposes rewrites (more accumulators, prefetches, layout
  changes). It simulates and tests each one, and applies it only if you ask.
- **A real language.** Typed functions, structs, slices, enums and tagged unions, `Option`/`Result`
  and `?`, generics through `comptime`, interfaces, closures, generators, `async`/`await`, threads,
  atomics and locks, a second stack. Explicit registers and raw instructions are still there when
  you want them.
- **A standard library without libc**, written in cpu-lang and measured against C:
  [docs/std-contre-c.md](docs/std-contre-c.md).

## Install

Tools are pinned with [mise](https://mise.jdx.dev) (Python 3.14 + uv):

```sh
mise install      # Python + uv
mise run sync     # dependencies (uv sync)
```

The aarch64 target needs `aarch64-linux-gnu-as`, `-ld` and `qemu-aarch64` to run its tests.

## Usage

```sh
uv run cpu-lang asm     examples/dot.cl              # annotated x86-64 assembly (Intel syntax)
uv run cpu-lang asm     examples/dot.cl --target aarch64
uv run cpu-lang test    examples/dot.cl              # run the file's test "..." blocks
uv run cpu-lang sim     examples/dot.cl -f dot_4acc  # simulate, check the @expect contracts
uv run cpu-lang sim     examples/dot.cl --uarch all  # on every core model
uv run cpu-lang bench   examples/dot.cl              # measure on the real CPU
uv run cpu-lang bench   bench/sort.cl --against      # against the C reference in bench/ref/
uv run cpu-lang advise  examples/advise.cl           # proposed rewrites, simulated and verified
uv run cpu-lang profile examples/luavm.cl fib.lbc    # the real program under perf, cycles per loop
uv run cpu-lang expand  examples/expr.cl -f dot      # each lowering layer, down to assembly
uv run cpu-lang layout  examples/structs.cl          # memory layout of structs, globals, stacks
uv run cpu-lang lex     examples/cat.cl              # the lexemes bootstrap/lex.cl (the lexer in cpu-lang) gives too
uv run cpu-lang build   examples/hello.cl -o hello   # an executable (no libc unless an extern fn needs it)
uv run cpu-lang tui     examples/branch.cl           # interactive view
uv run cpu-lang fuzz                                 # differential testing against a Python evaluator
```

`sim` exits with status 1 when a contract fails, so contracts can run in CI.

## Documentation

- [Tutorial](docs/tutorial/README.md) (English): the guided path, with tested examples.
- [Reference](docs/reference-fr.md) (French): every feature in detail, the simulator, model
  validation, design notes and the roadmap.
- [The std against C](docs/std-contre-c.md), [JSON against simdjson](docs/json-contre-simdjson.md),
  [coroutines design](docs/conception-coroutines.md).

## How the model is validated

The simulator is the everyday tool. Three commands keep it honest:

- `sim --compare` runs the same loop through `llvm-mca` and compares cycles, latencies and uops
  instruction by instruction.
- `bench` measures the call on the real core (PMU counters or TSC, the core clock recovered from a
  dependent `add` chain). It reports simulated against measured cycles per iteration.
- The CI checks the aarch64 numbers on a real Neoverse N2 runner. Gaps between model and machine are
  tracked as issues.

## Development

```sh
mise run test-concerned   # the tests concerned by your changes (rules: tests/concerned.toml)
mise run check            # lint, strict mypy, tests
mise run fmt              # ruff format + fixes
mise run demo             # simulate the examples
```

See [AGENTS.md](AGENTS.md) for the layout of the source and the project's rules.

## License

MIT: see [LICENSE](LICENSE).
