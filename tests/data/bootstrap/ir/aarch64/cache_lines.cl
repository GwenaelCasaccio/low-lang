// Cache maintenance written by hand (std.jit): dc cvau and ic ivau on a variable, in a register
// or in the frame (loaded into a temporary first), dsb ish, isb.
fn sync(code: ptr<u8>, n: u64) {
    var start: u64 = u64(code) & (0 - 64)
    var end: u64 = u64(code) + n
    var a: u64 = start
    while (a < end) {
        dc cvau, a
        a += 64
    }
    dsb ish
    var b: u64 = start
    while (b < end) {
        ic ivau, b
        b += 64
    }
    dsb ish
    isb
}

fn keep(x: u64) -> u64 {
    return x + 1
}

// a variable live across calls: kept in a callee-saved register or in the frame
fn many(code: ptr<u8>) -> u64 {
    var a: u64 = u64(code)
    var s: u64 = 0
    for (var k: u64 = 0; k < 4; k += 1) {
        s += keep(k)
        dc cvau, a
        ic ivau, a
    }
    dsb ish
    isb
    return s + a
}
