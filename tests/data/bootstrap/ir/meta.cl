// la meta d'une fonction (#260) : @data (le dernier remplace les précédents, une clé écrite deux
// fois, des bornes négatives, une globale), une slice dont les clés sont renommées, vs_c, des
// pointeurs sur une struct et sur des pointeurs

struct Pair {
    a: u64
    b: u32
}

const PROG: [u64; 4] = [1, 2, 3, 4]

@data(n = 64, n = 128, m = 8)
@data(x = uniform(-5, 5), code = PROG)
@expect(vs_c <= 1.5)
fn sum(x: ptr<i64>, code: ptr<u64>, n: u64, m: u64) -> i64 {
    var s: i64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += x[i]
    }
    return s + i64(code[m & 3])
}

@data(mem.len = 256)
fn first(mem: slice<u8>, q: ptr<Pair>, pp: ptr<ptr<u8>>) -> u64 {
    return u64(mem[0]) + q[0].a + u64(pp[0][0])
}
