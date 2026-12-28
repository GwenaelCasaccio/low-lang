// @vectorize(unroll = k) and @vectorize on slices (comptime._wide, vectorized_while after
// slices.rewrite): k vectors compared per test, their masks merged (vpand / vpor; and / orr), one
// exit test, back to the first of the k when stopped; then one vector per test and the last one.

fn same4(a: ptr<u32>, b: ptr<u32>, n: u64) -> u64 {
    var i: u64 = 0
    @vectorize(unroll = 4)
    while (i < n && a[i] == b[i]) {
        i += 1
    }
    return i
}

fn find2(s: ptr<u8>, n: u64, c: u8) -> u64 {
    var i: u64 = 0
    @vectorize(unroll = 2)
    while (i < n && s[i] != c) {
        i += 1
    }
    return i
}

fn below4(a: ptr<f32>, n: u64, x: f32) -> u64 {
    var i: u64 = 0
    @vectorize(unroll = 4)
    while (i < n && a[i] < x) {
        i += 1
    }
    return i
}

fn str_eq(a: slice<u8>, b: slice<u8>) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < a.len && a[i] == b[i]) {
        i += 1
    }
    return i
}

fn find_in(a: slice<i64>, x: i64) -> u64 {
    var i: u64 = 0
    @vectorize(unroll = 2)
    while (i < a.len && a[i] != x) {
        i += 1
    }
    return i
}
