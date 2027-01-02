"""The semantic analysis of cpu-lang written in cpu-lang 0 (bootstrap/ir.cl, #251): the IR of
`cpu-lang ir`, byte for byte. First milestone: functions on integers (u8..u64, i8..i64, conversions;
parameters, variables, + - * / % & | ^ << >>, if / else, while, for, break, continue, return, calls to the
module's functions, pointers p[i], functions written in instructions), on x86-64 and on aarch64
(`--target aarch64`); anything else is refused (exit code 3), never lowered differently."""

from __future__ import annotations

import math
import os
import random
import re
import shutil
import struct
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import isa, parser
from cpu_lang.cli import app
from cpu_lang.syntax import Module
from cpu_lang.target import AARCH64, X86_64

from .conftest import built_ir_cl

ROOT = Path(__file__).parent.parent
FILES = sorted((ROOT / "tests" / "data" / "bootstrap" / "ir").glob("*.cl"))
# x86-64: the same files, and its own (instructions written by hand)
X86_FILES = FILES + sorted((ROOT / "tests" / "data" / "bootstrap" / "ir" / "x86").glob("*.cl"))
# aarch64: the same files, and its own
A64_FILES = FILES + sorted((ROOT / "tests" / "data" / "bootstrap" / "ir" / "aarch64").glob("*.cl"))
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)


def _build(tmp_path: Path, target: str) -> list[str]:
    return [*(AARCH64 if target == "aarch64" else X86_64).runner, str(built_ir_cl(tmp_path, target))]


def _want(path: Path, *extra: str) -> str:
    res = CliRunner().invoke(app, ["ir", str(path), *extra])
    assert res.exit_code == 0, res.output
    return res.output


@pytest.fixture(scope="module")
def x86_ir(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    """ir.cl built once for the host (each build takes most of a minute)."""
    return _build(tmp_path_factory.mktemp("ir"), "x86_64")


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_the_ir_in_cpu_lang_is_python_s(tmp_path: Path, target: str) -> None:
    """loop.cl: while becomes if + do-while, the value returned already in rax; branches.cl: else, &&,
    a register shown as itself after a return; exprs.cl: copies sharing a register, mov + add -> lea,
    the destination read on the right (sub), bit fields (movzx, rorx + and), rotation (rorx), shifts by a
    variable (shlx) and their | (not a rotation), a function without result (ret at the end); flow.cl:
    break, continue, ||, !, 5 < a, a register kept free under pressure; consts.cl: constants folded
    (64-bit wrap), expressions compared (computed aside, and + cmp 0 merged), constants wider than 32 bits
    or on the left (loaded first); copies.cl: a copy that dies (its mov removed), a return reading two
    variables of one register; latch.cl: a loop condition ending with || (a u8 flag computed lazily in
    the latch, continue to it); spills.cl: the retry with registers kept free (regionally, then
    everywhere), variables in callee-saved registers (push / pop) or on the stack (red zone, a frame
    beyond it), parameters copied out of their registers at the entry (xchg for a cycle), a copy
    taking the callee-saved register of its source; calls.cl: calls (System V arguments loaded as a
    parallel copy, a cycle through a temporary, the result from rax), variables live across a call
    kept out of the registers it writes (what each callee writes, callees lowered first), a frame
    aligning rsp, recursion; hoist.cl: calls inside expressions and conditions computed first into
    variables (__c<line>_<k>), a condition with a call after its first term computed into a flag,
    a loop condition recomputed in the latch; divs.cl: integer divisions and remainders (div with
    rdx:rax kept free, by a power of two a shift or an and, by another constant a multiplication by
    a magic number, 65-bit ones included), inside expressions and conditions (n / 8 after && a
    shift), a divisor in memory or negative; types.cl: narrow and signed integers (computed in 32-bit
    registers then brought back to their type: movzx, movsx, mov r32, r32; narrow parameters extended
    at the entry), shifts of a narrow integer, signed divisions by a constant, signed comparisons,
    conversions, a 32-bit rotation by a variable; signed.cl: idiv after cdq / cqo, signed divisions by
    a power of two or a magic number, rotations by a variable (rol r, cl, rcx kept for the count, the
    count itself rotated), signed conditions (jl...), narrow variables on the stack; pointers.cl:
    p[i] read and written ([p + i*8 + 16], movzx / movsx / movsxd of a narrow element, its low view
    stored), affine indices (3*i by lea, 6*i by imul, i + j summed into a temporary, constants in the
    displacement), an element compared in place (cmp qword [p + i*8], 0), compound stores (add [m], r),
    a copy that dies used as an index, calls in an index or a stored value, many variables on the stack;
    loops.cl: for (init; c; step) as while with the step in the latch (continue goes to it), while (1)
    left by break or return (jmp back), @expect kept on the IrLoop, @data on the function;
    globals.cl: integer const replaced by their value, globals (const, arrays sized by a const,
    strings, u64 / i64 scalars) dumped after the functions; globalvars.cl: u64 / i64 globals read and
    written in place ([rip + name], like a spilled variable, never in a register; on aarch64 adrp for the
    page, then ldr / str at :lo12:, a store through x17), as loop counters, indexes, call arguments,
    division results; imports.cl: modules read from the directory of the file that imports them
    (mods/), one reached by two paths read once, their functions and globals merged after the file's,
    then only what the file reaches kept (modules.reached), a global only their tests name left out,
    module="..." on what comes from a module; structs.cl: struct fields reached through a ptr<S>, laid
    out like C (each aligned on its size), p[i].f read and written at base + i * size + offset (lea then
    *8 on x86-64; add with lsl or madd through x16 on aarch64, the address kept for the next statement
    when the size is a power of 2), a displacement too large in a register; memdiv.cl: a division by or
    of a p[i] (the dividend loaded into rax, a 64-bit divisor read in place, a narrow one extended into a
    temporary; rax and rdx taken before the addresses, #755); externs.cl: externs (a call writes every
    caller-saved register, its label is a C symbol, the names listed after the globals, the file's
    first; the same extern in an imported module once, #756); profiles.cl: @branch (taken, pattern) in
    the BranchInfo of the jump, signed comparisons, a signed and an unsigned variable compared (a
    warning, before the IR, as the warnings of every function: sorted by line); x86/asm.cl: functions
    written in instructions (parameters and variables pinned to registers, vectors, vzeroupper before
    ret when ymm is used, an implicit ret), the warnings of _Fn.track (a register read before it is
    written, a callee-saved register written without being saved); enums.cl: enums (their constants
    folded, the enum type replaced by its base everywhere, one from an imported module, mods/colors.cl);
    match.cl: match (a jump table for dense values, tables= on the function, compares otherwise,
    the enum annotation, dispatch_part, break / continue / return in an arm; on aarch64 adrp / add
    / ldrsw / br, b.eq per value, b to the end after each arm); match_values.cl: match on an
    expression (a[i], a + b, a signed difference: computed into a temporary on x86-64), x & 7 (a table
    without a bound); threaded.cl: @threaded while (after each arm the loop test, loop_test=1, the
    statements before the match, a declaration as an assignment, and the dispatch: one table per copy
    on x86-64, the same table on aarch64; break, return, && in the test, while (1)); goto.cl: goto (v) [...]
    to labels (no live ranges: on x86-64 every variable overlaps the others, pos=-1; on aarch64 one
    register each in declaration order), with a call, in a loop (dispatch=1); sizes.cl: size_of(T) and
    align_of(T) as numbers, n * 1 and x + 0 folded in their statement, blocks included; unions.cl: the tag
    at 0, every variant at one aligned offset, a match on p[i].tag noted "union U : n/n variantes";
    generics.cl: struct Pair(comptime T: type), Pair<u32> in a type replaced by the instance Pair__u32;
    generic_fns.cl: fn sum(comptime T: type, ...), each call sum(u32, a, n) calling the instance sum__u32
    (T replaced in the types, T(x) a conversion, size_of(T) and max_of(T) answered, the comptime if T
    decides), instances after the functions in creation order, one of an imported module (mods/scales.cl);
    fn_params.cl: comptime f: fn(...) given a function's name, the instance named after its types then its
    functions (apply__u64_twice), each f(x) calling it, a comptime function passed on to another generic;
    closures.cl: a closure given to comptime f, a function g__closureN__f made before the other arguments,
    the instance g__u64_closure1 showing its text, its captures parameters f__k (g__k once passed on),
    acc = f(acc, a[i]) and if (less(x, y)) written with its expression (_in_reductions), no function left;
    generic_copies.cl: @copy in a generic, a plain assignment in the instance when T is given an integer or a
    pointer (generics.one_value: d[i] of a ptr<T>, a variable of type T, c[0].lo of a ptr<Cell<A, B>>);
    safety_origins.cl: under @safety(ptr), operations unsafes.py does not count as raw outside unsafe
    (ptr<T>(0), ptr<u8>(q) of an address, a pointer field, p[i] of p: ptr<T> { p.len >= n }): the same IR;
    overflow_wrap.cl: overflow(wrap) { }, the default mode, no instruction; its marks keep their positions,
    a function ending with return inside the block has no implicit ret, and on aarch64 a branch's jump
    shows the mode's repr (OverflowMode(mode='end', line=N)) when that is its last statement;
    struct_copies.cl: @copy p[i] = q[j], a whole struct in pieces, the widest first (vmovups through ymm0 /
    xmm0 then a general register; ldp / stp through x16, x17 on aarch64), the first load marked copy=size,
    vzeroupper before each ret once ymm0 is used, a generic struct copied in its instance;
    wide_compares.cl: a constant cmp cannot take loaded into a register, the condition rewritten with it
    (its text, a narrow element then loaded), a 64-bit element compared in place against it;
    chains.cl: pointer elements read and written, p[i].next[j].x with each link loaded into a variable;
    clets.cl: comptime N = v in a function, a number folded like a const until the end of its block;
    defers.cl: defer bodies copied before each exit of their block, return values kept in defer.rN;
    x86/defers.cl: defer in functions written in instructions, copied before the written ret;
    x86/mixed.cl: typed variables named by written instructions, each its register, live as the ISA
    reads and writes it; an @inline copy of such a function without the copies of its parameters
    and result (fields.promote);
    tail_calls.cl: return tail g(x), jmp g (aarch64: b g) after the epilogue (tail=1, args=[...] on x86-64),
    no frame when the only calls are tail calls (refused to the function itself);
    nullable.cl: ?ptr<T> tested before use (if, while, &&, ||, !, an early return), then a ptr<T>;
    unsafe.cl: unsafe { }, @unsafe, @trusted, @safety(ptr) with no raw operation outside: nothing in the IR;
    lock_sections.cl: lock(m[i]) { }, @ticket, @mcs, @seq, @read / @write: section="acquire" / "release",
    the generated loops' roles;
    atomics.cl: atomic_load / store / add / swap, fence, pause, ok = cas(...) (x86: lock, an index temporary held
    to the end, rax kept free for cmpxchg; aarch64: LSE, the address alone in a register);
    variants.cl: fn f() for x86_64 / for aarch64, the target's definition kept (variants.select);
    syscall.cl: the syscall builtin, its arguments in the kernel's registers, reads=[...];
    comptime_if.cl: comptime if decided by the consts, the chosen branch alone (comptime.decide);
    bools.cl: bool variables, parameters and results, like a u8 (never extended on aarch64);
    bool_flags.cl: b = x < y (setcc, cset), then boolflags.reuse: the test right after takes the flags;
    bool_values.cl: if (f(x)) of a bool function (hoisted into a bool), lo & hi, bool(e) never normalized;
    bool_converted.cl: a bool in arithmetic through its conversion (u64(c), i32(d)), its byte zero-extended
    like a u8's; a chain p[i].next[j] read in a function with bools;
    imported_passes.cl: a file with imports, its comptime if decided and its bools checked;
    strings.cl: "texte" in the functions of the file and its imports, a const array .LstrN each
    (comptime._literals), even in a function never reached (mods/texts.cl);
    string_views.cl: var t: ptr<u8> = "abc" read at constant indexes, anywhere in the function, read as
    u8@&.Lstr0[k] (views.globals_at), kept when passed, rewritten or indexed by a variable;
    global_arrays.cl: global arrays through a pointer of the same name set at the entry (lea [rip + G],
    adrp + add :lo12:G), G given to a function as its address, &G the pointer, a string its .LstrN;
    fn_addrs.cl: &f of a function (lea [rip + f], adrp + add), fn(...) a 64-bit unsigned address;
    local_addrs.cl: &x of a variable, which then lives in its frame slot (lea [rsp + k], add x29);
    global_views.cl, global_consts.cl: x86 reads a global array used at constant places at
    [rip + G + k] (views.globals_at); elem_addrs.cl: &p[i], the address of an element;
    local_arrays.cl: var t: [T; N] in the frame; ptr_copies.cl: var p = ptr<T>(a), a copy;
    widened_returns.cl: a returned value goes through indexed twice (u64(i64(r)) is r); aliases.cl:
    on aarch64 var d = p read as a value has no declaration, d is p (views.aliases); alias_types.cl:
    such an alias reads and writes with its own type, not its root's (ldrb, ldrh); view_signs.cl:
    on x86-64 two reads of one address in one statement share the type of the last (Lowerer.narrow,
    a dict keyed by the memory operand); struct_views.cl: a copy of a pointer as a pointer of
    another type, never written again, shares its register (allocate.same_value); views.cl: a
    pointer naming a place of another, folded into its accesses (views.fold); inline_tails.cl: an
    @inline function ending in return tail g(y), copied as plain calls, or kept as tail calls when
    its copy is the caller's last act (inline._jumps_on); multi_results.cl: -> (a, b), return (a, b)
    into rax, rdx (x0, x1), a, b = f(x) received by parallel moves; inline_results.cl: @inline of
    such a function, each return (a, b) one assignment per value (inline._received); struct_locals.cl:
    var s: S held by value (structvars.by_value), a [S; 1] in the frame, s.a in place, &s, @copy s = p[i]
    and p[i] = s, s.d[i] a chain; struct_loops.cl: its fields in variables in a loop (fields.promote),
    stored before a call given &s, reloaded after (struct_branches.cl: weighed through @branch(taken) and
    match arms, f64 as in Python; field_nested.cl: the flattened fields, v.i.x of a struct inside, s.ptr
    and s.len of a slice<T>, v.tag and v.i of a union, the payload of a niche, exprs.STRUCTS's order, for
    fields.promote and sroa alike); struct_calls.cl: structs passed by address, read in
    place or copied on entry when written, returned through ret_out (structcalls.rewrite); same_as.cl:
    @same_as(ref) checked like sema.check_same_as, @align_loops(32) dumped as loop_align=32 (x86-64);
    cold.cl: @cold if, a jump when true to its block after the function's code (cold=[...]), its uses
    weighing 64 times less; cold_calls.cl: calls in a cold block, the variables they would overwrite
    kept in the frame around them on x86-64 (exprs._cold_saves), plain calls on aarch64 (homes.py);
    x86/floats.cl: f32 and f64 scalars in xmm registers, a * b + c
    fused (vfmadd231), literals in .rodata (.LCk), comparisons by vucomisd (jp for == and !=);
    x86/vectors.cl: f32x8 and f32x4 loaded and stored (vmovups) like std.mem's copy, vzeroupper before
    ret, return tail alone in a vector function, its registers out of what the callees write;
    slices.cl: slice<T> split in its pointer and its length (slices.rewrite): a.len, a[i], a.ptr,
    a[lo..hi], slice(p, n), a string, a slice result as the pair, a slice call given to another;
    struct_slices.cl: a slice field laid out as { ptr, len } (slices._laid_out), a struct held by
    value in another, its fields flattened (p[0].src.len, exprs.register_structs); index_refs.cl:
    &s[t[i]] with its index loaded first, a view of a global array folded by views.fold and then
    views.globals_at, in that order, &h[0].nodes the address of a struct held by value; stack_args.cl:
    the 7th integer argument and beyond on the stack (x86-64: stored at [rsp + 8k] before the call,
    loaded after the callee's prologue or left in the caller's slot, stack_args in the IR; aarch64:
    eight registers); loop_expects.cl:
    a loop's @expect kept when slices.rewrite or the inliner copy it; opt_sroa.cl: @opt(sroa(v)) on
    functions taken callees first, a try(sroa(w)) refused and reported, applied=[...] written after
    the externs; opt_inline.cl: @opt(inline(f)) one level or down to depth, its copies numbered
    after the names already taken, recursion and depth refused under try; opt_scope.cl: scopes inside
    a function (before a loop, opt(...) { }, in a branch or an arm, nested, copied with an @inline
    body), sroa(v) of a struct declared outside (its fields read at the entry, stored at the exit),
    its refusals (break leaving, address kept or whole copy outside, declared inside used outside);
    opt_motion.cl: @opt(licm) and @opt(cse), their new variables licm.N and cse.N, their refusals;
    opt_alias.cl: what they move past a store to another base (alias.may_alias) or a call
    (effects.function_effects); opt_induct.cl: @opt(strength_reduce) and @opt(lftr);
    opt_lftr_negative.cl: lftr with a negative step (no product follows) or bound (ik < -5 * k); opt_loops.cl:
    @opt(if_convert), @opt(fuse), @opt(fission); x86/opt_by_hand.cl: an instruction or a label written
    by hand in the scope, the pass refused under try (optscope.by_hand: str(Instr), repr(Label))."""
    runner = _build(tmp_path, target)
    for path in X86_FILES:
        got = subprocess.run([*runner, str(path)], capture_output=True, check=False, timeout=60)
        assert got.returncode == 0, (path.name, got.stderr)
        assert got.stderr.decode() + got.stdout.decode() == _want(path), path.name


@needs_cc
def test_the_aarch64_ir_in_cpu_lang_is_python_s(x86_ir: list[str]) -> None:
    """`--target aarch64`: a selection of its own, as in aarch64.py. The variables in the registers
    their live ranges leave (homes.assign: a parameter where it arrives, x8 and the free argument
    registers first, then x15 and x14 lent by the temporaries, then x19-x28), the others in the frame
    ([x29, #k], stp x29, x30 and the callee-saved registers by pairs); three operands, cmp + b.cc, cbz,
    xzr for zero, constants by movz / movk, movn or one orr, udiv + msub, a division by a constant
    through umulh, ubfx, ror; ret in place when there is no frame. Calls: each argument computed into
    its register (x0-x7), one whose register a variable still read holds waits in a temporary, bl,
    the result from x0; a variable live across a call in x19-x28, a function that calls always has a
    frame. aarch64/rot.cl: rotations, bit fields, constants, while (1 == 1) with no test first;
    many_vars.cl: 150 variables (sets of six words, up to 384), a local array element compared in
    place written like Python ([rsp + 0 + 8], [rsp + 32 + n - 1]), &o.inner of a local struct, a
    variable named like the function a loop calls (fnptrs: a direct call, not a read); meta.cl: the
    meta fields (#260): @data (the last one replaces the others, a key written twice), contents, a
    slice's keys renamed, vs_c, elems and pointees of struct and pointer pointees;
    aarch64/vectors.cl: u8x16 and i32x4 loaded and stored (ldr q / str q, homes from v31 down), a
    frame past 4 KiB (sub sp in two), &s[i] kept as a value (no alias: it has an index);
    types.cl and signed.cl: narrow and signed integers, kept extended to 64 bits (sxtb, uxth, mov w
    after an operation that carries, a parameter, a call's result, a conversion), shifts of a narrow
    integer in w registers, signed divisions by a constant (asr, smulh or a 32-bit magic number), sdiv,
    signed comparisons (b.lt...), rotations by a constant and by a variable (ror); pointers.cl: p[i] by
    [x8, x6, lsl #3] or [x8, #16] (a displacement too large in a register), ldrb / ldrsh / ldrsw
    extending as they read, strb / strh from the w view, p[i] op= e read then written; mixed.cl: rbit /
    clz / rev on typed variables, one in the frame loaded into a temporary first and stored back."""
    for path in A64_FILES:
        got = subprocess.run([*x86_ir, str(path), "--target", "aarch64"], capture_output=True, check=False, timeout=60)
        assert got.returncode == 0, (path.name, got.stderr)
        assert got.stderr.decode() + got.stdout.decode() == _want(path, "--target", "aarch64"), path.name


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_comptime_jit_writes_for_the_host_not_the_target(x86_ir: list[str], target: str) -> None:
    """--jit-check (#258): the tables' @comptime functions run as x86-64 code, the machine ir.cl runs
    on, whatever --target says; every element and the step budget agree with the interpreter, and
    the IR is Python's, byte for byte."""
    path = ROOT / "tests" / "data" / "bootstrap" / "ctjit" / "tables.cl"
    got = subprocess.run(
        [*x86_ir, str(path), "--target", target, "--jit-check"], capture_output=True, check=False, timeout=60
    )
    assert got.returncode == 0, got.stderr
    lines = got.stderr.decode().splitlines(keepends=True)
    notes = [line for line in lines if line.startswith("comptime jit : ")]
    assert len(notes) == 9, notes
    assert all(": identique, éléments : " in n for n in notes), notes
    rest = "".join(line for line in lines if line not in notes)
    assert rest + got.stdout.decode() == _want(path, "--target", target)


OPS = ["+", "-", "*", "&", "|", "^", "<<", ">>"]
CMP = ["<", "<=", ">", ">=", "==", "!="]


class _Function:
    """One function of the first milestone, at random (each name declared in its block)."""

    def __init__(self, r: random.Random, k: int) -> None:
        self.r, self.k, self.count, self.lines = r, k, 0, []
        params = [f"p{j}" for j in range(r.randint(1, 4))]
        self.names = list(params)
        self.block(1, 0, loop=False)
        self.lines.append(f"    return {self.expr()}")
        sig = ", ".join(f"{p}: u64" for p in params)
        self.text = f"fn f{k}({sig}) -> u64 {{\n" + "\n".join(self.lines) + "\n}\n"

    def atom(self) -> str:
        if self.r.random() < 0.3:
            return str(self.r.choice([0, 1, 2, 3, 7, 8, 16, 255, 65535, 1000, 4294967295, 1 << 40]))
        return self.r.choice(self.names)

    def expr(self, d: int = 0) -> str:
        r = self.r
        if d > 2 or r.random() < 0.35:
            return self.atom()
        op, a, b = r.choice(OPS), self.expr(d + 1), self.expr(d + 1)
        if op in ("<<", ">>") and r.random() < 0.7:
            b = str(r.randint(1, 63))
        return f"({a} {op} {b})" if r.random() < 0.3 else f"{a} {op} {b}"

    def cond(self, d: int = 0) -> str:
        r = self.r
        if d < 1 and r.random() < 0.3:
            c = f"{self.cond(d + 1)} {r.choice(['&&', '||'])} {self.cond(d + 1)}"
            return f"!({c})" if r.random() < 0.2 else c
        a, b = r.choice(self.names), self.atom()
        if r.random() < 0.2:
            a, b = str(r.randint(0, 9)), a
        return f"{a} {r.choice(CMP)} {b}"

    def block(self, ind: int, depth: int, *, loop: bool) -> None:
        r, out, saved = self.r, self.lines, list(self.names)
        pad = "    " * ind
        for _ in range(r.randint(1, 4)):
            k = r.random()
            if k < 0.25 and self.count < 5:
                v = f"v{self.k}_{self.count}"
                self.count += 1
                out.append(f"{pad}var {v}: u64 = {self.expr()}")
                self.names.append(v)
            elif k < 0.55:
                out.append(f"{pad}{r.choice(self.names)} {r.choice(['', '', '+', '-', '^', '&', '|'])}= {self.expr()}")
            elif k < 0.7 and depth < 2:
                out.append(f"{pad}if ({self.cond()}) {{")
                self.block(ind + 1, depth + 1, loop=loop)
                if r.random() < 0.5:
                    out.append(f"{pad}}} else {{")
                    self.block(ind + 1, depth + 1, loop=loop)
                out.append(f"{pad}}}")
            elif k < 0.82 and depth < 2:
                out.append(f"{pad}while ({self.cond()}) {{")
                self.block(ind + 1, depth + 1, loop=True)
                out.append(f"{pad}}}")
            elif k < 0.88 and loop:
                out.extend([f"{pad}if ({self.cond()}) {{", f"{pad}    {r.choice(['break', 'continue'])}", f"{pad}}}"])
            elif k < 0.92:
                out.extend([f"{pad}if ({self.cond()}) {{", f"{pad}    return {self.expr()}", f"{pad}}}"])
        self.names[:] = saved


def _program(seed: int) -> str:
    r = random.Random(seed)
    return "\n".join(_Function(r, k).text for k in range(r.randint(1, 3)))


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_random_functions_give_the_same_ir(tmp_path: Path, x86_ir: list[str], target: str) -> None:
    """Programs drawn at random: the IR is Python's, or refused (exit 3: a spill, a rotation by a
    variable...); most of them are lowered."""
    runner = [*x86_ir]
    lowered = 0
    for seed in range(40):
        path = tmp_path / f"s{seed}.cl"
        path.write_text(_program(seed))
        res = CliRunner().invoke(app, ["ir", str(path), "--target", target])
        if res.exit_code != 0:
            continue  # refused by the compiler itself
        got = subprocess.run([*runner, str(path), "--target", target], capture_output=True, check=False, timeout=60)
        if got.returncode == 3:
            assert got.stderr.startswith(b"ir : "), got.stderr
            continue
        assert got.returncode == 0, (seed, got.stderr)
        assert got.stderr.decode() + got.stdout.decode() == res.output, seed
        lowered += 1
    assert lowered >= 30


FRONT_FILES = [
    *(
        ROOT / "tests" / "data" / "bootstrap" / "ir" / name
        for name in (
            "loop.cl",
            "flow.cl",
            "calls.cl",
            "spills.cl",
            "strings.cl",
            "externs.cl",
            "branches.cl",
            "consts.cl",
            "array_fields.cl",
            "generics.cl",
            "overflow_check.cl",
            "std/niches.cl",
            "opt_sroa.cl",
            "opt_inline.cl",
            "opt_scope.cl",
            "opt_motion.cl",
            "opt_alias.cl",
            "opt_induct.cl",
            "opt_loops.cl",
            "front/opt_masked.cl",
        )
    ),
    *(ROOT / "examples" / name for name in ("hello.cl", "flow.cl")),
]


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_tree_the_lowering_gets_is_python_s(x86_ir: list[str], target: str) -> None:
    """--front: the module as the lowering gets it (sema.prepared), written by bootstrap/astdump.cl
    as `cpu-lang ir --front` writes it: the file's imports, its globals, structs and enums, the
    functions reached (module= and source= for an imported one), its tests, then externs=[...].
    What the passes add shows too: raw= (unsafes.mark, each raw pointer operation, in unsafe or
    not), instance= and numbers= of a generic's instance, niche= (enums._with_niche), by_value=
    (structvars), a match's enum, total and missing (enums.py); generics.cl, array_fields.cl and
    std/niches.cl have them. opt_sroa.cl: the body after @opt(sroa(v)), applied=[...] without the
    seconds a pass took; opt_inline.cl: the copies of @opt(inline(f, depth <= 3)), its refusals;
    opt_scope.cl: the scopes inside a function, innermost first, their entry and exit; opt_motion.cl:
    what @opt(licm) moves before a loop, what @opt(cse) computes once; opt_alias.cl: past a store to
    another base or a call; opt_induct.cl: the products of a loop counter stepped, the counter gone, also when the bound
    is a variable that intervals.Ranges bounds; opt_loops.cl: an if as selections, two loops as one, one
    as several; front/opt_masked.cl: masked(a[i], on) in those scopes, its index computed first
    (conditions._Hoister), its read in raw= (front only: ir.cl does not lower masked yet)."""
    lib = str(ROOT / "src" / "cpu_lang" / "lib")
    for path in FRONT_FILES:
        got = subprocess.run(
            [*x86_ir, str(path), "--lib", lib, "--target", target, "--front"],
            capture_output=True, check=False, timeout=120, cwd=path.parent,
        )  # fmt: skip
        assert got.returncode == 0, (path.name, got.stderr)
        res = CliRunner().invoke(app, ["ir", str(path), "--front", "--target", target])
        assert res.exit_code == 0, res.output
        assert got.stderr.decode() + got.stdout.decode() == res.output, path.name


@needs_cc
def test_what_it_cannot_lower_is_refused(tmp_path: Path, x86_ir: list[str]) -> None:
    runner = x86_ir
    path = tmp_path / "call.cl"  # a `call` written in a typed function (its writes order the pool: not yet)
    path.write_text(
        "fn leaf(x: rdi) {\n    lea rax, [x + 1]\n    ret\n}\n\n"
        "fn use(n: u64) -> u64 {\n    var s: u64 = n + 1\n    mov rdi, s\n    call leaf\n    return s\n}\n"
    )
    got = subprocess.run([*runner, str(path)], capture_output=True, check=False, timeout=60)
    assert got.returncode == 3
    assert got.stderr.startswith(b"ir : "), got.stderr
    assert got.stdout == b""


# a 256-bit vector live across a callee's vzeroupper (directly, or through a function that calls
# it): Python spills it, ir.cl does not keep vectors in memory yet, so it refuses (#919)
YMM_CALLEE = "fn double(p: ptr<f32>) {\n    var v: f32x8 = p[0]\n    p[0] = v + v\n}\n"
YMM_ACROSS = {
    "direct": "double(p)",
    "through": "through(p)",
}


@needs_cc
@pytest.mark.parametrize("call", YMM_ACROSS, ids=list(YMM_ACROSS))
def test_a_wide_vector_across_a_vzeroupper_is_refused(tmp_path: Path, x86_ir: list[str], call: str) -> None:
    path = tmp_path / "ymm.cl"
    path.write_text(
        YMM_CALLEE
        + "fn through(p: ptr<f32>) {\n    double(p)\n}\n"
        + "fn sum(p: ptr<f32>, q: ptr<f32>) -> f32 {\n    var acc: f32x8 = q[0]\n"
        + f"    {YMM_ACROSS[call]}\n    acc = acc + q[0]\n    return hsum(acc)\n}}\n"
    )
    got = subprocess.run([*x86_ir, str(path)], capture_output=True, check=False, timeout=60)
    assert got.returncode == 3, got.stdout[-400:]
    assert got.stderr.startswith(b"ir : "), got.stderr
    assert got.stdout == b""


# @opt forms ir.cl does not run yet (#261): refused, never another output than Python's
OPT_LATER = {
    "require": "@opt(try(require(cycles_per_iter)))\nfn f(n: u64) -> u64 {\n    var v: S\n    v.a = n\n"
    "    return v.a\n}\n",
    "code_bytes": "@opt_budget(code_bytes <= +10%)\nfn f(n: u64) -> u64 {\n    return n\n}\n",
}


@needs_cc
@pytest.mark.parametrize("form", OPT_LATER)
def test_the_opt_forms_not_ported_yet_are_refused(tmp_path: Path, x86_ir: list[str], form: str) -> None:
    """require once its arguments are checked (the simulator, #947), @opt_budget(code_bytes) (the
    assembled size): code 3."""
    path = tmp_path / "opt.cl"
    path.write_text("struct S {\n    a: u64\n}\n" + OPT_LATER[form])
    res = CliRunner().invoke(app, ["ir", str(path)])
    assert res.exit_code == 0, res.output
    got = subprocess.run([*x86_ir, str(path)], capture_output=True, check=False, timeout=60)
    assert got.returncode == 3, got.stdout[-400:]
    assert got.stderr.startswith(b"ir : "), got.stderr
    assert got.stdout == b""


OPT_ERRORS = sorted((ROOT / "tests" / "data" / "bootstrap" / "ir" / "opt_errors").glob("*.cl"))
# (file, line): the refusals under try(...) of that line of the opt_*.cl files, the try taken away
UNTRIED = [
    ("opt_sroa.cl", 15),
    ("opt_inline.cl", 36),
    ("opt_scope.cl", 112),
    ("opt_motion.cl", 91),
    ("opt_alias.cl", 34),
    ("opt_induct.cl", 165),
    ("opt_loops.cl", 17),
    ("opt_loops.cl", 522),
    ("std/opt_flat.cl", 118),
]


def _untried(line: str) -> str:
    """Each try(X) of the line written X."""
    out, k = "", 0
    while (j := line.find("try(", k)) >= 0:
        depth, e = 0, j + 3
        while depth or e == j + 3:
            depth += {"(": 1, ")": -1}.get(line[e], 0)
            e += 1
        out += line[k:j] + line[j + 4 : e - 1]
        k = e
    return out + line[k:]


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("source", OPT_ERRORS, ids=lambda s: s.stem)
def test_opt_errors_are_pythons(x86_ir: list[str], source: Path, target: str) -> None:
    """A pass refused without try (opt._Runner.one): FILE:L: erreur: @opt(p) : why, cut at 80
    columns like rich, code 1, the other scopes still run and fields.promote skipped; require without
    contracts or with an unknown core for its first one, before any simulation; @opt_budget(statements
    ...) exceeded (opt._budget), not checked after an error of the passes; a pass unknown, tried or
    not; require_values.cl: the value of a contract written by f"{v:g}" (rounded on the exact f64,
    an exponent outside [-4, 6)). With warnings, Python's order: those of variants.select first, then
    those of sema.front (unsafes) and the errors of opt.run, then the lowering's, all sorted by line on x86-64
    (sema._x86), stacks.check last; --front: sema.prepared's alone, unsorted."""
    lib = str(ROOT / "src" / "cpu_lang" / "lib")
    for extra in ([], ["--front"]):
        res = CliRunner().invoke(app, ["ir", str(source), "--target", target, *extra])
        assert res.exit_code == 1, res.output
        args = [str(source), "--lib", lib, "--target", target, *extra]
        got = subprocess.run([*x86_ir, *args], capture_output=True, check=False, timeout=60)
        assert got.returncode == 1, (source.name, extra, got.stderr[-400:])
        assert got.stderr.decode() + got.stdout.decode() == res.output, (source.name, extra)


LOW_ERRORS = sorted((ROOT / "tests" / "data" / "bootstrap" / "ir" / "low_errors").glob("*.cl"))


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("source", LOW_ERRORS, ids=lambda s: s.stem)
def test_lowering_errors_are_pythons(tmp_path: Path, x86_ir: list[str], source: Path, target: str) -> None:
    """const_range.cl: a constant outside its type on x86-64 (exprs.check): FILE:L: erreur: V hors
    de l'intervalle de T (lo..hi), the statement dropped and the lowering going on, among the
    warnings sorted by line, code 1; aarch64 does not check (code 0). In a declaration: refused
    (Python binds the variable to its register all the same)."""
    lib = str(ROOT / "src" / "cpu_lang" / "lib")
    res = CliRunner().invoke(app, ["ir", str(source), "--target", target])
    args = [str(source), "--lib", lib, "--target", target]
    got = subprocess.run([*x86_ir, *args], capture_output=True, check=False, timeout=60)
    assert got.returncode == res.exit_code, (got.stderr[-400:], res.output[-400:])
    assert got.stderr.decode() + got.stdout.decode() == res.output
    declared = tmp_path / "declared.cl"
    declared.write_text("fn f() -> u64 {\n    var x: u8 = 300\n    return u64(x)\n}\n")
    got = subprocess.run([*x86_ir, str(declared), "--lib", lib], capture_output=True, check=False, timeout=60)
    assert got.returncode == 3 and got.stderr.startswith(b"ir : exprs.check"), got.stderr


@needs_cc
@pytest.mark.skipif(not Path("/dev/full").exists(), reason="/dev/full absent")
@pytest.mark.parametrize("extra", [[], ["--asm"], ["--asm", "--target", "aarch64"]], ids=["ir", "asm", "a64"])
def test_a_refused_write_is_an_error(x86_ir: list[str], extra: list[str]) -> None:
    """A full disk (/dev/full: ENOSPC on every write) is told on stderr with code 4, never a
    truncated output with code 0 (#893); not 3, which the oracle reads as a refusal of ir.cl."""
    source = ROOT / "bootstrap" / "lex.cl"
    args = [str(source), "--lib", str(ROOT / "src" / "cpu_lang" / "lib"), *extra]
    with Path("/dev/full").open("wb") as full:
        got = subprocess.run([*x86_ir, *args], stdout=full, stderr=subprocess.PIPE, check=False, timeout=120)
    assert got.returncode == 4
    assert got.stderr.endswith(b"ir : \xc3\xa9criture impossible\n")


STD_FILES = sorted((ROOT / "tests" / "data" / "bootstrap" / "ir" / "std").glob("*.cl"))


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("source", STD_FILES, ids=lambda s: s.stem)
def test_files_importing_the_std_are_pythons(x86_ir: list[str], source: Path, target: str) -> None:
    """std/scope.cl: scope { } without spawn (threads.rewrite), scopeL.threads = 0 on entry and
    thread_join_all at each exit (a defer), the block itself without a test (block=True); std.thread
    imported (--lib: where ir.cl finds std.*), its strings (.LstrN) kept though their functions are not;
    thread_calls.cl: std.thread called by hand; spawn.cl, spawn_calls.cl, spawn_narrow.cl: spawn written
    as thread_make + six words + thread_start, __spawn_f last, the stack checked (stacks.check: the
    warning of a spawned function with neither loop nor call, after the sorted ones); spawn_refs.cl: &c[0]
    passed to three spawns, c weighed by each (exprs._names reads through a Ref); tags.cl: std.mem
    imported (its interfaces and impls left aside), the tags of Option and Result kept (modules._merge);
    inlined.cl: @inline f and inline f(x) copied after the hoisting (inline.py), parameters and variables
    renamed (add3.1.x), each return e an assignment, the rest of the body in the branch that does not
    return, return f(a) kept as is for a body with one return, a variable of its own elsewhere (add3.r.3),
    constant shift counts written in the copy (a rotation), noinline f(x) left a call, and std.int's
    generic @inline rotl(u64, x, 7); bounds.cl: comptime K: Hash, an interface bound, K.hash(k) calling
    u64__hash, u64.hash(a) written directly, the std's impl methods renamed Type__f (generics._impls) in the
    order of their interface, after the functions and before the instances; copies.cl: std.array's @copy
    d[n] = x a plain store in vec_push_reserved__u64, __u32 and __ptr<u8>; regunions.cl: Option, Result and
    a union of one's own in registers (regunions.py), r.tag and r.i, returned as (u8, carrier), passed as
    two parameters, return f(x) received in try1, return tail f(x) kept a jump; niches.cl: Option<ptr<u64>>,
    a niche (enums._with_niche): o.i alone, None the null pointer, o.tag == U.X a test of the pointer;
    file_impls.cl: an interface and impls of the file itself beside std.hash's, all renamed Type__f;
    spawn_pin.cl: spawn(pin = pcore(i)) and pcore(*), thread_pin(t, 1, rank) before thread_start;
    namespaces.cl: import m as a (#722, modules._prefixed): a local module and std.mem under a., their
    own imports too (l.bump beside bump, l.SEEN beside SEEN), a local variable hiding a global, a
    name of the file reusing one of the module (number, twice); namespaces_nested.cl: one module under two
    aliases, twice under the same one, a module importing under its own alias (m.b.helper);
    namespaces_closures.cl: a comptime function and its closures under the alias (c.apply__closure1);
    field_names.cl: a field named like an imported function reaches it (modules._mentioned takes every
    word of the tree: s[0].eprint compiles std.io's eprint); opt_flat.cl: @opt(try(flatten(it))), each
    next(&it) of a loop, an if or a call copied in (the returns jumps, a struct result built in place,
    sroa then tidy), random iterators of test_flat_iterators.py among them; opt_flat_registers.cl: a
    next whose parameter is named like a register of either target (inline._REGISTERS) not copied."""
    lib = ROOT / "src" / "cpu_lang" / "lib"
    args = [str(source), "--target", target, "--lib", str(lib)]
    got = subprocess.run([*x86_ir, *args], capture_output=True, check=False, timeout=60)
    assert got.returncode == 0, (source.name, got.stderr)
    assert got.stderr.decode() + got.stdout.decode() == _want(source, "--target", target), source.name


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize(
    "name",
    ["lex", "lexer", "parse", "parser", "smt", "smtcheck", "smtsat", "smtblast", "optproof", "proofcheck", "floatlit"],
)
def test_the_bootstrap_sources_are_pythons(x86_ir: list[str], name: str, target: str) -> None:
    """bootstrap/lex.cl, lexer.cl, parse.cl and parser.cl themselves: std.mem's vector copies
    (f32x8 on x86-64, u8x16 on aarch64), more than 64 variables (other_stmt: 265), a local struct's
    field held by value (&p.imports), a call to text() beside a variable named text (not a read of it);
    smt.cl and smtcheck.cl, the terms of the prover (#931), smtsat.cl and smtblast.cl its questions,
    optproof.cl and proofcheck.cl its symbolic run, floatlit.cl the bits of a float literal."""
    lib = ROOT / "src" / "cpu_lang" / "lib"
    source = ROOT / "bootstrap" / f"{name}.cl"
    args = [str(source), "--target", target, "--lib", str(lib)]
    got = subprocess.run([*x86_ir, *args], capture_output=True, check=False, timeout=120)
    assert got.returncode == 0, (source.name, got.stderr[:300])
    assert got.stderr.decode() + got.stdout.decode() == _want(source, "--target", target), source.name


def test_a_parallel_for_in_a_test_is_refused(tmp_path: Path, x86_ir: list[str]) -> None:
    """A test is not lowered, but parallel.rewrite makes a function of each parallel for in it
    (__parN): refused until written, never left out of the output (a spawn in a test is written:
    tests/data/bootstrap/ir/std/spawn_tests.cl)."""
    lib = ROOT / "src" / "cpu_lang" / "lib"
    path = tmp_path / "t.cl"
    path.write_text(
        "import std.thread\n\n"
        'test "t" {\n    var a: [u64; 8]\n'
        "    parallel(threads = 2) for (var i: u64 = 0; i < 8; i += 1) {\n        a[i] = i\n    }\n}\n"
    )
    got = subprocess.run([*x86_ir, str(path), "--lib", str(lib)], capture_output=True, check=False, timeout=60)
    assert got.returncode == 3, got.stdout[:200]
    assert got.stderr.startswith(b"ir : "), got.stderr


def test_a_stale_profile_is_refused(tmp_path: Path, x86_ir: list[str]) -> None:
    """pgo.apply: a function whose body changed since its profile is an error for Python, even with
    the same number of blocks (the hash of pgo._canon differs): refused, never applied."""
    data = ROOT / "tests" / "data" / "bootstrap" / "ir"
    path = tmp_path / "pgo_mix.cl"
    source = (data / "pgo_mix.cl").read_text()
    assert "            s += 1\n" in source
    path.write_text(source.replace("            s += 1\n", "            s += 2\n", 1))
    (tmp_path / "pgo_mix.profile").write_text((data / "pgo_mix.profile").read_text())
    res = CliRunner().invoke(app, ["ir", str(path)])
    assert res.exit_code != 0 and "a changé depuis son profil" in res.output
    got = subprocess.run([*x86_ir, str(path)], capture_output=True, check=False, timeout=60)
    assert got.returncode == 3, got.stdout[:200]
    assert got.stderr.decode().startswith("ir : pgo.apply : la fonction a changé"), got.stderr


ENTRY_ERRORS = [
    "@entry\nfn _start(argc: u64) {\n    if (argc > 3) {\n        return\n    }\n    syscall(60, argc)\n}\n",
    "@entry\nfn _start(argc: u32) {\n    syscall(60, 0)\n}\n",
    "@entry\nfn _start() -> u64 {\n    syscall(60, 0)\n}\n",
]


@pytest.mark.parametrize("k", range(len(ENTRY_ERRORS)))
def test_what_an_entry_cannot_be_is_refused(tmp_path: Path, x86_ir: list[str], k: int) -> None:
    """@entry (parser._check_entry): a return (nothing to return to), a result, parameters other
    than (argc: u64, argv, envp): an error for Python, refused by ir.cl, never lowered."""
    path = tmp_path / "e.cl"
    path.write_text(ENTRY_ERRORS[k])
    with pytest.raises(parser.ParseError):
        parser.parse(path.read_text(), base=path.parent)
    got = subprocess.run([*x86_ir, str(path)], capture_output=True, check=False, timeout=60)
    assert got.returncode == 3, got.stdout[:200]
    assert got.stderr.startswith(b"ir : "), got.stderr


IMPORTED_BOOL_ERRORS = [
    "fn f(n: u8) -> bool {\n    var c: bool = n\n    return c\n}\n",
    "fn f() -> bool {\n    return 2\n}\n",
]


@pytest.mark.parametrize("k", range(len(IMPORTED_BOOL_ERRORS)))
def test_bools_are_checked_in_files_with_imports(tmp_path: Path, x86_ir: list[str], k: int) -> None:
    """A file with imports: the rules of the bools hold for its own functions too (after the imports
    are read, p holds only the last module: the checks go over every module's functions)."""
    (tmp_path / "lib1.cl").write_text("fn helper(n: u64) -> u64 {\n    return n + 1\n}\n")
    path = tmp_path / "main.cl"
    path.write_text("import lib1\n\n" + IMPORTED_BOOL_ERRORS[k])
    got = subprocess.run([*x86_ir, str(path)], capture_output=True, check=False, timeout=60, cwd=tmp_path)
    assert got.returncode == 3, got.stdout[:200]
    assert got.stderr.startswith(b"ir : "), got.stderr
    assert got.stdout == b""


_GPR = ["rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi"] + [f"r{i}" for i in range(8, 16)]
_SEM_BITS = [
    *("dest_written", "dest_read", "writes_flags", "reads_flags", "zero_idiom"),
    *("ones_idiom", "address_only", "branch", "src_written"),
]


def _sem_code(sem: isa.Semantics) -> int:
    code = sum(1 << k for k, name in enumerate(_SEM_BITS) if getattr(sem, name))
    code |= sum(1 << (9 + a) for a in sem.arity)
    code |= sum(1 << (16 + _GPR.index(r)) for r in sem.implicit_reads)
    return code | sum(1 << (32 + _GPR.index(r)) for r in sem.implicit_writes)


def test_the_instruction_table_of_ir_cl_is_isa_s() -> None:
    """isa_table() in ir.cl: isa.TABLE written out (mnemonic=hex bits, in any order), what x_instr and raw_track
    read for an instruction written by hand. Regenerate it from here when isa.TABLE changes."""
    want = {m: f"{_sem_code(sem):x}" for m, sem in isa.TABLE.items() if " " not in m}
    source = (ROOT / "bootstrap" / "ir.cl").read_text()
    match = re.search(r'fn isa_table\(\) -> slice<u8> \{\n    return "([^"]*)"', source)
    assert match is not None
    got = dict(entry.split("=") for entry in match.group(1).split(",") if entry)
    assert got == want  # the order does not matter (the conditional jumps come from a set)
    locked = {m: f"{_sem_code(sem):x}" for m, sem in isa.TABLE.items() if " " in m}
    match = re.search(r'fn isa_table_lock\(\) -> slice<u8> \{\n    return "([^"]*)"', source)
    assert match is not None  # lock add...: what boolflags reads of an atomic instruction
    assert dict(entry.split("=") for entry in match.group(1).split(",") if entry) == locked


def _same_parse_error(path: Path, x86_ir: list[str]) -> None:
    """ir.cl writes a pass's ParseError as the CLI does (#1019): on stderr, wrapped, code 2."""
    with pytest.raises(parser.ParseError):
        parser.parse(path.read_text(), base=path.parent)
    res = CliRunner().invoke(app, ["ir", str(path)])
    assert res.exit_code == 2, res.output
    lib = str(ROOT / "src" / "cpu_lang" / "lib")
    got = subprocess.run([*x86_ir, str(path), "--lib", lib], capture_output=True, check=False, timeout=60)
    assert got.returncode == 2, got.stderr
    assert got.stdout == b""
    assert got.stderr.decode() == res.output


DEFER_ERRORS = [
    "fn f(x: u64) -> u64 {\n    defer {\n        return 1\n    }\n    return x\n}\n",
    "fn f(x: u64) -> u64 {\n    defer {\n        var t: u64 = 1\n    }\n    return x\n}\n",
    "fn f(x: u64) -> u64 {\n    while (x > 1) {\n        defer {\n            break\n        }\n    }\n"
    "    return x\n}\n",
    "fn f(x: u64) -> u64 {\n    defer {\n        defer g(1)\n    }\n    return x\n}\n",
    "fn f(x: u64) -> u64 {\n    defer {\n        g(1)\n    }\n    defer {\n        g(zz + b)\n    }\n"
    "    var zz: u64 = 1\n    var b: u64 = 2\n    return x\n}\n",
    "fn f(x: u64) -> u64 {\n    defer g(1)\n    return tail g(x)\n}\n",
    "fn f(x: u64) {\n    defer g(x)\n    goto (x) [a, b]\na:\n    return\nb:\n    return\n}\n",
]


@needs_cc
@pytest.mark.parametrize("k", range(len(DEFER_ERRORS)))
def test_defer_errors_are_pythons(tmp_path: Path, x86_ir: list[str], k: int) -> None:
    """What defer.py refuses (a return or a declaration in the body, a name declared after the
    defer, return tail, a goto in the function...): the same message, FILE:L:1: erreur: ... (as the CLI
    writes it)."""
    path = tmp_path / "e.cl"
    path.write_text("fn g(x: u64) -> u64 {\n    return x\n}\n\n" + DEFER_ERRORS[k])
    _same_parse_error(path, x86_ir)


NULL_ERRORS = sorted((ROOT / "tests" / "data" / "bootstrap" / "ir" / "null_errors").glob("*.cl"))


@needs_cc
@pytest.mark.parametrize("source", NULL_ERRORS, ids=lambda p: p.stem)
def test_null_errors_are_pythons(tmp_path: Path, x86_ir: list[str], source: Path) -> None:
    """What nulls.check refuses (a ?ptr indexed, given or converted before a test, a 0 given as a
    ptr, in a function or a test): the same message, FILE:L:1: erreur: ... (as the CLI writes it)."""
    path = tmp_path / "e.cl"
    path.write_text(source.read_text())
    _same_parse_error(path, x86_ir)


@pytest.mark.parametrize("source", NULL_ERRORS[:4], ids=lambda s: s.stem)
def test_null_errors_are_pythons_in_files_with_imports(tmp_path: Path, x86_ir: list[str], source: Path) -> None:
    """The same, in a file that imports a module: the error names the file, not the module read last
    (a module of the library: beside a local one, ir.cl refuses, #1019)."""
    path = tmp_path / "e.cl"
    path.write_text("import std.mem\n\n" + source.read_text())
    _same_parse_error(path, x86_ir)


POINTER_ERRORS = [
    "fn f(p: ptr<u32>, k: u64) -> u64 {\n    var q: ptr<u32> = p + k\n    return u64(q[0])\n}\n",
    "fn f(p: ptr<u32>, k: u64) -> u64 {\n    var q: ptr<u32> = p - (k + 1)\n    return u64(q[0])\n}\n",
    "fn f(p: ptr<u16>, q: ptr<u16>) -> u64 {\n    return u64(q - p)\n}\n",
    "fn f(k: u64) -> u64 {\n    var a: [u32; 4]\n    a[0] = 1\n    var q: ptr<u32> = a + 1\n    return u64(q[0])\n}\n",
    "fn g(q: ptr<u16>) -> u16 {\n    return q[1]\n}\n\nfn f(p: ptr<u32>) -> u16 {\n    return g(p)\n}\n",
    "fn f(p: ptr<u32>) -> ptr<u8> {\n    return p\n}\n",
    "fn f(p: ptr<u32>) -> u64 {\n    var w: ptr<u16> = p\n    return u64(w[1])\n}\n",
    "struct Pt {\n    x: u32\n    q: ptr<u16>\n}\n\nfn f(p: ptr<u64>) -> u64 {\n    var z: Pt\n    z.x = 1\n"
    "    z.q = p\n    return 0\n}\n",
    "fn g(q: ptr<u16>) -> u16 {\n    return q[1]\n}\n\nfn f() -> u64 {\n    var x: u64 = 3\n    return u64(g(&x))\n}\n",
]


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_pointer_errors_are_pythons(tmp_path: Path, x86_ir: list[str], target: str) -> None:
    """What pointers.check refuses (p + k, p - k, q - p, an array plus a number on a typed pointer;
    a ptr<A> given, returned, declared or put in a field where a ptr<B> is wanted): Python's
    message on stderr, wrapped as rich wraps it; &x given as a ptr<u8> stays allowed."""
    for k, source in enumerate(POINTER_ERRORS):
        path = tmp_path / f"p{k}.cl"
        path.write_text(source)
        got = subprocess.run([*x86_ir, str(path), "--target", target], capture_output=True, check=False, timeout=60)
        res = CliRunner().invoke(app, ["ir", str(path), "--target", target])
        assert res.exit_code != 0, k
        assert got.returncode == res.exit_code, (k, got.stderr)
        assert got.stderr.decode() + got.stdout.decode() == res.output, k


PARSE_ERRORS: dict[str, dict[str, str]] = {
    # the compiled file: a syntax error, a transformer's, a pass's (nulls, defer, @comptime)
    "syntax": {"g.cl": "fn main() -> u64 {\n    var x: u64 = 1 +\n    return x\n}\n"},
    "reserved": {"g.cl": "var calls: u64 = 0\n"},
    "line 100 (:100: is no emoji, #1022)": {"g.cl": "\n" * 99 + "fn f( -> u64 {\n}\n"},
    "nulls": {"g.cl": "import std.mem\n\nfn g(p: ?ptr<u64>) -> u64 {\n    return p[0]\n}\n"},
    "defer": {
        "g.cl": "fn g(a: u64) -> u64 {\n    var x: u64 = 0\n    defer x = x + 1\n    goto out\nout:\n    return a\n}\n"
    },
    "comptime": {"g.cl": "@comptime\nfn k(a: u64) -> u64 {\n    return a / 0\n}\n\nglobal T: [u64; 2] = |i| k(i)\n"},
    # #1021: a second @copy, a global without type, tls without type, lark's whole file before the
    # transformer (a syntax error further down first), a line `unsafe { stmt }` read without its braces
    "copy twice": {
        "g.cl": "fn f(a: u64) -> u64 {\n    var x: u64 = a\n    @copy\n    @copy\n    x = a\n    return x\n}\n"
    },
    "global without type": {"g.cl": "global deep.count\n\nfn f() -> u64 {\n    return 0\n}\n"},
    "const list without type": {"g.cl": "const T = [1, 2]\n"},
    "tls without type": {"g.cl": "tls var h\n"},
    "transformer then syntax": {
        "g.cl": "fn f(a: u64) -> u64 {\n    assert(a == 1)\n    return a\n}\n\nfn g( -> u64 {\n}\n"
    },
    "transformer alone": {"g.cl": "fn f(a: u64) -> u64 {\n    assert(a == 1)\n    return a\n}\n"},
    "one-line unsafe": {"g.cl": "fn f(p: ptr<u64>) -> u64 {\n    unsafe { p[0] = = 1 }  // x\n    return 0\n}\n"},
    # where lark stops, through its tables (lalr.cl, #1027): a keyword lark does not expect read as a
    # name by its contextual lexer, an error on the braces of a one-line unsafe (read without them)
    "for for": {"g.cl": "fn f() {\n    for for (var i: u64 = 0; i < 4; i += 1) {\n    }\n}\n"},
    "return then a blank line": {"g.cl": "fn f() -> u64 {\n    return\n\n    + 1\n}\n"},
    "var var": {"g.cl": "fn f() {\n    var var x: u64 = 0\n}\n"},
    "sum without in": {"g.cl": "fn f(n: u64) -> u64 {\n    return sum(i  0..n, i)\n}\n"},
    "the braces of a one-line unsafe": {
        "g.cl": "fn f(p: ptr<u64>) -> u64 {\n    unsafe { p[0] = p[1] + }\n    return 0\n}\n",
    },
    # an import chain: the error at its bottom, wrapped once per level by modules.resolve
    "nested syntax": {
        "g.cl": "\nimport a\n\nfn main() -> u64 {\n    return 0\n}\n",
        "a.cl": "import b\n\nfn h() -> u64 {\n    return 1\n}\n",
        "b.cl": "fn k( -> u64 {\n    return 2\n}\n",
    },
    "missing": {"g.cl": "import a\n", "a.cl": "\nimport std.nope\n"},
    "circular": {"g.cl": "import a\n", "a.cl": "import b\n", "b.cl": "import a\n"},
}

# a pass's error with a module read beside the file: Python's order and wrapping depend on the
# depth of the module, ir.cl refuses (code 3)
PARSE_REFUSED: dict[str, dict[str, str]] = {
    "nulls in an import": {
        "g.cl": "import a\n",
        "a.cl": "import b\n",
        "b.cl": "fn g(p: ?ptr<u64>) -> u64 {\n    return p[0]\n}\n",
    },
    "comptime beside an import": {
        "g.cl": "import a\n\n@comptime\nfn k(a: u64) -> u64 {\n    return a / 0\n}\n\nglobal T: [u64; 2] = |i| k(i)\n",
        "a.cl": "fn h() -> u64 {\n    return 1\n}\n",
    },
    "an unreached function of a local module, an error in it (#1025)": {
        "g.cl": "import a\n\nfn f() -> u64 {\n    return h()\n}\n",
        "a.cl": "fn h() -> u64 {\n    return 1\n}\n\nfn k() -> u64 {\n    return nope\n}\n",
    },
    "an error after a local module read (#1025)": {
        "g.cl": "import a\nimport b\n\nfn f() -> u64 {\n    return h()\n}\n",
        "a.cl": "fn h() -> u64 {\n    return 1\n}\n",
        "b.cl": "fn (\n",
    },
    "a call in a constant (#1020)": {
        "g.cl": "@comptime\nfn k(a: u64) -> u64 {\n    return a + 1\n}\n\nconst C: u64 = k(10)\n",
    },
}


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_parse_errors_are_pythons(tmp_path: Path, x86_ir: list[str], target: str) -> None:
    """A ParseError as cli._expanded writes it (#1019): on stderr, wrapped as rich wraps it, code 2;
    in an imported module, wrapped by modules.resolve (import m : /abs/m.cl:L: ...) at each level,
    module introuvable (a/b.cl), import circulaire (m.cl). A pass's error beside a module read
    from the file's folder, a call in a constant, a local module outside bootstrap/ with a function
    nothing reaches (which sema.analyze would check alone, #1025) are refused (code 3)."""
    lib = str(ROOT / "src" / "cpu_lang" / "lib")
    for k, (what, files) in enumerate([*PARSE_ERRORS.items(), *PARSE_REFUSED.items()]):
        folder = tmp_path / f"c{k}"
        folder.mkdir()
        for name, text in files.items():
            (folder / name).write_text(text)
        path = folder / "g.cl"
        args = [str(path), "--lib", lib, "--target", target]
        got = subprocess.run([*x86_ir, *args], capture_output=True, check=False, timeout=60)
        if what in PARSE_REFUSED:
            assert got.returncode == 3, (what, got.stdout[:300], got.stderr[:300])
            assert got.stderr.startswith(b"ir : "), (what, got.stderr)
            continue
        res = CliRunner().invoke(app, ["ir", str(path), "--target", target])
        assert res.exit_code == 2, (what, res.output)
        assert got.returncode == 2, (what, got.stderr)
        assert got.stdout == b"", what
        assert got.stderr.decode() == res.output, what


def _exempt_imports() -> list[tuple[Path, str]]:
    """(folder, name) of each module imported from bootstrap/ or tests/data/bootstrap/ir/."""
    fixtures = ROOT / "tests" / "data" / "bootstrap" / "ir"
    found: set[tuple[Path, str]] = set()
    for path in [*(ROOT / "bootstrap").glob("*.cl"), *fixtures.rglob("*.cl")]:
        for line in path.read_text().splitlines():
            if m := re.match(r"import ([\w.]+)", line):
                found.add((path.parent, m[1]))
    return sorted(found)


EXEMPT_IMPORTS = _exempt_imports()
_SEMA_CHECKED: dict[Path, Module] = {}  # a module imported from several places is analyzed once


@pytest.mark.skipif(
    not os.environ.get("CPU_LANG_SEMA_ALONE"), reason="lent : le job ir-cl le lance (CPU_LANG_SEMA_ALONE)"
)
@pytest.mark.parametrize(
    ("folder", "name"), EXEMPT_IMPORTS, ids=[f"{f.relative_to(ROOT)}:{n}" for f, n in EXEMPT_IMPORTS]
)
def test_exempt_modules_pass_sema_alone(folder: Path, name: str) -> None:
    """ir.cl takes the modules of bootstrap/ and of tests/data/bootstrap/ir/ as it takes the std
    (#1025): never analyzed alone, their unreached functions never lowered. So each module imported
    there must pass modules.resolve's check, its own sema.analyze (a ModuleError otherwise). Slow
    (lark and sema on ~30k lines): run by the ir-cl CI job, beside the builds of ir.cl."""
    parser.parse(f"import {name} as a\n", expand=False, base=folder, _loaded=_SEMA_CHECKED)


MODLOCAL = ROOT / "tests" / "data" / "bootstrap" / "modlocal"


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_a_local_module_is_refused_unless_all_reached(x86_ir: list[str], target: str) -> None:
    """Outside bootstrap/ and tests/data/bootstrap/ir/, a local module with a function nothing
    reaches is refused (#1025): Python checks it alone (here its error, import m : ...); one whose
    functions are all reached, without error, is compiled as Python compiles it."""
    lib = str(ROOT / "src" / "cpu_lang" / "lib")
    path = MODLOCAL / "unreached.cl"
    res = CliRunner().invoke(app, ["ir", str(path), "--target", target])
    assert res.exit_code == 2, res.output
    assert "import mods.half : " in res.output
    got = subprocess.run([*x86_ir, str(path), "--lib", lib, "--target", target], capture_output=True, check=False)
    assert got.returncode == 3, got.stderr
    assert got.stderr.startswith(b"ir : une fonction d'un module local que rien n'atteint"), got.stderr
    path = MODLOCAL / "reached.cl"
    res = CliRunner().invoke(app, ["ir", str(path), "--target", target])
    assert res.exit_code == 0, res.output
    got = subprocess.run([*x86_ir, str(path), "--lib", lib, "--target", target], capture_output=True, check=False)
    assert got.returncode == 0, got.stderr
    assert got.stdout.decode() == res.output


NARROW_ERRORS = sorted((ROOT / "tests" / "data" / "bootstrap" / "ir" / "narrow_errors").glob("*.cl"))


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("source", NARROW_ERRORS, ids=lambda p: p.stem)
def test_narrow_errors_are_pythons(tmp_path: Path, x86_ir: list[str], source: Path, target: str) -> None:
    """What narrow.check refuses (an overflow of a narrow integer whose lost bits are read: by >>, /,
    %, min, a comparison, a select's test, a wider conversion, a narrow parameter), in a function,
    a test, an instance, a closure: Python's message on stderr and its code (#745, #983)."""
    path = tmp_path / source.name
    path.write_text(source.read_text())
    lib = str(ROOT / "src" / "cpu_lang" / "lib")
    got = subprocess.run(
        [*x86_ir, str(path), "--lib", lib, "--target", target], capture_output=True, check=False, timeout=60
    )
    res = CliRunner().invoke(app, ["ir", str(path), "--target", target])
    assert res.exit_code == 2, res.output
    assert got.returncode == res.exit_code, got.stderr
    assert got.stderr.decode() + got.stdout.decode() == res.output


@needs_cc
def test_a_constant_out_of_its_type_is_refused(tmp_path: Path, x86_ir: list[str]) -> None:
    """exprs.check: a constant outside a type of less than 64 bits is an error of the x86-64 lowering
    (the statement dropped, the lowering goes on): not written yet, refused (#983); aarch64 takes it."""
    path = tmp_path / "k.cl"
    path.write_text("fn f(y: u32) -> u64 {\n    var p: u32 = y - 5000000000\n    return u64(p)\n}\n")
    assert CliRunner().invoke(app, ["ir", str(path)]).exit_code == 1
    got = subprocess.run([*x86_ir, str(path)], capture_output=True, check=False, timeout=60)
    assert got.returncode == 3, got.stdout[-400:]
    assert got.stderr.startswith(b"ir : exprs.check : 5000000000 hors de l'intervalle de u32"), got.stderr
    assert got.stdout == b""


@pytest.mark.parametrize("body", ["z &= y", "z = z >> 1"])
def test_a_checked_narrow_unsigned_operation_is_refused_on_aarch64(
    tmp_path: Path, x86_ir: list[str], body: str
) -> None:
    """aarch64.turn asks self.checking("-", t) before its own tests: under overflow(check), any
    unsigned 8 or 16-bit operation that reaches it is an error for Python, refused by ir.cl."""
    path = tmp_path / "c.cl"
    path.write_text(
        "@overflow(check)\nfn f(b: u64) -> u64 {\n    var y: u16 = u16(b)\n    var z: u16 = 3\n"
        f"    {body}\n    return u64(z)\n}}\n"
    )
    assert CliRunner().invoke(app, ["ir", str(path), "--target", "aarch64"]).exit_code == 1
    got = subprocess.run([*x86_ir, str(path), "--target", "aarch64"], capture_output=True, check=False, timeout=60)
    assert got.returncode == 3, got.stdout[-400:]
    assert got.stderr.startswith(b"ir : overflow(check) sur un entier de 8 ou 16 bits"), got.stderr


VIEWS = [
    "fn f(p: ptr<u64>) -> u64 {\n    var d: ptr<u64> = p\n    return d[1]\n}\n",
    "fn f(p: ptr<u64>, i: u64) -> u64 {\n    var d: ptr<u64> = &p[i]\n    return d[1]\n}\n",
    "fn f(p: ptr<u64>, n: u64) -> u64 {\n    var e: ptr<u32> = ptr<u32>(u64(p) + n - 16)\n    return u64(e[0])\n}\n",
    "fn f(p: ptr<u8>) -> u64 {\n    var d: ptr<u8> = p\n    d[0] = 3\n    return u64(d[1])\n}\n",
    # ptr<ptr<u8>> : des adresses, pas des nombres (views._scalar) : pas une vue (#977)
    "fn f(p: ptr<ptr<u8>>) -> u64 {\n    var e: ptr<ptr<u8>> = p\n    var s: u64 = u64(e[3])\n    return s\n}\n",
]


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_views_are_pythons(tmp_path: Path, x86_ir: list[str], target: str) -> None:
    """A pointer that only names a place of another: folded into the accesses as views.fold does
    (aliased on aarch64 when it costs less there), never lowered as an ordinary variable."""
    for k, source in enumerate(VIEWS):
        path = tmp_path / f"v{k}.cl"
        path.write_text(source)
        got = subprocess.run([*x86_ir, str(path), "--target", target], capture_output=True, check=False, timeout=60)
        assert got.returncode == 0, (k, got.stderr)
        assert got.stderr.decode() + got.stdout.decode() == _want(path, "--target", target), k


@needs_cc
def test_the_soft_floats_are_ieee_doubles(tmp_path: Path) -> None:
    """fields.promote weighs fields with Python floats (8.0 per loop, @branch(taken) as m / 10^k, 0.01
    when @cold, Neumaier sums): ir.cl computes them on u64 bit patterns, rounded to nearest even. Its
    module, pasted into a bench, must give Python's bits for +, -, *, /, f64(u64) and <, subnormals,
    ties and overflows (refused) included."""
    ir_source = (ROOT / "bootstrap" / "ir.cl").read_text()
    start = ir_source.index("// --- un f64 logiciel")
    module = ir_source[start : ir_source.index("// sum() de Python", start)]
    module = re.sub(r"fn sf_overflow\(\) -> u64 \{.*?\n\}\n", "", module, flags=re.S)
    bench = (ROOT / "tests" / "data" / "bootstrap" / "softfloat_bench.cl").read_text()
    path = tmp_path / "bench.cl"
    path.write_text(bench.replace("// MODULE\n", module))
    exe = tmp_path / "bench"
    res = CliRunner().invoke(app, ["build", str(path), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    out = subprocess.run([str(exe)], capture_output=True, check=True, timeout=60).stdout.decode()

    def value(h: str) -> float:
        return float(struct.unpack("<d", struct.pack("<Q", int(h, 16)))[0])

    def bits(x: float) -> int:
        return int(struct.unpack("<Q", struct.pack("<d", x))[0])

    lines = out.splitlines()
    assert len(lines) == 100000
    for line in lines:
        op, a, b, r, lt = line.split()
        x, y = value(a), value(b)
        want: float | None
        try:
            want = [x + y, x - y, x * y, x / y if y else None, float(int(b, 16))][int(op)]
        except ZeroDivisionError, OverflowError:
            want = None
        if want is None or math.isnan(want) or math.isinf(want):
            assert int(r, 16) == 0x7FF8DEAD00000000, line
            continue
        assert int(r, 16) == bits(want), line
        if op != "4":
            assert lt == ("1" if x < y else "0"), line


UNARMED_MATCH = """enum Kind {
    One
    Two
}

fn armed(n: u64, k: Kind) -> u64 {
    var r: u64 = 0
    match (k) {
        Kind.One => {
            r = 1
        }
        Kind.Two => {
            r = 2
        }
    }
    return r + n
}
"""


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_a_match_on_an_enum_without_else_is_refused(tmp_path: Path, x86_ir: list[str], target: str) -> None:
    """#950: every variant has an arm, but a value outside the enum (read in memory, computed) would
    take none: an error for Python (enums.check_matches, #264), refused by ir.cl, never lowered.
    With `else`, both lower it."""
    path = tmp_path / "m.cl"
    path.write_text(UNARMED_MATCH)
    said = CliRunner().invoke(app, ["ir", str(path), "--target", target])
    assert said.exit_code == 1 and "ne prendrait aucun bras" in said.output, said.output
    got = subprocess.run([*x86_ir, str(path), "--target", target], capture_output=True, check=False, timeout=60)
    assert got.returncode == 3, got.stdout[:200]
    assert got.stderr.startswith(b"ir : "), got.stderr
    assert got.stdout == b""
    path.write_text(UNARMED_MATCH.replace("        Kind.Two => {", "        else => {"))
    said = CliRunner().invoke(app, ["ir", str(path), "--target", target])
    assert said.exit_code == 0, said.output
    got = subprocess.run([*x86_ir, str(path), "--target", target], capture_output=True, check=False, timeout=60)
    assert got.returncode == 0, got.stderr
    assert got.stdout.decode() == said.stdout


REGISTER_NAMED = "fn f(n: u64) -> u64 {\n    var si: u64 = n + 1\n    return si\n}\n"


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_a_variable_named_like_a_register(tmp_path: Path, x86_ir: list[str], target: str) -> None:
    """#953: on x86, `var si` is an error for Python (sema.bind: a register's name), refused by
    ir.cl, never lowered; aarch64 has no register named si: both lower it, the same way."""
    path = tmp_path / "r.cl"
    path.write_text(REGISTER_NAMED)
    said = CliRunner().invoke(app, ["ir", str(path), "--target", target])
    got = subprocess.run([*x86_ir, str(path), "--target", target], capture_output=True, check=False, timeout=60)
    if target == "x86_64":
        assert said.exit_code == 1 and "est un nom de registre" in said.output, said.output
        assert got.returncode == 3, got.stdout[:200]
        assert got.stderr.startswith(b"ir : "), got.stderr
        assert got.stdout == b""
    else:
        assert said.exit_code == 0, said.output
        assert got.returncode == 0, got.stderr
        assert got.stdout.decode() == said.stdout


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("name,line", UNTRIED, ids=[f"{n}:{k}" for n, k in UNTRIED])
def test_opt_errors_without_try_are_pythons(
    tmp_path: Path, x86_ir: list[str], name: str, line: int, target: str
) -> None:
    """The texts each pass gives under try(...), now an error of its own: FILE:L: erreur: @opt(p) :
    why, code 1, as opt.py writes it."""
    lines = (ROOT / "tests" / "data" / "bootstrap" / "ir" / name).read_text().split("\n")
    assert "try(" in lines[line - 1] and lines[line - 1].lstrip().startswith(("@opt", "opt(")), lines[line - 1]
    path = tmp_path / "untried.cl"
    path.write_text("\n".join([*lines[: line - 1], _untried(lines[line - 1]), *lines[line:]]))
    lib = ROOT / "src" / "cpu_lang" / "lib"
    res = CliRunner().invoke(app, ["ir", str(path), "--target", target])
    assert res.exit_code == 1, res.output
    args = [str(path), "--target", target, "--lib", str(lib)]
    got = subprocess.run([*x86_ir, *args], capture_output=True, check=False, timeout=60)
    assert got.returncode == 1, (name, line, got.stderr[-400:])
    assert got.stderr.decode() + got.stdout.decode() == res.output, (name, line)


UNPROVEN_OBLIGATIONS = [
    # a call whose obligation k < x.len nothing proves (slices.obligations)
    "fn get(a: slice<f32>, i: { i < a.len }) -> f32 {\n    return a[i]\n}\n\n"
    "fn f(x: slice<f32>, k: u64) -> f32 {\n    return get(x, k)\n}\n",
    # a refined result a return does not prove (slices.written_goals)
    "fn f(a: slice<u64>, e: u64) -> r: { r < a.len } {\n    return e\n}\n",
    # k < x.len known, k + 1 < x.len is not
    "fn get(a: slice<f32>, i: { i < a.len }) -> f32 {\n    return a[i]\n}\n\n"
    "fn f(x: slice<f32>, k: u64) -> f32 {\n    if (k < x.len) {\n        return get(x, k + 1)\n    }\n"
    "    return 0.0\n}\n",
    # k < x.len tested, then k written: the fact is gone
    "fn get(a: slice<f32>, i: { i < a.len }) -> f32 {\n    return a[i]\n}\n\n"
    "fn f(x: slice<f32>, k: u64) -> f32 {\n    if (k < x.len) {\n        k = k + 1\n        return get(x, k)\n"
    "    }\n    return 0.0\n}\n",
]


REFINED_GET = "fn get(a: slice<f32>, i: { i < a.len }) -> f32 {\n    return a[i]\n}\n\n"
PROVEN_OBLIGATIONS = {
    "tested in an if": REFINED_GET
    + (
        "fn f(x: slice<f32>, k: u64) -> f32 {\n    if (k < x.len) {\n"
        "        return get(x, k)\n    }\n    return 0.0\n}\n"
    ),
    "an if above that returns": REFINED_GET
    + (
        "fn f(x: slice<f32>, k: u64) -> f32 {\n    if (x.len <= k) {\n"
        "        return 0.0\n    }\n    return get(x, k)\n}\n"
    ),
    "nested ifs, an argument k - 1": REFINED_GET
    + (
        "fn f(x: slice<f32>, k: u64) -> f32 {\n    if (k >= 1) {\n"
        "        if (k <= x.len) {\n            return get(x, k - 1)\n        }\n    }\n"
        "    return 0.0\n}\n"
    ),
    "the caller's own refinement": REFINED_GET
    + ("fn g(a: slice<f32>, i: { i < a.len }) -> f32 {\n    return get(a, i) + 1.0\n}\n"),
    "a refined result, each return": (
        "fn find(a: slice<u64>, e: u64) -> r: { r <= a.len } {\n    if (e < a.len) {\n"
        "        return e\n    }\n    return 0\n}\n"
    ),
    "the contrary of || after a return": REFINED_GET
    + (
        "fn f(x: slice<f32>, k: u64, j: u64) -> f32 {\n    if (k >= x.len || j > k) {\n"
        "        return 0.0\n    }\n    return get(x, k) + get(x, j)\n}\n"
    ),
    "&&, three calls": REFINED_GET
    + (
        "fn f(x: slice<f32>, k: u64) -> f32 {\n    var s: f32 = 0.0\n"
        "    if (k < x.len && k >= 2) {\n"
        "        s = get(x, k) + get(x, k - 2) + get(x, 0)\n    }\n    return s\n}\n"
    ),
    "the else of an if": REFINED_GET
    + (
        "fn f(x: slice<f32>, k: u64) -> f32 {\n    if (k >= x.len) {\n"
        "        return 0.0\n    } else {\n        return get(x, k)\n    }\n"
        "    return 1.0\n}\n"
    ),
}


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("case", list(PROVEN_OBLIGATIONS))
def test_a_proven_obligation_lowers_as_python(tmp_path: Path, x86_ir: list[str], case: str, target: str) -> None:
    """#954: the obligations Fourier-Motzkin proves from the facts ir.cl keeps (the refinements of
    the caller, the tests of the ifs around, of an if above that leaves; atoms, unsigned names never
    written): proven by Python too, the same IR (outside bounds(check) a proof costs nothing)."""
    path = tmp_path / "o.cl"
    path.write_text(PROVEN_OBLIGATIONS[case])
    said = CliRunner().invoke(app, ["ir", str(path), "--target", target])
    assert said.exit_code == 0, said.output
    got = subprocess.run([*x86_ir, str(path), "--target", target], capture_output=True, check=False, timeout=60)
    assert got.returncode == 0, got.stderr
    assert got.stdout.decode() == said.stdout


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("k", range(len(UNPROVEN_OBLIGATIONS)))
def test_an_unproven_obligation_is_refused(tmp_path: Path, x86_ir: list[str], k: int, target: str) -> None:
    """#968, #954: an obligation of a refinement nothing proves is an error for Python; ir.cl, which
    proves only by Fourier-Motzkin on a part of Python's facts, refuses it (never lowered)."""
    path = tmp_path / "o.cl"
    path.write_text(UNPROVEN_OBLIGATIONS[k])
    said = CliRunner().invoke(app, ["ir", str(path), "--target", target])
    assert said.exit_code != 0 and "non prouvée" in said.output, said.output
    got = subprocess.run([*x86_ir, str(path), "--target", target], capture_output=True, check=False, timeout=60)
    assert got.returncode == 3, got.stdout[:200]
    assert got.stderr.startswith(b"ir : "), got.stderr


UNPORTED_SYNTAX = {
    "copy": (
        "struct Big {\n    a: u64\n    b: u64\n}\n\nfn f(v: Big copy) -> u64 {\n    v.a = v.a + 1\n    return v.a\n}\n"
    ),
    "in_register": "fn f() -> u64 {\n    var q: u64 in rdx = 0\n    return q\n}\n",
    "match_assume": (
        "enum Op {\n    A\n    B\n}\n\nfn f(op: Op) -> u64 {\n    match assume (op) {\n"
        "        Op.A => {\n            return 1\n        }\n        Op.B => {\n            return 2\n        }\n"
        "    }\n    return 0\n}\n"
    ),
    "align": "fn first(a: ptr<f32> align 32, n: u64) -> f32 {\n    return a[0]\n}\n",
    "expect_struct": (
        "@expect(padding == 0)\nstruct Item {\n    a: u64\n    b: u64\n}\n\n"
        "fn f(p: ptr<Item>) -> u64 {\n    return p[0].a\n}\n"
    ),
    "distinct": "type Meters = distinct f32\n\nfn f(x: Meters) -> Meters {\n    return x\n}\n",
    "array_size": "import m\n\nfn f() -> u64 {\n    var a: [u64; M_N * 2]\n    a[0] = 1\n    return a[0]\n}\n",
    "size_of": "struct MOne {\n    a: u64\n}\n\nconst S: u64 = size_of(MOne)\n\nfn f() -> u64 {\n    return S\n}\n",
}


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("form", list(UNPORTED_SYNTAX))
def test_a_form_python_reads_is_refused_not_a_syntax_error(
    tmp_path: Path, x86_ir: list[str], form: str, target: str
) -> None:
    """#971: Python accepts these forms and ir.cl does not lower them yet: it refuses them (code 3),
    never a syntax error on a valid program. parser.cl reads the first six (parse.cl writes them as
    Python does, forms.cl); a computed array size and size_of in a const are refused while read."""
    path = tmp_path / "f.cl"
    path.write_text(UNPORTED_SYNTAX[form])
    (tmp_path / "m.cl").write_text("const M_N = 4\n")
    if form != "in_register" or target == "x86_64":  # rdx: an x86 register, an error on aarch64
        said = CliRunner().invoke(app, ["ir", str(path), "--target", target])
        assert said.exit_code == 0, said.output
    got = subprocess.run([*x86_ir, str(path), "--target", target], capture_output=True, check=False, timeout=60)
    assert got.returncode == 3, got.stdout[:300]
    assert got.stderr.startswith(b"ir : ") and b"(pas encore)" in got.stderr, got.stderr
    assert got.stdout == b""


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_a_refined_parameter_written_is_refused(tmp_path: Path, x86_ir: list[str], target: str) -> None:
    """#954: `k: { k < x.len }` then k written: an error for Python (the names of a refinement stay
    fixed), even with no call to prove; ir.cl refuses it, never lowered."""
    path = tmp_path / "w.cl"
    path.write_text("fn f(x: slice<u64>, k: { k < x.len }) -> u64 {\n    k = k + 1\n    return k\n}\n")
    said = CliRunner().invoke(app, ["ir", str(path), "--target", target])
    assert said.exit_code != 0 and "il reste fixe" in said.output, said.output
    got = subprocess.run([*x86_ir, str(path), "--target", target], capture_output=True, check=False, timeout=60)
    assert got.returncode == 3, got.stdout[:200]
    assert got.stderr.startswith(b"ir : "), got.stderr
    assert got.stdout == b""
