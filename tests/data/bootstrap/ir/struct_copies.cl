// @copy p[i] = q[j] : une struct entière par morceaux, les plus larges d'abord (exprs.struct_copy :
// ymm 32, xmm 16, puis 8 / 4 / 2 / 1 par un registre entier ; aarch64.copy : ldp / stp par x16, x17,
// puis ldr / ldrh / ldrb), l'adresse sans taille (stride 16, 24, 40 : lea, madd) ; la première
// lecture porte copy=taille ; ymm utilisé : vzeroupper devant chaque ret ; une struct générique
// copiée dans son instance.

struct Pair {
    key: u64
    value: u64
}

struct Odd {
    a: u64
    b: u32
    c: u16
    d: u8
}

struct Big {
    w: u64
    x: u64
    y: u64
    z: u64
    t: u32
}

struct Slot(comptime K: type, comptime V: type) {
    key: K
    value: V
}

fn pairs(a: ptr<Pair>, b: ptr<Pair>, i: u64, j: u64) {
    @copy
    a[i] = b[j]
    @copy
    a[2] = a[i + 1]
}

fn odds(a: ptr<Odd>, b: ptr<Odd>, n: u64) -> u32 {
    for (var k: u64 = 0; k < n; k += 1) {
        @copy
        a[k] = b[k + 1]
    }
    return a[0].b
}

fn bigs(a: ptr<Big>, b: ptr<Big>, i: u64) -> u64 {
    @copy
    a[i] = b[i + 2]
    return a[i].y
}

fn moved(comptime K: type, comptime V: type, d: ptr<Slot<K, V>>, s: ptr<Slot<K, V>>, i: u64) {
    @copy
    d[i] = s[i + 1]
}

fn slots(d: ptr<Slot<u32, u8>>, s: ptr<Slot<u32, u8>>, i: u64) {
    moved(u32, u8, d, s, i)
}
