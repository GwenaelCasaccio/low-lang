// Floats across calls (x86-64): a float parameter that a call would overwrite is copied out
// of its xmm register at the entry (into another one, or into its slot); floats live across a
// call to an unknown function go to memory (16-byte slots), read in place as the last operand,
// stored after each write; a comparison loads its first side, reads the second in place.

extern fn ex(a: f64) -> f64
extern fn exf(a: f32) -> f32

fn spa(x: f64, n: u64) -> f64 {
    var y: f64 = ex(2.0)
    return x + y
}

fn spb(n: u64) -> f64 {
    var s: f64 = f64(n)
    var y: f64 = ex(s)
    var z: f64 = ex(y)
    return s + y + z
}

fn spf(x: f32, n: u64) -> f32 {
    var y: f32 = exf(x)
    var z: f32 = y * x
    if (z > x) {
        z = z - x
    }
    return z + y
}

fn sploop(p: ptr<f64>, n: u64) -> f64 {
    var s: f64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var y: f64 = ex(p[i])
        s += y
        p[i] = s
    }
    return s
}

fn spc(x: f64, y: f64, n: u64) -> f64 {
    var r: f64 = ex(y)
    if (x > r) {
        r = x
    }
    if (r < y) {
        r = y
    }
    return r
}

fn spd(x: f32, n: u64) -> f32 {
    var a: f32 = exf(x)
    var b: f32 = exf(a)
    a += b * x
    return a
}

fn h0(a: f64, b: f64) -> f64 {
    return a * b + a
}

fn em(x: f64, n: u64) -> f64 {
    var y: f64 = h0(1.0, 2.0)
    return x + y
}
