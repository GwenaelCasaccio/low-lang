// Globals in each section: .rodata, .data, .bss, floats, a string, a struct, alignment.
struct Pair {
    a: u64
    b: u32
}

const TABLE: [u16; 4] = [1, 2, 65535, 0]
const MSG = "say \"@object\"\tthen\n"
const HALF: f64 = 0.5
global hits: u64 = 0
global weights: [f32; 3] = [1.5, -2.0, 0.0]
global seed: [i32; 2] = [-7, 3]
global zeros: [f64; 2] = [0.0, -0.0]
global big: [u8; 40]
global pair: [Pair; 2]
global lined: [u64; 2] align 64

fn touch(x: u64) -> u64 {
    hits = hits + x
    var q: ptr<Pair> = &pair
    q[0].a = x
    var t: ptr<u16> = &TABLE
    var m: ptr<u8> = &MSG
    return u64(t[2]) + u64(m[1])
}
