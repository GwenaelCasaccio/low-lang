// What bench.cl cannot say in cpu-lang (aarch64): the clock, a call with every argument register
// filled, a thread without the libc.
    .text

// cl_ticks(f, args) -> ticks of one call. args: six integers, then d0-d7
    .globl cl_ticks
    .p2align 6
cl_ticks:
    stp x29, x30, [sp, #-48]!
    mov x29, sp
    stp x19, x20, [sp, #16]
    str x21, [sp, #32]
    mov x19, x0
    mov x20, x1
    ldp d0, d1, [x1, #48]
    ldp d2, d3, [x1, #64]
    ldp d4, d5, [x1, #80]
    ldp d6, d7, [x1, #96]
    isb
    mrs x21, cntvct_el0
    isb
    ldp x0, x1, [x20]
    ldp x2, x3, [x20, #16]
    ldp x4, x5, [x20, #32]
    blr x19
    isb
    mrs x0, cntvct_el0
    isb
    sub x0, x0, x21
    ldr x21, [sp, #32]
    ldp x19, x20, [sp, #16]
    ldp x29, x30, [sp], #48
    ret

// cl_apply(f, args, out): out[0] = x0, out[1] = d0
    .globl cl_apply
    .p2align 6
cl_apply:
    stp x29, x30, [sp, #-32]!
    mov x29, sp
    str x19, [sp, #16]
    mov x19, x2
    mov x9, x0
    mov x10, x1
    ldp d0, d1, [x10, #48]
    ldp d2, d3, [x10, #64]
    ldp d4, d5, [x10, #80]
    ldp d6, d7, [x10, #96]
    ldp x0, x1, [x10]
    ldp x2, x3, [x10, #16]
    ldp x4, x5, [x10, #32]
    blr x9
    str x0, [x19]
    str d0, [x19, #8]
    ldr x19, [sp, #16]
    ldp x29, x30, [sp], #32
    ret

// cl_chain(turns) -> ticks of turns x 32 dependent adds, one cycle each on the Neoverse N2
    .globl cl_chain
    .p2align 6
cl_chain:
    mov x1, #0
    mov x2, #1
    isb
    mrs x3, cntvct_el0
    isb
.Lchain_loop:
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    add x1, x1, x2
    subs x0, x0, #1
    b.ne .Lchain_loop
    isb
    mrs x0, cntvct_el0
    isb
    sub x0, x0, x3
    ret

// cl_thread(stack top, entry, arg, tls) -> tid, or -errno: clone(VM, FS, FILES, SIGHAND, THREAD,
// SYSVSEM), plus SETTLS when tls != 0 (le bloc des tls var du thread, #517) ; x3 : tls
    .globl cl_thread
cl_thread:
    mov x9, x1
    mov x10, x2
    mov x1, x0
    mov x0, #0x0f00
    movk x0, #0x5, lsl #16
    cbz x3, .Lthread_tls
    orr x0, x0, #0x80000
.Lthread_tls:
    mov x2, #0
    mov x4, #0
    mov x8, #220
    svc #0
    cbnz x0, .Lthread_parent
    mov x29, #0
    mov x0, x10
    blr x9
    mov x0, #0
    mov x8, #93
    svc #0
.Lthread_parent:
    ret
    .section .note.GNU-stack,"",%progbits
