// une variable qui tient l'adresse d'une globale, en mémoire : son adresse recalculée par lea
// (sema.constant_addresses), pas relue sur la pile
global TEXT: [u8; 4096]

fn put(d: ptr<u64>, h: u64, s: ptr<u8>, n: u64) {
    d[0] = h + u64(s[0]) + n
}

fn len(i: u64, a: u64, b: u64) -> u64 {
    return a + (i * b >> 4)
}

fn build(mem: ptr<u64>, n: u64, a: u64, b: u64, c: u64, d: u64) -> u64 {
    put(&mem[0], c, &TEXT[n & 7], 1)
    var v0: u64 = len(n, a + 0, b)
    var v1: u64 = len(n, a + 1, b)
    var v2: u64 = len(n, a + 2, b)
    var v3: u64 = len(n, a + 3, b)
    var v4: u64 = len(n, a + 4, b)
    var v5: u64 = len(n, a + 5, b)
    var v6: u64 = len(n, a + 6, b)
    var v7: u64 = len(n, a + 7, b)
    var v8: u64 = len(n, a + 8, b)
    var v9: u64 = len(n, a + 9, b)
    var v10: u64 = len(n, a + 10, b)
    var v11: u64 = len(n, a + 11, b)
    for (var i: u64 = 0; i < n; i += 1) {
        v0 += len(i, v1, c)
        v1 += len(i, v2, c)
        v2 += len(i, v3, c)
        v3 += len(i, v4, c)
        v4 += len(i, v5, c)
        v5 += len(i, v6, c)
        v6 += len(i, v7, c)
        v7 += len(i, v8, c)
        v8 += len(i, v9, c)
        v9 += len(i, v10, c)
        v10 += len(i, v11, c)
        v11 += len(i, v0, c)
    }
    put(&mem[1], d, &TEXT[n & 15], v0)
    return v0 + v1 + v2 + v3 + v4 + v5 + v6 + v7 + v8 + v9 + v10 + v11
}
