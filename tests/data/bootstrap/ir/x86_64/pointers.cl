// p[i] sur x86-64 : lectures et écritures, indices affines, éléments étroits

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
