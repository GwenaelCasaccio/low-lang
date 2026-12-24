// aarch64 : rotations (ror, par une variable : ror après sub depuis xzr), champs de bits (ubfx),
// constantes (orr d'un motif répété, movn, movz + movk), while (1 == 1) sans test d'abord

fn rot(x: u64, k: u64) -> u64 {
    var a: u64 = (x << 13) | (x >> 51)
    var b: u64 = (x >> 7) | (x << 57)
    var c: u64 = (x << (k & 63)) | (x >> ((64 - k) & 63))
    var d: u64 = (x >> (k & 63)) | (x << ((64 - k) & 63))
    return a ^ b ^ c ^ d
}

fn fields(x: u64) -> u64 {
    var a: u64 = x & 255
    var b: u64 = (x >> 8) & 65535
    var c: u64 = (x >> 60) & 255
    var d: u64 = x & 18446744073709551615
    return a + b + c + d
}

fn consts(x: u64) -> u64 {
    var a: u64 = 18446744073709551615
    var b: u64 = 18446744073709551600
    var c: u64 = 72340172838076673
    var d: u64 = 4294967295
    var e: u64 = 18446744069414584320
    var f: u64 = 81985529216486895
    return a ^ b ^ c ^ d ^ e ^ f ^ x
}

fn forever(n: u64) -> u64 {
    var i: u64 = 0
    while (1 == 1) {
        i += 3
        if (i > n) {
            break
        }
    }
    while (0 == 0 && i < 100) {
        i += 1
    }
    return i
}
