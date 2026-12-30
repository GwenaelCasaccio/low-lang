// An element read in a vector division is hoisted into a temporary of the vector's type (its lanes
// from b[0] on), not of the element's (#829).
fn f2(b: ptr<f32>, c: ptr<f32>) -> f32 {
    var acc: f32x4 = c[0]
    var v0: f32x4 = acc / b[0] - acc
    return hmin(v0)
}
