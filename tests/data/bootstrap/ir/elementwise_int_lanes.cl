// for i in lo..hi { c[i] = e } on 32- and 64-bit integers goes in vector lanes too: u32 -> i32x8,
// u64 -> i64x4 (half of that on NEON), when every operation has a vector instruction (+ - & | ^,
// * on 32 bits). A constant or a scalar is copied into every lane before the loop (splat); a
// conversion to the element type disappears, a lane already wraps at its width.

fn add3(c: ptr<u32>, a: ptr<u32>, n: u64) {
    for i in 0..n, unroll = 2 {
        c[i] = a[i] * 3 + 1
    }
}

fn masked(c: ptr<u64>, a: ptr<u64>, k: u64, n: u64) {
    for i in 0..n {
        c[i] ^= (a[i] & k) | u64(8)
    }
}

fn wide(c: ptr<i64>, a: ptr<i64>, n: u64) {
    for i in 0..n {
        c[i] = a[i] * a[i]
    }
}

test "integer lanes" {
    var a: [u32; 19]
    var c: [u32; 19]
    for (var i: u64 = 0; i < 19; i += 1) {
        a[i] = u32(i)
    }
    add3(&c[0], &a[0], 19)
    assert(c[18] == 55)
    var x: [u64; 7]
    var y: [u64; 7]
    for (var i: u64 = 0; i < 7; i += 1) {
        x[i] = 7
        y[i] = 0
    }
    masked(&y[0], &x[0], 5, 7)
    assert(y[6] == 13)
    var p: [i64; 5]
    var q: [i64; 5]
    for (var i: u64 = 0; i < 5; i += 1) {
        p[i] = -3
    }
    wide(&q[0], &p[0], 5)
    assert(q[4] == 9)
}
