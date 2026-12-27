// p += k sur un ptr<T> : k éléments plus loin (comme C) ; les pointeurs se comparent sans signe
struct Big {
    a: u64
    b: u64
    c: u64
}

fn walk(dst: ptr<u32>, n: u64) -> u64 {
    var low: ptr<u32> = dst
    var up: ptr<u32> = &dst[n]
    var k: u64 = 0
    while (low < up) {
        k += u64(low[0])
        low += 1
        up -= 1
    }
    return k
}

fn stride(a: ptr<u64>, n: u64, s: u64) -> u64 {
    var t: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        t += a[0]
        a += s
    }
    return t
}

fn shorts(a: ptr<u16>, n: u64) -> u64 {
    var t: u64 = 0
    var end: ptr<u16> = &a[n]
    while (a != end) {
        t += u64(a[0])
        a += 2
    }
    return t
}

fn bigs(b: ptr<Big>, n: u64) -> u64 {
    var t: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        t += b[0].c
        b += 1
    }
    b -= 3
    return t + b[0].a
}

fn bytes(s: ptr<u8>, n: u64) -> u64 {
    var e: ptr<u8> = s
    e += n
    var t: u64 = 0
    while (s < e) {
        t += u64(s[0])
        s += 1
    }
    return t
}
