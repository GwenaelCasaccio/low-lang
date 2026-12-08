// Somme de f32 avec un seul accumulateur : boucle limitée par la latence
// de vaddps (2 cycles sur Golden Cove), pas par les ports.
//
//   cpu-lang sim examples/sum.cl

target x86_64 uarch golden_cove

fn sum(p: rdi, n: rsi) {
    var i: rax
    var acc: ymm0

    xor i, i
    vxorps acc, acc, acc

    @expect(cycles_per_iter <= 1.0)
    do {
        vaddps acc, acc, [p + i*4]
        add i, 8
    } while (i < n)

    vzeroupper
    ret
}
