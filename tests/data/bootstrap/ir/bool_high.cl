// var r: bool = p[i] == NONE : une constante de HIGH (un imm32 négatif étendu de son signe), prise par cmp telle quelle
const NONE = 0xFFFFFFFFFFFFFFFF

struct C {
    n: u64
    slot: ptr<u64>
}

fn both(c: ptr<C>, a: u64, b: u64) -> u64 {
    var r0: bool = c[0].slot[a] == NONE
    var r1: bool = c[0].slot[b] == NONE
    if (r0 && r1) {
        return 1
    }
    return 0
}

fn plain(s: ptr<u64>, a: u64) -> u64 {
    var r: bool = s[a] == NONE
    var q: bool = a != NONE
    if (r || q) {
        return 2
    }
    return 3
}
