// select of float vectors: the mask of vcmpps / vcmppd, then vblendvps / vblendvpd; a constant
// side of the comparison and a constant value each held in a vector variable.
fn clamp(a: ptr<f32>, b: ptr<f64>) {
    unsafe {
        var v: f32x8 = a[0]
        var c: f32x8 = select(v > 20.0, 20.0, v)
        c = select(c < v, v, c)
        a[0] = c
        var w: f64x4 = b[0]
        var z: f64x4 = select(w == 0.0, w, w * 2.0)
        b[0] = z
    }
}
