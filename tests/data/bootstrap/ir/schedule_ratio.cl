// A schedule's @expect(vs_c) is the ratio of the whole call: it stays out of the loops, which
// take the schedule's other contracts (comptime._replace_expects).

@data(n = 1024)
fn scale(a: ptr<u64>, n: u64) -> u64 {
    comptime U = 2
    var s: u64 = 0
    s = sum(i in 0..n, unroll = U) a[i]
    return s
}

@expect(vs_c <= 1.5)
@expect(cycles_per_element <= 0.5)
schedule scale4 = scale(U = 4)

fn main() -> i32 {
    var a: [u64; 16]
    return i32(scale4(&a[0], 16))
}
