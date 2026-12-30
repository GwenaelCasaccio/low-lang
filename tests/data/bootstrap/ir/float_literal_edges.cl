// Float literals at both ends of the normal range: the smallest normal and the largest finite f64,
// and a 16-digit literal whose shorter neighbour falls between two f64s.
fn edges(x: f64) -> f64 {
    var a: f64 = x * 2.2250738585072014e-308
    var b: f64 = x * 1.7976931348623157e308
    var c: f64 = x * 9.332636185032189e-302
    return a + b + c
}
