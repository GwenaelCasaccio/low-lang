// size_of(T), align_of(T) : des nombres (exprs.fold_sizes) ; une instruction qui en a replie ses
// constantes (n * 1, x + 0 : n, x), ses blocs compris ; un if de test connu reste sans size_of

struct Q {
    a: u32
    b: u8
}

fn g(x: u64) -> u64 {
    return x
}

fn f(n: u64, p: ptr<u64>) -> u64 {
    var a: u64 = n * size_of(u8)
    var b: u64 = n << (64 - 8 * size_of(u64))
    var c: u64 = (n + 0) - size_of(bool) + size_of(ptr<u8>)
    while (a < size_of(Q)) {
        a += 1
        b = b + 0
    }
    if (n > align_of(Q)) {
        c = c * 1
    }
    c += g(size_of(u16))
    c += p[size_of(u16)]
    match (n) {
        1 => { a = 1 }
        else => { a = size_of(i32) }
    }
    return a + b + c
}

fn h(n: u64) -> u64 {
    if (3 > 2) {
        return n * 1
    }
    return n + 0
}
