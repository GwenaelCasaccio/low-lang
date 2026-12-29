// popcount(x) of a 32- or 64-bit integer: popcnt on x86-64 (32 bits: popcnt r32, the upper half
// cleared); on aarch64 the N2 has no scalar popcount: fmov d16, x9 ; cnt v16.8b ; addv b16,
// v16.8b ; fmov w9, s16.

fn bits(a: u64, b: u32, n: u64) -> u64 {
    var s: u64 = popcount(a)
    var x: u32 = b ^ 255
    for (var i: u64 = 0; i < n; i += 1) {
        x = x + 1
        s += popcount(x)
    }
    return s * 2 + popcount(b)
}

test "popcount" {
    assert(bits(7, 1, 2) == (3 + 8 + 1) * 2 + 1)    // x: 255, then 256
}
