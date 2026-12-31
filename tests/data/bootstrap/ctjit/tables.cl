// Tables filled at compile time by @comptime functions, the subset of the bootstrap interpreter:
// loops, break and continue, recursion, narrow and signed results, signed comparisons, && and ||.
const K = 7

@comptime
fn crc(i: u64) -> u64 {
    var c: u64 = i
    for (var k: u64 = 0; k < 8; k += 1) {
        if ((c & 1) != 0) {
            c = (c >> 1) ^ 0xEDB88320
        } else {
            c = c >> 1
        }
    }
    return c
}

@comptime
fn fib(n: u64) -> u64 {
    if (n < 2) {
        return n
    }
    return fib(n - 1) + fib(n - 2)
}

@comptime
fn collatz(n: u64) -> u64 {
    var x: u64 = n + 1
    var steps: u64 = 0
    while (x != 1) {
        if (x % 2 == 0) {
            x = x / 2
        } else {
            x = 3 * x + 1
        }
        steps += 1
    }
    return steps
}

@comptime
fn loops(n: u64) -> u64 {
    var s: u64 = 0
    var j: u64 = 0
    while (1) {
        j += 1
        if (j > n) {
            break
        }
        if (j % 3 == 0) {
            continue
        }
        for (var q: u64 = 0; q < j; q += 1) {
            if (q == 5) {
                break
            }
            if (q % 2 == 1) {
                continue
            }
            s += q * j
        }
    }
    return s
}

@comptime
fn narrow(n: u64) -> i8 {
    return i8(n * 37)
}

@comptime
fn small(n: u64) -> u16 {
    return u16(n * 40503)
}

@comptime
fn ops(a: u64, b: u64) -> u64 {
    var r: u64 = (a << (b & 7)) ^ (a >> 3)
    r += a * b - (b | 9) + (a & 0xFF)
    r ^= a / (b + 1) + a % (b + 3)
    if (a <= b && !(a == b) || a >= 100 && a != 7) {
        r -= 1
    }
    if (i64(a) < i64(50)) {
        r += 2
    }
    return r + K
}

@comptime
fn odd(n: u64) -> bool {
    return n % 2 == 1 || n > 1000 && n < 2000
}

const CRC: [u32; 256] = |i| crc(i)
const FIB: [u64; 20] = |i| fib(i)
const COLLATZ: [u16; 64] = |i| collatz(i)
const LOOPS: [u64; 30] = |i| loops(i)
const NARROW: [i8; 16] = |i| narrow(i)
const SMALL: [u16; 16] = |i| small(i)
const OPS: [u64; 128] = |i| ops(i, i % 11)
const DIRECT: [u64; 10] = |i| i * i + K
const ODD: [u8; 12] = |i| u8(odd(i))

fn main() -> i32 {
    return i32(CRC[3] + FIB[10] + u64(COLLATZ[6]) + LOOPS[29] + u64(SMALL[3]) + OPS[5] + DIRECT[2])
}
