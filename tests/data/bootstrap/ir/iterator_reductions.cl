// Reductions over an iterator (iterators.unfold): sum / max / min / count over each, rev, zip and
// enumerate become a reduction over the index, it<line>.i in 0..a.len. Integer elements of a slice
// sum in vector lanes as those of a pointer (the reductions run after slices in Python).

fn dot(a: slice<f32>, b: slice<f32>) -> f32 {
    var s: f32 = 0.0
    @expect(golden_cove: cycles_per_iter <= 8.0)
    s = sum((x, y) in zip(a, b)) x * y
    return s
}

fn total(a: slice<u32>) -> u32 {
    var s: u32 = 0
    s = sum(x in rev(a)) x
    return s
}

fn pairs(a: slice<u64>, b: slice<u64>) -> u64 {
    var s: u64 = 0
    s = sum((x, y) in zip(a, b), unroll = 2) x + y
    return s
}

fn largest(a: slice<i64>) -> i64 {
    var m: i64 = 0
    m = max(x in a) x
    return m
}

fn above(a: slice<i32>, lim: i32) -> u64 {
    var k: u64 = 0
    k = count((i, x) in enumerate(a)) x > lim
    return k
}

fn ranged(a: slice<u32>) -> u32 {
    var s: u32 = 0
    s = sum(i in 0..a.len) a[i]
    return s
}
