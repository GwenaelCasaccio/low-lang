fn dot(a: ptr<f64>, b: ptr<f64>, n: u64) -> f64 {
    var s: f64 = 0.0
    for (var i: u64 = 0; i < n; i += 1) {
        s = s + a[i] * b[i]
    }
    return s
}

fn scale(p: ptr<f32>, n: u64, k: f32) {
    var lo: f32 = 0.5
    for (var i: u64 = 0; i < n; i += 1) {
        var v: f32 = p[i] * k + f32(i) / 4.0
        if (v < lo) {
            v = lo
        }
        if (v != v) {
            v = 0.0
        }
        p[i] = v
    }
}

fn mean(x: f64, y: f64, w: u64) -> f64 {
    var t: f64 = (x - y) / f64(w)
    while (t > 100.0) {
        t = t / 2.0
    }
    if (t == 1.5) {
        return x
    }
    return y + t * 0.5
}
