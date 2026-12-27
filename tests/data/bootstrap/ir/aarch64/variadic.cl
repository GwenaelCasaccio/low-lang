// A variadic extern on aarch64 (printf): an ordinary call under the Linux AAPCS64, integers in
// x0... and floats in v0... counted apart, no register count as x86-64 puts in al.

extern fn printf(fmt: ptr<u8>, ...) -> i32

global FMT: [u8; 8] = "%d %f\n"

fn show(n: u64, x: f64, y: f64) {
    printf(&FMT[0], n, x)
    printf(&FMT[0], y, n, x + y)
    printf(&FMT[0])
}
