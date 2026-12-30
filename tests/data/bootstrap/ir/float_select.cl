// select(c, x, y) on a float comparison: the comparison in a bool (setcc reads NaN), then b != 0.
fn below(a: ptr<f64>, n: u64, key: f64) -> u64 {
    var at: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var x: f64 = a[i]
        at = select(x < key, i, at)
    }
    return at
}

fn clamp_count(x: f32, n: u64) -> u64 {
    var k: u64 = select(x >= 1.5, n, 0)
    var j: u64 = select(x == 0.0, 1, 2)
    return k + j
}

fn pick(x: f32, y: f32, a: i64, b: i64) -> i64 {
    return select(x < y, a, b)
}

test "float select" {
    var a: [f64; 4]
    a[0] = 1.0
    a[1] = 5.0
    a[2] = 2.0
    a[3] = 9.0
    assert(below(&a[0], 4, 3.0) == 2)
    assert(clamp_count(2.0, 7) == 9)
    assert(clamp_count(0.0, 7) == 1)
    assert(pick(1.0, 2.0, 3, 4) == 3)
}
