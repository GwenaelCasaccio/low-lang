// Debugging info (#860): without .debug_info in the source, gas writes a unit: .debug_info
// (a subprogram per sized function), .debug_abbrev, .debug_aranges, .debug_str. A file at the root
// keeps its whole name (#897).
    .text
    .file 1 "/src/proj/main.cl"
    .file 2 "/src/lib/std/mem.cl"
    .file 3 "/root.cl"
    .globl f
    .type f, %function
    .p2align 4
f:
    .cfi_startproc
    .loc 1 21 prologue_end
    stp x29, x30, [sp, #-16]!
    .cfi_def_cfa_offset 16
    .cfi_offset x29, -16
    .cfi_offset x30, -8
    .loc 1 22
    mov x29, sp
    .cfi_def_cfa_register x29
    .loc 2 7
    bl g
    .zero 400
    .loc 1 3
    ldp x29, x30, [sp], #16
    .cfi_restore x30
    .cfi_restore x29
    .cfi_def_cfa sp, 0
    ret
    .cfi_endproc
    .size f, .-f

    .type g, %function
g:
    .loc 2 9
    ret
    .loc 3 12
    ret
    .size g, .-g

    .globl empty
    .type empty, %function
empty:
    .size empty, 0
    .section .note.GNU-stack,"",%progbits
