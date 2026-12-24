// les champs d'une struct, par un ptr<S> : alignés sur leur taille, comme en C ; p[i].f lu et écrit
// à base + i * taille + déplacement (lea puis *8 sur x86, add lsl ou madd sur aarch64)
struct Node {
    key: i32
    next: ptr<Node>
    hits: u16
    flag: u8
}

struct Big {
    a: u64
    b: u64
    c: u32
    d: u8
}

struct Pair {
    lo: u32
    hi: u32
}

fn walk(nodes: ptr<Node>, n: u64, bs: ptr<Big>, ps: ptr<Pair>) -> i64 {
    var s: i64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        if (nodes[i].key < 0) {
            nodes[i].hits += 1
            s += i64(nodes[i].hits)
        }
        bs[i + 1].c = u32(bs[i].a) ^ u32(ps[2 * i].hi)
        ps[i].lo = ps[i + 3].hi + 7            // aarch64 : base + i * 8 gardée d'une instruction à l'autre
        if (bs[i].d != nodes[i + 2].flag) {
            s -= i64(bs[i + 2].b)
        }
    }
    return s + i64(ps[5].lo) + i64(bs[3].d)
}

fn picked(ps: ptr<Pair>, bs: ptr<Big>, k: u64) -> u64 {
    var lo: u32 = ps[k].lo
    var x: u32 = lo / 3
    bs[k].a = bs[k + 1].b + u64(ps[k].hi) * 5
    bs[400].d = 1                              // un déplacement trop grand pour [x, #k]
    return u64(x) + bs[k].a + u64(ps[bs[k].c].hi)
}
