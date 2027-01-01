// A signed division by a constant short of registers (second attempt, held = 4): exprs.divide
// gives its temporary back in a `finally`, so the next statement (b32 spilled, set from a
// comparison) still finds one; keeping it taken made that line hungry too and changed the
// allocation of the third attempt (#933).
global t_u16: [u16; 8] = [21712, 17844, 0, 18, 24745, 0, 3, 0]

fn f1(p0: u8, p1: u8, p2: i16, p3: u8, p4: u32, p5: u8, p6: i64) -> i64 {
    var c16: i32 = 0
    var c18: i64 = 0
    var c23: i64 = 0
    var c27: i64 = 0
    var c31: u64 = 0
    var a0: [u16; 8]
    while (c16 < 0) {
        var b17: bool = (p1 - u64(p6)) > 13
        while (c18 < 4) {
            a0[4] -= u16(u64(p5))
        }
    }
    var v20: u64 = max(u64((i32(p4) ^ i32(p4))), max((u64(p1) << 19), u64(p6)))
    var d22: i64 = ((p6 & 15) - 20)
    while (c23 < 4) {
        if (min((u16(p0) ^ u16(p3)), u16((u16(p0) - t_u16[(v20 & 7)]))) == max(a0[1], u16(p5))) {
            var q26: i64 = (d22 / 7)
        }
    }
    while (c27 < 1) {
    }
    c31 = 0
    while (c31 < 1) {
        var b32: bool = v20 != (u64(p1) + v20)
    }
    var mix: u64 = 0
    mix = mix * 31 + u64(d22)
    mix = mix * 31 + u64(p4)
    mix = mix * 31 + u64(p5)
    mix = mix * 31 + u64(p6)
    mix = mix * 31 + u64(p3)
    mix = mix * 31 + u64(p0)
    return i64(mix)
}
