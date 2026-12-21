// What tests.cl cannot say in cpu-lang (aarch64): a client request to valgrind (#84), the
// sequence of valgrind.h. Outside valgrind the rotations leave x12 as it was and orr changes
// nothing: the default comes back.
    .text

// cl_vg(args, default) -> what valgrind answers, or default. args: the request and five words
    .globl cl_vg
    .p2align 4
cl_vg:
    .cfi_startproc                 // no frame: valgrind unwinds the stack from here to the .cl line
    mov x4, x0
    mov x3, x1
    ror x12, x12, #3
    ror x12, x12, #13
    ror x12, x12, #51
    ror x12, x12, #61
    orr x10, x10, x10
    mov x0, x3
    ret
    .cfi_endproc
    .type cl_vg, %function
    .size cl_vg, . - cl_vg

// A word in .data: the writable segment is then mapped from the file, and valgrind reads the
// symbols and the lines of the executable only once it has seen that mapping (a .bss alone is not).
    .data
    .p2align 3
cl_vg_data:
    .quad 0
    .section .note.GNU-stack,"",@progbits
