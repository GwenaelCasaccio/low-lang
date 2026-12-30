// Scalar float builtins: select (vblendv, fcsel), fma (vfmadd231, fmadd), bitcast (vmovd, fmov).
fn sel(x: f32, y: f32) -> f32 {
    var c: f32 = select(x > 89.0, 89.0, x)
    c = select(c < y, y, c)
    return c
}

fn fm(x: f64, y: f64) -> f64 {
    var t: f64 = fma(x, 1.5, y)
    var u: f64 = fma(t, y, x)
    return u
}

fn bc(x: f32) -> f32 {
    var kb: i32 = bitcast(x)
    var sh: i32 = kb << 3
    var y: f32 = bitcast(sh)
    return y
}

fn isel(x: f32) -> i32 {
    var low: i32 = select(x < -100.0, 100, 0)
    return low
}

test "float builtins" {
    assert(sel(100.0, 1.0) == 89.0)
    assert(sel(3.0, 5.0) == 5.0)
    assert(fm(2.0, 1.0) == 6.0)
    assert(isel(-200.0) == 100)
    assert(isel(1.0) == 0)
}
