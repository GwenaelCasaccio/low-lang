// Vectors that live across a call (aarch64.call, vec_spill): v16-v31 are not preserved and v8-v15
// only in their lower half, so each waits in its own 16 bytes of the frame, str q before the bl
// and ldr q after. A vector that dies before the call (written whole by cmeq) is not saved.

fn probe(x: u64) -> u64 {
    return x * 3 + 1
}

fn scan(a: ptr<u8>, n: u64, c: u8) -> u64 {
    var want: u8x16 = splat(c)
    var other: u8x16 = splat(c)
    var k: u64 = 0
    var at: u64 = 0
    while (at + 16 <= n) {
        unsafe { var v: u8x16 = a[at] }
        var r: u8x16
        cmeq r, v, want
        var m: u64
        fmov m, r
        k += probe(m)
        cmeq r, v, other
        fmov m, r
        k += m
        at += 16
    }
    return k
}

fn once(a: ptr<u8>, c: u8) -> u64 {
    var want: u8x16 = splat(c)
    unsafe { var v: u8x16 = a[0] }
    var r: u8x16
    cmeq r, v, want
    var m: u64
    fmov m, r
    return probe(m)
}
