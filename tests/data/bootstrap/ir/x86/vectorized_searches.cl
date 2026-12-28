// @vectorize while on x86-64 (comptime.vectorized_while): a search, one vector of elements per test.
// f32 / f64 (vcmpps with the exit predicate, vmovmskps), i32 / i64 / u8 with == and != (vpcmpeq,
// the mask flipped for ==), a key in a variable (vbroadcastss, vmovd + vpbroadcastd), a constant
// (i.c), another array (b[i]); the last vector ending at n, the 16-byte half vector of u8, tzcnt.

fn first_above(a: ptr<f32>, n: u64, x: f32) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] <= x) {
        i += 1
    }
    return i
}

fn first_other(a: ptr<i32>, n: u64, x: i32) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] == x) {
        i += 1
    }
    return i
}

fn find(s: ptr<u8>, n: u64, c: u8) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && s[i] != c) {
        i += 1
    }
    return i
}

fn same(a: ptr<u64>, b: ptr<u64>, n: u64) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] == b[i]) {
        i += 1
    }
    return i
}

fn not_space(s: ptr<u8>, n: u64, from: u64) -> u64 {
    var i: u64 = from
    @vectorize
    while (i < n && s[i] == 32) {
        i += 1
    }
    return i
}

fn first_at_least(a: ptr<f64>, n: u64, x: f64) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] < x) {
        i += 1
    }
    return i
}
