// aarch64, views.aliases : var q: ptr<U> = ptr<U>(p), jamais réécrit, est p (le même registre)
// mais lit et écrit avec son type à lui (d -> (racine, type de d)) : ldrb, ldrh, str x ; une
// struct vue par un pointeur d'entiers ; x86-64 : les vues de views.fold, inchangées.

struct Pt {
    x: u32
    y: u32
}

fn bytes(p: ptr<u32>, i: u64) -> u32 {
    var q: ptr<u8> = ptr<u8>(p)
    var w: ptr<u16> = ptr<u16>(p)
    return p[i] + u32(q[3]) + u32(w[1])
}

fn wide(p: ptr<u8>, i: u64) -> u64 {
    var q: ptr<u64> = ptr<u64>(p)
    q[i] = 7
    return q[1] + u64(p[2])
}

fn pts(a: ptr<u64>, i: u64) -> u32 {
    var s: ptr<Pt> = ptr<Pt>(a)
    return s[i].y
}
