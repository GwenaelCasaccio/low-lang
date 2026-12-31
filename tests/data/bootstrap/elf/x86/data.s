# Data, sections, symbols and relocations: local symbols through their section, cross-section
# differences (PC32), TLS, weak symbols, strings with escapes.
    .intel_syntax noprefix
    .text
    .globl code
    .type code, @function
code:
    lea rax, [rip + _G]
    lea rax, [rip + _L]
    lea rax, [rip + _L + 16]
    lea rax, [rip + code]
    lea rax, [rip + local_fn]
    lea rax, [rip + .Lstr0]
    mov qword ptr [rip + _G], 1
    cmp qword ptr [rip + _L + 8], 0
    mov byte ptr [rip + _B], 7
    mov rax, qword ptr [rip + _EXT]
    mov rax, qword ptr fs:[0]
    lea rax, [rax + _tls@tpoff]
    mov rcx, qword ptr [rax + _ltls@tpoff]
    mov rax, qword ptr [rax + _T + 8]
    movsxd rax, dword ptr [rcx + rax*4]
    lea rcx, [rip + .Ltab]
    jmp .Lcase1
.Lcase0:
    ret
.Lcase1:
    ret
    .size code, .-code
local_fn:
    ret
    .weak cl_clone3
    .type cl_clone3, @function
cl_clone3:
    ud2
    .size cl_clone3, .-cl_clone3
    .section .rodata
    .p2align 2
.Ltab:
    .long .Lcase0 - .Ltab
    .long .Lcase1 - .Ltab
    .long code - .Ltab
    .long .Lr2 - .Ltab
.Lr2:
    .long 7, -1, 0x10
.Lstr0:
    .asciz "bonjour\n\t\"x\\ \101\0end"
    .size .Lstr0, 17
    .p2align 3
.Lq:
    .quad 1, 10, -3, 0x7fffffffffffffff
    .quad code
    .quad _G + 8
    .quad local_fn
    .quad _EXT
    .short 1, 2, 65535
    .byte 1, 255, -1
    .ascii "ab"
    .data
    .p2align 3
    .globl _G
    .type _G, @object
_G:
    .quad 42
    .size _G, 8
_L:
    .zero 24
    .long .Lq - .Lq2
.Lq2:
    .bss
    .p2align 4
_B:
    .zero 16
    .globl _T
_T:
    .zero 64
    .section .tbss,"awT",@nobits
    .p2align 3
    .globl _tls
_tls:
    .zero 8
_ltls:
    .zero 8
    # Named sections without flags take as's flags from their prefix: a jump table in
    # .data.rel.ro must be allocated, or it is not loaded.
    .section .data.rel.ro
    .p2align 3
    .quad code
    .quad code + 8
    .section .rodata.cst8
    .quad 7
    .section .bss.extra
    .zero 24
    .section .text.cold
    nop
    .section .note.GNU-stack,"",@progbits
