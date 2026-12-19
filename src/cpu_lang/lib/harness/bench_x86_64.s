# What bench.cl cannot say in cpu-lang (x86-64): the clock, a call with every argument register
# filled, a thread without the libc.
    .intel_syntax noprefix
    .text

# cl_ticks(f, args) -> ticks of one call. args: six integers, then xmm0-7
    .globl cl_ticks
    .p2align 6
cl_ticks:
    push rbx
    push r12
    push r13
    mov rbx, rdi
    mov r12, rsi
    movsd xmm0, qword ptr [rsi + 48]
    movsd xmm1, qword ptr [rsi + 56]
    movsd xmm2, qword ptr [rsi + 64]
    movsd xmm3, qword ptr [rsi + 72]
    movsd xmm4, qword ptr [rsi + 80]
    movsd xmm5, qword ptr [rsi + 88]
    movsd xmm6, qword ptr [rsi + 96]
    movsd xmm7, qword ptr [rsi + 104]
    lfence
    rdtsc
    lfence
    shl rdx, 32
    lea r13, [rdx + rax]
    mov rdi, [r12]
    mov rsi, [r12 + 8]
    mov rdx, [r12 + 16]
    mov rcx, [r12 + 24]
    mov r8, [r12 + 32]
    mov r9, [r12 + 40]
    call rbx
    rdtscp
    lfence
    shl rdx, 32
    add rax, rdx
    sub rax, r13
    vzeroupper
    pop r13
    pop r12
    pop rbx
    ret

# cl_apply(f, args, out): out[0] = rax, out[1] = the low 64 bits of xmm0
    .globl cl_apply
    .p2align 6
cl_apply:
    push rbx
    mov rbx, rdx
    mov r11, rdi
    mov r10, rsi
    movsd xmm0, qword ptr [r10 + 48]
    movsd xmm1, qword ptr [r10 + 56]
    movsd xmm2, qword ptr [r10 + 64]
    movsd xmm3, qword ptr [r10 + 72]
    movsd xmm4, qword ptr [r10 + 80]
    movsd xmm5, qword ptr [r10 + 88]
    movsd xmm6, qword ptr [r10 + 96]
    movsd xmm7, qword ptr [r10 + 104]
    mov rdi, [r10]
    mov rsi, [r10 + 8]
    mov rdx, [r10 + 16]
    mov rcx, [r10 + 24]
    mov r8, [r10 + 32]
    mov r9, [r10 + 40]
    call r11
    mov [rbx], rax
    movsd qword ptr [rbx + 8], xmm0
    vzeroupper
    pop rbx
    ret

# cl_chain(turns) -> ticks of turns x 32 dependent adds: register + register, one cycle each on
# Golden Cove and Gracemont (add rax, 1 is eliminated at rename on Golden Cove). One 256-bit add a
# turn, beside the chain: Golden Cove does not run at the same clock with and without vector code,
# and the ratio must be that of the calls. Against the core's own counter, sum_f64 on 4096
# elements, 20 calls a trial: +21 % without it, +0.5 % with it.
    .globl cl_chain
    .p2align 6
cl_chain:
    mov ecx, 1
    xor esi, esi
    lfence
    rdtsc
    lfence
    shl rdx, 32
    lea r8, [rdx + rax]
1:
    vpaddd ymm0, ymm0, ymm0
    .rept 32
    add rsi, rcx
    .endr
    dec rdi
    jnz 1b
    rdtscp
    lfence
    shl rdx, 32
    add rax, rdx
    sub rax, r8
    vzeroupper
    ret

# cl_thread(stack top, entry, arg, tls) -> tid, or -errno: clone(VM, FS, FILES, SIGHAND, THREAD,
# SYSVSEM), plus SETTLS when tls != 0 (le bloc des tls var du thread, #517). syscall écrase rcx et
# r11 : entry et arg passent par la pile du thread.
    .globl cl_thread
cl_thread:
    mov [rdi - 8], rsi
    mov [rdi - 16], rdx
    lea rsi, [rdi - 16]
    mov r8, rcx
    mov edi, 0x50f00
    test r8, r8
    jz 1f
    or edi, 0x80000
1:
    xor edx, edx
    xor r10d, r10d
    mov eax, 56
    syscall
    test rax, rax
    jnz 2f
    pop rdi
    pop rax
    xor ebp, ebp
    call rax
    mov eax, 60
    xor edi, edi
    syscall
2:
    ret
    .section .note.GNU-stack,"",@progbits
