fn folded(p: u64) -> u64 {
    var x: u64 = 16 + 1099511627776 << 52 & p
    var y: u64 = 3 << 16 | p
    return 255 >> 35 | x + 2 * 3 + y - 1 - 2
}
fn compared(a: u64, b: u64) -> u64 {
    if (a + 1 < b) {
        return 1
    }
    if ((a & b) == 0 && 3 < a * b) {
        return 2
    }
    if (a ^ b != b - 1) {
        return 3
    }
    return a
}

fn w(a: u64, b: u64) -> u64 {
    if (a < 4294967295) {
        return 1
    }
    if (a * b >= 1099511627776) {
        return 2
    }
    if (3 < 5 && 1099511627776 > b) {
        return 3
    }
    if (a + b != 0 - 1) {
        return 4
    }
    return a
}
