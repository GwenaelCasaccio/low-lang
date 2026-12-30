// Parameters past the 6th integer arrive on the stack (System V): a narrow one (u8, i16, i32) is
// loaded as a qword after the prologue and extended to 64 bits like a register parameter; a
// narrow variable passed to a stack parameter is stored from its whole (already extended) register.
// x86-64 only: aarch64 does not take more than 8 integer arguments yet.

fn mix(a: u64, b: u64, c: u64, d: u64, e: u64, g: u64, h: u8, k: i16, m: i32) -> i64 {
    return i64(a + b + c + d + e + g + u64(h)) + i64(k) * i64(m)
}

fn wide(a: u64, b: u64, c: u64, d: u64, e: u64, g: u64, h: i64, k: u16) -> u64 {
    return a ^ b ^ c ^ d ^ e ^ g ^ u64(h) ^ u64(k)
}

fn calls(x: u8, y: i32, z: u16) -> u64 {
    var s: i64 = mix(1, 2, 3, 4, 5, 6, x, i16(z), y)
    var t: u64 = wide(1, 2, 3, 4, 5, 6, i64(y), z)
    return u64(s) + t
}

test "narrow stack parameters" {
    assert(mix(1, 2, 3, 4, 5, 6, 200, -3, 7) == 200 + 21 - 21)
    assert(calls(9, -2, 300) == u64(i64(30) + i64(300) * -2) + (1 ^ 2 ^ 3 ^ 4 ^ 5 ^ 6 ^ u64(i64(-2)) ^ 300))
}
