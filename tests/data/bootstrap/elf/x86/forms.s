# Each encoding path of std.asm.x64, assembled by gas and by bootstrap/elf.cl (byte for byte).
    .intel_syntax noprefix
    .text
forms:
    add rax, rcx
    add r9, rsp
    add ecx, r8d
    add ax, cx
    add al, sil
    add ah, bl
    add qword ptr [rax], rdx
    add rdx, qword ptr [rax]
    add qword ptr [rbp], rdx
    add rdx, qword ptr [rbp]
    add qword ptr [rsp], rdx
    add rdx, qword ptr [rsp]
    add qword ptr [r12], rdx
    add rdx, qword ptr [r12]
    add qword ptr [r13], rdx
    add rdx, qword ptr [r13]
    add qword ptr [rax + 8], rdx
    add rdx, qword ptr [rax + 8]
    add rax, 1000
    add rcx, 1000
    add rcx, -5
    add eax, 0xffffffff
    add al, 3
    add cl, 200
    add ax, 1000
    add cx, 7
    add r11, 127
    add r11, 128
    add r11, -128
    add r11, -129
    add qword ptr [rax + 8], 5
    add dword ptr [rax], 70000
    add byte ptr [rdi + rcx], 1
    or rax, rcx
    or r9, rsp
    or ecx, r8d
    or ax, cx
    or al, sil
    or ah, bl
    or qword ptr [rax], rdx
    or rdx, qword ptr [rax]
    or qword ptr [rbp], rdx
    or rdx, qword ptr [rbp]
    or qword ptr [rsp], rdx
    or rdx, qword ptr [rsp]
    or qword ptr [r12], rdx
    or rdx, qword ptr [r12]
    or qword ptr [r13], rdx
    or rdx, qword ptr [r13]
    or qword ptr [rax + 8], rdx
    or rdx, qword ptr [rax + 8]
    or rax, 1000
    or rcx, 1000
    or rcx, -5
    or eax, 0xffffffff
    or al, 3
    or cl, 200
    or ax, 1000
    or cx, 7
    or r11, 127
    or r11, 128
    or r11, -128
    or r11, -129
    or qword ptr [rax + 8], 5
    or dword ptr [rax], 70000
    or byte ptr [rdi + rcx], 1
    adc rax, rcx
    adc r9, rsp
    adc ecx, r8d
    adc ax, cx
    adc al, sil
    adc ah, bl
    adc qword ptr [rax], rdx
    adc rdx, qword ptr [rax]
    adc qword ptr [rbp], rdx
    adc rdx, qword ptr [rbp]
    adc qword ptr [rsp], rdx
    adc rdx, qword ptr [rsp]
    adc qword ptr [r12], rdx
    adc rdx, qword ptr [r12]
    adc qword ptr [r13], rdx
    adc rdx, qword ptr [r13]
    adc qword ptr [rax + 8], rdx
    adc rdx, qword ptr [rax + 8]
    adc rax, 1000
    adc rcx, 1000
    adc rcx, -5
    adc eax, 0xffffffff
    adc al, 3
    adc cl, 200
    adc ax, 1000
    adc cx, 7
    adc r11, 127
    adc r11, 128
    adc r11, -128
    adc r11, -129
    adc qword ptr [rax + 8], 5
    adc dword ptr [rax], 70000
    adc byte ptr [rdi + rcx], 1
    sbb rax, rcx
    sbb r9, rsp
    sbb ecx, r8d
    sbb ax, cx
    sbb al, sil
    sbb ah, bl
    sbb qword ptr [rax], rdx
    sbb rdx, qword ptr [rax]
    sbb qword ptr [rbp], rdx
    sbb rdx, qword ptr [rbp]
    sbb qword ptr [rsp], rdx
    sbb rdx, qword ptr [rsp]
    sbb qword ptr [r12], rdx
    sbb rdx, qword ptr [r12]
    sbb qword ptr [r13], rdx
    sbb rdx, qword ptr [r13]
    sbb qword ptr [rax + 8], rdx
    sbb rdx, qword ptr [rax + 8]
    sbb rax, 1000
    sbb rcx, 1000
    sbb rcx, -5
    sbb eax, 0xffffffff
    sbb al, 3
    sbb cl, 200
    sbb ax, 1000
    sbb cx, 7
    sbb r11, 127
    sbb r11, 128
    sbb r11, -128
    sbb r11, -129
    sbb qword ptr [rax + 8], 5
    sbb dword ptr [rax], 70000
    sbb byte ptr [rdi + rcx], 1
    and rax, rcx
    and r9, rsp
    and ecx, r8d
    and ax, cx
    and al, sil
    and ah, bl
    and qword ptr [rax], rdx
    and rdx, qword ptr [rax]
    and qword ptr [rbp], rdx
    and rdx, qword ptr [rbp]
    and qword ptr [rsp], rdx
    and rdx, qword ptr [rsp]
    and qword ptr [r12], rdx
    and rdx, qword ptr [r12]
    and qword ptr [r13], rdx
    and rdx, qword ptr [r13]
    and qword ptr [rax + 8], rdx
    and rdx, qword ptr [rax + 8]
    and rax, 1000
    and rcx, 1000
    and rcx, -5
    and eax, 0xffffffff
    and al, 3
    and cl, 200
    and ax, 1000
    and cx, 7
    and r11, 127
    and r11, 128
    and r11, -128
    and r11, -129
    and qword ptr [rax + 8], 5
    and dword ptr [rax], 70000
    and byte ptr [rdi + rcx], 1
    sub rax, rcx
    sub r9, rsp
    sub ecx, r8d
    sub ax, cx
    sub al, sil
    sub ah, bl
    sub qword ptr [rax], rdx
    sub rdx, qword ptr [rax]
    sub qword ptr [rbp], rdx
    sub rdx, qword ptr [rbp]
    sub qword ptr [rsp], rdx
    sub rdx, qword ptr [rsp]
    sub qword ptr [r12], rdx
    sub rdx, qword ptr [r12]
    sub qword ptr [r13], rdx
    sub rdx, qword ptr [r13]
    sub qword ptr [rax + 8], rdx
    sub rdx, qword ptr [rax + 8]
    sub rax, 1000
    sub rcx, 1000
    sub rcx, -5
    sub eax, 0xffffffff
    sub al, 3
    sub cl, 200
    sub ax, 1000
    sub cx, 7
    sub r11, 127
    sub r11, 128
    sub r11, -128
    sub r11, -129
    sub qword ptr [rax + 8], 5
    sub dword ptr [rax], 70000
    sub byte ptr [rdi + rcx], 1
    xor rax, rcx
    xor r9, rsp
    xor ecx, r8d
    xor ax, cx
    xor al, sil
    xor ah, bl
    xor qword ptr [rax], rdx
    xor rdx, qword ptr [rax]
    xor qword ptr [rbp], rdx
    xor rdx, qword ptr [rbp]
    xor qword ptr [rsp], rdx
    xor rdx, qword ptr [rsp]
    xor qword ptr [r12], rdx
    xor rdx, qword ptr [r12]
    xor qword ptr [r13], rdx
    xor rdx, qword ptr [r13]
    xor qword ptr [rax + 8], rdx
    xor rdx, qword ptr [rax + 8]
    xor rax, 1000
    xor rcx, 1000
    xor rcx, -5
    xor eax, 0xffffffff
    xor al, 3
    xor cl, 200
    xor ax, 1000
    xor cx, 7
    xor r11, 127
    xor r11, 128
    xor r11, -128
    xor r11, -129
    xor qword ptr [rax + 8], 5
    xor dword ptr [rax], 70000
    xor byte ptr [rdi + rcx], 1
    cmp rax, rcx
    cmp r9, rsp
    cmp ecx, r8d
    cmp ax, cx
    cmp al, sil
    cmp ah, bl
    cmp qword ptr [rax], rdx
    cmp rdx, qword ptr [rax]
    cmp qword ptr [rbp], rdx
    cmp rdx, qword ptr [rbp]
    cmp qword ptr [rsp], rdx
    cmp rdx, qword ptr [rsp]
    cmp qword ptr [r12], rdx
    cmp rdx, qword ptr [r12]
    cmp qword ptr [r13], rdx
    cmp rdx, qword ptr [r13]
    cmp qword ptr [rax + 8], rdx
    cmp rdx, qword ptr [rax + 8]
    cmp rax, 1000
    cmp rcx, 1000
    cmp rcx, -5
    cmp eax, 0xffffffff
    cmp al, 3
    cmp cl, 200
    cmp ax, 1000
    cmp cx, 7
    cmp r11, 127
    cmp r11, 128
    cmp r11, -128
    cmp r11, -129
    cmp qword ptr [rax + 8], 5
    cmp dword ptr [rax], 70000
    cmp byte ptr [rdi + rcx], 1
    mov rax, rcx
    mov r8, rsp
    mov esi, r13d
    mov cx, r9w
    mov dil, al
    mov ah, cl
    mov rax, qword ptr [rax]
    mov qword ptr [rax], r9
    lea r10, [rax]
    mov rax, qword ptr [rbp]
    mov qword ptr [rbp], r9
    lea r10, [rbp]
    mov rax, qword ptr [rsp]
    mov qword ptr [rsp], r9
    lea r10, [rsp]
    mov rax, qword ptr [r12]
    mov qword ptr [r12], r9
    lea r10, [r12]
    mov rax, qword ptr [r13]
    mov qword ptr [r13], r9
    lea r10, [r13]
    mov rax, qword ptr [rax + 8]
    mov qword ptr [rax + 8], r9
    lea r10, [rax + 8]
    mov rax, qword ptr [rbp - 8]
    mov qword ptr [rbp - 8], r9
    lea r10, [rbp - 8]
    mov rax, qword ptr [rsp + 128]
    mov qword ptr [rsp + 128], r9
    lea r10, [rsp + 128]
    mov rax, qword ptr [rax - 129]
    mov qword ptr [rax - 129], r9
    lea r10, [rax - 129]
    mov rax, qword ptr [rax + rcx*8]
    mov qword ptr [rax + rcx*8], r9
    lea r10, [rax + rcx*8]
    mov rax, qword ptr [r12 + r13*4 + 16]
    mov qword ptr [r12 + r13*4 + 16], r9
    lea r10, [r12 + r13*4 + 16]
    mov rax, qword ptr [rbp + rax*2 - 300]
    mov qword ptr [rbp + rax*2 - 300], r9
    lea r10, [rbp + rax*2 - 300]
    mov rax, qword ptr [rcx*8]
    mov qword ptr [rcx*8], r9
    lea r10, [rcx*8]
    mov rax, qword ptr [rax + rax]
    mov qword ptr [rax + rax], r9
    lea r10, [rax + rax]
    mov rax, qword ptr [r8 + 2147483647]
    mov qword ptr [r8 + 2147483647], r9
    lea r10, [r8 + 2147483647]
    mov rax, 1
    mov rax, -1
    mov rax, 0x7fffffff
    mov rax, 0x80000000
    mov rax, 0xffffffff
    mov rax, 0x100000000
    mov r12, -2147483648
    mov eax, 5
    mov r9d, 4294967295
    mov ax, 5
    mov al, 9
    mov sil, 1
    mov r15b, 255
    mov qword ptr [rax], 1
    mov dword ptr [rsp + 4], -1
    mov word ptr [rax], 300
    mov byte ptr [rdi + 5], 200
    mov byte ptr [rdi + 5], sil
    mov word ptr [rax], cx
    test rax, rcx
    test r8d, eax
    test al, cl
    test rax, 255
    test rcx, 255
    test cl, 1
    test al, 1
    test eax, 1
    test qword ptr [rax], rcx
    test rcx, qword ptr [rax + 8]
    test byte ptr [rdi], 4
    movzx eax, al
    movzx eax, sil
    movzx r9d, byte ptr [rax + rcx]
    movzx eax, word ptr [rax]
    movzx rax, cx
    movsx rax, byte ptr [rax]
    movsx eax, cx
    movsxd rax, ecx
    movsxd r10, dword ptr [rax + rcx*4]
    push rax
    push rbx
    push rbp
    push r12
    push r15
    pop r15
    pop r12
    pop rbp
    pop rbx
    pop rax
    rol rax, 1
    rol r9, 13
    rol ecx, cl
    rol al, 3
    rol qword ptr [rax], 1
    rol r10d, 31
    ror rax, 1
    ror r9, 13
    ror ecx, cl
    ror al, 3
    ror qword ptr [rax], 1
    ror r10d, 31
    shl rax, 1
    shl r9, 13
    shl ecx, cl
    shl al, 3
    shl qword ptr [rax], 1
    shl r10d, 31
    shr rax, 1
    shr r9, 13
    shr ecx, cl
    shr al, 3
    shr qword ptr [rax], 1
    shr r10d, 31
    sar rax, 1
    sar r9, 13
    sar ecx, cl
    sar al, 3
    sar qword ptr [rax], 1
    sar r10d, 31
    sal rax, 1
    sal r9, 13
    sal ecx, cl
    sal al, 3
    sal qword ptr [rax], 1
    sal r10d, 31
    imul rax, rcx
    imul r9, qword ptr [rax + 8]
    imul rax, rcx, 10
    imul rax, rcx, 1000
    imul rax, 10
    imul r12, 100000
    imul ecx, esi, -3
    imul rcx
    mul rcx
    mul r11
    mul esi
    mul cl
    mul qword ptr [rax + 8]
    div rcx
    div r11
    div esi
    div cl
    div qword ptr [rax + 8]
    idiv rcx
    idiv r11
    idiv esi
    idiv cl
    idiv qword ptr [rax + 8]
    neg rcx
    neg r11
    neg esi
    neg cl
    neg qword ptr [rax + 8]
    not rcx
    not r11
    not esi
    not cl
    not qword ptr [rax + 8]
    inc rcx
    inc r11
    inc esi
    inc cl
    inc qword ptr [rax + 8]
    dec rcx
    dec r11
    dec esi
    dec cl
    dec qword ptr [rax + 8]
    jmp rax
    jmp r11
    call rax
    call r11
    call qword ptr [rax + 8]
    jmp qword ptr [rax + rcx*8]
    ret
    syscall
    ud2
    pause
    mfence
    lfence
    sfence
    nop
    int3
    cqo
    cdq
    lock cmpxchg qword ptr [rdi], rcx
    lock cmpxchg dword ptr [rdi + 8], r8d
    lock cmpxchg byte ptr [rdi], cl
    lock xadd qword ptr [rdi], rax
    xadd rcx, rdx
    lock xchg qword ptr [rdi], rax
    xchg rax, rcx
    xchg rcx, rax
    xchg rcx, rdx
    xchg r9, rax
    xchg eax, r8d
    xchg cl, dl
    lock add qword ptr [rdi], 1
    lock add qword ptr [rdi + 16], rax
    tzcnt rax, rcx
    tzcnt r9d, dword ptr [rax]
    lzcnt rax, r10
    popcnt rcx, rdx
    popcnt eax, ecx
    bsf rax, rcx
    bsr r8, qword ptr [rax]
    bswap rax
    bswap r9d
    bt rax, 5
    bt rcx, rdx
    shlx rax, rcx, rdx
    shrx r9, r10, r11
    sarx eax, ecx, edx
    shlx rax, qword ptr [rax + 8], rcx
    rorx rax, rcx, 13
    rorx r8d, r9d, 7
    prefetcht0 [rax]
    prefetcht0 [rax + rcx*8 + 64]
    prefetchnta [rdx]
    prefetcht1 [r9 + 32]
    prefetcht2 [rax + 4096]
    # BMI1 / BMI2 written in asm statements (std.bits, tests)
    andn rax, rcx, rdx
    andn r10d, r11d, dword ptr [r12 + 4]
    blsi rax, rcx
    blsi r9d, dword ptr [rsp + 8]
    blsmsk rdx, r15
    blsr rax, rsi
    blsr r13, qword ptr [rbx]
    bzhi rax, rcx, rdx
    bzhi r8d, dword ptr [rax], r14d
    pdep rax, rcx, rdx
    pdep r11, r12, qword ptr [r13 + 16]
    pext eax, ecx, edx
    pext r9, r10, r11
    seto al
    cmovo rax, rcx
    setno al
    cmovno rax, rcx
    setb al
    cmovb rax, rcx
    setc al
    cmovc rax, rcx
    setnae al
    cmovnae rax, rcx
    setae al
    cmovae rax, rcx
    setnb al
    cmovnb rax, rcx
    setnc al
    cmovnc rax, rcx
    sete al
    cmove rax, rcx
    setz al
    cmovz rax, rcx
    setne al
    cmovne rax, rcx
    setnz al
    cmovnz rax, rcx
    setbe al
    cmovbe rax, rcx
    setna al
    cmovna rax, rcx
    seta al
    cmova rax, rcx
    setnbe al
    cmovnbe rax, rcx
    sets al
    cmovs rax, rcx
    setns al
    cmovns rax, rcx
    setp al
    cmovp rax, rcx
    setpe al
    cmovpe rax, rcx
    setnp al
    cmovnp rax, rcx
    setpo al
    cmovpo rax, rcx
    setl al
    cmovl rax, rcx
    setnge al
    cmovnge rax, rcx
    setge al
    cmovge rax, rcx
    setnl al
    cmovnl rax, rcx
    setle al
    cmovle rax, rcx
    setng al
    cmovng rax, rcx
    setg al
    cmovg rax, rcx
    setnle al
    cmovnle rax, rcx
    setne r9b
    sete sil
    sete byte ptr [rax]
    cmovb r9d, dword ptr [rax + 4]
    mov rax, qword ptr fs:[0]
    mov rax, qword ptr fs:[16]
