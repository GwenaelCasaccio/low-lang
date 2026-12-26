// @copy dans une générique (generics.one_value) : d[i] d'un ptr<T>, une variable de type T, d[i].lo
// d'un ptr<Cell<A, B>> ; T donné un entier ou un pointeur, l'instance n'a qu'une affectation simple.

struct Cell(comptime A: type, comptime B: type) {
    lo: A
    hi: B
}

fn one(comptime T: type, q: ptr<T>, a: T) -> T {
    var cz_: T = a
    @copy
    cz_ = a
    @copy
    q[1] = cz_
    @copy
    cz_ = q[2]
    return cz_
}

fn cellset(comptime A: type, comptime B: type, c: ptr<Cell<A, B>>, a: A, b: B) {
    @copy
    c[0].lo = a
    @copy
    c[1].hi = b
    var t: A = a
    @copy
    t = c[2].lo
    c[3].lo = t
}

fn main(q: ptr<u32>, a: u32, w: ptr<ptr<u8>>, s: ptr<u8>) -> u32 {
    var r: ptr<u8> = one(ptr<u8>, w, s)
    return one(u32, q, a) + u32(r[0])
}

fn cells(c: ptr<Cell<u32, u8>>, d: ptr<Cell<ptr<u8>, i16>>, x: u32, y: u8, s: ptr<u8>, z: i16) {
    cellset(u32, u8, c, x, y)
    cellset(ptr<u8>, i16, d, s, z)
}
