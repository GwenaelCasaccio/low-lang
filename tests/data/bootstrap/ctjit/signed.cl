// Comparisons in the type of their sides, as evaluate.py (#891): signed when the wider side is an
// iN (a conversion, an operation on one, a call returning one), both sides wrapped to it first;
// the `signed` keyword changes nothing; literals alone are signed when one is negative.

@comptime
fn s1(a: u64) -> u64 {
    if (i64(a) - 50 < 0) {
        return 1
    }
    return 0
}

@comptime
fn s2(a: u64) -> u64 {
    if (i64(a) < 0) {
        return 1
    }
    return 0
}

@comptime
fn s4(a: u64) -> i64 {
    return i64(a) - 50
}

@comptime
fn s5(a: u64) -> u64 {
    if (s4(a) < 0) {
        return 1
    }
    return 0
}

@comptime
fn kw(a: u64) -> u64 {
    if (signed a < 2) {
        return 1
    }
    return 0
}

@comptime
fn narrow(a: u64) -> u64 {
    if (i32(a) < u32(3000000000)) {
        return 1
    }
    if (u8(a) > i8(a)) {
        return 2
    }
    return 0
}

@comptime
fn wide(a: u64) -> u64 {
    if (i16(a) >= u32(a)) {
        return 1
    }
    return 0
}

@comptime
fn lit(a: u64) -> u64 {
    if (-1 < 1) {
        return a
    }
    return a + 1
}

@comptime
fn expr(a: u64) -> u64 {
    return i64(a) - 3 < 0
}

const A: [u8; 4] = |i| u8(s1(i * 30))
const B: [u8; 4] = |i| u8(s2(i * 0x4000000000000000))
const E: [u8; 4] = |i| u8(s5(i * 30))
const K: [u64; 3] = |i| kw(i - 1)
const N: [u64; 4] = |i| narrow(i * 4000000000 + i * 100)
const W: [u64; 4] = |i| wide(i * 40000)
const L: [u64; 2] = |i| lit(i)
const X: [u64; 6] = |i| expr(i)
