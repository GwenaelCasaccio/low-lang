# What tests.cl cannot say in cpu-lang (x86-64): a client request to valgrind (#84), the
# sequence of valgrind.h. Outside valgrind the rotations leave rdi as it was and xchg changes
# nothing: the default comes back.
    .intel_syntax noprefix
    .text

# cl_vg(args, default) -> what valgrind answers, or default. args: the request and five words
    .globl cl_vg
    .p2align 4
cl_vg:
    .cfi_startproc                 # no frame: valgrind unwinds the stack from here to the .cl line
    mov rax, rdi
    mov rdx, rsi
    rol rdi, 3
    rol rdi, 13
    rol rdi, 61
    rol rdi, 51
    xchg rbx, rbx
    mov rax, rdx
    ret
    .cfi_endproc
    .type cl_vg, @function
    .size cl_vg, . - cl_vg

# A word in .data: the writable segment is then mapped from the file, and valgrind reads the
# symbols and the lines of the executable only once it has seen that mapping (a .bss alone is not).
    .data
    .p2align 3
cl_vg_data:
    .quad 0
    .section .note.GNU-stack,"",@progbits
