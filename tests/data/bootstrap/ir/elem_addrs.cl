// &p[i] : l'adresse d'un élément, lea [p + i*8 + k] sur x86, add (lsl #k) sur aarch64
fn put(p: ptr<u64>, v: u64) {
    p[0] = v
}

fn put32(p: ptr<u32>, v: u32) {
    p[0] = v
}

fn f(p: ptr<u64>, q: ptr<u32>, i: u64) -> u64 {
    put(&p[i], 3)
    put(&p[i + 2], 4)
    put32(&q[1], 5)
    return p[i]
}
