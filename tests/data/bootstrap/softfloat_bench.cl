// Banc du f64 logiciel de bootstrap/ir.cl (fields.promote) : le test y colle le module (entre
// "// --- un f64 logiciel" et "// sum() de Python"), puis compare chaque ligne aux flottants de
// Python : op a b résultat a<b, en hexadécimal ; 0x7FF8DEAD00000000 : infini, NaN ou division par zéro.
import std.io
import std.sys

global OVER: u64 = 0

fn sf_overflow() -> u64 {
    OVER = 1
    return 0x7FF8DEAD00000000
}

// MODULE

fn hex(buf: ptr<u8>, at: u64, v: u64) -> u64 {
    var digits: slice<u8> = "0123456789abcdef"
    for (var k: u64 = 0; k < 16; k += 1) {
        buf[at + k] = digits[(v >> (60 - 4 * k)) & 15]
    }
    buf[at + 16] = ' '
    return at + 17
}

// une valeur au hasard : des bits quelconques, ou un exposant proche de 1.0, ou un sous-normal,
// ou un petit entier
fn pick(s: ptr<u64>) -> u64 {
    var x: u64 = s[0]
    x = x ^ (x << 13)
    x = x ^ (x >> 7)
    x = x ^ (x << 17)
    s[0] = x
    var kind: u64 = (x >> 60) & 7
    var r: u64 = x * 0x9E3779B97F4A7C15
    if (kind == 0) {
        return r & 0x800FFFFFFFFFFFFF          // sous-normal
    }
    if (kind == 1) {
        return sf_from_u64(r & 1023)
    }
    if (kind <= 4) {
        var e: u64 = 1023 - 40 + ((r >> 52) % 80)
        return (r & 0x800FFFFFFFFFFFFF) | (e << 52)
    }
    if (kind == 5) {
        return (r & 0x800FFFFFFFFFFFFF) | (((r >> 3) % 2046 + 1) << 52)
    }
    if (kind == 6) {                           // près du plus petit normal
        return (r & 0x800FFFFFFFFFFFFF) | (((r >> 3) % 4) << 52)
    }
    return (r & 0x80003) | (((r >> 3) % 3 + 1022) << 52)   // peu de bits : des égalités, des moitiés
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    var seed: [u64; 1]
    seed[0] = 0x123456789ABCDEF + u64(argc)
    var buf: [u8; 8192]
    var at: u64 = 0
    for (var i: u64 = 0; i < 100000; i += 1) {
        var a: u64 = pick(&seed[0])
        var b: u64 = pick(&seed[0])
        var op: u64 = i % 5
        var r: u64 = 0
        OVER = 0
        if (op == 0) {
            r = sf_add(a, b)
        } else if (op == 1) {
            r = sf_sub(a, b)
        } else if (op == 2) {
            r = sf_mul(a, b)
        } else if (op == 3) {
            r = sf_div(a, b)
        } else {
            r = sf_from_u64(a >> (a & 63))
            b = a >> (a & 63)
        }
        if (OVER == 1) {
            r = 0x7FF8DEAD00000000
        }
        var lt: u64 = 0
        if (sf_lt(a, b)) {
            lt = 1
        }
        buf[at] = u8('0' + op)
        buf[at + 1] = ' '
        at = hex(&buf[0], at + 2, a)
        at = hex(&buf[0], at, b)
        at = hex(&buf[0], at, r)
        buf[at] = u8('0' + lt)
        buf[at + 1] = '\n'
        at += 2
        if (at > 8000) {
            sys_write(1, &buf[0], at)
            at = 0
        }
    }
    sys_write(1, &buf[0], at)
    return 0
}
