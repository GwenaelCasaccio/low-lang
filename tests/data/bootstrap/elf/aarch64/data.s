// Sections, symbols and relocations on aarch64: calls and jumps to global, local and undefined
// symbols, adrp / add :lo12: / ldr :lo12: of each size, TLS (local-exec), data that points to
// code, jump tables, cross-section differences, floating and string data.
    .text
    .globl f
    .type f, %function
    .p2align 6
f:
    b .L1
    bl g
    bl f
    bl h
    b h
    b f
    b.ne .L1
    b.eq g
    cbz x0, .L1
    cbnz w3, f
    tbz x0, 3, .L1
    tbnz w1, #31, g
    adrp x0, .Ld
    add x0, x0, :lo12:.Ld
    adrp x1, G
    add x1, x1, :lo12:G
    ldr x2, [x1, :lo12:G]
    ldr w2, [x1, :lo12:G]
    ldrh w2, [x1, :lo12:G]
    ldrb w2, [x1, :lo12:G]
    ldr q0, [x1, :lo12:G]
    ldr d0, [x1, :lo12:G]
    str s0, [x1, :lo12:G]
    adrp x3, undefined_global
    ldr x3, [x3, :lo12:undefined_global]
    mrs x3, tpidr_el0
    add x3, x3, :tprel_hi12:T, lsl #12
    add x3, x3, :tprel_lo12_nc:T
    add x4, x3, :tprel_hi12:TG, lsl #12
    add x4, x4, :tprel_lo12_nc:TG
.L1:
    ret
    .p2align 4
h:
    ret
    .p2align 3
.Ltab:
    .word .L1 - .Ltab
    .word h - .Ltab
    .word .Ld - .Ltab
    .p2align 4
    ret
    .size f, .-f
    .weak w
    .type w, %function
w:
    ret

    .section .rodata
.Ld:
    .asciz "hi\n\t\"q\"\\"
    .ascii "abc"
    .p2align 3
    .quad f
    .quad .Ld
    .xword h
    .word 7, -1
    .hword 3
    .byte 1, 255
    .double 1.5, -0.1, 1e300, 5e-324
    .float 3.25, 0.1
    .data
    .globl G
    .p2align 3
G:  .quad 1
    .quad .L1 + 8
    .section .tbss,"awT",%nobits
    .p2align 3
T:  .zero 8
    .globl TG
    .type TG, %tls_object
TG: .zero 16
    .section .tdata,"awT",%progbits
    .quad 5
    // Named sections without flags take as's flags from their prefix: a jump table in
    // .data.rel.ro must be allocated, or it is not loaded.
    .section .data.rel.ro
    .p2align 3
    .quad f
    .quad f + 8
    .section .rodata.cst8
    .quad 7
    .section .bss.extra
    .zero 24
    .section .text.cold
    nop
    .section .note.GNU-stack,"",%progbits
