// An element that does not fit in the table's type: 300 in a u8.
@comptime
fn f(n: u64) -> u64 {
    return n * 150
}
const T: [u8; 4] = |i| f(i)
