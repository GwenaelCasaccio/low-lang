// -> (a, b): return (a, b) into rax, rdx (x0, x1), a division in it computed first (conditions.hoist);
// a, b = f(x) received with parallel moves (xchg for a swap), the frame, narrow and pointer results
fn divmod(a: u64, b: u64) -> (u64, u64) {
    return (a / b, a % b)
}

fn swap(a: u64, b: u64) -> (u64, u64) {
    return (b, a)
}

fn use(x: u64, y: u64) -> u64 {
    var q: u64 = 0
    var r: u64 = 0
    q, r = divmod(x, y)
    var s: u64 = 0
    var t: u64 = 0
    s, t = swap(q, r)
    return s + t * 2
}

fn sums(a: u64, b: u64) -> (u64, u64) {
    return (a + b, a - b)
}

fn swap2(a: u64, b: u64) -> (u64, u64) {
    return (b, a)
}

fn consts(a: u64) -> (u64, u32) {
    return (1, 7)
}

fn use2(x: u64, y: u64) -> u64 {
    var q: u64 = 0
    var r: u64 = 0
    q, r = sums(x, y)
    var s: u64 = 0
    var t: u64 = 0
    s, t = swap2(q, r)
    t, s = swap2(s, t)
    return s + t * 2
}

fn passes(a: u64, b: u64) -> (u64, u64) {
    return tail swap2(b, a)
}

fn tag_of(p: ptr<u64>, n: u64, x: u64) -> (u8, u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        if (p[i] == x) {
            return (1, i)
        }
    }
    return (0, 0)
}

fn halves(a: u64) -> (u32, u32) {
    return (u32(a), u32(a >> 32))
}

fn at(p: ptr<u64>, i: u64) -> (ptr<u64>, u64) {
    return (p, p[i])
}

fn walk(p: ptr<u64>, n: u64) -> u64 {
    var total: u64 = 0
    var t: u8 = 0
    var k: u64 = 0
    for (var j: u64 = 0; j < n; j += 1) {
        t, k = tag_of(p, n, j)
        if (t != 0) {
            total += k
        }
    }
    var lo: u32 = 0
    var hi: u32 = 0
    lo, hi = halves(total)
    var q: ptr<u64> = p
    var v: u64 = 0
    q, v = at(p, 2)
    return total + u64(lo) + u64(hi) + v + q[0]
}

fn two(x: u64) -> (u64, u64) {
    return (x + 1, x + 2)
}

fn many(a: u64) -> u64 {
    var v0: u64 = a + 0
    var v1: u64 = a + 1
    var v2: u64 = a + 2
    var v3: u64 = a + 3
    var v4: u64 = a + 4
    var v5: u64 = a + 5
    var v6: u64 = a + 6
    var v7: u64 = a + 7
    var v8: u64 = a + 8
    var v9: u64 = a + 9
    var v10: u64 = a + 10
    var v11: u64 = a + 11
    var v12: u64 = a + 12
    var v13: u64 = a + 13
    var v14: u64 = a + 14
    var v15: u64 = a + 15
    var v16: u64 = a + 16
    var v17: u64 = a + 17
    var v18: u64 = a + 18
    var v19: u64 = a + 19
    var v20: u64 = a + 20
    var v21: u64 = a + 21
    var v22: u64 = a + 22
    var v23: u64 = a + 23
    var b: u64 = 0
    var c: u64 = 0
    b, c = two(v3)
    var s: u64 = b + c
    s += v0
    s += v1
    s += v2
    s += v3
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
    b, c = two(s)
    return s + b + c
}
