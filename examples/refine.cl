// Refinements (#104): facts on integers and lengths, proven at compile time, erased.
//
// `a: slice<f32, n>`: the length of a is n. Two slices of length n are equal by their types:
// zip needs no test before its loop, under bounds(check) too, and the pointer passes alone.
// `i: { i < a.len }`: each call proves it, from what is known where it is (a test around it,
// an `if` above that returns, a loop's test, the caller's own refinements). Unproven: an
// error, or under bounds(check) a test before the call. Inside, `a[i]` needs no check.
//
// In a while loop (#676), its test holds until the body first writes one of its variables, and
// `i += 1` after `i < n` leaves `i <= n`. Under bounds(check), the test of an obligation whose
// sides the loop never writes goes before the loop, run only if the loop is: none per turn.

@bounds(check)
@data(n = 1024)
fn dot(n: u64, a: slice<f32, n>, b: slice<f32, n>) -> f32 {
    var s: f32
    @expect(checks_per_iter == 0)
    s = sum((x, y) in zip(a, b)) x * y
    return s
}

@bounds(check)
fn get(a: slice<f32>, i: { i < a.len }) -> f32 {
    return a[i]
}

// a window of four elements: i + 3 < a.len, proven for both reads
@bounds(check)
fn ends(a: slice<u64>, i: { i + 4 <= a.len }) -> u64 {
    return a[i] + a[i + 3]
}

// the lengths tested once: dot's obligation (y.len == x.len) is proven by the test
fn guarded(x: slice<f32>, y: slice<f32>) -> f32 {
    if (x.len != y.len) {
        return 0.0
    }
    return dot(x.len, x, y)
}

// k < x.len: the loop's test
@data(x.len = 1024)
fn walk(x: slice<f32>) -> f32 {
    var t: f32 = 0.0
    @expect(checks_per_iter == 0)
    for (var k: u64 = 0; k < x.len; k += 1) {
        t += get(x, k)
    }
    return t
}

// i < x.len: the while's test, true until i += 1 writes i
fn total(x: slice<f32>) -> f32 {
    var t: f32 = 0.0
    var i: u64 = 0
    while (i < x.len) {
        t += get(x, i)
        i += 1
    }
    return t
}

// k < x.len, nothing proves it: tested once before the loop, not on each turn
@bounds(check)
@data(x.len = 1024, k = 3, n = 1000)
fn repeat(x: slice<f32>, k: u64, n: u64) -> f32 {
    var t: f32 = 0.0
    var i: u64 = 0
    @expect(checks_per_iter == 0)
    while (i < n) {
        t += get(x, k)
        i += 1
    }
    return t
}

// k + 4 <= x.len from k < m, m + 4 <= x.len: two facts, one obligation
fn windows(x: slice<u64>, m: { m + 4 <= x.len }) -> u64 {
    var t: u64 = 0
    for (var k: u64 = 0; k < m; k += 1) {
        t += ends(x, k)
    }
    return t
}

// nothing proves them: bounds(check) tests both before the call
@bounds(check)
fn checked(x: slice<f32>, y: slice<f32>, k: u64) -> f32 {
    return dot(x.len, x, y) + get(y, k)
}

test "les obligations prouvées, puis testées" {
    var a: [f32; 8]
    var b: [f32; 8]
    var w: [u64; 8]
    for (var i: u64 = 0; i < 8; i += 1) {
        a[i] = f32(i + 1)
        b[i] = 1.0
        w[i] = i
    }
    assert(u64(guarded(a[..], b[..])) == 36)
    assert(u64(guarded(a[..], b[..4])) == 0)
    assert(u64(walk(a[..])) == 36)
    assert(windows(w[..], 4) == 24)  // (0+3) + (1+4) + (2+5) + (3+6)
    assert(u64(checked(a[..], b[..], 7)) == 37)
    assert(u64(total(a[..])) == 36)
    assert(u64(repeat(a[..], 2, 5)) == 15)
    assert(u64(repeat(a[..], 8, 0)) == 0)  // the loop does not run: neither does its test
}
