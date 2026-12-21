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

# cl_hg(request, a, b): a request of Helgrind and DRD (the same numbers, helgrind.h and drd.h),
# for `cpu-lang test --helgrind / --drd` (#92): a lock taken or given back (lock(m[i]), the
# compiler's annotations), a thread's end before its join (std.thread, cl_clone3). Its six words
# below the stack pointer, the frame described: valgrind's stack starts at the caller.
    .globl cl_hg
    .p2align 4
cl_hg:
    .cfi_startproc
    sub rsp, 56
    .cfi_adjust_cfa_offset 56
    mov [rsp], rdi
    mov [rsp + 8], rsi
    mov [rsp + 16], rdx
    xor eax, eax
    mov [rsp + 24], rax
    mov [rsp + 32], rax
    mov [rsp + 40], rax
    mov rax, rsp
    xor edx, edx
    rol rdi, 3
    rol rdi, 13
    rol rdi, 61
    rol rdi, 51
    xchg rbx, rbx
    add rsp, 56
    .cfi_adjust_cfa_offset -56
    ret
    .cfi_endproc
    .type cl_hg, @function
    .size cl_hg, . - cl_hg

# A word in .data: the writable segment is then mapped from the file, and valgrind reads the
# symbols and the lines of the executable only once it has seen that mapping (a .bss alone is not).
    .data
    .p2align 3
cl_vg_data:
    .quad 0
    .section .note.GNU-stack,"",@progbits
