// A schedule of the file on one of its generic functions: the instance, then the scheduled copy.
@data(n = 64)
fn total(comptime T: type, a: ptr<T>, n: u64) -> T {
    comptime U = 2
    var s: T
    unsafe { s = sum(i in 0..n, unroll = U) a[i] }
    return s
}

schedule total_u64 = total(T = u64, U = 4)

fn twice(a: ptr<u32>, n: u64) -> u32 {
    return total(u32, a, n) * 2
}
