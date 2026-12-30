# Every row of std.asm.x64's vector table: low and high registers, memory with high base or
# index, xmm and ymm. Generated, then kept only what gas assembles.
    .intel_syntax noprefix
    .text
    vmovups xmm0, xmm3
    vmovups xmm0, xmm9
    vmovups xmm9, xmm0
    vmovups xmm9, xmm15
    vmovups xmm9, xmmword ptr [rax]
    vmovups xmmword ptr [rax], xmm3
    vmovups xmm9, xmmword ptr [r9 + 8]
    vmovups xmmword ptr [r9 + 8], xmm3
    vmovups xmm9, xmmword ptr [rsp + rcx*4 - 64]
    vmovups xmmword ptr [rsp + rcx*4 - 64], xmm3
    vmovups xmm9, xmmword ptr [rbp + r12*8 + 4096]
    vmovups xmmword ptr [rbp + r12*8 + 4096], xmm3
    vmovups xmm9, xmmword ptr [rip + .Ld]
    vmovups xmmword ptr [rip + .Ld], xmm3
    vmovups ymm0, ymm3
    vmovups ymm0, ymm9
    vmovups ymm9, ymm0
    vmovups ymm9, ymm15
    vmovups ymm9, ymmword ptr [rax]
    vmovups ymmword ptr [rax], ymm3
    vmovups ymm9, ymmword ptr [r9 + 8]
    vmovups ymmword ptr [r9 + 8], ymm3
    vmovups ymm9, ymmword ptr [rsp + rcx*4 - 64]
    vmovups ymmword ptr [rsp + rcx*4 - 64], ymm3
    vmovups ymm9, ymmword ptr [rbp + r12*8 + 4096]
    vmovups ymmword ptr [rbp + r12*8 + 4096], ymm3
    vmovups ymm9, ymmword ptr [rip + .Ld]
    vmovups ymmword ptr [rip + .Ld], ymm3
    vmovupd xmm0, xmm3
    vmovupd xmm0, xmm9
    vmovupd xmm9, xmm0
    vmovupd xmm9, xmm15
    vmovupd xmm9, xmmword ptr [rax]
    vmovupd xmmword ptr [rax], xmm3
    vmovupd xmm9, xmmword ptr [r9 + 8]
    vmovupd xmmword ptr [r9 + 8], xmm3
    vmovupd xmm9, xmmword ptr [rsp + rcx*4 - 64]
    vmovupd xmmword ptr [rsp + rcx*4 - 64], xmm3
    vmovupd xmm9, xmmword ptr [rbp + r12*8 + 4096]
    vmovupd xmmword ptr [rbp + r12*8 + 4096], xmm3
    vmovupd xmm9, xmmword ptr [rip + .Ld]
    vmovupd xmmword ptr [rip + .Ld], xmm3
    vmovupd ymm0, ymm3
    vmovupd ymm0, ymm9
    vmovupd ymm9, ymm0
    vmovupd ymm9, ymm15
    vmovupd ymm9, ymmword ptr [rax]
    vmovupd ymmword ptr [rax], ymm3
    vmovupd ymm9, ymmword ptr [r9 + 8]
    vmovupd ymmword ptr [r9 + 8], ymm3
    vmovupd ymm9, ymmword ptr [rsp + rcx*4 - 64]
    vmovupd ymmword ptr [rsp + rcx*4 - 64], ymm3
    vmovupd ymm9, ymmword ptr [rbp + r12*8 + 4096]
    vmovupd ymmword ptr [rbp + r12*8 + 4096], ymm3
    vmovupd ymm9, ymmword ptr [rip + .Ld]
    vmovupd ymmword ptr [rip + .Ld], ymm3
    vmovaps xmm0, xmm3
    vmovaps xmm0, xmm9
    vmovaps xmm9, xmm0
    vmovaps xmm9, xmm15
    vmovaps xmm9, xmmword ptr [rax]
    vmovaps xmmword ptr [rax], xmm3
    vmovaps xmm9, xmmword ptr [r9 + 8]
    vmovaps xmmword ptr [r9 + 8], xmm3
    vmovaps xmm9, xmmword ptr [rsp + rcx*4 - 64]
    vmovaps xmmword ptr [rsp + rcx*4 - 64], xmm3
    vmovaps xmm9, xmmword ptr [rbp + r12*8 + 4096]
    vmovaps xmmword ptr [rbp + r12*8 + 4096], xmm3
    vmovaps xmm9, xmmword ptr [rip + .Ld]
    vmovaps xmmword ptr [rip + .Ld], xmm3
    vmovaps ymm0, ymm3
    vmovaps ymm0, ymm9
    vmovaps ymm9, ymm0
    vmovaps ymm9, ymm15
    vmovaps ymm9, ymmword ptr [rax]
    vmovaps ymmword ptr [rax], ymm3
    vmovaps ymm9, ymmword ptr [r9 + 8]
    vmovaps ymmword ptr [r9 + 8], ymm3
    vmovaps ymm9, ymmword ptr [rsp + rcx*4 - 64]
    vmovaps ymmword ptr [rsp + rcx*4 - 64], ymm3
    vmovaps ymm9, ymmword ptr [rbp + r12*8 + 4096]
    vmovaps ymmword ptr [rbp + r12*8 + 4096], ymm3
    vmovaps ymm9, ymmword ptr [rip + .Ld]
    vmovaps ymmword ptr [rip + .Ld], ymm3
    vmovapd xmm0, xmm3
    vmovapd xmm0, xmm9
    vmovapd xmm9, xmm0
    vmovapd xmm9, xmm15
    vmovapd xmm9, xmmword ptr [rax]
    vmovapd xmmword ptr [rax], xmm3
    vmovapd xmm9, xmmword ptr [r9 + 8]
    vmovapd xmmword ptr [r9 + 8], xmm3
    vmovapd xmm9, xmmword ptr [rsp + rcx*4 - 64]
    vmovapd xmmword ptr [rsp + rcx*4 - 64], xmm3
    vmovapd xmm9, xmmword ptr [rbp + r12*8 + 4096]
    vmovapd xmmword ptr [rbp + r12*8 + 4096], xmm3
    vmovapd xmm9, xmmword ptr [rip + .Ld]
    vmovapd xmmword ptr [rip + .Ld], xmm3
    vmovapd ymm0, ymm3
    vmovapd ymm0, ymm9
    vmovapd ymm9, ymm0
    vmovapd ymm9, ymm15
    vmovapd ymm9, ymmword ptr [rax]
    vmovapd ymmword ptr [rax], ymm3
    vmovapd ymm9, ymmword ptr [r9 + 8]
    vmovapd ymmword ptr [r9 + 8], ymm3
    vmovapd ymm9, ymmword ptr [rsp + rcx*4 - 64]
    vmovapd ymmword ptr [rsp + rcx*4 - 64], ymm3
    vmovapd ymm9, ymmword ptr [rbp + r12*8 + 4096]
    vmovapd ymmword ptr [rbp + r12*8 + 4096], ymm3
    vmovapd ymm9, ymmword ptr [rip + .Ld]
    vmovapd ymmword ptr [rip + .Ld], ymm3
    vmovdqa xmm0, xmm3
    vmovdqa xmm0, xmm9
    vmovdqa xmm9, xmm0
    vmovdqa xmm9, xmm15
    vmovdqa xmm9, xmmword ptr [rax]
    vmovdqa xmmword ptr [rax], xmm3
    vmovdqa xmm9, xmmword ptr [r9 + 8]
    vmovdqa xmmword ptr [r9 + 8], xmm3
    vmovdqa xmm9, xmmword ptr [rsp + rcx*4 - 64]
    vmovdqa xmmword ptr [rsp + rcx*4 - 64], xmm3
    vmovdqa xmm9, xmmword ptr [rbp + r12*8 + 4096]
    vmovdqa xmmword ptr [rbp + r12*8 + 4096], xmm3
    vmovdqa xmm9, xmmword ptr [rip + .Ld]
    vmovdqa xmmword ptr [rip + .Ld], xmm3
    vmovdqa ymm0, ymm3
    vmovdqa ymm0, ymm9
    vmovdqa ymm9, ymm0
    vmovdqa ymm9, ymm15
    vmovdqa ymm9, ymmword ptr [rax]
    vmovdqa ymmword ptr [rax], ymm3
    vmovdqa ymm9, ymmword ptr [r9 + 8]
    vmovdqa ymmword ptr [r9 + 8], ymm3
    vmovdqa ymm9, ymmword ptr [rsp + rcx*4 - 64]
    vmovdqa ymmword ptr [rsp + rcx*4 - 64], ymm3
    vmovdqa ymm9, ymmword ptr [rbp + r12*8 + 4096]
    vmovdqa ymmword ptr [rbp + r12*8 + 4096], ymm3
    vmovdqa ymm9, ymmword ptr [rip + .Ld]
    vmovdqa ymmword ptr [rip + .Ld], ymm3
    vmovdqu xmm0, xmm3
    vmovdqu xmm0, xmm9
    vmovdqu xmm9, xmm0
    vmovdqu xmm9, xmm15
    vmovdqu xmm9, xmmword ptr [rax]
    vmovdqu xmmword ptr [rax], xmm3
    vmovdqu xmm9, xmmword ptr [r9 + 8]
    vmovdqu xmmword ptr [r9 + 8], xmm3
    vmovdqu xmm9, xmmword ptr [rsp + rcx*4 - 64]
    vmovdqu xmmword ptr [rsp + rcx*4 - 64], xmm3
    vmovdqu xmm9, xmmword ptr [rbp + r12*8 + 4096]
    vmovdqu xmmword ptr [rbp + r12*8 + 4096], xmm3
    vmovdqu xmm9, xmmword ptr [rip + .Ld]
    vmovdqu xmmword ptr [rip + .Ld], xmm3
    vmovdqu ymm0, ymm3
    vmovdqu ymm0, ymm9
    vmovdqu ymm9, ymm0
    vmovdqu ymm9, ymm15
    vmovdqu ymm9, ymmword ptr [rax]
    vmovdqu ymmword ptr [rax], ymm3
    vmovdqu ymm9, ymmword ptr [r9 + 8]
    vmovdqu ymmword ptr [r9 + 8], ymm3
    vmovdqu ymm9, ymmword ptr [rsp + rcx*4 - 64]
    vmovdqu ymmword ptr [rsp + rcx*4 - 64], ymm3
    vmovdqu ymm9, ymmword ptr [rbp + r12*8 + 4096]
    vmovdqu ymmword ptr [rbp + r12*8 + 4096], ymm3
    vmovdqu ymm9, ymmword ptr [rip + .Ld]
    vmovdqu ymmword ptr [rip + .Ld], ymm3
    vmovss xmm0, xmm3, xmm9
    vmovss xmm0, xmm3, xmm15
    vmovss xmm9, xmm3, xmm0
    vmovss xmm15, xmm9, xmm3
    vmovss xmm9, dword ptr [rax]
    vmovss dword ptr [rax], xmm3
    vmovss xmm0, [rax]
    vmovss xmm9, dword ptr [r9 + 8]
    vmovss dword ptr [r9 + 8], xmm3
    vmovss xmm0, [r9 + 8]
    vmovss xmm9, dword ptr [rsp + rcx*4 - 64]
    vmovss dword ptr [rsp + rcx*4 - 64], xmm3
    vmovss xmm0, [rsp + rcx*4 - 64]
    vmovss xmm9, dword ptr [rbp + r12*8 + 4096]
    vmovss dword ptr [rbp + r12*8 + 4096], xmm3
    vmovss xmm0, [rbp + r12*8 + 4096]
    vmovss xmm9, dword ptr [rip + .Ld]
    vmovss dword ptr [rip + .Ld], xmm3
    vmovss xmm0, [rip + .Ld]
    vmovsd xmm0, xmm3, xmm9
    vmovsd xmm0, xmm3, xmm15
    vmovsd xmm9, xmm3, xmm0
    vmovsd xmm15, xmm9, xmm3
    vmovsd xmm9, qword ptr [rax]
    vmovsd qword ptr [rax], xmm3
    vmovsd xmm0, [rax]
    vmovsd xmm9, qword ptr [r9 + 8]
    vmovsd qword ptr [r9 + 8], xmm3
    vmovsd xmm0, [r9 + 8]
    vmovsd xmm9, qword ptr [rsp + rcx*4 - 64]
    vmovsd qword ptr [rsp + rcx*4 - 64], xmm3
    vmovsd xmm0, [rsp + rcx*4 - 64]
    vmovsd xmm9, qword ptr [rbp + r12*8 + 4096]
    vmovsd qword ptr [rbp + r12*8 + 4096], xmm3
    vmovsd xmm0, [rbp + r12*8 + 4096]
    vmovsd xmm9, qword ptr [rip + .Ld]
    vmovsd qword ptr [rip + .Ld], xmm3
    vmovsd xmm0, [rip + .Ld]
    vaddps xmm0, xmm3, xmm9
    vaddps xmm9, xmm15, xmm0
    vaddps xmm3, xmm9, xmm15
    vaddps xmm9, xmm3, xmmword ptr [rax]
    vaddps xmm9, xmm3, xmmword ptr [r9 + 8]
    vaddps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vaddps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vaddps ymm0, ymm3, ymm9
    vaddps ymm9, ymm15, ymm0
    vaddps ymm3, ymm9, ymm15
    vaddps ymm9, ymm3, ymmword ptr [rax]
    vaddps ymm9, ymm3, ymmword ptr [r9 + 8]
    vaddps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vaddps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vaddpd xmm0, xmm3, xmm9
    vaddpd xmm9, xmm15, xmm0
    vaddpd xmm3, xmm9, xmm15
    vaddpd xmm9, xmm3, xmmword ptr [rax]
    vaddpd xmm9, xmm3, xmmword ptr [r9 + 8]
    vaddpd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vaddpd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vaddpd ymm0, ymm3, ymm9
    vaddpd ymm9, ymm15, ymm0
    vaddpd ymm3, ymm9, ymm15
    vaddpd ymm9, ymm3, ymmword ptr [rax]
    vaddpd ymm9, ymm3, ymmword ptr [r9 + 8]
    vaddpd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vaddpd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vaddss xmm0, xmm3, xmm9
    vaddss xmm9, xmm15, xmm0
    vaddss xmm3, xmm9, xmm15
    vaddss xmm9, xmm3, dword ptr [rax]
    vaddss xmm9, xmm3, dword ptr [r9 + 8]
    vaddss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vaddss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vaddsd xmm0, xmm3, xmm9
    vaddsd xmm9, xmm15, xmm0
    vaddsd xmm3, xmm9, xmm15
    vaddsd xmm9, xmm3, qword ptr [rax]
    vaddsd xmm9, xmm3, qword ptr [r9 + 8]
    vaddsd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vaddsd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vmulps xmm0, xmm3, xmm9
    vmulps xmm9, xmm15, xmm0
    vmulps xmm3, xmm9, xmm15
    vmulps xmm9, xmm3, xmmword ptr [rax]
    vmulps xmm9, xmm3, xmmword ptr [r9 + 8]
    vmulps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vmulps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vmulps ymm0, ymm3, ymm9
    vmulps ymm9, ymm15, ymm0
    vmulps ymm3, ymm9, ymm15
    vmulps ymm9, ymm3, ymmword ptr [rax]
    vmulps ymm9, ymm3, ymmword ptr [r9 + 8]
    vmulps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vmulps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vmulpd xmm0, xmm3, xmm9
    vmulpd xmm9, xmm15, xmm0
    vmulpd xmm3, xmm9, xmm15
    vmulpd xmm9, xmm3, xmmword ptr [rax]
    vmulpd xmm9, xmm3, xmmword ptr [r9 + 8]
    vmulpd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vmulpd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vmulpd ymm0, ymm3, ymm9
    vmulpd ymm9, ymm15, ymm0
    vmulpd ymm3, ymm9, ymm15
    vmulpd ymm9, ymm3, ymmword ptr [rax]
    vmulpd ymm9, ymm3, ymmword ptr [r9 + 8]
    vmulpd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vmulpd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vmulss xmm0, xmm3, xmm9
    vmulss xmm9, xmm15, xmm0
    vmulss xmm3, xmm9, xmm15
    vmulss xmm9, xmm3, dword ptr [rax]
    vmulss xmm9, xmm3, dword ptr [r9 + 8]
    vmulss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vmulss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vmulsd xmm0, xmm3, xmm9
    vmulsd xmm9, xmm15, xmm0
    vmulsd xmm3, xmm9, xmm15
    vmulsd xmm9, xmm3, qword ptr [rax]
    vmulsd xmm9, xmm3, qword ptr [r9 + 8]
    vmulsd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vmulsd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vsubps xmm0, xmm3, xmm9
    vsubps xmm9, xmm15, xmm0
    vsubps xmm3, xmm9, xmm15
    vsubps xmm9, xmm3, xmmword ptr [rax]
    vsubps xmm9, xmm3, xmmword ptr [r9 + 8]
    vsubps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vsubps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vsubps ymm0, ymm3, ymm9
    vsubps ymm9, ymm15, ymm0
    vsubps ymm3, ymm9, ymm15
    vsubps ymm9, ymm3, ymmword ptr [rax]
    vsubps ymm9, ymm3, ymmword ptr [r9 + 8]
    vsubps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vsubps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vsubpd xmm0, xmm3, xmm9
    vsubpd xmm9, xmm15, xmm0
    vsubpd xmm3, xmm9, xmm15
    vsubpd xmm9, xmm3, xmmword ptr [rax]
    vsubpd xmm9, xmm3, xmmword ptr [r9 + 8]
    vsubpd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vsubpd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vsubpd ymm0, ymm3, ymm9
    vsubpd ymm9, ymm15, ymm0
    vsubpd ymm3, ymm9, ymm15
    vsubpd ymm9, ymm3, ymmword ptr [rax]
    vsubpd ymm9, ymm3, ymmword ptr [r9 + 8]
    vsubpd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vsubpd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vsubss xmm0, xmm3, xmm9
    vsubss xmm9, xmm15, xmm0
    vsubss xmm3, xmm9, xmm15
    vsubss xmm9, xmm3, dword ptr [rax]
    vsubss xmm9, xmm3, dword ptr [r9 + 8]
    vsubss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vsubss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vsubsd xmm0, xmm3, xmm9
    vsubsd xmm9, xmm15, xmm0
    vsubsd xmm3, xmm9, xmm15
    vsubsd xmm9, xmm3, qword ptr [rax]
    vsubsd xmm9, xmm3, qword ptr [r9 + 8]
    vsubsd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vsubsd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vminps xmm0, xmm3, xmm9
    vminps xmm9, xmm15, xmm0
    vminps xmm3, xmm9, xmm15
    vminps xmm9, xmm3, xmmword ptr [rax]
    vminps xmm9, xmm3, xmmword ptr [r9 + 8]
    vminps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vminps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vminps ymm0, ymm3, ymm9
    vminps ymm9, ymm15, ymm0
    vminps ymm3, ymm9, ymm15
    vminps ymm9, ymm3, ymmword ptr [rax]
    vminps ymm9, ymm3, ymmword ptr [r9 + 8]
    vminps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vminps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vminpd xmm0, xmm3, xmm9
    vminpd xmm9, xmm15, xmm0
    vminpd xmm3, xmm9, xmm15
    vminpd xmm9, xmm3, xmmword ptr [rax]
    vminpd xmm9, xmm3, xmmword ptr [r9 + 8]
    vminpd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vminpd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vminpd ymm0, ymm3, ymm9
    vminpd ymm9, ymm15, ymm0
    vminpd ymm3, ymm9, ymm15
    vminpd ymm9, ymm3, ymmword ptr [rax]
    vminpd ymm9, ymm3, ymmword ptr [r9 + 8]
    vminpd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vminpd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vminss xmm0, xmm3, xmm9
    vminss xmm9, xmm15, xmm0
    vminss xmm3, xmm9, xmm15
    vminss xmm9, xmm3, dword ptr [rax]
    vminss xmm9, xmm3, dword ptr [r9 + 8]
    vminss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vminss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vminsd xmm0, xmm3, xmm9
    vminsd xmm9, xmm15, xmm0
    vminsd xmm3, xmm9, xmm15
    vminsd xmm9, xmm3, qword ptr [rax]
    vminsd xmm9, xmm3, qword ptr [r9 + 8]
    vminsd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vminsd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vdivps xmm0, xmm3, xmm9
    vdivps xmm9, xmm15, xmm0
    vdivps xmm3, xmm9, xmm15
    vdivps xmm9, xmm3, xmmword ptr [rax]
    vdivps xmm9, xmm3, xmmword ptr [r9 + 8]
    vdivps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vdivps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vdivps ymm0, ymm3, ymm9
    vdivps ymm9, ymm15, ymm0
    vdivps ymm3, ymm9, ymm15
    vdivps ymm9, ymm3, ymmword ptr [rax]
    vdivps ymm9, ymm3, ymmword ptr [r9 + 8]
    vdivps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vdivps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vdivpd xmm0, xmm3, xmm9
    vdivpd xmm9, xmm15, xmm0
    vdivpd xmm3, xmm9, xmm15
    vdivpd xmm9, xmm3, xmmword ptr [rax]
    vdivpd xmm9, xmm3, xmmword ptr [r9 + 8]
    vdivpd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vdivpd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vdivpd ymm0, ymm3, ymm9
    vdivpd ymm9, ymm15, ymm0
    vdivpd ymm3, ymm9, ymm15
    vdivpd ymm9, ymm3, ymmword ptr [rax]
    vdivpd ymm9, ymm3, ymmword ptr [r9 + 8]
    vdivpd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vdivpd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vdivss xmm0, xmm3, xmm9
    vdivss xmm9, xmm15, xmm0
    vdivss xmm3, xmm9, xmm15
    vdivss xmm9, xmm3, dword ptr [rax]
    vdivss xmm9, xmm3, dword ptr [r9 + 8]
    vdivss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vdivss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vdivsd xmm0, xmm3, xmm9
    vdivsd xmm9, xmm15, xmm0
    vdivsd xmm3, xmm9, xmm15
    vdivsd xmm9, xmm3, qword ptr [rax]
    vdivsd xmm9, xmm3, qword ptr [r9 + 8]
    vdivsd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vdivsd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vmaxps xmm0, xmm3, xmm9
    vmaxps xmm9, xmm15, xmm0
    vmaxps xmm3, xmm9, xmm15
    vmaxps xmm9, xmm3, xmmword ptr [rax]
    vmaxps xmm9, xmm3, xmmword ptr [r9 + 8]
    vmaxps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vmaxps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vmaxps ymm0, ymm3, ymm9
    vmaxps ymm9, ymm15, ymm0
    vmaxps ymm3, ymm9, ymm15
    vmaxps ymm9, ymm3, ymmword ptr [rax]
    vmaxps ymm9, ymm3, ymmword ptr [r9 + 8]
    vmaxps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vmaxps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vmaxpd xmm0, xmm3, xmm9
    vmaxpd xmm9, xmm15, xmm0
    vmaxpd xmm3, xmm9, xmm15
    vmaxpd xmm9, xmm3, xmmword ptr [rax]
    vmaxpd xmm9, xmm3, xmmword ptr [r9 + 8]
    vmaxpd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vmaxpd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vmaxpd ymm0, ymm3, ymm9
    vmaxpd ymm9, ymm15, ymm0
    vmaxpd ymm3, ymm9, ymm15
    vmaxpd ymm9, ymm3, ymmword ptr [rax]
    vmaxpd ymm9, ymm3, ymmword ptr [r9 + 8]
    vmaxpd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vmaxpd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vmaxss xmm0, xmm3, xmm9
    vmaxss xmm9, xmm15, xmm0
    vmaxss xmm3, xmm9, xmm15
    vmaxss xmm9, xmm3, dword ptr [rax]
    vmaxss xmm9, xmm3, dword ptr [r9 + 8]
    vmaxss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vmaxss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vmaxsd xmm0, xmm3, xmm9
    vmaxsd xmm9, xmm15, xmm0
    vmaxsd xmm3, xmm9, xmm15
    vmaxsd xmm9, xmm3, qword ptr [rax]
    vmaxsd xmm9, xmm3, qword ptr [r9 + 8]
    vmaxsd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vmaxsd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vandps xmm0, xmm3, xmm9
    vandps xmm9, xmm15, xmm0
    vandps xmm3, xmm9, xmm15
    vandps xmm9, xmm3, xmmword ptr [rax]
    vandps xmm9, xmm3, xmmword ptr [r9 + 8]
    vandps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vandps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vandps ymm0, ymm3, ymm9
    vandps ymm9, ymm15, ymm0
    vandps ymm3, ymm9, ymm15
    vandps ymm9, ymm3, ymmword ptr [rax]
    vandps ymm9, ymm3, ymmword ptr [r9 + 8]
    vandps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vandps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vandpd xmm0, xmm3, xmm9
    vandpd xmm9, xmm15, xmm0
    vandpd xmm3, xmm9, xmm15
    vandpd xmm9, xmm3, xmmword ptr [rax]
    vandpd xmm9, xmm3, xmmword ptr [r9 + 8]
    vandpd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vandpd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vandpd ymm0, ymm3, ymm9
    vandpd ymm9, ymm15, ymm0
    vandpd ymm3, ymm9, ymm15
    vandpd ymm9, ymm3, ymmword ptr [rax]
    vandpd ymm9, ymm3, ymmword ptr [r9 + 8]
    vandpd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vandpd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vandnps xmm0, xmm3, xmm9
    vandnps xmm9, xmm15, xmm0
    vandnps xmm3, xmm9, xmm15
    vandnps xmm9, xmm3, xmmword ptr [rax]
    vandnps xmm9, xmm3, xmmword ptr [r9 + 8]
    vandnps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vandnps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vandnps ymm0, ymm3, ymm9
    vandnps ymm9, ymm15, ymm0
    vandnps ymm3, ymm9, ymm15
    vandnps ymm9, ymm3, ymmword ptr [rax]
    vandnps ymm9, ymm3, ymmword ptr [r9 + 8]
    vandnps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vandnps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vandnpd xmm0, xmm3, xmm9
    vandnpd xmm9, xmm15, xmm0
    vandnpd xmm3, xmm9, xmm15
    vandnpd xmm9, xmm3, xmmword ptr [rax]
    vandnpd xmm9, xmm3, xmmword ptr [r9 + 8]
    vandnpd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vandnpd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vandnpd ymm0, ymm3, ymm9
    vandnpd ymm9, ymm15, ymm0
    vandnpd ymm3, ymm9, ymm15
    vandnpd ymm9, ymm3, ymmword ptr [rax]
    vandnpd ymm9, ymm3, ymmword ptr [r9 + 8]
    vandnpd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vandnpd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vorps xmm0, xmm3, xmm9
    vorps xmm9, xmm15, xmm0
    vorps xmm3, xmm9, xmm15
    vorps xmm9, xmm3, xmmword ptr [rax]
    vorps xmm9, xmm3, xmmword ptr [r9 + 8]
    vorps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vorps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vorps ymm0, ymm3, ymm9
    vorps ymm9, ymm15, ymm0
    vorps ymm3, ymm9, ymm15
    vorps ymm9, ymm3, ymmword ptr [rax]
    vorps ymm9, ymm3, ymmword ptr [r9 + 8]
    vorps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vorps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vorpd xmm0, xmm3, xmm9
    vorpd xmm9, xmm15, xmm0
    vorpd xmm3, xmm9, xmm15
    vorpd xmm9, xmm3, xmmword ptr [rax]
    vorpd xmm9, xmm3, xmmword ptr [r9 + 8]
    vorpd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vorpd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vorpd ymm0, ymm3, ymm9
    vorpd ymm9, ymm15, ymm0
    vorpd ymm3, ymm9, ymm15
    vorpd ymm9, ymm3, ymmword ptr [rax]
    vorpd ymm9, ymm3, ymmword ptr [r9 + 8]
    vorpd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vorpd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vxorps xmm0, xmm3, xmm9
    vxorps xmm9, xmm15, xmm0
    vxorps xmm3, xmm9, xmm15
    vxorps xmm9, xmm3, xmmword ptr [rax]
    vxorps xmm9, xmm3, xmmword ptr [r9 + 8]
    vxorps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vxorps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vxorps ymm0, ymm3, ymm9
    vxorps ymm9, ymm15, ymm0
    vxorps ymm3, ymm9, ymm15
    vxorps ymm9, ymm3, ymmword ptr [rax]
    vxorps ymm9, ymm3, ymmword ptr [r9 + 8]
    vxorps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vxorps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vxorpd xmm0, xmm3, xmm9
    vxorpd xmm9, xmm15, xmm0
    vxorpd xmm3, xmm9, xmm15
    vxorpd xmm9, xmm3, xmmword ptr [rax]
    vxorpd xmm9, xmm3, xmmword ptr [r9 + 8]
    vxorpd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vxorpd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vxorpd ymm0, ymm3, ymm9
    vxorpd ymm9, ymm15, ymm0
    vxorpd ymm3, ymm9, ymm15
    vxorpd ymm9, ymm3, ymmword ptr [rax]
    vxorpd ymm9, ymm3, ymmword ptr [r9 + 8]
    vxorpd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vxorpd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vsqrtps xmm0, xmm3
    vsqrtps xmm9, xmm15
    vsqrtps xmm3, xmm9
    vsqrtps xmm9, xmmword ptr [rax]
    vsqrtps xmm9, xmmword ptr [r9 + 8]
    vsqrtps xmm9, xmmword ptr [rsp + rcx*4 - 64]
    vsqrtps xmm9, xmmword ptr [rbp + r12*8 + 4096]
    vsqrtps ymm0, ymm3
    vsqrtps ymm9, ymm15
    vsqrtps ymm3, ymm9
    vsqrtps ymm9, ymmword ptr [rax]
    vsqrtps ymm9, ymmword ptr [r9 + 8]
    vsqrtps ymm9, ymmword ptr [rsp + rcx*4 - 64]
    vsqrtps ymm9, ymmword ptr [rbp + r12*8 + 4096]
    vcmpps xmm0, xmm3, xmm9, 1
    vcmpps xmm9, xmm15, xmm0, 1
    vcmpps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64], 7
    vcmpps ymm0, ymm3, ymm9, 1
    vcmpps ymm9, ymm15, ymm0, 1
    vcmpps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64], 7
    vsqrtpd xmm0, xmm3
    vsqrtpd xmm9, xmm15
    vsqrtpd xmm3, xmm9
    vsqrtpd xmm9, xmmword ptr [rax]
    vsqrtpd xmm9, xmmword ptr [r9 + 8]
    vsqrtpd xmm9, xmmword ptr [rsp + rcx*4 - 64]
    vsqrtpd xmm9, xmmword ptr [rbp + r12*8 + 4096]
    vsqrtpd ymm0, ymm3
    vsqrtpd ymm9, ymm15
    vsqrtpd ymm3, ymm9
    vsqrtpd ymm9, ymmword ptr [rax]
    vsqrtpd ymm9, ymmword ptr [r9 + 8]
    vsqrtpd ymm9, ymmword ptr [rsp + rcx*4 - 64]
    vsqrtpd ymm9, ymmword ptr [rbp + r12*8 + 4096]
    vcmppd xmm0, xmm3, xmm9, 1
    vcmppd xmm9, xmm15, xmm0, 1
    vcmppd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64], 7
    vcmppd ymm0, ymm3, ymm9, 1
    vcmppd ymm9, ymm15, ymm0, 1
    vcmppd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64], 7
    vsqrtss xmm0, xmm3, xmm9
    vsqrtss xmm9, xmm15, xmm0
    vsqrtss xmm3, xmm9, xmm15
    vsqrtss xmm9, xmm3, dword ptr [rax]
    vsqrtss xmm9, xmm3, dword ptr [r9 + 8]
    vsqrtss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vsqrtss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vcmpss xmm0, xmm3, xmm9, 1
    vcmpss xmm9, xmm15, xmm0, 1
    vcmpss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64], 7
    vsqrtsd xmm0, xmm3, xmm9
    vsqrtsd xmm9, xmm15, xmm0
    vsqrtsd xmm3, xmm9, xmm15
    vsqrtsd xmm9, xmm3, qword ptr [rax]
    vsqrtsd xmm9, xmm3, qword ptr [r9 + 8]
    vsqrtsd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vsqrtsd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vcmpsd xmm0, xmm3, xmm9, 1
    vcmpsd xmm9, xmm15, xmm0, 1
    vcmpsd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64], 7
    vpaddb xmm0, xmm3, xmm9
    vpaddb xmm9, xmm15, xmm0
    vpaddb xmm3, xmm9, xmm15
    vpaddb xmm9, xmm3, xmmword ptr [rax]
    vpaddb xmm9, xmm3, xmmword ptr [r9 + 8]
    vpaddb xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpaddb xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpaddb ymm0, ymm3, ymm9
    vpaddb ymm9, ymm15, ymm0
    vpaddb ymm3, ymm9, ymm15
    vpaddb ymm9, ymm3, ymmword ptr [rax]
    vpaddb ymm9, ymm3, ymmword ptr [r9 + 8]
    vpaddb ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpaddb ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpaddw xmm0, xmm3, xmm9
    vpaddw xmm9, xmm15, xmm0
    vpaddw xmm3, xmm9, xmm15
    vpaddw xmm9, xmm3, xmmword ptr [rax]
    vpaddw xmm9, xmm3, xmmword ptr [r9 + 8]
    vpaddw xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpaddw xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpaddw ymm0, ymm3, ymm9
    vpaddw ymm9, ymm15, ymm0
    vpaddw ymm3, ymm9, ymm15
    vpaddw ymm9, ymm3, ymmword ptr [rax]
    vpaddw ymm9, ymm3, ymmword ptr [r9 + 8]
    vpaddw ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpaddw ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpaddd xmm0, xmm3, xmm9
    vpaddd xmm9, xmm15, xmm0
    vpaddd xmm3, xmm9, xmm15
    vpaddd xmm9, xmm3, xmmword ptr [rax]
    vpaddd xmm9, xmm3, xmmword ptr [r9 + 8]
    vpaddd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpaddd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpaddd ymm0, ymm3, ymm9
    vpaddd ymm9, ymm15, ymm0
    vpaddd ymm3, ymm9, ymm15
    vpaddd ymm9, ymm3, ymmword ptr [rax]
    vpaddd ymm9, ymm3, ymmword ptr [r9 + 8]
    vpaddd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpaddd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpaddq xmm0, xmm3, xmm9
    vpaddq xmm9, xmm15, xmm0
    vpaddq xmm3, xmm9, xmm15
    vpaddq xmm9, xmm3, xmmword ptr [rax]
    vpaddq xmm9, xmm3, xmmword ptr [r9 + 8]
    vpaddq xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpaddq xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpaddq ymm0, ymm3, ymm9
    vpaddq ymm9, ymm15, ymm0
    vpaddq ymm3, ymm9, ymm15
    vpaddq ymm9, ymm3, ymmword ptr [rax]
    vpaddq ymm9, ymm3, ymmword ptr [r9 + 8]
    vpaddq ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpaddq ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpsubb xmm0, xmm3, xmm9
    vpsubb xmm9, xmm15, xmm0
    vpsubb xmm3, xmm9, xmm15
    vpsubb xmm9, xmm3, xmmword ptr [rax]
    vpsubb xmm9, xmm3, xmmword ptr [r9 + 8]
    vpsubb xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpsubb xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpsubb ymm0, ymm3, ymm9
    vpsubb ymm9, ymm15, ymm0
    vpsubb ymm3, ymm9, ymm15
    vpsubb ymm9, ymm3, ymmword ptr [rax]
    vpsubb ymm9, ymm3, ymmword ptr [r9 + 8]
    vpsubb ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpsubb ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpsubw xmm0, xmm3, xmm9
    vpsubw xmm9, xmm15, xmm0
    vpsubw xmm3, xmm9, xmm15
    vpsubw xmm9, xmm3, xmmword ptr [rax]
    vpsubw xmm9, xmm3, xmmword ptr [r9 + 8]
    vpsubw xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpsubw xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpsubw ymm0, ymm3, ymm9
    vpsubw ymm9, ymm15, ymm0
    vpsubw ymm3, ymm9, ymm15
    vpsubw ymm9, ymm3, ymmword ptr [rax]
    vpsubw ymm9, ymm3, ymmword ptr [r9 + 8]
    vpsubw ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpsubw ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpsubd xmm0, xmm3, xmm9
    vpsubd xmm9, xmm15, xmm0
    vpsubd xmm3, xmm9, xmm15
    vpsubd xmm9, xmm3, xmmword ptr [rax]
    vpsubd xmm9, xmm3, xmmword ptr [r9 + 8]
    vpsubd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpsubd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpsubd ymm0, ymm3, ymm9
    vpsubd ymm9, ymm15, ymm0
    vpsubd ymm3, ymm9, ymm15
    vpsubd ymm9, ymm3, ymmword ptr [rax]
    vpsubd ymm9, ymm3, ymmword ptr [r9 + 8]
    vpsubd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpsubd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpsubq xmm0, xmm3, xmm9
    vpsubq xmm9, xmm15, xmm0
    vpsubq xmm3, xmm9, xmm15
    vpsubq xmm9, xmm3, xmmword ptr [rax]
    vpsubq xmm9, xmm3, xmmword ptr [r9 + 8]
    vpsubq xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpsubq xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpsubq ymm0, ymm3, ymm9
    vpsubq ymm9, ymm15, ymm0
    vpsubq ymm3, ymm9, ymm15
    vpsubq ymm9, ymm3, ymmword ptr [rax]
    vpsubq ymm9, ymm3, ymmword ptr [r9 + 8]
    vpsubq ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpsubq ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpand xmm0, xmm3, xmm9
    vpand xmm9, xmm15, xmm0
    vpand xmm3, xmm9, xmm15
    vpand xmm9, xmm3, xmmword ptr [rax]
    vpand xmm9, xmm3, xmmword ptr [r9 + 8]
    vpand xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpand xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpand ymm0, ymm3, ymm9
    vpand ymm9, ymm15, ymm0
    vpand ymm3, ymm9, ymm15
    vpand ymm9, ymm3, ymmword ptr [rax]
    vpand ymm9, ymm3, ymmword ptr [r9 + 8]
    vpand ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpand ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpandn xmm0, xmm3, xmm9
    vpandn xmm9, xmm15, xmm0
    vpandn xmm3, xmm9, xmm15
    vpandn xmm9, xmm3, xmmword ptr [rax]
    vpandn xmm9, xmm3, xmmword ptr [r9 + 8]
    vpandn xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpandn xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpandn ymm0, ymm3, ymm9
    vpandn ymm9, ymm15, ymm0
    vpandn ymm3, ymm9, ymm15
    vpandn ymm9, ymm3, ymmword ptr [rax]
    vpandn ymm9, ymm3, ymmword ptr [r9 + 8]
    vpandn ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpandn ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpor xmm0, xmm3, xmm9
    vpor xmm9, xmm15, xmm0
    vpor xmm3, xmm9, xmm15
    vpor xmm9, xmm3, xmmword ptr [rax]
    vpor xmm9, xmm3, xmmword ptr [r9 + 8]
    vpor xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpor xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpor ymm0, ymm3, ymm9
    vpor ymm9, ymm15, ymm0
    vpor ymm3, ymm9, ymm15
    vpor ymm9, ymm3, ymmword ptr [rax]
    vpor ymm9, ymm3, ymmword ptr [r9 + 8]
    vpor ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpor ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpxor xmm0, xmm3, xmm9
    vpxor xmm9, xmm15, xmm0
    vpxor xmm3, xmm9, xmm15
    vpxor xmm9, xmm3, xmmword ptr [rax]
    vpxor xmm9, xmm3, xmmword ptr [r9 + 8]
    vpxor xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpxor xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpxor ymm0, ymm3, ymm9
    vpxor ymm9, ymm15, ymm0
    vpxor ymm3, ymm9, ymm15
    vpxor ymm9, ymm3, ymmword ptr [rax]
    vpxor ymm9, ymm3, ymmword ptr [r9 + 8]
    vpxor ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpxor ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpcmpeqb xmm0, xmm3, xmm9
    vpcmpeqb xmm9, xmm15, xmm0
    vpcmpeqb xmm3, xmm9, xmm15
    vpcmpeqb xmm9, xmm3, xmmword ptr [rax]
    vpcmpeqb xmm9, xmm3, xmmword ptr [r9 + 8]
    vpcmpeqb xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpcmpeqb xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpcmpeqb ymm0, ymm3, ymm9
    vpcmpeqb ymm9, ymm15, ymm0
    vpcmpeqb ymm3, ymm9, ymm15
    vpcmpeqb ymm9, ymm3, ymmword ptr [rax]
    vpcmpeqb ymm9, ymm3, ymmword ptr [r9 + 8]
    vpcmpeqb ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpcmpeqb ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpcmpeqw xmm0, xmm3, xmm9
    vpcmpeqw xmm9, xmm15, xmm0
    vpcmpeqw xmm3, xmm9, xmm15
    vpcmpeqw xmm9, xmm3, xmmword ptr [rax]
    vpcmpeqw xmm9, xmm3, xmmword ptr [r9 + 8]
    vpcmpeqw xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpcmpeqw xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpcmpeqw ymm0, ymm3, ymm9
    vpcmpeqw ymm9, ymm15, ymm0
    vpcmpeqw ymm3, ymm9, ymm15
    vpcmpeqw ymm9, ymm3, ymmword ptr [rax]
    vpcmpeqw ymm9, ymm3, ymmword ptr [r9 + 8]
    vpcmpeqw ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpcmpeqw ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpcmpeqd xmm0, xmm3, xmm9
    vpcmpeqd xmm9, xmm15, xmm0
    vpcmpeqd xmm3, xmm9, xmm15
    vpcmpeqd xmm9, xmm3, xmmword ptr [rax]
    vpcmpeqd xmm9, xmm3, xmmword ptr [r9 + 8]
    vpcmpeqd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpcmpeqd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpcmpeqd ymm0, ymm3, ymm9
    vpcmpeqd ymm9, ymm15, ymm0
    vpcmpeqd ymm3, ymm9, ymm15
    vpcmpeqd ymm9, ymm3, ymmword ptr [rax]
    vpcmpeqd ymm9, ymm3, ymmword ptr [r9 + 8]
    vpcmpeqd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpcmpeqd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpcmpgtb xmm0, xmm3, xmm9
    vpcmpgtb xmm9, xmm15, xmm0
    vpcmpgtb xmm3, xmm9, xmm15
    vpcmpgtb xmm9, xmm3, xmmword ptr [rax]
    vpcmpgtb xmm9, xmm3, xmmword ptr [r9 + 8]
    vpcmpgtb xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpcmpgtb xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpcmpgtb ymm0, ymm3, ymm9
    vpcmpgtb ymm9, ymm15, ymm0
    vpcmpgtb ymm3, ymm9, ymm15
    vpcmpgtb ymm9, ymm3, ymmword ptr [rax]
    vpcmpgtb ymm9, ymm3, ymmword ptr [r9 + 8]
    vpcmpgtb ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpcmpgtb ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpcmpgtw xmm0, xmm3, xmm9
    vpcmpgtw xmm9, xmm15, xmm0
    vpcmpgtw xmm3, xmm9, xmm15
    vpcmpgtw xmm9, xmm3, xmmword ptr [rax]
    vpcmpgtw xmm9, xmm3, xmmword ptr [r9 + 8]
    vpcmpgtw xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpcmpgtw xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpcmpgtw ymm0, ymm3, ymm9
    vpcmpgtw ymm9, ymm15, ymm0
    vpcmpgtw ymm3, ymm9, ymm15
    vpcmpgtw ymm9, ymm3, ymmword ptr [rax]
    vpcmpgtw ymm9, ymm3, ymmword ptr [r9 + 8]
    vpcmpgtw ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpcmpgtw ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpcmpgtd xmm0, xmm3, xmm9
    vpcmpgtd xmm9, xmm15, xmm0
    vpcmpgtd xmm3, xmm9, xmm15
    vpcmpgtd xmm9, xmm3, xmmword ptr [rax]
    vpcmpgtd xmm9, xmm3, xmmword ptr [r9 + 8]
    vpcmpgtd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpcmpgtd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpcmpgtd ymm0, ymm3, ymm9
    vpcmpgtd ymm9, ymm15, ymm0
    vpcmpgtd ymm3, ymm9, ymm15
    vpcmpgtd ymm9, ymm3, ymmword ptr [rax]
    vpcmpgtd ymm9, ymm3, ymmword ptr [r9 + 8]
    vpcmpgtd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpcmpgtd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpminub xmm0, xmm3, xmm9
    vpminub xmm9, xmm15, xmm0
    vpminub xmm3, xmm9, xmm15
    vpminub xmm9, xmm3, xmmword ptr [rax]
    vpminub xmm9, xmm3, xmmword ptr [r9 + 8]
    vpminub xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpminub xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpminub ymm0, ymm3, ymm9
    vpminub ymm9, ymm15, ymm0
    vpminub ymm3, ymm9, ymm15
    vpminub ymm9, ymm3, ymmword ptr [rax]
    vpminub ymm9, ymm3, ymmword ptr [r9 + 8]
    vpminub ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpminub ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpmaxub xmm0, xmm3, xmm9
    vpmaxub xmm9, xmm15, xmm0
    vpmaxub xmm3, xmm9, xmm15
    vpmaxub xmm9, xmm3, xmmword ptr [rax]
    vpmaxub xmm9, xmm3, xmmword ptr [r9 + 8]
    vpmaxub xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpmaxub xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpmaxub ymm0, ymm3, ymm9
    vpmaxub ymm9, ymm15, ymm0
    vpmaxub ymm3, ymm9, ymm15
    vpmaxub ymm9, ymm3, ymmword ptr [rax]
    vpmaxub ymm9, ymm3, ymmword ptr [r9 + 8]
    vpmaxub ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpmaxub ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpsadbw xmm0, xmm3, xmm9
    vpsadbw xmm9, xmm15, xmm0
    vpsadbw xmm3, xmm9, xmm15
    vpsadbw xmm9, xmm3, xmmword ptr [rax]
    vpsadbw xmm9, xmm3, xmmword ptr [r9 + 8]
    vpsadbw xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpsadbw xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpsadbw ymm0, ymm3, ymm9
    vpsadbw ymm9, ymm15, ymm0
    vpsadbw ymm3, ymm9, ymm15
    vpsadbw ymm9, ymm3, ymmword ptr [rax]
    vpsadbw ymm9, ymm3, ymmword ptr [r9 + 8]
    vpsadbw ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpsadbw ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vunpckhpd xmm0, xmm3, xmm9
    vunpckhpd xmm9, xmm15, xmm0
    vunpckhpd xmm3, xmm9, xmm15
    vunpckhpd xmm9, xmm3, xmmword ptr [rax]
    vunpckhpd xmm9, xmm3, xmmword ptr [r9 + 8]
    vunpckhpd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vunpckhpd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vunpckhpd ymm0, ymm3, ymm9
    vunpckhpd ymm9, ymm15, ymm0
    vunpckhpd ymm3, ymm9, ymm15
    vunpckhpd ymm9, ymm3, ymmword ptr [rax]
    vunpckhpd ymm9, ymm3, ymmword ptr [r9 + 8]
    vunpckhpd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vunpckhpd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vunpcklpd xmm0, xmm3, xmm9
    vunpcklpd xmm9, xmm15, xmm0
    vunpcklpd xmm3, xmm9, xmm15
    vunpcklpd xmm9, xmm3, xmmword ptr [rax]
    vunpcklpd xmm9, xmm3, xmmword ptr [r9 + 8]
    vunpcklpd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vunpcklpd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vunpcklpd ymm0, ymm3, ymm9
    vunpcklpd ymm9, ymm15, ymm0
    vunpcklpd ymm3, ymm9, ymm15
    vunpcklpd ymm9, ymm3, ymmword ptr [rax]
    vunpcklpd ymm9, ymm3, ymmword ptr [r9 + 8]
    vunpcklpd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vunpcklpd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpmullw xmm0, xmm3, xmm9
    vpmullw xmm9, xmm15, xmm0
    vpmullw xmm3, xmm9, xmm15
    vpmullw xmm9, xmm3, xmmword ptr [rax]
    vpmullw xmm9, xmm3, xmmword ptr [r9 + 8]
    vpmullw xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpmullw xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpmullw ymm0, ymm3, ymm9
    vpmullw ymm9, ymm15, ymm0
    vpmullw ymm3, ymm9, ymm15
    vpmullw ymm9, ymm3, ymmword ptr [rax]
    vpmullw ymm9, ymm3, ymmword ptr [r9 + 8]
    vpmullw ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpmullw ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vunpckhps xmm0, xmm3, xmm9
    vunpckhps xmm9, xmm15, xmm0
    vunpckhps xmm3, xmm9, xmm15
    vunpckhps xmm9, xmm3, xmmword ptr [rax]
    vunpckhps xmm9, xmm3, xmmword ptr [r9 + 8]
    vunpckhps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vunpckhps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vunpckhps ymm0, ymm3, ymm9
    vunpckhps ymm9, ymm15, ymm0
    vunpckhps ymm3, ymm9, ymm15
    vunpckhps ymm9, ymm3, ymmword ptr [rax]
    vunpckhps ymm9, ymm3, ymmword ptr [r9 + 8]
    vunpckhps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vunpckhps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vunpcklps xmm0, xmm3, xmm9
    vunpcklps xmm9, xmm15, xmm0
    vunpcklps xmm3, xmm9, xmm15
    vunpcklps xmm9, xmm3, xmmword ptr [rax]
    vunpcklps xmm9, xmm3, xmmword ptr [r9 + 8]
    vunpcklps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vunpcklps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vunpcklps ymm0, ymm3, ymm9
    vunpcklps ymm9, ymm15, ymm0
    vunpcklps ymm3, ymm9, ymm15
    vunpcklps ymm9, ymm3, ymmword ptr [rax]
    vunpcklps ymm9, ymm3, ymmword ptr [r9 + 8]
    vunpcklps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vunpcklps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vmovhlps xmm0, xmm3, xmm9
    vmovhlps xmm9, xmm15, xmm0
    vmovhlps xmm3, xmm9, xmm15
    vmovlhps xmm0, xmm3, xmm9
    vmovlhps xmm9, xmm15, xmm0
    vmovlhps xmm3, xmm9, xmm15
    vhaddps xmm0, xmm3, xmm9
    vhaddps xmm9, xmm15, xmm0
    vhaddps xmm3, xmm9, xmm15
    vhaddps xmm9, xmm3, xmmword ptr [rax]
    vhaddps xmm9, xmm3, xmmword ptr [r9 + 8]
    vhaddps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vhaddps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vhaddps ymm0, ymm3, ymm9
    vhaddps ymm9, ymm15, ymm0
    vhaddps ymm3, ymm9, ymm15
    vhaddps ymm9, ymm3, ymmword ptr [rax]
    vhaddps ymm9, ymm3, ymmword ptr [r9 + 8]
    vhaddps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vhaddps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vhaddpd xmm0, xmm3, xmm9
    vhaddpd xmm9, xmm15, xmm0
    vhaddpd xmm3, xmm9, xmm15
    vhaddpd xmm9, xmm3, xmmword ptr [rax]
    vhaddpd xmm9, xmm3, xmmword ptr [r9 + 8]
    vhaddpd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vhaddpd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vhaddpd ymm0, ymm3, ymm9
    vhaddpd ymm9, ymm15, ymm0
    vhaddpd ymm3, ymm9, ymm15
    vhaddpd ymm9, ymm3, ymmword ptr [rax]
    vhaddpd ymm9, ymm3, ymmword ptr [r9 + 8]
    vhaddpd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vhaddpd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vmovshdup xmm0, xmm3
    vmovshdup xmm9, xmm15
    vmovshdup xmm3, xmm9
    vmovshdup xmm9, xmmword ptr [rax]
    vmovshdup xmm9, xmmword ptr [r9 + 8]
    vmovshdup xmm9, xmmword ptr [rsp + rcx*4 - 64]
    vmovshdup xmm9, xmmword ptr [rbp + r12*8 + 4096]
    vmovshdup ymm0, ymm3
    vmovshdup ymm9, ymm15
    vmovshdup ymm3, ymm9
    vmovshdup ymm9, ymmword ptr [rax]
    vmovshdup ymm9, ymmword ptr [r9 + 8]
    vmovshdup ymm9, ymmword ptr [rsp + rcx*4 - 64]
    vmovshdup ymm9, ymmword ptr [rbp + r12*8 + 4096]
    vmovsldup xmm0, xmm3
    vmovsldup xmm9, xmm15
    vmovsldup xmm3, xmm9
    vmovsldup xmm9, xmmword ptr [rax]
    vmovsldup xmm9, xmmword ptr [r9 + 8]
    vmovsldup xmm9, xmmword ptr [rsp + rcx*4 - 64]
    vmovsldup xmm9, xmmword ptr [rbp + r12*8 + 4096]
    vmovsldup ymm0, ymm3
    vmovsldup ymm9, ymm15
    vmovsldup ymm3, ymm9
    vmovsldup ymm9, ymmword ptr [rax]
    vmovsldup ymm9, ymmword ptr [r9 + 8]
    vmovsldup ymm9, ymmword ptr [rsp + rcx*4 - 64]
    vmovsldup ymm9, ymmword ptr [rbp + r12*8 + 4096]
    vpcmpeqq xmm0, xmm3, xmm9
    vpcmpeqq xmm9, xmm15, xmm0
    vpcmpeqq xmm3, xmm9, xmm15
    vpcmpeqq xmm9, xmm3, xmmword ptr [rax]
    vpcmpeqq xmm9, xmm3, xmmword ptr [r9 + 8]
    vpcmpeqq xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpcmpeqq xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpcmpeqq ymm0, ymm3, ymm9
    vpcmpeqq ymm9, ymm15, ymm0
    vpcmpeqq ymm3, ymm9, ymm15
    vpcmpeqq ymm9, ymm3, ymmword ptr [rax]
    vpcmpeqq ymm9, ymm3, ymmword ptr [r9 + 8]
    vpcmpeqq ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpcmpeqq ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpcmpgtq xmm0, xmm3, xmm9
    vpcmpgtq xmm9, xmm15, xmm0
    vpcmpgtq xmm3, xmm9, xmm15
    vpcmpgtq xmm9, xmm3, xmmword ptr [rax]
    vpcmpgtq xmm9, xmm3, xmmword ptr [r9 + 8]
    vpcmpgtq xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpcmpgtq xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpcmpgtq ymm0, ymm3, ymm9
    vpcmpgtq ymm9, ymm15, ymm0
    vpcmpgtq ymm3, ymm9, ymm15
    vpcmpgtq ymm9, ymm3, ymmword ptr [rax]
    vpcmpgtq ymm9, ymm3, ymmword ptr [r9 + 8]
    vpcmpgtq ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpcmpgtq ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpmulld xmm0, xmm3, xmm9
    vpmulld xmm9, xmm15, xmm0
    vpmulld xmm3, xmm9, xmm15
    vpmulld xmm9, xmm3, xmmword ptr [rax]
    vpmulld xmm9, xmm3, xmmword ptr [r9 + 8]
    vpmulld xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpmulld xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpmulld ymm0, ymm3, ymm9
    vpmulld ymm9, ymm15, ymm0
    vpmulld ymm3, ymm9, ymm15
    vpmulld ymm9, ymm3, ymmword ptr [rax]
    vpmulld ymm9, ymm3, ymmword ptr [r9 + 8]
    vpmulld ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpmulld ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpshufb xmm0, xmm3, xmm9
    vpshufb xmm9, xmm15, xmm0
    vpshufb xmm3, xmm9, xmm15
    vpshufb xmm9, xmm3, xmmword ptr [rax]
    vpshufb xmm9, xmm3, xmmword ptr [r9 + 8]
    vpshufb xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vpshufb xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vpshufb ymm0, ymm3, ymm9
    vpshufb ymm9, ymm15, ymm0
    vpshufb ymm3, ymm9, ymm15
    vpshufb ymm9, ymm3, ymmword ptr [rax]
    vpshufb ymm9, ymm3, ymmword ptr [r9 + 8]
    vpshufb ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpshufb ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpermd ymm0, ymm3, ymm9
    vpermd ymm9, ymm15, ymm0
    vpermd ymm3, ymm9, ymm15
    vpermd ymm9, ymm3, ymmword ptr [rax]
    vpermd ymm9, ymm3, ymmword ptr [r9 + 8]
    vpermd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpermd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vpermps ymm0, ymm3, ymm9
    vpermps ymm9, ymm15, ymm0
    vpermps ymm3, ymm9, ymm15
    vpermps ymm9, ymm3, ymmword ptr [rax]
    vpermps ymm9, ymm3, ymmword ptr [r9 + 8]
    vpermps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vpermps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vptest xmm0, xmm3
    vptest xmm9, xmm15
    vptest xmm3, xmm9
    vptest xmm9, xmmword ptr [rax]
    vptest xmm9, xmmword ptr [r9 + 8]
    vptest xmm9, xmmword ptr [rsp + rcx*4 - 64]
    vptest xmm9, xmmword ptr [rbp + r12*8 + 4096]
    vptest ymm0, ymm3
    vptest ymm9, ymm15
    vptest ymm3, ymm9
    vptest ymm9, ymmword ptr [rax]
    vptest ymm9, ymmword ptr [r9 + 8]
    vptest ymm9, ymmword ptr [rsp + rcx*4 - 64]
    vptest ymm9, ymmword ptr [rbp + r12*8 + 4096]
    vpshufd xmm0, xmm3, 78
    vpshufd xmm9, xmm15, 1
    vpshufd xmm3, xmmword ptr [rsp + rcx*4 - 64], 3
    vpshufd ymm0, ymm3, 78
    vpshufd ymm9, ymm15, 1
    vpshufd ymm3, ymmword ptr [rsp + rcx*4 - 64], 3
    vpermilps xmm0, xmm3, 78
    vpermilps xmm9, xmm15, 1
    vpermilps xmm3, xmmword ptr [rsp + rcx*4 - 64], 3
    vpermilps ymm0, ymm3, 78
    vpermilps ymm9, ymm15, 1
    vpermilps ymm3, ymmword ptr [rsp + rcx*4 - 64], 3
    vroundps xmm0, xmm3, 78
    vroundps xmm9, xmm15, 1
    vroundps xmm3, xmmword ptr [rsp + rcx*4 - 64], 3
    vroundps ymm0, ymm3, 78
    vroundps ymm9, ymm15, 1
    vroundps ymm3, ymmword ptr [rsp + rcx*4 - 64], 3
    vroundpd xmm0, xmm3, 78
    vroundpd xmm9, xmm15, 1
    vroundpd xmm3, xmmword ptr [rsp + rcx*4 - 64], 3
    vroundpd ymm0, ymm3, 78
    vroundpd ymm9, ymm15, 1
    vroundpd ymm3, ymmword ptr [rsp + rcx*4 - 64], 3
    vroundss xmm0, xmm3, xmm9, 1
    vroundss xmm9, xmm15, xmm0, 1
    vroundss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64], 7
    vroundsd xmm0, xmm3, xmm9, 1
    vroundsd xmm9, xmm15, xmm0, 1
    vroundsd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64], 7
    vshufps xmm0, xmm3, xmm9, 1
    vshufps xmm9, xmm15, xmm0, 1
    vshufps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64], 7
    vshufps ymm0, ymm3, ymm9, 1
    vshufps ymm9, ymm15, ymm0, 1
    vshufps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64], 7
    vshufpd xmm0, xmm3, xmm9, 1
    vshufpd xmm9, xmm15, xmm0, 1
    vshufpd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64], 7
    vshufpd ymm0, ymm3, ymm9, 1
    vshufpd ymm9, ymm15, ymm0, 1
    vshufpd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64], 7
    vperm2f128 ymm0, ymm3, ymm9, 1
    vperm2f128 ymm9, ymm15, ymm0, 1
    vperm2f128 ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64], 7
    vperm2i128 ymm0, ymm3, ymm9, 1
    vperm2i128 ymm9, ymm15, ymm0, 1
    vperm2i128 ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64], 7
    vpalignr xmm0, xmm3, xmm9, 1
    vpalignr xmm9, xmm15, xmm0, 1
    vpalignr xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64], 7
    vpalignr ymm0, ymm3, ymm9, 1
    vpalignr ymm9, ymm15, ymm0, 1
    vpalignr ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64], 7
    vpclmulqdq xmm0, xmm3, xmm9, 1
    vpclmulqdq xmm9, xmm15, xmm0, 1
    vpclmulqdq xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64], 7
    vpclmulqdq ymm0, ymm3, ymm9, 1
    vpclmulqdq ymm9, ymm15, ymm0, 1
    vpclmulqdq ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64], 7
    vblendps xmm0, xmm3, xmm9, 1
    vblendps xmm9, xmm15, xmm0, 1
    vblendps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64], 7
    vblendps ymm0, ymm3, ymm9, 1
    vblendps ymm9, ymm15, ymm0, 1
    vblendps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64], 7
    vblendpd xmm0, xmm3, xmm9, 1
    vblendpd xmm9, xmm15, xmm0, 1
    vblendpd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64], 7
    vblendpd ymm0, ymm3, ymm9, 1
    vblendpd ymm9, ymm15, ymm0, 1
    vblendpd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64], 7
    vblendvps xmm0, xmm3, xmm9, xmm15
    vblendvps xmm9, xmm15, xmm0, xmm3
    vblendvps xmm3, xmm9, xmmword ptr [r9 + 8], xmm0
    vblendvps ymm0, ymm3, ymm9, ymm15
    vblendvps ymm9, ymm15, ymm0, ymm3
    vblendvps ymm3, ymm9, ymmword ptr [r9 + 8], ymm0
    vblendvpd xmm0, xmm3, xmm9, xmm15
    vblendvpd xmm9, xmm15, xmm0, xmm3
    vblendvpd xmm3, xmm9, xmmword ptr [r9 + 8], xmm0
    vblendvpd ymm0, ymm3, ymm9, ymm15
    vblendvpd ymm9, ymm15, ymm0, ymm3
    vblendvpd ymm3, ymm9, ymmword ptr [r9 + 8], ymm0
    vpblendvb xmm0, xmm3, xmm9, xmm15
    vpblendvb xmm9, xmm15, xmm0, xmm3
    vpblendvb xmm3, xmm9, xmmword ptr [r9 + 8], xmm0
    vpblendvb ymm0, ymm3, ymm9, ymm15
    vpblendvb ymm9, ymm15, ymm0, ymm3
    vpblendvb ymm3, ymm9, ymmword ptr [r9 + 8], ymm0
    vextractf128 xmm0, ymm3, 1
    vextractf128 xmm9, ymm15, 0
    vextractf128 xmmword ptr [r9 + 8], ymm9, 1
    vextracti128 xmm0, ymm3, 1
    vextracti128 xmm9, ymm15, 0
    vextracti128 xmmword ptr [r9 + 8], ymm9, 1
    vbroadcastss xmm0, xmm3
    vbroadcastss xmm9, xmm15
    vbroadcastss xmm3, xmm9
    vbroadcastss xmm9, [rax]
    vbroadcastss xmm9, [r9 + 8]
    vbroadcastss xmm9, [rsp + rcx*4 - 64]
    vbroadcastss xmm9, [rbp + r12*8 + 4096]
    vpbroadcastb xmm0, xmm3
    vpbroadcastb xmm9, xmm15
    vpbroadcastb xmm3, xmm9
    vpbroadcastb xmm9, [rax]
    vpbroadcastb xmm9, [r9 + 8]
    vpbroadcastb xmm9, [rsp + rcx*4 - 64]
    vpbroadcastb xmm9, [rbp + r12*8 + 4096]
    vpbroadcastb ymm0, xmm3
    vpbroadcastb ymm9, xmm15
    vpbroadcastb ymm3, xmm9
    vpbroadcastb ymm9, [rax]
    vpbroadcastb ymm9, [r9 + 8]
    vpbroadcastb ymm9, [rsp + rcx*4 - 64]
    vpbroadcastb ymm9, [rbp + r12*8 + 4096]
    vpbroadcastw xmm0, xmm3
    vpbroadcastw xmm9, xmm15
    vpbroadcastw xmm3, xmm9
    vpbroadcastw xmm9, [rax]
    vpbroadcastw xmm9, [r9 + 8]
    vpbroadcastw xmm9, [rsp + rcx*4 - 64]
    vpbroadcastw xmm9, [rbp + r12*8 + 4096]
    vpbroadcastw ymm0, xmm3
    vpbroadcastw ymm9, xmm15
    vpbroadcastw ymm3, xmm9
    vpbroadcastw ymm9, [rax]
    vpbroadcastw ymm9, [r9 + 8]
    vpbroadcastw ymm9, [rsp + rcx*4 - 64]
    vpbroadcastw ymm9, [rbp + r12*8 + 4096]
    vpbroadcastd xmm0, xmm3
    vpbroadcastd xmm9, xmm15
    vpbroadcastd xmm3, xmm9
    vpbroadcastd xmm9, [rax]
    vpbroadcastd xmm9, [r9 + 8]
    vpbroadcastd xmm9, [rsp + rcx*4 - 64]
    vpbroadcastd xmm9, [rbp + r12*8 + 4096]
    vpbroadcastd ymm0, xmm3
    vpbroadcastd ymm9, xmm15
    vpbroadcastd ymm3, xmm9
    vpbroadcastd ymm9, [rax]
    vpbroadcastd ymm9, [r9 + 8]
    vpbroadcastd ymm9, [rsp + rcx*4 - 64]
    vpbroadcastd ymm9, [rbp + r12*8 + 4096]
    vpbroadcastq xmm0, xmm3
    vpbroadcastq xmm9, xmm15
    vpbroadcastq xmm3, xmm9
    vpbroadcastq xmm9, [rax]
    vpbroadcastq xmm9, [r9 + 8]
    vpbroadcastq xmm9, [rsp + rcx*4 - 64]
    vpbroadcastq xmm9, [rbp + r12*8 + 4096]
    vpbroadcastq ymm0, xmm3
    vpbroadcastq ymm9, xmm15
    vpbroadcastq ymm3, xmm9
    vpbroadcastq ymm9, [rax]
    vpbroadcastq ymm9, [r9 + 8]
    vpbroadcastq ymm9, [rsp + rcx*4 - 64]
    vpbroadcastq ymm9, [rbp + r12*8 + 4096]
    vfmadd132ps xmm0, xmm3, xmm9
    vfmadd132ps xmm9, xmm15, xmm0
    vfmadd132ps xmm3, xmm9, xmm15
    vfmadd132ps xmm9, xmm3, xmmword ptr [rax]
    vfmadd132ps xmm9, xmm3, xmmword ptr [r9 + 8]
    vfmadd132ps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfmadd132ps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfmadd132ps ymm0, ymm3, ymm9
    vfmadd132ps ymm9, ymm15, ymm0
    vfmadd132ps ymm3, ymm9, ymm15
    vfmadd132ps ymm9, ymm3, ymmword ptr [rax]
    vfmadd132ps ymm9, ymm3, ymmword ptr [r9 + 8]
    vfmadd132ps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfmadd132ps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfmadd132pd xmm0, xmm3, xmm9
    vfmadd132pd xmm9, xmm15, xmm0
    vfmadd132pd xmm3, xmm9, xmm15
    vfmadd132pd xmm9, xmm3, xmmword ptr [rax]
    vfmadd132pd xmm9, xmm3, xmmword ptr [r9 + 8]
    vfmadd132pd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfmadd132pd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfmadd132pd ymm0, ymm3, ymm9
    vfmadd132pd ymm9, ymm15, ymm0
    vfmadd132pd ymm3, ymm9, ymm15
    vfmadd132pd ymm9, ymm3, ymmword ptr [rax]
    vfmadd132pd ymm9, ymm3, ymmword ptr [r9 + 8]
    vfmadd132pd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfmadd132pd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfmadd132ss xmm0, xmm3, xmm9
    vfmadd132ss xmm9, xmm15, xmm0
    vfmadd132ss xmm3, xmm9, xmm15
    vfmadd132ss xmm9, xmm3, dword ptr [rax]
    vfmadd132ss xmm9, xmm3, dword ptr [r9 + 8]
    vfmadd132ss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vfmadd132ss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vfmadd132sd xmm0, xmm3, xmm9
    vfmadd132sd xmm9, xmm15, xmm0
    vfmadd132sd xmm3, xmm9, xmm15
    vfmadd132sd xmm9, xmm3, qword ptr [rax]
    vfmadd132sd xmm9, xmm3, qword ptr [r9 + 8]
    vfmadd132sd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vfmadd132sd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vfmsub132ps xmm0, xmm3, xmm9
    vfmsub132ps xmm9, xmm15, xmm0
    vfmsub132ps xmm3, xmm9, xmm15
    vfmsub132ps xmm9, xmm3, xmmword ptr [rax]
    vfmsub132ps xmm9, xmm3, xmmword ptr [r9 + 8]
    vfmsub132ps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfmsub132ps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfmsub132ps ymm0, ymm3, ymm9
    vfmsub132ps ymm9, ymm15, ymm0
    vfmsub132ps ymm3, ymm9, ymm15
    vfmsub132ps ymm9, ymm3, ymmword ptr [rax]
    vfmsub132ps ymm9, ymm3, ymmword ptr [r9 + 8]
    vfmsub132ps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfmsub132ps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfmsub132pd xmm0, xmm3, xmm9
    vfmsub132pd xmm9, xmm15, xmm0
    vfmsub132pd xmm3, xmm9, xmm15
    vfmsub132pd xmm9, xmm3, xmmword ptr [rax]
    vfmsub132pd xmm9, xmm3, xmmword ptr [r9 + 8]
    vfmsub132pd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfmsub132pd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfmsub132pd ymm0, ymm3, ymm9
    vfmsub132pd ymm9, ymm15, ymm0
    vfmsub132pd ymm3, ymm9, ymm15
    vfmsub132pd ymm9, ymm3, ymmword ptr [rax]
    vfmsub132pd ymm9, ymm3, ymmword ptr [r9 + 8]
    vfmsub132pd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfmsub132pd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfmsub132ss xmm0, xmm3, xmm9
    vfmsub132ss xmm9, xmm15, xmm0
    vfmsub132ss xmm3, xmm9, xmm15
    vfmsub132ss xmm9, xmm3, dword ptr [rax]
    vfmsub132ss xmm9, xmm3, dword ptr [r9 + 8]
    vfmsub132ss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vfmsub132ss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vfmsub132sd xmm0, xmm3, xmm9
    vfmsub132sd xmm9, xmm15, xmm0
    vfmsub132sd xmm3, xmm9, xmm15
    vfmsub132sd xmm9, xmm3, qword ptr [rax]
    vfmsub132sd xmm9, xmm3, qword ptr [r9 + 8]
    vfmsub132sd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vfmsub132sd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vfnmadd132ps xmm0, xmm3, xmm9
    vfnmadd132ps xmm9, xmm15, xmm0
    vfnmadd132ps xmm3, xmm9, xmm15
    vfnmadd132ps xmm9, xmm3, xmmword ptr [rax]
    vfnmadd132ps xmm9, xmm3, xmmword ptr [r9 + 8]
    vfnmadd132ps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfnmadd132ps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfnmadd132ps ymm0, ymm3, ymm9
    vfnmadd132ps ymm9, ymm15, ymm0
    vfnmadd132ps ymm3, ymm9, ymm15
    vfnmadd132ps ymm9, ymm3, ymmword ptr [rax]
    vfnmadd132ps ymm9, ymm3, ymmword ptr [r9 + 8]
    vfnmadd132ps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfnmadd132ps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfnmadd132pd xmm0, xmm3, xmm9
    vfnmadd132pd xmm9, xmm15, xmm0
    vfnmadd132pd xmm3, xmm9, xmm15
    vfnmadd132pd xmm9, xmm3, xmmword ptr [rax]
    vfnmadd132pd xmm9, xmm3, xmmword ptr [r9 + 8]
    vfnmadd132pd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfnmadd132pd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfnmadd132pd ymm0, ymm3, ymm9
    vfnmadd132pd ymm9, ymm15, ymm0
    vfnmadd132pd ymm3, ymm9, ymm15
    vfnmadd132pd ymm9, ymm3, ymmword ptr [rax]
    vfnmadd132pd ymm9, ymm3, ymmword ptr [r9 + 8]
    vfnmadd132pd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfnmadd132pd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfnmadd132ss xmm0, xmm3, xmm9
    vfnmadd132ss xmm9, xmm15, xmm0
    vfnmadd132ss xmm3, xmm9, xmm15
    vfnmadd132ss xmm9, xmm3, dword ptr [rax]
    vfnmadd132ss xmm9, xmm3, dword ptr [r9 + 8]
    vfnmadd132ss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vfnmadd132ss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vfnmadd132sd xmm0, xmm3, xmm9
    vfnmadd132sd xmm9, xmm15, xmm0
    vfnmadd132sd xmm3, xmm9, xmm15
    vfnmadd132sd xmm9, xmm3, qword ptr [rax]
    vfnmadd132sd xmm9, xmm3, qword ptr [r9 + 8]
    vfnmadd132sd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vfnmadd132sd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vfnmsub132ps xmm0, xmm3, xmm9
    vfnmsub132ps xmm9, xmm15, xmm0
    vfnmsub132ps xmm3, xmm9, xmm15
    vfnmsub132ps xmm9, xmm3, xmmword ptr [rax]
    vfnmsub132ps xmm9, xmm3, xmmword ptr [r9 + 8]
    vfnmsub132ps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfnmsub132ps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfnmsub132ps ymm0, ymm3, ymm9
    vfnmsub132ps ymm9, ymm15, ymm0
    vfnmsub132ps ymm3, ymm9, ymm15
    vfnmsub132ps ymm9, ymm3, ymmword ptr [rax]
    vfnmsub132ps ymm9, ymm3, ymmword ptr [r9 + 8]
    vfnmsub132ps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfnmsub132ps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfnmsub132pd xmm0, xmm3, xmm9
    vfnmsub132pd xmm9, xmm15, xmm0
    vfnmsub132pd xmm3, xmm9, xmm15
    vfnmsub132pd xmm9, xmm3, xmmword ptr [rax]
    vfnmsub132pd xmm9, xmm3, xmmword ptr [r9 + 8]
    vfnmsub132pd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfnmsub132pd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfnmsub132pd ymm0, ymm3, ymm9
    vfnmsub132pd ymm9, ymm15, ymm0
    vfnmsub132pd ymm3, ymm9, ymm15
    vfnmsub132pd ymm9, ymm3, ymmword ptr [rax]
    vfnmsub132pd ymm9, ymm3, ymmword ptr [r9 + 8]
    vfnmsub132pd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfnmsub132pd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfnmsub132ss xmm0, xmm3, xmm9
    vfnmsub132ss xmm9, xmm15, xmm0
    vfnmsub132ss xmm3, xmm9, xmm15
    vfnmsub132ss xmm9, xmm3, dword ptr [rax]
    vfnmsub132ss xmm9, xmm3, dword ptr [r9 + 8]
    vfnmsub132ss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vfnmsub132ss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vfnmsub132sd xmm0, xmm3, xmm9
    vfnmsub132sd xmm9, xmm15, xmm0
    vfnmsub132sd xmm3, xmm9, xmm15
    vfnmsub132sd xmm9, xmm3, qword ptr [rax]
    vfnmsub132sd xmm9, xmm3, qword ptr [r9 + 8]
    vfnmsub132sd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vfnmsub132sd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vfmadd213ps xmm0, xmm3, xmm9
    vfmadd213ps xmm9, xmm15, xmm0
    vfmadd213ps xmm3, xmm9, xmm15
    vfmadd213ps xmm9, xmm3, xmmword ptr [rax]
    vfmadd213ps xmm9, xmm3, xmmword ptr [r9 + 8]
    vfmadd213ps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfmadd213ps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfmadd213ps ymm0, ymm3, ymm9
    vfmadd213ps ymm9, ymm15, ymm0
    vfmadd213ps ymm3, ymm9, ymm15
    vfmadd213ps ymm9, ymm3, ymmword ptr [rax]
    vfmadd213ps ymm9, ymm3, ymmword ptr [r9 + 8]
    vfmadd213ps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfmadd213ps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfmadd213pd xmm0, xmm3, xmm9
    vfmadd213pd xmm9, xmm15, xmm0
    vfmadd213pd xmm3, xmm9, xmm15
    vfmadd213pd xmm9, xmm3, xmmword ptr [rax]
    vfmadd213pd xmm9, xmm3, xmmword ptr [r9 + 8]
    vfmadd213pd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfmadd213pd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfmadd213pd ymm0, ymm3, ymm9
    vfmadd213pd ymm9, ymm15, ymm0
    vfmadd213pd ymm3, ymm9, ymm15
    vfmadd213pd ymm9, ymm3, ymmword ptr [rax]
    vfmadd213pd ymm9, ymm3, ymmword ptr [r9 + 8]
    vfmadd213pd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfmadd213pd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfmadd213ss xmm0, xmm3, xmm9
    vfmadd213ss xmm9, xmm15, xmm0
    vfmadd213ss xmm3, xmm9, xmm15
    vfmadd213ss xmm9, xmm3, dword ptr [rax]
    vfmadd213ss xmm9, xmm3, dword ptr [r9 + 8]
    vfmadd213ss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vfmadd213ss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vfmadd213sd xmm0, xmm3, xmm9
    vfmadd213sd xmm9, xmm15, xmm0
    vfmadd213sd xmm3, xmm9, xmm15
    vfmadd213sd xmm9, xmm3, qword ptr [rax]
    vfmadd213sd xmm9, xmm3, qword ptr [r9 + 8]
    vfmadd213sd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vfmadd213sd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vfmsub213ps xmm0, xmm3, xmm9
    vfmsub213ps xmm9, xmm15, xmm0
    vfmsub213ps xmm3, xmm9, xmm15
    vfmsub213ps xmm9, xmm3, xmmword ptr [rax]
    vfmsub213ps xmm9, xmm3, xmmword ptr [r9 + 8]
    vfmsub213ps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfmsub213ps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfmsub213ps ymm0, ymm3, ymm9
    vfmsub213ps ymm9, ymm15, ymm0
    vfmsub213ps ymm3, ymm9, ymm15
    vfmsub213ps ymm9, ymm3, ymmword ptr [rax]
    vfmsub213ps ymm9, ymm3, ymmword ptr [r9 + 8]
    vfmsub213ps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfmsub213ps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfmsub213pd xmm0, xmm3, xmm9
    vfmsub213pd xmm9, xmm15, xmm0
    vfmsub213pd xmm3, xmm9, xmm15
    vfmsub213pd xmm9, xmm3, xmmword ptr [rax]
    vfmsub213pd xmm9, xmm3, xmmword ptr [r9 + 8]
    vfmsub213pd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfmsub213pd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfmsub213pd ymm0, ymm3, ymm9
    vfmsub213pd ymm9, ymm15, ymm0
    vfmsub213pd ymm3, ymm9, ymm15
    vfmsub213pd ymm9, ymm3, ymmword ptr [rax]
    vfmsub213pd ymm9, ymm3, ymmword ptr [r9 + 8]
    vfmsub213pd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfmsub213pd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfmsub213ss xmm0, xmm3, xmm9
    vfmsub213ss xmm9, xmm15, xmm0
    vfmsub213ss xmm3, xmm9, xmm15
    vfmsub213ss xmm9, xmm3, dword ptr [rax]
    vfmsub213ss xmm9, xmm3, dword ptr [r9 + 8]
    vfmsub213ss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vfmsub213ss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vfmsub213sd xmm0, xmm3, xmm9
    vfmsub213sd xmm9, xmm15, xmm0
    vfmsub213sd xmm3, xmm9, xmm15
    vfmsub213sd xmm9, xmm3, qword ptr [rax]
    vfmsub213sd xmm9, xmm3, qword ptr [r9 + 8]
    vfmsub213sd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vfmsub213sd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vfnmadd213ps xmm0, xmm3, xmm9
    vfnmadd213ps xmm9, xmm15, xmm0
    vfnmadd213ps xmm3, xmm9, xmm15
    vfnmadd213ps xmm9, xmm3, xmmword ptr [rax]
    vfnmadd213ps xmm9, xmm3, xmmword ptr [r9 + 8]
    vfnmadd213ps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfnmadd213ps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfnmadd213ps ymm0, ymm3, ymm9
    vfnmadd213ps ymm9, ymm15, ymm0
    vfnmadd213ps ymm3, ymm9, ymm15
    vfnmadd213ps ymm9, ymm3, ymmword ptr [rax]
    vfnmadd213ps ymm9, ymm3, ymmword ptr [r9 + 8]
    vfnmadd213ps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfnmadd213ps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfnmadd213pd xmm0, xmm3, xmm9
    vfnmadd213pd xmm9, xmm15, xmm0
    vfnmadd213pd xmm3, xmm9, xmm15
    vfnmadd213pd xmm9, xmm3, xmmword ptr [rax]
    vfnmadd213pd xmm9, xmm3, xmmword ptr [r9 + 8]
    vfnmadd213pd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfnmadd213pd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfnmadd213pd ymm0, ymm3, ymm9
    vfnmadd213pd ymm9, ymm15, ymm0
    vfnmadd213pd ymm3, ymm9, ymm15
    vfnmadd213pd ymm9, ymm3, ymmword ptr [rax]
    vfnmadd213pd ymm9, ymm3, ymmword ptr [r9 + 8]
    vfnmadd213pd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfnmadd213pd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfnmadd213ss xmm0, xmm3, xmm9
    vfnmadd213ss xmm9, xmm15, xmm0
    vfnmadd213ss xmm3, xmm9, xmm15
    vfnmadd213ss xmm9, xmm3, dword ptr [rax]
    vfnmadd213ss xmm9, xmm3, dword ptr [r9 + 8]
    vfnmadd213ss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vfnmadd213ss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vfnmadd213sd xmm0, xmm3, xmm9
    vfnmadd213sd xmm9, xmm15, xmm0
    vfnmadd213sd xmm3, xmm9, xmm15
    vfnmadd213sd xmm9, xmm3, qword ptr [rax]
    vfnmadd213sd xmm9, xmm3, qword ptr [r9 + 8]
    vfnmadd213sd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vfnmadd213sd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vfnmsub213ps xmm0, xmm3, xmm9
    vfnmsub213ps xmm9, xmm15, xmm0
    vfnmsub213ps xmm3, xmm9, xmm15
    vfnmsub213ps xmm9, xmm3, xmmword ptr [rax]
    vfnmsub213ps xmm9, xmm3, xmmword ptr [r9 + 8]
    vfnmsub213ps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfnmsub213ps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfnmsub213ps ymm0, ymm3, ymm9
    vfnmsub213ps ymm9, ymm15, ymm0
    vfnmsub213ps ymm3, ymm9, ymm15
    vfnmsub213ps ymm9, ymm3, ymmword ptr [rax]
    vfnmsub213ps ymm9, ymm3, ymmword ptr [r9 + 8]
    vfnmsub213ps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfnmsub213ps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfnmsub213pd xmm0, xmm3, xmm9
    vfnmsub213pd xmm9, xmm15, xmm0
    vfnmsub213pd xmm3, xmm9, xmm15
    vfnmsub213pd xmm9, xmm3, xmmword ptr [rax]
    vfnmsub213pd xmm9, xmm3, xmmword ptr [r9 + 8]
    vfnmsub213pd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfnmsub213pd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfnmsub213pd ymm0, ymm3, ymm9
    vfnmsub213pd ymm9, ymm15, ymm0
    vfnmsub213pd ymm3, ymm9, ymm15
    vfnmsub213pd ymm9, ymm3, ymmword ptr [rax]
    vfnmsub213pd ymm9, ymm3, ymmword ptr [r9 + 8]
    vfnmsub213pd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfnmsub213pd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfnmsub213ss xmm0, xmm3, xmm9
    vfnmsub213ss xmm9, xmm15, xmm0
    vfnmsub213ss xmm3, xmm9, xmm15
    vfnmsub213ss xmm9, xmm3, dword ptr [rax]
    vfnmsub213ss xmm9, xmm3, dword ptr [r9 + 8]
    vfnmsub213ss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vfnmsub213ss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vfnmsub213sd xmm0, xmm3, xmm9
    vfnmsub213sd xmm9, xmm15, xmm0
    vfnmsub213sd xmm3, xmm9, xmm15
    vfnmsub213sd xmm9, xmm3, qword ptr [rax]
    vfnmsub213sd xmm9, xmm3, qword ptr [r9 + 8]
    vfnmsub213sd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vfnmsub213sd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vfmadd231ps xmm0, xmm3, xmm9
    vfmadd231ps xmm9, xmm15, xmm0
    vfmadd231ps xmm3, xmm9, xmm15
    vfmadd231ps xmm9, xmm3, xmmword ptr [rax]
    vfmadd231ps xmm9, xmm3, xmmword ptr [r9 + 8]
    vfmadd231ps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfmadd231ps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfmadd231ps ymm0, ymm3, ymm9
    vfmadd231ps ymm9, ymm15, ymm0
    vfmadd231ps ymm3, ymm9, ymm15
    vfmadd231ps ymm9, ymm3, ymmword ptr [rax]
    vfmadd231ps ymm9, ymm3, ymmword ptr [r9 + 8]
    vfmadd231ps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfmadd231ps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfmadd231pd xmm0, xmm3, xmm9
    vfmadd231pd xmm9, xmm15, xmm0
    vfmadd231pd xmm3, xmm9, xmm15
    vfmadd231pd xmm9, xmm3, xmmword ptr [rax]
    vfmadd231pd xmm9, xmm3, xmmword ptr [r9 + 8]
    vfmadd231pd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfmadd231pd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfmadd231pd ymm0, ymm3, ymm9
    vfmadd231pd ymm9, ymm15, ymm0
    vfmadd231pd ymm3, ymm9, ymm15
    vfmadd231pd ymm9, ymm3, ymmword ptr [rax]
    vfmadd231pd ymm9, ymm3, ymmword ptr [r9 + 8]
    vfmadd231pd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfmadd231pd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfmadd231ss xmm0, xmm3, xmm9
    vfmadd231ss xmm9, xmm15, xmm0
    vfmadd231ss xmm3, xmm9, xmm15
    vfmadd231ss xmm9, xmm3, dword ptr [rax]
    vfmadd231ss xmm9, xmm3, dword ptr [r9 + 8]
    vfmadd231ss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vfmadd231ss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vfmadd231sd xmm0, xmm3, xmm9
    vfmadd231sd xmm9, xmm15, xmm0
    vfmadd231sd xmm3, xmm9, xmm15
    vfmadd231sd xmm9, xmm3, qword ptr [rax]
    vfmadd231sd xmm9, xmm3, qword ptr [r9 + 8]
    vfmadd231sd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vfmadd231sd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vfmsub231ps xmm0, xmm3, xmm9
    vfmsub231ps xmm9, xmm15, xmm0
    vfmsub231ps xmm3, xmm9, xmm15
    vfmsub231ps xmm9, xmm3, xmmword ptr [rax]
    vfmsub231ps xmm9, xmm3, xmmword ptr [r9 + 8]
    vfmsub231ps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfmsub231ps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfmsub231ps ymm0, ymm3, ymm9
    vfmsub231ps ymm9, ymm15, ymm0
    vfmsub231ps ymm3, ymm9, ymm15
    vfmsub231ps ymm9, ymm3, ymmword ptr [rax]
    vfmsub231ps ymm9, ymm3, ymmword ptr [r9 + 8]
    vfmsub231ps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfmsub231ps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfmsub231pd xmm0, xmm3, xmm9
    vfmsub231pd xmm9, xmm15, xmm0
    vfmsub231pd xmm3, xmm9, xmm15
    vfmsub231pd xmm9, xmm3, xmmword ptr [rax]
    vfmsub231pd xmm9, xmm3, xmmword ptr [r9 + 8]
    vfmsub231pd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfmsub231pd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfmsub231pd ymm0, ymm3, ymm9
    vfmsub231pd ymm9, ymm15, ymm0
    vfmsub231pd ymm3, ymm9, ymm15
    vfmsub231pd ymm9, ymm3, ymmword ptr [rax]
    vfmsub231pd ymm9, ymm3, ymmword ptr [r9 + 8]
    vfmsub231pd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfmsub231pd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfmsub231ss xmm0, xmm3, xmm9
    vfmsub231ss xmm9, xmm15, xmm0
    vfmsub231ss xmm3, xmm9, xmm15
    vfmsub231ss xmm9, xmm3, dword ptr [rax]
    vfmsub231ss xmm9, xmm3, dword ptr [r9 + 8]
    vfmsub231ss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vfmsub231ss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vfmsub231sd xmm0, xmm3, xmm9
    vfmsub231sd xmm9, xmm15, xmm0
    vfmsub231sd xmm3, xmm9, xmm15
    vfmsub231sd xmm9, xmm3, qword ptr [rax]
    vfmsub231sd xmm9, xmm3, qword ptr [r9 + 8]
    vfmsub231sd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vfmsub231sd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vfnmadd231ps xmm0, xmm3, xmm9
    vfnmadd231ps xmm9, xmm15, xmm0
    vfnmadd231ps xmm3, xmm9, xmm15
    vfnmadd231ps xmm9, xmm3, xmmword ptr [rax]
    vfnmadd231ps xmm9, xmm3, xmmword ptr [r9 + 8]
    vfnmadd231ps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfnmadd231ps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfnmadd231ps ymm0, ymm3, ymm9
    vfnmadd231ps ymm9, ymm15, ymm0
    vfnmadd231ps ymm3, ymm9, ymm15
    vfnmadd231ps ymm9, ymm3, ymmword ptr [rax]
    vfnmadd231ps ymm9, ymm3, ymmword ptr [r9 + 8]
    vfnmadd231ps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfnmadd231ps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfnmadd231pd xmm0, xmm3, xmm9
    vfnmadd231pd xmm9, xmm15, xmm0
    vfnmadd231pd xmm3, xmm9, xmm15
    vfnmadd231pd xmm9, xmm3, xmmword ptr [rax]
    vfnmadd231pd xmm9, xmm3, xmmword ptr [r9 + 8]
    vfnmadd231pd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfnmadd231pd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfnmadd231pd ymm0, ymm3, ymm9
    vfnmadd231pd ymm9, ymm15, ymm0
    vfnmadd231pd ymm3, ymm9, ymm15
    vfnmadd231pd ymm9, ymm3, ymmword ptr [rax]
    vfnmadd231pd ymm9, ymm3, ymmword ptr [r9 + 8]
    vfnmadd231pd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfnmadd231pd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfnmadd231ss xmm0, xmm3, xmm9
    vfnmadd231ss xmm9, xmm15, xmm0
    vfnmadd231ss xmm3, xmm9, xmm15
    vfnmadd231ss xmm9, xmm3, dword ptr [rax]
    vfnmadd231ss xmm9, xmm3, dword ptr [r9 + 8]
    vfnmadd231ss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vfnmadd231ss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vfnmadd231sd xmm0, xmm3, xmm9
    vfnmadd231sd xmm9, xmm15, xmm0
    vfnmadd231sd xmm3, xmm9, xmm15
    vfnmadd231sd xmm9, xmm3, qword ptr [rax]
    vfnmadd231sd xmm9, xmm3, qword ptr [r9 + 8]
    vfnmadd231sd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vfnmadd231sd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vfnmsub231ps xmm0, xmm3, xmm9
    vfnmsub231ps xmm9, xmm15, xmm0
    vfnmsub231ps xmm3, xmm9, xmm15
    vfnmsub231ps xmm9, xmm3, xmmword ptr [rax]
    vfnmsub231ps xmm9, xmm3, xmmword ptr [r9 + 8]
    vfnmsub231ps xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfnmsub231ps xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfnmsub231ps ymm0, ymm3, ymm9
    vfnmsub231ps ymm9, ymm15, ymm0
    vfnmsub231ps ymm3, ymm9, ymm15
    vfnmsub231ps ymm9, ymm3, ymmword ptr [rax]
    vfnmsub231ps ymm9, ymm3, ymmword ptr [r9 + 8]
    vfnmsub231ps ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfnmsub231ps ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfnmsub231pd xmm0, xmm3, xmm9
    vfnmsub231pd xmm9, xmm15, xmm0
    vfnmsub231pd xmm3, xmm9, xmm15
    vfnmsub231pd xmm9, xmm3, xmmword ptr [rax]
    vfnmsub231pd xmm9, xmm3, xmmword ptr [r9 + 8]
    vfnmsub231pd xmm9, xmm3, xmmword ptr [rsp + rcx*4 - 64]
    vfnmsub231pd xmm9, xmm3, xmmword ptr [rbp + r12*8 + 4096]
    vfnmsub231pd ymm0, ymm3, ymm9
    vfnmsub231pd ymm9, ymm15, ymm0
    vfnmsub231pd ymm3, ymm9, ymm15
    vfnmsub231pd ymm9, ymm3, ymmword ptr [rax]
    vfnmsub231pd ymm9, ymm3, ymmword ptr [r9 + 8]
    vfnmsub231pd ymm9, ymm3, ymmword ptr [rsp + rcx*4 - 64]
    vfnmsub231pd ymm9, ymm3, ymmword ptr [rbp + r12*8 + 4096]
    vfnmsub231ss xmm0, xmm3, xmm9
    vfnmsub231ss xmm9, xmm15, xmm0
    vfnmsub231ss xmm3, xmm9, xmm15
    vfnmsub231ss xmm9, xmm3, dword ptr [rax]
    vfnmsub231ss xmm9, xmm3, dword ptr [r9 + 8]
    vfnmsub231ss xmm9, xmm3, dword ptr [rsp + rcx*4 - 64]
    vfnmsub231ss xmm9, xmm3, dword ptr [rbp + r12*8 + 4096]
    vfnmsub231sd xmm0, xmm3, xmm9
    vfnmsub231sd xmm9, xmm15, xmm0
    vfnmsub231sd xmm3, xmm9, xmm15
    vfnmsub231sd xmm9, xmm3, qword ptr [rax]
    vfnmsub231sd xmm9, xmm3, qword ptr [r9 + 8]
    vfnmsub231sd xmm9, xmm3, qword ptr [rsp + rcx*4 - 64]
    vfnmsub231sd xmm9, xmm3, qword ptr [rbp + r12*8 + 4096]
    vucomiss xmm0, xmm3
    vucomiss xmm9, xmm15
    vucomiss xmm3, xmm9
    vucomiss xmm9, dword ptr [rax]
    vucomiss xmm9, dword ptr [r9 + 8]
    vucomiss xmm9, dword ptr [rsp + rcx*4 - 64]
    vucomiss xmm9, dword ptr [rbp + r12*8 + 4096]
    vucomisd xmm0, xmm3
    vucomisd xmm9, xmm15
    vucomisd xmm3, xmm9
    vucomisd xmm9, qword ptr [rax]
    vucomisd xmm9, qword ptr [r9 + 8]
    vucomisd xmm9, qword ptr [rsp + rcx*4 - 64]
    vucomisd xmm9, qword ptr [rbp + r12*8 + 4096]
    vcomiss xmm0, xmm3
    vcomiss xmm9, xmm15
    vcomiss xmm3, xmm9
    vcomiss xmm9, dword ptr [rax]
    vcomiss xmm9, dword ptr [r9 + 8]
    vcomiss xmm9, dword ptr [rsp + rcx*4 - 64]
    vcomiss xmm9, dword ptr [rbp + r12*8 + 4096]
    vcomisd xmm0, xmm3
    vcomisd xmm9, xmm15
    vcomisd xmm3, xmm9
    vcomisd xmm9, qword ptr [rax]
    vcomisd xmm9, qword ptr [r9 + 8]
    vcomisd xmm9, qword ptr [rsp + rcx*4 - 64]
    vcomisd xmm9, qword ptr [rbp + r12*8 + 4096]
    vcvtsi2ss xmm0, xmm3, rax
    vcvtsi2ss xmm9, xmm15, rax
    vcvtsi2ss xmm0, xmm3, r10
    vcvtsi2ss xmm9, xmm15, r10
    vcvtsi2ss xmm0, xmm3, eax
    vcvtsi2ss xmm9, xmm15, eax
    vcvtsi2ss xmm0, xmm3, r11d
    vcvtsi2ss xmm9, xmm15, r11d
    vcvtsi2sd xmm0, xmm3, rax
    vcvtsi2sd xmm9, xmm15, rax
    vcvtsi2sd xmm0, xmm3, r10
    vcvtsi2sd xmm9, xmm15, r10
    vcvtsi2sd xmm0, xmm3, eax
    vcvtsi2sd xmm9, xmm15, eax
    vcvtsi2sd xmm0, xmm3, r11d
    vcvtsi2sd xmm9, xmm15, r11d
    vcvttss2si rax, xmm3
    vcvttss2si rax, xmm15
    vcvttss2si r10, xmm3
    vcvttss2si r10, xmm15
    vcvttss2si eax, xmm3
    vcvttss2si eax, xmm15
    vcvttss2si r11d, xmm3
    vcvttss2si r11d, xmm15
    vcvttsd2si rax, xmm3
    vcvttsd2si rax, xmm15
    vcvttsd2si r10, xmm3
    vcvttsd2si r10, xmm15
    vcvttsd2si eax, xmm3
    vcvttsd2si eax, xmm15
    vcvttsd2si r11d, xmm3
    vcvttsd2si r11d, xmm15
    vcvtss2si rax, xmm3
    vcvtss2si rax, xmm15
    vcvtss2si r10, xmm3
    vcvtss2si r10, xmm15
    vcvtss2si eax, xmm3
    vcvtss2si eax, xmm15
    vcvtss2si r11d, xmm3
    vcvtss2si r11d, xmm15
    vcvtsd2si rax, xmm3
    vcvtsd2si rax, xmm15
    vcvtsd2si r10, xmm3
    vcvtsd2si r10, xmm15
    vcvtsd2si eax, xmm3
    vcvtsd2si eax, xmm15
    vcvtsd2si r11d, xmm3
    vcvtsd2si r11d, xmm15
    vcvtsd2ss xmm0, xmm3, xmm9
    vcvtsd2ss xmm9, xmm15, xmm0
    vcvtsd2ss xmm3, xmm9, xmm15
    vcvtss2sd xmm0, xmm3, xmm9
    vcvtss2sd xmm9, xmm15, xmm0
    vcvtss2sd xmm3, xmm9, xmm15
    vcvtdq2ps xmm0, xmm3
    vcvtdq2ps xmm9, xmm15
    vcvtdq2ps xmm3, xmm9
    vcvtdq2ps xmm9, xmmword ptr [rax]
    vcvtdq2ps xmm9, xmmword ptr [r9 + 8]
    vcvtdq2ps xmm9, xmmword ptr [rsp + rcx*4 - 64]
    vcvtdq2ps xmm9, xmmword ptr [rbp + r12*8 + 4096]
    vcvtdq2ps ymm0, ymm3
    vcvtdq2ps ymm9, ymm15
    vcvtdq2ps ymm3, ymm9
    vcvtdq2ps ymm9, ymmword ptr [rax]
    vcvtdq2ps ymm9, ymmword ptr [r9 + 8]
    vcvtdq2ps ymm9, ymmword ptr [rsp + rcx*4 - 64]
    vcvtdq2ps ymm9, ymmword ptr [rbp + r12*8 + 4096]
    vcvttps2dq xmm0, xmm3
    vcvttps2dq xmm9, xmm15
    vcvttps2dq xmm3, xmm9
    vcvttps2dq xmm9, xmmword ptr [rax]
    vcvttps2dq xmm9, xmmword ptr [r9 + 8]
    vcvttps2dq xmm9, xmmword ptr [rsp + rcx*4 - 64]
    vcvttps2dq xmm9, xmmword ptr [rbp + r12*8 + 4096]
    vcvttps2dq ymm0, ymm3
    vcvttps2dq ymm9, ymm15
    vcvttps2dq ymm3, ymm9
    vcvttps2dq ymm9, ymmword ptr [rax]
    vcvttps2dq ymm9, ymmword ptr [r9 + 8]
    vcvttps2dq ymm9, ymmword ptr [rsp + rcx*4 - 64]
    vcvttps2dq ymm9, ymmword ptr [rbp + r12*8 + 4096]
    vcvtps2dq xmm0, xmm3
    vcvtps2dq xmm9, xmm15
    vcvtps2dq xmm3, xmm9
    vcvtps2dq xmm9, xmmword ptr [rax]
    vcvtps2dq xmm9, xmmword ptr [r9 + 8]
    vcvtps2dq xmm9, xmmword ptr [rsp + rcx*4 - 64]
    vcvtps2dq xmm9, xmmword ptr [rbp + r12*8 + 4096]
    vcvtps2dq ymm0, ymm3
    vcvtps2dq ymm9, ymm15
    vcvtps2dq ymm3, ymm9
    vcvtps2dq ymm9, ymmword ptr [rax]
    vcvtps2dq ymm9, ymmword ptr [r9 + 8]
    vcvtps2dq ymm9, ymmword ptr [rsp + rcx*4 - 64]
    vcvtps2dq ymm9, ymmword ptr [rbp + r12*8 + 4096]
    vcvtdq2pd xmm0, xmm3
    vcvtdq2pd xmm9, xmm15
    vcvtdq2pd xmm3, xmm9
    vcvtps2pd xmm0, xmm3
    vcvtps2pd xmm9, xmm15
    vcvtps2pd xmm3, xmm9
    vcvtpd2ps xmm0, xmm3
    vcvtpd2ps xmm9, xmm15
    vcvtpd2ps xmm3, xmm9
    vpmovmskb eax, xmm9
    vpmovmskb eax, xmm3
    vpmovmskb r11d, xmm9
    vpmovmskb r11d, xmm3
    vpmovmskb rax, xmm9
    vpmovmskb rax, xmm3
    vpmovmskb eax, ymm9
    vpmovmskb eax, ymm3
    vpmovmskb r11d, ymm9
    vpmovmskb r11d, ymm3
    vpmovmskb rax, ymm9
    vpmovmskb rax, ymm3
    vmovmskps eax, xmm9
    vmovmskps eax, xmm3
    vmovmskps r11d, xmm9
    vmovmskps r11d, xmm3
    vmovmskps rax, xmm9
    vmovmskps rax, xmm3
    vmovmskps eax, ymm9
    vmovmskps eax, ymm3
    vmovmskps r11d, ymm9
    vmovmskps r11d, ymm3
    vmovmskps rax, ymm9
    vmovmskps rax, ymm3
    vmovmskpd eax, xmm9
    vmovmskpd eax, xmm3
    vmovmskpd r11d, xmm9
    vmovmskpd r11d, xmm3
    vmovmskpd rax, xmm9
    vmovmskpd rax, xmm3
    vmovmskpd eax, ymm9
    vmovmskpd eax, ymm3
    vmovmskpd r11d, ymm9
    vmovmskpd r11d, ymm3
    vmovmskpd rax, ymm9
    vmovmskpd rax, ymm3
    vmaskmovps xmm0, xmm3, xmmword ptr [r9 + 8]
    vmaskmovps xmmword ptr [rbp + r12*8 + 4096], xmm9, xmm3
    vmaskmovps ymm0, ymm3, ymmword ptr [r9 + 8]
    vmaskmovps ymmword ptr [rbp + r12*8 + 4096], ymm9, ymm3
    vmaskmovpd xmm0, xmm3, xmmword ptr [r9 + 8]
    vmaskmovpd xmmword ptr [rbp + r12*8 + 4096], xmm9, xmm3
    vmaskmovpd ymm0, ymm3, ymmword ptr [r9 + 8]
    vmaskmovpd ymmword ptr [rbp + r12*8 + 4096], ymm9, ymm3
    vpsrlw xmm0, xmm3, 3
    vpsrlw xmm9, xmm15, 63
    vpsrlw ymm0, ymm3, 3
    vpsrlw ymm9, ymm15, 63
    vpsrld xmm0, xmm3, 3
    vpsrld xmm9, xmm15, 63
    vpsrld ymm0, ymm3, 3
    vpsrld ymm9, ymm15, 63
    vpsrlq xmm0, xmm3, 3
    vpsrlq xmm9, xmm15, 63
    vpsrlq ymm0, ymm3, 3
    vpsrlq ymm9, ymm15, 63
    vpsllw xmm0, xmm3, 3
    vpsllw xmm9, xmm15, 63
    vpsllw ymm0, ymm3, 3
    vpsllw ymm9, ymm15, 63
    vpslld xmm0, xmm3, 3
    vpslld xmm9, xmm15, 63
    vpslld ymm0, ymm3, 3
    vpslld ymm9, ymm15, 63
    vpsllq xmm0, xmm3, 3
    vpsllq xmm9, xmm15, 63
    vpsllq ymm0, ymm3, 3
    vpsllq ymm9, ymm15, 63
    vpsraw xmm0, xmm3, 3
    vpsraw xmm9, xmm15, 63
    vpsraw ymm0, ymm3, 3
    vpsraw ymm9, ymm15, 63
    vpsrad xmm0, xmm3, 3
    vpsrad xmm9, xmm15, 63
    vpsrad ymm0, ymm3, 3
    vpsrad ymm9, ymm15, 63
    vmovd xmm0, eax
    vmovd eax, xmm9
    vmovd xmm0, r11d
    vmovd r11d, xmm9
    vmovq xmm0, rax
    vmovq rax, xmm9
    vmovq xmm0, r10
    vmovq r10, xmm9
    vmovq xmm0, xmm3
    vmovq xmm0, xmm9
    vmovq xmm9, xmm0
    vmovq xmm0, qword ptr [r9 + 8]
    vmovq qword ptr [rbp + r12*8 + 4096], xmm9
    vzeroupper
    vinsertf128 ymm0, ymm1, xmm2, 1
    vinserti128 ymm9, ymm1, xmm12, 0
    vinsertf128 ymm0, ymm9, xmmword ptr [r9 + 8], 1
    vbroadcastsd ymm0, xmm1
    vbroadcastsd ymm9, xmm12
    vbroadcastsd ymm0, qword ptr [r9]
    vbroadcastss xmm0, dword ptr [rax]
    vpbroadcastq ymm0, qword ptr [rax]
    vpbroadcastb xmm0, byte ptr [rax]
    vpermd ymm0, ymm1, ymm2
    vpermps ymm0, ymm1, ymmword ptr [rax]
    ret
    .p2align 3
.Ld:
    .quad 0
