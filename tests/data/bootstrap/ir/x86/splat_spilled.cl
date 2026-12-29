// splat(x) of an integer variable that lives in memory (register pressure): the load port
// broadcasts it, vpbroadcastb t, byte [rsp + k] (dword for i32, qword for i64), no vmovd.

fn f0(p: ptr<u8>, n: u64, a: u64, b: u64) -> u64 {
    var x0: u64 = n
    var x1: u64 = a
    var x2: u64 = 77
    var x3: u64 = a
    var x4: u64 = n
    var x5: u64 = n
    var x6: u8 = 21
    var x7: u8 = 15
    var x8: u64 = a
    var x9: u64 = 52
    var x10: u64 = 149
    var x11: u8 = 74
    var x12: u64 = a
    var v0: u8x16 = splat(x11)
    var v1: u8x16 = splat(x11)
    var v2: u8x16 = splat(x6)
    var v3: u8x16 = splat(x7)
    var s: u64 = 0
    for (var i: u64 = 0; i + 32 <= n; i += 32) {
        unsafe {
            var y: u8x16 = p[i]
        }
        vpaddb y, y, v0
        vpaddb y, y, v1
        vpaddb y, y, v2
        vpaddb y, y, v3
        var m: u64
        vpmovmskb m, y
        s = s + m
    }
    s = s + x0
    s = s + x1
    s = s + x2
    s = s + x3
    s = s + x4
    s = s + x5
    s = s + u64(x6)
    s = s + u64(x7)
    s = s + x8
    s = s + x9
    s = s + x10
    s = s + u64(x11)
    s = s + x12
    return s
}


global B: [u8; 64]

test "a spilled splat" {
    assert(f0(&B[0], 32, 1, 2) == 65535 + 488)   // every byte 184: the 16 sign bits
}
