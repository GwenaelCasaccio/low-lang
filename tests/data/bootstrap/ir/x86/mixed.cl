// typed variables named by written instructions (tzcnt k, x): their registers, their live ranges as
// the ISA writes and reads them; an @inline copy of such a function, its copies forwarded
fn lowest_bit(x: u64) -> u64 {
    var k: u64
    tzcnt k, x
    return k
}

fn pop2(a: u64, b: u64) -> u64 {
    var s: u64 = a + b
    var n: u64
    popcnt n, s
    n += a
    return n
}

fn shifted(a: u64) -> u64 {
    var t: u64 = a
    shl t, 3
    return t
}

fn count_bits(p: ptr<u64>, n: u64) -> u64 {
    var total: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var w: u64 = p[i]
        var c: u64
        popcnt c, w
        total += c
    }
    return total
}

fn low32(a: u32) -> u32 {
    var r: u32
    tzcnt r, a
    return r
}

fn small(a: u8) -> u64 {
    var r: u64 = 0
    var b: u64 = u64(a)
    bsr r, b
    return r
}

fn both(a: u64, b: u64) -> u64 {
    var x: u64 = a
    xor x, b
    lzcnt x, x
    return x
}

@inline
fn first_bit(x: u64) -> u64 for x86_64 {
    var k: u64
    tzcnt k, x
    return k
}

@inline
fn first_bit(x: u64) -> u64 for aarch64 {
    var k: u64
    rbit k, x
    clz k, k
    return k
}

fn f(a: u64, b: u64) -> u64 {
    var t: u64 = first_bit(a)
    var u: u64 = first_bit(b | 1)
    return t + u
}
