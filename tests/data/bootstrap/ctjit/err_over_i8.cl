// overflow(check): an i8 product past 127.
@comptime
fn f(a: u64) -> i8 {
    overflow(check) {
        return i8(a) * i8(50)
    }
}
const T: [i8; 4] = |i| f(i)
