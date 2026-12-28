// After the `...` of printf, a float literal is an f64 and f64(x) converts an f32 (vcvtss2sd): both
// go in the next xmm, and al counts them (exprs._variadic_params).

extern fn printf(fmt: ptr<u8>, ...) -> i32

fn show(x: f32, n: u64, d: f64) {
    printf("%f %d %f %f\n", f64(x), n, 0.125, d)
    printf("%f\n", 2.5)
}

fn halves(x: f32) {
    var y: f32 = x * 0.5
    printf("%.1f %.2f %.3f\n", f64(y), f64(x), 1.0e3)
}
