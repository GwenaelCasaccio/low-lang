// for over an iterator (iterators.unfold). A body that only writes elements becomes an element-wise
// loop over it<line>.i in 0..a.len, guarded by `if (a.len != 0)` (an empty slice: no turn, #666);
// any other body, or a filter, a scalar for (it.i = 0; it.i < a.len; it.i += 1). The @expect of an
// element-wise loop goes on its main loop.

fn bump(a: slice<u8>, c: slice<u8>) {
    @expect(golden_cove: cycles_per_iter <= 8.0)
    for (x, &y) in zip(a, c) {
        y = x ^ 7
    }
}

fn halve(c: slice<i16>) {
    for &x in c {
        x = x >> 1
    }
}

fn total(a: slice<u64>) -> u64 {
    var t: u64 = 0
    for x in a {
        t += x
    }
    return t
}

fn positives(a: slice<i64>) -> u64 {
    var k: u64 = 0
    for x in a if x > 0 {
        k += 1
    }
    return k
}

fn weighted(a: slice<u32>) -> u64 {
    var t: u64 = 0
    for (i, x) in enumerate(a) {
        t += i * u64(x)
    }
    return t
}

fn scaled(a: ptr<u8>, c: ptr<u8>, n: u64) {
    @expect(golden_cove: cycles_per_iter <= 4.0)
    for i in 0..n {
        c[i] = a[i] ^ 7
    }
}
