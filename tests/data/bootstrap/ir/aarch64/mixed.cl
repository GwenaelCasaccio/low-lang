// typed variables named by rbit / clz / rev: their registers; one in the frame loaded into a
// temporary first (aarch64.raw_spilled), stored back when written; an @inline copy of such a function
fn rev_bits(x: u64) -> u64 {
    var k: u64
    rbit k, x
    clz k, k
    return k
}

fn swapped(a: u64, b: u64) -> u64 {
    var s: u64 = a ^ b
    var r: u64
    rev r, s
    return r + a
}

fn many(p: ptr<u64>, n: u64) -> u64 {
    var acc: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var w: u64 = p[i]
        var z: u64
        clz z, w
        acc += z
    }
    return acc
}

fn w32(a: u32) -> u32 {
    var r: u32
    clz r, a
    return r
}

fn step(x: u64) -> u64 {
    return x + 1
}

fn spilled(a: u64, n: u64) -> u64 {
    var v0: u64 = step(a + 0)
    var v1: u64 = step(a + 1)
    var v2: u64 = step(a + 2)
    var v3: u64 = step(a + 3)
    var v4: u64 = step(a + 4)
    var v5: u64 = step(a + 5)
    var v6: u64 = step(a + 6)
    var v7: u64 = step(a + 7)
    var v8: u64 = step(a + 8)
    var v9: u64 = step(a + 9)
    var v10: u64 = step(a + 10)
    var v11: u64 = step(a + 11)
    var v12: u64 = step(a + 12)
    var v13: u64 = step(a + 13)
    var v14: u64 = step(a + 14)
    var v15: u64 = step(a + 15)
    var v16: u64 = step(a + 16)
    var v17: u64 = step(a + 17)
    var v18: u64 = step(a + 18)
    var v19: u64 = step(a + 19)
    var v20: u64 = step(a + 20)
    var v21: u64 = step(a + 21)
    var v22: u64 = step(a + 22)
    var v23: u64 = step(a + 23)
    var v24: u64 = step(a + 24)
    var v25: u64 = step(a + 25)
    var v26: u64 = step(a + 26)
    var v27: u64 = step(a + 27)
    var v28: u64 = step(a + 28)
    var v29: u64 = step(a + 29)
    var z: u64
    var s: u64 = 0
    for (var j: u64 = 0; j < n; j += 1) {
        s += v4
        s += v5
        s += v6
        s += v7
        s += v8
        s += v9
        s += v10
        s += v11
        s += v12
        s += v13
        s += v14
        s += v15
        s += v16
        s += v17
        s += v18
        s += v19
        s += v20
        s += v21
        s += v22
        s += v23
        s += v24
        s += v25
        s += v26
        s += v27
        s += v28
        s += v29
        s = step(s)
    }
    clz z, v0
    rbit v1, v1
    rev v2, v3
    return s + z + v1 + v2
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
