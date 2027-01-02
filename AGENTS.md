# AGENTS.md

A short guide for coding agents working on cpu-lang. The full reference is
[docs/reference-fr.md](docs/reference-fr.md) (French, long: grep the section you need, don't read it
whole); the [tutorial](docs/tutorial/README.md) is the English guided path.

## What this is

A Python 3.14 proof-of-concept compiler for a small systems language (`.cl` files). It targets
x86-64 and aarch64, and simulates Golden Cove, Gracemont and Neoverse N2 cycle by cycle. The goal is
awareness of what the CPU does, not hidden control: every decision shows in the annotated assembly.
The standard library (`src/cpu_lang/lib/std/*.cl`) is written in cpu-lang, without libc.

## Layout

- `src/cpu_lang/grammar.lark`, `parser.py`, `syntax.py`: source → syntax tree.
- `parser.expand_module`: the front passes in order (generics, comptime, enums, unions, borrows…).
  Each feature usually has its own module (`sstacks.py`, `threads.py`, `defer.py`, `inline.py`…).
- `sema.py` + `exprs.py` + `codegen.py`: x86-64. `aarch64.py`: aarch64.
- `sim/`, `uarch/`: the simulator and its CPU models. `bench.py`, `advise.py`, `profile*.py`: tools.
- `tests/`: pytest, one file per feature. `tests/concerned.toml` maps source files to their tests.
- `bench/*.cl` with C references in `bench/ref/`; `examples/*.cl`; `docs/`.

## Commands

```sh
uv sync                                    # dependencies
uv run ruff check src tests && uv run ruff format src tests
uv run mypy src tests                      # strict; the tests are type-checked too
uv run pytest tests/test_x.py -q           # the tests of what you changed
uv run pytest --concerned origin/master -n 4 -m "not serial" -q   # all tests concerned by the diff
CPU_LANG_COMPILER=ircl uv run pytest tests/test_x.py -q   # the same tests compiled by ir.cl (#261)
uv run cpu-lang test FILE.cl [--target aarch64]   # run a file's `test "..."` blocks
uv run cpu-lang asm|sim|bench|expand FILE.cl [-f FN] [--uarch golden_cove|gracemont|all]
```

Don't run the whole suite, allasm or the fuzzer locally. A PR (or a train) runs only its concerned
tests, under a budget; the nightly CI runs everything (docs/reference-fr.md, « Développement »). The
aarch64 tests run under qemu-user.

## Rules

- Keep `tests/concerned.toml` up to date when you add a module or a test file.
- A new feature comes with tests on both targets, a section in docs/reference-fr.md and, if it is
  user-facing, a tutorial example (`tests/test_tutorial.py` compiles every ```cl block of
  docs/tutorial and runs its tests; `@expect` contracts are only checked by `cpu-lang sim`).
- x86 output must not change by accident. If assembly changes, say why.
- Cost contracts (`@expect(vs_c <= r)`, `@expect(cycles <= n)`) are checked: a regression fails.
  Measure before changing a bound. Benchmarks are noisy on hybrid CPUs: pin a core and check that
  the machine is idle.
- Python comments and identifiers are in English; the std's `.cl` comments, commits, issues, PRs and
  docs/reference-fr.md are in French; README.md, docs/tutorial and AGENTS.md are in English.
- No libc in the std. A syscall goes through `std.sys`.
- Never force push or rewrite pushed history. Update a conflicting branch by merging master into it.
