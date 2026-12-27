// une générique ptr<T> appelée avec une closure : low += 1 avance d'un u32, low < up sans signe
fn walk(comptime T: type, dst: ptr<T>, n: u64, comptime less: fn(T, T) -> bool) -> u64 {
    var low: ptr<T> = dst
    var up: ptr<T> = &dst[n]
    var k: u64 = 0
    while (low < up) {
        var c: bool = less(low[0], up[0])
        k += u64(c)
        low += 1
        up -= 1
    }
    return k
}

fn use(a: ptr<u32>, n: u64) -> u64 {
    return walk(u32, a, n, |x, y| x < y)
}

fn use2(a: ptr<u32>, n: u64) -> u64 {
    return walk(u32, a, n, |x, y| x > y)
}
