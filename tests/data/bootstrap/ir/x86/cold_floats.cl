// Floats and @cold calls. A cold call saves the floats it would overwrite: vmovups into a 32-byte
// slot of the frame, after the integers (exprs._cold_saves), xmm0..7 shown by their own name while
// lent. Without live ranges (a goto), when every call is cold: f makes no call for the allocator,
// and each cold block saves every variable in a register its call writes. After the `...` of
// printf, an expression goes as its source_type: an integer, or a double.

extern fn printf(fmt: ptr<u8>, ...) -> i32

fn scale(x: f64) -> f64 {
    return x * 2.0
}

fn bump(n: u64) -> u64 {
    return n + 1
}

fn live(a: f64, b: f64, n: u64) -> f64 {
    var x: f64 = a * b
    @cold
    if (n == 3) {
        x = scale(x)
        n = bump(n)
    }
    return x + a + b
}

fn dispatch(a: f64, b: f64, n: u64) -> f64 {
    var x: f64 = a + b
    var m: u64 = n & 3
    goto (m) [l1, l0, l2]
    return x
l0:
    @cold
    if (m == 0) {
        a = scale(b)
    }
    return a * x
l1:
    x = x * 0.5
    @cold
    if (x > 2.0) {
        n = bump(n)
    }
    return x + b
l2:
    return b
}

fn show(n: u64, x: f64) {
    printf("%lu %lu %g %u\n", n >> 3, n + 7, x * 0.5, u32(n))
}
