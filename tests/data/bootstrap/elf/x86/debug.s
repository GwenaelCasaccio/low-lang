# Debugging info (#860): .file / .loc -> .debug_line, .cfi_* -> .eh_frame, .uleb128 data.
# A file at the root keeps its whole name (#897).
    .intel_syntax noprefix
    .text
    .file 1 "/src/proj/main.cl"
    .file 2 "/src/lib/std/mem.cl"
    .file 3 "/src/proj/util.cl"
    .file 4 "/root.cl"
    .globl f
    .type f, @function
    .p2align 4
f:
    .cfi_startproc
    .cfi_undefined rcx
    .cfi_undefined xmm3
    .loc 1 21 prologue_end
    push rbx
    .cfi_adjust_cfa_offset 8
    .cfi_offset rbx, -16
    .loc 1 22
    .loc 1 23
    mov eax, edi
    .loc 1 2
    add eax, 1
    .loc 2 400 7
    jmp .Lnear
    .zero 300
.Lnear:
    .loc 3 5
    imul eax, eax, 3
    .zero 20
    .loc 3 6
    pop rbx
    .cfi_adjust_cfa_offset -8
    .cfi_restore rbx
    ret
    .cfi_adjust_cfa_offset -8
    .loc 1 30
    ret
    .cfi_endproc
    .size f, .-f

    .globl g
    .type g, @function
g:
    .cfi_startproc
    .cfi_undefined rcx
    .cfi_undefined xmm3
    .loc 1 40 prologue_end
    push rbp
    .cfi_def_cfa_offset 16
    .cfi_offset rbp, -16
    mov rbp, rsp
    .cfi_def_cfa_register rbp
    .zero 70
    nop
    .cfi_def_cfa rsp, 8
    .zero 300
    pop rbp
    .cfi_offset r15, 8
    ret
    .cfi_endproc
    .size g, .-g

h:
    .cfi_startproc
    .cfi_def_cfa_offset 16
    .loc 3 9
    ret
    .loc 4 12
    ret
    .cfi_endproc

    .section .debug_info,"",@progbits
.Ldi:
    .long .Ldi_end - .Ldi_start
.Ldi_start:
    .short 4
    .long .Lab
    .byte 8
    .uleb128 1, 127, 128, 624485
    .sleb128 -1, 63, 64, -128, -129
    .quad f
    .quad .Lnear - f
    .long .Ldl
.Ldi_end:
    .section .debug_abbrev,"",@progbits
.Lab:
    .byte 0
    .section .debug_line,"",@progbits
.Ldl:
    .section .note.GNU-stack,"",@progbits
