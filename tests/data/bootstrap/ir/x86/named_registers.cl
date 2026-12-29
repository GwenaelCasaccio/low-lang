// A register named by a written instruction is reserved: no variable of the function gets it,
// nor any temporary (exprs.named_registers), in the caller-saved pool as in the callee-saved one.

fn sum_into_rax(a: ptr<u64>, n: u64) {
    var k: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        k += a[i]
    }
    mov rax, k
    ret
}

fn sum_into_rcx(a: ptr<u64>, n: u64) {
    var k: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        k += a[i] * 3
    }
    mov rcx, k
    mov rax, rcx
    ret
}

@data(n = 1000)
fn above(a: ptr<f32>, b: ptr<f32>, n: u64) {
    var k: u64
    k = count(i in 0..n, unroll = 4) a[i] > b[i]
    mov rax, k
    vzeroupper
    ret
}

// ymm0 named: the vector accumulators take other registers
fn vsum(a: ptr<f32>, n: u64) {
    var acc: f32x8 = 0
    var acc2: f32x8 = 0
    var i: u64 = 0
    while (i < n) {
        acc += a[i]
        acc2 += a[i + 8]
        i += 16
    }
    acc += acc2
    vmovaps ymm0, acc
    vzeroupper
    ret
}
