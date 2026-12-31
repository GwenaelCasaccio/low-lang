// Every row of std.asm.a64's integer table: x and w registers, sp, every immediate form gas
// picks (movz, movn, orr; add / sub flipped; lsl #12), every addressing mode. Generated, then
// kept only what gas assembles.
    .text
    .globl glob
.Lb:
    add x0, x7, #0
    add x0, x7, #1
    add x0, x7, #4095
    add x0, x7, #4096
    add x0, x7, #0x123000
    add x0, x7, #-8
    add x0, x7, #-4096
    add x0, x7, x19
    add x0, x7, x19, lsl #3
    add x30, x0, x7, lsr #63
    add x0, x7, x19, asr #7
    add x0, x7, #1, lsl #12
    add sp, sp, #16
    add x0, sp, #16
    add sp, sp, x19
    add x0, sp, x19
    add x0, x7, x19, sxtw
    add x0, sp, x19, lsl #2
    add x0, x7, w3, sxtw #2
    add x0, x7, w3, uxtw
    add w0, w7, #0
    add w0, w7, #1
    add w0, w7, #4095
    add w0, w7, #4096
    add w0, w7, #0x123000
    add w0, w7, #-8
    add w0, w7, #-4096
    add w0, w7, w19
    add w0, w7, w19, lsl #3
    add w30, w0, w7, lsr #31
    add w0, w7, w19, asr #7
    add w0, w7, #1, lsl #12
    add wsp, wsp, #16
    add w0, wsp, #16
    add wsp, wsp, w19
    add w0, wsp, w19
    add w0, w7, w19, uxtb
    add w0, wsp, w19, lsl #2
    adds x0, x7, #0
    adds x0, x7, #1
    adds x0, x7, #4095
    adds x0, x7, #4096
    adds x0, x7, #0x123000
    adds x0, x7, #-8
    adds x0, x7, #-4096
    adds x0, x7, x19
    adds x0, x7, x19, lsl #3
    adds x30, x0, x7, lsr #63
    adds x0, x7, x19, asr #7
    adds x0, x7, #1, lsl #12
    adds x0, sp, #16
    adds x0, sp, x19
    adds x0, x7, x19, sxtw
    adds x0, sp, x19, lsl #2
    adds x0, x7, w3, sxtw #2
    adds x0, x7, w3, uxtw
    adds w0, w7, #0
    adds w0, w7, #1
    adds w0, w7, #4095
    adds w0, w7, #4096
    adds w0, w7, #0x123000
    adds w0, w7, #-8
    adds w0, w7, #-4096
    adds w0, w7, w19
    adds w0, w7, w19, lsl #3
    adds w30, w0, w7, lsr #31
    adds w0, w7, w19, asr #7
    adds w0, w7, #1, lsl #12
    adds w0, wsp, #16
    adds w0, wsp, w19
    adds w0, w7, w19, uxtb
    adds w0, wsp, w19, lsl #2
    sub x0, x7, #0
    sub x0, x7, #1
    sub x0, x7, #4095
    sub x0, x7, #4096
    sub x0, x7, #0x123000
    sub x0, x7, #-8
    sub x0, x7, #-4096
    sub x0, x7, x19
    sub x0, x7, x19, lsl #3
    sub x30, x0, x7, lsr #63
    sub x0, x7, x19, asr #7
    sub x0, x7, #1, lsl #12
    sub sp, sp, #16
    sub x0, sp, #16
    sub sp, sp, x19
    sub x0, sp, x19
    sub x0, x7, x19, sxtw
    sub x0, sp, x19, lsl #2
    sub x0, x7, w3, sxtw #2
    sub x0, x7, w3, uxtw
    sub w0, w7, #0
    sub w0, w7, #1
    sub w0, w7, #4095
    sub w0, w7, #4096
    sub w0, w7, #0x123000
    sub w0, w7, #-8
    sub w0, w7, #-4096
    sub w0, w7, w19
    sub w0, w7, w19, lsl #3
    sub w30, w0, w7, lsr #31
    sub w0, w7, w19, asr #7
    sub w0, w7, #1, lsl #12
    sub wsp, wsp, #16
    sub w0, wsp, #16
    sub wsp, wsp, w19
    sub w0, wsp, w19
    sub w0, w7, w19, uxtb
    sub w0, wsp, w19, lsl #2
    subs x0, x7, #0
    subs x0, x7, #1
    subs x0, x7, #4095
    subs x0, x7, #4096
    subs x0, x7, #0x123000
    subs x0, x7, #-8
    subs x0, x7, #-4096
    subs x0, x7, x19
    subs x0, x7, x19, lsl #3
    subs x30, x0, x7, lsr #63
    subs x0, x7, x19, asr #7
    subs x0, x7, #1, lsl #12
    subs x0, sp, #16
    subs x0, sp, x19
    subs x0, x7, x19, sxtw
    subs x0, sp, x19, lsl #2
    subs x0, x7, w3, sxtw #2
    subs x0, x7, w3, uxtw
    subs w0, w7, #0
    subs w0, w7, #1
    subs w0, w7, #4095
    subs w0, w7, #4096
    subs w0, w7, #0x123000
    subs w0, w7, #-8
    subs w0, w7, #-4096
    subs w0, w7, w19
    subs w0, w7, w19, lsl #3
    subs w30, w0, w7, lsr #31
    subs w0, w7, w19, asr #7
    subs w0, w7, #1, lsl #12
    subs w0, wsp, #16
    subs w0, wsp, w19
    subs w0, w7, w19, uxtb
    subs w0, wsp, w19, lsl #2
    cmp x0, #0
    cmp x0, #1
    cmp x0, #4095
    cmp x0, #4096
    cmp x0, #0x123000
    cmp x0, #-8
    cmp x0, #-4096
    cmp x0, x7
    cmp x0, x7, lsl #4
    cmp x30, x19, asr #2
    cmp sp, #16
    cmp sp, x7
    cmp w0, #0
    cmp w0, #1
    cmp w0, #4095
    cmp w0, #4096
    cmp w0, #0x123000
    cmp w0, #-8
    cmp w0, #-4096
    cmp w0, w7
    cmp w0, w7, lsl #4
    cmp w30, w19, asr #2
    cmp wsp, #16
    cmp wsp, w7
    cmn x0, #0
    cmn x0, #1
    cmn x0, #4095
    cmn x0, #4096
    cmn x0, #0x123000
    cmn x0, #-8
    cmn x0, #-4096
    cmn x0, x7
    cmn x0, x7, lsl #4
    cmn x30, x19, asr #2
    cmn sp, #16
    cmn sp, x7
    cmn w0, #0
    cmn w0, #1
    cmn w0, #4095
    cmn w0, #4096
    cmn w0, #0x123000
    cmn w0, #-8
    cmn w0, #-4096
    cmn w0, w7
    cmn w0, w7, lsl #4
    cmn w30, w19, asr #2
    cmn wsp, #16
    cmn wsp, w7
    neg x0, x7
    neg x0, x7, lsl #2
    neg x19, x30, asr #5
    neg w0, w7
    neg w0, w7, lsl #2
    neg w19, w30, asr #5
    negs x0, x7
    negs x0, x7, lsl #2
    negs x19, x30, asr #5
    negs w0, w7
    negs w0, w7, lsl #2
    negs w19, w30, asr #5
    and x0, x7, #1
    and x0, x7, #0xff
    and x0, x7, #0xffff0000
    and x0, x7, #0x5555555555555555
    and x0, x7, #0xfffffffffffffffe
    and x0, x7, #0x3f0
    and x0, x7, #-2
    and x0, x7, #0x7fffffff
    and x0, x7, x19
    and x0, x7, x19, lsl #3
    and x0, x7, x19, ror #9
    and x30, x19, x7, asr #1
    and x0, x7, x19, lsr #12
    and w0, w7, #1
    and w0, w7, #0xff
    and w0, w7, #0xffff0000
    and w0, w7, #0xfffffffffffffffe
    and w0, w7, #0x3f0
    and w0, w7, #-2
    and w0, w7, #0x7fffffff
    and w0, w7, w19
    and w0, w7, w19, lsl #3
    and w0, w7, w19, ror #9
    and w30, w19, w7, asr #1
    and w0, w7, w19, lsr #12
    orr x0, x7, #1
    orr x0, x7, #0xff
    orr x0, x7, #0xffff0000
    orr x0, x7, #0x5555555555555555
    orr x0, x7, #0xfffffffffffffffe
    orr x0, x7, #0x3f0
    orr x0, x7, #-2
    orr x0, x7, #0x7fffffff
    orr x0, x7, x19
    orr x0, x7, x19, lsl #3
    orr x0, x7, x19, ror #9
    orr x30, x19, x7, asr #1
    orr x0, x7, x19, lsr #12
    orr w0, w7, #1
    orr w0, w7, #0xff
    orr w0, w7, #0xffff0000
    orr w0, w7, #0xfffffffffffffffe
    orr w0, w7, #0x3f0
    orr w0, w7, #-2
    orr w0, w7, #0x7fffffff
    orr w0, w7, w19
    orr w0, w7, w19, lsl #3
    orr w0, w7, w19, ror #9
    orr w30, w19, w7, asr #1
    orr w0, w7, w19, lsr #12
    eor x0, x7, #1
    eor x0, x7, #0xff
    eor x0, x7, #0xffff0000
    eor x0, x7, #0x5555555555555555
    eor x0, x7, #0xfffffffffffffffe
    eor x0, x7, #0x3f0
    eor x0, x7, #-2
    eor x0, x7, #0x7fffffff
    eor x0, x7, x19
    eor x0, x7, x19, lsl #3
    eor x0, x7, x19, ror #9
    eor x30, x19, x7, asr #1
    eor x0, x7, x19, lsr #12
    eor w0, w7, #1
    eor w0, w7, #0xff
    eor w0, w7, #0xffff0000
    eor w0, w7, #0xfffffffffffffffe
    eor w0, w7, #0x3f0
    eor w0, w7, #-2
    eor w0, w7, #0x7fffffff
    eor w0, w7, w19
    eor w0, w7, w19, lsl #3
    eor w0, w7, w19, ror #9
    eor w30, w19, w7, asr #1
    eor w0, w7, w19, lsr #12
    ands x0, x7, #1
    ands x0, x7, #0xff
    ands x0, x7, #0xffff0000
    ands x0, x7, #0x5555555555555555
    ands x0, x7, #0xfffffffffffffffe
    ands x0, x7, #0x3f0
    ands x0, x7, #-2
    ands x0, x7, #0x7fffffff
    ands x0, x7, x19
    ands x0, x7, x19, lsl #3
    ands x0, x7, x19, ror #9
    ands x30, x19, x7, asr #1
    ands x0, x7, x19, lsr #12
    ands w0, w7, #1
    ands w0, w7, #0xff
    ands w0, w7, #0xffff0000
    ands w0, w7, #0xfffffffffffffffe
    ands w0, w7, #0x3f0
    ands w0, w7, #-2
    ands w0, w7, #0x7fffffff
    ands w0, w7, w19
    ands w0, w7, w19, lsl #3
    ands w0, w7, w19, ror #9
    ands w30, w19, w7, asr #1
    ands w0, w7, w19, lsr #12
    bic x0, x7, #1
    bic x0, x7, #0xff
    bic x0, x7, #0xffff0000
    bic x0, x7, #0x5555555555555555
    bic x0, x7, #0xfffffffffffffffe
    bic x0, x7, #0x3f0
    bic x0, x7, #-2
    bic x0, x7, #0x7fffffff
    bic x0, x7, x19
    bic x0, x7, x19, lsl #3
    bic x0, x7, x19, ror #9
    bic x30, x19, x7, asr #1
    bic x0, x7, x19, lsr #12
    bic w0, w7, #1
    bic w0, w7, #0xff
    bic w0, w7, #0xffff0000
    bic w0, w7, #0xfffffffffffffffe
    bic w0, w7, #0x3f0
    bic w0, w7, #-2
    bic w0, w7, #0x7fffffff
    bic w0, w7, w19
    bic w0, w7, w19, lsl #3
    bic w0, w7, w19, ror #9
    bic w30, w19, w7, asr #1
    bic w0, w7, w19, lsr #12
    orn x0, x7, x19
    orn x0, x7, x19, lsl #3
    orn x0, x7, x19, ror #9
    orn x30, x19, x7, asr #1
    orn x0, x7, x19, lsr #12
    orn w0, w7, w19
    orn w0, w7, w19, lsl #3
    orn w0, w7, w19, ror #9
    orn w30, w19, w7, asr #1
    orn w0, w7, w19, lsr #12
    eon x0, x7, x19
    eon x0, x7, x19, lsl #3
    eon x0, x7, x19, ror #9
    eon x30, x19, x7, asr #1
    eon x0, x7, x19, lsr #12
    eon w0, w7, w19
    eon w0, w7, w19, lsl #3
    eon w0, w7, w19, ror #9
    eon w30, w19, w7, asr #1
    eon w0, w7, w19, lsr #12
    bics x0, x7, x19
    bics x0, x7, x19, lsl #3
    bics x0, x7, x19, ror #9
    bics x30, x19, x7, asr #1
    bics x0, x7, x19, lsr #12
    bics w0, w7, w19
    bics w0, w7, w19, lsl #3
    bics w0, w7, w19, ror #9
    bics w30, w19, w7, asr #1
    bics w0, w7, w19, lsr #12
    tst x0, #1
    tst x0, #0xff
    tst x0, #0xffff0000
    tst x0, #0x5555555555555555
    tst x0, #0xfffffffffffffffe
    tst x0, #0x3f0
    tst x0, #-2
    tst x0, #0x7fffffff
    tst x0, x7
    tst x0, x7, lsl #2
    tst w0, #1
    tst w0, #0xff
    tst w0, #0xffff0000
    tst w0, #0xfffffffffffffffe
    tst w0, #0x3f0
    tst w0, #-2
    tst w0, #0x7fffffff
    tst w0, w7
    tst w0, w7, lsl #2
    mvn x0, x7
    mvn x0, x7, lsl #5
    mvn w0, w7
    mvn w0, w7, lsl #5
    mov x0, #0
    mov x0, #1
    mov x0, #0xffff
    mov x0, #0x10000
    mov x0, #0xffff0000
    mov x0, #-1
    mov x0, #-2
    mov x0, #0x12340000
    mov x0, #0xffffffff
    mov x0, #0x1234000000000000
    mov x0, #0xff00ff00ff00ff00
    mov x0, #-65536
    mov x0, #0xfffffffe
    mov x0, x7
    mov x30, x19
    mov x0, sp
    mov sp, x7
    mov x0, xzr
    mov w0, #0
    mov w0, #1
    mov w0, #0xffff
    mov w0, #0x10000
    mov w0, #0xffff0000
    mov w0, #-1
    mov w0, #-2
    mov w0, #0x12340000
    mov w0, #0xffffffff
    mov w0, #-65536
    mov w0, #0xfffffffe
    mov w0, w7
    mov w30, w19
    mov w0, wsp
    mov wsp, w7
    mov w0, wzr
    movn x0, #0
    movn x0, #0xffff
    movn x0, #0x1234, lsl #16
    movn x30, #7
    movn x0, #0xabcd, lsl #32
    movn x0, #1, lsl #48
    movn w0, #0
    movn w0, #0xffff
    movn w0, #0x1234, lsl #16
    movn w30, #7
    movz x0, #0
    movz x0, #0xffff
    movz x0, #0x1234, lsl #16
    movz x30, #7
    movz x0, #0xabcd, lsl #32
    movz x0, #1, lsl #48
    movz w0, #0
    movz w0, #0xffff
    movz w0, #0x1234, lsl #16
    movz w30, #7
    movk x0, #0
    movk x0, #0xffff
    movk x0, #0x1234, lsl #16
    movk x30, #7
    movk x0, #0xabcd, lsl #32
    movk x0, #1, lsl #48
    movk w0, #0
    movk w0, #0xffff
    movk w0, #0x1234, lsl #16
    movk w30, #7
    lsl x0, x7, #0
    lsl x0, x7, #1
    lsl x0, x7, #7
    lsl x0, x7, #31
    lsl x0, x7, #32
    lsl x0, x7, #63
    lsl x0, x7, x19
    lsl w0, w7, #0
    lsl w0, w7, #1
    lsl w0, w7, #7
    lsl w0, w7, #31
    lsl w0, w7, w19
    lsr x0, x7, #0
    lsr x0, x7, #1
    lsr x0, x7, #7
    lsr x0, x7, #31
    lsr x0, x7, #32
    lsr x0, x7, #63
    lsr x0, x7, x19
    lsr w0, w7, #0
    lsr w0, w7, #1
    lsr w0, w7, #7
    lsr w0, w7, #31
    lsr w0, w7, w19
    asr x0, x7, #0
    asr x0, x7, #1
    asr x0, x7, #7
    asr x0, x7, #31
    asr x0, x7, #32
    asr x0, x7, #63
    asr x0, x7, x19
    asr w0, w7, #0
    asr w0, w7, #1
    asr w0, w7, #7
    asr w0, w7, #31
    asr w0, w7, w19
    ror x0, x7, #0
    ror x0, x7, #1
    ror x0, x7, #7
    ror x0, x7, #31
    ror x0, x7, #32
    ror x0, x7, #63
    ror x0, x7, x19
    ror w0, w7, #0
    ror w0, w7, #1
    ror w0, w7, #7
    ror w0, w7, #31
    ror w0, w7, w19
    lslv x0, x7, x19
    lslv x30, x19, x0
    lslv w0, w7, w19
    lslv w30, w19, w0
    lsrv x0, x7, x19
    lsrv x30, x19, x0
    lsrv w0, w7, w19
    lsrv w30, w19, w0
    asrv x0, x7, x19
    asrv x30, x19, x0
    asrv w0, w7, w19
    asrv w30, w19, w0
    rorv x0, x7, x19
    rorv x30, x19, x0
    rorv w0, w7, w19
    rorv w30, w19, w0
    udiv x0, x7, x19
    udiv x30, x19, x0
    udiv w0, w7, w19
    udiv w30, w19, w0
    sdiv x0, x7, x19
    sdiv x30, x19, x0
    sdiv w0, w7, w19
    sdiv w30, w19, w0
    rbit x0, x7
    rbit x30, x19
    rbit w0, w7
    rbit w30, w19
    rev16 x0, x7
    rev16 x30, x19
    rev16 w0, w7
    rev16 w30, w19
    rev32 x0, x7
    rev32 x30, x19
    rev x0, x7
    rev x30, x19
    rev w0, w7
    rev w30, w19
    clz x0, x7
    clz x30, x19
    clz w0, w7
    clz w30, w19
    cls x0, x7
    cls x30, x19
    cls w0, w7
    cls w30, w19
    madd x0, x7, x19, x30
    madd x30, x19, x7, x0
    madd w0, w7, w19, w30
    madd w30, w19, w7, w0
    msub x0, x7, x19, x30
    msub x30, x19, x7, x0
    msub w0, w7, w19, w30
    msub w30, w19, w7, w0
    smaddl x0, w1, w2, x3
    smsubl x0, w1, w2, x3
    umaddl x0, w1, w2, x3
    umsubl x0, w1, w2, x3
    mul x0, x7, x19
    mul x30, x0, x7
    mul w0, w7, w19
    mul w30, w0, w7
    mneg x0, x7, x19
    mneg x30, x0, x7
    mneg w0, w7, w19
    mneg w30, w0, w7
    smull x0, w1, w2
    umull x0, w1, w2
    smulh x0, x7, x19
    smulh x30, x0, x7
    umulh x0, x7, x19
    umulh x30, x0, x7
    csel x0, x7, x19, eq
    csel x0, x7, x19, ne
    csel x0, x7, x19, hs
    csel x0, x7, x19, lo
    csel x0, x7, x19, hi
    csel x0, x7, x19, ls
    csel w0, w7, w19, eq
    csel w0, w7, w19, ne
    csel w0, w7, w19, hs
    csel w0, w7, w19, lo
    csel w0, w7, w19, hi
    csel w0, w7, w19, ls
    csinc x0, x7, x19, eq
    csinc x0, x7, x19, ne
    csinc x0, x7, x19, hs
    csinc x0, x7, x19, lo
    csinc x0, x7, x19, hi
    csinc x0, x7, x19, ls
    csinc w0, w7, w19, eq
    csinc w0, w7, w19, ne
    csinc w0, w7, w19, hs
    csinc w0, w7, w19, lo
    csinc w0, w7, w19, hi
    csinc w0, w7, w19, ls
    csinv x0, x7, x19, eq
    csinv x0, x7, x19, ne
    csinv x0, x7, x19, hs
    csinv x0, x7, x19, lo
    csinv x0, x7, x19, hi
    csinv x0, x7, x19, ls
    csinv w0, w7, w19, eq
    csinv w0, w7, w19, ne
    csinv w0, w7, w19, hs
    csinv w0, w7, w19, lo
    csinv w0, w7, w19, hi
    csinv w0, w7, w19, ls
    csneg x0, x7, x19, eq
    csneg x0, x7, x19, ne
    csneg x0, x7, x19, hs
    csneg x0, x7, x19, lo
    csneg x0, x7, x19, hi
    csneg x0, x7, x19, ls
    csneg w0, w7, w19, eq
    csneg w0, w7, w19, ne
    csneg w0, w7, w19, hs
    csneg w0, w7, w19, lo
    csneg w0, w7, w19, hi
    csneg w0, w7, w19, ls
    cset x0, eq
    cset x0, ne
    cset x0, hs
    cset x0, lo
    cset x0, hi
    cset x0, ls
    cset x0, ge
    cset x0, lt
    cset x0, gt
    cset x0, le
    cset x0, mi
    cset x0, pl
    cset x0, vs
    cset x0, vc
    cset x0, cs
    cset x0, cc
    cset w0, eq
    cset w0, ne
    cset w0, hs
    cset w0, lo
    cset w0, hi
    cset w0, ls
    cset w0, ge
    cset w0, lt
    cset w0, gt
    cset w0, le
    cset w0, mi
    cset w0, pl
    cset w0, vs
    cset w0, vc
    cset w0, cs
    cset w0, cc
    csetm x0, eq
    csetm x0, ne
    csetm x0, hs
    csetm x0, lo
    csetm x0, hi
    csetm x0, ls
    csetm x0, ge
    csetm x0, lt
    csetm x0, gt
    csetm x0, le
    csetm x0, mi
    csetm x0, pl
    csetm x0, vs
    csetm x0, vc
    csetm x0, cs
    csetm x0, cc
    csetm w0, eq
    csetm w0, ne
    csetm w0, hs
    csetm w0, lo
    csetm w0, hi
    csetm w0, ls
    csetm w0, ge
    csetm w0, lt
    csetm w0, gt
    csetm w0, le
    csetm w0, mi
    csetm w0, pl
    csetm w0, vs
    csetm w0, vc
    csetm w0, cs
    csetm w0, cc
    cinc x0, x7, eq
    cinc x0, x7, ne
    cinc x0, x7, hs
    cinc x0, x7, lo
    cinc w0, w7, eq
    cinc w0, w7, ne
    cinc w0, w7, hs
    cinc w0, w7, lo
    cinv x0, x7, eq
    cinv x0, x7, ne
    cinv x0, x7, hs
    cinv x0, x7, lo
    cinv w0, w7, eq
    cinv w0, w7, ne
    cinv w0, w7, hs
    cinv w0, w7, lo
    cneg x0, x7, eq
    cneg x0, x7, ne
    cneg x0, x7, hs
    cneg x0, x7, lo
    cneg w0, w7, eq
    cneg w0, w7, ne
    cneg w0, w7, hs
    cneg w0, w7, lo
    ubfx x0, x7, #0, #1
    ubfx x0, x7, #3, #5
    ubfx x0, x7, #0, #8
    ubfx x0, x7, #8, #8
    ubfx x0, x7, #16, #16
    ubfx x0, x7, #0, #32
    ubfx x0, x7, #32, #32
    ubfx x0, x7, #0, #64
    ubfx x0, x7, #60, #4
    ubfx w0, w7, #0, #1
    ubfx w0, w7, #3, #5
    ubfx w0, w7, #0, #8
    ubfx w0, w7, #8, #8
    ubfx w0, w7, #16, #16
    ubfx w0, w7, #0, #32
    sbfx x0, x7, #0, #1
    sbfx x0, x7, #3, #5
    sbfx x0, x7, #0, #8
    sbfx x0, x7, #8, #8
    sbfx x0, x7, #16, #16
    sbfx x0, x7, #0, #32
    sbfx x0, x7, #32, #32
    sbfx x0, x7, #0, #64
    sbfx x0, x7, #60, #4
    sbfx w0, w7, #0, #1
    sbfx w0, w7, #3, #5
    sbfx w0, w7, #0, #8
    sbfx w0, w7, #8, #8
    sbfx w0, w7, #16, #16
    sbfx w0, w7, #0, #32
    ubfiz x0, x7, #0, #1
    ubfiz x0, x7, #3, #5
    ubfiz x0, x7, #0, #8
    ubfiz x0, x7, #8, #8
    ubfiz x0, x7, #16, #16
    ubfiz x0, x7, #0, #32
    ubfiz x0, x7, #32, #32
    ubfiz x0, x7, #0, #64
    ubfiz x0, x7, #60, #4
    ubfiz w0, w7, #0, #1
    ubfiz w0, w7, #3, #5
    ubfiz w0, w7, #0, #8
    ubfiz w0, w7, #8, #8
    ubfiz w0, w7, #16, #16
    ubfiz w0, w7, #0, #32
    sbfiz x0, x7, #0, #1
    sbfiz x0, x7, #3, #5
    sbfiz x0, x7, #0, #8
    sbfiz x0, x7, #8, #8
    sbfiz x0, x7, #16, #16
    sbfiz x0, x7, #0, #32
    sbfiz x0, x7, #32, #32
    sbfiz x0, x7, #0, #64
    sbfiz x0, x7, #60, #4
    sbfiz w0, w7, #0, #1
    sbfiz w0, w7, #3, #5
    sbfiz w0, w7, #0, #8
    sbfiz w0, w7, #8, #8
    sbfiz w0, w7, #16, #16
    sbfiz w0, w7, #0, #32
    bfi x0, x7, #0, #1
    bfi x0, x7, #3, #5
    bfi x0, x7, #0, #8
    bfi x0, x7, #8, #8
    bfi x0, x7, #16, #16
    bfi x0, x7, #0, #32
    bfi x0, x7, #32, #32
    bfi x0, x7, #0, #64
    bfi x0, x7, #60, #4
    bfi w0, w7, #0, #1
    bfi w0, w7, #3, #5
    bfi w0, w7, #0, #8
    bfi w0, w7, #8, #8
    bfi w0, w7, #16, #16
    bfi w0, w7, #0, #32
    bfxil x0, x7, #0, #1
    bfxil x0, x7, #3, #5
    bfxil x0, x7, #0, #8
    bfxil x0, x7, #8, #8
    bfxil x0, x7, #16, #16
    bfxil x0, x7, #0, #32
    bfxil x0, x7, #32, #32
    bfxil x0, x7, #0, #64
    bfxil x0, x7, #60, #4
    bfxil w0, w7, #0, #1
    bfxil w0, w7, #3, #5
    bfxil w0, w7, #0, #8
    bfxil w0, w7, #8, #8
    bfxil w0, w7, #16, #16
    bfxil w0, w7, #0, #32
    sxtb x0, w7
    sxtb x30, w19
    sxtb w0, w7
    sxtb w30, w19
    sxth x0, w7
    sxth x30, w19
    sxth w0, w7
    sxth w30, w19
    sxtw x0, w7
    sxtw x30, w19
    uxtb x0, w7
    uxtb x30, w19
    uxtb w0, w7
    uxtb w30, w19
    uxth x0, w7
    uxth x30, w19
    uxth w0, w7
    uxth w30, w19
    extr x0, x7, x19, #3
    extr x30, x0, x7, #0
    extr w0, w7, w19, #3
    extr w30, w0, w7, #0
    b .Lf
    b .Lb
    b glob
    b undef
    b loc
    bl .Lf
    bl .Lb
    bl glob
    bl undef
    bl loc
    cbz x0, .Lf
    cbz x30, .Lb
    cbz w0, .Lf
    cbz w30, .Lb
    cbnz x0, .Lf
    cbnz x30, .Lb
    cbnz w0, .Lf
    cbnz w30, .Lb
    tbz x0, #0, .Lf
    tbz x30, #63, .Lb
    tbz x7, #5, .Lf
    tbz w0, #0, .Lf
    tbz w30, #31, .Lb
    tbz w7, #5, .Lf
    tbnz x0, #0, .Lf
    tbnz x30, #63, .Lb
    tbnz x7, #5, .Lf
    tbnz w0, #0, .Lf
    tbnz w30, #31, .Lb
    tbnz w7, #5, .Lf
    br x0
    br x30
    blr x0
    blr x30
    ret x0
    ret x30
    ret
    adrp x0, glob
    adrp x5, undef
    adrp x9, .Lr
    ldr x0, [x1]
    ldr x0, [x1, #8]
    ldr x0, [x1, #-8]
    ldr x0, [x1, #255]
    ldr x0, [x1, #4088]
    ldr x0, [x1, #32760]
    ldr x0, [x1, #-256]
    ldr x0, [x1, #16]!
    ldr x0, [x1, #-16]!
    ldr x0, [x1], #24
    ldr x0, [x1], #-256
    ldr x0, [sp, #16]
    ldr x0, [x1, x2]
    ldr x0, [x1, x2, lsl #3]
    ldr x0, [x1, x2, lsl #0]
    ldr x0, [x1, w2, sxtw]
    ldr x0, [x1, w2, sxtw #3]
    ldr x0, [x1, w2, uxtw]
    ldr x0, [x1, x2, sxtx]
    ldr w0, [x1]
    ldr w0, [x1, #8]
    ldr w0, [x1, #-8]
    ldr w0, [x1, #255]
    ldr w0, [x1, #4088]
    ldr w0, [x1, #-256]
    ldr w0, [x1, #16]!
    ldr w0, [x1, #-16]!
    ldr w0, [x1], #24
    ldr w0, [x1], #-256
    ldr w0, [sp, #16]
    ldr w0, [x1, x2]
    ldr w0, [x1, x2, lsl #2]
    ldr w0, [x1, x2, lsl #0]
    ldr w0, [x1, w2, sxtw]
    ldr w0, [x1, w2, uxtw]
    ldr w0, [x1, w2, uxtw #2]
    ldr w0, [x1, x2, sxtx]
    ldur x0, [x1]
    ldur x0, [x1, #8]
    ldur x0, [x1, #-8]
    ldur x0, [x1, #255]
    ldur x0, [x1, #-256]
    ldur x0, [sp, #16]
    ldur w0, [x1]
    ldur w0, [x1, #8]
    ldur w0, [x1, #-8]
    ldur w0, [x1, #255]
    ldur w0, [x1, #-256]
    ldur w0, [sp, #16]
    str x0, [x1]
    str x0, [x1, #8]
    str x0, [x1, #-8]
    str x0, [x1, #255]
    str x0, [x1, #4088]
    str x0, [x1, #32760]
    str x0, [x1, #-256]
    str x0, [x1, #16]!
    str x0, [x1, #-16]!
    str x0, [x1], #24
    str x0, [x1], #-256
    str x0, [sp, #16]
    str x0, [x1, x2]
    str x0, [x1, x2, lsl #3]
    str x0, [x1, x2, lsl #0]
    str x0, [x1, w2, sxtw]
    str x0, [x1, w2, sxtw #3]
    str x0, [x1, w2, uxtw]
    str x0, [x1, x2, sxtx]
    str w0, [x1]
    str w0, [x1, #8]
    str w0, [x1, #-8]
    str w0, [x1, #255]
    str w0, [x1, #4088]
    str w0, [x1, #-256]
    str w0, [x1, #16]!
    str w0, [x1, #-16]!
    str w0, [x1], #24
    str w0, [x1], #-256
    str w0, [sp, #16]
    str w0, [x1, x2]
    str w0, [x1, x2, lsl #2]
    str w0, [x1, x2, lsl #0]
    str w0, [x1, w2, sxtw]
    str w0, [x1, w2, uxtw]
    str w0, [x1, w2, uxtw #2]
    str w0, [x1, x2, sxtx]
    stur x0, [x1]
    stur x0, [x1, #8]
    stur x0, [x1, #-8]
    stur x0, [x1, #255]
    stur x0, [x1, #-256]
    stur x0, [sp, #16]
    stur w0, [x1]
    stur w0, [x1, #8]
    stur w0, [x1, #-8]
    stur w0, [x1, #255]
    stur w0, [x1, #-256]
    stur w0, [sp, #16]
    ldrb w0, [x1]
    ldrb w0, [x1, #8]
    ldrb w0, [x1, #-8]
    ldrb w0, [x1, #255]
    ldrb w0, [x1, #4088]
    ldrb w0, [x1, #-256]
    ldrb w0, [x1, #16]!
    ldrb w0, [x1, #-16]!
    ldrb w0, [x1], #24
    ldrb w0, [x1], #-256
    ldrb w0, [sp, #16]
    ldrb w0, [x1, x2]
    ldrb w0, [x1, x2, lsl #0]
    ldrb w0, [x1, w2, sxtw]
    ldrb w0, [x1, w2, uxtw]
    ldrb w0, [x1, x2, sxtx]
    ldurb w0, [x1]
    ldurb w0, [x1, #8]
    ldurb w0, [x1, #-8]
    ldurb w0, [x1, #255]
    ldurb w0, [x1, #-256]
    ldurb w0, [sp, #16]
    strb w0, [x1]
    strb w0, [x1, #8]
    strb w0, [x1, #-8]
    strb w0, [x1, #255]
    strb w0, [x1, #4088]
    strb w0, [x1, #-256]
    strb w0, [x1, #16]!
    strb w0, [x1, #-16]!
    strb w0, [x1], #24
    strb w0, [x1], #-256
    strb w0, [sp, #16]
    strb w0, [x1, x2]
    strb w0, [x1, x2, lsl #0]
    strb w0, [x1, w2, sxtw]
    strb w0, [x1, w2, uxtw]
    strb w0, [x1, x2, sxtx]
    sturb w0, [x1]
    sturb w0, [x1, #8]
    sturb w0, [x1, #-8]
    sturb w0, [x1, #255]
    sturb w0, [x1, #-256]
    sturb w0, [sp, #16]
    ldrh w0, [x1]
    ldrh w0, [x1, #8]
    ldrh w0, [x1, #-8]
    ldrh w0, [x1, #255]
    ldrh w0, [x1, #4088]
    ldrh w0, [x1, #-256]
    ldrh w0, [x1, #16]!
    ldrh w0, [x1, #-16]!
    ldrh w0, [x1], #24
    ldrh w0, [x1], #-256
    ldrh w0, [sp, #16]
    ldrh w0, [x1, x2]
    ldrh w0, [x1, x2, lsl #1]
    ldrh w0, [x1, x2, lsl #0]
    ldrh w0, [x1, w2, sxtw]
    ldrh w0, [x1, w2, uxtw]
    ldrh w0, [x1, x2, sxtx]
    ldurh w0, [x1]
    ldurh w0, [x1, #8]
    ldurh w0, [x1, #-8]
    ldurh w0, [x1, #255]
    ldurh w0, [x1, #-256]
    ldurh w0, [sp, #16]
    strh w0, [x1]
    strh w0, [x1, #8]
    strh w0, [x1, #-8]
    strh w0, [x1, #255]
    strh w0, [x1, #4088]
    strh w0, [x1, #-256]
    strh w0, [x1, #16]!
    strh w0, [x1, #-16]!
    strh w0, [x1], #24
    strh w0, [x1], #-256
    strh w0, [sp, #16]
    strh w0, [x1, x2]
    strh w0, [x1, x2, lsl #1]
    strh w0, [x1, x2, lsl #0]
    strh w0, [x1, w2, sxtw]
    strh w0, [x1, w2, uxtw]
    strh w0, [x1, x2, sxtx]
    sturh w0, [x1]
    sturh w0, [x1, #8]
    sturh w0, [x1, #-8]
    sturh w0, [x1, #255]
    sturh w0, [x1, #-256]
    sturh w0, [sp, #16]
    ldrsb x0, [x1]
    ldrsb x0, [x1, #8]
    ldrsb x0, [x1, #-8]
    ldrsb x0, [x1, #255]
    ldrsb x0, [x1, #4088]
    ldrsb x0, [x1, #-256]
    ldrsb x0, [x1, #16]!
    ldrsb x0, [x1, #-16]!
    ldrsb x0, [x1], #24
    ldrsb x0, [x1], #-256
    ldrsb x0, [sp, #16]
    ldrsb x0, [x1, x2]
    ldrsb x0, [x1, x2, lsl #0]
    ldrsb x0, [x1, w2, sxtw]
    ldrsb x0, [x1, w2, uxtw]
    ldrsb x0, [x1, x2, sxtx]
    ldrsb w0, [x1]
    ldrsb w0, [x1, #8]
    ldrsb w0, [x1, #-8]
    ldrsb w0, [x1, #255]
    ldrsb w0, [x1, #4088]
    ldrsb w0, [x1, #-256]
    ldrsb w0, [x1, #16]!
    ldrsb w0, [x1, #-16]!
    ldrsb w0, [x1], #24
    ldrsb w0, [x1], #-256
    ldrsb w0, [sp, #16]
    ldrsb w0, [x1, x2]
    ldrsb w0, [x1, x2, lsl #0]
    ldrsb w0, [x1, w2, sxtw]
    ldrsb w0, [x1, w2, uxtw]
    ldrsb w0, [x1, x2, sxtx]
    ldursb x0, [x1]
    ldursb x0, [x1, #8]
    ldursb x0, [x1, #-8]
    ldursb x0, [x1, #255]
    ldursb x0, [x1, #-256]
    ldursb x0, [sp, #16]
    ldursb w0, [x1]
    ldursb w0, [x1, #8]
    ldursb w0, [x1, #-8]
    ldursb w0, [x1, #255]
    ldursb w0, [x1, #-256]
    ldursb w0, [sp, #16]
    ldrsh x0, [x1]
    ldrsh x0, [x1, #8]
    ldrsh x0, [x1, #-8]
    ldrsh x0, [x1, #255]
    ldrsh x0, [x1, #4088]
    ldrsh x0, [x1, #-256]
    ldrsh x0, [x1, #16]!
    ldrsh x0, [x1, #-16]!
    ldrsh x0, [x1], #24
    ldrsh x0, [x1], #-256
    ldrsh x0, [sp, #16]
    ldrsh x0, [x1, x2]
    ldrsh x0, [x1, x2, lsl #1]
    ldrsh x0, [x1, x2, lsl #0]
    ldrsh x0, [x1, w2, sxtw]
    ldrsh x0, [x1, w2, uxtw]
    ldrsh x0, [x1, x2, sxtx]
    ldrsh w0, [x1]
    ldrsh w0, [x1, #8]
    ldrsh w0, [x1, #-8]
    ldrsh w0, [x1, #255]
    ldrsh w0, [x1, #4088]
    ldrsh w0, [x1, #-256]
    ldrsh w0, [x1, #16]!
    ldrsh w0, [x1, #-16]!
    ldrsh w0, [x1], #24
    ldrsh w0, [x1], #-256
    ldrsh w0, [sp, #16]
    ldrsh w0, [x1, x2]
    ldrsh w0, [x1, x2, lsl #1]
    ldrsh w0, [x1, x2, lsl #0]
    ldrsh w0, [x1, w2, sxtw]
    ldrsh w0, [x1, w2, uxtw]
    ldrsh w0, [x1, x2, sxtx]
    ldursh x0, [x1]
    ldursh x0, [x1, #8]
    ldursh x0, [x1, #-8]
    ldursh x0, [x1, #255]
    ldursh x0, [x1, #-256]
    ldursh x0, [sp, #16]
    ldursh w0, [x1]
    ldursh w0, [x1, #8]
    ldursh w0, [x1, #-8]
    ldursh w0, [x1, #255]
    ldursh w0, [x1, #-256]
    ldursh w0, [sp, #16]
    ldrsw x0, [x1]
    ldrsw x0, [x1, #8]
    ldrsw x0, [x1, #-8]
    ldrsw x0, [x1, #255]
    ldrsw x0, [x1, #4088]
    ldrsw x0, [x1, #-256]
    ldrsw x0, [x1, #16]!
    ldrsw x0, [x1, #-16]!
    ldrsw x0, [x1], #24
    ldrsw x0, [x1], #-256
    ldrsw x0, [sp, #16]
    ldrsw x0, [x1, x2]
    ldrsw x0, [x1, x2, lsl #2]
    ldrsw x0, [x1, x2, lsl #0]
    ldrsw x0, [x1, w2, sxtw]
    ldrsw x0, [x1, w2, uxtw]
    ldrsw x0, [x1, w2, uxtw #2]
    ldrsw x0, [x1, x2, sxtx]
    ldursw x0, [x1]
    ldursw x0, [x1, #8]
    ldursw x0, [x1, #-8]
    ldursw x0, [x1, #255]
    ldursw x0, [x1, #-256]
    ldursw x0, [sp, #16]
    ldp x0, x7, [sp, #-16]!
    ldp x0, x7, [sp], #16
    ldp x0, x7, [sp, #16]
    ldp x0, x7, [x1]
    ldp x0, x7, [x1, #-64]
    ldp x0, x7, [x2, #504]
    ldp x0, x7, [x3, #-512]!
    ldp w0, w7, [sp, #-16]!
    ldp w0, w7, [sp], #16
    ldp w0, w7, [sp, #16]
    ldp w0, w7, [x1]
    ldp w0, w7, [x1, #-64]
    stp x0, x7, [sp, #-16]!
    stp x0, x7, [sp], #16
    stp x0, x7, [sp, #16]
    stp x0, x7, [x1]
    stp x0, x7, [x1, #-64]
    stp x0, x7, [x2, #504]
    stp x0, x7, [x3, #-512]!
    stp w0, w7, [sp, #-16]!
    stp w0, w7, [sp], #16
    stp w0, w7, [sp, #16]
    stp w0, w7, [x1]
    stp w0, w7, [x1, #-64]
    ldpsw x0, x7, [sp, #-16]!
    ldpsw x0, x7, [sp], #16
    ldpsw x0, x7, [sp, #16]
    ldpsw x0, x7, [x1]
    ldpsw x0, x7, [x1, #-64]
    ldar x0, [x1]
    ldar x30, [sp]
    ldar w0, [x1]
    ldar w30, [sp]
    stlr x0, [x1]
    stlr x30, [sp]
    stlr w0, [x1]
    stlr w30, [sp]
    ldxr x0, [x1]
    ldxr x30, [sp]
    ldxr w0, [x1]
    ldxr w30, [sp]
    ldaxr x0, [x1]
    ldaxr x30, [sp]
    ldaxr w0, [x1]
    ldaxr w30, [sp]
    stxr w5, x0, [x1]
    stxr w9, x30, [x2]
    stxr w5, w0, [x1]
    stxr w9, w30, [x2]
    stlxr w5, x0, [x1]
    stlxr w9, x30, [x2]
    stlxr w5, w0, [x1]
    stlxr w9, w30, [x2]
    stxrb w5, w0, [x1]
    stxrb w9, w30, [x2]
    stlxrb w5, w0, [x1]
    stlxrb w9, w30, [x2]
    svc #0
    svc #0x1234
    brk #0
    brk #0x1234
    hlt #0
    hlt #0x1234
    nop
    yield
    wfe
    sev
    isb
    dmb sy
    dmb ish
    dmb ishld
    dmb ishst
    dmb ld
    dmb st
    dmb osh
    dmb nsh
    dsb sy
    dsb ish
    dsb ishld
    dsb ishst
    dsb ld
    dsb st
    dsb osh
    dsb nsh
    mrs x3, tpidr_el0
    mrs x0, cntvct_el0
    mrs x1, cntfrq_el0
    mrs x2, fpcr
    mrs x4, nzcv
    mrs x5, midr_el1
    msr tpidr_el0, x3
    msr fpcr, x0
    msr nzcv, x1
    dc cvau, x6
    dc civac, x0
    dc cvac, x30
    dc zva, x1
    ic ivau, x9
    prfm pldl1keep, [x1]
    prfm pldl1strm, [x1]
    prfm pldl2keep, [x1]
    prfm pldl3keep, [x1]
    prfm pstl1keep, [x1]
    prfm plil1keep, [x1]
    prfm pldl1keep, [x2, #64]
    b.eq .Lf
    b.eq glob
    b.ne .Lf
    b.ne glob
    b.hs .Lf
    b.hs glob
    b.lo .Lf
    b.lo glob
    b.hi .Lf
    b.hi glob
    b.ls .Lf
    b.ls glob
    b.ge .Lf
    b.ge glob
    b.lt .Lf
    b.lt glob
    b.gt .Lf
    b.gt glob
    b.le .Lf
    b.le glob
    b.mi .Lf
    b.mi glob
    b.pl .Lf
    b.pl glob
    b.vs .Lf
    b.vs glob
    b.vc .Lf
    b.vc glob
    b.cs .Lf
    b.cs glob
    b.cc .Lf
    b.cc glob
.Lf:
loc:
glob:
    ret
    .section .rodata
.Lr:
    .quad 0
