// p[i] : lectures et écritures, indices affines, éléments étroits

fn sum(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += p[i]
        i += 1
    }
    return s
}

fn bytes(p: ptr<u8>, q: ptr<i32>, i: u64) -> u64 {
    var a: u8 = p[i + 1]
    q[i] = i32(a) - 3
    p[2] = a
    var b: i32 = q[i * 2]
    return u64(a) + u64(b)
}

fn narrow(a: ptr<i8>, b: ptr<u16>, c: ptr<i16>, d: ptr<u32>, i: u64) -> i64 {
    var x: i64 = a[i] + c[i + 3]
    b[i] = u16(x) + b[i - 1]
    d[2 * i + 1] ^= u32(b[i])
    c[i] -= 7
    return x + i64(d[i])
}

fn scaled(p: ptr<u64>, q: ptr<u16>, i: u64, j: u64) -> u64 {
    var s: u64 = p[3 * i + 1] + p[5 * i] + p[9 * i + 2]
    s ^= p[6 * i] + p[7 * i - 1]
    s += p[i + j] + p[i + 2 * j + 4]
    q[3 * j] = u16(s)
    return s + q[i + j]
}

fn compare(p: ptr<u64>, q: ptr<u8>, n: u64, lim: u64) -> u64 {
    var found: u64 = 0
    var i: u64 = 0
    while (i < n && p[i] != 0) {
        if (p[i] > lim) {
            found += 1
        }
        if (q[i] == 255 || lim <= p[i + 1]) {
            break
        }
        i += 1
    }
    return found
}

fn stores(p: ptr<i64>, i: u64, k: i64) -> i64 {
    p[i] = k
    p[i + 1] += k
    p[i + 2] |= 1000
    p[i + 3] = k * 3 + p[i]
    var v: i64 = i64(i)
    p[v] &= k
    return p[i + 4]
}

fn twice(x: u64) -> u64 {
    return x + x
}

fn calls(p: ptr<u64>, i: u64) -> u64 {
    p[i] = twice(p[i + 1])
    p[twice(i)] += 1
    return p[i] + twice(p[2])
}

fn passed(p: ptr<u32>, q: ptr<u64>, i: u64) -> u64 {
    var v: u64 = twice(p[3 * i + 4])
    var w: u64 = calls(q, v)
    return i & (i << i) ^ w
}

fn crowded(p: ptr<u32>, q: ptr<i16>, k: u64) -> u64 {
    var v0: u64 = p[k + 0]
    var v1: u64 = p[k + 1]
    var v2: u64 = p[k + 2]
    var v3: u64 = p[k + 3]
    var v4: u64 = p[k + 4]
    var v5: u64 = p[k + 5]
    var v6: u64 = p[k + 6]
    var v7: u64 = p[k + 7]
    var v8: u64 = p[k + 8]
    var v9: u64 = p[k + 9]
    var v10: u64 = p[k + 10]
    var v11: u64 = p[k + 11]
    var v12: u64 = p[k + 12]
    var v13: u64 = p[k + 13]
    var v14: u64 = p[k + 14]
    var v15: u64 = p[k + 15]
    var v16: u64 = p[k + 16]
    var v17: u64 = p[k + 17]
    var v18: u64 = p[k + 18]
    var v19: u64 = p[k + 19]
    var v20: u64 = p[k + 20]
    var v21: u64 = p[k + 21]
    var v22: u64 = p[k + 22]
    var v23: u64 = p[k + 23]
    var v24: u64 = p[k + 24]
    var v25: u64 = p[k + 25]
    q[k] = i16(v0)
    p[7] = u32(v1)
    q[5000] += 3
    var s: u64 = v0 + v1 + v2 + v3 + v4 + v5 + v6 + v7 + v8 + v9 + v10 + v11 + v12 + v13 + v14 + v15 + v16 + v17 + v18 + v19 + v20 + v21 + v22 + v23 + v24 + v25
    return s + q[v3] + p[v4 * 2]
}
