// w may be read before its declaration ran: the JIT refuses T, the interpreter alone fills it.
@comptime
fn f(n: u64) -> u64 {
    var y: u64 = 0
    if (n > 100) {
        var z: u64 = 1
        y = z
    }
    if (n > 200) {
        var w: u64 = 2
    }
    if (n > 300) {
        return w
    }
    return n + y
}
const T: [u64; 5] = |i| f(i)
const U: [u32; 3] = |i| u32(i) + 1
