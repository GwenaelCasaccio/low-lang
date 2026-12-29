// Local arrays of f32 and f64: elements read and written at constant and variable indexes, the
// array passed whole as a slice or by its first element's address, compared in a test block.

fn total(xs: slice<f32>) -> f32 {
    var s: f32 = 0.0
    for x in xs {
        s = s + x
    }
    return s
}

fn first(p: ptr<f64>) -> f64 {
    return p[0] + p[1]
}

fn main() -> i32 {
    var a: [f32; 16]
    var d: [f64; 8]
    for (var i: u64 = 0; i < 16; i += 1) {
        a[i] = f32(i)
    }
    d[0] = 1.5
    d[1] = d[0] * 2.0
    var s: f32 = a[3] + a[5]
    for (var j: u64 = 0; j < 16; j += 1) {
        s = s + a[j]
    }
    if (a[2] < a[7]) {
        s = s + 1.0
    }
    return i32(s + total(a[..])) + i32(first(&d[0]))
}

test "local float arrays" {
    var a: [f32; 8]
    var b: [f32; 8]
    for (var i: u64 = 0; i < 8; i += 1) {
        a[i] = f32(i)
        b[i] = a[i] * 2.0
    }
    for (var j: u64 = 0; j < 8; j += 1) {
        assert(b[j] == a[j] + a[j])
    }
}
