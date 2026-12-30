// The data sections of the x86-64 assembler (codegen.data_sections): integer constants substituted
// (no symbol), const arrays and strings in .rodata (the escapes of _quoted: \\ \" \n \t), globals
// with a value in .data, zeros in .bss; u64 values past 2^63 written unsigned, negative ones signed,
// a f64 given as an integer written as repr(float(v)), a float literal pool (.LCk, local) after the
// globals; alignment: align N, 32 from 32 bytes on, else the element size.

const N = 4
const TABLE: [u64; 4] = [18446744073709551615, 9223372036854775808, 7, 0]
const SIGNED: [i32; 3] = [-1, -2147483648, 5]
const MSG = "a \"quoted\" \\ line\n\tend"
const HALF: f64 = 0.5
global WEIGHT: f64 = 3
global ZERO: f64 = 0.0
global HITS: u64 = 0
global START: i64 = -12
global BUF: [u8; 64]
global WIDE: [u64; 8] align 64
global SMALL: [u16; 3] = [1, 2, 65535]

fn pick(i: u64) -> u64 {
    return TABLE[i & 3] + u64(SIGNED[i % 3]) + N
}

fn weigh(x: f64) -> f64 {
    HITS += 1
    BUF[HITS & 63] = MSG[0]
    WIDE[0] = u64(START) + u64(SMALL[1])
    return x * WEIGHT * 1.75 + ZERO
}
