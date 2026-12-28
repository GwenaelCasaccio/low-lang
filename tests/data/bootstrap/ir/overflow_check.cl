// overflow(check) { } and @overflow(check): each integer + - * of 32 or 64 bits jumps to a trap
// after the function's code when it overflows (x86: jo / jc, ud2; aarch64: b.vs / b.hs / b.lo,
// brk). Unsigned products: a bound tested before by a constant (ja), the upper half of a u32 by
// u32 (shr, jne), a u64 by u64 statement through mul (rdx:rax, jc), pulled out of an expression
// first. overflow(wrap) { } inside goes back to wrapping; x * 8 stays a shift only there.

fn h(x: u64) -> u64 {
    return x ^ 3
}

@overflow(check)
fn twice(x: i64) -> i64 {
    return x + x
}

fn mixed(a: u64, b: u32, n: i32) -> u64 {
    var s: u64 = a
    overflow(check) {
        s += a
        s = s * 5
        b = b * b
        n = n * n - 3
        overflow(wrap) {
            s = s * 8
        }
    }
    s = s * 8
    return s + u64(b) + u64(n)
}

@overflow(check)
fn products(a: u64, b: u64, c: u64) -> u64 {
    var p: u64 = a * b
    var q: u64 = p * c + 1
    a *= c
    return p + q + a
}

@overflow(check)
fn spilled(a: u64, b: i64) -> u64 {
    var acc: u64 = 1
    var k: i64 = b
    for (var i: u64 = 0; i < 4; i += 1) {
        acc = h(acc + a)
        k -= b
    }
    return acc + u64(k)
}

fn guarded(x: u32, y: u32) -> u64 {
    var r: u32 = x
    overflow(check) {
        if (x > y) {
            r += y
        }
    }
    return u64(r)
}
