// Produit scalaire f32, AVX2 (ymm = 8 floats).
// Appel System V : a = rdi, b = rsi, n = rdx (multiple de 32), résultat dans xmm0.
//
//   cpu-lang sim examples/dot.cl
//
// Le simulateur montre que 4 accumulateurs ne suffisent pas : chaque FMA a une
// latence de 4 cycles, la chaîne acc0 → acc0 limite la boucle à 4 c/itération.

target x86_64 uarch golden_cove

fn dot_4acc(a: rdi, b: rsi, n: rdx) {
    var i: rax
    var acc0: ymm0
    var acc1: ymm1
    var acc2: ymm2
    var acc3: ymm3
    var x0: ymm4
    var x1: ymm5
    var x2: ymm6
    var x3: ymm7

    xor i, i
    vxorps acc0, acc0, acc0
    vxorps acc1, acc1, acc1
    vxorps acc2, acc2, acc2
    vxorps acc3, acc3, acc3

    @expect(cycles_per_iter <= 3.0)
    do {
        vmovups x0, [a + i*4]
        vmovups x1, [a + i*4 + 32]
        vmovups x2, [a + i*4 + 64]
        vmovups x3, [a + i*4 + 96]
        vfmadd231ps acc0, x0, [b + i*4]
        vfmadd231ps acc1, x1, [b + i*4 + 32]
        vfmadd231ps acc2, x2, [b + i*4 + 64]
        vfmadd231ps acc3, x3, [b + i*4 + 96]
        add i, 32
    } while (i < n)

    // réduction
    vaddps acc0, acc0, acc1
    vaddps acc2, acc2, acc3
    vaddps acc0, acc0, acc2
    vextractf128 xmm1, acc0, 1
    vaddps xmm0, xmm0, xmm1
    vhaddps xmm0, xmm0, xmm0
    vhaddps xmm0, xmm0, xmm0
    vzeroupper
    ret
}

// 8 accumulateurs : la latence des FMA est masquée, ce sont maintenant
// les 3 ports de load (p2, p3, p11) qui limitent : 16 loads / 3 = 5.33 c pour 64 floats.
fn dot_8acc(a: rdi, b: rsi, n: rdx) {
    var i: rax
    var acc0: ymm0
    var acc1: ymm1
    var acc2: ymm2
    var acc3: ymm3
    var acc4: ymm4
    var acc5: ymm5
    var acc6: ymm6
    var acc7: ymm7
    var x0: ymm8
    var x1: ymm9
    var x2: ymm10
    var x3: ymm11
    var x4: ymm12
    var x5: ymm13
    var x6: ymm14
    var x7: ymm15

    xor i, i
    vxorps acc0, acc0, acc0
    vxorps acc1, acc1, acc1
    vxorps acc2, acc2, acc2
    vxorps acc3, acc3, acc3
    vxorps acc4, acc4, acc4
    vxorps acc5, acc5, acc5
    vxorps acc6, acc6, acc6
    vxorps acc7, acc7, acc7

    @expect(cycles_per_iter <= 6.0)
    do {
        vmovups x0, [a + i*4]
        vmovups x1, [a + i*4 + 32]
        vmovups x2, [a + i*4 + 64]
        vmovups x3, [a + i*4 + 96]
        vmovups x4, [a + i*4 + 128]
        vmovups x5, [a + i*4 + 160]
        vmovups x6, [a + i*4 + 192]
        vmovups x7, [a + i*4 + 224]
        vfmadd231ps acc0, x0, [b + i*4]
        vfmadd231ps acc1, x1, [b + i*4 + 32]
        vfmadd231ps acc2, x2, [b + i*4 + 64]
        vfmadd231ps acc3, x3, [b + i*4 + 96]
        vfmadd231ps acc4, x4, [b + i*4 + 128]
        vfmadd231ps acc5, x5, [b + i*4 + 160]
        vfmadd231ps acc6, x6, [b + i*4 + 192]
        vfmadd231ps acc7, x7, [b + i*4 + 224]
        add i, 64
    } while (i < n)

    vaddps acc0, acc0, acc1
    vaddps acc2, acc2, acc3
    vaddps acc4, acc4, acc5
    vaddps acc6, acc6, acc7
    vaddps acc0, acc0, acc2
    vaddps acc4, acc4, acc6
    vaddps acc0, acc0, acc4
    vextractf128 xmm1, acc0, 1
    vaddps xmm0, xmm0, xmm1
    vhaddps xmm0, xmm0, xmm0
    vhaddps xmm0, xmm0, xmm0
    vzeroupper
    ret
}
