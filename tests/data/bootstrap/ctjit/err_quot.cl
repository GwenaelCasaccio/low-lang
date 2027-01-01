// A quotient that does not fit in i64: -2^63 / -1.
@comptime
fn q(n: u64) -> i64 {
    return i64(n << 63) / -1
}
const T: [i64; 4] = |i| q(i)
