fn copy(a: u64, b: u64) -> u64 {
    var x: u64 = a
    var y: u64 = x + 1
    var z: u64 = y - 5
    return z * 8
}

fn sub_rev(a: u64, b: u64) -> u64 {
    var t: u64 = b - a
    t = a - t
    return t
}

fn fields(x: u64) -> u64 {
    var lo: u64 = x & 255
    var mid: u64 = (x >> 8) & 255
    var w: u64 = x & 65535
    var d: u64 = x & 4294967295
    var top: u64 = (x >> 40) & 1023
    var r: u64 = (x << 13) | (x >> 51)
    return lo + mid + w + d + top + r
}

fn shifts(x: u64, k: u64) -> u64 {
    var a: u64 = x << k
    var b: u64 = x >> k
    var c: u64 = a << 3
    return (a ^ b) | c
}

fn none(n: u64) {
    var i: u64 = 0
    while (i < n) {
        i += 1
    }
}

fn shifted_or(x: u64, k: u64) -> u64 {
    var a: u64 = (x << k) | (x >> k)
    var b: u64 = (x << 3) | (x >> k)
    return a ^ b
}
