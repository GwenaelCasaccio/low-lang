// Arithmetic in the type evaluate.py computes it in (#258): a division by a negative constant
// rounds toward zero, its remainder has the sign of the dividend; >> of a negative iN is
// arithmetic; a narrow operation wraps in its type; min and max compare in theirs; bool(2) is 1;
// a compound shift counts in the type of its count.

const NEG = -3

@comptime
fn divs(a: u64, b: u64) -> i64 {
    var q: u64 = a
    q = q / NEG
    var r: u64 = a + 5
    r = r % NEG
    return i64(q) + i64(r) * 1000
}

@comptime
fn shifts(a: u64, b: u64) -> i32 {
    var x: u64 = u64(i32(i32(a) - i32(100)))
    var y: u64 = u64(i32(x) >> 3)
    var z: u64 = 1
    z <<= u8(b + 60)
    return i32(i32(y) ^ i32(z >> 32))
}

@comptime
fn narrow(a: u64, b: u64) -> i16 {
    var x: u64 = u64(i8(i8(a) * i8(3)))
    var y: u64 = u64(u8(u8(a) + u8(200)))
    return i16(i16(x) - i16(y))
}

@comptime
fn picks(a: u64, b: u64) -> i8 {
    var lo: u64 = u64(min(i8(a), i8(b)))
    var hi: u64 = u64(max(u8(a), u8(b)))
    return i8(i8(lo) + i8(hi))
}

@comptime
fn truth(a: u64, b: u64) -> bool {
    return bool(a & 2)
}

const D: [i64; 8] = |i| divs(i * 7, i)
const S: [i32; 8] = |i| shifts(i * 30, i)
const N: [i16; 8] = |i| narrow(i * 40, i)
const P: [i8; 8] = |i| picks(i * 50, 200 - i * 30)
const B: [u8; 4] = |i| u8(truth(i, i))
