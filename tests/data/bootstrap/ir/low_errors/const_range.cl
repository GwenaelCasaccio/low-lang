// une constante hors de son type (exprs.check) : une erreur de l'abaissement, l'instruction abandonnée,
// la suite abaissée (dans une déclaration : un refus) ; parmi les avertissements (signé contre non
// signé), triés par ligne sur x86-64 ; aarch64 ne vérifie pas

fn late(a: i64, b: u64) -> u64 {
    if (a < b) {
        return 1
    }
    return 0
}

fn f(a: u8, b: i16) -> u64 {
    var x: u8 = 0
    x = 300
    var y: u8 = a + 1
    y = y + 999
    b = b & 40000
    if (b < -32769) {
        b = 0
    }
    return u64(y) + late(1, u64(x))
}

fn g(c: bool, d: u32) -> u64 {
    d = select(c, 4294967296, d)
    var e: i8 = 1
    e = -129
    return u64(d) + u64(e)
}

fn early(a: i64, b: u64) -> u64 {
    if (a > b) {
        return 1
    }
    return 2
}

fn main() -> u64 {
    return early(2, 3)
}
