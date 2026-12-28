// @vectorize while on aarch64 (comptime.vectorized_neon): 128 bits per test. The key duplicated (dup
// v.16b, w; v.4s, v.s[0]), cmeq / fcmeq, or fcmgt / fcmge with the operands swapped then mvn, shrn to
// 4 (16, 32) bits per lane, fmov to a general register, rbit + clz + a shift for the lane found;
// i8 in u8x16 and u32 in i32x4 (the same bytes), another array (b[i]), a constant key (i.c).

fn find_i8(a: ptr<i8>, n: u64, x: i8) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] != x) {
        i += 1
    }
    return i
}

fn find_u32(a: ptr<u32>, n: u64, x: u32) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] != x) {
        i += 1
    }
    return i
}

fn find_u8(a: ptr<u8>, n: u64, x: u8) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] != x) {
        i += 1
    }
    return i
}

fn find_i64(a: ptr<i64>, n: u64, x: i64) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] != x) {
        i += 1
    }
    return i
}

fn first_above(a: ptr<f32>, n: u64, x: f32) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] <= x) {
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
