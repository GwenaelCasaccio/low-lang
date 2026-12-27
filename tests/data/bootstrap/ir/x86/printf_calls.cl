// Variadic externs (x86-64): printf, the arguments after ... typed by themselves (a constant is an
// i64, a variable its type), integers and floats counted apart, al = the number of xmm registers
// (xor eax, eax when none). The fixed parameters are what a call writes (arg_locations of params).

extern fn printf(fmt: ptr<u8>, ...) -> i32

const FMT = "%lu %f\n"
const FMT2 = "%lu\n"

fn one(n: u64) -> u64 {
    printf(FMT2, n)
    return n
}

fn two(n: u64) -> i32 {
    var x: f64 = f64(n)
    var r: i32 = printf(FMT, n, x)
    return r
}

fn three(n: u64, x: f64, y: f64) {
    printf(FMT, n, x, y, 5)
}

fn keepx(n: u64) -> f64 {
    var x: f64 = f64(n)
    printf(FMT2, n)
    return x
}
