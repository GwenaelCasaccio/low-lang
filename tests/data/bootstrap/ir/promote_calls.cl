// fields.promote : plus de 5 copies autour des appels, sommées dans l'ordre d'un set de CPython (Neumaier)
struct V {
    len: u64
    cap: u64
}

fn touch(v: ptr<V>) {
    v[0].cap += 1
}

fn many(n: u64, m: u64) -> u64 {
    var v: V
    v.len = 0
    v.cap = 0
    for (var i: u64 = 0; i < n; i += 1) {
        v.len += 1
        if (v.len > m) {
            touch(&v)
            v.len += 3
        }
        touch(&v)
        v.len += 2
        if (v.len > 9) {
            touch(&v)
        }
        v.len += i
        touch(&v)
        v.len = v.len ^ 5
        touch(&v)
        v.len += 7
        touch(&v)
        v.len += v.len >> 1
        touch(&v)
        v.len += 1
    }
    return v.len + v.cap
}
