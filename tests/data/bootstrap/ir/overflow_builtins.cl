// r, o = add_overflow(a, b), sub_overflow, mul_overflow: the result wrapped, and whether it
// overflowed. x86: seto / setc (o zeroed first when free), an unsigned product through mul
// (rdx:rax), 8 and 16 bits computed exact and compared; aarch64: adds / subs + cset, smulh /
// umulh, smull / umull. A bool read once by an if takes the flags (add ; jae).

fn h(x: u64) -> u64 {
    return x + 1
}

fn checked_add(x: u64, n: u64) -> u64 {
    var (y: u64, o: bool) = add_overflow(x, n)
    if (o) {
        return 0
    }
    return y
}

fn signed_product(x: i64, n: i64) -> u64 {
    var (y: i64, o: bool) = mul_overflow(x, n)
    var k: u64 = u64(o)
    return k + u64(y)
}

fn unsigned_product(x: u64, n: u64) -> u64 {
    var (y: u64, o: bool) = mul_overflow(x, n)
    return y ^ u64(o)
}

fn narrow(a: u8, b: u8, c: i16, d: i16) -> u64 {
    var (s: u8, so: bool) = add_overflow(a, b)
    var (t: i16, to: bool) = sub_overflow(c, d)
    var (m: u8, mo: bool) = mul_overflow(a, 3)
    return u64(s) + u64(so) + u64(t) + u64(to) + u64(m) + u64(mo)
}

fn words(a: u32, b: i32) -> u64 {
    var (s: u32, so: bool) = sub_overflow(a, 7)
    var (t: i32, to: bool) = add_overflow(b, b)
    var (m: u32, mo: bool) = mul_overflow(a, a)
    var (q: i32, qo: bool) = mul_overflow(b, 5)
    return u64(s) + u64(so) + u64(t) + u64(to) + u64(m) + u64(mo) + u64(q) + u64(qo)
}

fn across_a_call(x: u64, n: u64) -> u64 {
    var y: u64
    var o: bool
    y, o = sub_overflow(x, n)
    var acc: u64 = h(y)
    if (!o) {
        acc += u64(y)
    }
    return acc + u64(o)
}
