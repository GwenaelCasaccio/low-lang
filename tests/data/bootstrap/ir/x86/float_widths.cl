// f32 <-> f64 conversions (x86-64, exprs.convert_float): the value goes into the destination as
// its own type (vmovaps / vmovapd / vmovss from memory), then vcvtss2sd / vcvtsd2ss in place.
// Seven parameters copied at the entry (integers and floats: more than six entry moves).

fn w1(x: f32) -> f64 {
    var y: f64 = f64(x)
    return y
}

fn w2(x: f64, z: f32) -> f32 {
    var y: f32 = f32(x) + z
    return y
}

fn w3(p: ptr<f32>, i: u64) -> f64 {
    var y: f64 = f64(p[i]) * 2.0
    return y
}

extern fn ex(a: f32) -> f32

fn many(p: ptr<f32>, n: u64, i: u64, x: f32, y: f32, z: f64, q: ptr<f64>) -> f32 {
    var s: f32 = ex(2.0)
    s = s + y * f32(z) + f32(q[i]) + p[i] + f32(n) + x
    return s
}
