// une constante que cmp ne prend pas (hors d'un imm32) : chargée dans un registre, la condition
// récrite avec lui (u32(__c6_0) <= rcx : le texte des instructions qui suivent) ; un élément étroit
// (a[n], u32) alors chargé, l'autre côté n'étant plus une constante ; un élément de 64 bits comparé
// en place, b[n] < 0 d'abord puis la constante (_cond_with_registers).

struct S {
    a: u64
    b: u32
}

fn g(x: i32) -> u64 {
    return u64(x) + 1
}

fn main(p0: i32, n: u64, a: ptr<u32>, b: ptr<u64>, s: ptr<S>, k: u64) -> u64 {
    if (u32(g(p0)) <= 4294967295) {
        return 1
    }
    if (u32(n) > 4294967290 && 7 < u16(n)) {
        return 2
    }
    if (a[n] != 8589934592) {
        return 3
    }
    if (b[n] < 8589934592) {
        return 4
    }
    if (b[n + k * 2] != 8589934592 || s[n].a > 1 << 50) {
        return 7
    }
    if (s[k].b != 8589934592) {
        return 8
    }
    var x: u64 = 0
    while (b[x] != 1 << 33) {
        x += 1
    }
    return n + x
}
