// u64(k2) of a u64 compared with a constant wider than 32 bits: the side as written is not trivial,
// so the expression goes first (k2 itself, _same_bits) and the constant is loaded without an
// origin, as exprs._cond_with_registers does (#915).
fn g(a: u64) -> u64 {
    for (var k2: u64 = 0; k2 < 6; k2 += 1) {
        if ((2147483648 << 26) > u64(k2)) {
            return 1
        }
    }
    return 0
}

fn h(k2: u64) -> u64 {
    if (144115188075855872 > u64(k2)) {
        return 1
    }
    return 0
}

fn i(k2: u64) -> u64 {
    if (k2 > 3 && 144115188075855872 > u64(k2)) {
        return 1
    }
    return 0
}
