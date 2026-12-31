// The variable receiving a call's result lends its register to the arguments only if no argument
// reads that register: the stack arguments count too. Here d15 ends at the call in the register of
// p0, and the 7th and 8th arguments (on the stack) read it, so it is not lent (#898).
global t_i8: [i8; 8] = [3, -127, 127, 14, -128, -128, 3, 0]
global t_u16: [u16; 8] = [7, 65534, 8, 65535, 0, 15, 52981, 5280]
global t_u64: [u64; 8] = [4791657987808362763, 4, 14, 14801373151560381456, 13027211095063193821, 14777068783505508963, 0, 2]

fn f1(p0: u8, p1: u64, p2: i8, p3: u16, p4: u16, p5: i8, p6: i32, p7: i16) -> u32 {
    return u32(p0) + u32(p6) + u32(p7)
}

fn f3(p0: u16, p1: u64) -> u8 {
    var c14: u8 = 0
    var v9: u32 = max(u32((u32(i16(p0)) * min(u32(p0), u32(p1)))), 13)
    if (u16(u8((u8(p1) - u8(v9)))) <= t_u16[(p1 & 7)]) {
    }
    while (c14 < 0) {
        var d15: u16 = (u16(v9) | 1)
        if (i8((i8(d15) + t_i8[(p1 & 7)])) >= 72) {
            p0 = u16(f1(u8(i8(p1)), t_u64[3], max(t_i8[1], i8(p1)), u16(i16(p0)), u16(p1), i8(p1), (i32(d15) + i32(v9)), (i16(d15) + i16(d15))))
        }
    }
    var b16: bool = i16(i32(v9)) >= 9
    var mix: u64 = 0
    return u8(mix)
}
