// narrow.check: what passes thanks to the ranges (masks, tests around, accumulators of a counted
// loop, overflow(check)); the errors are in narrow_errors/

fn masked(a: u64, b: u64) -> u64 {
    var x: u8 = u8(a & 15)
    var y: u8 = u8(b & 15)
    return u64((x + y) >> 1)
}

fn tested(x: u8, y: u8) -> u64 {
    if (x < 100 && y < 100) {
        return u64((x + y) >> 1)
    }
    return u64(x & 3)
}

fn counted(x: u8) -> u64 {
    var s: u16 = 0
    for (var i: u64 = 0; i < 100; i += 1) {
        s += 7
    }
    var t: u32 = 0
    var j: u64 = 0
    while (j < 10) {
        j += 1
        t += 100
    }
    return u64((s + s) >> 1) + u64((t * 2) >> 1) + u64(x)
}

fn positive(x: u16, y: u16) -> u64 {
    var a: u16 = (x + y) & 255
    var b: u16 = (x * 3) | 1
    return u64(a / 3) + u64(b)
}

fn checked(x: u32, y: u32) -> u64 {
    var r: u32 = 0
    overflow(check) {
        r = (x + y) >> 1
    }
    return u64(r)
}

fn wide(x: u8, y: u8) -> u64 {
    var w: u64 = u64(x) + u64(y)
    var v: u8 = x + y
    return (w >> 1) + u64(v)
}

// an element-wise loop and a reduction: as written
fn folded(c: ptr<u8>, a: ptr<u8>, n: u64, x: u8) -> u64 {
    var t: u16 = 0
    for i in 0..n {
        c[i] = a[i] + x
    }
    t = sum(j in 0..n) u16(a[j] & 7)
    var y: u8 = x & 15
    return u64(y + y) + u64(t)
}
