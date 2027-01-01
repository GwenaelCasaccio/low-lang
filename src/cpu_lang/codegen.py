"""IR -> GNU assembler source (Intel syntax)."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from cpu_lang import dwarf, sizes
from cpu_lang.ir import (
    ImmOp,
    IrFunction,
    IrInstr,
    IrLabel,
    IrLoop,
    IrNode,
    IrOperand,
    LabelOp,
    Layout,
    MemOp,
    Program,
    RegOp,
)
from cpu_lang.syntax import Global


def _mem(m: MemOp) -> str:
    parts: list[str] = []
    if m.segment is not None:  # fs:[0]: where the thread's block starts (#192)
        return f"{m.size + ' ptr ' if m.size else ''}{m.segment}:[{m.disp}]"
    if m.symbol is not None and m.base not in (None, "rip"):  # [rax + x@tpoff]
        return f"{m.size + ' ptr ' if m.size else ''}[{m.base} + {m.symbol}]"
    if m.symbol is not None:
        disp = f" {'-' if m.disp < 0 else '+'} {abs(m.disp)}" if m.disp else ""
        prefix = f"{m.size} ptr " if m.size else ""
        return f"{prefix}[rip + {m.symbol}{disp}]"
    if m.base:
        parts.append(m.base)
    if m.index:
        parts.append(m.index if m.scale == 1 else f"{m.index}*{m.scale}")
    text = " + ".join(parts)
    if m.disp or not parts:
        sign = "-" if m.disp < 0 else "+"
        text = f"{text} {sign} {abs(m.disp)}" if parts else str(m.disp)
    prefix = f"{m.size} ptr " if m.size else ""
    return f"{prefix}[{text}]"


def operand(op: IrOperand) -> str:
    match op:
        case RegOp(name):
            return name
        case MemOp():
            return _mem(op)
        case ImmOp(value):
            return str(value)
        case LabelOp(label, extern):
            return f"{label}@PLT" if extern else label  # through the PLT: the library is loaded at run time


def instr_text(i: IrInstr) -> str:
    ops = ", ".join(operand(o) for o in i.operands)
    return f"{i.mnemonic} {ops}".rstrip()


type Marker = Callable[[IrInstr], str | None]


class _Cfi:
    """Call frame information (.cfi_*), for gdb and perf to unwind the stack: where the
    caller's frame is (CFA = rsp + offset) and where the callee-saved registers were pushed.
    Followed instruction by instruction: push, pop, sub / add rsp; after a `ret` followed by
    more code (an early return has its own epilogue), the state of the body comes back."""

    def __init__(self) -> None:
        self.offset = 8  # the call pushed the return address
        self.saved: dict[str, int] = {}  # register -> its slot, from the CFA
        self.body: tuple[int, dict[str, int], str] | None = None  # state after the prologue
        self.reg = "rsp"  # #373: rbp once a dynamic frame set it (CFA = rbp + offset)

    def after(self, i: IrInstr) -> list[str]:
        m, ops = i.mnemonic, i.operands
        out: list[str] = []
        if m == "push":
            self.offset += 8
            out.append("    .cfi_adjust_cfa_offset 8")
            if isinstance(ops[0], RegOp) and ops[0].info.canonical not in self.saved:
                self.saved[ops[0].info.canonical] = -self.offset
                out.append(f"    .cfi_offset {ops[0].info.canonical}, {-self.offset}")
        elif m == "pop":
            self.offset -= 8
            out.append("    .cfi_adjust_cfa_offset -8")
            if isinstance(ops[0], RegOp) and self.saved.pop(ops[0].info.canonical, None) is not None:
                out.append(f"    .cfi_restore {ops[0].info.canonical}")
        elif (
            m in ("sub", "add")
            and isinstance(ops[0], RegOp)
            and ops[0].info.canonical == "rsp"
            and isinstance(ops[1], ImmOp)
        ):
            if self.reg == "rsp":
                delta = ops[1].value if m == "sub" else -ops[1].value
                self.offset += delta
                out.append(f"    .cfi_adjust_cfa_offset {delta}")
        elif (
            m == "mov"
            and len(ops) == 2
            and isinstance(ops[0], RegOp)
            and isinstance(ops[1], RegOp)
            and {ops[0].info.canonical, ops[1].info.canonical} == {"rsp", "rbp"}
        ):
            self.reg = ops[0].info.canonical  # mov rbp, rsp: the CFA from rbp (#373); mov rsp, rbp: back
            out.append(f"    .cfi_def_cfa_register {self.reg}")
        return out

    def mark_body(self) -> None:
        if self.body is None:
            self.body = (self.offset, dict(self.saved), self.reg)

    def resume(self) -> list[str]:
        """After a ret: the next instruction is reached by a jump from the body."""
        offset, saved, reg = self.body if self.body is not None else (8, {}, "rsp")
        out = [f"    .cfi_def_cfa_register {reg}"] if reg != self.reg else []
        out += [f"    .cfi_def_cfa_offset {offset}"] if offset != self.offset else []
        out += [f"    .cfi_offset {r}, {o}" for r, o in saved.items() if self.saved.get(r) != o]
        self.offset, self.saved, self.reg = offset, dict(saved), reg
        return out


def _emit(
    nodes: list[IrNode],
    out: list[str],
    mark: Marker | None = None,
    *,
    debug: int | None = None,
    entry: int = 0,
    loop_ends: bool = False,
    loop_align: int = 1 << 4,
) -> None:
    """`debug`: number of the source file (`.file N`) for the `.loc` lines, None: none.
    `entry`: line of the prologue (the function's line: pushes, frame, entry copies).
    `loop_ends`: a label `<loop label>_end` after each loop body (profile: address ranges), and
    `<loop label>_back<k>` before each jump back to its start (profile: the iterations)."""
    previous: list[IrInstr | None] = [None]
    loops: list[tuple[IrLoop, list[int]]] = []  # the loops being written, innermost last: back-edges so far
    prologue = [True]
    cfi = _Cfi() if debug is not None else None
    after_ret = [False]

    def walk(nodes: list[IrNode]) -> None:
        for n in nodes:
            if isinstance(n, IrLoop):
                out.append(f"    .p2align {loop_align.bit_length() - 1}")
                out.append(f"{n.label}:")
                loops.append((n, [0]))
                walk(n.body)
                loops.pop()
                if loop_ends:
                    out.append(f"{n.label}_end:")
            elif isinstance(n, IrLabel):
                out.append(f"{n.name}:")
            else:
                prev = previous[0]
                if n.origin is not None and (prev is None or (prev.origin, prev.line) != (n.origin, n.line)):
                    out.append(f"    # {n.line}: {n.origin}")  # the expression, above its instructions
                if debug is not None and (prev is None or prev.line != n.line):
                    # DWARF line table: gdb steps through the .cl source. prologue_end: the
                    # pushes and the entry copies are done, the variables are in their places
                    # (gdb stops there for `break f`)
                    end = prologue[0] and n.line != entry
                    out.append(f"    .loc {debug} {n.line}" + (" prologue_end" if end else ""))
                    prologue[0] = prologue[0] and not end
                    if end and cfi is not None:
                        cfi.mark_body()
                if cfi is not None and after_ret[0]:
                    out.extend(cfi.resume())
                    after_ret[0] = False
                previous[0] = n
                if mark is not None and (name := mark(n)) is not None:
                    out.append(f"{name}:")
                # a goto's dispatch (jmp to the next handler) is an iteration too, as for the simulator
                if loop_ends and loops and (loops[-1][0].is_back_edge(n) or (n.dispatch and n.mnemonic == "jmp")):
                    loop, count = loops[-1]
                    out.append(f"{loop.label}_back{count[0]}:")
                    count[0] += 1
                out.append(f"    {instr_text(n):<44} # {n.line}: {n.source}")
                if cfi is not None:
                    out.extend(cfi.after(n))
                    after_ret[0] = n.mnemonic in ("ret", "jmp")  # what follows is reached by a jump from the body

    walk(nodes)


LOOP_ALIGN_LOG2 = 4  # loops start on a 16-byte boundary


def functions_asm(fns: list[IrFunction], mark: Marker | None = None) -> str:
    """Some functions alone, each aligned on 64 bytes like `generate` does, optionally with
    a label before chosen instructions (to measure the layout)."""
    out = ["    .intel_syntax noprefix", "    .text"]
    for fn in fns:
        out += ["    .p2align 6", f"{fn.name}:"]
        _emit(fn.body, out, mark, loop_align=fn.loop_align)
        out += jump_tables(fn)
    return "\n".join([*out, ""])


def generate(
    program: Program,
    source_name: str = "<input>",
    *,
    debug: str | None = None,
    check_align: bool = False,
    loop_ends: bool = False,
    races: bool = False,
) -> str:
    """`debug`: path of the source, for `.file` / `.loc` (line info read by gdb, perf annotate).

    `loop_ends` (cpu-lang profile): a label after each loop, its address range read back with nm.

    `check_align` (cpu-lang test): each `p: ptr<T> align N` is tested at the entry, before
    anything else (`test rdi, N-1` only writes flags, dead there); a misaligned address jumps
    to `cl_misaligned(line, N, address)`, given by the test harness, which reports and exits."""
    if program.target == "aarch64":
        from cpu_lang import a64emit  # noqa: PLC0415 - it builds on codegen (spawn_code, data_sections)

        return a64emit.generate(program, source_name, debug=debug, check_align=check_align)
    out = [f"# generated by cpu-lang from {source_name}", "    .intel_syntax noprefix", "    .text"]
    files: dict[str, int] = {}  # source file -> its number: an imported function has the lines of its own file
    plans: dict[str, dwarf.Plan] = {}  # where each variable is valid (debug)
    if debug is not None:
        for path in [debug, *(os.path.realpath(f.source) for f in program.functions if f.source)]:
            if path not in files:
                files[path] = len(files) + 1
                out.append(f"    .file {files[path]} {_quoted(path)}")
    for f in program.functions:
        out += ["", f"    .globl {f.name}", f"    .type {f.name}, @function", "    .p2align 6", f"{f.name}:"]
        if f.instance is not None:
            out.append(f"    # instance de {f.instance}")
        out += [f"    # {note}" for note in f.fused]
        out += [f"    # {b} : noalias, déduit de mut (emprunt exclusif, vérifié à chaque appel)" for b in f.borrows]
        if debug is not None:
            out.append("    .cfi_startproc")
            # the callee does not preserve these (System V): in the caller's frame, gdb says
            # <not saved> rather than show what the callee left there
            out += [f"    .cfi_undefined {r}" for r in dwarf.CFI_UNDEFINED]
        stubs = _align_checks(f, out) if check_align else []
        number = files.get(os.path.realpath(f.source) if f.source else debug or "")
        mark: Marker | None = None
        if debug is not None:
            plans[f.name] = dwarf.plan(f)
            marks = plans[f.name].marks
            mark = lambda i, m=marks: m.get(id(i))  # noqa: E731
        _emit(f.body, out, mark, debug=number, entry=f.line, loop_ends=loop_ends, loop_align=f.loop_align)
        out += stubs
        if debug is not None:
            out.append(f"{dwarf.end_label(f)}:")  # high_pc of the function for gdb
            out.append("    .cfi_endproc")
        out += jump_tables(f)
        out.append(f"    .size {f.name}, .-{f.name}")
    structs = sizes.table(program.structs)
    out += spawn_code("x86_64", out, program.globals, structs, races=races)
    out += data_sections(program.globals, structs)
    if debug is not None and program.functions:
        out += dwarf.sections(program, files, debug, plans)  # functions and variables: gdb `print acc`
    out += ["", '    .section .note.GNU-stack,"",@progbits', ""]
    return "\n".join(out)


# cl_clone3 (exprs.CL_CLONE3): clone3 (clone if the kernel, or qemu-user, says ENOSYS), then in the
# thread, on its own stack, the function and its six arguments laid there by std.thread
# (thread_make), the call, and exit (the thread alone: the kernel then writes 0 to its id and wakes
# whoever waits on it, futex); pinned (#205), it first gives itself the mask std.thread laid
SPAWN_CODE = {
    "x86_64": [
        "    # clone3 (#190) : rdi = struct clone_args, rsi = sa taille ; le thread repart d'ici sur sa",
        "    # propre pile : la fonction et ses six arguments y sont posés (std.thread, thread_make)",
        "    mov esi, 88",
        "    mov eax, 435",
        "    syscall",
        "    cmp rax, -38                                 # ENOSYS (qemu-user) : clone, les mêmes champs",
        "    jne .Lcl_clone3_cloned",
        "    mov r8, rdi",
        "    mov rdi, [r8]",
        "    mov rsi, [r8 + 40]",
        "    add rsi, [r8 + 48]",
        "    mov rdx, [r8 + 24]",
        "    mov r10, [r8 + 16]",
        "    mov r8, [r8 + 56]",
        "    mov eax, 56",
        "    syscall",
        ".Lcl_clone3_cloned:",
        "    test rax, rax",
        "    jnz .Lcl_clone3_parent",
        "    mov rdx, [rsp + 56]                          # pin (#205) : le masque, ou 0",
        "    test rdx, rdx",
        "    jz .Lcl_clone3_go",
        "    xor edi, edi                                 # sched_setaffinity(lui-même) : il migre ici",
        "    mov esi, 128",
        "    mov eax, 203",
        "    syscall",
        ".Lcl_clone3_go:",
        "    pop rdi",
        "    pop rsi",
        "    pop rdx",
        "    pop rcx",
        "    pop r8",
        "    pop r9",
        "    pop r11",
        "    pop rax",
        "    call r11                                     # la pile alignée sur 16 : son sommet",
        "    mov eax, 60                                  # exit : ce thread seul",
        "    xor edi, edi",
        "    syscall",
        ".Lcl_clone3_parent:",
        "    ret",
    ],
    "aarch64": [
        "    // clone3 (#190) : x0 = struct clone_args, x1 = sa taille ; le thread repart d'ici sur sa",
        "    // propre pile : la fonction et ses six arguments y sont posés (std.thread, thread_make)",
        "    mov x9, x0",
        "    mov x1, #88",
        "    mov x8, #435",
        "    svc #0",
        "    cmn x0, #38                                  // ENOSYS (qemu-user) : clone, les mêmes champs",
        "    b.ne .Lcl_clone3_cloned",
        "    ldr x0, [x9]",
        "    ldp x1, x10, [x9, #40]",
        "    add x1, x1, x10",
        "    ldr x2, [x9, #24]",
        "    ldr x3, [x9, #56]",
        "    ldr x4, [x9, #16]",
        "    mov x8, #220",
        "    svc #0",
        ".Lcl_clone3_cloned:",
        "    cbnz x0, .Lcl_clone3_parent",
        "    ldr x2, [sp, #56]                            // pin (#205) : le masque, ou 0",
        "    cbz x2, .Lcl_clone3_go",
        "    mov x1, #128                                 // sched_setaffinity(lui-même) : il migre ici",
        "    mov x8, #122",
        "    svc #0",
        ".Lcl_clone3_go:",
        "    ldp x0, x1, [sp]",
        "    ldp x2, x3, [sp, #16]",
        "    ldp x4, x5, [sp, #32]",
        "    ldr x9, [sp, #48]",
        "    add sp, sp, #64",
        "    mov x29, xzr",
        "    mov x30, xzr",
        "    blr x9",
        "    mov x0, #0",
        "    mov x8, #93                                  // exit : ce thread seul",
        "    svc #0",
        ".Lcl_clone3_parent:",
        "    ret",
    ],
}


def _calls(name: str, out: list[str]) -> bool:
    calls = [[op, target] for op in ("call", "bl", "jmp", "b") for target in (name, f"{name}@PLT")]
    return any(line.split()[:2] in calls for line in out)


@dataclass(frozen=True)
class TlsBlock:
    """A thread's block for the `tls var` (#192), at the bottom of its room: on x86 (variant II)
    the variables end at the thread pointer, which holds its own address (fs:0); on aarch64
    (variant I) the thread pointer is the bottom, 16 reserved bytes, then the variables."""

    tp: int  # the thread pointer, from the bottom of the room
    room: int  # bytes: a multiple of the alignment and of 16
    align: int


def tls_block(globals_: list[Global], target: str, structs: Mapping[str, Layout]) -> TlsBlock | None:
    """Enough room for the .tbss the linker lays out (each variable at its alignment, the whole
    rounded up to the largest one), None without `tls var`. `structs`: the sizes (sizes.table)."""
    tls = [g for g in globals_ if g.tls]
    if not tls:
        return None
    align = max(16, *(sizes.global_alignment(g, structs) for g in tls))
    data = sum(sizes.size(g.kind, structs) * (g.count or 1) + sizes.global_alignment(g, structs) for g in tls)
    data = -(-data // align) * align
    if target == "x86_64":
        return TlsBlock(data, data + max(align, 64), align)
    return TlsBlock(0, max(align, 16) + data, align)


def _movabs(reg: str, value: int) -> list[str]:
    """aarch64: a constant of up to 64 bits in reg (movz, then movk)."""
    out = [f"    movz {reg}, #{value & 0xFFFF}"]
    out += [f"    movk {reg}, #{(value >> s) & 0xFFFF}, lsl #{s}" for s in (16, 32, 48) if value >> s]
    return out


def _tls_spawn(target: str, b: TlsBlock) -> list[str]:
    """The trampoline's prologue when the program has `tls var`: the thread's block taken at the
    bottom of its stack (std.thread counts it in: stacks.py), clone_args.tls and CLONE_SETTLS."""
    if target == "x86_64":
        return [
            "    # bloc tls (#192) : en bas de la pile, le pointeur de thread pointe sur lui-même (fs:0)",
            "    mov rax, [rdi + 40]",
            f"    lea rcx, [rax + {b.tp}]",
            "    mov [rcx], rcx",
            "    mov [rdi + 56], rcx",
            f"    add qword ptr [rdi + 40], {b.room}",
            f"    sub qword ptr [rdi + 48], {b.room}",
            f"    or qword ptr [rdi], {CLONE_SETTLS}",
        ]
    return [
        "    // bloc tls (#192) : en bas de la pile, tpidr_el0 sur son début",
        "    ldr x10, [x0, #40]",
        "    str x10, [x0, #56]",
        *_movabs("x11", b.room),
        "    add x10, x10, x11",
        "    str x10, [x0, #40]",
        "    ldr x12, [x0, #48]",
        "    sub x12, x12, x11",
        "    str x12, [x0, #48]",
        "    ldr x12, [x0]",
        f"    orr x12, x12, #{CLONE_SETTLS}",
        "    str x12, [x0]",
    ]


CLONE_SETTLS = 0x80000
ARCH_SET_FS = 0x1002


def _tls_init(target: str, b: TlsBlock) -> list[str]:
    """cl_tls_init: the main thread's block (.bss), called first by an @entry (#192)."""
    kind = "@function" if target == "x86_64" else "%function"
    head = [
        "",
        "    .text",
        "    .globl cl_tls_init",
        f"    .type cl_tls_init, {kind}",
        "    .p2align 4",
        "cl_tls_init:",
    ]
    if target == "x86_64":
        body = [
            f"    lea rsi, [rip + .Lcl_tls_main + {b.tp}]",
            "    mov [rsi], rsi                               # fs:0 : son adresse",
            f"    mov edi, {ARCH_SET_FS}                            # arch_prctl(ARCH_SET_FS)",
            "    mov eax, 158",
            "    syscall",
            "    ret",
        ]
    else:
        body = [
            "    adrp x0, .Lcl_tls_main",
            "    add x0, x0, :lo12:.Lcl_tls_main",
            "    msr tpidr_el0, x0",
            "    ret",
        ]
    data = ["    .bss", f"    .p2align {b.align.bit_length() - 1}", ".Lcl_tls_main:", f"    .zero {b.room}"]
    return [*head, *body, "    .size cl_tls_init, .-cl_tls_init", *data]


def _tls_thread(target: str, b: TlsBlock) -> list[str]:
    """cl_tls_thread(bottom) -> thread pointer: a thread's block laid at `bottom` (16-aligned, at
    least `b.room` bytes), for the harness's threads (@data(threads = N), #517)."""
    kind = "@function" if target == "x86_64" else "%function"
    head = [
        "",
        "    .text",
        "    .globl cl_tls_thread",
        f"    .type cl_tls_thread, {kind}",
        "    .p2align 4",
        "cl_tls_thread:",
    ]
    if target == "x86_64":
        mask = -b.align
        body = [
            f"    add rdi, {b.align - 1}",
            f"    and rdi, {mask}",
            f"    lea rax, [rdi + {b.tp}]",
            "    mov [rax], rax                               # fs:0 : son adresse",
            "    ret",
        ]
    else:
        body = [f"    add x0, x0, #{b.align - 1}", f"    and x0, x0, #{-b.align}", "    ret"]
    return [*head, *body, "    .size cl_tls_thread, .-cl_tls_thread"]


TLS_THREAD_ROOM = 1 << 20  # what the harness keeps at the bottom of a thread's stack for its block


def _weak(name: str, target: str, body: list[str]) -> list[str]:
    kind = "@function" if target == "x86_64" else "%function"
    return ["", "    .text", f"    .weak {name}", f"    .type {name}, {kind}", f"{name}:", *body]


# cpu-lang test --helgrind / --drd (#92, races.py): after its function, the thread tells valgrind it
# ends (happens-before on its control block, rsp there; thread_join says happens-after on it)
TOLD_END = [
    "    mov edi, 0x48470121                          # ANNOTATE_HAPPENS_BEFORE(bloc) (#92)",
    "    mov rsi, rsp",
    "    xor edx, edx",
    "    call cl_hg",
]


def spawn_code(
    target: str,
    out: list[str],
    globals_: list[Global] | None = None,
    structs: Mapping[str, Layout] | None = None,
    *,
    races: bool = False,
) -> list[str]:
    """cl_clone3's code, when a function calls it; cl_tls_init and cl_tls_thread, when the program
    has `tls var` (weak stubs where the harness calls them and the program has none). `races`
    (x86-64, cpu-lang test --helgrind / --drd): the thread's end told to valgrind."""
    b = tls_block(globals_ or [], target, structs or {})
    init = [*_tls_init(target, b), *_tls_thread(target, b)] if b is not None else []
    if b is not None and b.room + b.align > TLS_THREAD_ROOM:
        raise ValueError(f"tls var : {b.room} octets, plus que les {TLS_THREAD_ROOM} d'un thread du banc")
    if b is None and _calls("cl_tls_init", out):  # the harness's entry: the program may have none
        init = _weak("cl_tls_init", target, ["    ret"])
    if b is None and _calls("cl_tls_thread", out):  # 0 : no block, the thread keeps the main one's
        zero = ["    xor eax, eax", "    ret"] if target == "x86_64" else ["    mov x0, #0", "    ret"]
        init += _weak("cl_tls_thread", target, zero)
    if not _calls("cl_clone3", out):
        return init
    kind = "@function" if target == "x86_64" else "%function"
    head = ["", "    .globl cl_clone3", f"    .type cl_clone3, {kind}", "    .p2align 4", "cl_clone3:"]
    tls = _tls_spawn(target, b) if b is not None else []
    code = SPAWN_CODE[target]
    if races and target == "x86_64":
        k = next(i for i, x in enumerate(code) if x.startswith("    call r11"))
        code = [*code[: k + 1], *TOLD_END, *code[k + 1 :]]
    return [*head, *tls, *code, "    .size cl_clone3, .-cl_clone3", *init]


def jump_tables(f: IrFunction) -> list[str]:
    """The tables of the match statements: 32-bit offsets of the targets from the table, as gcc
    does (no relocation: valid in a position-independent executable)."""
    out: list[str] = []
    for t in f.tables:
        if t.absolute:  # addresses: relocated at load time in a position-independent executable
            out += ["    .section .data.rel.ro", "    .p2align 3", f"{t.label}:"]
            out += [f"    .quad {target}" for target in t.targets]
        else:
            out += ["    .section .rodata", "    .p2align 2", f"{t.label}:"]
            out += [f"    .long {target} - {t.label}" for target in t.targets]
        out.append("    .text")
    return out


def _align_checks(f: IrFunction, out: list[str]) -> list[str]:
    """The tests at the entry of `f` (into out), and the cold paths they jump to (returned)."""
    stubs: list[str] = []
    for k, (name, (where, n, line)) in enumerate(f.aligns.items()):
        label = f".L{f.name}_misaligned{k}"
        out += [
            f"    test {where}, {n - 1:<34} # {line}: {name} align {n} (vérifié par cpu-lang test)",
            f"    jnz {label}",
        ]
        stubs += [
            f"{label}:",
            f"    mov rdx, {where}",  # first: `where` may be rsi or rdi
            f"    mov esi, {n}",
            f"    mov edi, {line}",
            "    jmp cl_misaligned",  # noreturn; rsp as at the entry: a tail call
        ]
    return stubs


_DIRECTIVE = {1: ".byte", 2: ".short", 4: ".long", 8: ".quad"}


def section_of(g: Global) -> str:
    """const -> .rodata, global with values -> .data, global without -> .bss (zeros)."""
    if g.const:
        return ".rodata"
    return ".data" if any(g.values) else ".bss"


def data_sections(globals_: list[Global], structs: Mapping[str, Layout]) -> list[str]:
    """const -> .rodata, global with values -> .data, global without -> .bss (zeros). `structs`: the
    sizes (sizes.table)."""
    out: list[str] = []
    for section, pick in (
        (".section .rodata", lambda g: g.const),
        (".data", lambda g: not g.const and any(g.values)),
        (".bss", lambda g: not g.const and not any(g.values)),
    ):
        chosen = [g for g in globals_ if g.symbol and not g.tls and pick(g)]
        if not chosen:
            continue
        out += ["", f"    {section}"]
        for g in chosen:
            size = sizes.size(g.kind, structs)
            total = size * (g.count or 1)
            align = sizes.global_alignment(g, structs)
            if g.name.startswith(".L"):  # a literal: local to the file
                out.append(f"    .p2align {align.bit_length() - 1}")
            else:
                out += [
                    f"    .globl {g.name}",
                    f"    .p2align {align.bit_length() - 1}",
                    f"    .type {g.name}, @object",
                ]
            out.append(f"{g.name}:")
            if g.text is not None:
                out.append(f"    .asciz {_quoted(g.text)}")
            elif section == ".bss":
                out.append(f"    .zero {total}")
            else:
                values = g.values or (0,) * (g.count or 1)
                if g.kind == "f32":
                    out.append(f"    .float {', '.join(repr(float(v)) for v in values)}")
                elif g.kind == "f64":
                    out.append(f"    .double {', '.join(repr(float(v)) for v in values)}")
                else:
                    out.append(f"    {_DIRECTIVE[size]} {', '.join(str(int(v)) for v in values)}")
            out.append(f"    .size {g.name}, {total}")
    tls = [g for g in globals_ if g.tls]
    if tls:  # one copy per thread (#192): zeros, laid out by the linker at each thread pointer
        out += ["", '    .section .tbss,"awT",@nobits']
        for g in tls:
            total = sizes.size(g.kind, structs) * (g.count or 1)
            align = sizes.global_alignment(g, structs)
            out += [
                f"    .globl {g.name}",
                f"    .p2align {align.bit_length() - 1}",
                f"    .type {g.name}, @tls_object",
                f"{g.name}:",
                f"    .zero {total}",
                f"    .size {g.name}, {total}",
            ]
    return out


def _quoted(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")
    return f'"{escaped}"'
