// Calls in functions with floats (x86-64): float and mixed arguments (integers and floats
// counted apart, System V), the result from xmm0, a float live across a call to a function that
// does not write its register, a cycle of float arguments through a temporary, return f(x).

fn sq(x: f64) -> f64 {
    return x * x
}

fn sqf(x: f32) -> f32 {
    return x * x
}

fn add3(a: f64, n: u64, b: f64, m: u64, c: f64) -> f64 {
    return a + b + c
}

fn twice(x: f64) -> f64 {
    var y: f64 = sq(x)
    var z: f64 = sq(y)
    return z
}

fn keep(x: f64, k: f64) -> f64 {
    var y: f64 = sq(x)
    y = y + k
    return y
}

fn across(n: u64) -> f64 {
    var s: f64 = f64(n)
    var t: f64 = sq(s)
    var u: f64 = s + t
    return u
}

fn expr(x: f64) -> f64 {
    var y: f64 = sq(x * 2.0)
    return y
}

fn idx(a: ptr<f32>, i: u64) -> f32 {
    var y: f32 = sqf(a[i])
    return y
}

fn conv(n: u64) -> f32 {
    var y: f32 = sqf(f32(n))
    return y
}

fn mixed(n: u64, m: u64) -> f64 {
    var x: f64 = f64(n)
    var y: f64 = f64(m)
    var r: f64 = add3(y, n, x, m, y)
    return r
}

fn swap(x: f64, y: f64) -> f64 {
    var r: f64 = add3(y, 1, x, 2, x)
    return r
}

fn ret_call(x: f64) -> f64 {
    return sq(x)
}

fn stmt(x: f64) -> u64 {
    sq(x)
    return 1
}

fn intcaller(n: u64) -> u64 {
    var x: f64 = f64(n)
    var y: f64 = sq(x)
    return n
}

fn loop(a: ptr<f64>, n: u64) -> f64 {
    var s: f64 = 0
    var i: u64 = 0
    while (i < n) {
        var y: f64 = sq(a[i])
        s = s + y
        i += 1
    }
    return s
}
