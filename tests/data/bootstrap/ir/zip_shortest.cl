// zip_shortest over slice parameters: the smallest length once before the loop, it<line>.n =
// min(c.len, a.len), without a branch. Element by element (vectorized), then a scalar loop with
// a branch per element, then three slices.

fn shortest(c: slice<u64>, a: slice<u64>) {
    for (&o, x) in zip_shortest(c, a) {
        o = x * 2 + 1
    }
}

fn clipped(c: slice<u64>, a: slice<u64>) {
    for (&o, x) in zip_shortest(c, a) {
        if (x > 3) {
            o = x
        }
    }
}

fn three(c: slice<f32>, a: slice<f32>, b: slice<f32>) {
    for (&o, x, y) in zip_shortest(c, a, b) {
        o = x * y
    }
}
