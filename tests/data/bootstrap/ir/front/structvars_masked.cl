// masked(a[i + v.a], m) dans une fonction qui tient une struct par valeur (#1017) : structvars récrit
// son lieu (v[0].a), fields.promote le parcourt ; le masque est un nom, pas un nœud

struct S {
    a: u64
    b: u64
}

fn tail(a: ptr<f64>, n: u64, m: i64x4) -> f64 {
    var v: S
    v.a = 1
    v.b = 2
    var z: f64 = 0.0
    var t: f64x4 = splat(z)
    for (var i: u64 = 0; i < n; i += 4) {
        var x: f64x4 = masked(a[i + v.a], m)
        t = t + x
    }
    return hsum(t)
}

fn main() -> u64 {
    return 0
}
