fn g(comptime T: type, a: ptr<T>, n: u64, comptime f: fn(T, T) -> bool) -> u64 {
    return n
}

fn h(a: ptr<u64>, n: u64, k: u64, s: slice<u64>) -> u64 {
    var x: u64 = g(u64, a, n, |x, y| x < y)
    x = g(u64, a, n, |x| [k] x * k)
    @expect(ipc >= 2)
    x = sum(i in 0..n) a[i]
    return x
}

fn r(a: ptr<u64> { a.len >= n }, n: u64, i: u64 { i < n }) -> u64 {
    return a[0]
}

async fn ready(c: ptr<u64>, k: u64) -> u64 {
    await until(c[0] >= k)
    return k
}

async fn total(c: ptr<u64>, n: u64) -> u64 {
    var v: u64 = await ready(c, n)
    v = await ready(c, 1)
    await ready(c, 2)
    return v
}

fn find(a: ptr<u64>, n: u64, x: u64) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] != x) {
        i += 1
    }
    @vectorize(unroll = 2)
    while (i < n && a[i] != x) {
        i += 1
    }
    var buf: [u8; n] on stack @max(64)
    comptime assert(8 > 0 && (8 & 7) == 0, "N : une puissance de 2")
    return i
}

fn run(ins: u64) -> u64 {
    labels H = [h_a, h_b]
    goto (ins & 1) H
h_a:
    return 1
h_b:
    goto (ins) [h_a, h_b]
}

gen fn above(a: ptr<u64>, n: u64, seuil: u64) -> u64 {
    for (var i: u64 = 0; i < n; i += 1) {
        if (a[i] > seuil) {
            yield a[i]
        }
    }
}

fn total2(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (x in above(a, n, 500)) {
        s += x
    }
    return s
}
