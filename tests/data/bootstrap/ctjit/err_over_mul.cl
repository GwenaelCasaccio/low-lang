// overflow(check): a u64 product past 2^64.
@comptime
fn f(a: u64) -> u64 {
    var x: u64 = 0
    overflow(check) {
        x = a * 0x8000000000000000
    }
    return x
}
const T: [u64; 4] = |i| f(i)
