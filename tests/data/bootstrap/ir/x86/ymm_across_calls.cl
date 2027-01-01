// Vectors live across a call (#919): an xmm value survives the vzeroupper of a callee that uses the
// ymm registers; a 256-bit vector survives a callee that does not use them. (A 256-bit vector
// across a vzeroupper is spilled by Python: ir.cl refuses it, test_bootstrap_ir.)
fn double(p: ptr<f32>) {
    var v: f32x8 = p[0]
    p[0] = v + v
}
fn half(p: ptr<f32>) {
    var v: f32x4 = p[0]
    p[0] = v + v
}
fn narrow(p: ptr<f32>, q: ptr<f32>) -> f32 {
    var acc: f32x4 = q[0]
    double(p)
    acc = acc + q[0]
    return hsum(acc)
}
fn wide(p: ptr<f32>, q: ptr<f32>) -> f32 {
    var acc: f32x8 = q[0]
    half(p)
    acc = acc + q[0]
    return hsum(acc)
}
