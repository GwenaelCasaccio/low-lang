// struct R { data: [u64; 4] } : r[0].data[i] un seul accès (arrayfields), des tableaux de structs, r.data en adresse
struct C {
    n: u64
    regs: [u64; 8]
    small: [u8; 4]
    last: u64
}

fn get_reg(c: ptr<C>, k: u64) -> u64 {
    return c[0].regs[k] + c[0].last
}

fn set_reg(c: ptr<C>, k: u64, v: u64) {
    c[0].regs[k] = v
    c[0].small[k & 3] = 7
    c[0].n += 1
}

fn local() -> u64 {
    var x: C
    x.regs[2] = 5
    x.last = 1
    return get_reg(&x, 2)
}

struct Pt {
    x: u32
    y: u32
}

struct Poly {
    n: u64
    pts: [Pt; 4]
    tags: [u16; 4]
}

fn sum_x(q: ptr<Poly>) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < q[0].n; i += 1) {
        s += u64(q[0].pts[i].x)
    }
    return s + u64(q[0].tags[2])
}

fn first(q: ptr<Poly>) -> ptr<u16> {
    return q[0].tags
}

fn clear(q: ptr<Poly>, k: u64) {
    q[0].pts[k].y = 0
    q[0].tags[1] = 9
}

fn on_stack() -> u64 {
    var g: Poly
    g.n = 1
    g.pts[0].x = 4
    g.tags[2] = 1
    var t: ptr<u16> = g.tags
    t[0] = 2
    return sum_x(&g)
}

// c[0].m[0].x[0].alias[k], x[i].alias[j] : l'adresse du tableau dans un ptr<T> d'abord (conditions.chain)
struct XA {
    n: u64
    alias: [u64; 8]
}

struct MA {
    k: u64
    x: ptr<XA>
}

struct CA {
    m: ptr<MA>
    me: u64
}

fn chain_get(c: ptr<CA>) -> u64 {
    return c[0].m[0].x[0].alias[c[0].me]
}

fn chain_put(c: ptr<CA>, v: u64) {
    c[0].m[0].x[0].alias[3] = v
}

fn chain_two(x: ptr<XA>, i: u64, j: u64) -> u64 {
    return x[i].alias[j]
}

// une union niche de pointeur tenue par valeur : le pointeur seul, 8 octets (exprs._register_union)
union Link {
    to: ptr<u64>
    none
}

struct Cell {
    next: Link
    k: u32
    w: u64
}

fn weight(c: ptr<Cell>, i: u64) -> u64 {
    return c[i].w + u64(c[i].k)
}

fn size() -> u64 {
    return size_of(Cell)
}

fn target(c: ptr<Cell>, i: u64) -> ptr<u64> {
    return c[i].next.to
}
