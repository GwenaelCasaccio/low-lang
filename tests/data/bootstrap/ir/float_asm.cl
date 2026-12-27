// Written instructions on float variables, inlined: vmovq / vmovd (x86-64) and fmov (aarch64)
// between a general register and a vector one, 64 and 32 bits; a signed 32-bit result is
// extended again on aarch64 (sxtw).

@inline
fn of_bits(x: u64) -> f64 for x86_64 {
    var y: f64
    vmovq y, x
    return y
}

@inline
fn of_bits(x: u64) -> f64 for aarch64 {
    var y: f64
    fmov y, x
    return y
}

@inline
fn to_bits(x: f64) -> u64 for x86_64 {
    var y: u64
    vmovq y, x
    return y
}

@inline
fn to_bits(x: f64) -> u64 for aarch64 {
    var y: u64
    fmov y, x
    return y
}


@inline
fn bits32(x: f32) -> i32 for x86_64 {
    var y: i32
    vmovd y, x
    return y
}

@inline
fn bits32(x: f32) -> i32 for aarch64 {
    var y: i32
    fmov y, x
    return y
}

@inline
fn of32(x: u32) -> f32 for x86_64 {
    var y: f32
    vmovd y, x
    return y
}

@inline
fn of32(x: u32) -> f32 for aarch64 {
    var y: f32
    fmov y, x
    return y
}

fn half(b: u64) -> u64 {
    var v: f64 = of_bits(b)
    v = v * 0.5
    return to_bits(v)
}

fn neg(v: f64) -> f64 {
    var b: u64 = to_bits(v) ^ 0x8000000000000000
    return of_bits(b)
}

fn flip(v: f32, n: u64) -> i64 {
    var s: f32 = v
    var last: i32 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        last = bits32(s)
        var b: u32 = u32(last) ^ 0x80000000
        s = of32(b) * 2.0
    }
    return i64(last)
}
