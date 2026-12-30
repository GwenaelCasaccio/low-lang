// A program assembled by bootstrap/elf.cl, linked by ld and run: calls, loops (short and long jumps),
// a match (a jump table in .rodata), globals in .data and .bss, a string, a write and an exit code.
import std.sys

global COUNT: u64 = 3
global SEEN: [u64; 16]

fn apply(op: u64, a: u64, b: u64) -> u64 {
    var r: u64 = 0
    match (op) {
        0 => {
            r = a + b
        }
        1 => {
            r = a - b
        }
        2 => {
            r = a * b
        }
        3 => {
            r = a << (b & 63)
        }
        else => {
            r = a ^ b
        }
    }
    return r
}

fn mix(n: u64) -> u64 {
    var h: u64 = 14695981039346656037
    for (var i: u64 = 0; i < n; i += 1) {
        h = (h ^ i) * 1099511628211
        SEEN[i & 15] += 1
    }
    return h
}

fn main() -> i32 {
    var acc: u64 = mix(1000)
    acc = apply(0, acc, 7)
    acc = apply(1, acc, 3)
    acc = apply(2, acc, COUNT)
    acc = apply(3, acc, 5)
    var msg: slice<u8> = "elfas\n"
    sys_write(1, &msg[0], msg.len)
    return i32((acc ^ SEEN[3]) & 63)
}
