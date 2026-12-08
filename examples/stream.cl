// Somme de f32 sur un grand tableau : selon la taille, la même boucle est
// limitée par le calcul, par le L3 ou par la DRAM.
//
//   cpu-lang sim examples/stream.cl                        # 64 Mo : DRAM
//   cpu-lang sim examples/stream.cl --data n=8192          # 32 Ko : tout en L1
//   cpu-lang sim examples/stream.cl --data n=1000000       # 4 Mo  : L3
//   cpu-lang sim examples/stream.cl --no-prefetch          # sans prefetcher

target x86_64 uarch golden_cove

@data(n = 16777216)
fn sum4(p: rdi, n: rsi) {
    var i: rax
    var acc0: ymm0
    var acc1: ymm1
    var acc2: ymm2
    var acc3: ymm3

    xor i, i
    vxorps acc0, acc0, acc0
    vxorps acc1, acc1, acc1
    vxorps acc2, acc2, acc2
    vxorps acc3, acc3, acc3

    @expect(cycles_per_iter <= 2.0)
    do {
        vaddps acc0, acc0, [p + i*4]
        vaddps acc1, acc1, [p + i*4 + 32]
        vaddps acc2, acc2, [p + i*4 + 64]
        vaddps acc3, acc3, [p + i*4 + 96]
        add i, 32
    } while (i < n)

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
