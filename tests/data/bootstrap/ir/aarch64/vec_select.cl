// select of float vectors: the mask of fcmgt / fcmeq, then bit; a constant
// side of the comparison and a constant value each held in a vector variable.
fn clamp(a: ptr<f32>, b: ptr<f64>) {
    unsafe {
        var v: f32x4 = a[0]
        var c: f32x4 = select(v > 20.0, 20.0, v)
        c = select(c < v, v, c)
        a[0] = c
        var w: f64x2 = b[0]
        var z: f64x2 = select(w == 0.0, w, w * 2.0)
        b[0] = z
    }
}
