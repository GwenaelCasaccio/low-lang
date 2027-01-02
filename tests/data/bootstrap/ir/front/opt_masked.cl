// masked(a[i], on) dans une portée @opt (#1006) : inline, licm, cse, strength_reduce, lftr, fuse,
// fission, if_convert ; l'indice d'un masked calculé avant (conditions._Hoister), raw= de sa lecture.
// L'abaissement d'ir.cl refuse encore masked : comparé en --front seulement.

fn pure2(x: u64) -> u64 {
    return x * 2
}

fn add1(v: f64x4) -> f64x4 {
    return v + 1.0
}

fn load(a: ptr<f64>, i: u64, on: i64x4) -> f64x4 {
    var t: f64x4 = masked(a[i + 1], on)
    return t + t
}

@opt(inline(add1))
fn tail(a: ptr<f64>, i: u64, m: i64x4) -> f64 {
    var x: f64x4 = masked(a[i], m)
    var y: f64x4 = add1(x)
    return hsum(y)
}

@opt(inline(load))
fn tail2(a: ptr<f64>, i: u64, m: i64x4) -> f64 {
    var y: f64x4 = load(a, i, m)
    return hsum(y)
}

@opt(try(inline(load, add1)))
fn tail3(a: ptr<f64>, n: u64, m: i64x4) -> f64 {
    var z: f64 = 0.0
    var t: f64x4 = splat(z)
    for (var i: u64 = 0; i < n; i += 4) {
        t = t + add1(load(a, i, m))
    }
    return hsum(t)
}

@inline
fn loadi(a: ptr<f64>, i: u64, on: i64x4) -> f64x4 {
    return masked(a[i], on)
}

fn tail4(a: ptr<f64>, i: u64, m: i64x4) -> f64 {
    var y: f64x4 = loadi(a, i, m)
    return hsum(y)
}

@opt(licm)
fn l1(a: ptr<f64>, n: u64, k: u64, m: i64x4) -> f64 {
    var z: f64 = 0.0
    var t: f64x4 = splat(z)
    for (var i: u64 = 0; i < n; i += 4) {
        var x: f64x4 = masked(a[i + k * 2], m)
        var y: f64x4 = masked(a[pure2(k) + i], m)
        t = t + x + y
        a[k * 3] = 1.0
    }
    return hsum(t)
}

@opt(cse)
fn c1(a: ptr<f64>, n: u64, k: u64, m: i64x4) -> f64 {
    var z: f64 = 0.0
    var t: f64x4 = splat(z)
    var i: u64 = k * 4 + n
    var x: f64x4 = masked(a[k * 4 + n], m)
    var w: u64 = k * 4 + n
    t = t + x
    return hsum(t) + f64(w + i)
}

@opt(try(strength_reduce), try(lftr))
fn s1(a: ptr<f64>, n: u64, k: u64, m: i64x4) -> f64 {
    var z: f64 = 0.0
    var t: f64x4 = splat(z)
    var c: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var x: f64x4 = masked(a[i * k], m)
        t = t + x
        c = c + i * k
    }
    return hsum(t) + f64(c)
}

@opt(try(strength_reduce), try(lftr))
fn s2(a: ptr<f64>, n: u64, k: u64, m: i64x4) -> f64 {
    var z: f64 = 0.0
    var t: f64x4 = splat(z)
    for (var i: u64 = 0; i < n; i += 1) {
        var x: f64x4 = masked(a[i * k], m)
        t = t + x
    }
    return hsum(t)
}

@opt(try(fuse))
fn f1(a: ptr<f64>, b: ptr<f64>, n: u64, m: i64x4) -> f64 {
    var z: f64 = 0.0
    var t: f64x4 = splat(z)
    for (var i: u64 = 0; i < n; i += 1) {
        b[i] = a[i] + 1.0
    }
    for (var j: u64 = 0; j < n; j += 1) {
        t = t + masked(a[j], m)
    }
    return hsum(t)
}

@opt(try(fission))
fn f2(a: ptr<f64>, b: ptr<f64>, n: u64, m: i64x4) -> f64 {
    var z: f64 = 0.0
    var t: f64x4 = splat(z)
    for (var i: u64 = 0; i < n; i += 1) {
        b[i] = a[i] + 1.0
        t = t + masked(a[i], m)
    }
    return hsum(t)
}

@opt(if_convert)
fn i1(a: ptr<f64>, n: u64, m: i64x4) -> f64 {
    var z: f64 = 0.0
    var t: f64x4 = splat(z)
    var c: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        if (i > 3) {
            c = c + 1
        }
        t = t + masked(a[i], m)
    }
    return hsum(t) + f64(c)
}

fn hz1(a: ptr<f64>, k: u64, i: u64, m: i64x4) -> f64 {
    var y: f64x4 = masked(a[pure2(k) + i], m)
    return hsum(y)
}

fn hz2(a: ptr<f64>, k: u64, i: u64, m: i64x4) -> f64 {
    var ix: u64 = i * k
    var y: f64x4 = masked(a[ix], m)
    return hsum(y)
}
