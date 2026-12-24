const MR = 2

fn f(a: ptr<u64>, b: ptr<u64>, n: u64, x: slice<u64>, y: slice<u64>) -> u64 {
    var s: u64 = 0
    s = sum(i in 0..n, unroll = 4, tail = none) a[i] * b[i]
    s = max(i in 0..n) a[i]
    s = sum(i in 0..n) a[i]
    s = sum((u, v) in zip(x, y)) u * v
    overflow(wrap) {
        s = s + 1
    }
    bounds(check) {
        s = a[1]
    }
    comptime for r in 0..MR {
        var acc#r: u64 = r
        s += acc#r
    }
    s = select(s < n, s, n)
    return s
}
