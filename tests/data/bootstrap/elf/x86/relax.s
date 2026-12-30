# Jumps: short until one does not fit, then long (a fixed point, alignments recomputed each round).
    .intel_syntax noprefix
    .text
    .globl relax
    .type relax, @function
relax:
    jmp .Lf120
    .zero 120
.Lf120:
    jne .Lg120
    .zero 120
.Lg120:
    jmp .Lf123
    .zero 123
.Lf123:
    jne .Lg123
    .zero 123
.Lg123:
    jmp .Lf124
    .zero 124
.Lf124:
    jne .Lg124
    .zero 124
.Lg124:
    jmp .Lf125
    .zero 125
.Lf125:
    jne .Lg125
    .zero 125
.Lg125:
    jmp .Lf126
    .zero 126
.Lf126:
    jne .Lg126
    .zero 126
.Lg126:
    jmp .Lf127
    .zero 127
.Lf127:
    jne .Lg127
    .zero 127
.Lg127:
    jmp .Lf128
    .zero 128
.Lf128:
    jne .Lg128
    .zero 128
.Lg128:
    jmp .Lf129
    .zero 129
.Lf129:
    jne .Lg129
    .zero 129
.Lg129:
    jmp .Lf130
    .zero 130
.Lf130:
    jne .Lg130
    .zero 130
.Lg130:
.Lb120:
    .zero 120
    jmp .Lb120
.Lc120:
    .zero 120
    jae .Lc120
.Lb124:
    .zero 124
    jmp .Lb124
.Lc124:
    .zero 124
    jae .Lc124
.Lb125:
    .zero 125
    jmp .Lb125
.Lc125:
    .zero 125
    jae .Lc125
.Lb126:
    .zero 126
    jmp .Lb126
.Lc126:
    .zero 126
    jae .Lc126
.Lb127:
    .zero 127
    jmp .Lb127
.Lc127:
    .zero 127
    jae .Lc127
.Lb128:
    .zero 128
    jmp .Lb128
.Lc128:
    .zero 128
    jae .Lc128
.Lb129:
    .zero 129
    jmp .Lb129
.Lc129:
    .zero 129
    jae .Lc129
    jmp .Lchain_end
    je .Lchain_end
    .zero 12
    je .Lchain_end
    .zero 12
    je .Lchain_end
    .zero 12
    je .Lchain_end
    .zero 12
    je .Lchain_end
    .zero 12
    je .Lchain_end
    .zero 12
    je .Lchain_end
    .zero 12
    je .Lchain_end
    .zero 12
    .zero 30
    .p2align 4
.Lchain_end:
    ret
    jmp .La2
    nop
    .p2align 2
.La2:
    ret
    jmp .La3
    nop
    .p2align 3
.La3:
    ret
    jmp .La4
    nop
    .p2align 4
.La4:
    ret
    jmp .La5
    nop
    .p2align 5
.La5:
    ret
    jmp .La6
    nop
    .p2align 6
.La6:
    ret
    .size relax, .-relax

    .globl other
    .type other, @function
    .p2align 6
other:
    jmp relax
    jmp other
    jmp helper
    jne helper
    call relax
    call helper
    call ext
    call ext2@PLT
    jmp ext
    jb ext
    ret
    .size other, .-other
helper:
    ret
    .section .note.GNU-stack,"",@progbits
