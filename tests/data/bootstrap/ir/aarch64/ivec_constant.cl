// A constant in every lane of an integer vector: in a general register, then dup (.4s from w,
// .2d from x); fcmgt / fcmeq masks of floats and popcount of a mask (addv / addp).
fn f(a: ptr<i32>, b: ptr<i64>) {
    unsafe {
        var v: i32x4 = a[0]
        var w: i32x4 = v & 2147483647
        var x: i32x4 = w + 7
        a[0] = x
        var q: i64x2 = b[0]
        var r: i64x2 = q + 7
        b[0] = r
    }
}

fn g(a: ptr<f32>, d: ptr<f64>) -> u64 {
    var n: u64 = 0
    unsafe {
        var v: f32x4 = a[0]
        var big: f32x4 = v > 87.0
        var small: f32x4 = v <= -3.5
        var nan: f32x4 = v != v
        var odd: f32x4 = big | nan
        var any: f32x4 = odd | small
        n = popcount(any)
        var e: f64x2 = d[0]
        var lo: f64x2 = e < 1.0
        n += popcount(lo)
    }
    return n
}
