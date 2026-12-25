// var t: [T; N] : un tableau local dans le cadre, après les cases (x86 : aligné sur 32 octets ou
// sur son élément, sous rsp sans cadre ; aarch64 : sur 16 octets, au-dessus des cases, depuis x29)
fn fill(p: ptr<u8>, n: u64) {
    p[0] = u8(n)
}

fn put(p: ptr<u64>, v: u64) {
    p[0] = v
}

fn take(p: ptr<i16>) -> i16 {
    return p[1]
}

fn sums(n: u64) -> u64 {
    var text: [u8; 16]
    fill(&text[0], n)
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += u64(text[i])
    }
    return s
}

fn leaf(n: u64) -> u64 {
    var a: [u32; 4]
    var b: [u64; 8]
    a[1] = u32(n)
    b[n] = 3
    b[2] += n
    return u64(a[1]) + b[n]
}

fn mixed(n: u64, m: u64) -> u64 {
    var w: [i16; 3]
    var big: [u64; 40]
    put(&big[n], m)
    put(&big[3], n)
    w[1] = i16(m)
    var r: i16 = take(&w[0])
    var x: u64 = big[n] + m
    put(&x, 1)
    return x + u64(i64(r))
}

fn whole(n: u64) -> u64 {
    var t: [u8; 8]
    fill(&t, n)
    return u64(t[0])
}
